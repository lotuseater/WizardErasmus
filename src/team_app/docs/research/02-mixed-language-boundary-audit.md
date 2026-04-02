# Mixed-Language Boundary Audit

Date: 2026-04-02

Scope: direct inspection of the Team App launch/orchestration boundary across `src/team_app/app_window.cpp`, `src/team_app/app_window.h`, `src/team_app/agent_process.cpp`, `src/team_app/agent_process.h`, `src/team_app/project_scanner.py`, `src/team_app/local_llm.py`, `src/team_app/director_preprocessor.py`, `src/team_app/test_team_app.py`, `src/team_app/fake_agent.py`, `src/team_app/fake_codex_exec.py`, `src/security/governor.h`, `src/security/governor.cpp`, `src/security/hard_blocks.h`, `src/core/engine.cpp`, and `src/tools/tool_base.h`.

Note: no upstream Subworker 1 or Subworker 2 handoff files were present in the workspace. The `RT-*`, `TEST-*`, and `SEC-*` row IDs below were assigned from direct code inspection in this pass.

## Runtime Launches

| Row ID | Status | Exact call site | Exact child reached | Notes |
| --- | --- | --- | --- | --- |
| `RT-AGENT-001` | resolved | `AppWindow::routePromptToAgent` -> `AgentManager::spawn` -> `AgentProcess::spawnLegacy` in `app_window.cpp:2719-2759`, `agent_process.cpp:1348-1361`, `agent_process.cpp:542-582` | First child: `cmd.exe /d /c <artifact bat>` from `agent_process.cpp:496-499`; second-stage command inside the `.bat`: `type "<promptFile>" | <resolvedCommand> [launch_profile.args] [-p unless preset is CustomLegacy]` from `agent_process.cpp:470-488` | Legacy one-shot worker/leader launches, including test fake legacy backend when the override command is `python src/team_app/fake_agent.py`. |
| `RT-AGENT-002` | resolved | `AppWindow::routePromptToAgent` -> `ensureAgentSession` or existing session -> `AgentProcess::queuePrompt` -> `startCodexExecRun` in `app_window.cpp:2735-2747`, `app_window.cpp:2695-2716`, `agent_process.cpp:1037-1065`, `agent_process.cpp:823-910` | `CreateProcessW` launches `resolvedCommand() exec [resume] --json --skip-git-repo-check [--dangerously-bypass-approvals-and-sandbox] [-m <model>] [split args] (-C <workingDirectory_> | <sessionThreadId_>) <prompt>` from `agent_process.cpp:382-417`, `agent_process.cpp:850-869` | This is the current Codex per-turn subprocess path. Output is treated as JSON lines by `processCodexExecLineLocked`. |
| `RT-AGENT-003` | unresolved reachability | `AgentProcess::spawnConPty` exists at `agent_process.cpp:653-690` and is referenced by `AgentProcess::spawn` at `agent_process.cpp:536-538` | Would launch `resolvedCommand() -C <cwd> [danger] [-m <model>] [split args]` via `CreateProcessW` from `agent_process.cpp:443-467`, `agent_process.cpp:662-671` | No verified runtime caller reaches this branch in the inspected code because `AgentProcess::spawn` sets `codexExecTransport_ = (backend == SessionBackend::ConPty)` and returns earlier when that condition is true at `agent_process.cpp:503-535`. |
| `RT-CMD-PY-001` | resolved | Detached scan thread in `AppWindow::onGoClicked` calls `agents_.runPythonScript("src/team_app/project_scanner.py", ...)` at `app_window.cpp:3595-3615` | `runPythonScript` shells `python "src/team_app/project_scanner.py" < "<temp json>"` through `runCommand`, which then launches `cmd.exe /d /c ...` via `CreateProcessA` at `agent_process.cpp:1395-1415`, `agent_process.cpp:1419-1475` | This is the only runtime C++ to Python helper call evidenced in the inspected Team App code. |
| `RT-CMD-PROC-001` | resolved | `AppWindow::ensureCodexMcpServer` at `app_window.cpp:4275` | `cmd.exe /d /c "<codex_cli>" mcp get wizard-codex --json` through `runCommand` at `agent_process.cpp:1419-1475` | Output is inspected as raw merged text for bridge binary and bridge script substrings. |
| `RT-CMD-PROC-002` | resolved | `AppWindow::ensureCodexMcpServer` at `app_window.cpp:4282` | `cmd.exe /d /c "<codex_cli>" mcp remove wizard-codex` through `runCommand` at `agent_process.cpp:1419-1475` | Output is ignored; only side effect is used. |
| `RT-CMD-PROC-003` | resolved | `AppWindow::ensureCodexMcpServer` at `app_window.cpp:4287-4292` | `cmd.exe /d /c "<codex_cli>" mcp add wizard-codex --env "WIZARD_CODEX_BINARY=<bridge_binary>" -- python "<bridge_script>"` through `runCommand` at `agent_process.cpp:1419-1475` | This bootstraps the MCP bridge. The downstream bridge process is `src/mcp/codex_bridge_server.py`, not a Team App Python helper. |
| `RT-CMD-PY-UNRES-001` | unresolved | No exact runtime C++ caller was found for `src/team_app/local_llm.py` | Python CLI entrypoint exists at `local_llm.py:320-362` | The script is present and supports stdin JSON, but no runtime `runPythonScript` or `runCommand` caller was evidenced in inspected C++ files. |
| `RT-CMD-PY-UNRES-002` | unresolved | No exact runtime C++ caller was found for `src/team_app/director_preprocessor.py` | Python CLI entrypoint exists at `director_preprocessor.py:204-222` | The script is present and supports stdin JSON, but no runtime `runPythonScript` or `runCommand` caller was evidenced in inspected C++ files. |

