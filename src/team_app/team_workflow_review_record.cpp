// Phase E2: completion-review recording slice extracted from team_workflow_controller.cpp.
// Hosts recordCompletionReview() — the entry point that runs whenever a reviewer
// posts a verdict on another agent's completed work.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_prompt_builder.h"
#include "team_types.h"

#include <algorithm>
#include <sstream>
#include <string>
#include <vector>

using namespace team_app;

void TeamWorkflowController::recordCompletionReview(const std::string& subject_id,
                                                     const std::string& reviewer_id,
                                                     const std::string& response,
                                                     const std::string& tag) {
    auto it = s_.completion_review_states.find(subject_id);
    if (it == s_.completion_review_states.end()) {
        return;
    }

    CompletionReviewState& state = it->second;
    int response_round = parseReviewRoundFromTag(tag);
    if (state.active_review_round > 0 &&
        response_round > 0 &&
        response_round != state.active_review_round) {
        return;
    }

    // Clear exponential cooldown — a real review response arrived.
    s_.review_recovery_next_tick.erase(subject_id);
    s_.review_recovery_attempts.erase(subject_id);

    auto subject_label_utf8 = [&]() -> std::string {
        if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, subject_id)) {
            return toUtf8(agent->label);
        }
        return displayNameForAgentIdUtf8(subject_id);
    };

    auto finalize_approved = [&]() {
        s_.worker_finished[subject_id] = true;
        upsertCompletionReviewGate(subject_id, false, "approved",
                                   "blocking review accepted the completed result");
        s_.completion_review_states.erase(subject_id);
        s_.review_recovery_next_tick.erase(subject_id);
        s_.review_recovery_attempts.erase(subject_id);
        updateAgentStatus(subject_id, "done");
        if (delegate_) {
            delegate_->restoreAgentVisibleStatus(reviewer_id);
        }
        markRelevantSupervisorsDirty(subject_id);
        if (isSubworkerId(subject_id)) {
            if (const auto task_id = taskNodeIdForAgent(subject_id); !task_id.empty()) {
                auto task_it = s_.task_nodes.find(task_id);
                if (task_it != s_.task_nodes.end()) {
                    task_it->second.meta.status = "approved";
                    task_it->second.result = s_.last_completed_response[subject_id];
                    task_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
                }
            }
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
                ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
                ws_it->second.meta.latest_reviewer_note = "Fenrus approved the workstream result";
            }
        }
        ++s_.workers_done;
        if (s_.workers_done >= s_.active_worker_count) {
            onWorkersDone();
        } else {
            scheduleExecutionWork("completion_review_approved");
        }
    };

    auto request_rework = [&](const std::string& requester_label_utf8, const std::string& review_text) {
        CompletionReviewState& state = it->second;
        if (state.review_round >= kMaxReviewRounds) {
            s_.pending_agent_resumes.erase(subject_id);
            if (delegate_) {
                delegate_->onChatLine(ChatLineRole::Error, "System",
                    requester_label_utf8 + " still requested revisions for " + subject_label_utf8() +
                        " after " + std::to_string(kMaxReviewRounds) +
                        " review rounds. Team App is proceeding with the latest result so supervisors can redirect later.");
            }
            finalize_approved();
            return;
        }

        ++state.review_round;
        state.active_review_round = std::max(1, state.review_round + 1);
        upsertCompletionReviewGate(subject_id, false, "needs_rework",
                                   requester_label_utf8 + " requested more concrete work");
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
                "Your subworker section:\n" + section + "\n\n"
                "Previous result:\n" + s_.last_completed_response[subject_id] + "\n\n"
                "Review feedback:\n" + review_text +
                buildOptionalEranaAdvisory(s_, { "task", parent_worker, subject_id });
        } else {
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
                "Previous result:\n" + s_.last_completed_response[subject_id] + "\n\n"
                "Review feedback:\n" + review_text +
                buildOptionalEranaAdvisory(s_, { "task", subject_id });
        }

        routePromptToAgent(subject_id, prompt, false, subject_id + "-rework");
        updateAgentStatus(subject_id, "working");
        if (delegate_) {
            delegate_->restoreAgentVisibleStatus(reviewer_id);
        }
        markRelevantSupervisorsDirty(subject_id);
        if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
            auto ws_it = s_.workstreams.find(workstream_id);
            if (ws_it != s_.workstreams.end()) {
                ws_it->second.accepted = false;
                ws_it->second.meta.status = "needs_rework";
                ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
                ws_it->second.meta.latest_reviewer_note = review_text;
            }
        }
        if (delegate_) {
            delegate_->onChatLine(ChatLineRole::Error, "System",
                requester_label_utf8 + " requested revisions before accepting " + subject_label_utf8() + ".");
        }

        // Escalate subworker model if review was rejected
        if (isSubworkerId(subject_id)) {
            maybeEscalateSubworkerModel(subject_id, "review_rejected", state.review_round);
        }
        rebuildInspectionState();
    };

    if (reviewer_id == state.primary_reviewer) {
        state.primary_review = response;
        state.primary_review_complete = true;
        state.primary_wants_revision = responseRequestsRevision(
            response, "decision: approve", "decision: revise");
        if (state.primary_wants_revision) {
            request_rework(displayNameForAgentIdUtf8(reviewer_id), response);
            return;
        }
        if (!state.secondary_reviewer.empty() && !state.secondary_review_complete) {
            updateAgentStatus(subject_id, "awaiting_review");
            updateAgentStatus(state.secondary_reviewer, "reviewing");
            if (delegate_) {
                delegate_->restoreAgentVisibleStatus(state.primary_reviewer);
            }
            markRelevantSupervisorsDirty(subject_id);
            return;
        }
        if (state.secondary_wants_revision) {
            request_rework(displayNameForAgentIdUtf8(state.secondary_reviewer), state.secondary_review);
            return;
        }
        finalize_approved();
        return;
    }

    if (reviewer_id != state.secondary_reviewer) {
        return;
    }

    state.secondary_review = response;
    state.secondary_review_complete = true;
    state.secondary_wants_revision = responseRequestsRevision(
        response, "decision: approve", "decision: revise");
    if (state.secondary_wants_revision) {
        request_rework(displayNameForAgentIdUtf8(reviewer_id), response);
        return;
    }
    if (!state.primary_review_complete) {
        updateAgentStatus(subject_id, "awaiting_review");
        return;
    }
    if (state.primary_wants_revision) {
        request_rework(displayNameForAgentIdUtf8(state.primary_reviewer), state.primary_review);
        return;
    }
    finalize_approved();
}
