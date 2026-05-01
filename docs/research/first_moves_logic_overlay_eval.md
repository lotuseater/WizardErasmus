# first_moves Logic Overlay Evaluation

Generated: 2026-05-01

## Result

The SWI-Prolog/ProbLog layer is now implemented as an adaptive signal, not
only as offline regeneration. The cheap default remains cached/direct
prediction; direct MCP callers now get conservative `auto` logic by default,
while lower-level Python callers can choose cached overlay, bounded live
reasoning, a relaxed explicit-tool mode, or `auto`.

The predictor fails open when facts are missing, stale, malformed, or when
live reasoning times out. `move_predictor.predict(..., logic_mode="cached")`
uses the generated overlay; `logic_mode="live_bounded"` and
`logic_mode="auto"` may run bounded SWI-Prolog/ProbLog when the caller gives
enough timeout budget.

Recent direct-vs-predictor comparison work added `claude-cookbooks` as a
real-world routing case. The predictor now surfaces `managed_agents` and
`patterns/agents` for cookbook-style repos while staying conservative on
broad `core` prompts, which keeps the repo-structure layer useful without
letting it overreach. That regression is now covered in `tests/test_first_moves.py`
and the comparison harness shows 10/10 coverage for the cookbook case.

The MCP `first_moves_predict` wrapper defaults to `logic_mode="auto"` and
`use_logic_overlay=true`. Pass `logic_mode="off"` or `use_logic_overlay=false`
for a pure direct/corpus prediction. Use larger `logic_timeout_ms` values when
you deliberately want live SWI-Prolog/ProbLog comparison instead of cached
overlay only:

`auto` now treats explicit reasoner prompts (`prolog`, `problog`, `swi`,
`solver`, `reasoner`) differently from generic architecture prompts. Generic
prompts still skip live reasoning once enough direct reads are already known,
but explicit reasoner prompts may spend the bounded live budget even after
baseline files were selected, unless cached overlay already supplies a usable
candidate or repo telemetry suppresses live prefetches. Prompts that name
`problog`, `probability`, or `probabilistic` reserve a second-stage budget so
the default `1500ms` auto path can try ProbLog instead of always spending the
entire live budget on SWI-Prolog first. The live candidate collector also uses
a bounded direct source scan instead of the dirty-aware repo fingerprint path,
so this live branch spends its timeout on the reasoners rather than on cache
freshness checks. In direct tests on Wizard_Erasmus, this changed explicit
ProbLog prompts from `problog=skipped_budget`/flaky timeout to repeated
`problog=ok` runs at the public `first_moves_predict` wrapper. When `auto`
raises that internal budget, the `first_moves_predict` notes now include
`effective_timeout_ms=...` so hook/evaluator logs show the actual live budget
that was used. The evaluator treats that as budget telemetry, not as a timeout;
only `timeout_partial`, `timeout_empty`, `swi=timeout`, or `problog=timeout`
increment timeout counters. Historical replay also caps likely live-auto
attempts after `--historical-auto-live-limit` (defaulting to
`--historical-live-limit`) and reports `Auto live cap skips`, so large real
prompt samples stay bounded without hiding the cap. Pass
`--historical-auto-live-limit -1` for deliberate broader auto-live experiments.

```json
{
  "project_root": "C:\\path\\to\\repo",
  "prompt": "study the Prolog bridge",
  "logic_mode": "auto",
  "logic_timeout_ms": 5000,
  "topic_shards": "prefer",
  "logic_overlay_path": "C:\\path\\to\\first_moves_logic_overlay.json",
  "logic_overlay_min_score": 0.85,
  "logic_overlay_max_additions": 1
}
```

The governed Codex bridge now exposes the same first-moves tool family through
`wizard_erasmus.exe --list-tools --tool-profile codex`:
`first_moves_predict`, `first_moves_logic_advice`, and `first_moves_stats`.
The C++ proxy schema includes the Python wrapper knobs for logic mode,
timeouts, topic shards, overlay score threshold, and max additions.

