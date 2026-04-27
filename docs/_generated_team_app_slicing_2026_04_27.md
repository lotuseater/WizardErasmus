# Slicing Planner Report

## src\team_app\console_shell.cpp

- language: `cpp`
- symbols: 164 (138 methods, 26 helpers/functions)

### Ranked Candidates

#### on_*Done (score 43, loc 52)

- symbols (1): onValidationDone
- helper fan-in (0): none
- internal cross-calls (4): appendChatLine, persistVisibleStateSoon, startTask, syncPrint
- external call names: 16
- Win32 call count: 0
- blockers: none

#### single_setStartupProfileForAutomation (score 40, loc 122)

- symbols (1): setStartupProfileForAutomation
- helper fan-in (4): optionalJsonStringField, parsePresetField, parseRunModeField, presetName
- internal cross-calls (5): optionalJsonStringField, parsePresetField, parseRunModeField, presetName, requestResumePendingAgentPrompts
- external call names: 17
- Win32 call count: 0
- blockers: none

#### component_29 (score 40, loc 21)

- symbols (2): agentFailedRunSnapshot, getAgentLatestError
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 4
- Win32 call count: 0
- blockers: none

#### sync_* (score 40, loc 7)

- symbols (1): syncPrint
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 4
- Win32 call count: 0
- blockers: none

#### ensure_* (score 37, loc 21)

- symbols (1): ensureProjectTrust
- helper fan-in (0): none
- internal cross-calls (1): requestProjectTrust
- external call names: 5
- Win32 call count: 0
- blockers: none

### Largest Symbols

- `ConsoleShell::startBackgroundPoller` (method) lines 1557-1799, loc 243
- `ConsoleShell::buildSnapshotJson` (method) lines 2221-2429, loc 209
- `ConsoleShell::restoreSessionFromPath` (method) lines 1147-1313, loc 167
- `ConsoleShell::buildOversightPromptFor` (method) lines 3828-3989, loc 162
- `ConsoleShell::run` (method) lines 421-561, loc 141
- `ConsoleShell::runCommand` (method) lines 3084-3208, loc 125
- `ConsoleShell::setStartupProfileForAutomation` (method) lines 2931-3052, loc 122
- `ConsoleShell::buildLightweightSnapshotJson` (method) lines 2430-2548, loc 119
- `ConsoleShell::agentVisibleStatusReason` (method) lines 3629-3746, loc 118
- `ConsoleShell::startTask` (method) lines 950-1037, loc 88

## src\team_app\app_window.cpp

- language: `cpp`
- symbols: 194 (72 methods, 122 helpers/functions)

### Ranked Candidates

#### component_3 (score 40, loc 23)

- symbols (2): isResumeCommand, toUtf8
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 9
- Win32 call count: 0
- blockers: none

#### component_2 (score 20, loc 485)

- symbols (18): setStatusText, queueTeamCreation, refreshSessionTitleUi, processStartupAutomationRequests, toWide, appendRunLogEvent, codexStartupPauseMessage, sendTerminalForAutomation, appendUiTraceTiming, noteWorkflowActivity, showRecentRestoreMenu, cliPresetLabel, ... +6
- helper fan-in (9): compactSessionIdDisplayWide, defaultSessionTitleLabel, defaultWindowCaption, ellipsizeWide, isExecPreset, sessionIdTitlePrefix, setWindowTextIfChanged, shutdownStateBadge, utf8ToWideLocal
- internal cross-calls (9): compactSessionIdDisplayWide, defaultSessionTitleLabel, defaultWindowCaption, ellipsizeWide, isExecPreset, sessionIdTitlePrefix, setWindowTextIfChanged, shutdownStateBadge, utf8ToWideLocal
- external call names: 43
- Win32 call count: 4
- blockers: none

#### misc (score 3, loc 1087)

- symbols (72): AppWindow, setStatusText, refreshSessionTitleUi, isResumeCommand, cliPresetLabel, codexStartupPauseDetail, codexStartupPauseMessage, preserveCodexPromptForRetry, agentHasActiveOrPendingTurn, requestEranaWarmup, dispatchInitialErasmusPlanIfReady, markTerminalSelectionManual, ... +60
- helper fan-in (11): appendStartupTraceLine, compactSessionIdDisplayWide, defaultSessionTitleLabel, defaultWindowCaption, ellipsizeWide, isExecPreset, meaningfulOutputSize, sessionIdTitlePrefix, setWindowTextIfChanged, shutdownStateBadge, utf8ToWideLocal
- internal cross-calls (11): appendStartupTraceLine, compactSessionIdDisplayWide, defaultSessionTitleLabel, defaultWindowCaption, ellipsizeWide, isExecPreset, meaningfulOutputSize, sessionIdTitlePrefix, setWindowTextIfChanged, shutdownStateBadge, utf8ToWideLocal
- external call names: 119
- Win32 call count: 6
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

