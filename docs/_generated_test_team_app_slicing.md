# Team App Test Split Map

Generated during the `src/team_app/test_team_app.py` slicing pass.

## Compatibility Entry Points

- `src/team_app/test_team_app.py` is now a compatibility aggregator for the
  historical import and command-line surface.
- Direct module loading of `test_team_app` exposes 150 tests.
- Public top-level helper/class compatibility was checked against
  `HEAD:src/team_app/test_team_app.py`: 90 old public definitions, 0 missing
  from the aggregator module.
- Public top-level assignment compatibility was also checked: 6 old public
  assignment names, 0 missing from the aggregator module.
- Known external import consumers still import cleanly:
  `tests/integration/python/test_gemini_ui.py`,
  `tests/integration/python/test_multi_agent_dependency.py`,
  `src/team_app/reproduce_gemini_issue.py`, and
  `src/team_app/test_team_app_erana.py`.
- Broad `unittest` discovery with `test_team_app*.py` skips the aggregator shim
  through `load_tests` to avoid double-counting the split modules.
- Broad `pytest` collection skips compatibility aggregators unless explicitly
  named, using `src/team_app/conftest.py`.
- If an aggregator and its split files are explicitly named in one pytest
  command, aggregator items are deselected so only split-file node IDs run.

## Split Files

### `src/team_app/test_team_app_support.py`

Shared helpers, automation client re-exports, process tracking, filesystem
fixtures, launcher helpers, and test base classes. This file intentionally owns
no `Test*` classes.

### `src/team_app/test_team_app_automation.py`

UI automation, shell startup, prompt entry, output viewer, and visible wrapper
responsiveness tests.

- `TestAutomationClientResponseCache`
- `TestUiAutomation`
- `TestSidebarArt`
- `TestChatPromptEntryAndHistory`
- `TestOutputViewerResponsiveness`
- `TestVisibleWrapperDragResponsiveness`

### `src/team_app/test_team_app_restore.py`

Compatibility aggregator for restore tests. Direct pytest/unittest loading
exposes 21 tests; broad collection uses the restore subtopic files below. It
has a `load_tests` guard so broad unittest discovery does not double-count
restore tests.

### `src/team_app/test_team_app_restore_launcher.py`

Restore launcher-switch recovery tests. The launcher-switch Codex relaunch
case waits for hidden-console controls to be idle before driving the command
override, avoiding a restored-console busy-control timeout while preserving
capture proof through `fake_codex_exec.py`.

- `TestRestoreLauncherSwitchRecovery`

### `src/team_app/test_team_app_restore_audit.py`

Session restore and state-audit repair tests.

- `TestSessionRestore`
- `TestStateAuditRestoreRecovery`
- `TestStateAuditStatusRepair`

### `src/team_app/test_team_app_restore_recent.py`

Recent restore and abrupt-session discovery tests.

- `TestRecentRestoreSessions`
- `TestAbruptSessionDiscovery`

### `src/team_app/test_team_app_restore_validation.py`

Validation follow-up restore, non-actionable subplan restore, and restore
responsiveness tests.

- `TestValidationAutoFollowUpOnRestore`
- `TestRestoreAuditRepairsNonActionableWorkerSubplanReview`
- `TestRestoreResponsiveness`

### `src/team_app/test_team_app_workflows.py`

Compatibility aggregator for workflow tests. Direct pytest collection exposes
68 tests; broad collection uses the workflow subtopic files below. Like the
root aggregator, it has a `load_tests` guard so broad unittest discovery does
not double-count workflow tests.

### `src/team_app/test_team_app_workflows_basics.py`

Launcher selection, project scanner, connectivity, simple prompt, multi-worker
file write, and run logging tests.

- `TestFenrusLauncherSelector`
- `TestProjectScannerBoundary`
- `TestProjectScannerCliContract`
- `TestConnectivityOverride`
- `TestSimpleHiPromptDoesNotCrash`
- `TestSimpleHiPromptWithFailingLauncherDoesNotCrash`
- `TestMultiWorkerFileWriteWorkflow`
- `TestRunLogging`

### `src/team_app/test_team_app_workflows_pipeline.py`

Plan review, launch profile refresh, deterministic pipeline, simple mode,
result approval, and validation rework tests.

- `TestPlanReviewRevisionLimit`
- `TestCodexLaunchProfileRefresh`
- `TestDeterministicPipeline`
- `TestSimpleModePipeline`
- `TestSubworkerResultApproval`
- `TestWorkerResultApproval`
- `TestSimpleModeValidationRework`
- `TestFullValidationRework`

### `src/team_app/test_team_app_workflows_validation.py`

Validation follow-up, team plan, and leader chat tests.

- `TestValidationAutoFollowUp`
- `TestValidationFollowUpIndicator`
- `TestTeamPlanFile`
- `TestLeadersChatBootstrap`

### `src/team_app/test_team_app_workflows_recovery.py`

Codex resume, startup trust recovery, health/watchdog recovery, leader
oversight, team chat follow-up, subplan revision, trust prompt, and related
recovery tests.

