# Slicing Planner Report

## src\team_app\team_workflow_controller.cpp

- language: `cpp`
- symbols: 63 (26 methods, 37 helpers/functions)

### Ranked Candidates

#### launch_* (score 40, loc 237)

- symbols (3): launchWorkerPlanning, launchWorkerExecution, launchSubworkersFor
- helper fan-in (3): isExactCommandOperationalTask, laneRoundObjectiveFor, updateWorkerLaneState
- internal cross-calls (5): hasPendingResume, isExactCommandOperationalTask, laneRoundObjectiveFor, updateAgentStatus, updateWorkerLaneState
- external call names: 41
- Win32 call count: 0
- blockers: none

#### misc (score 21, loc 548)

- symbols (22): TeamWorkflowController, maxPlanReviewRounds, nextTag, hasPendingResume, pendingReviewSubjectsForReviewer, completionReviewReachedLimit, directChildAgentIds, teamChatDirectiveTargetIds, leaderExecutionWorkerIds, executionSupervisorIds, superviseeIds, areAllTreeAgentsSettled, ... +10
- helper fan-in (6): analyzePlanStructure, buildStructuralPlanRepairPrompt, laneRoundObjectiveFor, subplanHasLaunchableStructure, updateWorkerLaneState, withReviewRoundTag
- internal cross-calls (8): analyzePlanStructure, buildStructuralPlanRepairPrompt, laneRoundObjectiveFor, launchSubworkersFor, launchWorkerExecution, subplanHasLaunchableStructure, updateWorkerLaneState, withReviewRoundTag
- external call names: 67
- Win32 call count: 0
- blockers: none

#### component_2 (score 15, loc 1486)

- symbols (18): maxPlanReviewRounds, handleCompletedPrompt, setPhase, superviseeIds, updateAgentStatus, markSupervisorDirty, spawnWorkers, finishWorkerSubplanReview, markRelevantSupervisorsDirty, hasPendingResume, teamChatDirectiveTargetIds, launchWorkerExecution, ... +6
- helper fan-in (12): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, isExactCommandOperationalTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, subplanHasLaunchableStructure, updateWorkerLaneState
- internal cross-calls (12): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, isExactCommandOperationalTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, subplanHasLaunchableStructure, updateWorkerLaneState
- external call names: 130
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup; hot-path method; verify behavior before extraction

#### handle_* (score 15, loc 833)

- symbols (1): handleCompletedPrompt
- helper fan-in (11): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, isExactCommandOperationalTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, updateWorkerLaneState
- internal cross-calls (21): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, finishWorkerSubplanReview, hasActiveWorkerTurn, hasConcreteOperationalEvidence, hasPendingResume, isExactCommandOperationalTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, markRelevantSupervisorsDirty, markSupervisorDirty, maxPlanReviewRounds, setPhase, spawnWorkers, superviseeIds, teamChatDirectiveTargetIds, updateAgentStatus
- external call names: 86
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup; hot-path method; verify behavior before extraction

#### single_handleCompletedPrompt (score 15, loc 833)

- symbols (1): handleCompletedPrompt
- helper fan-in (11): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, isExactCommandOperationalTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, updateWorkerLaneState
- internal cross-calls (21): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, finishWorkerSubplanReview, hasActiveWorkerTurn, hasConcreteOperationalEvidence, hasPendingResume, isExactCommandOperationalTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, markRelevantSupervisorsDirty, markSupervisorDirty, maxPlanReviewRounds, setPhase, spawnWorkers, superviseeIds, teamChatDirectiveTargetIds, updateAgentStatus
- external call names: 86
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup; hot-path method; verify behavior before extraction

### Largest Symbols

- `TeamWorkflowController::handleCompletedPrompt` (method) lines 1719-2551, loc 833
- `TeamWorkflowController::spawnWorkers` (method) lines 1246-1360, loc 115
- `TeamWorkflowController::launchSubworkersFor` (method) lines 1614-1716, loc 103
- `TeamWorkflowController::launchWorkerExecution` (method) lines 1516-1613, loc 98
- `TeamWorkflowController::finishWorkerSubplanReview` (method) lines 1420-1515, loc 96
- `analyzePlanStructure` (helper) lines 599-686, loc 88
- `extractConcreteCreativeContribution` (helper) lines 325-373, loc 49
- `parseStructuredSharedFileWorkerReply` (helper) lines 99-139, loc 41
- `buildVerifiedSharedFileContributionResultFromStructuredReply` (helper) lines 141-178, loc 38
- `buildSerialSharedFileNoProgressRetryPrompt` (helper) lines 180-216, loc 37

## src\team_app\app_window.cpp

- language: `cpp`
- symbols: 338 (185 methods, 153 helpers/functions)

### Ranked Candidates

#### on_*Done (score 85, loc 16)

- symbols (4): onSubworkersDone, onWorkersDone, onSynthesisDone, onSimpleExecutionDone
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 0
- Win32 call count: 0
- blockers: none

#### component_20 (score 85, loc 8)

- symbols (2): queueTreeRefresh, onTreeRefreshNeeded
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 0
- Win32 call count: 0
- blockers: none

#### component_21 (score 85, loc 8)

