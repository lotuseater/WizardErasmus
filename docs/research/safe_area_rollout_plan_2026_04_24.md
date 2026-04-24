# Safe-Area Rollout Plan — 2026-04-24

## Goal

Continue token-efficiency work in repo areas that are low-risk, measurable, and unlikely to collide with the current hot `src/team_app` tree.

## Safe Areas

- `src/mcp/`
  Keep splitting monolithic MCP and DB surfaces into small helper modules while preserving public tool names and JSON shapes.
- `scripts/`
  Keep the token benchmark and context-cost tools accurate, explicit, and cheap to rerun.
- `docs/`, `memory/`, `AGENTS.md`
  Keep navigation, durable facts, and operational guidance short and non-duplicative.
- `.rgignore` and `.gitignore`
  Keep discovery noise down without hiding real engineering inputs.

## Risky Areas To Defer

- `src/team_app/**`
- Team App C++ tests and broad CMake/test graph work
- mixed wrapper experiments already dirty in `ai_wrappers/**`
- ad hoc scratch files and local prototypes

## Safe Execution Order

1. Finish `wizard_mcp_server.py` tool-family extraction.
2. Continue reducing `wizard_db.py` by moving coherent reasoning/pattern clusters into helper modules.
3. Split oversized MCP tests by family once the production-side helper boundaries are stable.
4. Keep benchmark semantics trustworthy and rerun measurements after each major safe slice.
5. Update navigation docs only when the code shape changes enough to justify it.

## Current Priorities

### 1. MCP server extraction

- continue moving remaining learning/calibration/replay-style handlers out of `wizard_mcp_server.py`
- preserve one registration surface in the server file
- avoid mixed behavior changes during extraction

### 2. DB facade reduction

- continue moving reasoning and pattern helpers out of `wizard_db.py`
- preserve public caller compatibility
- harden isolated test paths so helper extraction does not require incidental table setup

### 3. Test-surface reduction

- reduce `src/mcp/test_cognitive_tools.py` by splitting large test families into separate files
- move by behavior family, not arbitrary chunk size
- keep shared test setup minimal and explicit

### 4. Benchmark trustworthiness

- prefer `effective` discovery reports for search-cost claims
- prefer `total_observed_tokens` over legacy aggregate token proxies
- treat policy-interfered runs as directional, not authoritative

## Success Criteria

- `wizard_mcp_server.py` continues to shrink materially
- `wizard_db.py` continues to act more like a facade than an implementation dump
- MCP test files become smaller and easier to target
- effective-mode discovery stays clean
- benchmark docs and artifacts remain interpretable without tribal knowledge

## Do Not Do In This Safe Lane

- do not sweep unrelated dirty files into commits
- do not start `src/team_app` mega-file surgery while that tree is still locally active
- do not treat noisy live benchmark regressions as proof of code regression without checking hook/policy interference first
