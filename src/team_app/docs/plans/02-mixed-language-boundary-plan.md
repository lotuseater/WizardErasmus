# Mixed-Language Boundary Plan

Date: 2026-04-02

Inputs:

- `docs/research/02-mixed-language-boundary-audit.md`
- Direct inspection of `src/team_app/app_window.cpp`, `src/team_app/agent_process.cpp`, `src/team_app/project_scanner.py`, `src/team_app/test_team_app.py`, `src/security/governor.*`, `src/core/engine.cpp`, and `src/tools/tool_base.h`

Constraints:

- Preserve the Security Governor and do not weaken `src/security/hard_blocks.h`.
- Treat launch-command override safety as an execution-correctness problem, not a visual redesign task.
- Keep test-only backends available, but make them harder to confuse with supported runtime paths.

## Priority Plan

| Priority | Target rows | Change | Why first | Concrete acceptance signal |
| --- | --- | --- | --- | --- |
| `P0` | `RT-AGENT-001`, `RT-AGENT-002`, `RT-CMD-PY-001`, `RT-CMD-PROC-001` to `003` | Put all Team App child-process launches behind one explicit launcher service or preflight gate that records executable, args, cwd, backend type, and trust/MCP prerequisites before execution | The audit shows no evidence that Team App internal launches currently pass through the governor path | Every runtime launch row is emitted from one place, and docs can point to one policy surface instead of multiple ad hoc `CreateProcess*` sites |
| `P0` | `RT-CMD-PY-001`, `RT-CMD-PROC-001` to `003` | Replace `cmd.exe /d /c` plus shell redirection for helper/process calls with direct process invocation, explicit stdin writes where needed, concurrent pipe draining, and separated stdout/stderr capture | `runCommand` currently waits before draining and merges stderr into stdout | The helper/process wrapper can report `exit_code`, `stdout`, `stderr`, and `timed_out` separately without shell-only quoting behavior |
| `P1` | `RT-CMD-PY-001` | Define and enforce a versioned scanner envelope: `{"ok": bool, "data": ..., "error": ...}` | The current scanner path silently drops transport and schema failures | `AppWindow` can surface scanner failure reason explicitly instead of returning early on parse failure or missing `structure_summary` |
| `P1` | `RT-AGENT-002` | Harden Codex exec event handling with a stable event schema adapter, explicit error-event capture, and durable logging of non-JSON lines | The current parser only accepts a narrow event set and drops non-JSON lines | Unexpected Codex output produces a typed incident instead of only "Codex returned no final response." |
| `P1` | `RT-CMD-PROC-001` to `003` | Make MCP server maintenance parse structured outcomes instead of substring matching raw merged output | `ensureCodexMcpServer` currently infers validity by searching plain text and ignores remove output | `mcp get`, `mcp remove`, and `mcp add` each produce a typed success or failure record with explicit remediation text |
| `P1` | `RT-AGENT-001`, `RT-AGENT-002`, `TEST-BACKEND-001`, `TEST-BACKEND-002` | Show the effective launch mode before execution: resolved executable, backend type, whether command override is active, and whether the command is a known test-only fake backend | This is the clearest operator-trust improvement tied directly to execution correctness | Before launch, the operator can see whether the run is real Codex, legacy CLI, fake legacy, or fake Codex, and whether trust/MCP preconditions are satisfied |
| `P2` | `RT-AGENT-003`, `RT-CMD-PY-UNRES-001`, `RT-CMD-PY-UNRES-002` | Either wire these paths intentionally and document them, or delete/archive them from the active runtime surface | Unreachable and unowned entrypoints increase maintenance cost | Each unresolved row becomes either resolved with an exact caller or removed from the active launch inventory |
| `P2` | `TEST-*` plus all runtime rows | Expand automated tests around real boundary failures instead of only happy-path fake backends | Current tests are strongest where the boundary is most simulated | The test suite has explicit coverage for scanner stderr contamination, scanner timeout, MCP command failure, Codex malformed event lines, and launch-policy reporting |

## Recommended Implementation Order

### 1. Centralize launch mediation

Create one Team App launcher path for:

- legacy worker launches
- Codex per-turn launches
- Python helper launches
- Codex MCP maintenance commands

This layer should produce one structured launch record with:

- row ID or launch kind
- resolved executable
- resolved argument vector
- cwd
- timeout
- stdout/stderr capture mode
- whether the path is runtime, advanced override, or test-only