- symbols (2): queueTerminalTabsRefresh, onTerminalTabsChanged
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 0
- Win32 call count: 0
- blockers: none

#### run_* (score 85, loc 6)

- symbols (1): runCommand
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 0
- Win32 call count: 0
- blockers: none

#### component_28 (score 44, loc 56)

- symbols (2): chatSubclass, terminalSubclass
- helper fan-in (1): repaintEditChrome
- internal cross-calls (1): repaintEditChrome
- external call names: 9
- Win32 call count: 4
- blockers: none

#### single_launchInstanceForAutomation (score 43, loc 123)

- symbols (1): launchInstanceForAutomation
- helper fan-in (3): jsonStringField, launchTeamAppInstanceProcess, wideToUtf8Local
- internal cross-calls (4): appendRunLogEvent, jsonStringField, launchTeamAppInstanceProcess, wideToUtf8Local
- external call names: 16
- Win32 call count: 0
- blockers: none

#### single_applyStartupProfileForAutomation (score 40, loc 120)

- symbols (1): applyStartupProfileForAutomation
- helper fan-in (4): normalizeLaunchProfileForTeamApp, optionalJsonStringField, parseLaunchPresetField, parseTeamRunModeField
- internal cross-calls (5): normalizeLaunchProfileForTeamApp, optionalJsonStringField, parseLaunchPresetField, parseTeamRunModeField, refreshSessionTitleUi
- external call names: 14
- Win32 call count: 0
- blockers: none

#### component_41 (score 40, loc 37)

- symbols (2): setAgentModelOverride, setAgentModelOverrideForAutomation
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 9
- Win32 call count: 0
- blockers: none

#### single_resumePendingAgentPrompts (score 34, loc 194)

- symbols (1): resumePendingAgentPrompts
- helper fan-in (2): displayNameForAgentId, staleFailoverCandidateAgentIds
- internal cross-calls (7): codexStartupPauseDetail, displayNameForAgentId, ensureAgentSession, preserveCodexPromptForRetry, staleFailoverCandidateAgentIds, toWide, updateAgentStatus
- external call names: 24
- Win32 call count: 0
- blockers: none

#### ensure_* (score 31, loc 124)

- symbols (4): ensureAgentSession, ensureCodexEnvironment, ensureCodexMcpServer, ensureProjectTrust
- helper fan-in (4): isExecPreset, jsonStringValueOr, launchProfileNeedsFreshSession, usesInteractiveAgentSession
- internal cross-calls (8): cliPresetLabel, isExecPreset, jsonStringValueOr, launchProfileNeedsFreshSession, resumePendingAgentPrompts, sendCommandToConsoleRuntime, startProjectScan, usesInteractiveAgentSession
- external call names: 20
- Win32 call count: 0
- blockers: none

#### launch_* (score 28, loc 171)

- symbols (4): launchWorkerPlanning, launchSimpleExecution, launchOwnedConsoleRuntime, launchInstanceForAutomation
- helper fan-in (7): closeHiddenConsoleLaunchHandles, defaultRunArtifactRoot, jsonStringField, launchHiddenTeamAppInstanceProcess, launchTeamAppInstanceProcess, terminateProcessByPid, wideToUtf8Local
- internal cross-calls (9): appendRunLogEvent, attachConsoleRuntimeByPid, closeHiddenConsoleLaunchHandles, defaultRunArtifactRoot, jsonStringField, launchHiddenTeamAppInstanceProcess, launchTeamAppInstanceProcess, terminateProcessByPid, wideToUtf8Local
- external call names: 17
- Win32 call count: 0
- blockers: none

#### restore_* (score 28, loc 144)

- symbols (1): restoreSessionForAutomation
- helper fan-in (8): effectiveInstanceId, ensureSelfInstanceInList, jsonStringField, launchTeamAppInstanceProcess, readActiveTeamAppInstances, resolveSelfInstanceIdForResponse, resolveTargetInstance, sendAutomationCommandToInstance
- internal cross-calls (9): appendRunLogEvent, effectiveInstanceId, ensureSelfInstanceInList, jsonStringField, launchTeamAppInstanceProcess, readActiveTeamAppInstances, resolveSelfInstanceIdForResponse, resolveTargetInstance, sendAutomationCommandToInstance
- external call names: 14
- Win32 call count: 0
- blockers: none

### Largest Symbols

- `AppWindow::buildLightweightSnapshotJson` (method) lines 8479-8845, loc 367
- `AppWindow::applyConsoleSnapshot` (method) lines 5630-5957, loc 328
- `AppWindow::buildWrapperShellSnapshot` (method) lines 7211-7522, loc 312
- `AppWindow::automationInvoke` (method) lines 6681-6897, loc 217
- `AppWindow::handleAgentTermination` (method) lines 4268-4465, loc 198
- `AppWindow::resumePendingAgentPrompts` (method) lines 3578-3771, loc 194
- `AppWindow::onGoClicked` (method) lines 4643-4832, loc 190
- `AppWindow::syncSingleAgentTerminalMirror` (method) lines 5988-6164, loc 177
- `launchHiddenTeamAppInstanceProcess` (helper) lines 1271-1425, loc 155
- `AppWindow::restoreSessionForAutomation` (method) lines 9734-9877, loc 144
