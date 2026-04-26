// Phase E2: review-gate orchestration slice extracted from team_workflow_controller.cpp.
// Hosts the four ensure*Active() methods that drive completion-review fan-out.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_prompt_builder.h"
#include "team_types.h"

#include <algorithm>
#include <cstddef>
#include <cstdlib>
#include <functional>
#include <set>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace team_app {
namespace {

std::string withReviewRoundTag(const std::string& prefix, int round) {
    return prefix + "-round-" + std::to_string(std::max(1, round));
}


bool isExactCommandOperationalTask(const TeamWorkflowState& state) {
    const std::string lower = toLowerCopy(state.current_task_utf8);
    return lower.find("operational coordination task") != std::string::npos ||
           lower.find("do not inspect the repo") != std::string::npos ||
           lower.find("exact launch commands") != std::string::npos ||
           lower.find("worker-to-command mapping") != std::string::npos ||
           lower.find("helper script") != std::string::npos;
}

bool isExplicitSerialSharedFileContributionTask(const TeamWorkflowState& state) {
    const std::string lower = toLowerCopy(state.current_task_utf8);
    int marker_hits = 0;
    static const std::vector<std::string> kSerialContributionMarkers = {
        "contributes exactly one line in turn",
        "appends line 2",
        "appends line 3",
        "appends line 4",
        "appends line 5",
        "exactly five non-empty lines total",
        "turn-taking structure",
        "resolves the dialog cleanly",
    };
    for (const auto& marker : kSerialContributionMarkers) {
        if (lower.find(marker) != std::string::npos) {
            ++marker_hits;
        }
    }
    return marker_hits >= 2;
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


bool subplanHasLaunchableStructure(const WorkerSubplanState& state) {
    if (state.execute_directly) {
        return !trimCopy(state.plan).empty();
    }
    if (state.planned_subworker_count <= 0) {
        return false;
    }
    for (int index = 1; index <= state.planned_subworker_count; ++index) {
        if (trimCopy(extractSubworkerSection(state.plan, index)).empty()) {
            return false;
        }
    }
    return true;
}


std::string normalizedLifecycleStatus(std::string value) {
    return toLowerCopy(trimCopy(std::move(value)));
}

bool isPreExecutionLifecycleStatus(const std::string& value) {
    const std::string normalized = normalizedLifecycleStatus(value);
    return normalized == "ready" ||
           normalized == "planning" ||
           normalized == "blocked" ||
           normalized == "pending" ||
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

bool completionReviewStateContradictsExecutionStage(const TeamWorkflowState& state,
                                                    const std::string& subject_id) {
    if (state.worker_finished.contains(subject_id) && state.worker_finished.at(subject_id)) {
        return true;
    }
    const std::string workstream_status = workstreamLifecycleStatusForAgent(state, subject_id);
    const std::string task_status = taskLifecycleStatusForAgent(state, subject_id);
    if (isPrimaryWorkerId(subject_id)) {
        return (!workstream_status.empty() && isPreExecutionLifecycleStatus(workstream_status)) ||
               (!task_status.empty() && isPreExecutionLifecycleStatus(task_status));
    }
    if (isSubworkerId(subject_id)) {
        return !task_status.empty() && isPreExecutionLifecycleStatus(task_status);
    }
    return false;
}

std::string completionReviewScopeIdForSubject(const TeamWorkflowState& state,
                                              const std::string& subject_id) {
    for (const auto& [task_id, task] : state.task_nodes) {
        (void)task_id;
        if (task.agent_id == subject_id) {
            return task.id;
        }
    }
    for (const auto& [workstream_id, workstream] : state.workstreams) {
        (void)workstream_id;
        if (workstream.agent_id == subject_id) {
            return workstream.id;
        }
    }
    return subject_id;
}

void clearCompletionReviewTracking(TeamWorkflowState& state,
                                  const std::string& subject_id) {
    const std::string scope_id = completionReviewScopeIdForSubject(state, subject_id);
    for (auto it = state.review_gates.begin(); it != state.review_gates.end();) {
        if (it->second.stage == "completion" && it->second.scope_id == scope_id) {
            it = state.review_gates.erase(it);
            continue;
        }
        ++it;
    }
    state.completion_review_states.erase(subject_id);
    state.review_recovery_next_tick.erase(subject_id);
    state.review_recovery_attempts.erase(subject_id);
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

bool hasTaggedLeaderTurn(const WorkflowDelegate* delegate,
                         const std::string& agent_id,
                         std::initializer_list<std::string> tag_prefixes) {
    if (!delegate || trimCopy(agent_id).empty()) {
        return false;
    }
    for (const std::string& prefix : tag_prefixes) {
        if (!prefix.empty() &&
            delegate->agentHasTagActiveOrQueued(agent_id, prefix)) {
            return true;
        }
    }
    if (!delegate->agentHasActiveOrPendingTurn(agent_id)) {
        return false;
    }

    const auto snap = delegate->agentProcessSnapshot(agent_id);
    if (!snap.exists) {
        return true;
    }
    if (!trimCopy(snap.active_task_tag).empty()) {
        for (const std::string& prefix : tag_prefixes) {
            if (!prefix.empty() && startsWith(snap.active_task_tag, prefix)) {
                return true;
            }
        }
        return false;
    }
    if (snap.awaiting_response || snap.waiting_for_server_reply) {
        return true;
    }
    if (snap.has_finished_run && !snap.completion_handled) {
        return false;
    }
    return true;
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

std::string laneRoundObjectiveFor(int round) {
    if (round <= 1) {
        return "Bind scope and produce the first concrete artifact.";
    }
    if (round == 2) {
        return "Close the highest-risk review or execution gap.";
    }
    return "Verify, converge, and stop reopening broad discovery.";
}

}  // namespace
}  // namespace team_app

using namespace team_app;

bool TeamWorkflowController::ensureSubplanReviewActive(const std::string& worker_id) {
    if (!delegate_) {
        return false;
    }
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return false;
    }

    WorkerSubplanState& state = it->second;
    if (s_.worker_finished[worker_id] || state.subworkers_launched || state.synthesis_started) {
        return false;
    }

    ReviewDecision fenrus_decision = parseReviewDecision(
        state.fenrus_review, "decision: approve", "decision: revise");
    if (state.fenrus_review_complete && fenrus_decision == ReviewDecision::Unknown) {
        state.fenrus_review_complete = false;
        state.fenrus_wants_revision = false;
        delegate_->onStateAuditIssue(
            "Recovered Non-Actionable Worker Subplan Review",
            "Discarded Fenrus's saved sub-plan review for `" + worker_id + "` because it did not contain `DECISION: APPROVE` or `DECISION: REVISE`.");
    }

    if (state.plan.empty()) {
        if (!delegate_->agentHasActiveOrPendingTurn(worker_id)) {
            launchWorkerPlanning(worker_id);
            delegate_->onStateAuditIssue(
                "Recovered Missing Worker Planning Turn",
                "Re-launched the missing planning turn for `" + worker_id + "` because execution state existed without an active or pending planning prompt.");
            return true;
        }
        return false;
    }

    if (!subplanHasLaunchableStructure(state)) {
        if (!delegate_->agentHasActiveOrPendingTurn(worker_id)) {
            routePromptToAgent(
                worker_id,
                "Your worker execution contract is present but not structurally launchable by Team App. "
                "Rewrite it so the scheduler can execute it directly.\n\n"
                "Return either `EXECUTION_MODE: DIRECT` with a bounded execution contract or `SUBWORKER_COUNT: <1-3>` with concrete helper-task sections.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + state.assignment + "\n\n"
                "Current execution contract:\n" + state.plan,
                false,
                worker_id + "-plan-revise-structure");
            delegate_->onStateAuditIssue(
                "Recovered Invalid Worker Execution Contract",
                "Reconstructed a worker contract repair turn for `" + worker_id +
                "` because the saved execution contract was not structurally launchable.");
            return true;
        }
        return false;
    }

    const std::string workstream_status = workstreamLifecycleStatusForAgent(s_, worker_id);
    const std::string task_status = taskLifecycleStatusForAgent(s_, worker_id);
    const bool waiting_for_first_launch =
        !delegate_->agentHasActiveOrPendingTurn(worker_id) &&
        !hasPendingResume(worker_id) &&
        !s_.completion_review_states.contains(worker_id) &&
        !s_.last_completed_response.contains(worker_id) &&
        (workstream_status.empty() ||
         workstream_status == "ready" ||
         workstream_status == "planning" ||
         workstream_status == "needs_rework" ||
         task_status == "ready" ||
         task_status == "planning" ||
         task_status == "needs_rework");
    if (!waiting_for_first_launch) {
        return false;
    }

    scheduleExecutionWork("state_audit_scheduler_recovery");
    delegate_->onStateAuditIssue(
        "Recovered Worker Scheduling Transition",
        "Reconstructed the missing worker scheduling transition for `" + worker_id +
        "` after its execution contract was already available.");
    return true;
}

bool TeamWorkflowController::ensureCompletionReviewActive(const std::string& subject_id) {
    if (!delegate_) {
        return false;
    }
    auto it = s_.completion_review_states.find(subject_id);
    if (it == s_.completion_review_states.end()) {
        return false;
    }
    if (s_.worker_finished[subject_id]) {
        clearCompletionReviewTracking(s_, subject_id);
        return true;
    }
    if (!s_.last_completed_response.contains(subject_id)) {
        return false;
    }
    if (completionReviewStateContradictsExecutionStage(s_, subject_id)) {
        clearCompletionReviewTracking(s_, subject_id);
        return true;
    }
    if (maybeAcceptLightweightCreativeContribution(
            subject_id,
            s_.last_completed_response[subject_id],
            "State audit accepted a concrete creative contribution and cleared the stale completion review",
            "lightweight_creative_accepted")) {
        delegate_->onStateAuditIssue(
            "Recovered Lightweight Creative Contribution",
            "Accepted `" + subject_id +
                "` because its completion review was stale but the worker had already returned a concrete owned creative contribution.");
        return true;
    }

    // Exponential cooldown to avoid burning tokens on repeated recovery dispatches.
    // Backoff: 5s → 15s → 30s → 60s → 120s (capped).
    {
        unsigned long long now_tick = delegate_->currentTickMs();
        auto next_it = s_.review_recovery_next_tick.find(subject_id);
        if (next_it != s_.review_recovery_next_tick.end() && now_tick < next_it->second) {
            return false;
        }
        // Cooldown will be updated when the recovery actually dispatches (below).
    }

    auto bump_cooldown = [&]() {
        int attempts = ++s_.review_recovery_attempts[subject_id];
        constexpr unsigned long long delays[] = {5000, 15000, 30000, 60000, 120000};
        unsigned long long delay = delays[std::min(attempts - 1, 4)];
        s_.review_recovery_next_tick[subject_id] = delegate_->currentTickMs() + delay;
    };

    auto queue_rework = [&](const std::string& review_text) {
        CompletionReviewState& state = it->second;
        if (delegate_->agentHasActiveOrPendingTurn(subject_id)) {
            return false;
        }

        std::string prompt;
        if (isSubworkerId(subject_id)) {
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            auto plan_it = s_.worker_subplan_states.find(parent_worker);
            std::string assignment = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.plan;
            int subworker_index = 0;
            if (size_t dash = subject_id.rfind('-'); dash != std::string::npos) {
                subworker_index = std::max(0, std::atoi(subject_id.substr(dash + 1).c_str()));
            }
            std::string section = (plan_it == s_.worker_subplan_states.end() || subworker_index <= 0)
                ? std::string{}
                : extractSubworkerSection(plan_it->second.plan, subworker_index);

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Execute your subtask directly in the target project again. "
                "Your previous result was not approved. Improve the work accordingly, verify the corrected result, "
                "and summarize only what you directly completed.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your parent worker assignment:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                + buildLaneStateBlockForWorker(s_, parent_worker) + "\n\n"
                "Your subworker section:\n" + section + "\n\n"
                "Previous result:\n" + s_.last_completed_response[subject_id] + "\n\n"
                "Review feedback:\n" + review_text;
        } else if (isPrimaryWorkerId(subject_id)) {
            auto plan_it = s_.worker_subplan_states.find(subject_id);
            std::string assignment = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.plan;

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Your current result for your worker assignment was not approved before acceptance. "
                "Improve the work for your assignment directly as needed, verify the corrected result, "
                "and return one concise updated result for Erasmus.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                + buildLaneStateBlockForWorker(s_, subject_id) + "\n\n"
                "Previous result:\n" + s_.last_completed_response[subject_id] + "\n\n"
                "Review feedback:\n" + review_text;
        } else {
            return false;
        }

        routePromptToAgent(subject_id, prompt, false, subject_id + "-rework");
        updateAgentStatus(subject_id, "working");
        markRelevantSupervisorsDirty(subject_id);
        delegate_->onStateAuditIssue(
            "Recovered Missing Rework Turn",
            "Reconstructed the missing revision turn for `" + subject_id + "` because review feedback requested changes but no active or pending rework prompt existed.");
        return true;
    };

    auto finalize_approved = [&]() {
        s_.worker_finished[subject_id] = true;
        upsertCompletionReviewGate(subject_id, false, "approved",
                                   "state audit finalized an already-approved result");
        s_.completion_review_states.erase(subject_id);
        s_.review_recovery_next_tick.erase(subject_id);
        s_.review_recovery_attempts.erase(subject_id);
        updateAgentStatus(subject_id, "done");
        if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
            auto ws_it = s_.workstreams.find(workstream_id);
            if (ws_it != s_.workstreams.end()) {
                ws_it->second.accepted = true;
                ws_it->second.meta.status = "approved";
                ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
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

        int completed_workers = 0;
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                ++completed_workers;
            }
        }
        s_.workers_done = completed_workers;
        if (s_.workers_done >= s_.active_worker_count && s_.phase == Phase::Execution) {
            onWorkersDone();
        } else {
            scheduleExecutionWork("state_audit_completion_approved");
        }
        delegate_->onStateAuditIssue(
            "Recovered Completion Approval",
            "Finalized the already-approved result for `" + subject_id + "` because the review state had completed but the acceptance transition was missing.");
    };

    auto pass_through_limit = [&](const std::string& reviewer_id, const std::string& review_text) {
        s_.pending_agent_resumes.erase(subject_id);
        delegate_->onChatLine(
            ChatLineRole::Error,
            "System",
            displayNameForAgentIdUtf8(reviewer_id) + " still requested revisions for " +
                displayNameForAgentIdUtf8(subject_id) + " after " +
                std::to_string(kMaxReviewRounds) +
                " review rounds. Team App is proceeding with the latest result so supervisors can redirect later.");
        delegate_->onStateAuditIssue(
            "Passed Through Completion Review Limit",
            "Accepted `" + subject_id + "` after reviewer `" + reviewer_id +
                "` still requested revisions at the review limit.\n\nLatest review:\n" + review_text +
                "\n\nThe result now proceeds automatically, and supervisors may still redirect later.");
        finalize_approved();
        return true;
    };

    CompletionReviewState& state = it->second;
    if (state.primary_reviewer.empty()) {
        startCompletionReview(subject_id);
        delegate_->onStateAuditIssue(
            "Recovered Missing Completion Review State",
            "Rebuilt the completion-review state for `" + subject_id + "` because a completed result existed without reviewer ownership.");
        return true;
    }

    if (state.active_review_round <= 0) {
        state.active_review_round = std::max(1, state.review_round + 1);
    }

    if (!state.primary_review_complete) {
        std::string review_tag = withReviewRoundTag(
            subject_id + "-review-by-" + state.primary_reviewer,
            state.active_review_round);
        bool review_already_dispatched = delegate_->agentHasTagActiveOrQueued(state.primary_reviewer, review_tag);
        if (!review_already_dispatched && !hasPendingResume(state.primary_reviewer)) {
            std::string prompt = buildCompletionReviewPrompt(s_, subject_id, state.primary_reviewer, &state);
            if (!prompt.empty()) {
                const bool dispatched = routePromptToAgent(
                    state.primary_reviewer,
                    prompt,
                    false,
                    review_tag);
                updateAgentStatus(subject_id, "awaiting_review");
                if (dispatched || completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id)) {
                    delegate_->onStateAuditIssue(
                        "Recovered Missing Completion Review Turn",
                        "Reconstructed the primary completion review turn for `" + subject_id + "` on reviewer `" + state.primary_reviewer + "`.");
                    bump_cooldown();
                    return true;
                }
            }
        }
        if (isSubworkerId(subject_id) || state.secondary_reviewer.empty()) {
            return false;
        }
    }

