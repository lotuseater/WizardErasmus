# Wizard Erasmus — Team Orchestrator

Standalone C++ Win32 desktop application for orchestrating agent teams.

## What it does

1. **User types a task** in the prompt bar and clicks **Go**
2. **Erasmus** creates a plan with 1-3 worker tracks, and workers can either execute directly or delegate to optional subworkers
3. **Fenrus** reviews the plan and flags risks
4. **Workers and subworkers** execute the delegated subtasks
5. **Chat** shows the real-time leader, worker, system, and user timeline with richer formatting
6. **Terminals** shows one readable terminal tab per agent, with rich-text formatting over the live transcript
7. **Summary** renders the final report as structured rich text when the run completes
8. **Restore...** lets you reopen one of the 5 most recent Team App sessions from the toolbar
9. **Session titles** are generated from the initial prompt and shown in the window caption, the toolbar title strip, and the recent-session list

## Build

Requires: CMake 3.20+, MSVC (Visual Studio 2022), vcpkg.

```bash
# From the Wizard_Erasmus root:
cmake --preset default
cmake --build build --target wizard_team_app
```

Binary: `build/wizard_team_app.exe` (the target's runtime output directory is the top-level `build/`, not `build/src/team_app/`).

Or run the helper script at the repo root, which configures, builds, and launches in one step:

```bash
build_team_app.bat
```

## Run

```bash
build/wizard_team_app.exe
```

To restore a saved Team App session on launch:

```bash
build/wizard_team_app.exe --restore-run "C:\path\to\session_restore.json"
```

- Type a task description in the top prompt bar
- Press Enter or click **Go**
- The app derives a short session title from the initial prompt so multiple Team App windows are easier to distinguish
- Watch Erasmus and Fenrus plan in the **Chat** tab
- Click any agent in the tree to see their output in **Terminals**
- Use the chat input at the bottom to reply to the leaders
- Click **Restore...** to pick one of the recent saved sessions and continue it in a fresh window

Restore behavior:

- Restore is opt-in. A normal launch still starts with a fresh empty app.
- The app writes `session_restore.json` into each run artifact folder and keeps a recent-session index.
- The recent-session menu is always available, uses the saved session titles, and keeps only the newest 5 sessions to limit disk usage.
- Completed state, tree structure, chat, summaries, launch profiles, pending resumes, worker subplans, and agent transcripts are restored.
- If the app was closed during an active Codex turn, that turn is restored as a resumable incident and the app attempts to continue it after restore.
- The health watchdog distinguishes "request launched locally" from "Codex has already accepted the turn and the app is waiting on the server reply", so slow remote turns are not treated like local hangs.

## Automation Contract v1 (Sole Source of Truth)

- Contract schema: `src/team_app/docs/automation_contract_v1.json`
- `contract_schema`: `automation_contract_v1`
- `contract_version`: `1.0.0`

### Transport and Files

| File | Direction | Purpose |
|------|-----------|---------|
| `<artifact_dir>/<prefix>_cmd.json` | Client writes | One command request JSON object |
| `<artifact_dir>/<prefix>_resp.jsonl` | App writes | One JSON response line per accepted `seq` |
| `<artifact_dir>/<prefix>_events.jsonl` | App writes | Session/beacon lifecycle events |
| `<temp>/wizard_team_app/active_instances.json` | App writes | Cross-instance active beacon array |

Rules:

- `seq` is client-owned and must be monotonic per instance channel.
- Requests with `seq <= last_processed_seq` are ignored.
- Write requests atomically (`.tmp` then rename).
- Match responses by `seq` in `<prefix>_resp.jsonl`.

### Common Response Envelope

Every accepted command response includes:

- `seq`, `ts`, `status`
- `contract_version`, `contract_schema`
- `instance_id`, `session_id`
- `pid`, `hwnd`
- `beacon_path`

Errors use:

- `status: "error"`
- `error: { "code": "...", "message": "..." }`
- `msg` is preserved as compatibility text.

### Command Surface (Frozen v1)

Primary product actions:

- `launch_instance`
- `close_instance`
- `submit_initial_prompt`
- `submit_follow_up`
- `set_startup_profile`
- `restore_session`

Inspection/discovery:

- `snapshot`
- `snapshot_light`
- `inspect`

Legacy-compatible commands retained in v1:

- `create_team`, `get_chat`, `select_agent`, `send_terminal`, `set_terminal_low_signal`
- `ui_set_text`, `ui_click`, `ui_send_key`, `ui_select_combo`, `ui_set_check`, `ui_select_tab`, `ui_invoke`
- `get_control_text`, `get_view_metrics`, `capture_window`, `get_terminal_text`
- `set_headless_prompts`, `answer_trust_prompt`, `request_project_trust`, `get_automation_paths`

Notable `ui_invoke` actions:

- `restore_latest_session`, `close_app`, `rebuild_all_instances`

### Snapshot and Inspect Schema

`snapshot` returns the current UI/workflow snapshot with v1 control blocks:

- `instance`: stable instance identity and lifecycle timestamps
- `window_process`: process/window identity
- `task_state`: current phase/task/progress counters
- `restore_refs`: restore/session artifact references
- `result_summary`: short recent output summary with truncation metadata
- `health`: network + watchdog state
- `beacon`: active beacon path and timing config

`snapshot_light` returns a cheaper polling payload for busy live runs:

- `phase`, `team_mode`, `session_title`, `task`
- `selected_agent`, `selected_terminal_id`, `terminal_tab_count`
- `agent_status_by_agent`, `agent_status_reason_by_agent`
- `task_state`, `health`, `pending_resumes`

`inspect` returns:

- `snapshot` (same schema as `snapshot`)
- optional `chat`, `summary_text`, `terminals_by_agent` controlled by:
  - `include_chat` (default `true`)
  - `include_summary` (default `true`)
  - `include_terminals` (default `true`)

### Active-Instance Beacon Schema and Lifecycle

Beacon file: `<temp>/wizard_team_app/active_instances.json`

Each entry contains:

- `contract_version`, `beacon_schema_version`
- `instance_id`, `automation_prefix`, `pid`, `hwnd`, `session_id`
- `phase`, `current_task_state`
- automation paths (`cmd_path`, `resp_path`, `events_path`)
- artifact references (`artifact_dir`, `run_artifact_dir`, `run_log_path`, `restore_state_path`)
- lifecycle timestamps (`started_at`, `heartbeat_ts`, `last_activity_ts`)
- `result_summary`, `health`

Lifecycle guarantees implemented by the controller:

- Registration: entry written during initialization.
- Heartbeat refresh: beacon refreshed on poll cadence and after accepted commands.
- Stale cleanup: dead/stale entries are removed by pid/heartbeat checks.
- Cleanup on exit: current entry is removed during shutdown.
- Rebuild/restart continuity: `session_id` and restore paths are republished every heartbeat.
- Multi-instance isolation: deduped by `instance_id` (fallback dedupe by pid/prefix/cmd path tuple).

### Volatile Fields and Test Normalization

Treat these as volatile in tests:

- timestamps (`ts`, `started_at`, `heartbeat_ts`, `last_activity_ts`)
- process/window identity (`pid`, `hwnd`)
- health/watchdog counters (`network_probe_failures`, pending-resume counters)

Normalization rules:

- Assert timestamp shape/range, not exact values.
- Assert pid/hwnd are positive integers, not exact literals.
- Assert counters are non-negative and optionally monotonic inside one run.
- Normalize path separators before comparison.
- For `result_summary.short_text`, assert containment/prefix and obey `truncated`.

## Architecture

```
+--[Prompt bar + Go]----------------------------------------+
|                                                            |
|  [Tree: agents]  |  [Tabs: Chat | Terminals | Summary]   |
|                  |                                         |
|  Erasmus         |  Colored RichEdit chat timeline        |
|  Fenrus          |  [Erasmus] in cyan, bold               |
|  Worker 1-3      |  [Fenrus] in gold, bold                |
|                  |  [System] in gray                       |
|                  |  [User] in lavender                     |
|                                                            |
+--[Status bar: team | agents | automation]-----------------+
```

### Key files

| File | Purpose |
|------|---------|
| `main.cpp` | WinMain entry point |
| `app_window.h/cpp` | Main window, UI, message loop |
| `agent_process.h/cpp` | Spawn Codex/legacy agent sessions, capture output |
| `resources.h` | Control IDs, colors, geometry |
| `darktheme.h` | Windows 10/11 dark mode |
| `CMakeLists.txt` | Build configuration |

### Process spawning

Codex-backed agents run as persistent sessions with per-agent terminals. The UI can
restore saved Codex session state by thread id, transcript, queued work, and pause state.
The visible terminal surface is the readable rich-text view layered over the live transcript.
Legacy launcher overrides still use captured subprocess output when configured.
