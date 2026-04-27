# Slicing Planner Report

## src\team_app\console_shell.cpp

- language: `cpp`
- symbols: 159 (136 methods, 23 helpers/functions)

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

### Largest Symbols

- `ConsoleShell::startBackgroundPoller` (method) lines 1517-1759, loc 243
- `ConsoleShell::restoreSessionFromPath` (method) lines 1107-1273, loc 167
- `ConsoleShell::buildOversightPromptFor` (method) lines 3469-3630, loc 162
- `ConsoleShell::run` (method) lines 381-521, loc 141
- `ConsoleShell::runCommand` (method) lines 2725-2849, loc 125
- `ConsoleShell::setStartupProfileForAutomation` (method) lines 2565-2686, loc 122
- `ConsoleShell::agentVisibleStatusReason` (method) lines 3270-3387, loc 118
- `ConsoleShell::startTask` (method) lines 910-997, loc 88
- `ConsoleShell::invokeAutomationAction` (method) lines 2352-2438, loc 87
- `ConsoleShell::resetStateForFreshTask` (method) lines 826-909, loc 84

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
- symbols: 99 (60 methods, 39 helpers/functions)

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

#### restore_* (score 34, loc 84)

- symbols (1): restoreState
- helper fan-in (6): agentStatusFromName, agentStatusName, launchProfileFromJson, sessionBackendFromName, sessionBackendName, wideToUtf8
- internal cross-calls (7): agentStatusFromName, agentStatusName, launchProfileFromJson, resetChildHandles, sessionBackendFromName, sessionBackendName, wideToUtf8
- external call names: 15
- Win32 call count: 0
- blockers: none

### Largest Symbols

- `AgentProcess::startReader` (method) lines 1724-1919, loc 196
- `AgentProcess::processStreamJsonLineLocked` (method) lines 1385-1579, loc 195
- `AgentProcess::startStreamJsonRun` (method) lines 1220-1373, loc 154
- `AgentProcess::spawnLegacy` (method) lines 817-964, loc 148
- `AgentProcess::startCodexExecRun` (method) lines 1580-1723, loc 144
- `AgentManager::runCommand` (method) lines 2738-2869, loc 132
- `AgentProcess::spawnConPty` (method) lines 965-1067, loc 103
- `AgentProcess::processCodexExecLineLocked` (method) lines 1125-1208, loc 84
- `AgentProcess::restoreState` (method) lines 2491-2574, loc 84
- `AgentProcess::queuePrompt` (method) lines 1995-2072, loc 78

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

- symbols (14): maxPlanReviewRounds, handleCompletedPrompt, setPhase, spawnWorkers, markRelevantSupervisorsDirty, superviseeIds, updateAgentStatus, markSupervisorDirty, hasPendingResume, teamChatDirectiveTargetIds, leaderExecutionWorkerIds, directChildAgentIds, ... +2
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