### Largest Symbols

- `launchHiddenTeamAppInstanceProcess` (helper) lines 659-813, loc 155
- `appendStructuredRichText` (helper) lines 1646-1724, loc 79
- `AppWindow::processStartupAutomationRequests` (method) lines 2766-2819, loc 54
- `normalizeConsoleSnapshotForUi` (helper) lines 335-388, loc 54
- `saveBitmapToFile` (helper) lines 1324-1376, loc 53
- `AppWindow::showRecentRestoreMenu` (method) lines 2915-2966, loc 52
- `launchAndAttachHiddenConsoleRuntime` (helper) lines 815-866, loc 52
- `AppWindow::queueTeamCreation` (method) lines 3387-3437, loc 51
- `compactSessionIdDisplayUtf8` (helper) lines 2289-2339, loc 51
- `drawOwnerTab` (helper) lines 1274-1322, loc 49

## src\team_app\session_restore_service.cpp

- language: `cpp`
- symbols: 72 (10 methods, 62 helpers/functions)

### Ranked Candidates

#### single_replayRestoreSessions (score 46, loc 229)

- symbols (1): replayRestoreSessions
- helper fan-in (3): isRestorableRuntimeSessionState, normalizeRestoredPlanningGateState, repairRestoredPlannedWorkersInTree
- internal cross-calls (3): isRestorableRuntimeSessionState, normalizeRestoredPlanningGateState, repairRestoredPlannedWorkersInTree
- external call names: 25
- Win32 call count: 0
- blockers: none

#### single_writeRestorableSessionState (score 34, loc 249)

- symbols (1): writeRestorableSessionState
- helper fan-in (7): archivedRestoreStatePathForSession, attachSidecarRef, removeIfExists, restoreSidecarPath, sharedRecentSessionIndexPath, utf8PathString, writeJsonAtomic
- internal cross-calls (7): archivedRestoreStatePathForSession, attachSidecarRef, removeIfExists, restoreSidecarPath, sharedRecentSessionIndexPath, utf8PathString, writeJsonAtomic
- external call names: 39
- Win32 call count: 0
- blockers: none

#### single_refreshRecentRestoreEntries (score 34, loc 211)

- symbols (1): refreshRecentRestoreEntries
- helper fan-in (7): archivedRestoreStatePathForSession, classifyPersistedShutdownState, loadNamedRestoreSidecar, mergeRuntimeLivenessPayload, recentSessionDiscoveryRoots, repairMissingRestoreMainFile, sharedRecentSessionIndexPath
- internal cross-calls (7): archivedRestoreStatePathForSession, classifyPersistedShutdownState, loadNamedRestoreSidecar, mergeRuntimeLivenessPayload, recentSessionDiscoveryRoots, repairMissingRestoreMainFile, sharedRecentSessionIndexPath
- external call names: 39
- Win32 call count: 0
- blockers: none

#### single_findRestoreEntry (score 34, loc 148)

- symbols (1): findRestoreEntry
- helper fan-in (7): archivedRestoreStatePathForSession, classifyPersistedShutdownState, loadNamedRestoreSidecar, mergeRuntimeLivenessPayload, recentSessionDiscoveryRoots, repairMissingRestoreMainFile, sharedRecentSessionIndexPath
- internal cross-calls (7): archivedRestoreStatePathForSession, classifyPersistedShutdownState, loadNamedRestoreSidecar, mergeRuntimeLivenessPayload, recentSessionDiscoveryRoots, repairMissingRestoreMainFile, sharedRecentSessionIndexPath
- external call names: 27
- Win32 call count: 0
- blockers: none

#### component_1 (score 25, loc 1989)