## Caller-to-Callee Tables

### `RT-AGENT-001`

| Step | Caller | Callee |
| --- | --- | --- |
| 1 | `AppWindow::routePromptToAgent` in `app_window.cpp:2730-2758` | Calls `agents_.spawn(proc_id, role, label, profile, wrapPromptForMarkers(prompt, tag), cwd)` for non-Codex or non-ConPty profiles. |
| 2 | `AgentManager::spawn` in `agent_process.cpp:1350-1361` | Allocates `AgentProcess`, then calls `proc->spawn(profile, prompt, cwd)`. |
| 3 | `AgentProcess::spawn` in `agent_process.cpp:501-539` | Falls through to `spawnLegacy(initialPrompt, cwd)` when `codexExecTransport_` is false. |
| 4 | `AgentProcess::spawnLegacy` in `agent_process.cpp:552-582` | Writes `_wp_<id>.tmp` and sibling `.bat`, then launches `cmd.exe /d /c <bat>` with merged stdout/stderr and stdin pipe. |
| 5 | `AgentProcess::buildLegacyCommandLine` in `agent_process.cpp:470-499` | Builds the `.bat` body that pipes the prompt file into `resolvedCommand()` plus parsed args. |

### `RT-AGENT-002`

| Step | Caller | Callee |
| --- | --- | --- |
| 1 | `AppWindow::routePromptToAgent` in `app_window.cpp:2735-2747` | Calls `ensureAgentSession(...)` for Codex + ConPty profiles, then `proc->queuePrompt(prompt, tag, resume_context)`. |
| 2 | `AppWindow::ensureAgentSession` in `app_window.cpp:2695-2716` | Reuses an existing session or calls `agents_.spawn(spawn_id, role, label, profile, "", cwd)`. |
| 3 | `AgentManager::spawn` in `agent_process.cpp:1350-1361` | Calls `AgentProcess::spawn(profile, "", cwd)`. |
| 4 | `AgentProcess::spawn` in `agent_process.cpp:503-535` | Does not launch a child immediately; it marks the process as running and returns because `codexExecTransport_` is true. |
| 5 | `AgentProcess::queuePrompt` in `agent_process.cpp:1042-1065` | Calls `startCodexExecRun(QueuedTask{...})` when no child is already running. |
| 6 | `AgentProcess::startCodexExecRun` in `agent_process.cpp:823-910` | Builds the `codex exec` command line, launches it with `CreateProcessW`, and then reads the merged output as JSON lines. |