This does not require routing Team App through `wizard::core::Engine`, but it does require an explicit decision on whether the Team App boundary is intentionally outside the governor or needs equivalent policy checks.

### 2. Replace shell-mediated helper/process transport

For `RT-CMD-PY-001` and `RT-CMD-PROC-*`:

- stop building `cmd.exe /d /c ...` strings when a direct process launch is possible
- stop using `< "<temp json>"` shell redirection for JSON helpers
- drain stdout and stderr while the child runs, not only after `WaitForSingleObject`
- distinguish timeout, launch failure, non-zero exit, JSON parse failure, and schema failure

This is the main reliability and performance fix because it removes the current wait-then-drain and merged-stream behavior.

### 3. Define typed contracts for the two most important runtime seams

For `RT-CMD-PY-001`:

- version the scanner request and response
- make the response envelope explicit
- require a typed error object on failure

For `RT-AGENT-002`:

- record the expected Codex event types in one adapter layer
- preserve unexpected raw lines in the run artifact
- mark missing terminal events as a typed protocol error

### 4. Make override provenance explicit before launch

Keep command override available, but present the effective launch to the operator before execution:

- preset name
- backend type
- resolved executable
- extra args
- danger flag
- trust state
- MCP bridge state
- test-only warning when the command matches `fake_agent.py` or `fake_codex_exec.py`

This is the operator-trust work that directly affects execution correctness without drifting into general layout redesign.

### 5. Resolve inventory drift

Handle the currently unresolved rows directly:

- `RT-AGENT-003`: either make `spawnConPty` reachable by design or remove the dead branch from the active launch inventory
- `RT-CMD-PY-UNRES-001`: document the exact caller for `local_llm.py` or demote it from runtime-boundary docs
- `RT-CMD-PY-UNRES-002`: document the exact caller for `director_preprocessor.py` or demote it from runtime-boundary docs

The goal is a boundary document where every active entrypoint has one exact caller.

### 6. Add boundary-focused tests

Add automated checks for:

- scanner stderr before JSON output
- scanner timeout and malformed JSON
- large child output in helper/process wrappers
- `codex mcp get/remove/add` non-zero exit handling
- Codex exec malformed or partial JSON event lines
- launch reporting that differentiates real and fake backends
- explicit assertion of whether Team App internal launches are governed or intentionally exempt

## Specific Recommendations by Finding

### Finding 1: Team App launches are not evidenced as governed

Plan:

- Make the launch policy explicit in docs and code comments.
- If Team App launches must be governed, add a policy gate before `CreateProcess*`.
- If they are intentionally exempt, document that the governor only begins once `wizard_erasmus.exe` handles downstream tool calls.

Do not:

- bypass the existing governor for downstream tool calls
- weaken hard blocks

### Finding 2: `runCommand` is the main transport risk

Plan:

- Replace the current wait-then-drain wrapper first.
- Return a richer result type than `{success, output, exit_code}`.
- Capture stderr separately.

### Finding 3: Scanner contract is brittle

Plan:

- Give `project_scanner.py` a stable envelope and explicit error payload.
- Let `AppWindow` surface scan failure reasons in chat or status instead of failing silently.

### Finding 4: Codex event parsing is narrow

Plan:

- Preserve raw unexpected lines.
- Treat missing `item.completed` / `agent_message` as protocol incidents with explicit diagnostics.
- Keep the session thread ID and resume semantics in one documented adapter.

### Finding 5: Unresolved and unreachable paths should not remain ambiguous

Plan:

- Resolve or retire `spawnConPty`.
- Resolve or retire undocumented Python helper entrypoints.

### Finding 6: Tests need more real-boundary failure coverage

Plan:

- Keep the fake backends.
- Add failure-mode coverage around the real helper/process wrappers and protocol adapters.

## First Implementation Slice

If implementation starts from this plan, the smallest high-value first slice is:

1. Replace `runCommand` with a direct child-process wrapper that drains stdout/stderr concurrently.
2. Move `runPythonScript` to direct stdin writes and typed result reporting.
3. Upgrade the scanner caller to surface typed failure details.
4. Add one regression test that proves stderr text no longer corrupts a successful scanner JSON response.

That slice addresses the most brittle verified boundary without changing the broader orchestration model yet.
