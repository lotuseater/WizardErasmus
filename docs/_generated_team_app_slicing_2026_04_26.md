# Slicing Planner Report

## src\team_app\team_workflow_controller.cpp

- language: `cpp`
- symbols: 53 (21 methods, 32 helpers/functions)

### Ranked Candidates

#### misc (score 49, loc 429)

- symbols (20): TeamWorkflowController, maxPlanReviewRounds, nextTag, hasPendingResume, pendingReviewSubjectsForReviewer, completionReviewReachedLimit, directChildAgentIds, teamChatDirectiveTargetIds, leaderExecutionWorkerIds, executionSupervisorIds, superviseeIds, areAllTreeAgentsSettled, ... +8
- helper fan-in (2): analyzePlanStructure, buildStructuralPlanRepairPrompt
- internal cross-calls (2): analyzePlanStructure, buildStructuralPlanRepairPrompt
- external call names: 59
- Win32 call count: 0
- blockers: none

#### component_2 (score 21, loc 1153)

- symbols (14): maxPlanReviewRounds, handleCompletedPrompt, hasPendingResume, teamChatDirectiveTargetIds, superviseeIds, markSupervisorDirty, spawnWorkers, setPhase, updateAgentStatus, markRelevantSupervisorsDirty, directChildAgentIds, leaderExecutionWorkerIds, ... +2
- helper fan-in (8): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, looksLikeOperationalInProgressReply
- internal cross-calls (8): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, looksLikeOperationalInProgressReply
- external call names: 117
- Win32 call count: 0
- blockers: hot-path method; verify behavior before extraction

#### handle_* (score 15, loc 833)

- symbols (1): handleCompletedPrompt
- helper fan-in (8): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, looksLikeOperationalInProgressReply
- internal cross-calls (17): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, hasPendingResume, looksLikeOperationalInProgressReply, markRelevantSupervisorsDirty, markSupervisorDirty, maxPlanReviewRounds, setPhase, spawnWorkers, superviseeIds, teamChatDirectiveTargetIds, updateAgentStatus
- external call names: 90
- Win32 call count: 0
- blockers: hot-path method; verify behavior before extraction

#### single_handleCompletedPrompt (score 15, loc 833)

- symbols (1): handleCompletedPrompt
- helper fan-in (8): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, looksLikeOperationalInProgressReply
- internal cross-calls (17): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, hasPendingResume, looksLikeOperationalInProgressReply, markRelevantSupervisorsDirty, markSupervisorDirty, maxPlanReviewRounds, setPhase, spawnWorkers, superviseeIds, teamChatDirectiveTargetIds, updateAgentStatus
- external call names: 90
- Win32 call count: 0
- blockers: hot-path method; verify behavior before extraction

### Largest Symbols

- `TeamWorkflowController::handleCompletedPrompt` (method) lines 1309-2141, loc 833
- `TeamWorkflowController::spawnWorkers` (method) lines 1192-1306, loc 115
- `analyzePlanStructure` (helper) lines 564-651, loc 88
- `extractConcreteCreativeContribution` (helper) lines 315-363, loc 49
- `parseStructuredSharedFileWorkerReply` (helper) lines 98-138, loc 41
- `buildVerifiedSharedFileContributionResultFromStructuredReply` (helper) lines 140-177, loc 38
- `buildSerialSharedFileNoProgressRetryPrompt` (helper) lines 179-215, loc 37
- `hasTaggedLeaderTurn` (helper) lines 911-946, loc 36
- `completedResultIsReviewable` (helper) lines 722-756, loc 35
- `TeamWorkflowController::leaderExecutionWorkerIds` (method) lines 961-994, loc 34

## src\team_app\app_window.cpp

- language: `cpp`
- symbols: 265 (129 methods, 136 helpers/functions)

