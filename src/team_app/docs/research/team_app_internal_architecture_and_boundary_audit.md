# Team App Internal Architecture and Boundary Audit

Date: 2026-04-02

## Scope

This note focuses on the Team App as it exists in `src/team_app`.
The goal is to identify concrete improvement opportunities without changing code.

Reviewed internal evidence:

- `src/team_app/README.md`
- `src/team_app/app_window.cpp`
- `src/team_app/app_window.h`
- `src/team_app/agent_process.cpp`
- `src/team_app/agent_process.h`
- `src/team_app/project_scanner.py`
- `src/team_app/local_llm.py`
- `src/team_app/director_preprocessor.py`
- `src/team_app/fake_agent.py`
- `src/team_app/fake_codex_exec.py`
- `src/team_app/test_team_app.py`
- `src/security/governor.h`
- `src/security/hard_blocks.h`
- `src/team_app/docs/research/live_collaboration_and_runtime_recovery_ux.md`

## Current Structure

The Team App is not split into a clean "UI only" shell plus a separate orchestration core.
The main window owns meaningful runtime logic:

- launcher preset selection and command override UI in `app_window.cpp:1292-1310`
- per-agent launcher override resolution in `app_window.cpp:1811-1852`
- task kickoff and project scanning in `app_window.cpp:3381-3455`
- oversight loops, redirects, pending resume tracking, and phase transitions in `app_window.cpp:2096-2641`
- summary generation and completion routing in `app_window.cpp:2978-3018`
- MCP bridge repair/setup and trust state in `app_window.cpp:4057-4158`

The subprocess and stream layer lives in `agent_process.cpp`:

- `.bat` wrapper generation and `cmd.exe /d /c` construction in `agent_process.cpp:481-499`
- process spawn in `agent_process.cpp:501-574`
- JSON line buffering and event parsing in `agent_process.cpp:740-939`
- helper-based Python execution in `agent_process.cpp:1395-1449`

## Findings

### 1. The app's orchestration logic is spread across the UI and process layers

`app_window.cpp` is not just rendering controls. It decides launch presets, agent-specific overrides, project scanning, supervision, trust flow, and MCP bridge health. `agent_process.cpp` then turns those choices into shell commands and pipe-driven sessions.

Implication:

- UI changes and runtime changes are tightly coupled.
- Bugs in launch behavior are likely to require edits in both files.
- Documentation and tests should treat `app_window.cpp` as part of the mixed-language boundary, not merely presentation.

### 2. The launch path is shell-heavy and only partly structured

The app writes a temporary `.bat` file, then launches it through `cmd.exe /d /c` (`agent_process.cpp:491-499`). The command override UI also accepts free text and can replace the launcher command entirely (`app_window.cpp:1299-1310`, `app_window.cpp:1811-1825`).

Risks:

- quoting and escaping bugs are harder to reason about on Windows
- provenance is weak when free-form commands are allowed
- runtime failures become shell failures first and app-level failures second
- operator trust is reduced because the UI does not explain the effective command clearly

### 3. The direct C++ to Python JSON contract is narrow but important

The most explicit app-owned C++ to Python boundary visible in the code is the project scanner path:

- `app_window.cpp:3433-3448` calls `agents_.runPythonScript("src/team_app/project_scanner.py", input.dump(), 15000)`
- `agent_process.cpp:1395-1416` writes JSON to a temp file and shells `python "<script>" < "<inputFile>"`
- `project_scanner.py:445-475` reads JSON from stdin, dispatches on `action`, and prints JSON to stdout

Current contract observations:

- input is loosely structured JSON, not a validated schema
- output is parsed dynamically and only `structure_summary` is checked before the result is used
- Python errors are collapsed into generic failure rather than typed error states

Implication:

- this path is easy to extend quickly, but hard to debug rigorously
- scanner failures are likely to surface as missing summaries rather than actionable diagnostics

### 4. Team App supports multiple runtime launch modes, but the boundaries are under-documented

The codebase currently mixes:

- normal agent launches through configured launch presets and command overrides
- codex MCP setup through `codex mcp add wizard-codex --env ... -- python <bridge_script>` in `app_window.cpp:4117-4122`
- test-only fake backends configured through `python src/team_app/fake_agent.py` and `python src/team_app/fake_codex_exec.py` in `test_team_app.py:311-322`

This is useful for testing and fallback behavior, but it creates ambiguity:

- which launches are production/runtime behavior versus harness-only behavior
- which Python entrypoints are part of the real product contract
- which JSON event schemas are stable enough to document

### 5. Observability exists internally, but it is optimized for the app and automation, not the human operator

Existing signals:

- status bar fields for phase, MCP status, and trust status (`app_window.cpp:2092`, `app_window.cpp:3998-3999`)
- pending resume count in automation snapshots (`app_window.cpp:4004`)
- periodic oversight with redirect history (`app_window.cpp:2402-2641`)
- automation files and run artifacts described in `src/team_app/README.md`

