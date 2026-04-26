// Phase E2: state-consistency audit slice extracted from team_workflow_controller.cpp.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_types.h"

#include <algorithm>
#include <cstdlib>
#include <set>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

using namespace team_app;

namespace {

// State audit constants (Step 5e — moved from app_window.cpp).
constexpr unsigned long long kStateAuditIdleMs = 60000;
constexpr unsigned long long kStateAuditRuntimeMs = 180000;
constexpr unsigned long long kStateAuditServerWaitMs = 180000;
constexpr unsigned long long kStateAuditRecoveryCooldownMs = 30000;

enum class StateAuditRuleId {
    VisibleStatusMismatch,
    StaleCompletionReview,
    MissingReviewerTurn,
    DuplicateRestoreLineage,
    SuspiciousWorkerCompletion,
};

struct StateAuditIssue {
    StateAuditRuleId id;
    std::string subject_id;
    std::string title;
    std::string detail;
};

inline std::string stateAuditRuleCode(StateAuditRuleId id) {
    switch (id) {
    case StateAuditRuleId::VisibleStatusMismatch:
        return "SA-STATUS-001";
    case StateAuditRuleId::StaleCompletionReview:
        return "SA-REVIEW-001";
    case StateAuditRuleId::MissingReviewerTurn:
        return "SA-REVIEW-002";
    case StateAuditRuleId::DuplicateRestoreLineage:
        return "SA-RESTORE-001";
    case StateAuditRuleId::SuspiciousWorkerCompletion:
        return "SA-COMPLETION-001";
    }
    return "SA-UNKNOWN";
}

inline unsigned long long envUnsignedLongLongOrDefault(const char* name,
                                                       unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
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

bool looksLikeConcreteOperationalCompletion(const std::string& response) {
    const std::string lower = toLowerCopy(normalizeWhitespace(response));
    static const std::vector<std::string> kCompletionMarkers = {
        "completed",
        "finished",
        "verified",
        "confirmed",
        "sha256",
        "hash",
        "line count",
        "last line",
        "output",
        "file",
        "exists",
        "created",
        "wrote",
        "pass",
    };
    int marker_hits = 0;
    for (const auto& marker : kCompletionMarkers) {
        if (lower.find(marker) != std::string::npos) {
            ++marker_hits;
        }
    }
    return marker_hits >= 2;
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

}  // namespace

bool TeamWorkflowController::repairInconsistentAgentStates(StateAuditTrigger trigger) {
    if (!delegate_) {
        return false;
    }
    std::vector<StateAuditIssue> issues;
    std::vector<std::pair<std::string, std::string>> status_fixes;
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        std::string expected = delegate_->agentDerivedVisibleStatus(agent->id);
        if (agent->status != expected) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::VisibleStatusMismatch) << "`\n\n"
                   << "- Agent: `" << agent->id << "`\n"
                   << "- Previous status: `" << agent->status << "`\n"
                   << "- Expected status: `" << expected << "`\n"
                   << "- Reason: " << delegate_->agentVisibleStatusReason(agent->id) << "\n";
            issues.push_back({
                StateAuditRuleId::VisibleStatusMismatch,
                agent->id,
                "Corrected visible agent state",
                detail.str(),
            });
            status_fixes.push_back({ agent->id, expected });
        }
    }

    for (const auto& [subject_id, state] : s_.completion_review_states) {
        if (s_.worker_finished.contains(subject_id) && s_.worker_finished.at(subject_id)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::StaleCompletionReview) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Review state persisted even though the subject was already marked approved.\n";
            issues.push_back({
                StateAuditRuleId::StaleCompletionReview,
                subject_id,
                "Cleared stale completion review state",
                detail.str(),
            });
            continue;
        }
        if (!state.primary_reviewer.empty() &&
            !state.primary_review_complete &&
            !delegate_->agentHasActiveOrPendingTurn(state.primary_reviewer)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::MissingReviewerTurn) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Missing reviewer turn for `" << state.primary_reviewer << "` while approval is still pending.\n";
            issues.push_back({
                StateAuditRuleId::MissingReviewerTurn,
                subject_id,
                "Recovered missing reviewer turn",
                detail.str(),
            });
        } else if (!state.secondary_reviewer.empty() &&
                   state.primary_review_complete &&
                   !state.primary_wants_revision &&
                   !state.secondary_review_complete &&
                   !delegate_->agentHasActiveOrPendingTurn(state.secondary_reviewer)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::MissingReviewerTurn) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Missing reviewer turn for `" << state.secondary_reviewer << "` while secondary approval is still pending.\n";
            issues.push_back({
                StateAuditRuleId::MissingReviewerTurn,
                subject_id,
                "Recovered missing secondary reviewer turn",
                detail.str(),
            });
        }
    }

    {
        std::set<std::string> session_ids;
        for (const auto& entry : s_.recent_restore_entries) {
            if (entry.session_id.empty()) {
                continue;
            }
            if (!session_ids.insert(entry.session_id).second) {
                std::ostringstream detail;
                detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::DuplicateRestoreLineage) << "`\n\n"
                       << "- Duplicate recent-session lineage detected for session id `" << entry.session_id << "`.\n";
                issues.push_back({
                    StateAuditRuleId::DuplicateRestoreLineage,
                    entry.session_id,
                    "Refreshed recent restore entries after duplicate lineage detection",
                    detail.str(),
                });
                break;
            }
        }
    }

    bool recovered = false;
    for (const auto& [agent_id, expected] : status_fixes) {
        updateAgentStatus(agent_id, expected);
        recovered = true;
    }

    std::vector<std::string> stale_review_subjects;
    for (const auto& [subject_id, _] : s_.completion_review_states) {
        if (s_.worker_finished.contains(subject_id) && s_.worker_finished.at(subject_id)) {
            stale_review_subjects.push_back(subject_id);
        }
    }
    for (const auto& subject_id : stale_review_subjects) {
        s_.completion_review_states.erase(subject_id);
        s_.review_recovery_next_tick.erase(subject_id);
        s_.review_recovery_attempts.erase(subject_id);
        recovered = true;
    }

    bool has_duplicate_lineage = false;
    {
        std::set<std::string> session_ids;
        for (const auto& entry : s_.recent_restore_entries) {
            if (entry.session_id.empty()) {
                continue;
            }
            if (!session_ids.insert(entry.session_id).second) {
                has_duplicate_lineage = true;
                break;
            }
        }
    }
    if (has_duplicate_lineage) {
        delegate_->refreshRecentRestoreEntries();
        recovered = true;
    }

    // Suspicious completion rollback: only fire this repair on transition-time
    // audits when the accepted response still looks like a truncated opening.
    // Periodic live audits must not reopen genuinely completed operational work
    // just because the worker summary is concise.
    //
    // Why: Worker 1 in the 2026-04-15 v1-module-plan run crashed (SIGABRT, exit
    // 134) after emitting only "Starting Worker 1 assignment. First, I need to
    // understand the existing codebase structure..." (145 chars). The old code
    // pushed that as a completed prompt, the review approved it, and the state
    // machine locked worker-1 out of the active tree so no leader directive could
    // reach it. A real synthesis result is hundreds of characters with artifacts
    // discussed.
    //
    // How to apply: only on persisted state — we don't fire during live execution
    // because the legitimate in-flight short responses can exist briefly before a
    // follow-up turn extends them. We gate on: worker_finished=true AND a recorded
    // last_completed_response below the trivial-opening threshold AND the backing
    // workstream is accepted (confirming we've already propagated the fake win).
    if (trigger == StateAuditTrigger::Transition) {
        constexpr std::size_t kSuspiciousCompletionLengthThreshold = 300;
        std::vector<std::string> suspicious_workers;
        for (const auto& [worker_id, finished] : s_.worker_finished) {
            if (!finished) continue;
            auto lcr_it = s_.last_completed_response.find(worker_id);
            if (lcr_it == s_.last_completed_response.end()) continue;
            const std::string& response = lcr_it->second;
            if (response.empty() || response.size() >= kSuspiciousCompletionLengthThreshold) {
                continue;
            }
            if (!looksLikeTrivialOpeningResponse(response) ||
                looksLikeConcreteOperationalCompletion(response)) {
                continue;
            }
            const std::string workstream_id = workstreamIdForAgent(worker_id);
            auto ws_it = workstream_id.empty() ? s_.workstreams.end()
                                               : s_.workstreams.find(workstream_id);
            if (ws_it == s_.workstreams.end() || !ws_it->second.accepted) {
                continue;
            }
            suspicious_workers.push_back(worker_id);
        }
        for (const auto& worker_id : suspicious_workers) {
            std::ostringstream detail;
            const std::string& response = s_.last_completed_response[worker_id];
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::SuspiciousWorkerCompletion) << "`\n\n"
                   << "- Worker: `" << worker_id << "`\n"
                   << "- Recorded final response length: " << response.size() << " chars (threshold "
                   << kSuspiciousCompletionLengthThreshold << ")\n"
                   << "- Response excerpt: `" << tailExcerpt(normalizeWhitespace(response), 200) << "`\n"
                   << "- Reason: accepted result still reads like a truncated opening instead of a real completion.\n"
                   << "- Action: rolling back worker_finished and workstream acceptance so leaders can redirect.\n";
            issues.push_back({
                StateAuditRuleId::SuspiciousWorkerCompletion,
                worker_id,
                "Rolled back suspicious worker completion",
                detail.str(),
            });

            s_.worker_finished[worker_id] = false;
            s_.last_completed_response.erase(worker_id);
            clearCompletionReviewTracking(s_, worker_id);
            if (const auto workstream_id = workstreamIdForAgent(worker_id); !workstream_id.empty()) {
                auto ws_it = s_.workstreams.find(workstream_id);
                if (ws_it != s_.workstreams.end()) {
                    ws_it->second.accepted = false;
                    ws_it->second.ready_to_schedule = true;
                    ws_it->second.meta.status = "ready";
                    ws_it->second.meta.latest_rationale =
                        "rolled back by SA-COMPLETION-001: accepted result still looked truncated";
                    ws_it->second.meta.latest_reviewer_note.clear();
                    ws_it->second.meta.updated_tick = delegate_->currentTickMs();
                }
            }
            auto subplan_it = s_.worker_subplan_states.find(worker_id);
            if (subplan_it != s_.worker_subplan_states.end()) {
                subplan_it->second.subworkers_launched = false;
                subplan_it->second.synthesis_started = false;
                subplan_it->second.active_review_round = 0;
            }
            if (const auto task_id = taskNodeIdForAgent(worker_id); !task_id.empty()) {
                auto task_it = s_.task_nodes.find(task_id);
                if (task_it != s_.task_nodes.end()) {
                    task_it->second.meta.status = "ready";
                    task_it->second.result.clear();
                    task_it->second.meta.updated_tick = delegate_->currentTickMs();
                }
            }
            updateAgentStatus(worker_id, "paused");
            markRelevantSupervisorsDirty(worker_id);
            recovered = true;
        }
    }

    for (const auto& issue : issues) {
        delegate_->onStateAuditIssue(
            "[" + stateAuditRuleCode(issue.id) + "] " + issue.title,
            issue.detail);
        delegate_->onRunLogEvent(
            "state_audit_corrected",
            stateAuditRuleCode(issue.id) + " " + issue.subject_id);
    }
    return recovered;
}

