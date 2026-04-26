// Platform-neutral workflow controller — oversight and supervision helpers.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_types.h"

#include <algorithm>
#include <cstddef>
#include <sstream>
#include <string>
#include <vector>

using namespace team_app;

std::string TeamWorkflowController::buildLeaderSupervisionProgressMarker(
    const std::string& leader_id) const {
    if (!isLeaderId(leader_id)) {
        return {};
    }

    std::ostringstream marker;
    marker << "phase=" << currentPhaseLabel()
           << ";workers_done=" << s_.workers_done
           << ";plan_pending=" << (s_.plan_review_pending ? 1 : 0)
           << ";synthesis=" << s_.synthesis_result.size()
           << ";validation=" << s_.validation_result.size();

    auto append_subject = [&](const std::string& subject_id) {
        bool finished = false;
        if (auto finished_it = s_.worker_finished.find(subject_id);
            finished_it != s_.worker_finished.end()) {
            finished = finished_it->second;
        }
        marker << ";" << subject_id
               << ":done=" << (finished ? 1 : 0)
               << ":resume=" << (hasPendingResume(subject_id) ? 1 : 0)
               << ":transcript=" << delegate_->agentTranscriptSize(subject_id);
        if (auto completed_it = s_.last_completed_response.find(subject_id);
            completed_it != s_.last_completed_response.end()) {
            marker << ":result=" << completed_it->second.size();
        }
        if (auto review_it = s_.completion_review_states.find(subject_id);
            review_it != s_.completion_review_states.end()) {
            const auto& review = review_it->second;
            marker << ":primary=" << (review.primary_review_complete ? 1 : 0)
                   << ":primary_revise=" << (review.primary_wants_revision ? 1 : 0)
                   << ":secondary=" << (review.secondary_review_complete ? 1 : 0)
                   << ":secondary_revise=" << (review.secondary_wants_revision ? 1 : 0);
        }
        if (auto subplan_it = s_.worker_subplan_states.find(subject_id);
            subplan_it != s_.worker_subplan_states.end()) {
            const auto& subplan = subplan_it->second;
            marker << ":plan=" << subplan.plan.size()
                   << ":launch=" << (subplan.subworkers_launched ? 1 : 0)
                   << ":synth=" << (subplan.synthesis_started ? 1 : 0)
                   << ":er=" << (subplan.erasmus_review_complete ? 1 : 0)
                   << ":fr=" << (subplan.fenrus_review_complete ? 1 : 0)
                   << ":er_revise=" << (subplan.erasmus_wants_revision ? 1 : 0)
                   << ":fr_revise=" << (subplan.fenrus_wants_revision ? 1 : 0);
        }
    };

    for (const auto& subject_id : superviseeIds(leader_id)) {
        append_subject(subject_id);
    }
    if (s_.phase == Phase::Planning || s_.phase == Phase::Synthesis ||
        s_.phase == Phase::Validation) {
        marker << ";erasmus_history=" << s_.erasmus_history.size()
               << ";fenrus_history=" << s_.fenrus_history.size();
    }
    return marker.str();
}