Existing UX problems are already documented in `research/live_collaboration_and_runtime_recovery_ux.md`.

The architecture consequence is important: the runtime already computes enough state for a stronger UI.
Most gaps are presentation and structuring gaps, not total absence of data.

### 6. Local-model optimization is present, but its behavior is opaque from the main UI

`director_preprocessor.py` and `local_llm.py` show a performance-oriented design:

- local heuristics route some tasks to Ollama-backed models
- compression and classification try to reduce token cost before director prompts
- fallback behavior silently swaps from local-model output to regex or raw text

That is operationally pragmatic, but it creates maintainability and trust issues:

- users do not know when local heuristics changed the data shape
- debugging quality regressions is hard without explicit traceability
- the fallback path is helpful technically but invisible behaviorally

### 7. The test harness is strong, but it also reveals configuration sprawl

`test_team_app.py` is a strong asset:

- deterministic file-based automation
- background launch handling
- fake Claude and fake Codex backends
- trust prompt helpers

But it also highlights a gap:

- runtime launch behavior, fake launch behavior, and automation-only behavior are all configurable from similar surfaces
- the product does not yet make those differences legible in the UI

## Summary of Improvement Pressure

The highest-leverage internal issues are:

1. Make the runtime launch surface explicit and safer.
2. Turn the project scanner and event-stream contracts into documented, typed boundaries.
3. Expose existing runtime state in a more actionable UI.
4. Distinguish production launches, test launches, and advanced overrides clearly.
5. Add better tracing for local-model decisions, redirects, resumes, and trust/MCP incidents.

## Evidence-Based Recommendations

- Treat `app_window.cpp` and `agent_process.cpp` as one orchestration surface for planning, testing, and documentation.
- Document separate inventories for runtime launches and test-only launches.
- Add explicit JSON contract documentation for:
  - project scanner input/output
  - codex exec event streams
  - automation snapshot/command payloads
- Prefer structured launcher configuration over free-form command strings for the default path.
- Surface internal state already available in memory before adding new background logic.

## Explicit Unresolved Rows

These are intentionally left as explicit follow-up rows rather than reasons to keep tracing in this docs-only turn.

| Area | Current evidence | Why unresolved | Recommended next step |
|---|---|---|---|
| Full runtime launch inventory | `app_window.cpp`, `agent_process.cpp`, `test_team_app.py`, and the visible Python helpers show the main launch surfaces | The repo has multiple presets, overrides, and bridge-related paths; a production-grade launch matrix should be assembled during implementation prep, not by indefinite read-only tracing | Create a single runtime/test launch inventory document and fill any missing rows from exact call sites |
| Codex exec event schema | `agent_process.cpp` clearly buffers and parses JSON event lines, and `fake_codex_exec.py` shows a representative event stream | The exact stable schema for real Codex output is not fully documented in this repo snapshot | Write a versioned schema doc with required versus optional event fields |
| Local preprocessing call graph | `director_preprocessor.py` and `local_llm.py` show the optimization strategy and fallback logic | The complete runtime path from every UI action to these helpers is not yet cataloged | Add one tracing or telemetry pass only when implementation starts, then document actual call sites |
| Governor interaction visibility from Team App | Root repo rules require governor enforcement, and Team App configures the Codex MCP bridge | The user-facing app does not yet surface which runtime actions are governed, bridged, or local | Add an operator-facing explanation layer after the launch inventory exists |

The key point is that these gaps do not block the current doc set. They should be carried as explicit unresolved rows, not as justification for more open-ended investigation in this phase.

## Security Governor Coverage Gap

The Security Governor is a real product boundary, not just an implementation detail.
`src/security/governor.h` defines:

- `ActionVerdict` values: `Allow`, `AllowLogged`, `DenySilent`, `DenyExplain`, `AskUser`
- a structured `ToolCall` with `tool_name`, `target`, `args`, and `raw_json`
- category-specific checks for filesystem, window, process, and URL targets
- allowlist and audit-log dependencies

`src/security/hard_blocks.h` adds compiled-in hard blocks that cannot be overridden by config and can reject paths, window titles, URLs, environment variables, and process names.

Current Team App gap:

- the app documents MCP bridge setup and trust state, but it does not clearly explain which actions are governor-mediated, which are local process launches, and which failures came from hard blocks versus other runtime causes
- this leaves a safety blind spot for operators, especially when command overrides, bridge repair, or future tool execution paths are involved

Concrete improvement direction:

- add a governor coverage table to the runtime documentation
- surface operator-friendly explanations for `DenyExplain` and `AskUser`
- distinguish hard-block denials from trust prompts, shell failures, and network failures in the UI and logs