    if (state.primary_wants_revision) {
        if (state.review_round >= kMaxReviewRounds) {
            return pass_through_limit(state.primary_reviewer, state.primary_review);
        }
        bool reworked = queue_rework(state.primary_review);
        if (reworked) {
            bump_cooldown();
        }
        return reworked;
    }

    if (!state.secondary_reviewer.empty()) {
        if (!state.secondary_review_complete) {
            std::string review_tag = withReviewRoundTag(
                subject_id + "-review-by-" + state.secondary_reviewer,
                state.active_review_round);
            bool review_already_dispatched = delegate_->agentHasTagActiveOrQueued(state.secondary_reviewer, review_tag);
            if (!review_already_dispatched && !hasPendingResume(state.secondary_reviewer)) {
                std::string prompt = buildCompletionReviewPrompt(s_, subject_id, state.secondary_reviewer, &state);
                if (!prompt.empty()) {
                    const bool dispatched = routePromptToAgent(
                        state.secondary_reviewer,
                        prompt,
                        false,
                        review_tag);
                    updateAgentStatus(subject_id, "awaiting_review");
                    if (dispatched || completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id)) {
                        delegate_->onStateAuditIssue(
                            "Recovered Missing Completion Review Turn",
                            "Reconstructed the secondary completion review turn for `" + subject_id + "` on reviewer `" + state.secondary_reviewer + "`.");
                        bump_cooldown();
                        return true;
                    }
                }
            }
            if (!state.primary_review_complete || state.primary_wants_revision) {
                return false;
            }
            return false;
        }

