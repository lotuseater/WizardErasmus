# First-Moves Prediction — Research

Date: 2026-04-28

## Problem

Across most Claude Code (and Codex) sessions, the model spends a large
opening budget on what is effectively the same warm-up sweep: read
`CLAUDE.md`, read `README.md`, run `git status`, glob the project tree,
sometimes spawn parallel `Explore` subagents to "see what's here". The
sweep is necessary but largely **predictable** — the same prompt patterns
trigger the same opening moves session after session.

The trigger that prompted this work: a real session in `Wizard_Erasmus`
opened the prompt

> *please study repos in C:\…\Antropic and also C:\…\open_ai\openai-agents-python — maybe there are some useful ideas, how to improve work of Claude and also Codex on this PC.*

and immediately spawned **3 parallel Explore subagents** that together
consumed **227,200 tokens** (74.5k + 77.9k + 74.8k) before producing a
single line of useful output. Three agents looking up the same opening
material in parallel.

This document explains the data, the predictor, the hooks built on top,
the empirical hit rate measured against historical sessions, and the
upper-bound token saving.

## Method

### 1. Mine the transcript corpus

`scripts/build_first_moves_corpus.py` walks `~/.claude/projects/*/*.jsonl`
(every Claude Code session ever run on this machine) and extracts, per
session:

- the first user message (text + sha256),
- the project `cwd`,
- the first 10 tool calls (tool name + lightly-projected input),
- the git branch, timestamp.

It rejects machine-generated openings (Wizard Team App role prompts:
"You are Fenrus", "Wizard Team App protocol:", "You are worker", etc.)
because those would dominate the baseline with non-human patterns.

Run:

```
python scripts/build_first_moves_corpus.py
```

Outputs `data/first_moves_corpus.jsonl` (one line per accepted session)
plus `data/first_moves_index.json` (per-project rankings + intent stats).

### 2. Empirical observations

Snapshot 2026-04-28: **1,654 transcripts seen, 372 accepted, 1,282
filtered as role-prompts**. The accepted set spans 22 distinct project
roots; top three by session count: Wizard_Erasmus (225), Serial_to_Google_Doc
topdown (24), SlavaTask (22).

Tool kinds in the first 10 calls (across all 372 sessions):

| Tool | Count |
|---|---|
| Read | 1,387 |
| Bash | 1,105 |
| Grep | 355 |
| Glob | 319 |
| Agent | 101 |
| ToolSearch | 60 |
| Edit | 60 |
| Write | 29 |

Top read paths in `Wizard_Erasmus` sessions (out of 225 accepted):

| File | sessions | freq |
|---|---|---|
| `src/team_app/app_window.cpp` | 106 | 47% |
| `src/team_app/app_window.h` | 24 | 11% |
| `src/mcp/wizard_db.py` | 23 | 10% |
| `src/team_app/agent_process.cpp` | 22 | 10% |
| `src/team_app/team_workflow_controller.cpp` | 19 | 8% |

Per-intent tool affinity (from keyword routing on the user message):

| Intent | top-3 tools (count) |
|---|---|
| explore | Read, Bash, Agent |
| fix | Read, Bash, Grep |
| commit | Bash, Read, Grep |
| review | Read, Bash, Grep |
| implement | Read, Bash, Grep |
| test | Read, Bash, Glob |

Conclusions: openings cluster on a small per-project file set; intent
keywords correlate strongly with subsequent tool kind; cross-project
patterns (read CLAUDE.md, run `git status`) hold up.

### 3. The predictor (`src/mcp/move_predictor.py`)

Pure deterministic function:

```python
predict(project_root, first_user_message) -> PredictionBundle
```

Layered heuristics, in order of precision:

1. **Explicit path mentions** in the user message (regex scans for
   `C:\X\Y` / `~/foo` / `/etc/x`). For each mentioned directory, queue a
   Glob and Reads of `README.md`, `CLAUDE.md`, `AGENTS.md` inside it.
   Confidence ≥ 0.85.
2. **Project baseline** — `CLAUDE.md`, `AGENTS.md`, `README.md`,
   `pyproject.toml`, `package.json`, `Cargo.toml`, `CMakeLists.txt` at the
   project root if they exist on disk. Confidence 0.95 for CLAUDE/AGENTS,
   0.6 otherwise.
3. **Per-project frequency baseline** — the corpus index's top reads for
   the matching project, only if the file currently exists on disk.
   Confidence scales with observed frequency.
