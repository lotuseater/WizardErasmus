# Wizard Erasmus

Wizard Erasmus is a C++23 secure AI assistant and desktop orchestration platform. Its main user-facing surfaces are the **Team App** and the **Wizard Erasmus VS Code extension**. Both now share the same runtime concepts: a live chat timeline, summary, agent terminals, restore flow, and runtime-control actions.

This README focuses on the Team App plus the modern in-editor shell. For architecture, protocols, and internals see [src/team_app/README.md](src/team_app/README.md).

## What the Team App does

1. You type a task in the top prompt bar and click **Go**.
2. **Erasmus** breaks the task into a plan with subtasks.
3. **Fenrus** reviews the plan and flags risks.
4. **Workers** (and **subworkers**) execute the delegated subtasks in their own Codex/legacy agent sessions.
5. **Chat** tab shows the live leader/worker/system/user timeline with rich formatting.
6. **Terminals** tab shows one readable terminal view per agent over the live transcript.
7. **Summary** tab renders the final report as structured rich text when the run completes.
8. **Restore...** reopens one of the 5 most recent Team App sessions from the toolbar.

## What the VS Code Extension does

- keeps the Wizard runtime inside VS Code by default through the extension-local shell
- shows chat, summary, and per-agent terminals in one in-editor view
- adds a live-progress panel and tree counters so blocked, active, and completed lanes stay obvious mid-run
- exposes the same core runtime controls you use in Team App, including restore, health sweep, oversight, terminal trace, launcher forcing, and model override
- uses the **Sessions** tree as both a status view and a control surface

Extension-specific details live in [extensions/vscode-wizard-erasmus/README.md](extensions/vscode-wizard-erasmus/README.md).

## Where to find it

| Platform | Binary |
|----------|--------|
| Windows  | [build/wizard_team_app.exe](build/wizard_team_app.exe) |
| macOS    | `build-mac/debug/wizard_team_app.app` or `build-mac/release/wizard_team_app.app` |

Neither binary is checked in — you build it locally with the steps below.

## Build — Windows

Requirements:
- Visual Studio 2022 with the C++ workload (MSVC 19.38+)
- CMake 3.20+
- vcpkg (the default preset picks it up via `VCPKG_ROOT`)

Fastest path — the helper script at [build_team_app.bat](build_team_app.bat) configures, builds, and launches the app:

```bat
build_team_app.bat
```

Manual equivalent from the repo root:

```bat
cmake --preset default
cmake --build build --target wizard_team_app
build\wizard_team_app.exe
```

The script kills any running `wizard_team_app.exe` before rebuilding, so it is safe to re-run while iterating.

## Build — macOS

Requirements:
- Xcode command-line tools (Clang 17+)
- CMake 3.20+

Use the helper script at [build_team_app_mac.sh](build_team_app_mac.sh):

```bash
./build_team_app_mac.sh Debug          # configure, build, and open the .app
./build_team_app_mac.sh Release        # release config
./build_team_app_mac.sh Debug Clean    # wipe build-mac first
```

The script verifies the required macOS sources under [src/team_app_mac/](src/team_app_mac/), runs `cmake --preset mac-debug` (or `mac-release`), builds the `wizard_team_app` target, locates the resulting `.app` bundle, and `open`s it.

Manual equivalent from the repo root:

```bash
cmake --preset mac-debug
cmake --build --preset mac-debug --target wizard_team_app
open build-mac/debug/wizard_team_app.app
```

Release build:

```bash
cmake --preset mac-release
cmake --build --preset mac-release --target wizard_team_app
open build-mac/release/wizard_team_app.app
```

## Run

Windows:

```bat
build\wizard_team_app.exe
```

macOS:

```bash
open build-mac/debug/wizard_team_app.app
```

Run the macOS app bundle binary directly:

```bash
build-mac/debug/wizard_team_app.app/Contents/MacOS/wizard_team_app
```

Kill stale local Team App instances before relaunching:

```bash
pkill -f 'wizard_team_app.app/Contents/MacOS/wizard_team_app' || true
```

