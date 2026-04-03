# Erana Gemini Launch Findings

Scope: read-only C++ launch-path review only. No rebuild, no Python analysis, no UI/runtime probing.

## Exact launch sequence

1. Erana agents use `eranaLaunchProfile()`: `profileForAgent()` returns that profile for Erana IDs in `app_window.cpp:3376-3383`.
2. `eranaLaunchCommand()` defaults to `gemini` unless `WIZARD_TEAM_APP_GEMINI_COMMAND` overrides it in `app_window.cpp:1251-1259`.
3. `eranaLaunchArgs()` defaults to `--approval-mode plan`, with optional `--model <value>` from `WIZARD_TEAM_APP_GEMINI_MODEL`, unless `WIZARD_TEAM_APP_GEMINI_ARGS` overrides it in `app_window.cpp:1261-1275`.
4. `eranaLaunchProfile()` forces `SessionBackend::ConPty` in `app_window.cpp:1278-1286`.
5. `ensureAgentSession()` passes that profile into `agents_.spawn(...)` in `app_window.cpp:6672-6694`.
6. In the process layer, `resolvedCommand()` returns `launch_profile.command` unchanged in `agent_process.cpp:520-523`.
7. `appendCommandPrefix()` only resolves path-like tokens; a bare `gemini` token is left unchanged because `maybeResolveRelativeCommandPath()` returns non-path, no-extension names unchanged in `agent_process.cpp:296-324` and `agent_process.cpp:335-346`.
8. `buildConPtyCommandLine()` builds the Erana command line as `gemini --approval-mode plan [--model ...]`; it only prepends `cmd.exe /d /c` when the first token ends in `.cmd` or `.bat` in `agent_process.cpp:227-233` and `agent_process.cpp:586-608`.
9. `spawnConPty()` calls `CreateProcessW(nullptr, cmdLine.data(), ...)` with that constructed line and the target working directory in `agent_process.cpp:801-818`.

Bottom line: by default Erana is launched as a direct `CreateProcessW` command line starting with bare `gemini`, not via `cmd.exe`.

## Failed-to-start vs rejected

- `failed to start`: `routePromptToAgent()` calls `ensureAgentSession()`, and if that returns `nullptr`, Erana shows `Gemini unavailable: failed to start the Gemini CLI session.` in `app_window.cpp:6713-6722`.
- `rejected`: if the process exists but `proc->queuePrompt(...)` returns `false`, Erana shows `Gemini unavailable: the Gemini CLI session rejected the advisory request.` in `app_window.cpp:6724-6733`.

## Top two root-cause candidates

1. The default command is bare `gemini`, but the Windows wrapper logic only special-cases `.cmd` and `.bat`. If the working Gemini install is actually exposed as `gemini.cmd` (common for npm-style CLIs), manual `cmd.exe` resolution can succeed while Team App's direct `CreateProcessW` launch fails. Evidence: `app_window.cpp:1251-1259`, `agent_process.cpp:227-233`, `agent_process.cpp:586-608`, `agent_process.cpp:810-818`.
2. The ConPTY path does not normalize bare `gemini` to a full executable or shim path before launch. Non-path, no-extension commands stay unchanged, so Team App depends on direct `CreateProcessW` resolution rather than shell/PATHEXT resolution. That can differ from a manual `cmd.exe` session for `gemini`, `gemini.cmd`, or shell-managed aliases. Evidence: `agent_process.cpp:296-324`, `agent_process.cpp:335-346`, `agent_process.cpp:520-523`, `agent_process.cpp:586-608`.
