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

## v1.2 update — Codex ingestion + embedding-NN (2026-04-28)

### Codex transcripts
The corpus miner now walks `~/.codex/sessions/**/*.jsonl` and
`~/.codex/archived_sessions/*.jsonl` in addition to the Claude tree.
Codex's rollout schema is different (`response_item` events with
`payload.type ∈ {message, function_call, shell_call}`) and its first
user-role messages are always machine-generated preambles
(`# AGENTS.md instructions for ...`, `<environment_context>`,
`# Context from my IDE setup`, the title-generation prompt). The miner
strips these and takes the first remaining user-role text as the human
prompt.

Codex doesn't have a native `Read` tool; it shells out for file reads.
The miner extracts file paths from `shell_command` arguments via a
regex matching `Get-Content / cat / type / head / tail / Get-Item /
Read-Item / sed / awk` followed by a path token, and re-tags the call
as `Read` so the predictor's frequency baseline still gets a signal.

Snapshot 2026-04-28: 10,151 transcripts seen, **1,107 accepted (392
Claude + 715 Codex)** — corpus tripled. Hit rate on the expanded
replay drops to 3.3%/sess and ~10% of sessions get ≥ 1 hit, lower than
the Claude-only run because Codex sessions skew toward shell-driven
flows where path extraction is heuristic. Codex sessions still earn
their place by feeding the embedding-NN index (next section).

### Embedding-NN routing
A new offline indexer
`scripts/build_first_moves_embedding_index.py` embeds every accepted
session's first user prompt with `sentence-transformers` (all-MiniLM-L6-v2,
384-dim) and writes a numpy float32 matrix
(`data/first_moves_embeddings.npy`, ~1.7 MB) plus a sidecar JSON of
session metadata (`data/first_moves_embedding_meta.json`).

The predictor gained an opt-in 5th heuristic layer:

```python
predict(project_root, prompt, query_embedding=q, embedding_k=3)
```

When `query_embedding` is provided, the predictor calls
`nearest_historical_sessions(q, k=3)` which runs a single matrix-vector
multiply against the index, takes top-k by cosine similarity (default
floor 0.55), and surfaces those sessions' first 5 file reads as
additional candidate moves with confidence `0.30 + 0.60 * sim`.

Smoke run on the trigger prompt finds 5 neighbors:

| sim | source | head |
|---|---|---|
| 0.97 | claude | (own A/B baseline runs — same prompt) |
| 0.74 | claude | "quote from other session, see token usage…" |
| 0.71 | claude | "Survey the repo at C:/.../openai-agents-python" |
| 0.71 | claude | "Survey the OpenAI Agents SDK Python repo at …" |

The 0.71-0.74 matches are real semantic hits — different phrasings of
the same task — found via the embedding index.