### `RT-AGENT-003`

| Step | Caller | Callee |
| --- | --- | --- |
| 1 | `AgentProcess::spawn` in `agent_process.cpp:536-538` | Syntactically calls `spawnConPty(initialPrompt, cwd)` when `backend == SessionBackend::ConPty`. |
| 2 | `AgentProcess::spawnConPty` in `agent_process.cpp:653-690` | Would launch the ConPTY-backed child with `CreateProcessW`. |
| 3 | Reachability evidence | `agent_process.cpp:503-535` | The same function returns earlier whenever `codexExecTransport_` is true, and the inspected profile construction only sets ConPty for Codex in `app_window.cpp:1803-1806`. No exact runtime caller reaching `spawnConPty` was evidenced. |

### `RT-CMD-PY-001`

| Step | Caller | Callee |
| --- | --- | --- |
| 1 | Detached thread in `AppWindow::onGoClicked` at `app_window.cpp:3595-3599` | Calls `agents_.runPythonScript("src/team_app/project_scanner.py", input.dump(), 15000)`. |
| 2 | `AgentManager::runPythonScript` in `agent_process.cpp:1395-1415` | Writes JSON to a temp file and builds `python "<script_path>" < "<inputFile>"`. |
| 3 | `AgentManager::runCommand` in `agent_process.cpp:1419-1475` | Launches `cmd.exe /d /c ...`, waits for process exit or timeout, then reads the merged pipe. |
| 4 | Scan thread in `app_window.cpp:3600-3613` | Parses the entire merged output as JSON and requires `structure_summary` before posting `WM_TEAM_CREATED`. |

### `RT-CMD-PROC-001`

| Step | Caller | Callee |
| --- | --- | --- |
| 1 | `AppWindow::ensureCodexMcpServer` in `app_window.cpp:4275` | Calls `agents_.runCommand(quoteCmdArg(codex_cli) + " mcp get wizard-codex --json", repo_root.string(), 15000)`. |
| 2 | `AgentManager::runCommand` in `agent_process.cpp:1419-1475` | Launches `cmd.exe /d /c "<codex_cli>" mcp get wizard-codex --json` and returns merged output plus exit code. |

### `RT-CMD-PROC-002`

| Step | Caller | Callee |
| --- | --- | --- |
| 1 | `AppWindow::ensureCodexMcpServer` in `app_window.cpp:4282` | Calls `agents_.runCommand(quoteCmdArg(codex_cli) + " mcp remove wizard-codex", repo_root.string(), 15000)`. |
| 2 | `AgentManager::runCommand` in `agent_process.cpp:1419-1475` | Launches `cmd.exe /d /c "<codex_cli>" mcp remove wizard-codex`. |

### `RT-CMD-PROC-003`

| Step | Caller | Callee |
| --- | --- | --- |
| 1 | `AppWindow::ensureCodexMcpServer` in `app_window.cpp:4287-4292` | Builds the add command string with `WIZARD_CODEX_BINARY=<bridge_binary>` and `python "<bridge_script>"`. |
| 2 | `AgentManager::runCommand` in `agent_process.cpp:1419-1475` | Launches `cmd.exe /d /c "<codex_cli>" mcp add wizard-codex --env "WIZARD_CODEX_BINARY=<bridge_binary>" -- python "<bridge_script>"`. |

## C++ to Python JSON Contract Table

Verified runtime C++ to Python helper rows only:

| Row ID | Exact command and script | Verified C++ input | Verified Python stdin schema | Verified stdout contract assumed by C++ | Verified stderr handling | Schema assumptions in current code |
| --- | --- | --- | --- | --- | --- | --- |
| `RT-CMD-PY-001` | `python "src/team_app/project_scanner.py" < "<temp json>"`, launched through `cmd.exe /d /c` by `runCommand` in `agent_process.cpp:1409-1410`, `agent_process.cpp:1438-1447` | `AppWindow` sends `{"action":"scan","project_path": project_path}` in `app_window.cpp:3596-3599` | `project_scanner.py` reads one JSON object from stdin, accepts `action`, `project_path`, optional `db_path`, and supports `scan`, `find_relevant`, `summary`, and `dependencies` in `project_scanner.py:445-475` | The scan thread parses the entire merged output as JSON and requires top-level key `structure_summary` in `app_window.cpp:3603-3610` | `runCommand` merges stdout and stderr into one pipe at `agent_process.cpp:1430-1434`; the caller does not separate them | Any stderr text or non-JSON stdout breaks parsing; parse failure and missing key both collapse to silent return in `app_window.cpp:3600-3613` |

