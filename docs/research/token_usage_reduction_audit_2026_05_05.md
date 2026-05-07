# Token Usage Reduction Audit - 2026-05-05

## Scope

Investigate recent Codex conversations on this PC, current Wizard/Codex cache behavior, Graphify/GSD2/BMAD token-saving patterns, recent Codex commits, and immediate improvements to `move_predictor`.

## Sources Inspected

- Local Codex history: `C:\Users\Oleh\.codex\history.jsonl` and recent `C:\Users\Oleh\.codex\sessions\2026\...` session files.
- Cache telemetry: shared Wizard cache under `C:\Users\Oleh\.claude\cache`.
- Codex repo recent commits on `local-codex-customizations`.
- Wizard predictor implementation and tests in `src/mcp/move_predictor.py` and `tests/test_first_moves.py`.
- Graphify: <https://github.com/safishamsi/graphify>.
- GSD2: <https://github.com/gsd-build/gsd-2>.
- BMAD docs: <https://docs.bmad-method.org/how-to/shard-large-documents/> and <https://docs.bmad-method.org/reference/core-tools/>.

## Verified Local Findings

- Last 7 days of Codex history contained about 2,340 prompts across 42 sessions. Roughly 1,904 were continuation/resume prompts, which means repeated resume/review loops dominate interactive churn.
- Recent session artifacts included very large JSONL files, with the largest sessions driven by repeated tool calls, searches, and verbose command outputs.
- The active Codex wrapper points at `C:\Users\Oleh\.codex\local-builds\active-custom-codex\codex.exe`, with operation-cache environment wiring enabled.
- The shared cache database is currently in `C:\Users\Oleh\.claude\cache`, not `C:\Users\Oleh\.codex\cache`.
- Seven-day cache telemetry showed a low global hit rate, about 16 percent by event count. Codex-specific stored rows had effectively no row hits in the inspected window.
- Most misses were not subtle invalidation misses. The dominant categories were tools disabled for caching, no entry, stored rows, TTL expiration, and tiny/size-gated outputs.

## External Tool Principles

Graphify builds a graph from a corpus, then expects agents to read a high-level report and query focused subgraphs instead of loading raw files. Its own README says the graph is not meant to be pasted whole, and its benchmark estimates savings by comparing raw corpus tokens to the token size of query subgraphs. In local smoke tests, this was useful on a focused 44-file Wizard cache/predictor slice, but not useful on a tiny 3-file corpus. The quality issue to solve before automation is production-path bias: cache-bridge queries sometimes pulled tests before implementation files.

GSD2's strongest reusable pattern is not a graph. It is runtime control: fresh task sessions, exact context injection, persistent state, output digesting, token/cost tracking, and loop detection. The most applicable idea here is a Codex/Wizard microtool path that saves full stdout/stderr to disk and returns a short digest plus searchable run id to the model.

BMAD's useful pieces for this system are document distillation, sharding, and indexes. Sharding is most relevant for large stable Markdown artifacts, while distillation is better for frequently reread specs, plans, and research notes. It is less directly useful for changing source code than predictor-based file routing.

## Implemented Predictor Improvements

- Cache/token prompts now pin the real cache implementation and audit surfaces: `tool_cache.py`, `codex_cache_bridge.py`, pretool hook, report helpers, MCP server wrapper, workflow audit helper, and token benchmark script.
- First-moves routing no longer treats generic cache/MCP/tool prompts as first-moves architecture prompts.
- Generic words like `current`, `compare`, and `stale` no longer trigger changed-source fallback reads.
- Test-like filenames are strongly deprioritized unless the prompt requests tests or coverage.

## Implemented Output-Distillation Improvement

- Codex continuation sidecars now distill long output by scanning the whole output, not only the beginning.
- Distilled output now records a stable SHA-256 digest, signal counts, late failure/error/warning/pass lines, and file mentions.
- Injected continuation output remains compact: counts, top signals, file hints, and head/tail lines are capped before entering the next prompt.

## Implemented Command-Digest Microtool

- Added `scripts/run_with_digest.py`, a small wrapper for noisy commands. It writes full stdout/stderr to local log files and prints compact JSON containing exit code, duration, SHA-256 digests, head/tail lines, signal counts, file mentions, and log paths.
- The wrapper exits 0 by default so failing test/build commands can still return a compact, parseable digest. Use `--propagate-exit-code` when a caller needs the wrapped command's exit code.
- `move_predictor` now routes cache/token/output-digest prompts to this helper.

## Recommendations

1. Promote resume state into a compact, durable session snapshot so `go on` loops do not repeatedly force the model to infer state from long transcripts.
2. Use Graphify selectively for stable architecture/research slices with at least dozens of files. Do not use it as the first source for tiny diffs or precise implementation tasks.
3. Add a production-path bias to Graphify or to the graph query wrapper before making it automatic, so `src/...` implementation files beat `test_...` files unless tests are requested.
4. Expand cache eligibility for deterministic read-only microtools and small structured reports, but keep invalidation file-aware. Current miss data suggests eligibility and routing matter more than TTL tuning.
5. Add a Codex Rust regression test for MCP operation-cache hits returning a proper MCP call result shape, because the recent commit looks reasonable but currently relies on commit-level validation rather than a focused regression.

## Verification

- Focused predictor tests passed:
  - `python -m unittest tests.test_first_moves.PredictorTests.test_predict_changed_sources_ignore_generic_current_compare_stale_terms tests.test_first_moves.PredictorTests.test_predict_cache_token_prompt_pins_cache_core_before_tests tests.test_first_moves.PredictorTests.test_predict_changed_sources_do_not_trigger_on_broad_analysis_terms tests.test_first_moves.PredictorTests.test_predict_first_moves_cache_prompt_ignores_unrelated_dirty_cache_files`
  - `python -m unittest tests.test_first_moves.PredictorTests.test_predict_cache_token_prompt_pins_cache_core_before_tests tests.test_first_moves.PredictorTests.test_predict_first_moves_cache_prompt_ignores_unrelated_dirty_cache_files`
- Focused Codex wrapper output-distillation tests passed:
  - `python -m pytest src/mcp/test_codex_cli_wrapper.py -q -k "output_distillation or runtime_and_output_sidecars or chain_packets_for_commit_prompt"`
- Command-digest microtool tests passed:
  - `python -m unittest tests.test_run_with_digest`
