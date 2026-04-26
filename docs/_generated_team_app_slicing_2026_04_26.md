# Slicing Planner Report

## src\team_app\app_window.cpp

- language: `cpp`
- symbols: 342 (188 methods, 154 helpers/functions)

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

#### single_buildOversightPromptFor (score 49, loc 161)

- symbols (1): buildOversightPromptFor
- helper fan-in (1): strictSupervisionRules
- internal cross-calls (2): buildAgentTranscript, strictSupervisionRules
- external call names: 26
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

### Largest Symbols

- `AppWindow::buildLightweightSnapshotJson` (method) lines 8727-9093, loc 367
- `AppWindow::applyConsoleSnapshot` (method) lines 5878-6205, loc 328
- `AppWindow::buildWrapperShellSnapshot` (method) lines 7459-7770, loc 312
- `AppWindow::automationInvoke` (method) lines 6929-7145, loc 217
- `AppWindow::handleAgentTermination` (method) lines 4516-4713, loc 198
- `AppWindow::resumePendingAgentPrompts` (method) lines 3585-3778, loc 194
- `AppWindow::onGoClicked` (method) lines 4891-5080, loc 190
- `AppWindow::syncSingleAgentTerminalMirror` (method) lines 6236-6412, loc 177
- `AppWindow::buildOversightPromptFor` (method) lines 3952-4112, loc 161
- `launchHiddenTeamAppInstanceProcess` (helper) lines 1271-1425, loc 155

## src\team_app\team_workflow_controller.cpp

- language: `cpp`
- symbols: 82 (32 methods, 50 helpers/functions)

### Ranked Candidates

#### build_* (score 49, loc 142)

- symbols (3): buildApprovalState, buildLeaderSupervisionProgressMarker, buildWorkerRedirectProgressMarker
- helper fan-in (0): none
- internal cross-calls (2): hasPendingResume, superviseeIds
- external call names: 18
- Win32 call count: 0
- blockers: none

#### route_* (score 39, loc 143)

- symbols (1): routePromptToAgent
- helper fan-in (0): none
- internal cross-calls (2): nextTag, updateAgentStatus
- external call names: 27
- Win32 call count: 0
- blockers: hot-path method; verify behavior before extraction

#### single_routePromptToAgent (score 39, loc 143)

- symbols (1): routePromptToAgent
- helper fan-in (0): none
- internal cross-calls (2): nextTag, updateAgentStatus
- external call names: 27
- Win32 call count: 0
- blockers: hot-path method; verify behavior before extraction

#### run_* (score 37, loc 173)

- symbols (1): runOversight
- helper fan-in (1): envUnsignedLongLongOrDefault
- internal cross-calls (6): envUnsignedLongLongOrDefault, executionSupervisorIds, hasPendingResume, routePromptToAgent, superviseeIds, updateAgentStatus
- external call names: 24
- Win32 call count: 0
- blockers: none

#### single_runOversight (score 37, loc 173)

- symbols (1): runOversight
- helper fan-in (1): envUnsignedLongLongOrDefault
- internal cross-calls (6): envUnsignedLongLongOrDefault, executionSupervisorIds, hasPendingResume, routePromptToAgent, superviseeIds, updateAgentStatus
- external call names: 24
- Win32 call count: 0
- blockers: none

#### single_recoverStalledAgents (score 28, loc 430)

- symbols (1): recoverStalledAgents
- helper fan-in (5): buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, envDoubleOrDefault, envUnsignedLongLongOrDefault, isExplicitSerialSharedFileContributionTask
- internal cross-calls (9): buildLeaderSupervisionProgressMarker, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, envDoubleOrDefault, envUnsignedLongLongOrDefault, handleCompletedPrompt, hasPendingResume, isExplicitSerialSharedFileContributionTask, nextTag
- external call names: 37
- Win32 call count: 0
- blockers: none

#### launch_* (score 25, loc 237)

- symbols (3): launchWorkerPlanning, launchWorkerExecution, launchSubworkersFor
- helper fan-in (8): expectedSerialSharedFileLineCountForWorker, extractCreatedBacktickFilenameLocal, extractWorkOnlyInPathLocal, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, pathToUtf8, updateWorkerLaneState
- internal cross-calls (11): expectedSerialSharedFileLineCountForWorker, extractCreatedBacktickFilenameLocal, extractWorkOnlyInPathLocal, hasPendingResume, isExactCommandOperationalTask, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, pathToUtf8, routePromptToAgent, updateAgentStatus, updateWorkerLaneState
- external call names: 35
- Win32 call count: 0
- blockers: none

#### misc (score 15, loc 978)

- symbols (23): TeamWorkflowController, maxPlanReviewRounds, nextTag, hasPendingResume, pendingReviewSubjectsForReviewer, completionReviewReachedLimit, directChildAgentIds, teamChatDirectiveTargetIds, leaderExecutionWorkerIds, executionSupervisorIds, superviseeIds, areAllTreeAgentsSettled, ... +11
- helper fan-in (11): analyzePlanStructure, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildStructuralPlanRepairPrompt, envDoubleOrDefault, envUnsignedLongLongOrDefault, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, subplanHasLaunchableStructure, updateWorkerLaneState, withReviewRoundTag
- internal cross-calls (16): analyzePlanStructure, buildLeaderSupervisionProgressMarker, buildRecoveredSharedFileContributionResultFromArtifact, buildRecoveredWorkerResultFromArtifact, buildStructuralPlanRepairPrompt, envDoubleOrDefault, envUnsignedLongLongOrDefault, handleCompletedPrompt, isExplicitSerialSharedFileContributionTask, laneRoundObjectiveFor, launchSubworkersFor, launchWorkerExecution, routePromptToAgent, subplanHasLaunchableStructure, updateWorkerLaneState, withReviewRoundTag
- external call names: 84
- Win32 call count: 0
- blockers: large helper fan-in; prefer header promotion plus atomic duplicate cleanup

### Largest Symbols

- `TeamWorkflowController::handleCompletedPrompt` (method) lines 2244-3076, loc 833
- `TeamWorkflowController::recoverStalledAgents` (method) lines 3374-3803, loc 430
- `TeamWorkflowController::runOversight` (method) lines 3079-3251, loc 173
- `TeamWorkflowController::routePromptToAgent` (method) lines 2099-2241, loc 143
- `TeamWorkflowController::spawnWorkers` (method) lines 1626-1740, loc 115
- `TeamWorkflowController::launchSubworkersFor` (method) lines 1994-2096, loc 103
- `TeamWorkflowController::launchWorkerExecution` (method) lines 1896-1993, loc 98
- `TeamWorkflowController::finishWorkerSubplanReview` (method) lines 1800-1895, loc 96
- `analyzePlanStructure` (helper) lines 956-1043, loc 88
- `buildRecoveredWorkerResultFromArtifact` (helper) lines 282-363, loc 82
