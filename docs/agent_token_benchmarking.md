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

The wrapper now supports explicit permission-mode benchmarking:

```powershell
py -3 scripts/benchmark_codex_token_usage.py run --label full_permissions_canary --wizard-permission-mode full_permissions
py -3 scripts/benchmark_codex_token_usage.py run --label guarded_canary --wizard-permission-mode guarded
```

The wrapper also supports explicit content-scope benchmarking:

```powershell
py -3 scripts/benchmark_codex_token_usage.py run --label default_narrow --wizard-permission-mode full_permissions --wizard-content-scope narrow_engineering
py -3 scripts/benchmark_codex_token_usage.py run --label wide_canary --wizard-permission-mode full_permissions --wizard-content-scope wide
```

The script saves JSON results under `artifacts/token_benchmarks/`.
Each result records:

- `permission_mode`, `sandbox_mode`, and `approval_policy`
- `content_scope`
- `wrapper_profile` and `native_hook_profile`
- `command_policy_interference_detected`
- `stop_hook_interference_detected`
- `policy_interference_reasons`

To compare runs:

```powershell
py -3 scripts/benchmark_codex_token_usage.py compare ^
  --before artifacts/token_benchmarks/live_codex_before_refactor.json ^
  --after artifacts/token_benchmarks/live_codex_after_refactor.json ^
  --output artifacts/token_benchmarks/live_codex_compare.md
```

Interpretation:

- Prefer a valid run with both `command_policy_interference_detected=false` and `stop_hook_interference_detected=false`.
- If all available runs are interfered, treat the live benchmark as directional and rely on the deterministic effective-mode report for the cleaner structural comparison.
- Use `total_observed_tokens` as the main cross-run comparison metric.
- `legacy_total_known_tokens` is kept only for backward comparison with older artifacts. It is a repo-local proxy that may double-count cached input if the upstream usage schema already includes cached tokens inside `input_tokens`.
- Compare only runs with the same `scenario_sha256`.
- The default system-wide posture is now `full_permissions + narrow_engineering`.
- Full permissions is not automatically cheaper. The content scope matters just as much: wider grounding can cost far more tokens even when the run is clean.
- Current measured default winner on the fixed scoped prompt is `full_permissions + narrow_engineering`: `264,770` observed tokens versus `356,091` for `full_permissions + wide` and `374,350` for `guarded + narrow_engineering`.

Interference means the benchmarked Codex run did not execute as a clean read-only repo grounding pass.

`command_policy_interference` means approval or sandbox policy rejected a command path.

`stop_hook_interference` means the wrapper stop-hook layer forced extra continuation or recovery behavior after the model had already produced a draft.

The script derives these flags from stderr signals such as `rejected: blocked by policy`, `hook block`, or `stop blocked`.

## Search Surface

Default `rg` discovery is now narrowed by `.rgignore` so bulky inactive material and local scratch surfaces do not dominate routine code navigation.

Default wrapper grounding is also narrowed by the `narrow_engineering` content scope. It pushes Codex toward:

- `src/`, `tests/`, `test/`, `docs/`, `scripts/`, `memory/`, `prompts/`, `config/`, `.github/`, `include/`, `app/`, `apps/`, `server/`, `client/`, `lib/`
- repo-root `README.md`, `AGENTS.md`, and `CLAUDE.md`

and away from scratch/temp/cache surfaces such as:

- `_pytest_scratch/`, `.codex-test-temp/`, `.codex_pytest_tmp/`, `.pytest_cache/`, `__pycache__/`, `build/`, `.cache/`, `node_modules/`, `artifacts/`

Start with `docs/repo_navigation_index.md` and `docs/mcp_navigation_index.md` before opening the largest MCP or Team App files whole.
