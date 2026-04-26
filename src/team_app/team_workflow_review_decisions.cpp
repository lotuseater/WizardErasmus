// Phase E2: review-decision flow slice extracted from team_workflow_controller.cpp.
// Hosts the methods that handle reviewer verdicts and acceptance shortcuts:
//   maybeEscalateSubworkerModel, acceptCompletedResultWithoutReview,
//   promoteExactCommandArtifactAcceptanceIfReady,
//   promoteSerialSharedFileAcceptanceIfReady,
//   maybeAcceptLightweightCreativeContribution,
//   requestValidationRework, startCompletionReview.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_prompt_builder.h"
#include "team_types.h"

#include <algorithm>
#include <cctype>
#include <cstddef>
#include <filesystem>
#include <fstream>
#include <functional>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

namespace team_app {
namespace {

std::string trimMatchingQuotesLocal(std::string value) {
    value = trimCopy(std::move(value));
    if (value.size() >= 2) {
        const char first = value.front();
        const char last = value.back();
        const bool matching =
            (first == '"' && last == '"') ||
            (first == '\'' && last == '\'') ||
            (first == '`' && last == '`');
        if (matching) {
            value = trimCopy(value.substr(1, value.size() - 2));
        }
    }
    return value;
}

std::string normalizedLifecycleStatus(std::string value) {
    return toLowerCopy(trimCopy(value));
}

bool isPreExecutionLifecycleStatus(const std::string& value) {
    const std::string normalized = normalizedLifecycleStatus(value);
    return normalized.empty() ||
           normalized == "planning" ||
           normalized == "plan_review" ||
           normalized == "subplan_review" ||
           normalized == "pending_review";
}

std::string workstreamLifecycleStatusForAgent(const TeamWorkflowState& state,
                                              const std::string& agent_id) {
    for (const auto& [workstream_id, workstream] : state.workstreams) {
        (void)workstream_id;
        if (workstream.agent_id == agent_id) {
            return workstream.meta.status;
        }
    }
    return {};
}

std::string taskLifecycleStatusForAgent(const TeamWorkflowState& state,
                                        const std::string& agent_id) {
    for (const auto& [task_id, task] : state.task_nodes) {
        (void)task_id;
        if (task.agent_id == agent_id) {
            return task.meta.status;
        }
    }
    return {};
}

bool looksLikeTrivialOpeningResponse(const std::string& response) {
    const std::string lower = toLowerCopy(normalizeWhitespace(response));
    static const std::vector<std::string> kOpeningMarkers = {
        "starting ",
        "first, i need to",
        "first i need to",
        "i need to understand",
        "i will inspect",
        "i'll inspect",
        "i'm going to inspect",
        "understand the existing codebase",
        "understand the codebase structure",
        "before i make changes",
        "let me inspect",
    };
    for (const auto& marker : kOpeningMarkers) {
        if (lower.find(marker) != std::string::npos) {
            return true;
        }
    }
    return false;
}

bool looksLikeOperationalInProgressReply(const std::string& response) {
    const std::string lower = toLowerCopy(normalizeWhitespace(response));
    return lower.find("i'll run") != std::string::npos ||
           lower.find("i will run") != std::string::npos ||
           lower.find("i'll execute") != std::string::npos ||
           lower.find("i will execute") != std::string::npos ||
           lower.find("i'm doing") != std::string::npos ||
           lower.find("i am doing") != std::string::npos ||
           lower.find("doing the narrow file check") != std::string::npos ||
           lower.find("checking now") != std::string::npos ||
           lower.find("file check now") != std::string::npos ||
           lower.find("i'm checking") != std::string::npos ||
           lower.find("i am checking") != std::string::npos ||
           lower.find("inspect just `") != std::string::npos ||
           lower.find("then inspect") != std::string::npos;
}

bool isExactCommandOperationalTask(const TeamWorkflowState& state) {
    const std::string lower = toLowerCopy(state.current_task_utf8);
    return lower.find("operational coordination task") != std::string::npos ||
           lower.find("do not inspect the repo") != std::string::npos ||
           lower.find("exact launch commands") != std::string::npos ||
           lower.find("worker-to-command mapping") != std::string::npos ||
           lower.find("helper script") != std::string::npos;
}

bool isLightweightCreativeTurnTakingTask(const TeamWorkflowState& state,
                                         const std::string& subject_id = {}) {
    std::string corpus = state.current_task_utf8 + "\n" + state.erasmus_plan;
    if (!subject_id.empty()) {
        if (auto it = state.worker_subplan_states.find(subject_id); it != state.worker_subplan_states.end()) {
            corpus += "\n" + it->second.assignment + "\n" + it->second.plan;
        }
    }
    const std::string lower = toLowerCopy(corpus);
    int marker_hits = 0;
    static const std::vector<std::string> kCreativeMarkers = {
        "different perspective",
        "different perspectives",
        "adds a line in text in turn",
        "write line 1 of the talk",
        "write line 2",
        "write line 3",
        "output: line",
        "perspective:",
        "surprising talk",
        "turn-taking contributions",
    };
    for (const auto& marker : kCreativeMarkers) {
        if (lower.find(marker) != std::string::npos) {
            ++marker_hits;
        }
    }
    return marker_hits >= 2 &&
           !isExactCommandOperationalTask(state) &&
           !isExplicitSerialSharedFileContributionTask(state);
}

struct StructuredSharedFileWorkerReply {
    std::string file_name;
    int non_empty_line_count = 0;
    std::string line_added;
};

std::optional<StructuredSharedFileWorkerReply> parseStructuredSharedFileWorkerReply(
    const std::string& response) {
    StructuredSharedFileWorkerReply parsed;
    bool saw_file = false;
    bool saw_count = false;
    bool saw_line = false;

    std::istringstream input(response);
    std::string raw_line;
    while (std::getline(input, raw_line)) {
        std::string line = raw_line;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (startsWith(line, "FILE:")) {
            parsed.file_name = trimCopy(line.substr(5));
            saw_file = !parsed.file_name.empty();
            continue;
        }
        if (startsWith(line, "COUNT:")) {
            const std::string value = trimCopy(line.substr(6));
            try {
                parsed.non_empty_line_count = std::stoi(value);
                saw_count = true;
            } catch (...) {
                parsed.non_empty_line_count = 0;
            }
            continue;
        }
        if (startsWith(line, "LINE:")) {
            parsed.line_added = trimCopy(line.substr(5));
            saw_line = !parsed.line_added.empty();
            continue;
        }
    }

    if (!saw_file || !saw_count || !saw_line) {
        return std::nullopt;
    }
    return parsed;
}

std::optional<std::string> extractConcreteCreativeContribution(const std::string& response) {
    if (looksLikeOperationalInProgressReply(response) || looksLikeTrivialOpeningResponse(response)) {
        return std::nullopt;
    }
    std::istringstream stream(response);
    std::vector<std::string> lines;
    std::string line;
    while (std::getline(stream, line)) {
        line = trimCopy(line);
        if (!line.empty()) {
            lines.push_back(line);
        }
    }
    if (lines.empty()) {
        return std::nullopt;
    }

    auto looks_like_meta = [](const std::string& candidate) {
        const std::string lower = toLowerCopy(candidate);
        static const std::vector<std::string> kMetaPrefixes = {
            "i'm ", "i am ", "i’ll ", "i'll ", "assignment:", "output:", "perspective:",
            "dependencies:", "current ", "review ", "previous ", "[team app]", "worker ",
        };
        for (const auto& prefix : kMetaPrefixes) {
            if (startsWith(lower, prefix)) {
                return true;
            }
        }
        return lower.find("producing the single required artifact") != std::string::npos ||
               lower.find("staying inside the assigned lane") != std::string::npos ||
               lower.find("grounded in an everyday scene") != std::string::npos ||
               lower.find("i'm checking") != std::string::npos;
    };

    for (auto it = lines.rbegin(); it != lines.rend(); ++it) {
        std::string candidate = trimMatchingQuotesLocal(*it);
        if (candidate.size() < 16 || looks_like_meta(candidate)) {
            continue;
        }
        bool has_alpha = std::any_of(candidate.begin(), candidate.end(), [](unsigned char ch) {
            return std::isalpha(ch) != 0;
        });
        if (!has_alpha) {
            continue;
        }
        return candidate;
    }
    return std::nullopt;
}

void updateWorkerLaneState(TeamWorkflowState& state,
                           const std::string& worker_id,
                           const std::function<void(WorkerSubplanState::LaneStateSnapshot&)>& mutate) {
    if (auto state_it = state.worker_subplan_states.find(worker_id);
        state_it != state.worker_subplan_states.end()) {
        mutate(state_it->second.lane_state);
    }
    for (auto& [_, workstream] : state.workstreams) {
        if (workstream.agent_id == worker_id) {
            mutate(workstream.lane_state);
            break;
        }
    }
}

std::string withReviewRoundTag(const std::string& prefix, int round) {
    return prefix + "-round-" + std::to_string(std::max(1, round));
}


std::string activeCompletionReviewerForSubject(const TeamWorkflowState& state,
                                               const std::string& subject_id) {
    auto it = state.completion_review_states.find(subject_id);
    if (it == state.completion_review_states.end()) {
        return {};
    }
    const CompletionReviewState& review = it->second;
    if (!review.primary_review_complete) {
        return review.primary_reviewer;
    }
    if (!review.primary_wants_revision &&
        !review.secondary_reviewer.empty() &&
        !review.secondary_review_complete) {
        return review.secondary_reviewer;
    }
    return {};
}

std::string activeCompletionReviewTagForSubject(const TeamWorkflowState& state,
                                                const std::string& subject_id) {
    auto it = state.completion_review_states.find(subject_id);
    if (it == state.completion_review_states.end()) {
        return {};
    }
    const std::string reviewer_id = activeCompletionReviewerForSubject(state, subject_id);
    if (reviewer_id.empty()) {
        return {};
    }
    const int round = std::max(1, it->second.active_review_round > 0
                                      ? it->second.active_review_round
                                      : it->second.review_round + 1);
    return withReviewRoundTag(subject_id + "-review-by-" + reviewer_id, round);
}

bool completionReviewHasEffectiveReviewerTurn(const TeamWorkflowState& state,
                                              const WorkflowDelegate* delegate,
                                              const std::string& subject_id) {
    if (!delegate) {
        return false;
    }
    const std::string reviewer_id = activeCompletionReviewerForSubject(state, subject_id);
    if (reviewer_id.empty()) {
        return false;
    }
    const std::string review_tag = activeCompletionReviewTagForSubject(state, subject_id);
    if (!review_tag.empty() && delegate->agentHasTagActiveOrQueued(reviewer_id, review_tag)) {
        return true;
    }
    return delegate->agentHasActiveOrPendingTurn(reviewer_id);
}


bool completedResultIsReviewable(const TeamWorkflowState& state,
                                 const std::string& subject_id) {
    if (!state.last_completed_response.contains(subject_id)) {
        return false;
    }
    if (!isPrimaryWorkerId(subject_id) && !isSubworkerId(subject_id)) {
        return false;
    }

    const std::string workstream_status = workstreamLifecycleStatusForAgent(state, subject_id);
    const std::string task_status = taskLifecycleStatusForAgent(state, subject_id);

    if (isPrimaryWorkerId(subject_id)) {
        const bool has_lifecycle_status = !workstream_status.empty() || !task_status.empty();
        auto subplan_it = state.worker_subplan_states.find(subject_id);
        if (subplan_it != state.worker_subplan_states.end() &&
            has_lifecycle_status &&
            !subplan_it->second.execute_directly &&
            !subplan_it->second.subworkers_launched) {
            return false;
        }
        if (!workstream_status.empty() && isPreExecutionLifecycleStatus(workstream_status)) {
            return false;
        }
        if (!task_status.empty() && isPreExecutionLifecycleStatus(task_status)) {
            return false;
        }
        return true;
    }

    if (!task_status.empty() && isPreExecutionLifecycleStatus(task_status)) {
        return false;
    }
    return true;
}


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


}  // namespace
}  // namespace team_app

