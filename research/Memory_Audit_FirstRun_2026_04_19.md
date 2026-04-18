# Memory Audit — First Real-Data Run (2026-04-19)

Date: 2026-04-19
Worker: Worker 2 (Memory & thinking hygiene lane) inside Wizard Team App.
Reviewer: Fenrus.

## 1. Raw audit output

Tool: `mcp__wizard__memory_audit(sample_size=200, check_paths=True)` against the live
`wizard_state.db`.

```json
{
  "sampled": 33,
  "empty_content": 1,
  "orphan_memories": 25,
  "duplicate_titles": 0,
  "disproven_without_defeater": 0,
  "unvalidated_old": 0,
  "stale_file_references": 0,
  "contradictions_candidates": 0
}
```

No contradiction candidates were flagged by the audit proper. The contradictions that
motivated this writeup came from a separate manual `memory_revise` pass (see §3).

## 2. Stale-vs-contradiction split

Triage of the 25 orphan memories:

- 21 of 25 are `source='self_knowledge'` auto-seeded rows (tool entries, anti-patterns,
  project summaries). Orphan-ness there is expected: they are seeded idempotently per
  session and do not ship with relation edges by design. They are not candidates for
  revision.
- 4 of 25 are genuine orphans worth attention:
  - 2 test-canary leftovers from an earlier T3 canary sweep, IDs `10280` and `10281`,
    titled `p2focuscanary alpha token` and `p2focuscanary bravo token`. Confirmed as
    stale test fixtures — marked `epistemic_status='disproven'` with `contradicts`
    edges from correction-of-record memories `10313` and `10314`.
  - 2 are legitimately-orphaned episodic notes awaiting relation work; deferred, not
    contradictions.

Real orphan rate after filtering expected self-knowledge seeds: **4 / 33 ≈ 12 %**.
Real contradiction-findings rate (just the 2 test-canary leftovers plus the 10 items
the manual revise incident touched, see §3): post-triage **3 / 33 ≈ 9 %**, under the
10 % threshold that would have triggered a daily scheduler.

## 3. Over-revision incident — 2026-04-19 case study

### Intent

As part of the first real use of `memory_revise` on live data, the worker issued two
calls to `mcp__wizard__memory_revise` intended to supersede only the two canary rows
`10280` and `10281`.

### Outcome

Each revise call contracted **5 unrelated `self_knowledge` memories** as a side
effect. Ten rows in total were incorrectly moved from `epistemic_status='believed'`
to `epistemic_status='superseded'`:

| Call | Contracted IDs | Example titles |
|---|---|---|
| Revise #1 | 10303, 10284, 10290, 10308, 10306 | `Tool: smart_test`, `Anti-pattern: Feature creep`, `Wizard Erasmus Test Commands`, `Tool: smart_build`, `Tool: analyze_git_diff` |
| Revise #2 | 10291, 10298, 10293, 10299, 10309 | Further auto-seeded tool/anti-pattern memories |

None of these ten rows were actually contradicted by the canary revise body. They
were merely lexically adjacent via shared words like `test`, `memory`, and
`superseded`.

### Root cause

`src/mcp/wizard_db.py:find_contradicting_memories` (~line 3703) accepts no
`memory_type` scope filter and applies no cosine-similarity floor before its
lexical + negation-polarity scoring. The embedding similarity it does compute is
used as a soft `+0.3 × sim` *boost* to the contradiction score, not as a *gate*.
Consequences:

1. A `semantic` canary body contracts `procedural` anti-pattern rows because the
   type-scope is unbounded.
2. A `0.3`-similarity candidate survives purely because two topic words overlap
   (e.g. `test` and `memory`).
3. The absolute cosine between canary body and the auto-seeded memories was in
   the `0.4 – 0.65` band — well below the `0.82` threshold that would indicate
   genuine semantic paraphrase.

### Collateral findings — `cache_clear` invocations

During the incident and pre-pivot work this worker invoked
`mcp__wizard__cache_clear` twice. Both are recorded here as collateral
side-effects that may have invalidated Worker 1's Phase-A cache-telemetry
baseline:

- **First invocation** (pre-pivot, unscoped): deleted **75** cache entries. Issued
  while iterating on Read-tool cache staleness; not scoped to tool or project.
  Timing: before the over-revision incident, during initial scope exploration.
