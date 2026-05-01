// Platform-neutral workflow controller — oversight and supervision helpers.

#include "team_workflow_controller.h"

#include "managed_terminal_semantics.h"
#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_types.h"

#include <algorithm>
#include <cstddef>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

using namespace team_app;

namespace {

constexpr unsigned long long kStalledRunRecoveryIdleMs = 120000;
constexpr unsigned long long kStalledRunRecoveryRuntimeMs = 480000;
constexpr unsigned long long kSoftNudgeIdleMs = 60000;
constexpr unsigned long long kSoftNudgeRuntimeMs = 60000;
constexpr unsigned long long kServerWaitRecoveryMs = 1800000;
constexpr unsigned long long kLeaderServerWaitRecoveryMs = 600000;
constexpr unsigned long long kStalledRunRecoveryCooldownMs = 30000;
constexpr unsigned long long kArtifactRecoveryServerWaitMs = 60000;
constexpr int kMaxStallRecoveriesWithoutProgress = 1;
constexpr int kMaxSoftNudgesWithoutProgress = 1;

}  // namespace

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

// ── Stall recovery (Step 5g) ─────────────────────────────────────

void TeamWorkflowController::recoverStalledAgents() {
    if (s_.phase == Phase::Idle || s_.phase == Phase::Complete) {
        return;
    }

    const unsigned long long idle_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_STALLED_IDLE_MS", kStalledRunRecoveryIdleMs);
    const unsigned long long runtime_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_STALLED_RUNTIME_MS", kStalledRunRecoveryRuntimeMs);
    const unsigned long long soft_nudge_idle_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SOFT_NUDGE_IDLE_MS",
        std::min(kSoftNudgeIdleMs, kStalledRunRecoveryIdleMs));
    const unsigned long long soft_nudge_runtime_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SOFT_NUDGE_RUNTIME_MS",
        std::min(kSoftNudgeRuntimeMs, kStalledRunRecoveryIdleMs));
    const unsigned long long server_wait_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS", kServerWaitRecoveryMs);
    const unsigned long long leader_server_wait_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_LEADER_SERVER_WAIT_RECOVERY_MS", kLeaderServerWaitRecoveryMs);
    const unsigned long long artifact_recovery_server_wait_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_ARTIFACT_RECOVERY_SERVER_WAIT_MS", kArtifactRecoveryServerWaitMs);
    const unsigned long long shared_file_artifact_recovery_server_wait_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SHARED_FILE_ARTIFACT_RECOVERY_SERVER_WAIT_MS",
        std::min<unsigned long long>(artifact_recovery_server_wait_ms, 15000ULL));
    const unsigned long long cooldown_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS", kStalledRunRecoveryCooldownMs);
    const unsigned long long soft_nudge_cooldown_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SOFT_NUDGE_COOLDOWN_MS", kStalledRunRecoveryCooldownMs);
    const double max_cpu_percent =
        envDoubleOrDefault("WIZARD_TEAM_APP_STALLED_CPU_MAX_PERCENT", 1.0);
    const int max_recoveries_without_progress = std::max(
        0, static_cast<int>(envUnsignedLongLongOrDefault(
            "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS",
            static_cast<unsigned long long>(kMaxStallRecoveriesWithoutProgress))));
    const int max_soft_nudges_without_progress = std::max(
        0, static_cast<int>(envUnsignedLongLongOrDefault(
            "WIZARD_TEAM_APP_MAX_SOFT_NUDGES_WITHOUT_PROGRESS",
            static_cast<unsigned long long>(kMaxSoftNudgesWithoutProgress))));

    const unsigned long long now_tick = delegate_->currentTickMs();
    bool recovered_any = false;

    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }

        const std::string& agent_id = agent->id;
        const auto clear_soft_nudge_state = [&]() {
            s_.agent_last_soft_nudge_tick.erase(agent_id);
            s_.agent_soft_nudge_output_size.erase(agent_id);
            s_.agent_soft_nudge_count.erase(agent_id);
            s_.agent_soft_nudge_scope.erase(agent_id);
            s_.agent_soft_nudge_progress_marker.erase(agent_id);
        };
        auto snap = delegate_->agentProcessSnapshot(agent_id);
        const auto managed = delegate_->agentManagedTerminalSnapshot(agent_id);
        const bool managed_prompt_blocked = managedTerminalIsPromptBlocked(managed);
        const bool managed_plan_mode = managedTerminalIsPlanMode(managed);
        const bool managed_trust_prompt = managedTerminalTrustRecoveryEligible(managed);
        const std::string managed_trust_marker =
            managed.managed_session_id.empty() ? agent_id : managed.managed_session_id;
        if (!snap.exists || snap.is_done) {
            s_.agent_last_stall_recovery_tick.erase(agent_id);
            s_.agent_stall_output_size.erase(agent_id);
            s_.agent_stall_recovery_count.erase(agent_id);
            s_.agent_stall_recovery_scope.erase(agent_id);
            s_.agent_stall_progress_marker.erase(agent_id);
            s_.agent_trust_recovery_marker.erase(agent_id);
            clear_soft_nudge_state();
            continue;
        }

        if (!snap.uses_exec_transport && snap.backend_is_legacy_pipe) {
            const unsigned long long run_ms = snap.run_ms;
            const unsigned long long idle_ms = snap.idle_ms;
            if (run_ms >= runtime_threshold_ms && idle_ms >= idle_threshold_ms) {
                auto last_tick_it = s_.agent_last_stall_recovery_tick.find(agent_id);
                if (last_tick_it != s_.agent_last_stall_recovery_tick.end() &&
                    (now_tick - last_tick_it->second) < cooldown_ms) {
                    continue;
                }
                int recovery_count = 0;
                if (auto it = s_.agent_stall_recovery_count.find(agent_id);
                    it != s_.agent_stall_recovery_count.end()) {
                    recovery_count = it->second;
                }
                if (recovery_count >= max_recoveries_without_progress) {
                    continue;
                }
                std::string reason = "legacy pipe stalled: no output for " +
                    std::to_string(idle_ms / 1000) + "s, runtime " +
                    std::to_string(run_ms / 1000) + "s";
                if (delegate_->abortStalledAgent(agent_id, reason)) {
                    s_.agent_last_stall_recovery_tick[agent_id] = now_tick;
                    s_.agent_stall_recovery_count[agent_id] = recovery_count + 1;
                    std::string label = agent->label.empty()
                        ? displayNameForAgentIdUtf8(agent_id) : toUtf8(agent->label);
                    delegate_->onChatLine(
                        ChatLineRole::Error, "System",
                        "Health watchdog killed stalled legacy pipe process for " + label + ".");
                    recovered_any = true;
                }
            }
            continue;
        }

        if (!snap.uses_exec_transport) {
            s_.agent_last_stall_recovery_tick.erase(agent_id);
            s_.agent_stall_output_size.erase(agent_id);
            s_.agent_stall_recovery_count.erase(agent_id);
            s_.agent_stall_recovery_scope.erase(agent_id);
            s_.agent_stall_progress_marker.erase(agent_id);
            s_.agent_trust_recovery_marker.erase(agent_id);
            clear_soft_nudge_state();
            continue;
        }

        if (hasPendingResume(agent_id)) {
            clear_soft_nudge_state();
            continue;
        }

        if (managed_trust_prompt) {
            const auto trust_marker_it = s_.agent_trust_recovery_marker.find(agent_id);
            const bool trust_already_requested =
                trust_marker_it != s_.agent_trust_recovery_marker.end() &&
                trust_marker_it->second == managed_trust_marker;
            if (!trust_already_requested) {
                const std::string trust_cwd =
                    !trimCopy(s_.pending_trust_project).empty()
                        ? s_.pending_trust_project
                        : s_.target_project_path;
                if (!trimCopy(trust_cwd).empty()) {
                    s_.agent_trust_recovery_marker[agent_id] = managed_trust_marker;
                    const bool trust_ok = delegate_->requestProjectTrust(trust_cwd);
                    std::string label = agent->label.empty()
                        ? displayNameForAgentIdUtf8(agent_id) : toUtf8(agent->label);
                    delegate_->onChatLine(
                        trust_ok ? ChatLineRole::Dim : ChatLineRole::Error,
                        "System",
                        (trust_ok ? "Requested project trust recovery for "
                                  : "Trust recovery request failed for ") +
                            label + ".");
                    recovered_any = recovered_any || trust_ok;
                }
            }
        } else {
            s_.agent_trust_recovery_marker.erase(agent_id);
        }

        const bool leader_oversight_scope =
            isLeaderId(agent_id) && startsWith(snap.active_task_tag, "oversight-");
        const bool phase_gate_scope =
            isLeaderId(agent_id) &&
            (s_.phase == Phase::Planning ||
             s_.phase == Phase::Synthesis ||
             s_.phase == Phase::Validation);
        const std::string progress_marker =
            leader_oversight_scope ? buildLeaderSupervisionProgressMarker(agent_id) : std::string{};
        const bool tracked_leader_scope =
            s_.agent_stall_recovery_scope.find(agent_id) != s_.agent_stall_recovery_scope.end() &&
            s_.agent_stall_recovery_scope[agent_id] == "leader-oversight";
        bool recovered_progress = false;
        if (tracked_leader_scope) {
            auto marker_it = s_.agent_stall_progress_marker.find(agent_id);
            if (marker_it != s_.agent_stall_progress_marker.end()) {
                std::string current_marker = progress_marker.empty()
                    ? buildLeaderSupervisionProgressMarker(agent_id)
                    : progress_marker;
                recovered_progress = marker_it->second != current_marker;
            }
        }
        const bool tracked_soft_nudge_leader_scope =
            s_.agent_soft_nudge_scope.find(agent_id) != s_.agent_soft_nudge_scope.end() &&
            s_.agent_soft_nudge_scope[agent_id] == "leader-oversight";
        bool recovered_soft_nudge_progress = false;
        if (tracked_soft_nudge_leader_scope) {
            auto marker_it = s_.agent_soft_nudge_progress_marker.find(agent_id);
            if (marker_it != s_.agent_soft_nudge_progress_marker.end()) {
                std::string current_marker = progress_marker.empty()
                    ? buildLeaderSupervisionProgressMarker(agent_id)
                    : progress_marker;
                recovered_soft_nudge_progress = marker_it->second != current_marker;
            }
        }

        if (!snap.awaiting_response && !managed_prompt_blocked && !managed_plan_mode) {
            const std::size_t output_size = snap.meaningful_output_size;
            auto size_it = s_.agent_stall_output_size.find(agent_id);
            auto soft_nudge_size_it = s_.agent_soft_nudge_output_size.find(agent_id);
            if (recovered_progress ||
                (size_it != s_.agent_stall_output_size.end() && output_size > size_it->second &&
                 !tracked_leader_scope)) {
                if (size_it != s_.agent_stall_output_size.end()) {
                    s_.agent_stall_output_size.erase(size_it);
                }
                s_.agent_stall_recovery_count.erase(agent_id);
                s_.agent_stall_recovery_scope.erase(agent_id);
                s_.agent_stall_progress_marker.erase(agent_id);
            }
            if (recovered_soft_nudge_progress ||
                (soft_nudge_size_it != s_.agent_soft_nudge_output_size.end() &&
                 output_size > soft_nudge_size_it->second &&
                 !tracked_soft_nudge_leader_scope)) {
                clear_soft_nudge_state();
            }
            s_.agent_last_stall_recovery_tick.erase(agent_id);
            continue;
        }

        const bool serial_shared_file_worker_scope =
            isPrimaryWorkerId(agent_id) &&
            isExplicitSerialSharedFileContributionTask(s_) &&
            !s_.worker_finished[agent_id] &&
            !s_.last_completed_response.contains(agent_id) &&
            !s_.completion_review_states.contains(agent_id);
        const bool exact_command_worker_scope =
            isPrimaryWorkerId(agent_id) &&
            isExactCommandOperationalTask(s_) &&
            !s_.worker_finished[agent_id] &&
            !s_.last_completed_response.contains(agent_id) &&
            !s_.completion_review_states.contains(agent_id);
        const unsigned long long idle_ms = snap.idle_ms;
        const unsigned long long run_ms = snap.run_ms;
        const unsigned long long server_wait_ms = snap.server_wait_ms;
        const bool server_waiting = snap.waiting_for_server_reply;
        if (exact_command_worker_scope) {
            auto subplan_it = s_.worker_subplan_states.find(agent_id);
            if (subplan_it != s_.worker_subplan_states.end() &&
                subplan_it->second.execute_directly &&
                !subplan_it->second.subworkers_launched &&
                !subplan_it->second.synthesis_started) {
                if (auto recovered = buildRecoveredWorkerResultFromArtifact(
                        s_, agent_id, subplan_it->second, server_wait_ms)) {
                    (void)delegate_->abortStalledAgent(
                        agent_id,
                        "completed exact-command artifact recovered from artifact while worker turn was still active");
                    handleCompletedPrompt(
                        agent_id,
                        agent_id + "-task-artifact-recovery",
                        *recovered);
                    delegate_->onRunLogEvent("exact_command_active_artifact_worker_recovered", agent_id);
                    recovered_any = true;
                    continue;
                }
            }
        }
        if (serial_shared_file_worker_scope &&
            buildRecoveredSharedFileContributionResultFromArtifact(s_, agent_id)) {
            (void)delegate_->abortStalledAgent(
                agent_id,
                "completed shared-file contribution recovered from artifact while worker turn was still active");
            if (promoteSerialSharedFileAcceptanceIfReady(
                    agent_id,
                    "Team App verified the shared-file artifact while the worker turn was still active and accepted the serial lane",
                    "serial_shared_file_active_artifact_accepted")) {
                delegate_->onRunLogEvent("shared_file_active_artifact_worker_recovered", agent_id);
                recovered_any = true;
                continue;
            }
        }
        unsigned long long effective_server_wait_threshold_ms = server_wait_threshold_ms;
        if (isLeaderId(agent_id)) {
            effective_server_wait_threshold_ms =
                std::min(effective_server_wait_threshold_ms, leader_server_wait_threshold_ms);
        }
        const double cpu_percent = delegate_->agentCpuUsagePercent(agent_id);
        bool stalled = false;
        if (managed_prompt_blocked || managed_plan_mode) {
            stalled = false;
        } else if (server_waiting) {
            stalled = idle_ms >= idle_threshold_ms &&
                server_wait_ms >= effective_server_wait_threshold_ms;
        } else {
            stalled = idle_ms >= idle_threshold_ms &&
                run_ms >= runtime_threshold_ms &&
                (serial_shared_file_worker_scope || phase_gate_scope ||
                 cpu_percent <= max_cpu_percent);
        }
        const bool soft_nudge_due =
            !managed_prompt_blocked &&
            !server_waiting &&
            idle_ms >= soft_nudge_idle_ms &&
            run_ms >= soft_nudge_runtime_ms &&
            (serial_shared_file_worker_scope || phase_gate_scope ||
             managed_plan_mode || cpu_percent <= max_cpu_percent);
        if (server_waiting &&
            server_wait_ms >= artifact_recovery_server_wait_ms &&
            isPrimaryWorkerId(agent_id) &&
            !s_.worker_finished[agent_id] &&
            !s_.last_completed_response.contains(agent_id) &&
            !s_.completion_review_states.contains(agent_id)) {
            auto subplan_it = s_.worker_subplan_states.find(agent_id);
            if (subplan_it != s_.worker_subplan_states.end() &&
                subplan_it->second.execute_directly &&
                !subplan_it->second.subworkers_launched &&
                !subplan_it->second.synthesis_started) {
                if (auto recovered = buildRecoveredWorkerResultFromArtifact(
                        s_, agent_id, subplan_it->second, server_wait_ms)) {
                    (void)delegate_->abortStalledAgent(
                        agent_id,
                        "completed artifact recovered while Codex reply was stalled");
                    handleCompletedPrompt(
                        agent_id,
                        agent_id + "-task-artifact-recovery",
                        *recovered);
                    delegate_->onRunLogEvent("artifact_worker_recovered", agent_id);
                    recovered_any = true;
                    continue;
                }
            }
        }
        if (server_waiting &&
            server_wait_ms >= shared_file_artifact_recovery_server_wait_ms &&
            serial_shared_file_worker_scope) {
            if (auto recovered = buildRecoveredSharedFileContributionResultFromArtifact(s_, agent_id)) {
                (void)delegate_->abortStalledAgent(
                    agent_id,
                    "completed shared-file contribution recovered while Codex reply was stalled");
                handleCompletedPrompt(
                    agent_id,
                    agent_id + "-task-artifact-recovery",
                    *recovered);
                delegate_->onRunLogEvent("shared_file_artifact_worker_recovered", agent_id);
                recovered_any = true;
                continue;
            }
        }
        const std::size_t output_size = snap.meaningful_output_size;
        auto soft_nudge_size_it = s_.agent_soft_nudge_output_size.find(agent_id);
        if (soft_nudge_size_it != s_.agent_soft_nudge_output_size.end() &&
            output_size > soft_nudge_size_it->second &&
            !tracked_soft_nudge_leader_scope) {
            soft_nudge_size_it->second = output_size;
            s_.agent_soft_nudge_count[agent_id] = 0;
        }

        if (soft_nudge_due) {
            int soft_nudge_count = s_.agent_soft_nudge_count[agent_id];
            auto nudge_tick_it = s_.agent_last_soft_nudge_tick.find(agent_id);
            const bool soft_nudge_cooldown_active =
                nudge_tick_it != s_.agent_last_soft_nudge_tick.end() &&
                now_tick > nudge_tick_it->second &&
                now_tick - nudge_tick_it->second < soft_nudge_cooldown_ms;
            if (soft_nudge_count < max_soft_nudges_without_progress &&
                !soft_nudge_cooldown_active) {
                std::ostringstream nudge_reason;
                if (managed_plan_mode) {
                    nudge_reason << "managed terminal stayed in plan mode for "
                                 << (idle_ms / 1000ULL) << "s";
                } else {
                    nudge_reason << "soft nudger after " << (idle_ms / 1000ULL)
                                 << "s without meaningful output";
                }
                const std::string nudge_prompt = chooseClaudeStuckNudge(managed);
                if (delegate_->nudgeStalledAgent(
                        agent_id,
                        nudge_prompt,
                        nextTag(agent_id + "-soft-nudge"),
                        nudge_reason.str())) {
                    s_.agent_last_soft_nudge_tick[agent_id] = now_tick;
                    s_.agent_soft_nudge_output_size[agent_id] = output_size;
                    s_.agent_soft_nudge_count[agent_id] = soft_nudge_count + 1;
                    s_.agent_soft_nudge_scope[agent_id] =
                        leader_oversight_scope ? "leader-oversight" : "";
                    if (leader_oversight_scope) {
                        s_.agent_soft_nudge_progress_marker[agent_id] = progress_marker;
                    } else {
                        s_.agent_soft_nudge_progress_marker.erase(agent_id);
                    }
                    std::string label = agent->label.empty()
                        ? displayNameForAgentIdUtf8(agent_id) : toUtf8(agent->label);
                    delegate_->onChatLine(
                        ChatLineRole::Dim, "System",
                        "Soft nudger pinged stalled work for " + label + ".");
                    delegate_->onRunLogEvent(
                        "soft_nudge_fired",
                        agent_id + " prompt=\"" + nudge_prompt + "\" " + nudge_reason.str());
                    continue;
                }
            }
        }
        if (!stalled) {
            auto size_it = s_.agent_stall_output_size.find(agent_id);
            if (recovered_progress ||
                (size_it != s_.agent_stall_output_size.end() && output_size > size_it->second &&
                 !tracked_leader_scope)) {
                if (size_it != s_.agent_stall_output_size.end()) {
                    s_.agent_stall_output_size.erase(size_it);
                }
                s_.agent_stall_recovery_count.erase(agent_id);
                s_.agent_stall_recovery_scope.erase(agent_id);
                s_.agent_stall_progress_marker.erase(agent_id);
            }
            if (recovered_soft_nudge_progress ||
                (soft_nudge_size_it != s_.agent_soft_nudge_output_size.end() &&
                 output_size > soft_nudge_size_it->second &&
                 !tracked_soft_nudge_leader_scope)) {
                clear_soft_nudge_state();
            }
            s_.agent_last_stall_recovery_tick.erase(agent_id);
            continue;
        }

        auto size_it = s_.agent_stall_output_size.find(agent_id);
        if (size_it != s_.agent_stall_output_size.end() && output_size > size_it->second &&
            !tracked_leader_scope) {
            size_it->second = output_size;
            s_.agent_stall_recovery_count[agent_id] = 0;
        }

        int recovery_count = s_.agent_stall_recovery_count[agent_id];
        if (recovery_count >= max_recoveries_without_progress) {
            s_.agent_last_stall_recovery_tick[agent_id] = now_tick;
            continue;
        }

        auto cooldown_it = s_.agent_last_stall_recovery_tick.find(agent_id);
        if (cooldown_it != s_.agent_last_stall_recovery_tick.end() &&
            now_tick > cooldown_it->second &&
            now_tick - cooldown_it->second < cooldown_ms) {
            continue;
        }

        std::ostringstream reason;
        if (server_waiting) {
            reason << "request already accepted by Codex; waiting for server reply for "
                   << (server_wait_ms / 1000ULL) << "s with no new protocol output";
            if (isLeaderId(agent_id) &&
                effective_server_wait_threshold_ms < server_wait_threshold_ms) {
                reason << " on a leader supervision turn";
            }
        } else if (idle_ms >= idle_threshold_ms) {
            reason << "no output for " << (idle_ms / 1000ULL)
                   << "s with low CPU (" << std::fixed << std::setprecision(1)
                   << cpu_percent << "%)";
        } else {
            reason << "run timeout after " << (run_ms / 1000ULL)
                   << "s with low CPU (" << std::fixed << std::setprecision(1)
                   << cpu_percent << "%)";
        }

        if (!delegate_->abortStalledAgent(agent_id, reason.str())) {
            continue;
        }

        s_.agent_last_stall_recovery_tick[agent_id] = now_tick;
        s_.agent_stall_output_size[agent_id] = output_size;
        s_.agent_stall_recovery_count[agent_id] = recovery_count + 1;
        s_.agent_stall_recovery_scope[agent_id] =
            leader_oversight_scope ? "leader-oversight" : "";
        if (leader_oversight_scope) {
            s_.agent_stall_progress_marker[agent_id] = progress_marker;
        } else {
            s_.agent_stall_progress_marker.erase(agent_id);
        }
        std::string label = agent->label.empty()
            ? displayNameForAgentIdUtf8(agent_id) : toUtf8(agent->label);
        delegate_->onChatLine(
            ChatLineRole::Error, "System",
            "Health watchdog restarted stalled work for " + label + ".");
        delegate_->onRunLogEvent(
            "stalled_run_watchdog_fired",
            agent_id + " " + reason.str());

        if (isSubworkerId(agent_id)) {
            maybeEscalateSubworkerModel(
                agent_id, "stalled", recovery_count + 1);
        }

        auto post_snap = delegate_->agentProcessSnapshot(agent_id);
        if (post_snap.has_finished_run && !post_snap.completion_handled) {
            delegate_->markAgentTerminationHandled(agent_id);
        }
        recovered_any = true;
    }

    if (recovered_any) {
        if (s_.network_available && !s_.pending_agent_resumes.empty()) {
            delegate_->requestResumePendingAgentPrompts("System", true);
        }
    }
}
