#pragma once

// Platform-neutral workflow controller for the team app.
// Owns orchestration logic; delegates UI events to WorkflowDelegate.
// Must not include <windows.h> or any platform-specific headers.

#include "team_workflow_state.h"

#include <string>
#include <vector>

namespace team_app {

class WorkflowDelegate;

class TeamWorkflowController {
public:
    explicit TeamWorkflowController(TeamWorkflowState& state);

    void setDelegate(WorkflowDelegate* delegate) { delegate_ = delegate; }

    const TeamWorkflowState& state() const { return s_; }
    TeamWorkflowState& state() { return s_; }

    // ── Tag generation ───────────────────────────────────────────
    std::string nextTag(const std::string& prefix);

    // ── Prompt routing (moved from AppWindow in Step 5c) ─────────
    bool routePromptToAgent(const std::string& agent_id,
                            const std::string& prompt,
                            bool add_chat_notice,
                            const std::string& tag_prefix);

    // Public so tests (and future user-triggered interventions) can seed or
    // clear branch-scoped interventions without going through the supervisor
    // directive parser.
    void appendIntervention(const std::string& source,
                            const std::string& target_scope_id,
                            const std::string& target_agent_id,
                            const std::string& type,
                            const std::string& instruction,
                            const std::string& status_detail,
                            bool branch_frozen,
                            int priority,
                            bool active);
    std::size_t deactivateActiveInterventionsForAgent(const std::string& worker_id,
                                                     const std::string& reason);

    // ── Completed prompt dispatch (moved from AppWindow in Step 5c)
    // Receives already-sanitized tag+response, performs tag-based routing.
    void handleCompletedPrompt(const std::string& base_agent_id,
                               const std::string& tag,
                               const std::string& response);

    // ── Phase transitions (mutating, uses delegate) ─────────────
    void setPhase(Phase phase, const std::string& reason);
    void noteShutdownReason(const std::string& reason);
    void spawnWorkers(const std::string& erasmus_plan);
    void launchWorkerPlanning(const std::string& worker_id);
    void startWorkerSubplanReview(const std::string& worker_id);
    void finishWorkerSubplanReview(const std::string& worker_id);
    void launchWorkerExecution(const std::string& worker_id);
    void launchSubworkersFor(const std::string& worker_id);
    void recordCompletionReview(const std::string& subject_id,
                                const std::string& reviewer_id,
                                const std::string& response,
                                const std::string& tag);
    bool maybeEscalateSubworkerModel(const std::string& agent_id,
                                     const std::string& trigger,
                                     int failure_count);
    void onSubworkersDone(const std::string& worker_id);
    void onWorkersDone();
    bool demoteToExecutionPhase(const std::string& reason, const std::string& message_utf8);
    void onSynthesisDone(const std::string& synthesis);
    void launchAgentExecution();
    void launchSimpleExecution();
    void onSimpleExecutionDone(const std::string& executor_id, const std::string& result);
    void requestValidationRework(const std::string& reviewer_id, const std::string& review_text);
    void startCompletionReview(const std::string& subject_id);

    // ── Review automation (Step 5d) ──────────────────────────────
    bool ensureSubplanReviewActive(const std::string& worker_id);
    bool ensureCompletionReviewActive(const std::string& subject_id);
    bool ensureCriticalReviewTurnsActive();
    bool ensurePhaseCriticalTurnActive();

    // ── State audit & repair (Step 5e) ───────────────────────────
    bool clearNonBlockingLeaderPendingResumes();
    bool restoreMissingPendingResumeState();
    bool repairInconsistentAgentStates(StateAuditTrigger trigger);
    int countOpenStateAuditIssues() const;
    bool forceRecoverBlockedState(StateAuditTrigger trigger);
    void runStateConsistencyAudit(StateAuditTrigger trigger);

    // ── Stall recovery (Step 5g) ─────────────────────────────────
    // Iterate live agents and abort stalled runs based on idle/runtime
    // thresholds. Calls delegate->requestResumePendingAgentPrompts when any
    // recovery happens.
    void recoverStalledAgents();

    // Build a deterministic marker describing leader supervision state — used
    // by stall recovery to detect whether progress occurred between checks.
    std::string buildLeaderSupervisionProgressMarker(const std::string& leader_id) const;
    std::string buildWorkerRedirectProgressMarker(const std::string& worker_id) const;