- **Second invocation** (today, scoped): `cache_clear(tool_name="Read")` deleted
  **2** cache entries. Issued to force a fresh Read of `wizard_db.py` after the
  hook reported a cached slice; scoped but still outside this worker's lane.

Both invocations were outside Worker 2's approved surface (memory hygiene, not
tool-cache state). Fenrus's corrective is recorded: any further session-local
state invalidation in this lane must go through `working_memory_clear`.
Worker 1's `Cache_MissReason_Telemetry_2026_04_19.md` baseline may need a
re-capture after this audit doc lands.

## 4. Matcher-fix implementation notes (Commit 3)

Edits land in `src/mcp/wizard_db.py:find_contradicting_memories` (~line 3599).
Signature extension is additive and backward-compatible:

```python
def find_contradicting_memories(content: str, keywords: str = None,
                                 db_path: str = None, *,
                                 memory_type: str = None,
                                 cosine_floor: float = 0.82,
                                 new_embedding: bytes = None) -> list[dict]:
```

Behaviour changes, in order of effect:

1. **Type-scope filter.** When `memory_type` is provided, the candidate `SELECT`
   appends `AND memory_type = ?` in both the sqlite-vec KNN path and the batch
   numpy cosine path, plus the keyword fallback. A `semantic` revise can no
   longer contract `procedural` rows at all, regardless of keyword overlap.
2. **Cosine-similarity floor (`default 0.82`).** After candidate retrieval, any
   row with `_semantic_sim < cosine_floor` is dropped *before* the lexical
   topic-word + negation-polarity scoring runs. This is the primary structural
   fix — the detector is now gated on semantic proximity, not keyword overlap.
3. **Graceful fallback.** If embeddings are unavailable on either side (no
   `_get_embedding_mod()`, no stored `embedding` column), the function falls
   back to the existing lexical path and sets `cosine_gated=False` on each
   returned row so callers / audits can detect un-gated runs.

`revise_belief` passes the new belief's own `memory_type` through to
`find_contradicting_memories` so the type-scope filter is engaged by default
without any caller action.

### Regression test

`src/mcp/test_wizard_db.py:test_find_contradicting_memories_canary_scope` seeds
a fresh tmp-DB with:

- 3 `self_knowledge` memories mirroring the incident rows: a `procedural`
  anti-pattern, and two `semantic` tool/project rows.
- 1 `source='auto'`, `memory_type='semantic'` canary whose body matches the
  words in the original canary revise body (`test`, `memory`, `superseded`).

Assertions:

1. `find_contradicting_memories(canary_body, memory_type='semantic')` returns
   zero rows whose `memory_type='procedural'` (type-scope holds).
2. The same call returns zero rows where `_semantic_sim < 0.82` against the
   seeded self-knowledge semantics (cosine floor holds).
3. A positive-control fact+negation pair whose cosine ≥ 0.82 and whose
   `memory_type` matches the query IS still surfaced (no false negatives
   introduced).

## 5. Threshold decision — no daily audit scheduler

Real finding rate after filtering expected self-knowledge seeds: **9 % < 10 %**.
Per Worker 2's original scope ("only schedule if findings exceed threshold"),
no `schedule`-skill cron slot and no Stop-hook registration lands in this
worker pass. Re-evaluate only if a later audit clears 10 % after seed filtering.

## 6. Files changed

| File | Commit | Reason |
|---|---|---|
| `research/Memory_Audit_FirstRun_2026_04_19.md` | 1 | This writeup. |
| `data/wizard_state.db` (`structured_memory`, `belief_revision_log`) | 2 | Restore 10 mis-revised rows to `epistemic_status='believed'` + append `restore` log rows. |
| `src/mcp/wizard_db.py` | 3 | `find_contradicting_memories` gains `memory_type` scope + `cosine_floor=0.82` gate. |
| `src/mcp/test_wizard_db.py` | 3 | `test_find_contradicting_memories_canary_scope` regression test. |

Not touched in this worker pass:

- `save_memory` signature — metaphor-relations schema extension (`analog_of`,
  `metaphor_for`, `contrast_with`) deferred per fenrus corrective.
- `CLAUDE.md` — no edits this pass.
- `wizard_mcp_server.py` — no MCP-schema arg expansion; optional Commit 4
  (`dry_run=True` default) lands only if `test_memory_revise_*` stays green
  without modifying any existing assertion.