- symbols (9): buildSnapshot, buildRestorableSessionState, writeRestorableSessionState, persistRestorableSessionState, replayRestoreSessions, refreshRecentRestoreEntries, findRestoreEntry, resolveRestoreStatePath, loadRestoreState
- helper fan-in (48): activeInstancesFromBeacon, archivedRestoreStatePathForSession, attachSidecarRef, chatLineFromJson, chatLineToJson, classifyPersistedShutdownState, compactSessionIdDisplay, completionReviewStateFromJson, completionReviewStateToJson, followUpItemFromJson, followUpItemToJson, interventionFromJson, interventionToJson, isRestorableRuntimeSessionState, launchPresetFromName, launchPresetNameLocal, launchProfileFromJson, loadNamedRestoreSidecar, mergeRuntimeLivenessPayload, normalizeRestoredPlanningGateState
- internal cross-calls (48): activeInstancesFromBeacon, archivedRestoreStatePathForSession, attachSidecarRef, chatLineFromJson, chatLineToJson, classifyPersistedShutdownState, compactSessionIdDisplay, completionReviewStateFromJson, completionReviewStateToJson, followUpItemFromJson, followUpItemToJson, interventionFromJson, interventionToJson, isRestorableRuntimeSessionState, launchPresetFromName, launchPresetNameLocal, launchProfileFromJson, loadNamedRestoreSidecar, mergeRuntimeLivenessPayload, normalizeRestoredPlanningGateState
- external call names: 111
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

### Largest Symbols

- `SessionRestoreService::loadRestoreState` (method) lines 1536-2027, loc 492
- `SessionRestoreService::buildSnapshot` (method) lines 1216-1535, loc 320
- `SessionRestoreService::buildRestorableSessionState` (method) lines 2719-3025, loc 307
- `SessionRestoreService::writeRestorableSessionState` (method) lines 3026-3274, loc 249
- `SessionRestoreService::replayRestoreSessions` (method) lines 2028-2256, loc 229
- `SessionRestoreService::refreshRecentRestoreEntries` (method) lines 2339-2549, loc 211
- `SessionRestoreService::findRestoreEntry` (method) lines 2550-2697, loc 148
- `SessionRestoreService::repairRestoredRuntimeState` (method) lines 2257-2338, loc 82
- `repairMissingRestoreMainFile` (helper) lines 583-645, loc 63
- `compactSessionIdDisplay` (helper) lines 129-179, loc 51

## src\team_app\agent_process.cpp

- language: `cpp`
- symbols: 112 (64 methods, 48 helpers/functions)

### Ranked Candidates

#### apply_* (score 55, loc 5)

- symbols (1): applyLaunchProfile
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 2
- Win32 call count: 0
- blockers: none

#### single_processStreamJsonLineLocked (score 46, loc 195)

- symbols (1): processStreamJsonLineLocked
- helper fan-in (2): looksTransientCodexFailure, trim
- internal cross-calls (3): appendPlainLocked, looksTransientCodexFailure, trim
- external call names: 21
- Win32 call count: 0
- blockers: none

#### build_* (score 34, loc 168)

- symbols (4): buildCodexExecCommandLine, buildConPtyCommandLine, buildLegacyCommandLine, buildStreamJsonCommandLine
- helper fan-in (6): appendClaudeReasoningEffortArg, appendCommandPrefix, needsCmdWrapper, quoteCmdArg, splitResolvedCommandArgs, utf8ToWide
- internal cross-calls (7): appendClaudeReasoningEffortArg, appendCommandPrefix, needsCmdWrapper, quoteCmdArg, resolvedCommand, splitResolvedCommandArgs, utf8ToWide
- external call names: 19
- Win32 call count: 0
- blockers: none

#### restore_* (score 31, loc 84)

- symbols (1): restoreState
- helper fan-in (7): agentStatusFromName, agentStatusName, launchProfileFromJson, sessionBackendFromName, sessionBackendName, utf8ToWide, wideToUtf8
- internal cross-calls (8): agentStatusFromName, agentStatusName, launchProfileFromJson, resetChildHandles, sessionBackendFromName, sessionBackendName, utf8ToWide, wideToUtf8
- external call names: 14
- Win32 call count: 0
- blockers: none

#### single_startReader (score 30, loc 196)

- symbols (1): startReader
- helper fan-in (3): looksTransientCodexFailure, tailForDiagnostic, trim
- internal cross-calls (7): appendChunk, appendPlainLocked, looksTransientCodexFailure, processCodexExecLineLocked, processStreamJsonLineLocked, tailForDiagnostic, trim
- external call names: 22
- Win32 call count: 2
- blockers: none

### Largest Symbols