### Ranked Candidates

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
- internal cross-calls (22): appendRunLogEvent, buildAgentTranscript, buildTreeAgentFromSnapshotMaps, chatLineFromAutomationJson, comboIndexForTeamRunMode, displayNameForAgentId, jsonArrayValueOr, jsonBoolValueOr, jsonObjectValueOr, jsonStringValueOr, launchPresetFromName, launchProfileFromJson, markSummaryDirty, normalizeConsoleSnapshotForUi, phaseFromLabel, queueTerminalSelectionRefresh, recentRestoreEntryFromAutomationJson, refreshSessionTitleUi, setStatusText, teamRunModeFromComboIndex
- external call names: 50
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
- internal cross-calls (16): buildTreeAgentFromSnapshotMaps, comboIndexForTeamRunMode, jsonArrayValueOr, jsonBoolValueOr, jsonObjectValueOr, jsonStringValueOr, launchPresetFromName, launchProfileFromJson, phaseFromLabel, queueTerminalSelectionRefresh, recentRestoreEntryFromAutomationJson, refreshSessionTitleUi, setStatusText, teamRunModeFromComboIndex, toWide, treeAgentFromAutomationJson
- external call names: 30
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

#### single_buildWrapperShellSnapshot (score 25, loc 312)

- symbols (1): buildWrapperShellSnapshot
- helper fan-in (8): appendTreeChildrenByAgent, controlText, jsonArrayValueOr, jsonObjectValueOr, jsonStringValueOr, launchProfileToJson, utf8PathString, wideToUtf8Local
- internal cross-calls (10): appendTreeChildrenByAgent, buildManagedTerminalSnapshot, controlText, jsonArrayValueOr, jsonObjectValueOr, jsonStringValueOr, launchProfileToJson, toUtf8, utf8PathString, wideToUtf8Local
- external call names: 46
- Win32 call count: 0
- blockers: none

#### single_automationInvoke (score 23, loc 217)

- symbols (1): automationInvoke
- helper fan-in (2): jsonStringField, parseAutomationInvokeAction
- internal cross-calls (13): appendUiTraceTiming, automationSelectTreeAgent, closeInstanceForAutomation, interruptActiveAgentRun, jsonStringField, parseAutomationInvokeAction, recoverCompletedOperationalWorkersFromArtifacts, requestResumePendingAgentPrompts, restoreSessionForAutomation, scheduleRebuildAllInstances, scheduleSelfRebuild, submitFollowUpForAutomation, submitInitialPromptForAutomation
- external call names: 20
- Win32 call count: 1
- blockers: none

#### single_onGoClicked (score 21, loc 190)

- symbols (1): onGoClicked
- helper fan-in (4): controlText, deriveSessionTitle, detectProjectPath, envUnsignedLongLongOrDefault
- internal cross-calls (16): abandonProjectScanThread, appendRunLogEvent, cliPresetLabel, controlText, deriveSessionTitle, detectProjectPath, dispatchInitialErasmusPlanIfReady, envUnsignedLongLongOrDefault, refreshSessionTitleUi, requestEranaWarmup, resetTerminalSelectionTracking, setPhase, setStatusText, teamRunModeFromComboIndex, toUtf8, toWide
- external call names: 34
- Win32 call count: 2
- blockers: none

#### on_* (score 19, loc 268)

- symbols (6): onTerminalAgentRouted, onGoClicked, onChatLine, onRunLogEvent, onStateAuditIssue, onAgentStatusChanged
- helper fan-in (7): appendStateAuditIssueMarkdown, controlText, deriveSessionTitle, detectProjectPath, envUnsignedLongLongOrDefault, findTreeItemById, updateTreeItemText
- internal cross-calls (20): abandonProjectScanThread, appendRunLogEvent, appendStateAuditIssueMarkdown, cliPresetLabel, controlText, deriveSessionTitle, detectProjectPath, dispatchInitialErasmusPlanIfReady, envUnsignedLongLongOrDefault, findTreeItemById, refreshSessionTitleUi, requestEranaWarmup, resetTerminalSelectionTracking, setPhase, setStatusText, shouldAutoFocusTerminalRoute, teamRunModeFromComboIndex, toUtf8, toWide, updateTreeItemText
- external call names: 40
- Win32 call count: 3
- blockers: none

#### component_2 (score 0, loc 4409)

