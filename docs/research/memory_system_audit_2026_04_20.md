# Memory System Audit — 2026-04-20

## Context

After cognitive v2–v10 evolution (Bayesian, SOAR impasse, ACT-R
procedures, AGM revision, epistemic status, defeaters, A-MEM
retroactive linking, neighbor-support reranking), the memory subsystem
is feature-rich but underutilized. Live audit of `wizard_state.db` +
`MEMORY.md` index shows clear under- and over-population patterns.

## Memory DB counts

Current contents (single-user DB):

- **By type:** semantic 30, procedural 9, **episodic 1**, associative 0.
- **By source:** `self_knowledge` 29 (72.5 %), `auto` 4, `consolidated`
  4, `error_memory_hook` 1, `revision` 2.
- **By epistemic status:** `known` ~24 at 0.9–1.0 confidence, 10 below
  0.5, 5 at 0.7–0.9.
- **Orphaned memories (0 edges):** 2 of 40 (5 %).
- **Graph edges:** 179 total (mean 4.5 edges per memory — strong
  connectivity on the few hubs).

## MEMORY.md index inspection

(From `C:\Users\Oleh\.claude\projects\…\memory\MEMORY.md`.)

- 94 `.md` files referenced, 40 in DB → **~54 orphan index entries** or
  file-only entries.
- Duplicates:
  - `feedback_full_path_start.md` listed at **lines 18 and 72**.
  - `episodic_cognitive_v4_upgrade.md` listed at **lines 48 and 90**.
- Recent feedback entries (this session): `feedback_no_caveats...md`,
  `feedback_run_tests_proactively...md` — both present and unique.

## Recent commits (last 5 memory-related)

1. `f98283d` (2026-04-18) — Phase C `cache_miss_reasons` tool, memory
   cache invalidation.
2. `095d4ea` — T3.2 neighbor-support reranking (α=0.10, top-30).
3. `653ac70` — T3.4 A-MEM retroactive linking (18 ms hot-path).
4. `5b14684` — Schema-guided retrieval + `record_schema_outcome`.
5. `c7df787` — T3.3 `memory_audit` corpus probe.

## Eight opportunities identified

1. **Semantic/episodic imbalance 30:1** — `consolidate_memories` wants
   to promote episodic but very few episodic exist. Widen
   `EPISODIC_OUTCOME_TOOLS` thoughtfully, not aggressively.
2. **Decay prune threshold too narrow** — only prunes at
   `confidence < 0.2 AND old AND orphan`. Relax to 0.35 for orphans.
3. **Retroactive linking is O(n)** — will scale poorly past 200
   memories; add batch mode for `consolidate_memories`.
4. **MEMORY.md drift** — 2 duplicate lines + 54 files without DB entry.
   Needs `sync_memory_index` tool to surface drift.
5. **Neighbor-rerank top-N fixed at 30** — well-connected hubs ranked
   35th never get boosted; widen to `max(30, 2 * max_results)`.
6. **Post-edit auto-save too broad** — with proactive testing,
   `smart_test`/`smart_build` fires on every edit cycle. Gate on
   failure/warning, not routine success.
7. **`memory_audit` never auto-invoked** — exists as a tool but
   surfaces issues only on manual call.
8. **Use-count boost applied only during decay** — frequently-recalled
   memories don't get a recall-time score bump.

## What we're shipping and why

- **M1** (#6) — directly addresses clutter from this week's proactive
  testing rule; small, reversible.
- **M2** (#4 + #7) — integrate `memory_audit` into
  `consolidate_memories` so orphan/stale pruning is automatic; add
  `sync_memory_index` for MEMORY.md drift. Two related fixes bundled.

## What we're NOT doing (and why)

- **#1 Episodic expansion** — requires a redesign of what tool outcomes
  merit a memory; pairs with M1's gate tightening, not a separate fix.
- **#2 Decay threshold** — small gain; defer.
- **#3 Retroactive batch** — scale optimization; revisit at 200+
  memories.
- **#5 Neighbor rerank widen** — a few edge cases; defer until memory
  count is 3–5× larger.
- **#8 Use-count recall bonus** — requires recall-scoring redesign;
  separate plan.

## References

- `src/mcp/wizard_db.py::save_memory` line ~1070
- `src/mcp/wizard_db.py::recall_memories` line ~1686 (RRF + neighbor
  rerank)
- `src/mcp/wizard_db.py::consolidate_memories` line ~2742
- `src/mcp/wizard_db.py::memory_audit` line ~2104
- `src/mcp/wizard_db.py::decay_memories` line ~2327
- `src/mcp/session_tracker_hook.py:45–52` — `EPISODIC_OUTCOME_TOOLS`.
- `src/mcp/session_tracker_hook.py:140` — `_auto_save_tool_outcome` call.
- `C:\Users\Oleh\.claude\projects\…\memory\MEMORY.md` — index (lines
  18, 48, 72, 90 for duplicates).
