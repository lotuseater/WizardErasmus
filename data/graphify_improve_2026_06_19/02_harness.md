# 02 — Existing Harness & Prior Results

**Slice U2 output** | Date: 2026-06-19 | Worker: Sonnet 4.6

---

## 1. What the harness measures

`src/mcp/hooks/graphify_scout_compare.py` (228 lines) is an A/B harness that spawns
`claude -p --output-format stream-json` **twice** per prompt — once with the
graphify scout hook live (env default) and once with `WIZARD_GRAPHIFY_SCOUT=0` (hook
disabled). It compares:

- **cost_usd** — total API cost of the session
- **num_turns** — conversation round-trips
- **tool_uses** — observed tool_use blocks
- **input_tokens / output_tokens** — per-session token counts
- **cache_read / cache_creation** — prompt-cache activity
- **wall_seconds** — wall-clock time

It does **not** measure whether the scout's predicted `CANDIDATE_PATHS` actually
contained the files the agent needed. There is no precision@k, recall@k, MRR, or
hit@k metric in any of the three run files.

### Test suite

12 prompt×repo pairs across two repos:
- **Wizard_Erasmus** (6 prompts): `wizard_narrow_file`, `wizard_broad_discovery`,
  `wizard_exploration_tour`, `wizard_entry_point`, `wizard_how_does`,
  `wizard_bare_symbol_canary`
- **Serial_to_Google_Doc_topdown** (6 prompts): same archetypes
  (`serial_narrow_file`, `serial_broad_discovery`, `serial_exploration_tour`,
  `serial_entry_point`, `serial_how_does`, `serial_bare_symbol_canary`)

The `graphify_compare_*.json` files are single-pair runs from the original manual
comparison tool (one prompt, one repo at a time). They predate the batch harness and
confirm the same pattern on early prompts.

---

## 2. The three phases

### Phase: baseline (graphify_bench_baseline.json)

Hook version: original ranker (alphanumeric term match + path + content scan, no IDF).

| condition | avg cost/session | avg turns | avg tool_uses | avg output_tokens | avg cache_read |
|-----------|-----------------|-----------|---------------|-------------------|----------------|
| without   | $0.3843         | 5.67      | 4.50          | 1785              | 161,252        |
| with      | $0.4028         | 5.58      | 4.42          | 2001              | 214,500        |
| delta     | **+$0.0185**    | -0.08     | -0.08         | +216              | +53,248        |

- Cost wins for the "with" condition: **5 of 12** prompts.
- Average effect: the hook **increased cost by +$0.019/session** (hook overhead
  outweighed any navigation gains at the macro average).
- Best cases: `serial_narrow_file` (-$0.152, -3 turns), `serial_entry_point`
  (-$0.086, -3 turns), `wizard_narrow_file` (-$0.119).
- Worst case: `serial_how_does` (+$0.536, +8 turns) — gate appears to have forced
  a wasteful search loop on a complex "how does X work" prompt.

### Phase: after (graphify_bench_after.json)

Hook version: intermediate ranker improvement (exact change unknown from file; same
12 prompts run after a code change).

| condition | avg cost/session | avg turns | avg tool_uses | avg output_tokens | avg cache_read |
|-----------|-----------------|-----------|---------------|-------------------|----------------|
| without   | $0.4993         | 7.33      | 6.17          | 2475              | 267,965        |
| with      | $0.4573         | 6.75      | 5.58          | 2286              | 254,741        |
| delta     | **-$0.0420**    | -0.58     | -0.58         | -189              | -13,224        |

- Cost wins: **7 of 12**.
- Average effect flipped: the hook now **saves $0.042/session** on average.
- Best gains: `serial_exploration_tour` (-$0.310, -5 turns),
  `wizard_bare_symbol_canary` (-$0.261), `wizard_how_does` (-$0.112, -3 turns).
- Worst case: `serial_how_does` still problematic (+$0.232, -1 turn).

### Phase: after_idf (graphify_bench_after_idf.json)

Hook version: IDF weighting added on top of the "after" ranker.