Unresolved helper rows:

| Row ID | Python entrypoint | Evidence | Judgment |
| --- | --- | --- | --- |
| `RT-CMD-PY-UNRES-001` | `local_llm.py:320-362` | CLI entrypoint reads stdin JSON and writes JSON to stdout, but no exact runtime C++ caller was found in inspected files | unresolved |
| `RT-CMD-PY-UNRES-002` | `director_preprocessor.py:204-222` | CLI entrypoint reads stdin JSON and writes JSON to stdout, but no exact runtime C++ caller was found in inspected files | unresolved |

## Test-only Launches

| Row ID | Status | Exact call site | Exact child reached | Notes |
| --- | --- | --- | --- | --- |
| `TEST-PROC-001` | resolved | `launch_app` in `test_team_app.py:225-287` | `subprocess.Popen([APP_EXE])`, where `APP_EXE` is `build/src/team_app/wizard_team_app.exe` from `test_team_app.py:26`, `261-267` | Sets automation environment variables and waits for the app automation channel to answer `snapshot`. |
| `TEST-PROC-002` | resolved | `kill_app` in `test_team_app.py:290-305` | `taskkill /F /T /PID <pid>` from `test_team_app.py:292-296` | Fallback is `proc.kill()` only if `taskkill` fails. |
| `TEST-BACKEND-001` | resolved | `configure_fake_backend` in `test_team_app.py:308-317`, exercised by `test_05_agent_override_command_is_testable` and overlap/detachment tests | Test injects command override `python src/team_app/fake_agent.py`; child is then reached through `RT-AGENT-001` legacy spawn | `fake_agent.py` reads prompt text from stdin and writes plain text or marker-wrapped text in `fake_agent.py:159-175`. |
| `TEST-BACKEND-002` | resolved | `configure_fake_codex_backend` in `test_team_app.py:319-327` | Test injects command override `python src/team_app/fake_codex_exec.py`; child is then reached through `RT-AGENT-002` Codex exec spawn | `fake_codex_exec.py` expects argv beginning with `exec` and writes JSON event lines in `fake_codex_exec.py:34-83`. |
| `TEST-PROC-003` | resolved | `TestLauncherDetachment.test_apps_survive_short_lived_launcher_process` in `test_team_app.py:796-815` | `subprocess.run([sys.executable, "-c", script], cwd=ROOT, check=True, timeout=180)` | The inline script imports `test_team_app.py`, launches three app instances, and exits while leaving them running. |
| `TEST-PROC-004` | resolved | `TestLauncherDetachment.test_apps_survive_short_lived_launcher_process` in `test_team_app.py:823-829` | `powershell -NoProfile -Command "(Get-Process -Id <pid> -ErrorAction SilentlyContinue) -ne $null"` | Used only to verify that detached Team App instances survived. |
| `TEST-PROC-005` | resolved | Final cleanup loop in `test_team_app.py:835-837` | `taskkill /F /T /PID <pid>` | Separate call site from `kill_app`. |

### Test-only Backend Contract Notes

| Row ID | Entry surface | Verified contract |
| --- | --- | --- |
| `TEST-BACKEND-001` | `fake_agent.py` | Reads the full prompt from stdin, optionally sleeps based on `WIZARD_FAKE_AGENT_DELAY_MS`, and writes plain text to stdout. If the incoming prompt contains Team App marker tags, it echoes `<<TAG:BEGIN>> ... <<TAG:END>>` in `fake_agent.py:159-175`. |
| `TEST-BACKEND-002` | `fake_codex_exec.py` | Accepts argv where the first token must be `exec`; optional `resume` mode uses the penultimate arg as thread id. It emits JSON lines for `thread.started`, `turn.started`, one `item.completed` with `item.type == "agent_message"`, and `turn.completed` with token usage in `fake_codex_exec.py:34-83`. Synthetic failure once is driven by `WIZARD_FAKE_CODEX_FAIL_ONCE`. |

