#include "app_window.h"

#include "managed_terminal_semantics.h"
#include "review_attention_utils.h"
#include "team_app_core_terminal.h"
#include "team_workflow_controller.h"
#include "team_workflow_state.h"

#include <iomanip>
#include <sstream>

using namespace team_app;

namespace {

constexpr unsigned long long kWorkerSoftRuntimeMs = 180000;
constexpr unsigned long long kWorkerIdleRuntimeMs = 60000;

}  // namespace
bool AppWindow::hasPendingResume(const std::string& agent_id) const {
    return ctrl_.hasPendingResume(agent_id);
}

std::vector<std::string> AppWindow::pendingReviewSubjectsForReviewer(const std::string& reviewer_id) const {
    return ctrl_.pendingReviewSubjectsForReviewer(reviewer_id);
}

std::string AppWindow::buildApprovalState(const std::string& agent_id) const {
    return ctrl_.buildApprovalState(agent_id);
}

bool AppWindow::completionReviewReachedLimit(const std::string& subject_id) const {
    return ctrl_.completionReviewReachedLimit(subject_id);
}

std::string AppWindow::derivedVisibleStatus(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return "waiting";
    }
    if (console_wrapper_mode_) {
        auto remote_it = remote_status_by_agent_.find(agent_id);
        if (remote_it != remote_status_by_agent_.end() &&
            !trimCopy(remote_it->second).empty()) {
            return remote_it->second;
        }
    }
    if (hasPendingResume(agent_id)) {
        return "paused";
    }
    if (isEranaId(agent_id)) {
        const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
        if (agent && agent->status == "unavailable") {
            return "unavailable";
        }
        if (auto* proc = latestProcessForAgent(agent_id); proc && proc->awaitingResponse()) {
            return "commenting";
        }
        return "waiting";
    }
    if (isLeaderId(agent_id)) {
        return leaderBaselineStatus(agent_id);
    }
    if (wf_->completion_review_states.contains(agent_id) && !wf_->worker_finished.contains(agent_id)) {
        return "awaiting_review";
    }
    if (wf_->completion_review_states.contains(agent_id) &&
        wf_->worker_finished.contains(agent_id) && !wf_->worker_finished.at(agent_id)) {
        return "awaiting_review";
    }
    if (isPrimaryWorkerId(agent_id)) {
        if (!wf_->workers_launched) {
            return "waiting";
        }
        if (!pendingReviewSubjectsForReviewer(agent_id).empty()) {
            return "reviewing_subworkers";
        }
        auto state_it = wf_->worker_subplan_states.find(agent_id);
        if (wf_->worker_finished.contains(agent_id) && wf_->worker_finished.at(agent_id)) {
            return "done";
        }
        if (state_it != wf_->worker_subplan_states.end()) {
            if (state_it->second.synthesis_started) {
                return "synthesizing";
            }
            if (state_it->second.subworkers_launched) {
                return "supervising";
            }
            return "planning";
        }
        return "working";
    }
    if (isSubworkerId(agent_id)) {
        if (wf_->completion_review_states.contains(agent_id) &&
            wf_->worker_finished.contains(agent_id) &&
            !wf_->worker_finished.at(agent_id)) {
            return "awaiting_review";
        }
        if (wf_->worker_finished.contains(agent_id) && wf_->worker_finished.at(agent_id)) {
            return "done";
        }
        return "working";
    }
    if (wf_->worker_finished.contains(agent_id) && wf_->worker_finished.at(agent_id)) {
        return "done";
    }
    return "working";
}

void AppWindow::restoreAgentVisibleStatus(const std::string& agent_id) {
    updateAgentStatus(agent_id, derivedVisibleStatus(agent_id));
}