- `AgentProcess::startReader` (method) lines 2000-2195, loc 196
- `AgentProcess::processStreamJsonLineLocked` (method) lines 1661-1855, loc 195
- `AgentProcess::startStreamJsonRun` (method) lines 1496-1649, loc 154
- `AgentProcess::spawnLegacy` (method) lines 1046-1193, loc 148
- `AgentProcess::startCodexExecRun` (method) lines 1856-1999, loc 144
- `AgentManager::runCommand` (method) lines 3014-3145, loc 132
- `AgentProcess::spawnConPty` (method) lines 1194-1296, loc 103
- `AgentProcess::processCodexExecLineLocked` (method) lines 1401-1484, loc 84
- `AgentProcess::restoreState` (method) lines 2767-2850, loc 84
- `AgentProcess::queuePrompt` (method) lines 2271-2348, loc 78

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

#### component_2 (score 21, loc 1167)

- symbols (14): maxPlanReviewRounds, handleCompletedPrompt, superviseeIds, teamChatDirectiveTargetIds, hasPendingResume, setPhase, updateAgentStatus, spawnWorkers, markRelevantSupervisorsDirty, markSupervisorDirty, leaderExecutionWorkerIds, directChildAgentIds, ... +2
- helper fan-in (8): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, looksLikeOperationalInProgressReply
- internal cross-calls (8): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, looksLikeOperationalInProgressReply
- external call names: 117
- Win32 call count: 0
- blockers: hot-path method; verify behavior before extraction

#### handle_* (score 15, loc 847)

- symbols (1): handleCompletedPrompt
- helper fan-in (8): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, looksLikeOperationalInProgressReply
- internal cross-calls (17): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, hasPendingResume, looksLikeOperationalInProgressReply, markRelevantSupervisorsDirty, markSupervisorDirty, maxPlanReviewRounds, setPhase, spawnWorkers, superviseeIds, teamChatDirectiveTargetIds, updateAgentStatus
- external call names: 91
- Win32 call count: 0
- blockers: hot-path method; verify behavior before extraction

#### single_handleCompletedPrompt (score 15, loc 847)

- symbols (1): handleCompletedPrompt
- helper fan-in (8): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, looksLikeOperationalInProgressReply
- internal cross-calls (17): analyzePlanStructure, buildSerialSharedFileNoProgressRetryPrompt, buildStructuralPlanRepairPrompt, buildVerifiedSharedFileContributionResultFromStructuredReply, exactOperationalResultNeedsRetry, hasActiveWorkerTurn, hasConcreteOperationalEvidence, hasPendingResume, looksLikeOperationalInProgressReply, markRelevantSupervisorsDirty, markSupervisorDirty, maxPlanReviewRounds, setPhase, spawnWorkers, superviseeIds, teamChatDirectiveTargetIds, updateAgentStatus
- external call names: 91
- Win32 call count: 0
- blockers: hot-path method; verify behavior before extraction

### Largest Symbols

- `TeamWorkflowController::handleCompletedPrompt` (method) lines 1309-2155, loc 847
- `TeamWorkflowController::spawnWorkers` (method) lines 1192-1306, loc 115
- `analyzePlanStructure` (helper) lines 564-651, loc 88
- `extractConcreteCreativeContribution` (helper) lines 315-363, loc 49
- `parseStructuredSharedFileWorkerReply` (helper) lines 98-138, loc 41
- `buildVerifiedSharedFileContributionResultFromStructuredReply` (helper) lines 140-177, loc 38
- `buildSerialSharedFileNoProgressRetryPrompt` (helper) lines 179-215, loc 37
- `hasTaggedLeaderTurn` (helper) lines 911-946, loc 36
- `completedResultIsReviewable` (helper) lines 722-756, loc 35
- `TeamWorkflowController::leaderExecutionWorkerIds` (method) lines 961-994, loc 34

## src\team_app\automation_controller.cpp

- language: `cpp`
- symbols: 34 (15 methods, 19 helpers/functions)

### Ranked Candidates

#### build_* (score 43, loc 349)

- symbols (3): buildV1Snapshot, buildLightweightV1Snapshot, buildBeaconEntry
- helper fan-in (4): beaconPath, envUnsignedLongLongOrDefault, headExcerpt, utf8PathString
- internal cross-calls (4): beaconPath, envUnsignedLongLongOrDefault, headExcerpt, utf8PathString
- external call names: 32
- Win32 call count: 0
- blockers: none

#### single_buildV1Snapshot (score 43, loc 144)

- symbols (1): buildV1Snapshot
- helper fan-in (4): beaconPath, envUnsignedLongLongOrDefault, headExcerpt, utf8PathString
- internal cross-calls (4): beaconPath, envUnsignedLongLongOrDefault, headExcerpt, utf8PathString
- external call names: 29
- Win32 call count: 0
- blockers: none