The standalone predictor CLI exposes the same controls:

```powershell
python src\mcp\move_predictor.py --project-root C:\path\to\repo --message "study the Prolog bridge" --logic-overlay-path C:\path\to\first_moves_logic_overlay.json --logic-mode auto --logic-timeout-ms 5000
```

`first_moves_stats` reports default overlay freshness fields as well:
`logic_overlay_exists`, `logic_overlay_age_seconds`,
`logic_overlay_projects_written`, `logic_overlay_fresh_projects_added`,
`logic_overlay_project_present`, `logic_overlay_project_path_priors`,
`logic_overlay_project_fingerprint_matches`,
`logic_overlay_project_head_fingerprint_matches`, `logic_overlay_refresh_due`, and
`logic_overlay_refresh_reason`.
Pass `logic_overlay_path` to inspect a non-default overlay file.
Opt-in prediction skips a project overlay when its stored fingerprint no
longer matches the current repo and adds a `logic overlay skipped` note.
The overlay now stores both a dirty-aware repo fingerprint and a stable
git-HEAD fingerprint. A dirty-aware mismatch wins, even when HEAD is
unchanged, because a working tree refactor can invalidate cached path advice
before commit. The HEAD fingerprint is only a fallback when dirty-aware
fingerprinting is absent or unavailable, and `first_moves_stats` exposes both
matches separately.
When the read cap is already full, a high-confidence opt-in overlay candidate
may replace a lower-confidence non-baseline read; baseline project files are
not displaced.
Stats also include cached/live logic-advice telemetry:
`logic_advice_calls`, `logic_advice_candidates`,
`logic_advice_accepted_candidates`, `logic_advice_timeouts`,
`logic_advice_avg_elapsed_ms`, `logic_advice_last_mode`,
`logic_advice_last_status`, and `logic_advice_last_at`. The path-level
prefetch log also records logic provenance, so `first_moves_stats` can report
whether logic-sourced prefetches were later read:
`logic_prefetch_observed`, `logic_prefetch_hits`,
`logic_prefetch_hit_rate`, `logic_prefetch_by_source`,
`live_logic_prefetch_observed`,
`live_logic_prefetch_hits`, and `live_logic_prefetch_hit_rate`.
The source map separates `cached_overlay`, `live_swi`, `live_problog`, and
combined live sources, so hook telemetry can now answer which reasoner source
actually produced later reads.

The per-repo `.first_moves.db` local-history signal now uses the same
freshness idea. `first_moves_stats` reports
`local_history_fingerprint_matches`; when the stored fingerprint no longer
matches the current repo, `recent_path_frequencies()` drops zero-hit local
history and keeps only hit-confirmed paths with an extra penalty. This makes
major refactors recover on the next prediction instead of letting stale
prefetch guesses crowd out direct repo analysis. `first_moves_predict` also
adds a note when this stale local-history path is active, so the behavior is
visible in the returned bundle.

Corpus freshness is split into two clocks. `corpus_age_seconds` is the age of
the generated corpus content, while `corpus_manifest_age_seconds` and
`corpus_refresh_due` follow the refresh gate used by `session_start_hook.py`.
The default gate is six hours, but it can now be tightened with
`WIZARD_FIRST_MOVES_REFRESH_AGE_SECONDS` for faster-moving repos. This matters
because the hook may touch the manifest after checking that transcript sources
have not changed; in that case the generated corpus can be old but not due for
rebuild.

The session-start refresh path also has a `data/first_moves_refresh.lock`
guard and writes `data/first_moves_refresh_status.json`. That prevents
overlapping rebuilds when several sessions start after the refresh window, and
lets `first_moves_stats` surface `corpus_refresh_status`,
`corpus_refresh_stage`, and `corpus_refresh_returncode` after background
completion or failure. The detached child script is generated by a helper and
compile-tested so syntax errors are caught before session-start runtime.

