# Wizard Erasmus — Team Orchestrator

Standalone C++ Win32 desktop application for orchestrating agent teams.

## What it does

1. **User types a task** in the prompt bar and clicks **Go**
2. **Erasmus** creates a plan with 3 subtasks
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

## Automation (for Claude Code / testing)

The app has a file-based IPC layer for programmatic control:

| File | Direction | Purpose |
|------|-----------|---------|
| `<prefix>_cmd.json` | Client writes | Send commands to the app |
| `<prefix>_resp.jsonl` | App writes | Responses (one JSON per line) |
| `<prefix>_events.jsonl` | App writes | UI event log |

By default the prefix is `_auto`. Set `WIZARD_TEAM_APP_AUTOMATION_PREFIX=<prefix>` to run multiple app instances side by side without their automation channels colliding.

### Commands

```json
{"seq":1,"cmd":"snapshot"}
```
Returns: `{"seq":1,"ts":12345,"status":"ok","tab":0,"agents":5,"chat_lines":10,"prompt":""}`

```json
{"seq":2,"cmd":"create_team","task":"Refactor auth module"}
```
Returns: `{"seq":2,"ts":12346,"status":"ok","agents":5}`

```json
{"seq":3,"cmd":"get_chat"}
```
Returns: `{"seq":3,"ts":12347,"status":"ok","lines":[{"sender":"Erasmus","text":"..."},...]}`

### Protocol

- `seq` must increment (duplicates are ignored)
- Write atomically: write to `.tmp`, then rename to `<prefix>_cmd.json`
- Poll `<prefix>_resp.jsonl` for the response matching your `seq`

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
