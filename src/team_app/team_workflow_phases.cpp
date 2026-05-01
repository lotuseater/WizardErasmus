// Phase E2: phase orchestration slice extracted from team_workflow_controller.cpp.
// Contains the workers/synthesis/simple-execution lifecycle methods that drive
// transitions between Phase values.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_prompt_builder.h"
#include "team_types.h"

#include <algorithm>
#include <optional>
#include <random>
#include <sstream>
#include <string>

namespace team_app {
namespace {

// Per-TU duplicate of the anonymous-namespace helper from
// team_workflow_controller.cpp. ODR-safe (each TU has its own internal-linkage
// copy). Kept in sync with the original; if the contract drifts, update both.
bool hasActiveWorkerTurn(const TeamWorkflowState& state,
                         const WorkflowDelegate* delegate) {
    if (!delegate) {
        return false;
    }
    for (const auto& worker_id : activeWorkerIds(state)) {
        if (delegate->agentHasActiveOrPendingTurn(worker_id)) {
            return true;
        }
    }
    return false;
}

std::optional<std::string> buildExactCommandArtifactBackedSynthesis(const TeamWorkflowState& state) {
    if (!isExactCommandOperationalTask(state) || state.active_worker_count <= 0) {
        return std::nullopt;
    }

    std::ostringstream facts;
    int verified_count = 0;
    for (const auto& worker_id : workerIdsForCount(state.active_worker_count)) {
        auto subplan_it = state.worker_subplan_states.find(worker_id);
        if (subplan_it == state.worker_subplan_states.end()) {
            return std::nullopt;
        }
        auto recovered = buildRecoveredWorkerResultFromArtifact(
            state,
            worker_id,
            subplan_it->second,
            0);
        if (!recovered) {
            return std::nullopt;
        }
        ++verified_count;
        facts << "=== " << worker_id << " ===\n"
              << *recovered << "\n\n";
    }

    if (verified_count != state.active_worker_count) {
        return std::nullopt;
    }

    std::ostringstream synthesis;
    synthesis << "WORKER_COUNT: " << state.active_worker_count << "\n\n"
              << "Completed: Team App verified all " << state.active_worker_count
              << " exact-command worker output artifacts.\n\n"
              << "Verification: artifact-backed checks passed for every mapped output file, "
              << "including line count, last line, byte size, and file write tick. "
              << "The final hashes are present in the worker last-line facts.\n\n"
              << facts.str();
    return synthesis.str();
}

std::optional<std::string> buildExactCommandArtifactBackedValidation(const TeamWorkflowState& state) {
    if (!buildExactCommandArtifactBackedSynthesis(state)) {
        return std::nullopt;
    }

    std::ostringstream validation;
    validation << "VERDICT: PASS\n\n"
               << "Artifact-backed validation passed for the exact-command workflow.\n"
               << "- Worker lanes verified: " << state.active_worker_count << "\n"
               << "- Validation source: owned output files plus the recovered line-count, last-line, and hash evidence.\n"
               << "- Blocking follow-up: none.\n\n"
               << "FOLLOW_UP: NONE";
    return validation.str();
}

}  // namespace
}  // namespace team_app

using namespace team_app;

void TeamWorkflowController::onSubworkersDone(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end() || it->second.synthesis_started) {
        return;
    }

    it->second.synthesis_started = true;
    updateAgentStatus(worker_id, "synthesizing");
    syncWorkstreamStatus(worker_id, "synthesizing", "worker is synthesizing helper-task results");

    std::ostringstream outputs;
    for (const auto& child_id : directChildAgentIds(worker_id)) {
        outputs << "=== " << child_id << " ===\n"
                << s_.last_completed_response[child_id] << "\n\n";
    }

    std::string prompt =
        "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App. "
        "Synthesize your subworker results into one concise report for Erasmus. "
        "State what was completed for your assignment, what you directly verified, and any remaining risk. "
        "Only claim facts supported by the subworker outputs.\n\n"
        + buildOriginalTaskBlock(s_) + "\n\n"
        "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
        "Subworker outputs:\n" + outputs.str() +
        buildOptionalEranaAdvisory(s_, { "task", worker_id });
    routePromptToAgent(worker_id, prompt, false, worker_id + "-synthesis");
    updateAgentStatus(worker_id, "synthesizing");
}

