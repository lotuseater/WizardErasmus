#pragma once

// Platform-neutral prompt construction for the team workflow.
// All functions are pure: they read TeamWorkflowState and produce strings.
// Must not include <windows.h> or any platform-specific headers.

#include "team_workflow_state.h"

#include <string>
#include <vector>

namespace team_app {

std::string buildOriginalTaskBlock(const TeamWorkflowState& wf);
std::string readOnlyReviewRules();
std::string buildInitialPlanningPrompt(const TeamWorkflowState& wf);
std::string buildPlanRevisionPrompt(const TeamWorkflowState& wf);
std::string buildSimpleExecutionPrompt(const TeamWorkflowState& wf);
std::string buildAgentExecutionPrompt(const TeamWorkflowState& wf);
std::string buildSimpleValidationPrompt(const TeamWorkflowState& wf,
                                        const std::string& executor_id,
                                        const std::string& result);

std::string buildFenrusPlanReviewPrompt(const TeamWorkflowState& wf);
std::string buildPlanRecoveryPrompt(const TeamWorkflowState& wf);
std::string buildLaneStateBlockForWorker(const TeamWorkflowState& wf, const std::string& worker_id);
std::string buildWorkerSubplanReviewPrompt(const TeamWorkflowState& wf,
                                           const std::string& worker_id,
                                           const std::string& reviewer_id);
std::string buildCompletionReviewPrompt(const TeamWorkflowState& wf,
                                        const std::string& subject_id,
                                        const std::string& reviewer_id,
                                        const CompletionReviewState* review_state = nullptr);
std::string buildWorkerResultsSummary(const TeamWorkflowState& wf);
std::string buildFinalSynthesisPrompt(const TeamWorkflowState& wf);
std::string buildFinalValidationPrompt(const TeamWorkflowState& wf, const std::string& synthesis);
std::string buildValidationReworkPrompt(const TeamWorkflowState& wf,
                                        const std::string& agent_id,
                                        const std::string& latest_result,
                                        const std::string& validation_feedback);
std::string buildOptionalEranaAdvisory(const TeamWorkflowState& wf,
                                       const std::vector<std::string>& scopes);

// Phase G G5 — Fenrus plan-review bypass.
// Returns true when WIZARD_TEAM_APP_FENRUS_BYPASS=1 in the process env.
// Default off. The single env var is the master kill-switch.
bool isFenrusBypassEnabled();

// Returns true when the plan body is structurally well-formed enough that
// the Fenrus DECISION: EXECUTE/REVISE round-trip can be safely skipped:
//   - contains a single ``WORKER_COUNT: <N>`` line with 1 <= N <= 7
//   - contains at least ``Worker 1:`` (case-insensitive)
//   - each declared worker section carries a complete Erasmus context contract
//   - does NOT contain unresolved ``TODO:`` or ``FIXME:`` markers in the body
// All checks must hold; any failure means the existing reviewer round-trip runs.
bool isPlanStructurallyValid(const std::string& plan);

} // namespace team_app