        if (state.secondary_wants_revision) {
            if (state.review_round >= kMaxReviewRounds) {
                return pass_through_limit(state.secondary_reviewer, state.secondary_review);
            }
            bool reworked = queue_rework(state.secondary_review);
            if (reworked) {
                bump_cooldown();
            }
            return reworked;
        }
    }

    finalize_approved();
    return true;
}

bool TeamWorkflowController::ensureCriticalReviewTurnsActive() {
    if (!delegate_) {
        return false;
    }
    bool changed = false;

    if (s_.phase == Phase::Execution &&
        !s_.workers_launched &&
        s_.plan_review_pending) {
        const bool has_pending_plan =
            !trimCopy(s_.erasmus_plan).empty() ||
            (s_.active_plan_draft.has_value() &&
             !trimCopy(s_.active_plan_draft->plan_text).empty());
        const bool has_plan_gate_resume =
            delegate_->agentHasActiveOrPendingTurn("erasmus") ||
            delegate_->agentHasActiveOrPendingTurn("fenrus");
        if (has_pending_plan || has_plan_gate_resume) {
            setPhase(Phase::Planning, "phase_recovered_to_planning");
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
            updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
            delegate_->onStateAuditIssue(
                "Recovered Premature Execution Phase",
                "Returned the run from `execution` to `planning` because the blocking plan gate was still open.");
            return true;
        }
    }

    if (s_.run_mode == TeamRunMode::Full && s_.phase == Phase::Execution) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            changed = ensureSubplanReviewActive(worker_id) || changed;
        }

        // Detect workers whose subworkers all finished but synthesis was never started.
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                continue;
            }
            auto sp_it = s_.worker_subplan_states.find(worker_id);
            if (sp_it == s_.worker_subplan_states.end() ||
                !sp_it->second.subworkers_launched ||
                sp_it->second.synthesis_started) {
                continue;
            }
            if (areAllSubworkersDone(worker_id) && !delegate_->agentHasActiveOrPendingTurn(worker_id)) {
                onSubworkersDone(worker_id);
                delegate_->onStateAuditIssue(
                    "Recovered Missing Worker Synthesis",
                    "Triggered synthesis for `" + worker_id + "` because all its subworkers "
                    "finished but synthesis was never started.");
                changed = true;
            }
        }
    }

    std::vector<std::string> stale_reviews;
    std::vector<std::string> impossible_reviews;
    std::vector<std::string> missing_reviews;
    std::vector<std::string> review_subjects;
    review_subjects.reserve(s_.completion_review_states.size());
    for (const auto& [subject_id, _] : s_.completion_review_states) {
        review_subjects.push_back(subject_id);
        if (s_.worker_finished[subject_id]) {
            stale_reviews.push_back(subject_id);
            continue;
        }
        if (completionReviewStateContradictsExecutionStage(s_, subject_id)) {
            impossible_reviews.push_back(subject_id);
        }
    }
    for (const auto& subject_id : stale_reviews) {
        clearCompletionReviewTracking(s_, subject_id);
        changed = true;
    }
    for (const auto& subject_id : impossible_reviews) {
        clearCompletionReviewTracking(s_, subject_id);
        delegate_->onStateAuditIssue(
            "Recovered Impossible Completion Review State",
            "Cleared the stale completion-review state for `" + subject_id +
                "` because the restored/live workflow had no reviewable completed execution for that subject.");
        changed = true;
    }

    // Detect workers marked "done" while a subworker still has a pending review.
    if (s_.run_mode == TeamRunMode::Full) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (!s_.worker_finished[worker_id]) {
                continue;
            }
            for (const auto& child_id : directChildAgentIds(worker_id)) {
                if (s_.completion_review_states.contains(child_id) && !s_.worker_finished[child_id]) {
                    s_.worker_finished[worker_id] = false;
                    updateAgentStatus(worker_id, "reviewing_subworkers");
                    delegate_->onStateAuditIssue(
                        "Recovered Worker-Done-But-Subworker-In-Review",
                        "`" + worker_id + "` was marked done but `" + child_id +
                        "` still has a pending completion review. Reset worker to reviewing_subworkers.");
                    changed = true;
                    break;
                }
            }
        }
    }

    if (s_.run_mode == TeamRunMode::Full && isExactCommandOperationalTask(s_)) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                continue;
            }
            bool artifact_acceptance_was_recorded = false;
            if (const auto workstream_id = workstreamIdForAgent(worker_id); !workstream_id.empty()) {
                if (auto ws_it = s_.workstreams.find(workstream_id); ws_it != s_.workstreams.end()) {
                    const std::string rationale = toLowerCopy(ws_it->second.meta.latest_rationale);
                    const std::string reviewer_note = toLowerCopy(ws_it->second.meta.latest_reviewer_note);
                    artifact_acceptance_was_recorded =
                        rationale.find("artifact_recovery_accepted") != std::string::npos ||
                        reviewer_note.find("verified the exact-command output artifact") != std::string::npos ||
                        reviewer_note.find("accepted the lane without a redundant review") != std::string::npos;
                }
            }
            if (!artifact_acceptance_was_recorded) {
                continue;
            }
            if (promoteExactCommandArtifactAcceptanceIfReady(
                    worker_id,
                    "Team App repaired an exact-command artifact acceptance that had stale live review state",
                    "artifact_recovery_accepted")) {
                delegate_->onStateAuditIssue(
                    "Recovered Accepted Artifact With Stale Review State",
                    "Promoted `" + worker_id +
                        "` to approved because the workstream already recorded artifact acceptance and the owned artifact still satisfies the exact-command lane.");
                changed = true;
            }
        }
    }

    if (s_.run_mode == TeamRunMode::Full && isExplicitSerialSharedFileContributionTask(s_)) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                continue;
            }
            if (promoteSerialSharedFileAcceptanceIfReady(
                    worker_id,
                    "Team App repaired a serial shared-file lane because the owned artifact already showed the accepted progress",
                    "serial_shared_file_accepted")) {
                delegate_->onStateAuditIssue(
                    "Recovered Serial Shared-File Artifact Progress",
                    "Promoted `" + worker_id +
                        "` to approved because the owned shared file already showed this lane's accepted progress.");
                changed = true;
            }
        }
    }

    for (const auto& [subject_id, _] : s_.last_completed_response) {
        if ((!isSubworkerId(subject_id) && !isPrimaryWorkerId(subject_id)) ||
            s_.worker_finished[subject_id] ||
            s_.completion_review_states.contains(subject_id) ||
            delegate_->agentHasActiveOrPendingTurn(subject_id)) {
            continue;
        }
        if (!completedResultIsReviewable(s_, subject_id)) {
            continue;
        }
        missing_reviews.push_back(subject_id);
    }
    for (const auto& subject_id : missing_reviews) {
        if (maybeAcceptLightweightCreativeContribution(
                subject_id,
                s_.last_completed_response[subject_id],
                "State audit accepted a concrete creative contribution without opening a blocking per-worker completion review",
                "lightweight_creative_accepted")) {
            delegate_->onStateAuditIssue(
                "Recovered Lightweight Creative Approval Flow",
                "Accepted `" + subject_id +
                    "` because a concrete creative contribution already existed and no separate completion review was needed.");
            changed = true;
            continue;
        }
        startCompletionReview(subject_id);
        delegate_->onStateAuditIssue(
            "Recovered Missing Approval Flow",
            "Started a missing completion review for `" + subject_id + "` because a completed result existed but no acceptance flow was active.");
        changed = true;
    }

    review_subjects.clear();
    for (const auto& [subject_id, _] : s_.completion_review_states) {
        review_subjects.push_back(subject_id);
    }
    for (const auto& subject_id : review_subjects) {
        changed = ensureCompletionReviewActive(subject_id) || changed;
    }

    if (!impossible_reviews.empty() &&
        s_.run_mode == TeamRunMode::Full &&
        s_.phase == Phase::Execution) {
        scheduleExecutionWork("state_audit_review_repair");
    }

    return changed;
}