bool AppWindow::agentNeedsRecoveryAttention(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return false;
    }
    if (hasPendingResume(agent_id)) {
        return true;
    }
    const ManagedTerminalSnapshot managed = agentManagedTerminalSnapshot(agent_id);
    if (managedTerminalNeedsRecoveryAttention(managed)) {
        return true;
    }

    const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
    if (agent && (agent->status == "paused" || agent->status == "error")) {
        return true;
    }

    auto* proc = latestProcessForAgent(agent_id);
    if (proc && (proc->runDurationMs() >= kWorkerSoftRuntimeMs ||
                 proc->idleDurationMs() >= kWorkerIdleRuntimeMs)) {
        return true;
    }

    if (auto review_it = wf_->completion_review_states.find(agent_id);
        review_it != wf_->completion_review_states.end()) {
        const CompletionReviewState& state = review_it->second;
        auto finished_it = wf_->worker_finished.find(agent_id);
        const bool is_finished = finished_it != wf_->worker_finished.end() && finished_it->second;
        if (completionReviewNeedsRecoveryAttention(
                state,
                is_finished,
                hasPendingResume(agent_id),
                agentHasActiveOrPendingTurn(state.primary_reviewer),
                agentHasActiveOrPendingTurn(state.secondary_reviewer))) {
            return true;
        }
    }

    if (wf_->phase == Phase::Execution && isPrimaryWorkerId(agent_id)) {
        auto finished_it = wf_->worker_finished.find(agent_id);
        bool is_finished = finished_it != wf_->worker_finished.end() && finished_it->second;
        auto state_it = wf_->worker_subplan_states.find(agent_id);
        if (state_it != wf_->worker_subplan_states.end() &&
            !state_it->second.subworkers_launched &&
            !is_finished) {
            if (state_it->second.review_round >= 2) {
                return true;
            }
            if (proc && (proc->runDurationMs() >= kWorkerSoftRuntimeMs ||
                         proc->idleDurationMs() >= kWorkerIdleRuntimeMs)) {
                return true;
            }
        }
    }

    return false;
}