void TeamWorkflowController::onWorkersDone() {
    if (s_.phase != Phase::Execution || s_.run_mode != TeamRunMode::Full || !s_.synthesis_result.empty()) {
        return;
    }

    // Do not advance to synthesis if any worker or subworker still has a pending completion review.
    for (const auto& [subject_id, state] : s_.completion_review_states) {
        if (!s_.worker_finished[subject_id]) {
            return;
        }
    }

    setPhase(Phase::Synthesis, "workers_done");
    s_.oversight_round = 0;
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            "All worker task prompts completed. Erasmus is synthesizing the results.");
        delegate_->onStatusBarUpdate(0, "Synthesis phase");
    }
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    rebuildInspectionState();

    if (isExplicitSerialSharedFileContributionTask(s_)) {
        const auto snapshot = readSerialSharedFileProgressSnapshot(s_);
        if (snapshot &&
            s_.active_worker_count > 0 &&
            snapshot->non_empty_line_count == s_.active_worker_count &&
            static_cast<int>(snapshot->non_empty_lines.size()) == s_.active_worker_count) {
            std::ostringstream synthesis;
            synthesis << "WORKER_COUNT: " << s_.active_worker_count << "\n"
                      << "Completed: all " << s_.active_worker_count
                      << " serial worker lanes contributed exactly one accepted line to `"
                      << pathToUtf8(snapshot->file_path.filename()) << "`.\n"
                      << "Risky: none; Team App verified the shared file artifact before final validation.\n"
                      << "User should know: the assembled dialog is:\n\n```text\n";
            for (const auto& line : snapshot->non_empty_lines) {
                synthesis << line << "\n";
            }
            synthesis << "```";
            if (delegate_) {
                delegate_->onChatLine(
                    ChatLineRole::Dim,
                    "System",
                    "Erasmus synthesis auto-completed because the serial shared-file artifact already contains every accepted worker lane.");
            }
            onSynthesisDone(synthesis.str());
            return;
        }
    }

    if (auto synthesis = buildExactCommandArtifactBackedSynthesis(s_)) {
        if (delegate_) {
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                "Erasmus synthesis auto-completed because every exact-command output artifact is already verified.");
        }
        onSynthesisDone(*synthesis);
        return;
    }

    if (hasActiveWorkerTurn(s_, delegate_)) {
        if (delegate_) {
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                "Waiting for worker turns to finish draining before launching Erasmus synthesis.");
        }
        return;
    }

    std::string prompt = buildFinalSynthesisPrompt(s_);
    routePromptToAgent("erasmus", prompt, false, "erasmus-synthesis");
}

bool TeamWorkflowController::demoteToExecutionPhase(const std::string& reason,
                                                     const std::string& message_utf8) {
    if (s_.run_mode != TeamRunMode::Full ||
        (s_.phase != Phase::Synthesis && s_.phase != Phase::Validation)) {
        return false;
    }

    s_.synthesis_result.clear();
    s_.validation_result.clear();
    s_.oversight_round = 0;
    setPhase(Phase::Execution, reason);
    if (delegate_) {
        delegate_->onStatusBarUpdate(0, "Execution phase");
    }
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    if (!message_utf8.empty() && delegate_) {
        delegate_->onChatLine(ChatLineRole::Error, "System", message_utf8);
    }
    return true;
}

void TeamWorkflowController::onSynthesisDone(const std::string& synthesis) {
    if (s_.phase != Phase::Synthesis) {
        return;
    }

    setPhase(Phase::Validation, "synthesis_done");
    s_.oversight_round = 0;
    s_.synthesis_result = synthesis;
    s_.synthesis_agent_id = "erasmus";
    s_.validation_agent_id = "fenrus";
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    rebuildInspectionState();
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            "Fenrus is validating Erasmus's synthesis against the worker output.");
        delegate_->onStatusBarUpdate(0, "Validation phase");
    }

    if (isExplicitSerialSharedFileContributionTask(s_)) {
        const auto snapshot = readSerialSharedFileProgressSnapshot(s_);
        if (snapshot &&
            s_.active_worker_count > 0 &&
            snapshot->non_empty_line_count == s_.active_worker_count &&
            !trimCopy(snapshot->last_non_empty_line).empty()) {
            std::ostringstream validation;
            validation << "VERDICT: PASS\n\n"
                       << "Artifact-backed validation passed for `"
                       << pathToUtf8(snapshot->file_path.filename()) << "`.\n"
                       << "- Non-empty line count: " << snapshot->non_empty_line_count << "\n"
                       << "- Expected line count: " << s_.active_worker_count << "\n"
                       << "- Last line: `" << snapshot->last_non_empty_line << "`\n\n"
                       << "The serial shared file already contains the accepted contribution for each worker lane.";
            if (delegate_) {
                delegate_->onChatLine(
                    ChatLineRole::Dim,
                    "System",
                    "Fenrus validation auto-passed because the serial shared-file artifact already matched every accepted worker lane.");
                delegate_->onValidationDone(validation.str());
            }
            return;
        }
    }

    if (auto validation = buildExactCommandArtifactBackedValidation(s_)) {
        if (delegate_) {
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                "Fenrus validation auto-passed because every exact-command output artifact was verified before final validation.");
            delegate_->onValidationDone(*validation);
        }
        return;
    }

    std::string prompt = buildFinalValidationPrompt(s_, synthesis);
    routePromptToAgent("fenrus", prompt, false, "fenrus-validation");
}