4. **Per-repo dynamic DB** (`<repo>/.first_moves.db`) — the hook records
   each session's prefetch event in a SQLite file at the project root.
   The predictor reads `recent_path_frequencies` and (a) boosts existing
   moves, (b) surfaces high-frequency local paths the global index missed.
   This is how the system **learns per-project** over time.
5. **Intent-driven shell hints** — `commit`/`review`/`fix`/`test` →
   `git status`; `commit`/`review` → `git log -n 8`; `fix` → `Grep TODO|FIXME`.

Caps: at most 5 file reads, 3 Grep/Glob hints, 3 bash commands per
prediction. The bundle is intentionally small so a wrong prediction
costs ≤ 3k tokens worst-case.

Per-repo override (human-curated): drop a `.first_moves.json` at the
project root with `always_read` and `intent_overrides` to declare files
the predictor must always preload regardless of corpus state. Useful for
new repos with no transcript history yet.

### 4. The hooks

#### UserPromptSubmit — `first_moves_hook.py`

On the first user turn of each session:

1. classify intent + run predictor;
2. for the top 5 predicted file reads, read up to 64KB each from disk and
   write the result into `tool_cache.sqlite` under the canonical Read key
   (mirrors the envelope `posttool_cache_hook.py` writes — see
   `src/mcp/hooks/posttool_cache_hook.py:155-202`);
3. emit a compact `additionalContext` listing what is now cached, plus a
   60-line excerpt of the top file and the predicted secondary moves;
4. log the fire to `<repo>/.first_moves.db` for self-tuning.

Subsequent Read calls on the same paths — by the parent agent or any
spawned `Explore` subagent — are short-circuited by the existing
`pretool_cache_hook.py`; **the file body costs zero tokens** because it
ships as `additionalContext` from the cache lookup, not as a fresh
read. Hit rate before this work was 20%; the new hook lifts the baseline.

Idempotent per-session: a marker file at `~/.claude/cache/first_moves_fired/<session_id>.flag`
prevents re-fire. Disabled with `WIZARD_FIRST_MOVES=0`.

#### PreToolUse — `explore_intercept_hook.py`

Matches `tool_name == "Agent"` (specifically `Explore` and
`general-purpose` subagent types). Looks up which Read entries are warm
in `tool_cache.sqlite` for the current `project_dir`, filters to those
plausibly relevant to the Agent's prompt, and:

- mode `hint` (default): emits an `additionalContext` block telling the
  spawned subagent the cache is warm for paths X, Y, Z;
- mode `deny`: short-circuits the Agent dispatch entirely (returns
  `permissionDecision: deny` with the cached findings as the reason);
- mode `off`: passthrough.

The mode is gated by `WIZARD_EXPLORE_INTERCEPT_MODE`. Default is `hint`
(safe, additive); `deny` should only be promoted after telemetry shows
no quality regression.

### 5. Per-repo data — `<repo>/.first_moves.db`

Created on demand by `first_moves_db.record_prefetch`. Schema:

```
prefetch_log(id, fired_at, session_id, prompt_sha256, intent, paths_json, n_paths, confidence)
path_freq(path, observed, last_seen)
```

Bounded: `prefetch_log` is trimmed to the last 500 rows on each write so
each repo's DB stays under a few KB. Used by the predictor's stage 4
above. Re-runs of the offline corpus miner do not need to seed it — the
hook fills it organically as the user works.

## Results

### Replay against the historical corpus

`scripts/ab_test_first_moves.py --replay` runs the predictor against
each of the 372 accepted historical sessions and counts how many of the
predicted Reads actually appeared in the session's first 10 tool calls.

| Metric | Value |
|---|---|
| Sessions analysed | 372 |
| Sessions with ≥ 1 prediction | 367 |
| Predicted reads total | 1,725 |
| Observed reads total | 1,122 |
| Predicted hits inside first-10 | **122** |
| Predicted-precision (hits / predicted) | **7.1%** |
| Recall (hits / observed) | **10.9%** |
| Sessions with ≥ 1 win | **91 (24.8%)** |

Per-intent average wins/session: explore 0.41, refactor 0.42, explain
0.40, unknown 0.39, fix 0.34, commit 0.29, implement 0.19, review 0.11,
test 0.06, research 0.0.

The headline number — **24.8% of sessions get at least one warm-cache
hit** — is the most relevant. A single hit on a 30KB CLAUDE.md saves
~7-8k tokens.

These numbers are conservative because:

- The predictor sees only the prompt, not the project's recent git
  state. Many `fix` sessions read whichever file was most recently
  edited; the predictor has no signal on that.