## Governor and Hard-block Bridge Evidence

| SEC ID | Evidence |
| --- | --- |
| `SEC-001` | `Engine` builds `Allowlist`, `AuditLog`, and `Governor`, then passes `governor_` into registered tools in `engine.cpp:31-47`, `engine.cpp:73-86`. |
| `SEC-002` | `Engine::handleToolLoop` constructs a `security::ToolCall`, calls `governor_->checkAndLog(...)`, and only then executes the tool registry entry in `engine.cpp:259-324`. |
| `SEC-003` | `makeGovernedTool` in `tool_base.h:64-116` also builds a `security::ToolCall`, calls `gov->checkAndLog(call)`, and blocks execution on deny or ask-user outcomes. |
| `SEC-004` | `Governor::check` applies hard blocks first, then category-specific allowlist checks, in `governor.cpp:66-107`. |
| `SEC-005` | `Governor::categorize` only treats named tool calls as governed categories; process policy is only mapped for tool name `run_process` in `governor.cpp:300-365`, especially `governor.cpp:356-358`. |
| `SEC-006` | `HardBlocks` only exposes path, window title, URL, env-var, and process checks in `hard_blocks.h:26-43`; the inspected enforcement path is through `Governor::check`, not through Team App launch code. |

## Governor and Hard-block Checkpoint Matrix

| Row ID | Judgment | Runtime evidence | Bridge evidence | Rationale |
| --- | --- | --- | --- | --- |
| `RT-AGENT-001` | not evidenced | Launch happens inside Team App process code via `AppWindow::routePromptToAgent` -> `AgentManager::spawn` -> `AgentProcess::spawnLegacy` -> `CreateProcessW` | `SEC-001` to `SEC-006` | No `security::ToolCall` is built on this path. The inspected governor bridge only covers tool execution inside `wizard::core::Engine`, not Team App internal launches. |
| `RT-AGENT-002` | not evidenced | Launch happens inside Team App process code via `queuePrompt` -> `startCodexExecRun` -> `CreateProcessW` | `SEC-001` to `SEC-006` | Same reasoning as `RT-AGENT-001`. Event parsing occurs after launch and does not invoke the governor. |
| `RT-AGENT-003` | unresolved | A `CreateProcessW` call exists in `spawnConPty`, but no verified runtime caller reaches it in inspected files | `SEC-001` to `SEC-006` | Reachability is unresolved, so governor coverage cannot be claimed. |
| `RT-CMD-PY-001` | not evidenced | `AppWindow` directly calls `AgentManager::runPythonScript`, which shells through `runCommand` and `CreateProcessA` | `SEC-001` to `SEC-006` | This helper path bypasses the tool loop. Hard blocks are not evidenced before `python "src/team_app/project_scanner.py"` is launched. |
| `RT-CMD-PROC-001` | not evidenced | `ensureCodexMcpServer` directly calls `AgentManager::runCommand` | `SEC-001` to `SEC-006` | `codex mcp get` launch is internal Team App code, not a governed `run_process` tool call. |
| `RT-CMD-PROC-002` | not evidenced | `ensureCodexMcpServer` directly calls `AgentManager::runCommand` | `SEC-001` to `SEC-006` | `codex mcp remove` launch is internal Team App code, not a governed `run_process` tool call. |
| `RT-CMD-PROC-003` | not evidenced | `ensureCodexMcpServer` directly calls `AgentManager::runCommand` to add the MCP bridge | `SEC-001` to `SEC-006` | The bootstrap command itself is not evidenced as governed. Once `wizard_erasmus.exe` later runs inside the bridge, downstream tool calls are covered by `SEC-001` to `SEC-006`, but that is after this launch. |
| `RT-CMD-PY-UNRES-001` | unresolved | No exact runtime caller was found for `local_llm.py` | `SEC-001` to `SEC-006` | Without a caller, there is no basis to claim coverage or bypass. |
| `RT-CMD-PY-UNRES-002` | unresolved | No exact runtime caller was found for `director_preprocessor.py` | `SEC-001` to `SEC-006` | Without a caller, there is no basis to claim coverage or bypass. |

