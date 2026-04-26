# Slicing Planner Report

## src\team_app\team_workflow_controller.cpp

- language: `cpp`
- symbols: 75 (27 methods, 48 helpers/functions)

### Ranked Candidates

#### single_recoverStalledAgents (score 37, loc 430)

- symbols (1): recoverStalledAgents
- helper fan-in (3): buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, isExplicitSerialSharedFileContributionTask
- internal cross-calls (6): buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, handleCompletedPrompt, hasPendingResume, isExplicitSerialSharedFileContributionTask, nextTag
- external call names: 40
- Win32 call count: 0
- blockers: none

#### launch_* (score 25, loc 237)

- symbols (3): launchWorkerPlanning, launchWorkerExecution, launchSubworkersFor
- helper fan-in (8): expectedSerialSharedFileLineCountForWorker, extractCreatedBacktickFilenameLocal, extractWorkOnlyInPathLocal, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, pathToUtf8, updateWorkerLaneState
- internal cross-calls (10): expectedSerialSharedFileLineCountForWorker, extractCreatedBacktickFilenameLocal, extractWorkOnlyInPathLocal, hasPendingResume, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, pathToUtf8, updateAgentStatus, updateWorkerLaneState
- external call names: 36
- Win32 call count: 0
- blockers: none

#### component_2 (score 15, loc 1923)

- symbols (20): maxPlanReviewRounds, handleCompletedPrompt, markSupervisorDirty, teamChatDirectiveTargetIds, updateAgentStatus, finishWorkerSubplanReview, hasPendingResume, superviseeIds, setPhase, markRelevantSupervisorsDirty, recoverStalledAgents, spawnWorkers, ... +8
- helper fan-in (19): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, expectedSerialSharedFileLineCountForWorker, extractCreatedBacktickFilenameLocal, extractWorkOnlyInPathLocal, hasActiveWorkerTurn, hasConcreteOperationalEvidence, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, pathToUtf8, subplanHasLaunchableStructure, updateWorkerLaneState
- internal cross-calls (19): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, expectedSerialSharedFileLineCountForWorker, extractCreatedBacktickFilenameLocal, extractWorkOnlyInPathLocal, hasActiveWorkerTurn, hasConcreteOperationalEvidence, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, pathToUtf8, subplanHasLaunchableStructure, updateWorkerLaneState
- external call names: 141
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup; hot-path method; verify behavior before extraction

#### misc (score 15, loc 978)

- symbols (23): TeamWorkflowController, maxPlanReviewRounds, nextTag, hasPendingResume, pendingReviewSubjectsForReviewer, completionReviewReachedLimit, directChildAgentIds, teamChatDirectiveTargetIds, leaderExecutionWorkerIds, executionSupervisorIds, superviseeIds, areAllTreeAgentsSettled, ... +11
- helper fan-in (9): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildStructuralPlanRepairPrompt, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, subplanHasLaunchableStructure, updateWorkerLaneState, withReviewRoundTag
- internal cross-calls (12): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildStructuralPlanRepairPrompt, handleCompletedPrompt, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, launchSubworkersFor, launchWorkerExecution, subplanHasLaunchableStructure, updateWorkerLaneState, withReviewRoundTag
- external call names: 88
- Win32 call count: 0
- blockers: none

#### handle_* (score 15, loc 833)

- symbols (1): handleCompletedPrompt
- helper fan-in (14): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, updateWorkerLaneState
- internal cross-calls (24): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, finishWorkerSubplanReview, hasActiveWorkerTurn, hasConcreteOperationalEvidence, hasPendingResume, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, markRelevantSupervisorsDirty, markSupervisorDirty, maxPlanReviewRounds, setPhase, spawnWorkers
- external call names: 83
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup; hot-path method; verify behavior before extraction

#### single_handleCompletedPrompt (score 15, loc 833)

- symbols (1): handleCompletedPrompt
- helper fan-in (14): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, updateWorkerLaneState
- internal cross-calls (24): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, finishWorkerSubplanReview, hasActiveWorkerTurn, hasConcreteOperationalEvidence, hasPendingResume, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, looksLikeOperationalInProgressReply, markRelevantSupervisorsDirty, markSupervisorDirty, maxPlanReviewRounds, setPhase, spawnWorkers
- external call names: 83
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup; hot-path method; verify behavior before extraction

### Largest Symbols

- `TeamWorkflowController::handleCompletedPrompt` (method) lines 2051-2883, loc 833
- `TeamWorkflowController::recoverStalledAgents` (method) lines 2888-3317, loc 430
- `TeamWorkflowController::spawnWorkers` (method) lines 1578-1692, loc 115
- `TeamWorkflowController::launchSubworkersFor` (method) lines 1946-2048, loc 103
- `TeamWorkflowController::launchWorkerExecution` (method) lines 1848-1945, loc 98
- `TeamWorkflowController::finishWorkerSubplanReview` (method) lines 1752-1847, loc 96
- `analyzePlanStructure` (helper) lines 931-1018, loc 88
- `buildRecoveredWorkerResultFromArtifact` (helper) lines 282-363, loc 82
- `readSerialSharedFileProgressSnapshot` (helper) lines 224-280, loc 57
- `extractConcreteCreativeContribution` (helper) lines 657-705, loc 49

## src\team_app\app_window.cpp

- language: `cpp`
- symbols: 340 (187 methods, 153 helpers/functions)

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

#### maybe_* (score 49, loc 81)

- symbols (2): maybeRequestEranaCommentary, maybeRunEranaAdvisoryPass
- helper fan-in (1): envUnsignedLongLongOrDefault
- internal cross-calls (2): buildAgentTranscript, envUnsignedLongLongOrDefault
- external call names: 17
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

### Largest Symbols

- `AppWindow::buildLightweightSnapshotJson` (method) lines 8560-8926, loc 367
- `AppWindow::applyConsoleSnapshot` (method) lines 5711-6038, loc 328
- `AppWindow::buildWrapperShellSnapshot` (method) lines 7292-7603, loc 312
- `AppWindow::automationInvoke` (method) lines 6762-6978, loc 217
- `AppWindow::handleAgentTermination` (method) lines 4349-4546, loc 198
- `AppWindow::resumePendingAgentPrompts` (method) lines 3578-3771, loc 194
- `AppWindow::onGoClicked` (method) lines 4724-4913, loc 190
- `AppWindow::syncSingleAgentTerminalMirror` (method) lines 6069-6245, loc 177
- `launchHiddenTeamAppInstanceProcess` (helper) lines 1271-1425, loc 155
- `AppWindow::restoreSessionForAutomation` (method) lines 9815-9958, loc 144