- symbols (100): setStatusText, applyConsoleSnapshot, onGoClicked, queueTeamCreation, pollConsoleRuntime, refreshSessionTitleUi, teamRunModeFromComboIndex, queueTerminalSelectionRefresh, toWide, comboIndexForTeamRunMode, flushPendingConsoleUiState, resetTerminalSelectionTracking, ... +88
- helper fan-in (49): appendTreeChildrenByAgent, buildTreeAgentFromSnapshotMaps, chatLineFromAutomationJson, compactSessionIdDisplayWide, controlText, defaultSessionTitleLabel, defaultWindowCaption, deriveSessionTitle, describeCurrentException, detectProjectPath, displayNameForAgentId, effectiveInstanceId, ellipsizeWide, ensureSelfInstanceInList, envUnsignedLongLongOrDefault, extractCommandOptionInt, extractCommandOptionValue, extractWorkOnlyInPath, findTreeItemById, isExecPreset
- internal cross-calls (49): appendTreeChildrenByAgent, buildTreeAgentFromSnapshotMaps, chatLineFromAutomationJson, compactSessionIdDisplayWide, controlText, defaultSessionTitleLabel, defaultWindowCaption, deriveSessionTitle, describeCurrentException, detectProjectPath, displayNameForAgentId, effectiveInstanceId, ellipsizeWide, ensureSelfInstanceInList, envUnsignedLongLongOrDefault, extractCommandOptionInt, extractCommandOptionValue, extractWorkOnlyInPath, findTreeItemById, isExecPreset
- external call names: 233
- Win32 call count: 41
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

#### misc (score 0, loc 2928)

- symbols (105): AppWindow, setStatusText, refreshSessionTitleUi, abandonProjectScanThread, startProjectScan, isResumeCommand, cliPresetLabel, codexStartupPauseDetail, codexStartupPauseMessage, preserveCodexPromptForRetry, recoverCompletedOperationalWorkersFromArtifacts, agentHasActiveOrPendingTurn, ... +93
- helper fan-in (31): appendStartupTraceLine, compactSessionIdDisplayWide, controlText, defaultSessionTitleLabel, defaultWindowCaption, describeCurrentException, effectiveInstanceId, ellipsizeWide, ensureSelfInstanceInList, envUnsignedLongLongOrDefault, extractCommandOptionInt, extractCommandOptionValue, extractWorkOnlyInPath, findTreeItemById, isExecPreset, jsonObjectValueOr, jsonStringField, jsonStringValueOr, launchProfileToJson, meaningfulOutputSize
- internal cross-calls (41): appendStartupTraceLine, applyConsoleChatSnapshot, applyConsoleInspectPayload, applyConsoleSnapshot, applyConsoleSummaryText, applyConsoleTerminalSnapshots, buildAgentTranscript, buildManagedTerminalSnapshot, buildSharedSessionPreview, compactSessionIdDisplayWide, controlText, defaultSessionTitleLabel, defaultWindowCaption, describeCurrentException, effectiveInstanceId, ellipsizeWide, ensureSelfInstanceInList, envUnsignedLongLongOrDefault, extractCommandOptionInt, extractCommandOptionValue
- external call names: 204
- Win32 call count: 44
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

### Largest Symbols

- `AppWindow::buildLightweightSnapshotJson` (method) lines 6714-7080, loc 367
- `AppWindow::applyConsoleSnapshot` (method) lines 4405-4732, loc 328
- `AppWindow::buildWrapperShellSnapshot` (method) lines 5676-5987, loc 312
- `AppWindow::automationInvoke` (method) lines 5146-5362, loc 217
- `AppWindow::onGoClicked` (method) lines 3716-3905, loc 190
- `launchHiddenTeamAppInstanceProcess` (helper) lines 1154-1308, loc 155
- `AppWindow::restoreSessionForAutomation` (method) lines 7707-7850, loc 144
- `AppWindow::recoverCompletedOperationalWorkersFromArtifacts` (method) lines 3283-3401, loc 119
- `AppWindow::startConsoleInspectRequest` (method) lines 4047-4156, loc 110
- `AppWindow::startProjectScan` (method) lines 3033-3140, loc 108