## Prioritized Findings

### 1. Internal Team App launches are not evidenced to pass through the Security Governor

Severity: High

Evidence:

- Every inspected Team App runtime launch uses `CreateProcessW` or `CreateProcessA` in `agent_process.cpp:574-582`, `agent_process.cpp:662-671`, `agent_process.cpp:861-869`, or `agent_process.cpp:1438-1447`.
- The inspected governor bridge lives in `wizard::core::Engine` and `makeGovernedTool`, not in Team App launch code, per `engine.cpp:259-324` and `tool_base.h:64-116`.

Why it matters:

- Launch-command overrides in Team App directly affect execution correctness.
- The compiled hard-block path in `Governor::check` is not evidenced on these runtime launches.

### 2. `runCommand` waits for process exit before draining the pipe and merges stdout with stderr

Severity: High

Evidence:

- `runCommand` launches the child, waits with `WaitForSingleObject`, and only then drains `readPipe` in `agent_process.cpp:1438-1465`.
- The same `writePipe` is assigned to both `hStdOutput` and `hStdError` in `agent_process.cpp:1430-1434`.

Why it matters:

- A child that writes enough output can block on a full pipe before exiting.
- The caller cannot distinguish JSON payload, human-readable stderr, or shell diagnostics.
- `runPythonScript` inherits the same behavior because it is a thin wrapper over `runCommand`.

### 3. The `project_scanner.py` runtime contract is shell-mediated and failure-silent at the UI boundary

Severity: High

Evidence:

- `runPythonScript` uses shell redirection rather than direct stdin writes to the Python child in `agent_process.cpp:1395-1415`.
- The scan thread silently returns on `scan.success == false`, JSON parse failure, or missing `structure_summary` in `app_window.cpp:3600-3613`.
- `project_scanner.py` emits only raw JSON result data and no stable error envelope in `project_scanner.py:445-475`.

Why it matters:

- Scanner failures disappear instead of surfacing as typed runtime incidents.
- Any stderr text contaminates the JSON parse path.

### 4. The Codex exec event parser assumes a narrow JSON line protocol and discards non-JSON lines

Severity: Medium

Evidence:

- `processCodexExecLineLocked` only handles `thread.started`, `turn.started`, `turn.completed`, and `item.completed` with `item.type == "agent_message"` in `agent_process.cpp:740-810`.
- Lines that fail JSON parse are dropped immediately in `agent_process.cpp:740-745`.
- If no final `agent_message` is accumulated, the run is marked error and only a tail diagnostic is kept in `agent_process.cpp:945-965`.

Why it matters:

- Unexpected event shapes or stderr text are not preserved as structured diagnostics.
- The parser is coupled to the current Codex event schema without versioning.

### 5. Reachability and ownership gaps remain in the runtime boundary

Severity: Medium

Evidence:

- `spawnConPty` has a full `CreateProcessW` implementation but no verified reachable caller in the inspected profile flow (`agent_process.cpp:503-538`, `agent_process.cpp:653-690`).
- `local_llm.py` and `director_preprocessor.py` expose CLI entrypoints but no exact runtime caller was evidenced in inspected Team App C++ files.

Why it matters:

- Dead or unowned launch paths make the subprocess surface harder to reason about.
- Documentation and future tests can drift away from actual runtime behavior.

### 6. Test coverage is strong on fake backends and app lifetime, but thin on real boundary failures

Severity: Medium

Evidence:

- Tests cover fake legacy backend, fake Codex backend, overlap, and detached launcher survival in `test_team_app.py:308-327`, `test_team_app.py:386-390`, `test_team_app.py:743-840`.
- No inspected test exercises scanner parse failure, scanner stderr contamination, `codex mcp get/remove/add` failure handling, or explicit governor mediation of Team App launch overrides.

Why it matters:

- The current suite proves useful harness behavior but leaves the most brittle runtime boundaries under-tested.
