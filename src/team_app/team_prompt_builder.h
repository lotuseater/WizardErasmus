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

} // namespace team_app