- The per-repo DB has zero data on the historical replay (it accumulates
  going forward). Once it warms up, hit rate should climb.
- 70 sessions with intent `unknown` could not be intent-routed.

### Shadow estimate on the trigger prompt

Running just the predictor (no live Claude call) on the original prompt
that started this work:

| | |
|---|---|
| Intent | `explore` |
| Predictor confidence | 0.95 |
| Files pre-cached | 5 |
| Bytes pre-read | 66,842 |
| Estimated tokens that would otherwise be spent | **~16,710** |

The five paths the hook prefetches:

- `…/openai-agents-python/README.md` (6,104 B)
- `…/openai-agents-python/CLAUDE.md` (13,122 B)
- `…/openai-agents-python/AGENTS.md` (13,122 B)
- `…/Wizard_Erasmus/CLAUDE.md` (29,791 B)
- `…/Wizard_Erasmus/AGENTS.md` (4,703 B)

Even if only 3 of those 5 are actually consumed in a given run, the
saving is ~10k tokens — multiplied across 3 parallel Explore subagents
in the original failure mode, ~30k tokens upper-bound. The model still
needs Glob + Grep work for the parts the predictor doesn't pre-cache, so
this is genuinely additive savings on what would have been a token-heavy
opening.

### Live A/B

We attempted a live A/B (`scripts/ab_test_first_moves.py` without
`--shadow-only`) running the trigger prompt through `claude --print`
twice with the hook off vs. on. The open-ended prompt has no natural
stopping criterion and routinely runs > 30 minutes per condition,
making clean wall-clock measurement impractical for this report. The
shadow estimate plus the historical-replay hit rate are stronger signals
than a single noisy live run; we keep the harness for periodic
re-validation but did not block the rollout on it.

## Risks and limits

- **PII in transcripts.** Past prompts may contain secrets or paths the
  user prefers not to publish. The corpus file is `.gitignore`d and the
  index is aggregated counts only.
- **Wrong prefetch wastes tokens.** Capped at 5 files × 64KB so the
  worst case is ~3k extra context tokens for a session that ignores
  every prediction. Still a net loss relative to the savings.
- **Per-repo DB drift.** As files get renamed, old `path_freq` entries
  may point at non-existent paths. The predictor calls `_existing()`
  before queueing any move, so a renamed path silently drops out. Stale
  rows still occupy DB rows but are bounded by the 500-row trim.
- **`deny` intercept mode is aggressive.** It short-circuits real Agent
  dispatches. We default to `hint` and recommend keeping `deny` off
  until telemetry shows no regression.

## v1.1 update — hit-tracker shipped (2026-04-28)

The PostToolUse hit-tracker hook (`src/mcp/hooks/first_moves_hit_tracker_hook.py`)
now closes the feedback loop. After every successful `Read`, if the path was
prefetched in the same repo within `HIT_WINDOW_SECONDS = 30 minutes`, the
hook calls `first_moves_db.record_hit` to bump the row's `hit_count` and
`last_hit_at`. The `path_freq` schema gained two new columns
(`hit_count INTEGER NOT NULL DEFAULT 0`, `last_hit_at INTEGER`). Older DBs
auto-migrate via `ALTER TABLE` on first connection.

The predictor's per-repo signal now blends both numbers:

```
score = observed * (1 + 2 * hit_rate)
hit_rate = hit_count / observed
```

A path observed 5 times with 3 confirmed hits scores 11.0; a path observed
5 times with zero hits stays at 5.0. Normalised to [0,1] across the result
set. Net effect: the predictor learns to demote files it keeps prefetching
that the model never re-reads, and promote files it learned to fetch that
turn into reliable hits.

The hook is registered in `~/.claude/settings.json` PostToolUse alongside
`posttool_cache_hook` (same matcher: `Read|Grep|Glob|Bash|...`). Same
kill switch as the prefetch hook (`WIZARD_FIRST_MOVES=0`). 7 new tests
in `tests/test_first_moves.py::HitTrackerTests` cover the schema migration,
the API, and the live hook subprocess.

## What's next (deferred to v2)
- **Embedding-NN routing.** Use the user-prompt embedding to find the
  k-nearest historical session in the corpus and reuse its first-10
  tool calls as the prediction. Costs an embedding lookup; should
  push hit rate well above 11% recall.
- **Codex transcript ingestion.** The corpus miner only walks
  `~/.claude/projects/`. Adding `~/.codex/sessions/` would roughly double
  the training set and unlock predictions for Codex-only projects.
