# First-Moves Hook — Implementation Plan

Date: 2026-04-28

## Goal

Reduce tokens spent on the predictable opening sweep at the start of
every Claude Code / Codex session, by predicting the first 5–10 moves
the model would have made and pre-warming the global tool cache so
those moves come back as free cache hits.

Companion research: `docs/research/first_moves_prediction.md`.

## Components shipped

| Component | Path | Role |
|---|---|---|
| Corpus miner | `scripts/build_first_moves_corpus.py` | Walks `~/.claude/projects/*.jsonl` AND `~/.codex/{sessions,archived_sessions}/**/*.jsonl`, emits `data/first_moves_corpus.jsonl` + `data/first_moves_index.json`. |
| Embedding indexer | `scripts/build_first_moves_embedding_index.py` | Offline; embeds every corpus prompt with sentence-transformers, writes `data/first_moves_embeddings.npy` + `data/first_moves_embedding_meta.json`. |
| Warm embedding daemon | `src/mcp/embed_service.py` | Long-running TCP service holding `all-MiniLM-L6-v2`. ~50ms/embed warm. |
| Embed client | `src/mcp/embed_client.py` | `embed_query`, `is_alive`, `ensure_started`. Used by `first_moves_hook` for hot-path NN. |
| MCP tools | `mcp__wizard__first_moves_predict`, `mcp__wizard__first_moves_stats` | Exposes the predictor + per-repo stats to any MCP client (Codex CLI, agents, scripts) — not just the Claude UserPromptSubmit hook. |
| Predictor | `src/mcp/move_predictor.py` | Pure deterministic function: `(project_root, prompt) → moves[]`. |
| Per-repo DB | `src/mcp/first_moves_db.py` | Auto-created `<repo>/.first_moves.db` for self-tuning. |
| UserPromptSubmit hook | `src/mcp/hooks/first_moves_hook.py` | Fires once per session; preloads files into `tool_cache`. |
| PreToolUse hook | `src/mcp/hooks/explore_intercept_hook.py` | On `Agent` dispatch, attaches "cache is warm" hint or denies. |
| PostToolUse hook | `src/mcp/hooks/first_moves_hit_tracker_hook.py` | On every successful `Read`, credits a hit if the path was prefetched in this repo within 30 min. Closes the predictor's feedback loop. |
| Tests | `tests/test_first_moves.py` | 22 tests covering predictor, DB, both hooks, miner. |
| A/B & replay harness | `scripts/ab_test_first_moves.py` | `--replay`, `--shadow-only`, full A/B modes. |
| Repo override (optional) | `<repo>/.first_moves.json` | User-curated "always_read" list, per-intent overrides. |

## Hook registration (system-wide)

Both hooks are registered in `~/.claude/settings.json`:

- `UserPromptSubmit` block gains a 5th entry pointing at
  `first_moves_hook.py` (after `cognitive_pulse_hook` so memory context
  arrives first).
- `PreToolUse` gains a new top-level matcher block `"matcher": "Agent"`
  pointing at `explore_intercept_hook.py`.
- `PostToolUse` block matching `Read|Grep|Glob|Bash|...` gains a sibling
  hook entry pointing at `first_moves_hit_tracker_hook.py` (next to the
  existing `posttool_cache_hook.py`). Credits prefetch hits.

Kill switches:

```
WIZARD_FIRST_MOVES=0                  # disable the prefetch hook entirely
WIZARD_FIRST_MOVES_EMBED=0            # disable embedding-NN + warm daemon (default ON)
WIZARD_EXPLORE_INTERCEPT_MODE=off     # disable the Agent intercept
WIZARD_EXPLORE_INTERCEPT_MODE=hint    # default — passthrough + context
WIZARD_EXPLORE_INTERCEPT_MODE=deny    # aggressive — short-circuit Agent
```

`WIZARD_FIRST_MOVES_EMBED` defaults ON: SessionStart fires a detached
daemon spawn, the daemon loads the model in the background, and
first_moves_hook will use embedding-NN as soon as the daemon is ready.
The hook fails open if the daemon hasn't finished loading yet — predictor
just runs the heuristic layers.

Embedding daemon control (only meaningful when `WIZARD_FIRST_MOVES_EMBED=1`):

```
python src/mcp/embed_client.py ping              # health check
python src/mcp/embed_client.py ensure-started    # spawn if missing
python src/mcp/embed_client.py shutdown          # stop the daemon
```

## Per-repo data — `.first_moves.db`