using namespace team_app;

bool TeamWorkflowController::maybeEscalateSubworkerModel(
    const std::string& agent_id, const std::string& trigger, int failure_count)
{
    if (s_.subworker_escalation_count[agent_id] >= 1) {
        return false;
    }

    if (!delegate_) {
        return false;
    }

    std::string current_model = delegate_->agentCurrentModel(agent_id);

    // Already on strongest model — nowhere to escalate.
    if (current_model == kSubworkerStrongModel() ||
        current_model.find("opus") != std::string::npos) {
        return false;
    }

    bool should_escalate = false;
    std::string reason;
    if (trigger == "review_rejected") {
        should_escalate = true;
        reason = "review rejected";
    } else if (trigger == "stuck" || trigger == "needs_help") {
        should_escalate = true;
        reason = trigger;
    } else if (trigger == "stalled" && failure_count >= 2) {
        should_escalate = true;
        reason = "stalled " + std::to_string(failure_count) + " times";
    }

    if (!should_escalate) {
        return false;
    }

    std::string old_model = current_model;
    delegate_->setAgentModelOverride(agent_id, kSubworkerStrongModel());

    ++s_.subworker_escalation_count[agent_id];
    ++s_.token_metrics.subworker_escalations;

    delegate_->onChatLine(ChatLineRole::System, "System",
        "Escalated " + displayNameForAgentIdUtf8(agent_id) + " from " + old_model +
            " to " + kSubworkerStrongModel() + " (" + reason + ").");
    return true;
}