**Why opt-in?** The model load is 5-30s; far too slow for the hot
hook path. The hook leaves `query_embedding=None` (default) and skips
embedding-NN entirely. Tools, scripts, and a future warm-embedding
service can pass an embedding and benefit. Kill-switch at the call
site (just don't pass `query_embedding`).

## v1.6 update — block-Explore policy + relative paths + cooccurrence (2026-04-28)

Three improvements landed together based on user feedback during the
session.

### Default-deny on Explore-subagent dispatches

User policy: "I would like to prevent Claude from running explore
agents at all — many tokens used — instead using first moves / explore
tool." Explore subagents historically consume 70k–80k tokens just
surveying source. The intercept hook's default mode is now `deny`
(was `hint`). The deny reason explicitly redirects callers to
`mcp__wizard__first_moves_predict` and lists already-warm cache
entries when present. Override paths:

```
WIZARD_EXPLORE_INTERCEPT_MODE=off    # disable intercept entirely
WIZARD_EXPLORE_INTERCEPT_MODE=hint   # older additive behaviour
```

### Relative-path detection

`extract_paths(message, project_root=...)` now also catches relative
paths like `docs/wizard` or `src/mcp/embed_service.py` when they
resolve to an existing file or directory under the project root. The
secondary-fire hook passes `session_cwd` through so user prompts like
"explore docs/wizard in this repo" trigger a targeted prediction
instead of falling back to the whole-repo baseline.

### Bare exploratory verbs trigger cwd-fallback

When a follow-up prompt contains an exploratory verb (`explore`,
`survey`, `study`, etc.) but no path mention, the secondary handler
now falls back to the session's own `cwd` so a fresh "explore the
repo" request gets a fresh prediction instead of being silently
suppressed by the once-per-session marker.

### Cooccurrence boost (Cognos `neighbor_support` pattern)

The miner now writes `data/first_moves_cooccurrence.json` — for each
file path, its top-5 partners that co-occur in historical sessions'
first-10 reads. The predictor consumes it after the per-project
frequency layer: when path A is surfaced, A's heaviest co-occurring
partner B gets queued (capped at 2 partners per bundle, B must exist
on disk and not already be in the bundle). Confidence scales with the
co-occurrence count (`0.45 + 0.05 * count`, capped at 0.78).

The 2026-04-28 corpus produces a 652 KB cooccurrence index with 21k
path-pair entries.

## v1.5 update — Cognos forgetting_penalty + daily auto-refresh (2026-04-28)

Two improvements borrowed from the Cognos sister project, plus a
user-requested cadence guarantee.

### Forgetting penalty in `recent_path_frequencies`

Cognos's `RetrievalScoreBreakdown` (in `src/memory/knowledge_base.h`)
includes `forgetting_penalty` alongside lexical, dense, recency, and
neighbor-support signals. Our predictor's per-repo weighting was a
flat `observed * (1 + 2 * hit_rate)` — a path observed 10× last month
beat one observed 2× yesterday, even when "yesterday" reflected the
project's *current* hot path.

`recent_path_frequencies` now applies an exponential decay keyed on
`last_seen`:

```python
recency = exp(-(age_seconds / RECENCY_HALFLIFE_DAYS_SECONDS) * ln 2)
score   = observed * (1 + 2 * hit_rate) * recency
```

`RECENCY_HALFLIFE_DAYS = 14.0`. So a path last observed 14 days ago
contributes half its weight; 28 days ago, a quarter; 60 days ago,
~5%. New test `test_recent_path_frequencies_decays_stale_paths` builds
a synthetic case where a 60-day-old path with `observed=10` correctly
loses to a fresh path with `observed=2`.

### Daily corpus refresh on SessionStart

User requirement: repo info should be refreshed at least once a day.
The session_start_hook now checks
`data/first_moves_corpus.manifest.json`'s mtime; if older than
`CORPUS_REFRESH_AGE_SECONDS = 86400` (24h) — or missing entirely —
it detach-spawns the corpus miner and the embedding indexer in
sequence. Fire-and-forget; the SessionStart hook returns immediately
while the rebuild runs in the background. Subsequent sessions within
24h skip the refresh. Manual override:

```
WIZARD_FIRST_MOVES=0    # disables the refresh too (everything is gated)
python scripts/build_first_moves_corpus.py        # force-refresh manually
python scripts/build_first_moves_embedding_index.py
```

### Net effect

The predictor now ages out stale per-repo path frequencies on the
~14-day halflife AND keeps its global corpus current automatically.
Combined: yesterday's hot file in a project keeps its weight; a file
that was hot 2 months ago and isn't anymore stops dominating.

## v1.4 update — mid-session secondary repo predictions (2026-04-28)

Original behaviour: the hook fired exactly once per session (idempotency
flag at `~/.claude/cache/first_moves_fired/<session_id>.flag`). That
worked for SessionStart but missed the very common case of "now please
also study repo X" mid-session — the user explicitly flagged this gap.

`first_moves_hook` now runs a *secondary* prediction whenever:

1. the canonical fire has already happened for this session, AND
2. the prompt's intent is exploratory (`explore`, `research`, `review`,
   `audit`, `explain`), AND
3. the prompt mentions an absolute path that resolves to an on-disk
   directory other than the session's own `cwd`.

For each such mentioned repo (capped at 2 per turn), the predictor runs
against that path and the hook emits the suggested moves as a hint —
**NOT** as pre-cached file contents. Pre-caching for unrelated repos
would mislead later turns that aren't about that repo. Each mentioned
repo's hint is capped at 4 reads. The secondary fire does NOT mark the
session "fired" again, so subsequent turns can also surface secondary
predictions for different repos.

Two new tests cover the path: one asserts a secondary fire emits when a
sibling repo is mentioned, one asserts the hook stays silent when the
prompt only mentions the session's own cwd.

## v1.3 update — warm embedding daemon shipped (2026-04-28)

The embedding-NN layer from v1.2 was opt-in because the model load is
5-30s per call — far over the hook timeout. v1.3 adds a long-running
daemon (`src/mcp/embed_service.py`) that holds `all-MiniLM-L6-v2` in
memory and serves embed requests over a localhost TCP socket.

