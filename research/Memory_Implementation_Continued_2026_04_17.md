# Memory Implementation — Continued Session 2026-04-17

Follow-on to `Memory_Synthesis_Final_2026_04_17.md`. This session closed the
three genuinely-still-missing items that were highest leverage for
memory recall quality and debuggability.

## Changes shipped

### 1. Per-memory-type decay rates (#33)
**File**: `src/mcp/wizard_db.py` (`_TYPE_DECAY_RATES`, `_decay_rate_for_type`, `save_memory`)

Before: every memory got SQL `DEFAULT 0.1` — semantic truths decayed as fast as
specific episodic events.

After: `save_memory` now assigns decay_rate by memory_type:

| memory_type | decay_rate | rationale |
|---|---|---|
| semantic | 0.008 | Timeless facts — decay slowest |
| associative | 0.012 | Graph relations between concepts |
| procedural | 0.015 | Compiled patterns — how-to knowledge |
| episodic | 0.020 | Specific events — decay fastest |

This flows into `_freshness_score` unchanged
(`R = exp(-(age*dr)/(1+log1p(uc)))`), so existing ranking infrastructure
picks up the new rates without other code changes.

Test: `TestStructuredMemory.test_save_memory_applies_per_type_decay_rate`.

### 2. `source:` filter in recall_memories
**Files**: `src/mcp/wizard_db.py` (`_build_filter_clause`, `recall_memories`,
vec_rank filter loop, tier-1 final SELECT), `src/mcp/wizard_mcp_server.py`
(`tool_recall_memories` signature + scoped-recall post-filter).

Before: you could curate via `source='self_knowledge'` on save, but no way
to retrieve only those curated facts.

After: `recall_memories(query=..., source='self_knowledge')` returns only
memories with that source. Honors all three tiers (vec_rrf, batch cosine,
keyword fallback).

**Bug caught during test**: Tier 1 final SELECT was not applying
`filter_conds` to FTS-ranked candidates. Fixed by adding the filter clause
to the final `WHERE id IN (...) AND <filters>` SQL. This affected all
filters in the tier-1 path, not just source — subtle pre-existing bug.

Test: `TestStructuredMemory.test_recall_memories_filters_by_source`.

### 3. `_score_breakdown` return field (#34)
**File**: `src/mcp/wizard_db.py` (tier-1 vec_rrf loop)

Before: you got `_score` as a single float. Debugging why memory A
outranked memory B required re-running scoring logic by hand.

After: tier-1 results now include `_score_breakdown` with RRF, freshness,
confidence, use_bonus, bigram_bonus, source_bonus, exact_title_bonus, and
epistemic_multiplier. Makes ranking transparent for audits and `reflect`.

Test: `TestStructuredMemory.test_recall_returns_score_breakdown`.

## Test results

```
pytest src/mcp/test_cognitive_tools.py src/mcp/test_wizard_db.py -q
357 passed in 62.41s

pytest src/mcp/test_hook_state.py -q
6 passed in 0.51s

# Combined run shows 8 skips in embedding tests because importing
# session_tracker_hook -> hook_utils sets WIZARD_HOOK=1 at module load.
# Pre-existing env-pollution issue, not caused by this session.
pytest src/mcp/test_cognitive_tools.py src/mcp/test_wizard_db.py \
       src/mcp/test_hook_state.py -q
355 passed, 8 skipped in 38.36s
```

Baseline was 354 (before the new tests). No regressions introduced.

### 4. Embedding model cold-start warmup
**File**: `src/mcp/embedding_utils.py` (`warmup_async`), `src/mcp/wizard_mcp_server.py`
(session_start workflow).

Before: first `recall_memories` call in a session paid the 5-30s
`SentenceTransformer("all-MiniLM-L6-v2")` load on the hot path — every
query thread blocked on model init.

After: session_start now calls `embedding_utils.warmup_async()`, which
fires a daemon thread that lazy-loads the model and primes the tokenizer
with a tiny encode. First user query sees a warm model. No-op when
`WIZARD_HOOK=1` or the model is already loaded.

### 5. PostToolUse auto-save of episodic memory (#37)
**File**: `src/mcp/session_tracker_hook.py` (`EPISODIC_OUTCOME_TOOLS`,
`_summarize_outcome`, `_auto_save_tool_outcome`), tested in
`src/mcp/test_hook_state.py`.

Before: PostToolUse matcher fired for MCP wizard tools, but no handler
persisted outcomes — so recall for "did that test pass last time?" came
back empty.

After: when `smart_test`, `smart_build`, `error_diagnosis`, or
`analyze_git_diff` completes, the session-tracker hook writes one
episodic memory row with outcome classification (success/failure/neutral),
a 400-char excerpt, keywords for filtering, and `source='auto_episodic'`.
Dedup window of 10 minutes prevents spam on test reruns.

Conservative scope: only 4 high-signal MCP tools, not every tool call.
Every save costs a recall noise unit; narrow matcher is intentional.

Test: `test_session_tracker_auto_saves_episodic_on_smart_test` — covers
first-save and dedup paths.

## What's still pending

From `Memory_Synthesis_Final_2026_04_17.md` rank list, still unimplemented:

| # | Item | Effort | Why deferred |
|---|------|--------|--------------|
| P3 | Two-pass neighbor support reranking | 3h | Requires graph-walk infra work |
| P7 | Corpus audit tool | 4h | Standalone CLI — separate concern |

Rank #1 (P1 Beta-binomial) was re-verified this session — already fully
implemented in `wizard_db.py:2190-2326`. Previous synthesis doc flagged it
as pending; that was an error in the synthesis, not a missing feature.

## Cross-project Claude improvements from this session

The tier-1 filter-conds bug is worth documenting separately — it suggests
that any retrieval system with multi-source ranking should validate that
all ranking inputs go through the same filter gate. When vec_rank and
fts_rank disagree on which rows pass, the union leaks.

Pattern: **every scoring tier that contributes candidates must apply
identical filter predicates before ranking, or the final SELECT must
re-apply them.** Otherwise a filter that works in one path silently fails
in another.