void TeamWorkflowController::acceptCompletedResultWithoutReview(
    const std::string& subject_id,
    const std::string& reason,
    const std::string& schedule_reason) {
    s_.worker_finished[subject_id] = true;
    s_.worker_redirects_without_progress[subject_id] = 0;
    s_.worker_transcript_size_at_redirect.erase(subject_id);
    s_.worker_progress_marker_at_redirect.erase(subject_id);
    s_.worker_last_redirect_instruction.erase(subject_id);
    upsertCompletionReviewGate(subject_id, false, "approved", reason);
    s_.completion_review_states.erase(subject_id);
    s_.review_recovery_next_tick.erase(subject_id);
    s_.review_recovery_attempts.erase(subject_id);
    updateAgentStatus(subject_id, "done");
    markRelevantSupervisorsDirty(subject_id);
    if (delegate_ && schedule_reason == "artifact_recovery_accepted") {
        delegate_->onRunLogEvent("artifact_acceptance_promoted_terminal", subject_id);
    }

    if (const auto task_id = taskNodeIdForAgent(subject_id); !task_id.empty()) {
        auto task_it = s_.task_nodes.find(task_id);
        if (task_it != s_.task_nodes.end()) {
            task_it->second.meta.status = "approved";
            task_it->second.result = s_.last_completed_response[subject_id];
            task_it->second.meta.updated_tick =
                delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
        }
    }

    updateWorkerLaneState(s_, subject_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
        lane_state.current_round = std::max(1, lane_state.current_round);
        lane_state.round_objective = "Verification completed for the owned lane.";
        lane_state.convergence_status = "converged";
        lane_state.open_blocker.clear();
    });

    if (isSubworkerId(subject_id)) {
        std::string parent_worker = parentWorkerIdForSubworker(subject_id);
        if (!parent_worker.empty() && areAllSubworkersDone(parent_worker)) {
            onSubworkersDone(parent_worker);
        }
        rebuildInspectionState();
        return;
    }

    if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
        auto ws_it = s_.workstreams.find(workstream_id);
        if (ws_it != s_.workstreams.end()) {
            ws_it->second.accepted = true;
            ws_it->second.meta.status = "approved";
            ws_it->second.meta.updated_tick =
                delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
            ws_it->second.meta.latest_reviewer_note = reason;
        }
    }

    int completed_workers = 0;
    for (const auto& worker_id : activeWorkerIds(s_)) {
        if (s_.worker_finished[worker_id]) {
            ++completed_workers;
        }
    }
    s_.workers_done = completed_workers;
    if (s_.workers_done >= s_.active_worker_count && s_.phase == Phase::Execution) {
        onWorkersDone();
    } else if (s_.phase == Phase::Execution) {
        scheduleExecutionWork(schedule_reason);
    } else {
        rebuildInspectionState();
        if ((s_.phase == Phase::Synthesis || s_.phase == Phase::Validation) &&
            !hasActiveWorkerTurn(s_, delegate_)) {
            (void)ensurePhaseCriticalTurnActive();
        }
    }
}