- `TestCodexResume`
- `TestCodexStartupTrustRecovery`
- `TestHealthRecovery`
- `TestServerWaitAwareness`
- `TestLeaderServerWaitRecovery`
- `TestPeriodicStateAuditRecovery`
- `TestHealthRecoveryLoopGuard`
- `TestLeaderOversight`
- `TestTeamChatFollowUps`
- `TestWorkerSubplanRevision`
- `TestNonActionableWorkerSubplanReview`
- `TestTrustPromptAutomation`

### `src/team_app/test_team_app_workflows_models.py`

Project scan recovery, subworker model assignment/escalation, standalone
classifier, and MCP bootstrap source contract tests.

- `TestProjectScanRecovery`
- `TestSubworkerModelAssignment`
- `TestSubworkerEscalationOnReviewReject`
- `TestSubworkerClassifierStandalone`
- `TestMcpBootstrapSourceContracts`

### `src/team_app/test_team_app_console.py`

Hidden console, GUI console wrapper, multi-instance, overlap, and launcher
detachment tests.

- `TestGuiConsoleWrapper`
- `TestConsoleShellInteractive`
- `TestMultiInstanceIsolation`
- `TestMultiInstanceOverlap`
- `TestLauncherDetachment`

### `src/team_app/test_team_app_real_launchers.py`

Compatibility aggregator for real launcher smoke and canary tests. Direct
pytest/unittest loading exposes 13 tests; broad collection uses the
implementation file below.

### `src/team_app/test_team_app_real_launchers_impl.py`

Real launcher smoke and canary implementation, including the lower-frequency
real Codex story/dialog task.

- `TestRealClaudeCode`
- `TestRealLaunchers`

## Verification Commands

Use the narrow checks first:

```powershell
Set-Location src/team_app
python -m py_compile test_team_app.py test_team_app_support.py test_team_app_automation.py test_team_app_restore.py test_team_app_restore_launcher.py test_team_app_restore_audit.py test_team_app_restore_recent.py test_team_app_restore_validation.py test_team_app_workflows.py test_team_app_workflows_basics.py test_team_app_workflows_pipeline.py test_team_app_workflows_validation.py test_team_app_workflows_recovery.py test_team_app_workflows_models.py test_team_app_console.py test_team_app_real_launchers.py test_team_app_real_launchers_impl.py
python -m unittest test_team_app_automation.TestAutomationClientResponseCache test_team_app_workflows_models.TestSubworkerClassifierStandalone test_team_app_real_launchers.TestRealLaunchers.test_real_codex_visual_prompt_is_compact_and_execution_oriented test_team_app_real_launchers.TestRealLaunchers.test_real_codex_dialog_prompt_preserves_explicit_five_worker_turn_taking test_team_app_real_launchers.TestRealLaunchers.test_wizard_pwsh_exe_for_tests_honors_explicit_path test_team_app_real_launchers.TestRealLaunchers.test_wizard_pwsh_exe_for_tests_skips_stale_release_publish
python -m unittest test_team_app_restore.TestRestoreLauncherSwitchRecovery.test_restored_paused_claude_work_relaunches_on_codex_after_launcher_switch test_team_app_restore.TestRestoreLauncherSwitchRecovery.test_restored_launcher_switch_fixture_exports_visible_status_parity
```

Collection checks:

```powershell
python -m pytest --collect-only -q src/team_app/test_team_app.py
python -m pytest --collect-only -q src/team_app
python -c "import pathlib, sys, unittest; sys.path.insert(0, str(pathlib.Path('src/team_app').resolve())); import test_team_app; print(unittest.defaultTestLoader.loadTestsFromModule(test_team_app).countTestCases())"
python -c "import pathlib, sys, unittest; sys.path.insert(0, str(pathlib.Path('src/team_app').resolve())); print(unittest.defaultTestLoader.discover('src/team_app', pattern='test_team_app*.py').countTestCases())"
```

Expected counts at the time of this split:

- explicit `test_team_app.py` pytest collection: 150
- direct `test_team_app` unittest module load: 150
- broad `test_team_app*.py` unittest discovery: 157
- directory-wide `src/team_app` pytest collection on Windows: 156 collected,
  with mac-only tests skipped when no mac app bundle exists
- explicit aggregator plus split files in one pytest command: 150 split-file
  node IDs emitted, 150 aggregator items deselected
- explicit restore aggregator collection: 21
- focused restore launcher-switch lane: 2 passed
- explicit real launcher aggregator collection: 13
- explicit real launcher aggregator plus implementation file: 13 implementation
  node IDs emitted, 13 aggregator items deselected
- explicit workflow aggregator collection: 68
- explicit workflow aggregator plus `test_team_app_workflows_models.py`: 17
  model node IDs emitted, 68 workflow aggregator items deselected
- `pytest -q src/team_app/test_team_app.py src/team_app/test_team_app_automation.py
  -k TestAutomationClientResponseCache`: 2 passed, confirming mixed explicit
  execution does not run duplicate aggregator copies