std::string AppWindow::buildAgentStatusReason(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return "no agent selected";
    }
    if (console_wrapper_mode_) {
        auto remote_it = remote_status_reason_by_agent_.find(agent_id);
        if (remote_it != remote_status_reason_by_agent_.end() &&
            !trimCopy(remote_it->second).empty()) {
            return remote_it->second;
        }
    }
    if (hasPendingResume(agent_id)) {
        return buildAgentAttentionSummary(agent_id);
    }
    const ManagedTerminalSnapshot managed = agentManagedTerminalSnapshot(agent_id);
    if (const std::string managed_reason = managedTerminalReasonText(managed);
        !managed_reason.empty()) {
        return managed_reason;
    }

    std::string approval_state = buildApprovalState(agent_id);
    auto review_it = wf_->completion_review_states.find(agent_id);
    if (approval_state == "awaiting_primary_review" && review_it != wf_->completion_review_states.end()) {
        return "waiting for " + review_it->second.primary_reviewer + " to approve the completed result";
    }
    if (approval_state == "awaiting_secondary_review" && review_it != wf_->completion_review_states.end()) {
        return "waiting for " + review_it->second.secondary_reviewer + " to approve the completed result";
    }
    if (approval_state == "revision_requested") {
        return "review requested more concrete work before acceptance";
    }
    if (approval_state == "approved" &&
        wf_->worker_finished.contains(agent_id) &&
        wf_->worker_finished.at(agent_id)) {
        return "completed work was reviewed and approved";
    }

    if (isLeaderId(agent_id)) {
        switch (wf_->phase) {
        case Phase::Planning:
            if (agent_id == "erasmus") {
                return "drafting the current team plan";
            }
            return wf_->plan_review_pending
                ? "reviewing Erasmus's current plan before execution"
                : "waiting for the next planning step";
        case Phase::Execution:
            if (wf_->run_mode == TeamRunMode::Simple && agent_id == wf_->simple_execution_agent) {
                return "executing the task directly while the other leader supervises";
            }
            if (wf_->run_mode == TeamRunMode::Simple && agent_id == wf_->simple_supervisor_agent) {
                return "supervising the simple-mode executor";
            }
            return "supervising workers and reacting to incidents or follow-up changes";
        case Phase::Synthesis:
            return agent_id == synthesisAgentId()
                ? "combining the approved worker outputs into the final synthesis"
                : "supervising the synthesis pass";
        case Phase::Validation:
            if (wf_->run_mode == TeamRunMode::Simple && agent_id == wf_->simple_execution_agent) {
                return "waiting for final validation of the simple-mode execution result";
            }
            return agent_id == validationAgentId()
                ? "reviewing the final synthesis before completion"
                : "supervising the final validation step";
        case Phase::Complete:
            return "final run state is complete";
        case Phase::Idle:
        default:
            return "waiting for a new task";
        }
    }

    if (isPrimaryWorkerId(agent_id)) {
        std::vector<std::string> pending_reviews = pendingReviewSubjectsForReviewer(agent_id);
        if (!pending_reviews.empty()) {
            std::ostringstream out;
            out << "reviewing completed subworker output";
            if (pending_reviews.size() > 1) {
                out << "s";
            }
            out << " from ";
            for (size_t index = 0; index < pending_reviews.size(); ++index) {
                if (index > 0) {
                    out << ", ";
                }
                out << pending_reviews[index];
            }
            return out.str();
        }
        for (const auto& [intervention_id, intervention] : wf_->interventions) {
            if (intervention.active && intervention.target_agent_id == agent_id) {
                return trimCopy(intervention.status_detail).empty()
                    ? "paused or redirected by an active overseer intervention"
                    : intervention.status_detail;
            }
        }
        for (const auto& [workstream_id, workstream] : wf_->workstreams) {
            if (workstream.agent_id != agent_id) {
                continue;
            }
            if (!workstream.meta.dependencies.empty()) {
                std::vector<std::string> unmet;
                for (const auto& dependency_id : workstream.meta.dependencies) {
                    if (!wf_->worker_finished.contains(dependency_id) || !wf_->worker_finished.at(dependency_id)) {
                        unmet.push_back(dependency_id);
                    }
                }
                if (!unmet.empty()) {
                    std::ostringstream out;
                    out << "waiting for dependency";
                    if (unmet.size() > 1) {
                        out << " lanes ";
                    } else {
                        out << " lane ";
                    }
                    for (size_t index = 0; index < unmet.size(); ++index) {
                        if (index > 0) {
                            out << ", ";
                        }
                        out << unmet[index];
                    }
                    return out.str();
                }
            }
            if (!trimCopy(workstream.meta.latest_rationale).empty() &&
                workstream.meta.status == "ready") {
                return "ready to execute the bounded workstream contract";
            }
        }
        auto state_it = wf_->worker_subplan_states.find(agent_id);
        if (state_it != wf_->worker_subplan_states.end()) {
            if (state_it->second.synthesis_started) {
                return "synthesizing approved subworker outputs for Erasmus";
            }
            if (state_it->second.subworkers_launched) {
                std::vector<std::string> unfinished;
                for (const auto& child_id : directChildAgentIds(agent_id)) {
                    if (!wf_->worker_finished.contains(child_id) || !wf_->worker_finished.at(child_id)) {
                        unfinished.push_back(child_id);
                    }
                }
                if (unfinished.empty()) {
                    return "waiting for the synthesis handoff to start";
                }
                std::ostringstream out;
                out << "supervising ";
                for (size_t index = 0; index < unfinished.size(); ++index) {
                    if (index > 0) {
                        out << ", ";
                    }
                    out << unfinished[index];
                }
                return out.str();
            }
            return "drafting or revising the worker's execution structure";
        }
        return "executing worker-owned task work";
    }

    if (isSubworkerId(agent_id)) {
        std::string parent_worker = parentWorkerIdForSubworker(agent_id);
        if (wf_->last_completed_response.contains(agent_id) && approval_state != "approved") {
            return "waiting for " + parent_worker + " to approve the completed result";
        }
        return "executing the assigned task slice for " + parent_worker;
    }

    return wf_->worker_finished.contains(agent_id) && wf_->worker_finished.at(agent_id)
        ? "completed work was approved"
        : "executing the current task";
}