bool TeamWorkflowController::promoteExactCommandArtifactAcceptanceIfReady(
    const std::string& subject_id,
    const std::string& reason,
    const std::string& schedule_reason,
    unsigned long long server_wait_ms) {
    if (!isExactCommandOperationalTask(s_) || !isPrimaryWorkerId(subject_id)) {
        return false;
    }
    auto subplan_it = s_.worker_subplan_states.find(subject_id);
    if (subplan_it == s_.worker_subplan_states.end() ||
        !subplan_it->second.execute_directly ||
        subplan_it->second.subworkers_launched ||
        subplan_it->second.synthesis_started) {
        return false;
    }
    auto recovered = buildRecoveredWorkerResultFromArtifact(
        s_, subject_id, subplan_it->second, server_wait_ms);
    if (!recovered) {
        return false;
    }
    s_.last_completed_response[subject_id] = *recovered;
    if (delegate_) {
        delegate_->onChatLine(
            ChatLineRole::Dim,
            "System",
            displayNameForAgentIdUtf8(subject_id) +
                " owned artifact satisfies the exact-command lane. Team App marked the lane accepted and cleared any stale review state.");
        delegate_->requestEranaCommentary(
            subject_id + "-artifact-accepted",
            promptIdentityForAgent(subject_id) + " artifact result accepted",
            *recovered,
            "This exact-command worker result was verified from the owned output artifact. Offer only optional risk notes.");
    }
    acceptCompletedResultWithoutReview(subject_id, reason, schedule_reason);
    return true;
}

