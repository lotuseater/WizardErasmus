# Wizard Erasmus — Team Orchestrator

Standalone C++ Win32 desktop application for orchestrating agent teams.

## What it does

1. **User types a task** in the prompt bar and clicks **Go**
2. **Erasmus** creates a plan with 3 subtasks
3. **Fenrus** reviews the plan and flags risks
4. **Workers and subworkers** execute the delegated subtasks
5. **Chat** shows the real-time leader, worker, system, and user timeline with richer formatting
6. **Terminals** shows one tab per agent, with `Raw`, `Mixed`, and `Readable` terminal views
7. **Summary** renders the final report as structured rich text when the run completes

## Build

Requires: CMake 3.20+, MSVC (Visual Studio 2022), vcpkg.

```bash
# From the Wizard_Erasmus root:
cmake --preset default
cmake --build build --target wizard_team_app
```

Binary: `build/src/team_app/wizard_team_app.exe`

## Run

```bash
build/src/team_app/wizard_team_app.exe
```

- Type a task description in the top prompt bar
- Press Enter or click **Go**
- Watch Erasmus and Fenrus plan in the **Chat** tab
- Click any agent in the tree to see their output in **Terminals**
- Use the chat input at the bottom to reply to the leaders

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
show the exact raw transcript, a readable rich-text rendering, or a mixed split view.
Legacy launcher overrides still use captured subprocess output when configured.