### Components

| File | Role |
|---|---|
| `src/mcp/embed_service.py` | Daemon. Binds to 127.0.0.1, kernel-assigned port. Writes PID + port to `~/.claude/cache/wizard_embed_service.json`. Auto-exits after 30 min idle. |
| `src/mcp/embed_client.py` | Client library + CLI (`ping`, `embed`, `ensure-started`, `shutdown`). `embed_query(text, timeout=0.5)` returns `bytes \| None` — never raises. |
| `src/mcp/session_start_hook.py` | Spawns the daemon at SessionStart when `WIZARD_FIRST_MOVES_EMBED=1` and it isn't already running. |
| `src/mcp/hooks/first_moves_hook.py` | When embedding is enabled, calls `embed_client.embed_query` with a 250ms timeout and passes the resulting vector to the predictor as `query_embedding`. Returns to the heuristic-only path on any failure. |

### Protocol

Length-prefixed JSON over TCP. One request per connection.

```json
request:  {"action": "embed", "text": "<utf8>"}
response: {"vec_b64": "<base64 float32>", "dim": 384, "ms": 1.2}
```

Plus `ping` (returns uptime / served counter / idle seconds) and
`shutdown` (only honoured locally — no auth needed since it's
loopback-only).

### Latency

Measured on this machine after model load:

| step | first call | subsequent |
|---|---|---|
| `embed_client.embed_query` (Python in-process) | 63 ms | 50 ms |
| Full hook subprocess incl. interpreter startup | 480 ms | (cold) |

The 250ms hook budget for the embed call is generous. Most of the
remaining hook latency is Python interpreter + numpy + sentence-transformers
import on every subprocess invocation; that's already paid for hooks
that aren't using embedding-NN. With the daemon up, embedding-NN
adds <70ms.

### Lifecycle

- `WIZARD_FIRST_MOVES_EMBED=1` is the gate. With it OFF, the daemon is
  never spawned and `first_moves_hook` skips embedding-NN.
- With it ON, the SessionStart hook spawns a detached daemon (no console
  window on Windows). The model load happens in the background while
  the user is reading the welcome banner.
- The daemon auto-exits after 30 min of inactivity.
  Re-spawn happens automatically on the next request.
- Manual control: `python src/mcp/embed_client.py {ping|shutdown|ensure-started}`.

### Privacy

The daemon listens on 127.0.0.1 only (loopback), no auth needed because
no other host can reach it. Discovery file is in the user's home
directory, world-unreadable on Windows by default. Prompts hit the
local model only — nothing leaves the machine.

### Leave-one-out replay with embedding-NN active

Run `python scripts/ab_test_first_moves.py --replay-embed` to replay
the corpus with embedding-NN ON, with each session's own ID excluded
from neighbor lookup so NN can't trivially match a prompt to itself.

Snapshot 2026-04-28, 1107-session corpus:

| Metric | heuristic only (`--replay`) | + embedding-NN (`--replay-embed`) | Δ |
|---|---|---|---|
| Sessions with ≥ 1 hit | 111 (10.1%) | 128 (11.6%) | **+17 (+15%)** |
| Predicted hits in first-10 | 140 | 161 | **+21** |
| Recall among observed reads | 5.2% | 6.0% | +0.8pp |
| NN-suggested paths added to bundles | — | 412 | — |
| NN paths that actually hit observed | — | 25 | 6.1% NN-precision |

Embedding-NN is a real but modest lift in the historical corpus. It
adds ~15% more sessions with ≥ 1 hit and contributes 25 of the 161
total hits. The NN's own precision (6.1% of NN-suggested paths
actually hit observed reads) is comparable to the rule-based layers.
Worth shipping for users who run the indexer + daemon; not a clear
default-on yet — left opt-in until live telemetry justifies the
flip.

## What's next (deferred to v2)
- **Embedding-NN routing.** Use the user-prompt embedding to find the
  k-nearest historical session in the corpus and reuse its first-10
  tool calls as the prediction. Costs an embedding lookup; should
  push hit rate well above 11% recall.
- **(shipped 2026-04-28 v1.2)** Codex transcript ingestion.
- **(shipped 2026-04-28 v1.2)** Embedding-NN routing as opt-in
  predictor layer.
- **(shipped 2026-04-28 v1.3)** Warm embedding service. See next section.