bool TeamWorkflowController::promoteSerialSharedFileAcceptanceIfReady(
    const std::string& subject_id,
    const std::string& reason,
    const std::string& schedule_reason) {
    if (!isExplicitSerialSharedFileContributionTask(s_) || !isPrimaryWorkerId(subject_id)) {
        return false;
    }
    auto recovered = buildRecoveredSharedFileContributionResultFromArtifact(s_, subject_id);
    if (!recovered) {
        return false;
    }
    s_.last_completed_response[subject_id] = *recovered;
    if (delegate_) {
        delegate_->onChatLine(
            ChatLineRole::Dim,
            "System",
            displayNameForAgentIdUtf8(subject_id) +
                " owned shared-file artifact still satisfies the lane. Team App marked it accepted and cleared the stale state.");
    }
    acceptCompletedResultWithoutReview(subject_id, reason, schedule_reason);
    return true;
}

bool TeamWorkflowController::maybeAcceptLightweightCreativeContribution(
    const std::string& subject_id,
    const std::string& response,
    const std::string& reason,
    const std::string& schedule_reason) {
    if (!isLightweightCreativeTurnTakingTask(s_, subject_id)) {
        return false;
    }
    auto contribution = extractConcreteCreativeContribution(response);
    if (!contribution) {
        return false;
    }
    s_.last_completed_response[subject_id] = *contribution;
    if (delegate_) {
        delegate_->onChatLine(
            ChatLineRole::Dim,
            "System",
            displayNameForAgentIdUtf8(subject_id) +
                " returned a concrete owned creative contribution, so Team App accepted that lane without a blocking per-worker completion review.");
    }
    acceptCompletedResultWithoutReview(subject_id, reason, schedule_reason);
    return true;
}


void TeamWorkflowController::requestValidationRework(const std::string& reviewer_id,
                                                     const std::string& review_text) {
    const std::string rework_agent = synthesisAgentId();
    if (rework_agent.empty()) {
        if (delegate_) {
            delegate_->onChatLine(ChatLineRole::Error, "System",
                displayNameForAgentIdUtf8(reviewer_id) +
                    " rejected the final result, but Team App could not identify who should rework it.");
        }
        return;
    }

    const std::string previous_result =
        s_.run_mode == TeamRunMode::Full
            ? s_.synthesis_result
            : (s_.last_completed_response.contains(rework_agent)
                   ? s_.last_completed_response[rework_agent]
                   : s_.synthesis_result);

    s_.validation_result.clear();
    s_.oversight_round = 0;
    if (s_.run_mode == TeamRunMode::Full) {
        setPhase(Phase::Synthesis, "validation_rework_requested");
        s_.synthesis_agent_id = rework_agent;
    } else {
        setPhase(Phase::Execution, "validation_rework_requested");
        s_.synthesis_agent_id = rework_agent;
        s_.worker_finished[rework_agent] = false;
    }

    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Error, "System",
            displayNameForAgentIdUtf8(reviewer_id) +
                " requested revisions before the run can finish. Reopening work for " +
                displayNameForAgentIdUtf8(rework_agent) + ".");
        delegate_->onStatusBarUpdate(0,
            s_.run_mode == TeamRunMode::Full ? "Synthesis phase" : "Execution phase");
    }

    routePromptToAgent(rework_agent,
        buildValidationReworkPrompt(s_, rework_agent, previous_result, review_text),
        false,
        "validation-rework-" + rework_agent);
}

