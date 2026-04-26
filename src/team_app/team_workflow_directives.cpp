// Phase E2: supervisor-directives slice extracted from team_workflow_controller.cpp.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_prompt_builder.h"
#include "team_types.h"

#include <algorithm>
#include <cstddef>
#include <functional>
#include <string>
#include <vector>

using namespace team_app;

namespace {

// Per-TU duplication (ODR-safe) — these helpers are also defined in
// team_workflow_controller.cpp's anonymous namespace because they remain in use
// from methods that stay in that translation unit.

constexpr std::size_t kMeaningfulSupervisorProgressBytes = 200;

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
    return subject_id + "-review-by-" + reviewer_id + "-round-" + std::to_string(round);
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

int TeamWorkflowController::applySupervisorDirectives(const std::string& supervisor_id,
                                                      const std::string& response,
                                                      const std::vector<std::string>* allowed_targets) {
    if (!delegate_) {
        return 0;
    }

    int applied = 0;
    const std::vector<std::string> default_targets = superviseeIds(supervisor_id);
    const std::vector<std::string>& targets = allowed_targets ? *allowed_targets : default_targets;
    for (const auto& directive : parseSupervisorDirectives(response, targets)) {
        if (directive.mode == SupervisorDirectiveMode::Continue) {
            continue;
        }
        if (s_.worker_finished[directive.worker_id]) {
            continue;
        }
        if (s_.completion_review_states.contains(directive.worker_id) &&
            !delegate_->agentHasActiveOrPendingTurn(directive.worker_id)) {
            if (completionReviewHasEffectiveReviewerTurn(s_, delegate_, directive.worker_id)) {
                delegate_->onChatLine(ChatLineRole::Dim, "System",
                    displayNameForAgentIdUtf8(supervisor_id) + " wanted to redirect " +
                        displayNameForAgentIdUtf8(directive.worker_id) +
                        " but it is awaiting completion review.",
                    true);
                continue;
            }
            clearCompletionReviewTracking(s_, directive.worker_id);
            delegate_->onStateAuditIssue(
                "Cleared Stale Completion Review For Supervisor Redirect",
                "Removed stale completion review ownership from `" + directive.worker_id +
                    "` because " + supervisor_id + " needed to redirect the lane and no effective reviewer turn existed.");
        }

        std::string label = displayNameForAgentIdUtf8(directive.worker_id);
        if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, directive.worker_id)) {
            std::string narrowed = toUtf8(agent->label);
            if (!narrowed.empty()) {
                label = narrowed;
            }
        }