To restore a saved session on launch (Windows path shown; the flag works on both platforms):

```bat
build\wizard_team_app.exe --restore-run "C:\path\to\session_restore.json"
```

macOS equivalent:

```bash
build-mac/debug/wizard_team_app.app/Contents/MacOS/wizard_team_app \
  --restore-run "/absolute/path/to/session_restore.json"
```

## Using the Team App

- Type a task description into the top prompt bar.
- Press **Enter** or click **Go**. The window title and toolbar strip will show a short session title derived from the prompt so multiple Team App windows are easy to tell apart.
- Watch Erasmus plan and Fenrus review in the **Chat** tab.
- Click any agent in the tree on the left to see that agent's live output in **Terminals**.
- In the VS Code `Wizard Erasmus` extension, the default path is now the **extension-local in-editor runtime**: chat, summary, and agent terminals stay inside VS Code without opening the standalone Team App window unless you explicitly switch the runtime mode.
- Use the **Sessions** tree the same way there: clicking an agent focuses it in the in-editor runtime shell, and the tree item context menu exposes agent-scoped actions like interrupt, launcher reset, and model-family forcing. The tree root also mirrors active, blocked, and pending-lane counts so the shell and tree stay in sync.
- For isolated visual testing of the extension, use [docs/visual_harness.md](docs/visual_harness.md) instead of the live profile.
- Use the chat input at the bottom to reply to the leaders while the run is in progress.
- Click **Restore...** in the toolbar to pick one of the 5 most recent saved sessions and continue it in a fresh window.

Restore behavior:
- Normal launches start with a fresh empty app — restore is opt-in.
- Each run writes `session_restore.json` into its artifact folder and the app maintains a recent-session index.
- Tree structure, chat, summaries, launch profiles, pending resumes, worker subplans, and agent transcripts are all restored.
- If the app was closed mid-turn, that turn is restored as a resumable incident and the app tries to continue it.

## Automation / testing hook

The Team App exposes a file-based IPC layer for programmatic control (used by Claude Code and tests). Command/response/event files live next to the binary under an `_auto` prefix by default; set `WIZARD_TEAM_APP_AUTOMATION_PREFIX` to run multiple instances side by side.

Full protocol, command list, and architecture diagram live in [src/team_app/README.md](src/team_app/README.md).
Safe cross-project enablement of Wizard MCP tools and hooks is documented in [docs/tool_and_hook_rollout.md](docs/tool_and_hook_rollout.md).

## Git Checkpoint Workflow

Pull the latest `master`, commit your changes, and push them back:

```bash
git checkout master
git pull --ff-only origin master
git status
git add <files>
git commit -m "Describe the change"
git push origin master
```

If you are already on `master`, the shortest common loop is:

```bash
git status
git add <files>
git commit -m "Describe the change"
git push origin master
```

## Repo layout (relevant pieces)

| Path | Purpose |
|------|---------|
| [src/team_app/](src/team_app/) | Team App Windows sources, automation layer, docs |
| [src/team_app_mac/](src/team_app_mac/) | macOS AppKit port sources |
| [src/mcp/](src/mcp/) | Python MCP server that exposes Wizard tooling to Claude Code |
| [extensions/vscode-wizard-erasmus/](extensions/vscode-wizard-erasmus/) | In-editor Wizard runtime shell for VS Code |
| [extensions/vscode-wizard-harness-control/](extensions/vscode-wizard-harness-control/) | Dev-only companion extension for isolated harness control |
| [docs/visual_harness.md](docs/visual_harness.md) | Safe isolated UI-validation flow for Codex, Claude, Wizard, and Team App |
| [CMakeLists.txt](CMakeLists.txt) / [CMakePresets.json](CMakePresets.json) | Top-level build configuration |
| [build_team_app.bat](build_team_app.bat) | Windows one-shot build-and-launch helper |
| [build_team_app_mac.sh](build_team_app_mac.sh) | macOS one-shot build-and-launch helper |
