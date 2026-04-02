# 02 Execution Boundary Audit

Date: 2026-04-02
Scope: execution-boundary audit only. This note covers the mandatory security checkpoint in `src/security/governor.h` and `src/security/hard_blocks.h`, plus the C++ to Python `src/automation/python/dab.py` JSON subprocess boundary.

## Executive answer

The guarded execution path exists, but the boundary is not yet single-entry.

- The mandatory governor checkpoint is present in the normal tool path.
- `hard_blocks` is compiled in and checked before allowlist logic.
- The `dab.py` boundary is JSON-based, but the contract is loose and inconsistent.
- There is at least one verified direct `dab.py` launch path outside the audited governor wrapper path.

## Verified boundary facts

### 1. The governed tool path is explicit

- `makeGovernedTool(...)` builds a `security::ToolCall` and calls `gov->checkAndLog(call)` before executing the raw tool handler in `src/tools/tool_base.h`.
- `Engine` creates one shared `Governor` and passes it into tool registration in `src/core/engine.cpp`.
- The UI interaction tools that can reach desktop automation are registered through that governed wrapper in `src/tools/ui_interaction_tool.cpp`.

Meaning:

- In the normal tool-registry path, the governor checkpoint is in front of execution.

### 2. `hard_blocks` is the first gate

- `Governor` owns `HardBlocks hard_blocks_` in `src/security/governor.h`.
- `Governor::check(...)` runs hard-block checks before allowlist logic in `src/security/governor.cpp`.
- `hard_blocks.h` states those rules are compiled into the binary and cannot be overridden by config.

Meaning:

- The intended order is hard block first, then category-specific governor logic, then allowlist or approval behavior.

### 3. The DAB boundary is a subprocess JSON contract

- `DabSubprocess` is documented as the class that spawns Python `dab.py` in `src/automation/dab_subprocess.h`.
- `runDab(...)` executes `python <dab.py> ...`, captures stdout, and parses stdout as JSON in `src/automation/dab_subprocess.cpp`.
- `dab.py` documents `python dab.py <command> [args...]` and states that all output is JSON.

Meaning:

- The C++ to Python desktop-automation boundary is stdout-delimited JSON passed through a spawned Python process.

### 4. The JSON contract is not normalized

- C++ window lookup accepts multiple result shapes such as direct `hwnd`, `matches`, or `windows` in `src/automation/dab_subprocess.cpp`.
- `runDab(...)` only treats `j["status"] == "error"` as failure.
- `dab.py` handlers often emit `{"status":"ok", ...}` or `{"status":"error","msg":...}`, but the main dispatcher also emits bare `{"error":...}` objects for some failures.

Meaning:

- A JSON object with an `error` key but no `status` key can slip past the current failure check.
- The bridge tolerates multiple payload shapes for the same conceptual result.

### 5. A direct `dab.py` launch path exists outside the audited governor wrapper path

- `InstanceManager` takes `AutomationBridge` and `AuditLog`, but not a `Governor`, in `src/core/instance_manager.h`.
- `instance_manager.cpp` defines a local `runPythonScript(...)` helper that shells out to Python and parses JSON directly.
- `InstanceManager::typeIntoTerminal(...)` uses that helper to invoke `dab.py` commands directly.

Meaning:

- The execution boundary is not yet sealed behind one approved ingress.

## Bottom line

The mandatory checkpoint is real and well positioned in the governed tool path, but the execution boundary is not yet strict enough. The main risk is not just that `dab.py` exists; it is that `dab.py` is reachable through more than one launch path while the JSON contract remains under-specified and inconsistently enforced.
