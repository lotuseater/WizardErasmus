# Worker 1 Execution Backlog (PR-sized, with gates)

## Dependency note
- Independent first: PR-01, PR-02, PR-03 can run in parallel.
- Dependent later: PR-04 depends on PR-02 and PR-03.
- Governance rule for all PRs: no bypass of `src/security/governor.*` and no weakening of `src/security/hard_blocks.*`.

## PR-01: Cross-project baseline artifacts
- Goal: establish reusable Codex operating standard for all repos.
- Changes:
  - add `docs/codex_global_baseline.md`
  - add `docs/codex_rollout_checklist.md`
  - add `config/tool_rollout/global_baseline.json`
- Test gates:
  - `python scripts/wizard_tool_rollout.py print-canaries --step kb_status`
  - `python scripts/wizard_tool_rollout.py verify-step --step kb_status`

## PR-02: Stale build-tree guard
- Goal: prevent false verification from stale or incompatible build directories.
- Changes:
  - add `scripts/verify_build_tree.py`
  - integrate into `scripts/wizard_tool_rollout.py verify-step` prechecks
  - document expected behavior in `docs/tool_and_hook_rollout.md`
- Test gates:
  - `python scripts/verify_build_tree.py --repo . --build-dir build`
  - `python scripts/wizard_tool_rollout.py verify-step --step search_symbols --baseline-enabled kb_status`

## PR-03: C++/Python boundary hardening for DAB JSON contract
- Goal: guarantee fail-closed behavior on malformed/ambiguous DAB output.
- Changes:
  - tighten parsing and error paths in `src/automation/dab_subprocess.cpp`
  - add boundary tests in `src/mcp/test_dab_integration.py` (and/or new focused test file)
  - optional schema note update in `src/team_app/docs/automation_contract_v1.json`
- Test gates:
  - `pytest -q src/mcp/test_dab_integration.py src/mcp/test_dab_inline.py`
  - if C++ touched: `cmake --build build && ctest --test-dir build --output-on-failure`

## PR-04: Governor invariant tests (non-regression)
- Goal: make governor and hard-block behavior regression-proof.
- Changes:
  - add focused tests for tool-category routing + deny paths
  - cover file path/window/process/url hard-blocks from `src/security/hard_blocks.cpp`
- Test gates:
  - `cmake --build build && ctest --test-dir build --output-on-failure`
  - targeted policy tests for deny/ask/allow transitions

## PR-05: Reviewer confidence trace for Fenrus
- Goal: evidence-backed plan validation decisions in Team App.
- Changes:
  - add structured reviewer trace fields in Team App run artifacts
  - surface approve/modify/stop rationale for each gate
- Test gates:
  - Team App integration scenario (`src/team_app/test_team_app.py`)
  - `pytest -q src/team_app/test_team_app.py`
  - if C++ touched: `cmake --build build && ctest --test-dir build --output-on-failure`

## PR-06: Command-catalog-backed ops help
- Goal: deterministic command/help responses and rollout canary guidance.
- Changes:
  - add catalog source (`docs/command_catalog.jsonl` or equivalent)
  - wire matching logic into `src/mcp/wizard_mcp_server.py`
  - align canary/help docs in `docs/tool_and_hook_rollout.md`
- Test gates:
  - `pytest -q src/mcp/test_wizard_tool_rollout.py`
  - command/help lookup tests in MCP server test suite

## PR-07: Memory/source identity normalization (adapt-later)
- Goal: reduce duplicate/low-quality imported memory facts.
- Changes:
  - normalize source keys in `src/mcp/codex_memory_importer.py` and `src/mcp/history_importer.py`
  - update DB write/read helpers in `src/mcp/wizard_db.py` as needed
- Test gates:
  - `pytest -q src/mcp/test_codex_memory_importer.py src/mcp/test_history_importer.py src/mcp/test_wizard_db.py`

## Promotion gates (apply to every PR)
1. Direct verification for the changed layer passes.
2. No security-governor invariant is weakened.
3. No DAB JSON contract regressions for touched boundary code.
4. Rollback path exists and is documented before merge.