std::string TeamWorkflowController::buildWorkerRedirectProgressMarker(
    const std::string& worker_id) const {
    std::ostringstream marker;
    marker << "agent=" << worker_id
           << ";derived="
           << (delegate_ ? delegate_->agentDerivedVisibleStatus(worker_id) : std::string{})
           << ";pending=" << (hasPendingResume(worker_id) ? 1 : 0)
           << ";active="
           << (delegate_ && delegate_->agentHasActiveOrPendingTurn(worker_id) ? 1 : 0)
           << ";finished="
           << (s_.worker_finished.contains(worker_id) && s_.worker_finished.at(worker_id) ? 1 : 0);

    if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, worker_id)) {
        marker << ";tree=" << agent->status
               << ";children=" << agent->children.size();
        std::size_t done_children = 0;
        for (const auto& child : agent->children) {
            auto done_it = s_.worker_finished.find(child.id);
            if (done_it != s_.worker_finished.end() && done_it->second) {
                ++done_children;
            }
        }
        marker << ";done_children=" << done_children;
    }

    if (delegate_) {
        const auto snap = delegate_->agentProcessSnapshot(worker_id);
        marker << ";awaiting=" << (snap.awaiting_response ? 1 : 0)
               << ";server_wait=" << (snap.waiting_for_server_reply ? 1 : 0)
               << ";tag=" << snap.active_task_tag;
    }

    if (auto review_it = s_.completion_review_states.find(worker_id);
        review_it != s_.completion_review_states.end()) {
        const auto& review = review_it->second;
        marker << ";primary=" << review.primary_reviewer
               << ";primary_done=" << (review.primary_review_complete ? 1 : 0)
               << ";primary_revise=" << (review.primary_wants_revision ? 1 : 0)
               << ";secondary=" << review.secondary_reviewer
               << ";secondary_done=" << (review.secondary_review_complete ? 1 : 0)
               << ";secondary_revise=" << (review.secondary_wants_revision ? 1 : 0);
    }

    if (auto subplan_it = s_.worker_subplan_states.find(worker_id);
        subplan_it != s_.worker_subplan_states.end()) {
        const auto& subplan = subplan_it->second;
        marker << ";subplan=" << subplan.plan.size()
               << ";planned_children=" << subplan.planned_subworker_count
               << ";launch=" << (subplan.subworkers_launched ? 1 : 0)
               << ";synth=" << (subplan.synthesis_started ? 1 : 0)
               << ";er=" << (subplan.erasmus_review_complete ? 1 : 0)
               << ";fr=" << (subplan.fenrus_review_complete ? 1 : 0)
               << ";er_revise=" << (subplan.erasmus_wants_revision ? 1 : 0)
               << ";fr_revise=" << (subplan.fenrus_wants_revision ? 1 : 0)
               << ";direct=" << (subplan.execute_directly ? 1 : 0);
    }

    return marker.str();
}