| condition | avg cost/session | avg turns | avg tool_uses | avg output_tokens | avg cache_read |
|-----------|-----------------|-----------|---------------|-------------------|----------------|
| without   | $0.4860         | 7.25      | 6.08          | 2352              | 269,778        |
| with      | $0.4255         | 6.00      | 4.92          | 2065              | 223,314        |
| delta     | **-$0.0605**    | -1.25     | -1.17         | -287              | -46,464        |

- Cost wins: **7 of 12** (same count as "after" but deeper absolute savings).
- Average effect: hook saves **$0.060/session**, ~1.25 turns, ~1.17 tool calls.
- IDF improvement vs "after": cost saving grew from -$0.042 to -$0.060 (+43%);
  turn reduction grew from -0.58 to -1.25.
- Best gains (after_idf): `wizard_how_does` (-$0.214, -3 turns),
  `wizard_exploration_tour` (-$0.139, -7 turns!), `wizard_narrow_file` (-$0.205, -4
  turns), `serial_bare_symbol_canary` (-$0.231, -3 turns).
- Remaining regressions: `wizard_bare_symbol_canary` (+$0.164, +3 turns),
  `serial_broad_discovery` (+$0.058, +3 turns), `serial_exploration_tour` (+$0.063),
  `serial_how_does` (+$0.051).

---

## 3. Trend across phases

| phase     | avg cost delta | cost-saving wins | avg turn delta |
|-----------|---------------|-----------------|----------------|
| baseline  | +$0.019       | 5/12            | -0.08          |
| after     | -$0.042       | 7/12            | -0.58          |
| after_idf | -$0.060       | 7/12            | -1.25          |

The trajectory is monotonically improving. IDF weighting on top of the intermediate
ranker added ~$0.018 in additional per-session savings and roughly doubled the turn
reduction. The hook went from net harmful (baseline) to net helpful (after_idf).

---

## 4. The gap: no precision@k against ground truth

**None of the three run files contains a prediction-quality metric.** The harness
measures observable session-level proxy metrics (cost, turns, tool_uses), not whether
the scout's `CANDIDATE_PATHS` list actually contained the files the agent needed.

Concretely absent:

- **precision@k** = |predicted ∩ needed| / |predicted|
- **recall@k** = |predicted ∩ needed| / |needed|
- **MRR** = 1 / rank of first needed file
- **hit@k** = any needed file in predicted top-k
- **Ground-truth corpus** — no `{cwd, prompt, needed_files[]}` eval items exist

This means:
1. We cannot distinguish "hook helped because it predicted the right file" from "hook
   helped because the gate happened to be inert on that prompt" (the agent read a
   listed file first by coincidence).
2. We cannot identify which specific prompts/repo combinations cause the scout to emit
   wrong predictions that force an extra Read before the gate lifts.
3. The `serial_how_does` regression in all three phases (gate forces the agent into an
   expanded search loop) is visible in cost/turns but we cannot verify whether it is
   caused by a wrong prediction or by the gate policy itself.

**The missing piece for this improvement sprint:** a deterministic, cheap
precision@k harness that runs the ranking function directly (no `claude -p` spawn)
against a curated set of `{cwd, prompt, needed_files[]}` eval items recovered from the
emissions log joined to session transcripts (`~/.claude/projects/*/jsonl`).

---

## 5. Harness design notes (for U3/U4 workers)

- The compare script runs `claude -p` sequentially (one at a time) — 40 min per 12
  prompts. This is expensive ($5-7 per full 12-run batch) and non-deterministic across
  runs due to cache state and model temperature.
- The `--order without_first / with_first` flag exists but is not varied in the three
  batch files (baseline and after appear to use `without_first` by default; batch runner
  adds its own ordering).
- The `graphify_compare_*.json` individual files (9 files) were single manual runs on
  one prompt+repo each; they confirm the same narrative.
- The emissions log at `~/.claude/cache/graphify_scout/emissions.log` is the GOLD
  source for ground-truth recovery — each row contains `{ts, cwd, prompt_sha8, mode,
  n, paths}`. Joining this with session transcript tool calls gives the needed_files
  ground truth without spawning any new `claude -p` sessions.

---

*Generated by slice U2 | next: U3 = ground-truth corpus + precision eval harness*