void TeamWorkflowController::launchSimpleExecution() {
    s_.workers_launched = true;
    s_.plan_recovery_attempts = 0;
    setPhase(Phase::Execution, "simple_execution_started");
    s_.oversight_round = 0;

    const bool preset_pair =
        (s_.simple_execution_agent == "erasmus" || s_.simple_execution_agent == "fenrus") &&
        (s_.simple_supervisor_agent == "erasmus" || s_.simple_supervisor_agent == "fenrus") &&
        s_.simple_execution_agent != s_.simple_supervisor_agent;
    if (!preset_pair) {
        static thread_local std::mt19937 rng(std::random_device{}());
        std::uniform_int_distribution<int> toss(0, 1);
        bool erasmus_executes = toss(rng) == 0;
        s_.simple_execution_agent = erasmus_executes ? "erasmus" : "fenrus";
        s_.simple_supervisor_agent = erasmus_executes ? "fenrus" : "erasmus";
    }
    s_.synthesis_agent_id = s_.simple_execution_agent;
    s_.validation_agent_id = s_.simple_supervisor_agent;
    s_.worker_finished[s_.simple_execution_agent] = false;
    s_.worker_finished[s_.simple_supervisor_agent] = false;

    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

    std::string executor_label = s_.simple_execution_agent == "erasmus" ? "Erasmus" : "Fenrus";
    std::string supervisor_label = s_.simple_supervisor_agent == "erasmus" ? "Erasmus" : "Fenrus";
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            (preset_pair
                 ? executor_label + " executes the task while " + supervisor_label + " supervises."
                 : "Simple mode coin flip: " + executor_label + " executes the task while " + supervisor_label + " supervises."));
        delegate_->onStatusBarUpdate(0, "Execution phase");
    }

    routePromptToAgent(s_.simple_execution_agent, buildSimpleExecutionPrompt(s_), false,
        "simple-execution-" + s_.simple_execution_agent);
}

void TeamWorkflowController::launchAgentExecution() {
    s_.workers_launched = true;
    s_.plan_recovery_attempts = 0;
    setPhase(Phase::Execution, "agent_execution_started");
    s_.oversight_round = 0;
    s_.simple_execution_agent = "erasmus";
    s_.simple_supervisor_agent = "fenrus";
    s_.synthesis_agent_id = "erasmus";
    s_.validation_agent_id = "fenrus";
    s_.worker_finished[s_.simple_execution_agent] = false;
    s_.worker_finished["fenrus"] = false;

    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

    if (delegate_) {
        delegate_->onChatLine(
            ChatLineRole::Dim,
            "System",
            "Agent mode is active. Erasmus will execute directly and Fenrus will comment on the final result.");
        delegate_->onStatusBarUpdate(0, "Execution phase");
    }

    routePromptToAgent("erasmus", buildAgentExecutionPrompt(s_), false, "agent-execution-erasmus");
}

void TeamWorkflowController::onSimpleExecutionDone(const std::string& executor_id,
                                                   const std::string& result) {
    s_.synthesis_result = result;
    s_.synthesis_agent_id = executor_id;
    s_.worker_finished[executor_id] = false;
    updateAgentStatus(executor_id, "awaiting_review");

    setPhase(Phase::Validation, "simple_execution_done");
    s_.oversight_round = 0;
    s_.validation_agent_id = s_.simple_supervisor_agent;
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            displayNameForAgentIdUtf8(s_.simple_supervisor_agent) +
            " is validating the executor's result in simple mode.");
        delegate_->onStatusBarUpdate(0, "Validation phase");
    }

    routePromptToAgent(s_.simple_supervisor_agent,
        buildSimpleValidationPrompt(s_, executor_id, result), false,
        s_.simple_supervisor_agent + "-validation");
}