    // ── Oversight (Step 5f) ──────────────────────────────────────
    // Picks the best supervisor for the current phase and dispatches an
    // oversight prompt if needed. Returns true if a prompt was sent.
    bool runOversight(bool forced);

    // Parses a supervisor response and applies redirect/stop directives to
    // the named workers. Returns the number of interventions applied.
    int applySupervisorDirectives(const std::string& supervisor_id,
                                  const std::string& response,
                                  const std::vector<std::string>* allowed_targets = nullptr);

    // ── Agent status (mutating, uses delegate) ──────────────────
    void updateAgentStatus(const std::string& id, const std::string& status);
    void markSupervisorDirty(const std::string& supervisor_id);
    void markRelevantSupervisorsDirty(const std::string& agent_id);

    // ── Pure queries (read-only, no platform dependency) ─────────
    std::string currentPhaseLabel() const;
    std::string synthesisAgentId() const;
    std::string validationAgentId() const;
    std::string leaderBaselineStatus(const std::string& leader_id) const;
    std::string buildApprovalState(const std::string& agent_id) const;
    std::string resolveAgentIdForProcess(const std::string& process_id) const;

    bool hasPendingResume(const std::string& agent_id) const;
    bool completionReviewReachedLimit(const std::string& subject_id) const;
    bool areAllTreeAgentsSettled() const;
    bool areAllSubworkersDone(const std::string& worker_id) const;

    std::vector<std::string> directChildAgentIds(const std::string& parent_id) const;
    std::vector<std::string> teamChatDirectiveTargetIds() const;
    std::vector<std::string> leaderExecutionWorkerIds() const;
    std::vector<std::string> executionSupervisorIds() const;
    std::vector<std::string> superviseeIds(const std::string& supervisor_id) const;
    std::vector<std::string> pendingReviewSubjectsForReviewer(const std::string& reviewer_id) const;

private:
    int maxPlanReviewRounds() const;
    std::string nextWorkflowObjectId(const std::string& prefix);
    std::string workstreamIdForAgent(const std::string& agent_id) const;
    std::string taskNodeIdForAgent(const std::string& agent_id) const;
    std::string activeReviewGateIdForScope(const std::string& scope_id,
                                           const std::string& stage) const;
    bool workstreamDependenciesSatisfied(const std::string& worker_id,
                                        std::string* blocker_detail = nullptr) const;
    void syncWorkstreamStatus(const std::string& worker_id,
                              const std::string& status,
                              const std::string& rationale = {});
    void syncPlannedWorkersInTree(int worker_count);
    void rebuildPlanWorkflowGraph(const std::string& erasmus_plan);
    void rebuildInspectionState();
    void scheduleExecutionWork(const std::string& reason);
    void upsertReviewGateForPlan(bool active, const std::string& decision = {},
                                 const std::string& reason = {});
    void upsertCompletionReviewGate(const std::string& subject_id,
                                    bool active,
                                    const std::string& decision = {},
                                    const std::string& reason = {});
    bool promoteExactCommandArtifactAcceptanceIfReady(const std::string& subject_id,
                                                     const std::string& reason,
                                                     const std::string& schedule_reason,
                                                     unsigned long long server_wait_ms = 0);
    bool promoteSerialSharedFileAcceptanceIfReady(const std::string& subject_id,
                                                  const std::string& reason,
                                                  const std::string& schedule_reason);
    void acceptCompletedResultWithoutReview(const std::string& subject_id,
                                            const std::string& reason,
                                            const std::string& schedule_reason);
    bool maybeAcceptLightweightCreativeContribution(const std::string& subject_id,
                                                    const std::string& response,
                                                    const std::string& reason,
                                                    const std::string& schedule_reason);
    void appendFollowUpItem(const std::string& source,
                            const std::string& mode,
                            const std::string& scope_kind,
                            const std::string& scope_id,
                            const std::string& effect,
                            const std::string& target_owner,
                            const std::string& detail,
                            bool supersedes_current_work,
                            int priority);
    TeamWorkflowState& s_;
    WorkflowDelegate* delegate_ = nullptr;
};

} // namespace team_app
