# Mixed-Language Boundary And AppWindow Maintainability Findings

Date: 2026-04-02

Scope: direct inspection of the Team App C++/Python subprocess JSON boundary and `AppWindow` maintainability debt. This document does not repeat a broad UI audit and does not change code.

Files inspected:

- `src/team_app/agent_process.cpp`
- `src/team_app/agent_process.h`
- `src/team_app/app_window.cpp`
- `src/team_app/app_window.h`
- `src/team_app/project_scanner.py`
- `src/team_app/README.md`

## Executive Summary

The most brittle mixed-language seam is `AgentManager::runPythonScript`, which shells Python through `cmd.exe`, feeds JSON through a temp file and shell redirection, and returns merged stdout/stderr as an untyped string. The most expensive maintainability hotspot is `AppWindow`, which currently owns Win32 widget setup, workflow orchestration, automation IPC, terminal presentation, Codex/MCP bootstrap, trust flow, run logging, and background project scanning in one class and one 4604-line implementation file.

## Findings

### 1. The Python JSON boundary is shell-mediated and stringly typed

Severity: High

Evidence:

- `AgentManager::runPythonScript` writes JSON input to a temp file, then builds `python "<script>" < "<inputFile>"` as a shell string and executes it via `runCommand` in `src/team_app/agent_process.cpp:1395-1415`.
- `runCommand` wraps every command in `cmd.exe /d /c ...`, merges stdout and stderr into one pipe, and reports only `{success, output, exit_code}` in `src/team_app/agent_process.cpp:1419-1447`.

Why it matters:

- The contract between C++ and Python is not a typed transport. It depends on shell quoting, shell redirection, and stdout staying clean JSON.
- Any stderr text, traceback, warning, encoding mismatch, or partial output can corrupt the returned payload and force downstream parse failures.
- The C++ caller cannot distinguish transport failure, Python exception output, schema mismatch, or valid JSON with an application-level error.

### 2. The Python side exposes an implicit schema with weak error framing

Severity: High

Evidence:

- `project_scanner.py` reads JSON directly from `stdin`, switches on `action`, and dumps one JSON object to stdout in `src/team_app/project_scanner.py:445-475`.
- The returned payload shape varies by action and does not include a stable top-level envelope such as version, status, error, and data.
- In `AppWindow`, the scan caller only checks `scan.success`, then parses JSON and returns silently on any exception or missing `structure_summary` in `src/team_app/app_window.cpp:3591-3611`.

Why it matters:

- The current seam is best effort instead of a defended protocol.
- The UI loses diagnostics when Python fails, returns unexpected keys, or prints non-JSON output.
- This makes mixed-language failures hard to detect, triage, and test.

### 3. `AppWindow` is a God object with too many unrelated responsibilities

Severity: High

Evidence:

- `AppWindow` declares UI creation, event routing, agent orchestration, leader oversight, subworker flow, automation IPC, Codex/MCP environment setup, project trust, and repo-root resolution in one class in `src/team_app/app_window.h:44-153`.
- The same class also owns a large amount of UI handle state, session state, workflow state, prompt history, redirect tracking, and metrics in `src/team_app/app_window.h:162-255`.
- The implementation file is currently 4604 lines long.

Why it matters:

- Small changes in workflow or automation are forced through the main window type, which increases regression surface.
- Unit isolation is poor because behavior depends on HWND state, process state, workflow state, and filesystem state at the same time.
- Ownership boundaries are unclear: UI shell, workflow engine, automation server, and environment bootstrap are all mixed together.

### 4. Team workflow policy is embedded directly in UI event code

Severity: Medium

Evidence:

- `onGoClicked` resets workflow state, constructs the team tree, launches background project scanning, appends system chat, and assembles Erasmus planning instructions inline in `src/team_app/app_window.cpp:3446-3458` and `src/team_app/app_window.cpp:3578-3611`.
- Prompt wording and orchestration policy are stored as raw strings inside `AppWindow` instead of isolated prompt templates or workflow configuration.

Why it matters:

- Prompt policy changes require editing the main window implementation instead of a smaller orchestration or prompt component.
- It is hard to test prompt construction independently from Win32 event handling.
- Workflow behavior becomes harder to reason about because state mutation and instruction generation happen together.

### 5. Automation IPC is centralized in one large string-dispatch block

Severity: Medium

Evidence:

- `pollAutomation` reads `_cmd.json`, parses raw JSON, deduplicates on `seq`, and dispatches commands through a long `if/else if` chain in `src/team_app/app_window.cpp:4029-4135` and the continuation below it.
- Each command reaches directly into window controls or other `AppWindow` helpers, while response creation is interleaved with command execution.

Why it matters:

- The command surface is difficult to extend safely because parsing, routing, validation, side effects, and response serialization are coupled.
- Adding one automation command increases the size and risk of the same high-traffic method.
- Schema validation is minimal; malformed but parseable command objects can still reach deep UI paths.

### 6. Background scan lifecycle ownership is ad hoc

Severity: Medium

Evidence:

- Project scanning runs on a detached thread that captures `this`, posts a raw heap-allocated `std::string` back to the window, and drops all errors silently in `src/team_app/app_window.cpp:3591-3611`.

Why it matters:

- Detached work makes shutdown and cancellation behavior harder to reason about.
- Error handling is intentionally quiet, so background failures disappear from the operator view and from tests unless they happen to affect later behavior.
- The message payload is hand-managed rather than carried as a typed task result.

## Cross-Cutting Improvement Opportunities

### Mixed-language boundary

- Replace shell-based Python invocation with direct process launch and explicit stdin/stdout pipes.
- Define one JSON envelope shared by C++ and Python: `version`, `ok`, `data`, `error`, and optional `warnings`.
- Separate stdout and stderr handling so stderr does not corrupt JSON transport.
- Surface structured scan failures into run logs and the UI instead of dropping them.

### AppWindow maintainability

- Split workflow orchestration, automation IPC, environment bootstrap, and project scanning out of `AppWindow`.
- Move prompt templates and supervisor-policy strings into dedicated prompt resources or builders.
- Replace the `pollAutomation` command chain with a registry of command handlers and request/response validators.
- Introduce typed background task results instead of detached lambdas passing raw pointers through window messages.

## Immediate Refactor Priorities

1. Harden the C++/Python boundary first, because it is the highest-risk seam and currently lacks protocol framing.
2. Extract automation IPC from `AppWindow` second, because it is a clean slice with obvious request/response boundaries.
3. Extract workflow orchestration and prompt composition third, because that will shrink `AppWindow` and make leader/worker behavior easier to test.
4. Move Codex/MCP bootstrap and trust management out of `AppWindow` after the orchestration split, because they are service concerns rather than window concerns.
