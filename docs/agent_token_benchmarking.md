# Agent Token Benchmarking

This repo now has two measurement lanes for token-efficiency work.

## 1. Deterministic Context-Cost Report

Use this to compare repo structure before and after refactors:

```powershell
py -3 scripts/context_cost_report.py run --mode tracked --format json --output artifacts/token_benchmarks/context_cost_before_tracked.json
py -3 scripts/context_cost_report.py run --mode effective --format json --output artifacts/token_benchmarks/context_cost_before_effective.json
py -3 scripts/context_cost_report.py run --mode effective --format markdown --output artifacts/token_benchmarks/context_cost_before_effective.md
```

What it reports:

- largest tracked or effective-discovery text/code files
- highest line-count files
- likely search-noise surfaces
- counts of files above line thresholds

Modes:

- `tracked`: based on `git ls-files`
- `effective`: based on default `rg --files`, so `.rgignore` affects the result

Interpretation:

- `effective` is the primary metric for default agent discovery cost.
- `tracked` is the inventory metric for total repo burden, even if `.rgignore` hides some paths from day-to-day discovery.

To compare saved reports:

```powershell
py -3 scripts/context_cost_report.py compare ^
  --before artifacts/token_benchmarks/context_cost_before_effective.json ^
  --after artifacts/token_benchmarks/context_cost_after_effective.json ^
  --output artifacts/token_benchmarks/context_cost_compare_effective.md
```

## 2. Live Codex Token Benchmark

Use this to measure a real Codex run on a fixed read-only benchmark task:

```powershell
py -3 scripts/benchmark_codex_token_usage.py run --label before_refactor --scenario prompts/token_benchmark_repo_triage.md
```

The script saves JSON results under `artifacts/token_benchmarks/`.
Each result also records whether wrapper or policy interference was detected in stderr so noisy runs can be identified before comparing them.

To compare runs:

```powershell
py -3 scripts/benchmark_codex_token_usage.py compare ^
  --before artifacts/token_benchmarks/live_codex_before_refactor.json ^
  --after artifacts/token_benchmarks/live_codex_after_refactor.json ^
  --output artifacts/token_benchmarks/live_codex_compare.md
```

Interpretation:

- Prefer a valid run with `policy_interference_detected=false`.
- If all available runs are policy-interfered, treat the live benchmark as directional and rely on the deterministic effective-mode report for the cleaner structural comparison.
- Use `total_observed_tokens` as the main cross-run comparison metric.
- `legacy_total_known_tokens` is kept only for backward comparison with older artifacts. It is a repo-local proxy that may double-count cached input if the upstream usage schema already includes cached tokens inside `input_tokens`.

Policy interference means the benchmarked Codex run did not execute as a clean read-only repo grounding pass. The wrapper or hook layer changed the path by:

- blocking or rejecting specific shell/tool commands
- forcing continuation via stop hooks
- injecting extra retries or recovery behavior that would not happen in a clean benchmark lane

The benchmark script marks this when stderr contains policy/hook signals such as `rejected: blocked by policy`, `hook block`, or `stop blocked`.

## Search Surface

Default `rg` discovery is now narrowed by `.rgignore` so bulky inactive material and local scratch surfaces do not dominate routine code navigation.

Start with `docs/repo_navigation_index.md` and `docs/mcp_navigation_index.md` before opening the largest MCP or Team App files whole.
