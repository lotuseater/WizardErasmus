# 02 Execution Boundary Plan

Date: 2026-04-02
Scope: implementation plan for the mandatory execution checkpoint and the C++ to Python `dab.py` JSON boundary only.

## Goal

Make the execution boundary strict enough that:

1. Every desktop-automation action reaches a verified governor checkpoint first.
2. `hard_blocks` remains the non-bypassable first gate.
3. The `dab.py` subprocess interface behaves like a stable JSON contract instead of an ad hoc stdout convention.

## Priority order

### P0. Make the governor checkpoint the only approved DAB ingress

Problem:

- The governed tool path is explicit.
- `InstanceManager::typeIntoTerminal(...)` also launches `dab.py` directly through a local Python helper.

Plan:

- Remove or isolate direct production `dab.py` launches that do not have adjacent governor evidence.
- Either route `InstanceManager` desktop actions through a governed bridge entrypoint, or inject a `Governor` into that path and run the same pre-execution `ToolCall` check there.
- Keep `hard_blocks` first in the policy order; do not weaken it.

Acceptance criteria:

- Every verified `dab.py` launch site has a visible governor checkpoint before process spawn, or is explicitly removed from production flow.

### P0. Normalize the DAB JSON contract

Problem:

- `dab.py` currently produces inconsistent top-level result and error shapes.
- `runDab(...)` only treats `status == "error"` as failure.

Plan:

- Define one response envelope for all `dab.py` commands:
  - success: `{"status":"ok","command":"...","data":{...}}`
  - failure: `{"status":"error","command":"...","msg":"...","code":"..."}`
- Update dispatcher-level failures so unknown-command and wrong-arity cases also emit `status: error`.
- Normalize high-variance success payloads behind stable keys inside `data`.

Acceptance criteria:

- Unknown command, wrong argument count, and handler failure all produce the same top-level failure shape.
- Window lookup no longer requires C++ to guess between multiple payload layouts.

### P1. Harden the C++ parser and failure handling

Problem:

- Parsed JSON currently wins too easily, and legacy error shapes can be misread as success.

Plan:

- Make `runDab(...)` reject non-object JSON, missing `status`, legacy bare `error` payloads, and non-zero exit codes unless explicitly documented otherwise.
- Add temporary compatibility logic only if migration requires it, then remove it.

Acceptance criteria:

- A malformed or partially compatible DAB response cannot be mistaken for success.
- The bridge returns one failure model to its callers.

### P1. Add narrow tests for the checkpoint and contract

Plan:

- Add governor tests that verify hard blocks fire before allowlist logic.
- Add DAB bridge tests for `status: error`, legacy bare `error`, non-JSON stdout, empty stdout, and dispatcher failures.
- Add one regression test around any remaining non-tool DAB ingress so checkpoint behavior is explicit.

Acceptance criteria:

- Contract regressions fail in narrow tests without requiring a live desktop.
- A future refactor cannot silently bypass `Governor::checkAndLog(...)` for desktop automation paths.

## Delivery sequence

1. Seal the ingress by resolving direct `dab.py` launch paths first.
2. Normalize the Python response envelope.
3. Harden the C++ parser against malformed and legacy shapes.
4. Add narrow tests for checkpoint order and contract failures.

## First change

The first implementation step should be to remove ambiguity about where the mandatory governor checkpoint lives. A stricter JSON contract matters, but it comes after ensuring there is one approved execution path into `dab.py` rather than multiple paths with different security guarantees.