std::string AppWindow::buildAgentAttentionSummary(const std::string& agent_id) const {
    std::vector<std::string> notes;
    const ManagedTerminalSnapshot managed = agentManagedTerminalSnapshot(agent_id);
    if (const std::string managed_reason = managedTerminalReasonText(managed);
        !managed_reason.empty()) {
        notes.push_back(managed_reason);
        if (!managed.last_no_focus_failure.empty()) {
            notes.push_back("managed_terminal_delivery_issue=" + managed.last_no_focus_failure);
        }
    }
    auto pending_it = wf_->pending_agent_resumes.find(agent_id);
    if (pending_it != wf_->pending_agent_resumes.end()) {
        const PendingResume& pending = pending_it->second;
        std::ostringstream note;
        note << "paused after a CLI exec failure";
        if (pending.wait_for_network && !wf_->network_available) {
            note << "; waiting for network before automatic retry";
        } else if (pending.automatic_retry) {
            note << "; automatic retry";
            unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
            if (pending.next_retry_tick > now_tick) {
                note << " in " << ((pending.next_retry_tick - now_tick + 999ULL) / 1000ULL) << "s";
            } else {
                note << " due now";
            }
        } else if (pendingResumeAutoRetryExhausted(pending)) {
            note << "; automatic retry exhausted; waiting for manual resume or leader redirection";
        } else {
            note << "; waiting for manual resume or leader redirection";
        }
        if (pending.resume_attempts > 0) {
            note << " (resume attempts=" << pending.resume_attempts << ")";
        }
        notes.push_back(note.str());
        if (!pending.detail.empty()) {
            notes.push_back("failure_detail: " + tailExcerpt(pending.detail, 240));
        }
    }

    if (auto* proc = latestProcessForAgent(agent_id)) {
        if (proc->usesCodexExecTransport() && !managed.present) {
            notes.push_back("managed_terminal_missing_for_exec_session");
        }
        if (proc->waitingForServerReply()) {
            notes.push_back("request accepted by agent CLI; waiting_for_server_reply_seconds=" +
                std::to_string(proc->serverWaitDurationMs() / 1000ULL));
        } else if (proc->serverTurnStarted() && proc->awaitingResponse()) {
            notes.push_back("agent CLI accepted this turn and response output has started");
        }
        if (proc->runDurationMs() >= kWorkerSoftRuntimeMs) {
            notes.push_back("run_seconds=" + std::to_string(proc->runDurationMs() / 1000ULL));
        }
        if (proc->idleDurationMs() >= kWorkerIdleRuntimeMs) {
            notes.push_back("idle_seconds=" + std::to_string(proc->idleDurationMs() / 1000ULL));
        }
        double cpu_percent = proc->sampleCpuUsagePercent();
        if (cpu_percent > 0.0) {
            std::ostringstream cpu_note;
            cpu_note << "cpu_percent=" << std::fixed << std::setprecision(1) << cpu_percent;
            notes.push_back(cpu_note.str());
        }
    }

    if (auto review_it = wf_->completion_review_states.find(agent_id);
        review_it != wf_->completion_review_states.end()) {
        auto finished_it = wf_->worker_finished.find(agent_id);
        bool is_finished = finished_it != wf_->worker_finished.end() && finished_it->second;
        if (!is_finished) {
            notes.push_back("approval_state=" + buildApprovalState(agent_id));
            if (review_it->second.review_round >= 2) {
                notes.push_back(
                    "completion_review_round=" + std::to_string(review_it->second.review_round));
                notes.push_back(
                    "review has requested multiple rework rounds; prefer fixing the concrete blocker instead of reopening broad discovery");
            }
        }
    }

    if (isPrimaryWorkerId(agent_id)) {
        std::vector<std::string> pending_reviews = pendingReviewSubjectsForReviewer(agent_id);
        if (!pending_reviews.empty()) {
            std::ostringstream review_note;
            review_note << "reviewing_subworkers=";
            for (size_t index = 0; index < pending_reviews.size(); ++index) {
                if (index > 0) {
                    review_note << ",";
                }
                review_note << pending_reviews[index];
            }
            notes.push_back(review_note.str());
        }
    }

    if (wf_->phase == Phase::Execution && isPrimaryWorkerId(agent_id)) {
        for (const auto& [intervention_id, intervention] : wf_->interventions) {
            if (!intervention.active || intervention.target_agent_id != agent_id) {
                continue;
            }
            notes.push_back("active_intervention=" + intervention.type);
            if (!trimCopy(intervention.status_detail).empty()) {
                notes.push_back(intervention.status_detail);
            }
        }
        for (const auto& [workstream_id, workstream] : wf_->workstreams) {
            if (workstream.agent_id != agent_id) {
                continue;
            }
            if (!workstream.meta.dependencies.empty()) {
                std::ostringstream dependency_note;
                dependency_note << "dependencies=";
                for (size_t index = 0; index < workstream.meta.dependencies.size(); ++index) {
                    if (index > 0) {
                        dependency_note << ",";
                    }
                    dependency_note << workstream.meta.dependencies[index];
                }
                notes.push_back(dependency_note.str());
            }
            if (!trimCopy(workstream.meta.status).empty()) {
                notes.push_back("workstream_status=" + workstream.meta.status);
            }
        }
        auto state_it = wf_->worker_subplan_states.find(agent_id);
        if (state_it != wf_->worker_subplan_states.end()) {
            if (state_it->second.review_round >= 2 && !state_it->second.subworkers_launched) {
                notes.push_back("subplan_review_round=" + std::to_string(state_it->second.review_round));
                notes.push_back(
                    "execution structure has been revised multiple times without launching child work; convert repeated blockers into owned execution tasks or switch to direct execution");
            }
            if (state_it->second.execute_directly) {
                notes.push_back("worker is set to execute directly without subworkers");
            } else if (!state_it->second.subworkers_launched && !state_it->second.plan.empty()) {
                notes.push_back("sub-plan exists but child execution is not launched yet");
            } else if (!state_it->second.subworkers_launched) {
                notes.push_back("worker is still choosing between direct execution and delegation");
            }
        }
    }

    if (notes.empty()) {
        return "none";
    }

    std::ostringstream joined;
    for (size_t index = 0; index < notes.size(); ++index) {
        if (index > 0) {
            joined << "; ";
        }
        joined << notes[index];
    }
    return joined.str();
}