bool TeamWorkflowController::ensurePhaseCriticalTurnActive() {
    if (!delegate_) {
        return false;
    }
    if (s_.phase == Phase::Idle || s_.phase == Phase::Complete || s_.current_task_utf8.empty()) {
        return false;
    }

    auto latest_plan_review_decision = [&]() {
        std::string history = toLowerCopy(s_.fenrus_history);
        size_t execute_pos = history.rfind("decision: execute");
        size_t revise_pos = history.rfind("decision: revise");
        if (execute_pos == std::string::npos && revise_pos == std::string::npos) {
            return 0;
        }
        if (execute_pos != std::string::npos &&
            (revise_pos == std::string::npos || execute_pos > revise_pos)) {
            return 1;
        }
        return -1;
    };

    if (s_.run_mode == TeamRunMode::Full) {
        int completed_workers = 0;
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                ++completed_workers;
            }
        }
        s_.workers_done = completed_workers;

        if (s_.workers_launched && (s_.phase == Phase::Synthesis || s_.phase == Phase::Validation)) {
            bool has_open_execution_work = s_.workers_done < s_.active_worker_count;
            if (!has_open_execution_work) {
                for (const auto& [subject_id, _] : s_.completion_review_states) {
                    if (!s_.worker_finished[subject_id]) {
                        has_open_execution_work = true;
                        break;
                    }
                }
            }
            if (has_open_execution_work) {
                const std::string previous_phase = currentPhaseLabel();
                demoteToExecutionPhase(
                    "phase_recovered_to_execution",
                    "Returned to execution because worker review reopened before completion.");
                delegate_->onStateAuditIssue(
                    "Recovered Premature Synthesis Or Validation Phase",
                    "Returned the run from `" + previous_phase +
                        "` to execution because worker review was still open.");
                return true;
            }
        }
    }

    switch (s_.phase) {
    case Phase::Planning:
        if (s_.erasmus_plan.empty()) {
            if (!delegate_->agentHasActiveOrPendingTurn("erasmus")) {
                routePromptToAgent("erasmus", buildInitialPlanningPrompt(s_), false, "erasmus-plan");
                delegate_->onStateAuditIssue(
                    "Recovered Missing Initial Planning Turn",
                    "Reconstructed Erasmus's initial planning turn because the run was in planning phase with no saved plan and no active planning prompt.");
                return true;
            }
            return false;
        }
        if (s_.plan_review_pending) {
            if (!delegate_->agentHasActiveOrPendingTurn("fenrus")) {
                std::string prompt = buildFenrusPlanReviewPrompt(s_);
                if (!prompt.empty()) {
                    routePromptToAgent("fenrus", prompt, false, "fenrus-review");
                    delegate_->onStateAuditIssue(
                        "Recovered Missing Plan Review Turn",
                        "Reconstructed Fenrus's plan review turn because planning state indicated an outstanding review with no active or pending reviewer prompt.");
                    return true;
                }
            }
            return false;
        }
        if (!s_.workers_launched) {
            int decision = latest_plan_review_decision();
            if (decision < 0) {
                const bool revision_prompt_active =
                    s_.plan_revision_prompt_pending ||
                    delegate_->agentHasTagActiveOrQueued("erasmus", "erasmus-adjust");
                if (s_.review_round >= maxPlanReviewRounds()) {
                    if (revision_prompt_active) {
                        return false;
                    }
                    delegate_->onChatLine(
                        ChatLineRole::Error, "System",
                        "Fenrus still requested revisions after " +
                            std::to_string(maxPlanReviewRounds()) +
                            " plan review rounds. Team App is keeping the run in planning and queuing another Erasmus revision instead of forcing execution later.",
                        true);
                    delegate_->onStateAuditIssue(
                        "Recovered Plan Revision Beyond Review Limit",
                        "Fenrus had already rejected the plan again after the configured review limit. Team App kept the run in planning and reconstructed another Erasmus revision turn.");
                }
                if (!revision_prompt_active) {
                    s_.plan_revision_prompt_pending = true;
                    routePromptToAgent("erasmus", buildPlanRevisionPrompt(s_), false, "erasmus-adjust");
                    delegate_->onStateAuditIssue(
                        "Recovered Missing Plan Revision Turn",
                        "Reconstructed Erasmus's plan-revision turn because Fenrus had already requested revisions but no follow-up revision prompt was active.");
                    return true;
                }
                return false;
            }
            if (decision > 0) {
                if (s_.run_mode == TeamRunMode::Simple) {
                    launchSimpleExecution();
                } else {
                    spawnWorkers(s_.erasmus_plan);
                }
                delegate_->onStateAuditIssue(
                    "Recovered Missing Planning Transition",
                    "Advanced planning into execution because approval was already recorded but the launch transition had not run.");
                return true;
            }
        }
        return false;
    case Phase::Execution:
        if (!s_.workers_launched) {
            int decision = latest_plan_review_decision();
            if (decision < 0) {
                setPhase(Phase::Planning, "phase_recovered_to_planning");
                updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
                updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
                delegate_->onStateAuditIssue(
                    "Recovered Rejected Plan From Execution",
                    "Returned the run from `execution` to `planning` because Fenrus had already rejected the plan and no worker launch had started.");
                const bool revision_prompt_active = s_.plan_revision_prompt_pending ||
                    delegate_->agentHasTagActiveOrQueued("erasmus", "erasmus-adjust") ||
                    delegate_->agentHasActiveOrPendingTurn("erasmus");
                if (!revision_prompt_active) {
                    s_.plan_revision_prompt_pending = true;
                    routePromptToAgent("erasmus", buildPlanRevisionPrompt(s_), false, "erasmus-adjust");
                    delegate_->onStateAuditIssue(
                        "Recovered Missing Plan Revision Turn",
                        "Queued Erasmus's plan-revision turn after recovering an `execution` phase that had no launched workers but already had a rejected plan review.");
                }
                return true;
            }
        }
        if (!s_.workers_launched && s_.plan_review_pending) {
            const bool has_plan_gate_resume =
                delegate_->agentHasActiveOrPendingTurn("erasmus") ||
                delegate_->agentHasActiveOrPendingTurn("fenrus");
            const bool has_pending_plan =
                !trimCopy(s_.erasmus_plan).empty() ||
                (s_.active_plan_draft.has_value() &&
                 !trimCopy(s_.active_plan_draft->plan_text).empty());
            if (has_pending_plan || has_plan_gate_resume) {
                setPhase(Phase::Planning, "phase_recovered_to_planning");
                updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
                updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
                delegate_->onStateAuditIssue(
                    "Recovered Premature Execution Phase",
                    "Returned the run from `execution` to `planning` because the blocking plan gate was still open.");
                return true;
            }
        }
        if (s_.run_mode == TeamRunMode::Simple) {
            if (!s_.simple_execution_agent.empty() &&
                !s_.worker_finished[s_.simple_execution_agent] &&
                s_.synthesis_result.empty() &&
                !delegate_->agentHasActiveOrPendingTurn(s_.simple_execution_agent)) {
                launchSimpleExecution();
                delegate_->onStateAuditIssue(
                    "Recovered Missing Simple Execution Turn",
                    "Re-launched the simple execution turn because execution phase existed without an active executor turn.");
                return true;
            }
            return false;
        }
        if (s_.workers_done >= s_.active_worker_count &&
            s_.completion_review_states.empty() &&
            s_.synthesis_result.empty() &&
            !delegate_->agentHasActiveOrPendingTurn(synthesisAgentId())) {
            onWorkersDone();
            delegate_->onStateAuditIssue(
                "Recovered Missing Synthesis Transition",
                "Entered synthesis because all workers were already accepted but the synthesis transition had not executed.");
            return true;
        }
        return false;
    case Phase::Synthesis:
        {
        const bool synthesis_turn_active = hasTaggedLeaderTurn(
            delegate_,
            synthesisAgentId(),
            { "erasmus-synthesis" });
        if (s_.run_mode == TeamRunMode::Full &&
            s_.synthesis_result.empty() &&
            s_.workers_done >= s_.active_worker_count &&
            !synthesis_turn_active &&
            !hasActiveWorkerTurn(s_, delegate_)) {
            routePromptToAgent(
                synthesisAgentId(),
                buildFinalSynthesisPrompt(s_),
                false,
                "erasmus-synthesis");
            delegate_->onStateAuditIssue(
                "Recovered Missing Synthesis Turn",
                "Reconstructed the final synthesis turn because synthesis phase existed without an active synthesis prompt.");
            return true;
        }
        return false;
        }
    case Phase::Validation:
        {
        const std::string validation_agent = validationAgentId();
        const bool validation_turn_active = hasTaggedLeaderTurn(
            delegate_,
            validation_agent,
            { validation_agent + "-validation" });
        if (!s_.synthesis_result.empty() &&
            s_.validation_result.empty() &&
            !validation_turn_active) {
            routePromptToAgent(
                validation_agent,
                buildFinalValidationPrompt(s_, s_.synthesis_result),
                false,
                validation_agent + "-validation");
            delegate_->onStateAuditIssue(
                "Recovered Missing Validation Turn",
                "Reconstructed the final validation turn because validation phase existed without an active validation prompt.");
            return true;
        }
        return false;
        }
    case Phase::Idle:
    case Phase::Complete:
    default:
        return false;
    }
}

// ── Oversight (Step 5f) ──────────────────────────────────────────

