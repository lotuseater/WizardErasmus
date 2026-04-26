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

- symbols (18): maxPlanReviewRounds, handleCompletedPrompt, finishWorkerSubplanReview, markSupervisorDirty, setPhase, hasPendingResume, teamChatDirectiveTargetIds, spawnWorkers, markRelevantSupervisorsDirty, superviseeIds, updateAgentStatus, launchSubworkersFor, ... +6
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
- symbols: 300 (151 methods, 149 helpers/functions)

### Ranked Candidates

#### single_launchInstanceForAutomation (score 43, loc 123)

- symbols (1): launchInstanceForAutomation
- helper fan-in (3): jsonStringField, launchTeamAppInstanceProcess, wideToUtf8Local
- internal cross-calls (4): appendRunLogEvent, jsonStringField, launchTeamAppInstanceProcess, wideToUtf8Local
- external call names: 16
- Win32 call count: 0
- blockers: none

#### single_resumePendingAgentPrompts (score 37, loc 194)

- symbols (1): resumePendingAgentPrompts
- helper fan-in (2): displayNameForAgentId, staleFailoverCandidateAgentIds
- internal cross-calls (6): codexStartupPauseDetail, displayNameForAgentId, ensureAgentSession, preserveCodexPromptForRetry, staleFailoverCandidateAgentIds, toWide
- external call names: 25
- Win32 call count: 0
- blockers: none

#### ensure_* (score 31, loc 124)

- symbols (4): ensureAgentSession, ensureCodexEnvironment, ensureCodexMcpServer, ensureProjectTrust
- helper fan-in (4): isExecPreset, jsonStringValueOr, launchProfileNeedsFreshSession, usesInteractiveAgentSession
- internal cross-calls (8): cliPresetLabel, isExecPreset, jsonStringValueOr, launchProfileNeedsFreshSession, resumePendingAgentPrompts, sendCommandToConsoleRuntime, startProjectScan, usesInteractiveAgentSession
- external call names: 20
- Win32 call count: 0
- blockers: none

#### launch_* (score 28, loc 163)

- symbols (2): launchOwnedConsoleRuntime, launchInstanceForAutomation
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

#### single_restoreSessionForAutomation (score 28, loc 144)

- symbols (1): restoreSessionForAutomation
- helper fan-in (8): effectiveInstanceId, ensureSelfInstanceInList, jsonStringField, launchTeamAppInstanceProcess, readActiveTeamAppInstances, resolveSelfInstanceIdForResponse, resolveTargetInstance, sendAutomationCommandToInstance
- internal cross-calls (9): appendRunLogEvent, effectiveInstanceId, ensureSelfInstanceInList, jsonStringField, launchTeamAppInstanceProcess, readActiveTeamAppInstances, resolveSelfInstanceIdForResponse, resolveTargetInstance, sendAutomationCommandToInstance
- external call names: 14
- Win32 call count: 0
- blockers: none

#### single_initializeConsoleWrapperMode (score 28, loc 127)

- symbols (1): initializeConsoleWrapperMode
- helper fan-in (7): defaultRunArtifactRoot, describeCurrentException, effectiveInstanceId, launchAndAttachHiddenConsoleRuntime, readActiveTeamAppInstances, terminateProcessByPid, utf8PathString
- internal cross-calls (9): appendRunLogEvent, defaultRunArtifactRoot, describeCurrentException, effectiveInstanceId, launchAndAttachHiddenConsoleRuntime, readActiveTeamAppInstances, setStatusText, terminateProcessByPid, utf8PathString
- external call names: 18
- Win32 call count: 0
- blockers: none

#### single_syncSingleAgentTerminalMirror (score 27, loc 177)

- symbols (1): syncSingleAgentTerminalMirror
- helper fan-in (5): envFlagEnabled, envPath, quoteForPowerShellSingleQuoted, startsWith, utf8PathString
- internal cross-calls (8): appendRunLogEvent, envFlagEnabled, envPath, quoteForPowerShellSingleQuoted, startsWith, stopSingleAgentTerminalMirror, toWide, utf8PathString
- external call names: 30
- Win32 call count: 2
- blockers: none

#### build_* (score 25, loc 997)

- symbols (9): buildAgentTranscript, buildWrapperShellSnapshot, buildSnapshot, buildLightweightSnapshotJson, buildChatSnapshot, buildSharedSessionPreview, buildSessionPreviewSnapshot, buildTerminalSnapshots, buildManagedTerminalSnapshot
- helper fan-in (12): appendTreeChildrenByAgent, controlText, jsonArrayValueOr, jsonObjectValueOr, jsonStringValueOr, launchProfileToJson, normalizeConsoleSnapshotForUi, persistedTranscriptForAgent, providerNameForAgent, transcriptHasMeaningfulAgentOutput, utf8PathString, wideToUtf8Local
- internal cross-calls (14): appendTreeChildrenByAgent, appendUiTraceTiming, controlText, jsonArrayValueOr, jsonObjectValueOr, jsonStringValueOr, launchProfileToJson, normalizeConsoleSnapshotForUi, persistedTranscriptForAgent, providerNameForAgent, toUtf8, transcriptHasMeaningfulAgentOutput, utf8PathString, wideToUtf8Local
- external call names: 67
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

