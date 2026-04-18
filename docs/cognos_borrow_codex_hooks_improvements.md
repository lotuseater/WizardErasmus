# Wizard_Erasmus Improvement Opportunities From Cognos + Codex-Wide Hooks Improvements

Date: 2026-04-17

## Hard checkpoint evidence (Fenrus note)

### Governor invariant evidence (must stay true)
- `src/tools/tool_base.h`: `makeGovernedTool(...)` always calls `gov->checkAndLog(call)` before execution.
- `src/core/engine.cpp`: tool loop also calls `governor_->checkAndLog(...)` before `tool_registry_.execute(...)`.
- `src/security/governor.cpp`: hard blocks are checked first and deny before allowlist checks.
- `src/security/hard_blocks.h`: hard blocks are compiled-in and non-configurable.

### C++/Python JSON-boundary evidence (DAB)
- C++ side: `src/automation/dab_subprocess.cpp` runs `python dab.py ...`, parses stdout JSON, and only special-cases `status == "error"`.
- Python side: `src/automation/python/dab.py` emits many payload shapes with `status` values `ok`, `warning`, and `error`.
- Gap observed: `DabSubprocess::runDab(..., int timeout_ms)` does not enforce `timeout_ms`; `_pclose` status is ignored; response schema is not validated per command.
- Additional boundary path: `src/core/instance_manager.cpp` has an independent `runPythonScript(...)` with raw JSON parse fallback to `{status:"ok", raw_output:...}`.

## A) What Wizard_Erasmus can borrow from Cognos

## P0 (high ROI, low risk)

1. Centralized storage-path discovery + env overrides
- Borrow from Cognos: `src/common/storage_paths.{h,cpp}` (`discover_storage_layout`, `ensure_directories`, env overrides).
- Why in Wizard: `config/default.yaml` and related docs still assume Windows-centric defaults (`C:/Users/Oleh/Documents/GitHub`), while runtime artifacts are spread across relative paths.
- Improvement:
  - Add `src/common/storage_paths.{h,cpp}` in Wizard with `WIZARD_REPO_ROOT`, `WIZARD_STORAGE_ROOT`.
  - Route audit, sqlite, session artifacts, and rollout-generated files through this layout.
  - Keep current defaults as fallback for backward compatibility.

2. Canonical command/tool catalog as single source of truth
- Borrow from Cognos: `src/common/command_catalog.{h,cpp}` and `docs/command_catalog.jsonl` pattern.
- Why in Wizard: tool capabilities appear duplicated across prompts/docs/wrappers (drift risk).
- Improvement:
  - Add `docs/tool_catalog.jsonl` and loader.
  - Generate: CLI help, Team App capability panel text, preflight summaries, and docs snippets from one catalog.

3. Deterministic broad smoke suite pattern
- Borrow from Cognos: monolithic but deterministic `tests/roadmap_smoke.cpp` strategy.
- Why in Wizard: tests exist, but cross-cutting invariants (governor + tool registry + DAB boundary + Team App control flow) are spread and easy to miss in regressions.
- Improvement:
  - Add `tests/unit/system_contract_smoke_test.cpp` with fixed-seed tests for:
    - governor hard-block precedence,
    - tool-governor dispatch invariant,
    - DAB JSON boundary contract,
    - path allowlist escape checks.

## P1 (important correctness)

4. Strict DAB JSON contract layer between C++ and Python
- Borrow idea from Cognos: explicit typed interfaces and ingestion validation discipline.
- Improvement:
  - Introduce `src/automation/dab_contract.h/.cpp` with per-command response validators.
  - Treat `status:"warning"` as non-fatal but structured warning (not silent success).
  - Enforce subprocess timeout and non-zero exit handling.
  - Apply same contract validation to `InstanceManager::runPythonScript(...)` paths.

5. Coverage/audit artifact for automation bridge reliability
- Borrow from Cognos: artifact reporting (`dataset_coverage.json`, `corpus_truth_report.json`).
- Improvement:
  - Add DAB contract coverage artifact (for commands exercised in tests) under test outputs.
  - Add failure taxonomy report (parse error, schema mismatch, timeout, nonzero exit).

## P2 (cleanup)

6. Remove duplicate security-check invocation in normal tool path
- Today both engine loop and `makeGovernedTool` call governor checks.
- Improvement:
  - Keep one authoritative enforcement point for tool execution path.
  - Preserve defense-in-depth for alternate entry points with explicit policy comments/tests.

## B) Codex improvements across all projects (tools + hooks)

## P0 baseline policy (global)

1. Two-tier default profile for every project
- Tier 1 (default): read-mostly MCP tools + advisory preflight only.
- Tier 2 (opt-in per project): mutating memory tools and post-edit hooks.
- Use a generated machine-local rollout pack (already supported by `scripts/wizard_tool_rollout.py`) as required bootstrap.

2. Hard contract: preflight/hook outputs must be structured and low-noise
- Require JSON schema for hook output fields (`severity`, `signal`, `actionable_items`, `evidence`).
- Suppress injections when signal is low (already partially implemented in rollout docs); enforce with tests.

3. Cross-project governor and workspace-root pinning
- No project should run Codex wrapper/hook stack without explicit workspace-root allowlist.
- Add a startup self-check that fails closed when roots are missing or mismatched.

## P1 reliability and operability

4. Standardized canary + verify-step CI lane
- Make `verify-step` + canary sequence a reusable CI job template for every repo using hooks/tools.
- Emit a single PASS/FAIL report artifact per step.

5. Global hook observability bundle
- Standard log schema for hook decisions across repos.
- Include latency, token impact, and suppression rate so noisy hooks are detected early.

6. Stale-build guard before automated execution
- For repos with local `build/`, detect stale or foreign generator artifacts and force explicit reconfigure path before running project commands.

## P2 governance/process

7. Shared “tool catalog + policy matrix” doc template for all repos
- Combine command/tool inventory, risk class, approval requirements, and test coverage in one generated artifact.

8. Upgrade policy automation
- Enforce tool-version minimums via preflight checks rather than ad-hoc fixes.

## First implementation slice (smallest useful)

1. Add Wizard storage path abstraction and wire audit/sqlite/session outputs.
2. Add DAB contract validator + timeout/exit-code handling in `DabSubprocess` and `InstanceManager`.
3. Add one cross-cutting smoke test file for governor + DAB contract invariants.
4. Add global hook JSON schema and verify-step CI template.
