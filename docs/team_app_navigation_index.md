# Team App Navigation Index

Use this before opening the largest Team App files whole.

## Main runtime surfaces

- `src/team_app/app_window.cpp`
  Main Windows UI runtime and the largest Team App file. Start here only after checking the narrower helper files.
- `src/team_app/console_shell.cpp`
  Console-mode Team App runtime, restore commands, polling loop, and automation-facing actions.
- `src/team_app/team_workflow_controller.cpp`
  Platform-neutral orchestration, phase transitions, state audits, and pending-resume repair.
- `src/team_app/session_restore_service.cpp`
  Snapshot load/save, recent-restore index repair, runtime replay, and restore normalization.
- `src/team_app/agent_process.cpp`
  Agent subprocess/session lifecycle and prompt completion handling.

## Narrower helper files

- `src/team_app/app_window_restore.cpp`
  AppWindow restore flow extracted from the main UI file.
- `src/team_app/app_window_layout.cpp`
  Window layout and control placement.
- `src/team_app/app_window_rendering.cpp`
  UI rendering and display refresh helpers.
- `src/team_app/app_window_followup.cpp`
  Follow-up and validation-rework related UI logic.
- `src/team_app/team_workflow_resume.cpp`
  Pending-resume reconstruction and non-blocking leader resume cleanup.
- `src/team_app/team_types.h`
  Shared Team App types, helpers, retry timing, and ID/status utilities.

## Best entry points by task

- Restore/session debugging:
  `session_restore_service.cpp`, then `console_shell.cpp`, then `app_window_restore.cpp`
- Pending-resume or state-audit work:
  `team_workflow_controller.cpp`, `team_workflow_resume.cpp`, then `tests/unit/team_workflow_controller_test.cpp`
- Runtime/process bugs:
  `agent_process.cpp`, `automation_controller.cpp`, then `tests/unit/team_app_process_contract_test.cpp`
- Console restore automation:
  `console_shell.cpp`, then `tests/unit/console_shell_test.cpp`
- UI restore behavior:
  `app_window_restore.cpp`, `app_window.cpp`, then `src/team_app/test_team_app.py`

## High-value tests

- `tests/unit/team_workflow_controller_test.cpp`
  State audit, pending resumes, review gates, and workflow recovery behavior.
- `tests/unit/session_restore_service_test.cpp`
  Restore persistence, recent-session repair, and runtime replay behavior.
- `tests/unit/console_shell_test.cpp`
  Console restore commands, runtime replay, and restore_latest_session behavior.
- `src/team_app/test_team_app.py`
  Higher-level Team App integration coverage.

## Current token-cost hotspots

- `src/team_app/app_window.cpp`
- `src/team_app/console_shell.cpp`
- `src/team_app/session_restore_service.cpp`
- `src/team_app/agent_process.cpp`
- `tests/unit/team_workflow_controller_test.cpp`

Prefer targeted `rg` hits and line-range reads inside the subsystem above instead of broad `Get-Content` reads across the whole Team App tree.