Logic overlay refresh is now checked separately from the transcript corpus
gate. On SessionStart, if the current project is missing from
`data/first_moves_logic_overlay.json` or its repo fingerprint no longer
matches, the hook starts a detached overlay rebuild for that project under
`data/first_moves_logic_overlay_refresh.lock`. The background overlay builder
uses relaxed offline reasoner budgets, and the refresh child now reads timeout
overrides from `WIZARD_FIRST_MOVES_LOGIC_REFRESH_TIMEOUT_SECONDS`,
`WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS`, and
`WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS`. This keeps
Prolog/ProbLog cache facts aligned with fast-moving repos without forcing a
full transcript corpus rebuild.
`first_moves_stats` surfaces that background run via
`logic_overlay_refresh_status`, `logic_overlay_refresh_stage`,
`logic_overlay_refresh_returncode`,
`logic_overlay_refresh_status_reason`, and
`logic_overlay_refresh_status_project_root`.

The corpus miner now keeps `data/first_moves_corpus_cache.jsonl`, keyed by
source path, source mtime, source size, and source agent. Cache rows are
written progressively while transcripts are processed, so a killed long first
run still leaves reusable work. In the first live run after adding the cache,
the 5-minute bounded process was killed after writing 10,900 cached transcript
records; the next run reused 10,888 cache hits and completed in 23 seconds.
The manifest and `first_moves_stats` expose `corpus_extract_cache_hits` and
`corpus_extract_cache_misses`, plus `corpus_extract_cache_hit_rate`. Changed
transcripts are invalidated by mtime/size and reparsed. With a warm extraction
cache, the live miner completed in about 18 seconds under a 120-second bound.
The extraction cache and cooccurrence map are ignored local artifacts because
they are regenerated from local transcripts and contain absolute local paths.

The miner now also writes ignored shard files under `data/first_moves/`: a
small global index, one project shard per observed project, and topical shards
for coarse topics such as logic, hooks, tests, cache, security, and GUI. The
live predictor prefers the current project shard for top reads/cooccurrence
and falls back to the legacy monolithic files when shards are absent. On the
current machine the warm rebuild produced 49 project shards and 6 topic shards
in about 8 seconds.

A disabled-by-default live logic advisor is exposed as
`first_moves_logic_advice` and can be enabled in the hook with
`WIZARD_FIRST_MOVES_LIVE_LOGIC=1`, `cached`, `live_bounded`, or `auto`.
The hook path stays conservative: bounded timeout, fail-open behavior, and at
most one accepted candidate inserted into the prefetch window. In `auto` mode,
repo-local telemetry now suppresses live SWI-Prolog/ProbLog after at least five
live logic prefetches in the recent lookback window with a live hit rate below
0.05. Explicit `live_bounded` and `live_relaxed` still bypass that gate for
comparison runs. The default lookback is 14 days, so old experiments decay out
without deleting telemetry. The gate can be disabled with
`WIZARD_FIRST_MOVES_AUTO_LIVE_TELEMETRY_GATE=0`, and its thresholds can be tuned
with `WIZARD_FIRST_MOVES_AUTO_LIVE_MIN_OBS`,
`WIZARD_FIRST_MOVES_AUTO_LIVE_MIN_HIT_RATE`, and
`WIZARD_FIRST_MOVES_AUTO_LIVE_LOOKBACK_DAYS`. The explicit MCP tool can use
more relaxed timeouts for measured comparison runs.

## Bounded Real-Corpus Sample

Command shape:

```powershell
python scripts\build_first_moves_logic_overlay.py --max-projects 10 --max-candidates 32 --out $env:TEMP\first_moves_logic_overlay_sample.json
python scripts\ab_test_first_moves.py --replay
python scripts\ab_test_first_moves.py --replay-logic --logic-overlay $env:TEMP\first_moves_logic_overlay_sample.json
python scripts\ab_test_first_moves.py --replay-logic-sweep --logic-overlay $env:TEMP\first_moves_logic_overlay_sample.json
```