        std::string instruction = directive.instruction;
        if (instruction.empty()) {
            instruction =
                "Stop the current line of work, summarize the concrete progress so far, and finish the smallest useful deliverable for your assignment now.";
        }
        std::string normalized_instruction = normalizeSupervisorInstruction(instruction);
        std::size_t transcript_size = delegate_->agentTranscriptSize(directive.worker_id);
        std::size_t last_size = 0;
        if (auto it = s_.worker_transcript_size_at_redirect.find(directive.worker_id);
            it != s_.worker_transcript_size_at_redirect.end()) {
            last_size = it->second;
        }
        bool made_meaningful_progress =
            transcript_size >= last_size + kMeaningfulSupervisorProgressBytes;
        const std::string current_progress_marker =
            buildWorkerRedirectProgressMarker(directive.worker_id);
        bool made_structural_progress = false;
        if (auto marker_it = s_.worker_progress_marker_at_redirect.find(directive.worker_id);
            marker_it != s_.worker_progress_marker_at_redirect.end() &&
            !marker_it->second.empty()) {
            made_structural_progress = marker_it->second != current_progress_marker;
        }
        if (made_meaningful_progress || made_structural_progress) {
            s_.worker_redirects_without_progress[directive.worker_id] = 0;
        }
        if (s_.worker_redirects_without_progress[directive.worker_id] >= kMaxRedirectsWithoutProgress) {
            updateWorkerLaneState(s_, directive.worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
                lane_state.current_round = std::max(1, 1 + s_.worker_redirects_without_progress[directive.worker_id]);
                lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
                lane_state.convergence_status = "halted";
                lane_state.open_blocker =
                    "Repeated supervisor redirects without meaningful transcript or state progress.";
            });
            delegate_->onChatLine(ChatLineRole::Error, "System",
                displayNameForAgentIdUtf8(supervisor_id) + " wanted to redirect " + label +
                " again, but it has not shown meaningful new output or changed state since the last "
                + std::to_string(kMaxRedirectsWithoutProgress) + " redirects.");
            continue;
        }

        auto snap = delegate_->agentProcessSnapshot(directive.worker_id);
        if (snap.exists && snap.uses_exec_transport && snap.awaiting_response) {
            delegate_->interruptActiveAgentRun(directive.worker_id,
                "Supervisor " + supervisor_id + " redirected this worker.");
        }

        bool needs_subplan_revision = false;
        if (isPrimaryWorkerId(directive.worker_id)) {
            auto state_it = s_.worker_subplan_states.find(directive.worker_id);
            needs_subplan_revision = state_it != s_.worker_subplan_states.end() &&
                !state_it->second.subworkers_launched &&
                !state_it->second.synthesis_started &&
                !s_.worker_finished[directive.worker_id];
            if (needs_subplan_revision && supervisorInstructionRequestsSubworkerLaunch(instruction)) {
                ReviewDecision erasmus_decision = parseReviewDecision(
                    state_it->second.erasmus_review, "decision: approve", "decision: revise");
                ReviewDecision fenrus_decision = parseReviewDecision(
                    state_it->second.fenrus_review, "decision: approve", "decision: revise");
                if (erasmus_decision == ReviewDecision::Approve &&
                    fenrus_decision == ReviewDecision::Approve) {
                    launchSubworkersFor(directive.worker_id);
                    delegate_->onChatLine(
                        ChatLineRole::Dim,
                        "System",
                        displayNameForAgentIdUtf8(supervisor_id) + " launched the approved subworkers for " +
                            label + ".",
                        true);
                    ++applied;
                    continue;
                }
            }
        }

        if (needs_subplan_revision) {
            auto& state = s_.worker_subplan_states[directive.worker_id];
            std::string revise_prompt =
                "Supervisor correction from " + supervisor_id + " inside Wizard Team App.\n\n"
                "Your current worker execution structure is not approved yet. Revise it instead of executing the task.\n"
                "Use either `EXECUTION_MODE: DIRECT` with a short execution outline, or `SUBWORKER_COUNT: <1-3>` followed by that many concrete subworker sections.\n"
                "Apply this corrective instruction exactly:\n" + instruction + "\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + state.assignment + "\n\n"
                "Current sub-plan:\n" + state.plan +
                buildLaneStateBlockForWorker(s_, directive.worker_id) +
                "\n\nReturn only the revised execution structure in this response. Do not execute the task yet.";
            routePromptToAgent(directive.worker_id, revise_prompt, true,
                               directive.worker_id + "-plan-revise-supervisor");
            updateWorkerLaneState(s_, directive.worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
                lane_state.current_round = std::min(3, std::max(2, lane_state.current_round + 1));
                lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
                lane_state.convergence_status = "needs_rework";
                lane_state.open_blocker = instruction;
            });
            updateAgentStatus(directive.worker_id, "planning");
            syncWorkstreamStatus(directive.worker_id, "needs_rework",
                                 "supervisor redirected the worker execution contract");
        } else {
            std::string corrective_prompt =
                "Supervisor correction from " + supervisor_id + " inside Wizard Team App.\n\n"
                "Your previous run was interrupted because the team lead wants a more direct course.\n"
                "Follow this replacement instruction exactly:\n" + instruction + "\n\n"
                + buildOriginalTaskBlock(s_) +
                buildLaneStateBlockForWorker(s_, directive.worker_id) +
                "\n\nReport only the concrete result you directly completed and verified after following this corrected direction.";

            routePromptToAgent(directive.worker_id, corrective_prompt, true,
                               directive.worker_id + "-redirect");
            updateWorkerLaneState(s_, directive.worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
                lane_state.current_round = std::min(3, std::max(2, lane_state.current_round + 1));
                lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
                lane_state.convergence_status = "needs_rework";
                lane_state.open_blocker = instruction;
            });
            if (isPrimaryWorkerId(directive.worker_id)) {
                updateAgentStatus(directive.worker_id, "supervising");
                syncWorkstreamStatus(directive.worker_id, "working",
                                     "supervisor redirected the live workstream");
            } else {
                updateAgentStatus(directive.worker_id, "working");
            }
        }
        ++s_.worker_redirects_without_progress[directive.worker_id];
        s_.worker_transcript_size_at_redirect[directive.worker_id] = transcript_size;
        s_.worker_progress_marker_at_redirect[directive.worker_id] =
            buildWorkerRedirectProgressMarker(directive.worker_id);
        s_.worker_last_redirect_instruction[directive.worker_id] = normalized_instruction;
        deactivateActiveInterventionsForAgent(
            directive.worker_id, "superseded by new supervisor intervention");
        appendIntervention(
            supervisor_id,
            workstreamIdForAgent(directive.worker_id).empty() ? directive.worker_id : workstreamIdForAgent(directive.worker_id),
            directive.worker_id,
            directive.mode == SupervisorDirectiveMode::Stop ? "pause" : "redirect",
            instruction,
            "supervisor intervention applied to this branch",
            directive.mode == SupervisorDirectiveMode::Stop,
            80,
            true);
        ++applied;

        std::string message;
        if (needs_subplan_revision) {
            if (directive.mode == SupervisorDirectiveMode::Stop) {
                message = displayNameForAgentIdUtf8(supervisor_id) + " sent " + label + " back for sub-plan revision.";
            } else {
                message = displayNameForAgentIdUtf8(supervisor_id) + " redirected " + label + "'s sub-plan.";
            }
        } else {
            std::string action = directive.mode == SupervisorDirectiveMode::Stop ? "stopped and restarted" : "redirected";
            message = displayNameForAgentIdUtf8(supervisor_id) + " " + action + " " + label + ".";
        }
        delegate_->onChatLine(ChatLineRole::Dim, "System", message, needs_subplan_revision);
    }
    rebuildInspectionState();
    return applied;
}