#### component_1 (score 25, loc 1345)

- symbols (14): init, refreshBeaconLifecycle, pruneStaleArtifactDirectories, appendRunLogEvent, initRunLog, poll, shutdown, writeBeaconFile, buildBeaconEntry, attachResponseEnvelope, buildV1Snapshot, removeBeaconEntry, ... +2
- helper fan-in (18): appendFile, beaconPath, compactJsonLinesTail, defaultRunArtifactRoot, envUnsignedLongLongOrDefault, headExcerpt, normalizeSnapshotForInspectRevision, parseBeaconInstancesPayload, readBeaconTick, responseFileHasSeq, revisionForJsonPayload, revisionForTextPayload, sanitizeFilePart, sanitizeJsonForDump, snapshotSelectionIncoherent, timestampForFilename, touchFile, utf8PathString
- internal cross-calls (18): appendFile, beaconPath, compactJsonLinesTail, defaultRunArtifactRoot, envUnsignedLongLongOrDefault, headExcerpt, normalizeSnapshotForInspectRevision, parseBeaconInstancesPayload, readBeaconTick, responseFileHasSeq, revisionForJsonPayload, revisionForTextPayload, sanitizeFilePart, sanitizeJsonForDump, snapshotSelectionIncoherent, timestampForFilename, touchFile, utf8PathString
- external call names: 98
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

#### misc (score 25, loc 1019)

- symbols (12): init, initRunLog, appendRunLogEvent, cleanupArtifacts, attachResponseEnvelope, markActivity, refreshBeaconLifecycle, pruneStaleArtifactDirectories, poll, shutdown, writeBeaconFile, removeBeaconEntry
- helper fan-in (18): appendFile, beaconPath, compactJsonLinesTail, defaultRunArtifactRoot, envUnsignedLongLongOrDefault, headExcerpt, normalizeSnapshotForInspectRevision, parseBeaconInstancesPayload, readBeaconTick, responseFileHasSeq, revisionForJsonPayload, revisionForTextPayload, sanitizeFilePart, sanitizeJsonForDump, snapshotSelectionIncoherent, timestampForFilename, touchFile, utf8PathString
- internal cross-calls (21): appendFile, beaconPath, buildBeaconEntry, buildLightweightV1Snapshot, buildV1Snapshot, compactJsonLinesTail, defaultRunArtifactRoot, envUnsignedLongLongOrDefault, headExcerpt, normalizeSnapshotForInspectRevision, parseBeaconInstancesPayload, readBeaconTick, responseFileHasSeq, revisionForJsonPayload, revisionForTextPayload, sanitizeFilePart, sanitizeJsonForDump, snapshotSelectionIncoherent, timestampForFilename, touchFile
- external call names: 87
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

#### single_poll (score 25, loc 585)

- symbols (1): poll
- helper fan-in (11): appendFile, beaconPath, compactJsonLinesTail, headExcerpt, normalizeSnapshotForInspectRevision, responseFileHasSeq, revisionForJsonPayload, revisionForTextPayload, sanitizeJsonForDump, snapshotSelectionIncoherent, utf8PathString
- internal cross-calls (16): appendFile, attachResponseEnvelope, beaconPath, buildLightweightV1Snapshot, buildV1Snapshot, compactJsonLinesTail, headExcerpt, markActivity, normalizeSnapshotForInspectRevision, refreshBeaconLifecycle, responseFileHasSeq, revisionForJsonPayload, revisionForTextPayload, sanitizeJsonForDump, snapshotSelectionIncoherent, utf8PathString
- external call names: 55
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

### Largest Symbols

- `AutomationController::poll` (method) lines 1009-1593, loc 585
- `AutomationController::buildV1Snapshot` (method) lines 446-589, loc 144
- `AutomationController::buildBeaconEntry` (method) lines 830-945, loc 116
- `AutomationController::refreshBeaconLifecycle` (method) lines 716-829, loc 114
- `AutomationController::init` (method) lines 302-391, loc 90
- `AutomationController::buildLightweightV1Snapshot` (method) lines 590-678, loc 89
- `AutomationController::pruneStaleArtifactDirectories` (method) lines 946-1008, loc 63
- `AutomationController::removeBeaconEntry` (method) lines 1616-1669, loc 54
- `compactJsonLinesTail` (helper) lines 212-259, loc 48
- `AutomationController::attachResponseEnvelope` (method) lines 679-707, loc 29