For refactored repos, the builder can also include fresh filesystem facts:

```powershell
python scripts\build_first_moves_logic_overlay.py --project-root C:\path\to\repo --out $env:TEMP\first_moves_logic_overlay_sample.json --swi-timeout-seconds 30 --problog-timeout-seconds 15
```
If those timeout flags are omitted, the direct builder now also honors
`WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS` and
`WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS` as defaults, so the
hook refresh path and manual regeneration path stay aligned.

Builder sample:

| Metric | Value |
|---|---:|
| projects_seen | 40 |
| projects_written | 40 |
| fresh_projects_added with five comparison repos | 5 |
| SWI available | true |
| SWI timeouts/errors | 0 / 0 |
| ProbLog available | true |
| ProbLog timeouts/errors | 0 / 0 |

Latest local full-overlay regeneration for the current Wizard and
`Serial_to_Google_Doc_topdown` dirty states wrote 44 project entries and
freshened both target projects. It still recorded one SWI timeout in an
unrelated historical `Cognos\build` entry, with zero ProbLog timeouts/errors;
target-project freshness checks reported no refresh due afterward.
After `Serial_to_Google_Doc_topdown` advanced again, the refreshed builder
wrote 40 project entries with zero SWI/ProbLog timeouts or errors. Serial's
overlay now matches both dirty-aware and HEAD fingerprints, reports no refresh
due, and the Serial direct comparison is 13/13 in every lane; cached and auto
logic both add one fresh overlay candidate instead of reporting stale
fingerprints.

Replay at the recall-biased `--logic-overlay-min-score 0.65` setting:

| Mode | Predicted reads | Hits | Precision | Recall |
|---|---:|---:|---:|---:|
| baseline | 7392 | 363 | 0.0491 | 0.1303 |
| logic overlay enabled, prompt-filtered | 7874 | 375 | 0.0476 | 0.1346 |

Overlay-only contribution:

| Metric | Value |
|---|---:|
| overlay reads added | 519 |
| overlay reads that hit observed first-10 reads | 13 |
| overlay-only hit rate | 0.0250 |

Threshold sweep with `--logic-overlay-max-additions 1`:

The archived run is in `docs/research/first_moves_logic_overlay_sweep.md`.

| Min score | Overlay reads | Overlay hits | Overlay-only hit rate | Overall precision | Overall recall |
|---:|---:|---:|---:|---:|---:|
| 0.65 | 519 | 13 | 0.0250 | 0.0476 | 0.1346 |
| 0.75 | 398 | 8 | 0.0201 | 0.0477 | 0.1329 |
| 0.85 | 0 | 0 | 0.0000 | 0.0491 | 0.1303 |
| 0.95 | 0 | 0 | 0.0000 | 0.0491 | 0.1303 |

## Current Comparison

Latest direct comparison command:

```powershell
python scripts\build_first_moves_logic_overlay.py --out data\first_moves_logic_overlay.json --project-root C:\Users\Oleh\Documents\GitHub\Serial_to_Google_Doc_topdown --project-root C:\Users\Oleh\Documents\GitHub\mempalace --project-root C:\Users\Oleh\Documents\GitHub\open_ai\openai-agents-python --project-root C:\Users\Oleh\Documents\GitHub\Cognos --project-root C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus --swi-timeout-seconds 30 --problog-timeout-seconds 15
python scripts\evaluate_first_moves_quality.py --write-docs --compare-modes --use-logic-overlay --logic-mode cached --topic-shards prefer --summary-out docs\research\first_moves_compare_external_summary.json
python scripts\evaluate_first_moves_quality.py --historical-only --historical-sample 20 --historical-live-limit 8 --logic-overlay data\first_moves_logic_overlay.json --write-docs --historical-out docs\research\first_moves_compare_historical_modes.md --historical-auto-uncapped-out docs\research\first_moves_compare_historical_auto_uncapped.md --historical-auto-uncapped-summary-out docs\research\first_moves_compare_historical_auto_uncapped_summary.json
python scripts\evaluate_first_moves_quality.py --historical-only --historical-sample 20 --historical-lanes auto --logic-overlay data\first_moves_logic_overlay.json
```