Created automatically the first time the hook fires inside a repo. No
manual setup. Schema, retention policy and predictor consumption
documented in `docs/research/first_moves_prediction.md` § "Per-repo data".

For repos that should *always* read certain files (regardless of corpus
state), drop a `.first_moves.json` at the repo root:

```json
{
  "version": 1,
  "always_read": ["docs/architecture.md", "src/main.rs"],
  "intent_overrides": {
    "fix": {"always_read": ["KNOWN_ISSUES.md"]}
  },
  "exclude_paths": ["build/**", ".cache/**"]
}
```

This file IS expected to be checked in (project owners share the hint
with collaborators). The `.first_moves.db` SHOULD NOT be committed
(`.gitignore` it locally if needed).

## Operational notes

### Re-mining the corpus

Re-run periodically as new transcripts accumulate. Idempotent:

```
python scripts/build_first_moves_corpus.py
python scripts/build_first_moves_embedding_index.py    # rebuild the embedding NN index
```

The miner walks `~/.claude/projects/` AND `~/.codex/{sessions,archived_sessions}/`
by default. Pass `--no-codex` to skip Codex transcripts, or `--codex-dir
<path>` to override.

Or via PowerShell:

```
Build-FirstMovesCorpus
```

### Smoke check

```
# 1. predictor on the trigger prompt
python -c "import sys; sys.path.insert(0,'src/mcp'); import move_predictor as mp, json; print(json.dumps(mp.to_dict(mp.predict(r'C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus','please study repos in C:\\Users\\Oleh\\Documents\\GitHub\\Antropic and ...')),indent=2))"

# 2. corpus replay hit rate
python scripts/ab_test_first_moves.py --replay

# 3. shadow estimate on a custom prompt
CLAUDE_PROJECT_DIR=$PWD python scripts/ab_test_first_moves.py --shadow-only --prompt "fix the build"

# 4. unit tests
python -m pytest tests/test_first_moves.py -v
```

### Verification end-to-end

After registration in `~/.claude/settings.json`:

1. Open a fresh Claude Code session in any project that has a
   `CLAUDE.md`. Type any prompt of ≥ 3 chars that is NOT a slash
   command.
2. Observe the model's first turn: it now starts with an
   `additionalContext` block titled `"first_moves_hook fired (intent=…,
   confidence=…)"` and a list of pre-cached paths.
3. Verify a per-repo DB exists: `<project_root>/.first_moves.db`.
4. Verify the global cache has fresh entries:
   `python -c "import sqlite3; print(sqlite3.connect(r'C:\Users\Oleh\.claude\cache\tool_cache.sqlite').execute('SELECT COUNT(*) FROM tool_cache WHERE tool_name=\"Read\"').fetchone())"`
5. If the model issues a `Read` on any of the prefetched paths, the
   `pretool_cache_hook` will short-circuit it (visible in
   `data/runtime/cache_stats.json` as a hit).

### Rollback

Set `WIZARD_FIRST_MOVES=0` (kill switch). The corresponding
`UserPromptSubmit` hook entry exits silently. Or remove the hook entry
from `~/.claude/settings.json` entirely. No DB cleanup required;
`.first_moves.db` files can be left or deleted at the user's
discretion.

## Tracking deltas

The per-repo `.first_moves.db` accumulates `path_freq` rows over time;
dump them with `first_moves_db.stats(project_root)` for
"how-effective-is-the-hook-here" reporting. The global
`data/first_moves_corpus.jsonl` should be re-mined ≥ once a week so the
predictor's per-project rankings stay current.

## Open follow-ups (v2)

These are NOT part of this rollout but are useful to track:

1. **PostToolUse hit-tracker hook** — watches Read tool calls, looks up
   the path in the per-repo DB, increments a `hit_count` column.
   Closes the online-learning loop.
2. **Codex transcript ingestion** — extend the miner to walk
   `~/.codex/sessions/` once we confirm the schema. Roughly doubles the
   training set.
3. **Embedding-NN nearest historical session** — use the user-prompt
   embedding (already warm from `embedding_utils.warmup_async`) to find
   the most-similar past opening and reuse its first-10 tool calls as
   the prediction. Should push recall well above the current 11%.
4. **PowerShell module integration** — add `Build-FirstMovesCorpus` and
   `Get-FirstMovesPrediction` as native cmdlets in
   `C:\Users\Oleh\Documents\GitHub\PowerShell\src\Modules\Shared\Microsoft.PowerShell.Wizard\`,
   distributed via the user's PowerShell roll-out (see same module's
   `Find-Code.ps1`, `Get-AIContext.ps1`).