int TeamWorkflowController::countOpenStateAuditIssues() const {
    if (!delegate_) {
        return 0;
    }
    int count = 0;
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        if (agent->status != delegate_->agentDerivedVisibleStatus(agent->id)) {
            ++count;
        }
    }
    for (const auto& [subject_id, state] : s_.completion_review_states) {
        auto finished_it = s_.worker_finished.find(subject_id);
        bool finished = finished_it != s_.worker_finished.end() && finished_it->second;
        if (finished) {
            ++count;
            continue;
        }
        if (!state.primary_reviewer.empty() &&
            !state.primary_review_complete &&
            !delegate_->agentHasActiveOrPendingTurn(state.primary_reviewer)) {
            ++count;
            continue;
        }
        if (!state.secondary_reviewer.empty() &&
            state.primary_review_complete &&
            !state.primary_wants_revision &&
            !state.secondary_review_complete &&
            !delegate_->agentHasActiveOrPendingTurn(state.secondary_reviewer)) {
            ++count;
        }
    }
    std::set<std::string> session_ids;
    for (const auto& entry : s_.recent_restore_entries) {
        if (entry.session_id.empty()) {
            continue;
        }
        if (!session_ids.insert(entry.session_id).second) {
            ++count;
        }
    }
    return count;
}

bool TeamWorkflowController::forceRecoverBlockedState(StateAuditTrigger trigger) {
    if (!delegate_) {
        return false;
    }
    if (trigger != StateAuditTrigger::Periodic || s_.phase == Phase::Idle || s_.phase == Phase::Complete) {
        return false;
    }

    const unsigned long long idle_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_IDLE_MS", kStateAuditIdleMs);
    const unsigned long long runtime_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_RUNTIME_MS", kStateAuditRuntimeMs);
    const unsigned long long server_wait_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_SERVER_WAIT_MS", kStateAuditServerWaitMs);
    const unsigned long long cooldown_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_COOLDOWN_MS", kStateAuditRecoveryCooldownMs);
    unsigned long long now_tick = delegate_->currentTickMs();

    std::vector<std::string> critical_agents;
    auto push_critical = [&](const std::string& agent_id) {
        if (agent_id.empty() ||
            std::find(critical_agents.begin(), critical_agents.end(), agent_id) != critical_agents.end()) {
            return;
        }
        critical_agents.push_back(agent_id);
    };

    if (s_.phase == Phase::Planning) {
        if (s_.erasmus_plan.empty()) {
            push_critical("erasmus");
        } else if (s_.plan_review_pending) {
            push_critical("fenrus");
        }
    }

    if (s_.phase == Phase::Execution && s_.run_mode == TeamRunMode::Full) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            auto state_it = s_.worker_subplan_states.find(worker_id);
            if (s_.worker_finished[worker_id] || state_it == s_.worker_subplan_states.end()) {
                continue;
            }
            if (state_it->second.plan.empty()) {
                push_critical(worker_id);
            } else if (!state_it->second.erasmus_review_complete) {
                push_critical("erasmus");
            } else if (!state_it->second.fenrus_review_complete) {
                push_critical("fenrus");
            } else {
                auto snap = delegate_->agentProcessSnapshot(worker_id);
                if (snap.exists && snap.uses_exec_transport && snap.awaiting_response) {
                    push_critical(worker_id);
                }
            }
        }
        for (const auto& leader_id : executionSupervisorIds()) {
            auto snap = delegate_->agentProcessSnapshot(leader_id);
            if (snap.exists && snap.uses_exec_transport &&
                snap.active_task_tag.rfind("oversight-", 0) == 0) {
                push_critical(leader_id);
            }
        }
    } else if (s_.phase == Phase::Execution && s_.run_mode == TeamRunMode::Simple) {
        push_critical(s_.simple_execution_agent);
        for (const auto& leader_id : executionSupervisorIds()) {
            auto snap = delegate_->agentProcessSnapshot(leader_id);
            if (snap.exists && snap.uses_exec_transport &&
                snap.active_task_tag.rfind("oversight-", 0) == 0) {
                push_critical(leader_id);
            }
        }
    }

    for (const auto& [subject_id, state] : s_.completion_review_states) {
        if (s_.worker_finished[subject_id]) {
            continue;
        }
        if (!state.primary_review_complete) {
            push_critical(state.primary_reviewer);
        } else if (state.primary_wants_revision) {
            push_critical(subject_id);
        } else if (!state.secondary_reviewer.empty() && !state.secondary_review_complete) {
            push_critical(state.secondary_reviewer);
        } else if (state.secondary_wants_revision) {
            push_critical(subject_id);
        }
    }

    if ((s_.phase == Phase::Execution || s_.phase == Phase::Synthesis) &&
        s_.run_mode == TeamRunMode::Full &&
        s_.workers_done >= s_.active_worker_count &&
        s_.synthesis_result.empty()) {
        push_critical(synthesisAgentId());
    }
    if (s_.phase == Phase::Validation && s_.validation_result.empty()) {
        push_critical(validationAgentId());
    }

    bool recovered_any = false;
    for (const auto& agent_id : critical_agents) {
        auto snap = delegate_->agentProcessSnapshot(agent_id);
        if (!snap.exists || !snap.uses_exec_transport) {
            s_.agent_last_state_audit_recovery_tick.erase(agent_id);
            s_.agent_state_audit_output_size.erase(agent_id);
            continue;
        }
        if (hasPendingResume(agent_id) || !snap.awaiting_response) {
            continue;
        }

        std::size_t output_size = snap.meaningful_output_size;
        auto size_it = s_.agent_state_audit_output_size.find(agent_id);
        if (size_it != s_.agent_state_audit_output_size.end() && output_size > size_it->second) {
            size_it->second = output_size;
            s_.agent_last_state_audit_recovery_tick.erase(agent_id);
        }

        bool blocked = false;
        if (snap.waiting_for_server_reply) {
            blocked = snap.server_wait_ms >= server_wait_threshold_ms;
        } else {
            blocked = snap.idle_ms >= idle_threshold_ms &&
                snap.run_ms >= runtime_threshold_ms;
        }
        if (!blocked) {
            continue;
        }

        auto cooldown_it = s_.agent_last_state_audit_recovery_tick.find(agent_id);
        if (cooldown_it != s_.agent_last_state_audit_recovery_tick.end() &&
            now_tick > cooldown_it->second &&
            now_tick - cooldown_it->second < cooldown_ms) {
            continue;
        }

        std::ostringstream reason;
        reason << "state audit recovered a blocked critical turn after ";
        if (snap.waiting_for_server_reply) {
            reason << (snap.server_wait_ms / 1000ULL) << "s of server wait";
        } else {
            reason << (snap.idle_ms / 1000ULL) << "s of idle time";
        }
        if (!delegate_->abortStalledAgent(agent_id, reason.str())) {
            continue;
        }

        s_.agent_last_state_audit_recovery_tick[agent_id] = now_tick;
        s_.agent_state_audit_output_size[agent_id] = output_size;
        std::string label = displayNameForAgentIdUtf8(agent_id);
        delegate_->onChatLine(
            ChatLineRole::Error,
            "System",
            "State audit restarted blocked work for " + label + ".");
        delegate_->onStateAuditIssue(
            "Recovered Blocked Critical Turn",
            "Restarted blocked critical work for `" + agent_id + "` after the periodic state audit detected an unresolved critical turn.\n\n"
            "Reason: " + reason.str());
        delegate_->onRunLogEvent(
            "state_audit_force_recovered",
            agent_id + " " + reason.str());

        // Re-snapshot to check whether termination needs handling.
        auto post = delegate_->agentProcessSnapshot(agent_id);
        if (post.exists && post.has_finished_run && !post.completion_handled) {
            delegate_->markAgentTerminationHandled(agent_id);
        }
        recovered_any = true;
    }

    return recovered_any;
}

void TeamWorkflowController::runStateConsistencyAudit(StateAuditTrigger trigger) {
    if (!delegate_) {
        return;
    }
    if (s_.state_audit_running || s_.phase == Phase::Idle || s_.phase == Phase::Complete) {
        return;
    }

    s_.state_audit_running = true;
    bool recovered = clearNonBlockingLeaderPendingResumes();
    recovered = repairInconsistentAgentStates(trigger) || recovered;
    bool should_resume = false;

    if (restoreMissingPendingResumeState()) {
        should_resume = true;
    }
    if (ensurePhaseCriticalTurnActive()) {
        should_resume = true;
    }
    if (ensureCriticalReviewTurnsActive()) {
        should_resume = true;
    }
    recovered = forceRecoverBlockedState(trigger) || recovered;

    if (s_.network_available && should_resume && !s_.pending_agent_resumes.empty()) {
        delegate_->requestResumePendingAgentPrompts("System", true);
    }
    if (recovered && s_.network_available && !s_.pending_agent_resumes.empty()) {
        delegate_->requestResumePendingAgentPrompts("System", true);
    }

    s_.state_audit_running = false;
}