Direct-analysis comparison over the five real repos is currently 300/300
expected reads across the five lanes: baseline, topic-prefer, cached overlay,
live-bounded, and auto. The latest summary has zero misses and zero
`logic overlay skipped` stale-cache notes after regenerating the default
overlay with the current `Serial_to_Google_Doc_topdown` repo state. Cached
overlay now contributes in the direct comparison instead of staying inert:
two cached-overlay rows and two auto rows add one prompt-filtered logic
candidate without introducing misses. The overlay builder was recalibrated so
joint SWI-Prolog + high ProbLog candidates clear the default
`logic_overlay_min_score=0.85`, while SWI-only or ProbLog-only candidates still
remain below the production threshold unless the prompt and historical
frequency also support them. The
generated files are:
`docs/research/first_moves_compare_external_direct.md`,
`docs/research/first_moves_compare_external_predictor.md`,
`docs/research/first_moves_compare_external_summary.json`, and
`docs/research/first_moves_compare_historical_modes.md`. A separate broader
auto-live replay with the cap disabled is now produced by the same historical
evaluator invocation and written to
`docs/research/first_moves_compare_historical_auto_uncapped.md` and
`docs/research/first_moves_compare_historical_auto_uncapped_summary.json`. The
uncapped replay now runs only the `auto` lane, because the other historical
lanes are unchanged and already present in the capped report. For narrower
live experiments, `--historical-lanes` accepts a comma-separated subset of
`baseline`, `topic_prefer`, `cached_overlay`, `live_bounded`, and `auto`.
The `all` sentinel is accepted only by itself, so mixed values like `all,auto`
are rejected instead of silently discarding a typo or mixed intent.
Filtered reports include a scope note before the historical table so narrow
replays are not mistaken for full five-lane comparisons.
Markdown reports now include a compact `Run config:` line before the historical
table for the same reason. Historical reports also include a `Logic Source
Quality` table when Prolog/ProbLog produced read candidates, so a replay can
distinguish "live logic ran" from "logic-sourced reads actually matched later
observed reads."
`--summary-out` keeps the old direct-only list shape for direct runs, and
writes a `historical_sample` object when the evaluator is run in
`--historical-only` mode. Historical JSON summaries include
`historical_lanes` and `historical_config`, including corpus path, sample
limit, live limits, effective auto-live limit, logic overlay path, timeout, and
overlay scoring knobs. Historical rows include logic-sourced predicted-read
counts and precision fields, and the summary also carries a
`historical_logic_quality` aggregate for the same metrics. Filtered summaries
also include `historical_scope`, and uncapped auto-live summaries include
`historical_scope`, `historical_lanes`, `historical_config`, and
`auto_live_delta`.
`auto_live_delta.capped_baseline_source` records whether the capped baseline
came from the primary historical replay or from a separate capped `auto` replay.

The dirty-source freshness signal is now gated more narrowly than the current
source-structure scan. Whole-repo study prompts that mention broad domain words
such as `analysis`, `cache`, or `freshness` keep the architecture-first read
set; dirty files are promoted for explicit current/refactor/direct/stale/change
prompts or for implementation/fix/test prompts with path-token matches. This
keeps refactored Serial facade prompts responsive while preventing unrelated
dirty cache or wrapper files from crowding out `build_c_core.py`,
`core/pipeline_runner.cpp`, `first_moves_hook.py`,
`first_moves_hit_tracker_hook.py`, or `codex_preflight.py` in direct-analysis
comparison runs.

Historical replay remains the limiting evidence for broad live Prolog/ProbLog:

| Lane | Sessions | Precision | Recall | Avg elapsed ms | Logic adds | Logic hits | Live runs | Relaxed budgets | Avg effective timeout ms | Auto live cap skips | Timeouts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 20 | 0.1517 | 0.3385 | 1062.4 | 0 | 0 | 0 | 0 | 0.0 | 0 | 0 |
| topic_prefer | 20 | 0.1517 | 0.3385 | 962.1 | 0 | 0 | 0 | 0 | 0.0 | 0 | 0 |
| cached_overlay | 20 | 0.1517 | 0.3385 | 1511.4 | 0 | 0 | 0 | 0 | 0.0 | 0 | 0 |
| live_bounded | 8 | 0.1013 | 0.3077 | 3258.0 | 2 | 0 | 8 | 0 | 0.0 | 0 | 0 |
| auto | 20 | 0.1517 | 0.3385 | 1411.3 | 0 | 0 | 0 | 0 | 0.0 | 12 | 0 |

The deliberate broader replay used the same 20 mined prompts with
`--historical-auto-live-limit -1`. That uncapped auto-live path ran live logic
4 times, added 1 read, and produced 0 observed read hits:

| Lane | Sessions | Precision | Recall | Avg elapsed ms | Logic adds | Logic hits | Live runs | Auto live cap skips | Timeouts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| auto, capped | 20 | 0.1517 | 0.3385 | 1411.3 | 0 | 0 | 0 | 12 | 0 |
| auto, uncapped | 20 | 0.1507 | 0.3385 | 1733.7 | 1 | 0 | 4 | 0 | 0 |

This is the strongest current evidence against broad hook-side live Prolog or
ProbLog by default: the uncapped path was stable and did not timeout, but it
added one more predicted read and slightly lowered precision without
increasing recall. The logic-quality table now shows that the live-bounded lane
produced 2 logic-sourced reads with 0 hits, and uncapped `auto` produced 1
logic-sourced read with 0 hits. Runtime moved with cache/process state between
the capped and uncapped passes, so the evaluator now writes an
`auto_live_delta` object and an `Auto-Live Cap Delta` report section to make the
quality/cost comparison explicit. Live reasoners add subprocess variance that
hook paths should avoid until logic-sourced reads start producing hits.
It remains useful for explicit reasoner/probability prompts and for offline
overlay regeneration where the extra time is intentional.

## Engineering Decision

SWI-Prolog and ProbLog are useful for cache-regeneration experiments, cached
overlay generation, explicit comparison tools, and narrowly scoped live lanes.
They should not be globally enabled in prompt hooks until multi-repo evaluation
shows that their top-5/top-10 read quality justifies the latency for specific
prompt families.

The higher-value production improvement is current repo analysis: baseline
files, current source structure, and root-doc file mentions. In the direct
comparison harness after adding README/AGENTS file-mention routing:

| Repo | Coverage |
|---|---:|
| Serial_to_Google_Doc_topdown | 13/13 |
| mempalace | 12/12 |
| openai-agents-python | 11/11 |
| Cognos | 13/13 |
| Wizard_Erasmus | 11/11 |

For the original refactored `Serial_to_Google_Doc_topdown` case, the
predictor now surfaces current architecture files such as `folder_to_doc.py`,
`analysis_engine.py`, `c_core_runtime.py`, `build_c_core.py`,
`report_sections.py`, `core/analysis_runner.cpp`,
`core/pipeline_runner.cpp`, and `tests/cpp/test_analysis_ranking.cpp`.
The source scan, overlay builder, and fingerprint pathspecs now all treat
`c_core` as a source root, so recent C++ migrations there are part of direct
analysis and cache freshness checks.
Runtime path validation resolves accepted candidates through the filesystem,
so cached overlay paths stored in normalized Windows form are returned with
canonical casing in MCP output.

The implemented timeout strategy is:

