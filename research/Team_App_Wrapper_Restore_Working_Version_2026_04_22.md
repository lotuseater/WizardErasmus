# Team App Wrapper Restore Working Version

Date: 2026-04-22

## Summary

This pass makes the GUI Team App wrapper materially more working for real restored sessions backed by the hidden console runtime.

The main stability improvements are:

- wrapper snapshot state now follows GUI-applied and console-confirmed truth more closely instead of drifting on stale cached fields
- console snapshot merge no longer keeps stale values for current-truth state objects like agent status, selection, tree state, and inspection state
- wrapper freshness is exposed through `inspection_state.snapshot_stale` and `last_snapshot_tick`
- wrapper automation snapshot now preserves wrapper-specific `health` and `task_state` additions instead of losing them during outer snapshot assembly
- restored terminals remain populated more reliably, and wrapper tab switching stays responsive on the rebuilt GUI binary

## User-visible outcome

The rebuilt visible GUI wrapper was reopened from a real saved session under:

`C:\Users\Oleh\AppData\Local\wizard_team_app\runs\session_live_fix_20260422_console_25596_console_25612_20260422_063144\session_restore.json`

Verified live behavior on the rebuilt wrapper:

- phase reached `validation`
- wrapper freshness reported `snapshot_stale=false`
- wrapper health reported `console_runtime_connected=true`
- Erasmus and Fenrus terminals were both populated
- repeated main-tab switches stayed responsive

## Verification

Focused Python wrapper checks:

- `python -m pytest src\\team_app\\test_team_app.py -k "gui_marks_snapshot_stale_when_hidden_console_disconnects or restore_keeps_review_terminal_content_when_reviewer_session_is_inert or large_tab_switches_keep_snapshot_responsive" -q`

Focused C++ checks:

- `build\\wizard_tests.exe --gtest_filter=ConsoleSnapshotMergeTest.*:ConsoleShellTest.RestoreSessionFromPathKeepsSavedTerminalSelectionDuringAutoResume:ConsoleShellTest.RestoreSessionFromPathResumesPendingAgentsWithTreeRoles`

Broader Team App restore/state coverage:

- `ctest --test-dir build --output-on-failure -R "(ConsoleSnapshotMergeTest|ConsoleShellTest|SessionRestoreServiceTest|TeamWorkflowControllerTest|TeamShellPresentationTest|TeamAppAutomationControllerTest)"`

## Scope

This note covers the Team App wrapper/restore hardening only.
It does not cover unrelated OpenMythos research work in the tree.