#### apply_* (score 25, loc 533)

- symbols (8): applyPeerLeaderNote, applyConsoleInspectPayload, applyConsoleSnapshot, applyConsoleChatSnapshot, applyConsoleTerminalSnapshots, applyConsoleSummaryText, applyDeferredRestoreRepair, applySupervisorDirectivesFromResponse
- helper fan-in (13): buildTreeAgentFromSnapshotMaps, chatLineFromAutomationJson, displayNameForAgentId, jsonArrayValueOr, jsonBoolValueOr, jsonObjectValueOr, jsonStringValueOr, launchPresetFromName, launchProfileFromJson, normalizeConsoleSnapshotForUi, phaseFromLabel, recentRestoreEntryFromAutomationJson, treeAgentFromAutomationJson
- internal cross-calls (24): appendRunLogEvent, buildAgentTranscript, buildTreeAgentFromSnapshotMaps, chatLineFromAutomationJson, comboIndexForTeamRunMode, displayNameForAgentId, jsonArrayValueOr, jsonBoolValueOr, jsonObjectValueOr, jsonStringValueOr, launchPresetFromName, launchProfileFromJson, markSummaryDirty, normalizeConsoleSnapshotForUi, phaseFromLabel, queueTerminalSelectionRefresh, recentRestoreEntryFromAutomationJson, refreshSessionTitleUi, setStatusText, syncConsoleStartupProfileFromUi
- external call names: 48
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

#### single_buildLightweightSnapshotJson (score 25, loc 367)

- symbols (1): buildLightweightSnapshotJson
- helper fan-in (9): appendTreeChildrenByAgent, jsonArrayValueOr, jsonObjectValueOr, jsonStringValueOr, launchProfileToJson, normalizeConsoleSnapshotForUi, providerNameForAgent, utf8PathString, wideToUtf8Local
- internal cross-calls (10): appendTreeChildrenByAgent, buildManagedTerminalSnapshot, jsonArrayValueOr, jsonObjectValueOr, jsonStringValueOr, launchProfileToJson, normalizeConsoleSnapshotForUi, providerNameForAgent, utf8PathString, wideToUtf8Local
- external call names: 46
- Win32 call count: 0
- blockers: none

#### single_applyConsoleSnapshot (score 25, loc 328)

- symbols (1): applyConsoleSnapshot
- helper fan-in (10): buildTreeAgentFromSnapshotMaps, jsonArrayValueOr, jsonBoolValueOr, jsonObjectValueOr, jsonStringValueOr, launchPresetFromName, launchProfileFromJson, phaseFromLabel, recentRestoreEntryFromAutomationJson, treeAgentFromAutomationJson
- internal cross-calls (18): buildTreeAgentFromSnapshotMaps, comboIndexForTeamRunMode, jsonArrayValueOr, jsonBoolValueOr, jsonObjectValueOr, jsonStringValueOr, launchPresetFromName, launchProfileFromJson, phaseFromLabel, queueTerminalSelectionRefresh, recentRestoreEntryFromAutomationJson, refreshSessionTitleUi, setStatusText, syncConsoleStartupProfileFromUi, syncSingleAgentTerminalMirror, teamRunModeFromComboIndex, toWide, treeAgentFromAutomationJson
- external call names: 28
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

### Largest Symbols

- `AppWindow::buildLightweightSnapshotJson` (method) lines 8198-8564, loc 367
- `AppWindow::applyConsoleSnapshot` (method) lines 5507-5834, loc 328
- `AppWindow::buildWrapperShellSnapshot` (method) lines 7088-7399, loc 312
- `AppWindow::automationInvoke` (method) lines 6558-6774, loc 217
- `AppWindow::handleAgentTermination` (method) lines 4153-4350, loc 198
- `AppWindow::resumePendingAgentPrompts` (method) lines 3503-3696, loc 194
- `AppWindow::onGoClicked` (method) lines 4520-4709, loc 190
- `AppWindow::syncSingleAgentTerminalMirror` (method) lines 5865-6041, loc 177
- `launchHiddenTeamAppInstanceProcess` (helper) lines 1206-1360, loc 155
- `AppWindow::restoreSessionForAutomation` (method) lines 9314-9457, loc 144