bool TeamWorkflowController::runOversight(bool forced) {
    if (!delegate_) {
        return false;
    }

    std::string supervisor_id;
    bool needs_supervision = forced;
    unsigned long long now_tick = delegate_->currentTickMs();
    const unsigned long long dirty_debounce_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_SUPERVISION_DEBOUNCE_MS", 2500ULL);

    auto supervisor_available = [&](const std::string& candidate_id) {
        if (candidate_id.empty() || hasPendingResume(candidate_id)) {
            return false;
        }
        auto snap = delegate_->agentProcessSnapshot(candidate_id);
        if (snap.exists && snap.awaiting_response) {
            return false;
        }
        return true;
    };
    auto dirty_ready = [&](const std::string& candidate_id) {
        auto it = s_.supervisor_dirty_since_tick.find(candidate_id);
        if (it == s_.supervisor_dirty_since_tick.end()) {
            return false;
        }
        return now_tick <= it->second || now_tick - it->second >= dirty_debounce_ms;
    };
    auto dirty_tick = [&](const std::string& candidate_id) {
        auto it = s_.supervisor_dirty_since_tick.find(candidate_id);
        return it == s_.supervisor_dirty_since_tick.end() ? 0ULL : it->second;
    };
    auto has_blocking_completion_review = [&]() {
        for (const auto& [subject_id, state] : s_.completion_review_states) {
            auto finished_it = s_.worker_finished.find(subject_id);
            const bool finished = finished_it != s_.worker_finished.end() && finished_it->second;
            if (finished) {
                continue;
            }
            if (!state.primary_review_complete ||
                (state.primary_review_complete &&
                 !state.primary_wants_revision &&
                 !state.secondary_reviewer.empty() &&
                 !state.secondary_review_complete)) {
                return true;
            }
        }
        return false;
    };

    if (s_.phase == Phase::Execution) {
        if (has_blocking_completion_review()) {
            return false;
        }
        if (!forced && s_.workers_done >= s_.active_worker_count) {
            return false;
        }

        std::vector<std::string> supervisors = executionSupervisorIds();
        if (supervisors.empty()) {
            return false;
        }

        if (!needs_supervision) {
            needs_supervision = (s_.oversight_round == 0);
            for (const auto& current_supervisor : supervisors) {
                for (const auto& child_id : superviseeIds(current_supervisor)) {
                    auto finished_it = s_.worker_finished.find(child_id);
                    if (finished_it != s_.worker_finished.end() && finished_it->second) {
                        continue;
                    }
                    if (delegate_->agentNeedsRecoveryAttention(child_id)) {
                        needs_supervision = true;
                        break;
                    }
                }
                if (needs_supervision) {
                    break;
                }
            }
        }
        if (!needs_supervision) {
            for (const auto& candidate : supervisors) {
                if (dirty_ready(candidate)) {
                    needs_supervision = true;
                    break;
                }
            }
        }
        std::vector<std::string> ordered_supervisors = supervisors;
        if (forced) {
            std::stable_sort(
                ordered_supervisors.begin(),
                ordered_supervisors.end(),
                [this](const std::string& lhs, const std::string& rhs) {
                    int lhs_recoveries = 0;
                    if (auto it = s_.agent_stall_recovery_count.find(lhs); it != s_.agent_stall_recovery_count.end()) {
                        lhs_recoveries = it->second;
                    }
                    int rhs_recoveries = 0;
                    if (auto it = s_.agent_stall_recovery_count.find(rhs); it != s_.agent_stall_recovery_count.end()) {
                        rhs_recoveries = it->second;
                    }
                    return lhs_recoveries > rhs_recoveries;
                });
        } else if (std::any_of(ordered_supervisors.begin(), ordered_supervisors.end(), dirty_ready)) {
            std::stable_sort(
                ordered_supervisors.begin(),
                ordered_supervisors.end(),
                [&](const std::string& lhs, const std::string& rhs) {
                    bool lhs_dirty = dirty_ready(lhs);
                    bool rhs_dirty = dirty_ready(rhs);
                    if (lhs_dirty != rhs_dirty) {
                        return lhs_dirty;
                    }
                    unsigned long long lhs_tick = dirty_tick(lhs);
                    unsigned long long rhs_tick = dirty_tick(rhs);
                    if (lhs_tick != rhs_tick) {
                        return lhs_tick < rhs_tick;
                    }
                    return false;
                });
        } else {
            std::size_t start_index =
                static_cast<std::size_t>(s_.oversight_round % static_cast<int>(ordered_supervisors.size()));
            std::rotate(
                ordered_supervisors.begin(),
                ordered_supervisors.begin() + static_cast<std::ptrdiff_t>(start_index),
                ordered_supervisors.end());
        }
        for (const auto& candidate : ordered_supervisors) {
            if (supervisor_available(candidate)) {
                supervisor_id = candidate;
                break;
            }
        }
    } else if (s_.phase == Phase::Synthesis) {
        std::string synth_id = synthesisAgentId();
        std::string reviewer_id = peerLeaderId(synth_id);
        if (!needs_supervision) {
            needs_supervision =
                s_.oversight_round == 0 || delegate_->agentNeedsRecoveryAttention(synth_id) || dirty_ready(reviewer_id);
        }
        if (supervisor_available(reviewer_id)) {
            supervisor_id = reviewer_id;
        }
    } else if (s_.phase == Phase::Validation) {
        std::string validation_id = validationAgentId();
        std::string reviewer_id = peerLeaderId(validation_id);
        if (!needs_supervision) {
            needs_supervision =
                s_.oversight_round == 0 || delegate_->agentNeedsRecoveryAttention(validation_id) || dirty_ready(reviewer_id);
        }
        if (supervisor_available(reviewer_id)) {
            supervisor_id = reviewer_id;
        }
    } else {
        return false;
    }

    if (!needs_supervision || supervisor_id.empty()) {
        return false;
    }

    routePromptToAgent(supervisor_id, delegate_->buildOversightPromptFor(supervisor_id), false,
        "oversight-" + supervisor_id);
    s_.supervisor_dirty_since_tick.erase(supervisor_id);
    updateAgentStatus(supervisor_id,
        isLeaderId(supervisor_id) ? leaderBaselineStatus(supervisor_id) : "supervising");
    ++s_.oversight_round;
    return true;
}