std::vector<std::string> AppWindow::directChildAgentIds(const std::string& parent_id) const {
    return ctrl_.directChildAgentIds(parent_id);
}

void AppWindow::markSupervisorDirty(const std::string& supervisor_id) {
    ctrl_.markSupervisorDirty(supervisor_id);
}

void AppWindow::markRelevantSupervisorsDirty(const std::string& agent_id) {
    ctrl_.markRelevantSupervisorsDirty(agent_id);
}

std::vector<std::string> AppWindow::teamChatDirectiveTargetIds() const {
    return ctrl_.teamChatDirectiveTargetIds();
}

std::vector<std::string> AppWindow::leaderExecutionWorkerIds() const {
    return ctrl_.leaderExecutionWorkerIds();
}

std::vector<std::string> AppWindow::executionSupervisorIds() const {
    return ctrl_.executionSupervisorIds();
}

std::vector<std::string> AppWindow::superviseeIds(const std::string& supervisor_id) const {
    return ctrl_.superviseeIds(supervisor_id);
}

std::string AppWindow::currentPhaseLabel() const {
    return ctrl_.currentPhaseLabel();
}

std::string AppWindow::runtimeModeLabel() const {
    return console_wrapper_mode_ ? "gui_wrapper" : "standalone";
}

std::string AppWindow::leaderBaselineStatus(const std::string& leader_id) const {
    return ctrl_.leaderBaselineStatus(leader_id);
}

std::string AppWindow::synthesisAgentId() const {
    return ctrl_.synthesisAgentId();
}

std::string AppWindow::validationAgentId() const {
    return ctrl_.validationAgentId();
}

// buildFenrusPlanReviewPrompt вЂ” moved to team_prompt_builder.cpp

// buildPlanRecoveryPrompt, buildWorkerSubplanReviewPrompt, buildCompletionReviewPrompt,
// buildWorkerResultsSummary, buildFinalSynthesisPrompt, buildFinalValidationPrompt
// вЂ” moved to team_prompt_builder.cpp