- SWI/ProbLog overlay regeneration runs in
  `scripts/build_first_moves_logic_overlay.py` with relaxed/background
  subprocess timeouts. The CLI exposes `--swi-timeout-seconds` and
  `--problog-timeout-seconds` so offline regeneration can trade time for
  fewer partial projects. The current detached refresh uses a 30-second SWI
  budget because one real overlay regeneration timed out at 10 seconds but
  completed cleanly at 30 seconds for the target project. A broad multi-project
  overlay can still leave an unrelated project partial without making fresh
  target-project cache facts stale.
- The overlay builder canonicalizes candidates relative to each project before
  scoring, so a historical `src/foo.cpp` path and a fresh absolute
  `C:\repo\src\foo.cpp` scan hit merge into one prior. It also derives logic
  tags from project-relative paths, avoiding low-signal drive/user-directory
  tags in SWI/ProbLog facts. A regression test now builds a synthetic overlay
  with the builder and feeds that generated JSON through cached
  `move_predictor.predict(...)`. The `fresh_projects_added` stat is counted
  after canonical dedupe, so duplicate path spellings do not inflate refresh
  telemetry.
- Cached prediction reads only generated JSON overlay facts.
- Live prediction can run bounded SWI-Prolog/ProbLog when `logic_mode` is
  `live_bounded`, `live_relaxed`, or `auto`. The MCP wrapper, CLI, evaluator,
  and direct predictor default to a 1500 ms soft budget for live/auto logic;
  explicit ProbLog/probability prompts may internally raise that auto budget to
  reserve a usable ProbLog lane, and the prediction notes report the effective
  timeout when it differs. Callers can still pass larger `logic_timeout_ms`
  values for measured comparisons or narrower live experiments.
- Git repo fingerprints now use a 2-second budget for HEAD and dirty-file
  checks, and the in-process predictor fingerprint cache defaults to 5 seconds
  (`WIZARD_FIRST_MOVES_FINGERPRINT_TTL_SECONDS`). This
  keeps long-lived MCP server sessions fresher while avoiding false overlay
  staleness from sub-second git timeout variance.
- The fingerprint quick-state now watches a bounded set of directories under
  source roots, not only top-level scan folders. This makes add/delete/rename
  changes under paths like `c_core/src` invalidate immediately instead of
  waiting for the TTL.
- Root-doc file mention routing builds one bounded basename index per
  prediction instead of rescanning current source files for every bare filename
  mention. This preserves the refactor-recovery signal while avoiding dozens of
  repeated git/file-list scans on architecture-heavy READMEs.
- Root-doc file mention routing also rejects partial URL/domain captures and
  Unix placeholder paths before filesystem probes. This avoids slow Windows
  `Path.is_file()` checks on strings like `//github.c` or `/path/to/example.js`
  while still resolving real repo files named in README/AGENTS/CLAUDE.
- `live_bounded` prioritizes SWI-Prolog and skips ProbLog when the remaining
  budget is too small; `live_relaxed` can spend more time and run both.
- The hook budget is small and fail-open; explicit MCP/evaluation calls can
  use larger `logic_timeout_ms` values.
- `--project-root` adds fresh bounded filesystem candidates for repos that
  changed faster than the mined corpus.
- Live and cached consumption are prompt-sensitive: generated path tags or
  path text must overlap the user prompt before a candidate can be added.
- The opt-in default is conservative: `logic_overlay_min_score=0.85`.
  Lower thresholds can be used in replay experiments when recall is valued
  more than precision.

## Current Multi-Lane Result

`scripts/evaluate_first_moves_quality.py --compare-modes --write-docs --summary-out docs/research/first_moves_compare_external_summary.json --fail-under 1.0`
currently shows complete expected-read coverage on all manifest-backed
direct-analysis repo cases in every lane. The manifest lives at
`docs/research/first_moves_external_cases.json`, so future external probes can
adjust expected and avoided first reads without editing the evaluator. The
quality gate now fails on sub-threshold coverage and, by default when
`--fail-under` is used, on any avoided first read.