void TeamWorkflowController::startCompletionReview(const std::string& subject_id) {
    if (subject_id.empty()) {
        return;
    }
    if (!completedResultIsReviewable(s_, subject_id)) {
        return;
    }

    std::string subject_label_utf8;
    if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, subject_id)) {
        subject_label_utf8 = toUtf8(agent->label);
    } else {
        subject_label_utf8 = displayNameForAgentIdUtf8(subject_id);
    }
    demoteToExecutionPhase(
        "completion_review_reopened",
        subject_label_utf8 + " re-entered completion review before the run finished. Returned to execution.");

    CompletionReviewState& state = s_.completion_review_states[subject_id];
    state.primary_review.clear();
    state.secondary_review.clear();
    state.active_review_round = std::max(1, state.review_round + 1);
    state.primary_review_complete = false;
    state.secondary_review_complete = false;
    state.primary_wants_revision = false;
    state.secondary_wants_revision = false;

    if (isSubworkerId(subject_id)) {
        state.primary_reviewer = parentWorkerIdForSubworker(subject_id);
        state.secondary_reviewer.clear();
        if (state.primary_reviewer.empty()) {
            s_.completion_review_states.erase(subject_id);
            return;
        }
    } else if (isPrimaryWorkerId(subject_id)) {
        state.primary_reviewer = "fenrus";
        state.secondary_reviewer.clear();
    } else {
        s_.completion_review_states.erase(subject_id);
        return;
    }

    upsertCompletionReviewGate(subject_id, true, "pending",
                               "waiting for the blocking completion reviewer");

    if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
        auto ws_it = s_.workstreams.find(workstream_id);
        if (ws_it != s_.workstreams.end()) {
            ws_it->second.accepted = false;
            ws_it->second.meta.status = "reviewing";
            ws_it->second.meta.updated_tick =
                delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
            ws_it->second.meta.latest_rationale = "waiting for blocking completion review";
        }
    }
    if (const auto task_id = taskNodeIdForAgent(subject_id); !task_id.empty()) {
        auto task_it = s_.task_nodes.find(task_id);
        if (task_it != s_.task_nodes.end()) {
            task_it->second.meta.status = "reviewing";
            task_it->second.meta.updated_tick =
                delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
        }
    }

    const bool reviewer_already_busy = delegate_->agentHasActiveOrPendingTurn(state.primary_reviewer);
    bool review_dispatched = false;
    if (!reviewer_already_busy) {
        std::string prompt = buildCompletionReviewPrompt(s_, subject_id, state.primary_reviewer, &state);
        review_dispatched = routePromptToAgent(
            state.primary_reviewer,
            prompt,
            false,
            withReviewRoundTag(subject_id + "-review-by-" + state.primary_reviewer, state.active_review_round));
    }
    updateAgentStatus(subject_id, "awaiting_review");
    const bool effective_reviewer_turn =
        review_dispatched || reviewer_already_busy ||
        completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id);
    if (effective_reviewer_turn) {
        if (isSubworkerId(subject_id)) {
            updateAgentStatus(state.primary_reviewer, "reviewing_subworkers");
        } else if (isLeaderId(state.primary_reviewer)) {
            updateAgentStatus(state.primary_reviewer, "reviewing");
        }
    } else if (hasPendingResume(state.primary_reviewer)) {
        updateAgentStatus(state.primary_reviewer, "paused");
    }
    markRelevantSupervisorsDirty(subject_id);
    rebuildInspectionState();
}