| Repo | Coverage in all compare lanes | Avoid hits |
|---|---:|---:|
| Serial_to_Google_Doc_topdown | 13/13 | 0 |
| mempalace | 12/12 | 0 |
| openai-agents-python | 11/11 | 0 |
| claude-code | 12/12 | 0 |
| claude-cookbooks | 10/10 | 0 |
| Cognos | 13/13 | 0 |
| Wizard_Erasmus | 11/11 | 0 |

The fresh-structure diagnostic lane was also exercised with
`--fresh-structure-only` against the same manifest. It disables the historical
index, topic shards, local history, and logic, while keeping bounded current
filesystem analysis. That lane also reached full coverage with zero avoid hits
for all seven repos:

| Repo | Fresh-structure coverage |
|---|---:|
| Serial_to_Google_Doc_topdown | 13/13 |
| mempalace | 12/12 |
| openai-agents-python | 11/11 |
| claude-code | 12/12 |
| claude-cookbooks | 10/10 |
| Cognos | 13/13 |
| Wizard_Erasmus | 11/11 |

The direct external summary now records `logic_predicted_reads`,
`live_logic_predicted_reads`, `logic_additions`, `logic_hits`,
`live_logic_runs`, and `timeouts`. In the latest direct compare, live bounded
logic ran for every repo; openai-agents-python and Cognos reported bounded
timeouts, and the few logic-sourced extra reads did not hit direct expected
reads. That keeps broad live Prolog/ProbLog as an explicit tradeoff rather than
a default hook behavior: it is measurable and useful as a sparse gap-filler, but
the current direct cases do not show enough benefit to spend live solver budget
on every prompt.

The cheap historical sample is in
`docs/research/first_moves_compare_historical_modes.md`. With 20 mined prompts,
expensive live lanes capped, and likely auto-live attempts capped after 8:

| Lane | Sessions | Precision | Recall | Avg elapsed ms | Logic adds | Logic hits | Relaxed budgets | Auto live cap skips |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 20 | 0.1517 | 0.3385 | 1062.4 | 0 | 0 | 0 | 0 |
| topic_prefer | 20 | 0.1517 | 0.3385 | 962.1 | 0 | 0 | 0 | 0 |
| cached_overlay | 20 | 0.1517 | 0.3385 | 1511.4 | 0 | 0 | 0 | 0 |
| live_bounded | 8 | 0.1013 | 0.3077 | 3258.0 | 2 | 0 | 0 | 0 |
| auto | 20 | 0.1517 | 0.3385 | 1411.3 | 0 | 0 | 0 | 12 |

The broader uncapped auto-live sample is in
`docs/research/first_moves_compare_historical_auto_uncapped.md`. It found that
only 4 of the likely auto-live prompts actually ran live logic after the
predictor's internal quality gates, added 1 extra read, and got 0 observed
hits. The generated uncapped report now includes an `Auto-Live Cap Delta`
section, and the JSON summary includes the same comparison as `auto_live_delta`,
including logic-predicted and live-logic-predicted read counts.
The uncapped artifact intentionally contains only the `auto` lane plus the
delta table to avoid repeating baseline/topic/cached/live-bounded work. If the
primary historical replay was filtered to lanes that exclude `auto`, the
evaluator computes a capped `auto` baseline separately for the delta and marks
that scope in both Markdown and JSON.
The cap-skip counter should therefore be read as conservative budget telemetry,
not as exact skipped live executions.

Interpretation: broad live Prolog/ProbLog is now implemented and testable, but
this sample does not justify enabling it broadly in hooks. The `auto` path now
keeps live logic as a sparse gap-filler; the new runtime stats will show
whether logic-sourced prefetches get confirmed by later real reads before any
broader hook rollout.

The external compare harness is currently clean across the full targeted set:
all measured lanes are at 10/10, 11/11, 12/12, or 13/13 as appropriate after
the backend-contract, example-surface, live temp-path routing, manifest, avoid
list, and quality-gate fixes.
