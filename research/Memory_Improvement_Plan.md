# Memory & Cache Improvement Plan

Based on findings from `Memory_Findings.md` (2026-04-15 Team App audit).
All line numbers verified against current source on 2026-04-15.

---

## Executive Summary

The memory system is architecturally broken: **all memory tables have 0 rows** despite
2,468 tool calls logged. The cache system works but underperforms at **12% hit rate**
(target 70%). The root cause is that `cognitive_pulse` fires 1,223 times but the model
ignores 100% of its advisory recommendations — no downstream memory tools ever get called.

This plan addresses three layers:
1. **Phase 1 — Fix wiring bugs** (broken methods, missing calls)
2. **Phase 2 — Fix cache performance** (invalidation, eviction, dead code)
3. **Phase 3 — Port Cognos scoring** (decay, retrieval, auto-linking)

Total: 17 changes across 8 files. Estimated effort: 2-3 days.

---

## Phase 1: Fix Memory Wiring (Critical)

These fixes address why memory tables are empty and the learning loop is broken.

### 1.1 Implement `recall_procedure()` in wizard_db.py

**Bug**: `wizard_mcp_server.py:5817` (`smart_build`) and `:6040` (`error_diagnosis`)
call `db().recall_procedure()`, but **no such method exists** in `wizard_db.py`.
Both calls are wrapped in bare `except Exception`, so the `AttributeError` is silently
swallowed. The ACT-R compilation loop records procedures but never recalls them.

**Existing alternative**: `find_matching_pattern()` at `wizard_db.py:2096` does exactly
what `recall_procedure` should do — searches `production_patterns` by step prefix.

**Fix**: Add a `recall_procedure(query, ...)` method to `WizardDB` that delegates to
`find_matching_pattern`. Wire the MCP tool `tool_recall_procedure` (`:4882`) to use it.

**Files**: `src/mcp/wizard_db.py`
**Effort**: 30 min
**Impact**: Unblocks the entire ACT-R learning loop

### 1.2 Wire `recall_procedure` into session_start workflow

**Bug**: `wizard_mcp_server.py:3186-3188` counts compiled patterns (`len(compiled)`)
but **never searches for task-relevant procedures**. Users who `record_procedure` after
successful fixes never benefit from automatic recall on the next session.

**Fix**: When `task` is provided to session_start, call `find_matching_pattern(task)`
and surface matching procedures in the result dict.

**Files**: `src/mcp/wizard_mcp_server.py`
**Effort**: 15 min
**Impact**: Compiled procedures get surfaced automatically at session start

### 1.3 Add `wm_clear` to session_start

**Bug**: `wm_clear()` exists at `wizard_db.py:1665` but is never called from any
workflow. Stale working memory from a previous session persists and gets injected into
cognitive_pulse context, potentially confusing the model about a different task.

**Fix**: Add `wm_clear(session_id)` call at the beginning of the `session_start`
workflow in `wizard_mcp_server.py`.

**Files**: `src/mcp/wizard_mcp_server.py`
**Effort**: 5 min
**Impact**: Prevents stale cross-session context pollution

### 1.4 Consolidate trace_logger_hook into wizard_state.db

**Status**: `trace_logger_hook.py` (177 lines) IS registered in
`.claude/settings.local.json:15` as a project-scoped PostToolUse hook with wildcard
matcher — it fires on every tool call in this project. It also has 36 passing tests
in `tests/test_trace_logger.py`. It is NOT dead code.

However, it writes JSONL files under `data/tool_traces/` while `wizard_state.db` has
a parallel `tool_usage_log` table (2,468 rows) tracking the same events via a different
path. This is genuine duplication — two stores, two schemas, neither reads the other.

**Fix**: Modify `trace_logger_hook.py` to write its richer per-call data
(`estimated_tokens`, `args_hash`, `sequence_num`, repetition detection) into
`wizard_state.db`'s `tool_usage_log` table via ALTER TABLE migration, instead of
flat JSONL files. Keep the hook registered. Drop JSONL file output once the DB path
is verified.

**Files**: `src/mcp/hooks/trace_logger_hook.py`, `src/mcp/wizard_db.py` (migration)
**Effort**: 3 hrs
**Impact**: Single source of truth for tool usage telemetry

---

## Phase 2: Fix Cache Performance (High)

Current: 12% hit rate. Goal: 40%+ within a week of deployment.

### 2.1 Fix MCP tool cache dead code

**Bug**: `pretool_cache_hook.py` and `posttool_cache_hook.py` define `_MCP_CACHEABLE`
with 3 MCP tools (`project_detect`, `find_symbol`, `get_symbols_overview`), but the
`settings.json` matchers at lines 151 and 203 only route `Read|Grep|Glob|Bash`.
MCP tool names never match the regex, so the hooks never fire for them.

**Fix**: Extend both PreToolUse and PostToolUse matchers in `~/.claude/settings.json`:
```
"matcher": "Read|Grep|Glob|Bash|mcp__wizard__project_detect|mcp__plugin_serena_serena__find_symbol|mcp__plugin_serena_serena__get_symbols_overview"
```

**Files**: User's `~/.claude/settings.json` (lines 151, 203)
**Effort**: 5 min
**Impact**: MCP caching goes from dead code to live

### 2.2 Narrow Grep/Glob invalidation scope

**Bug**: `edit_invalidate_hook.py` purges ALL Grep/Glob/Bash entries in a project
directory on ANY single file edit. During active development, edits happen constantly,
so Grep/Glob cache entries are perpetually wiped before reuse. Result: **0% hit rate**
on both Grep (0/36) and Glob (0/12).

**Fix**: Instead of purging all Grep/Glob entries project-wide, only purge entries
whose `canonical_input` contains the edited file's parent directory. A Grep searching
`src/mcp/hooks/` should survive when editing `src/mcp/wizard_db.py`.

Implementation approach:
1. Parse `edited_path` from the tool input
2. Compute `edited_dir = os.path.dirname(edited_path)`
3. For Grep/Glob entries, check if their stored `path` argument overlaps with `edited_dir`
4. Only purge overlapping entries; leave non-overlapping ones intact
5. Keep the full-project purge as fallback when the Grep/Glob has no explicit `path`

**Files**: `src/mcp/hooks/edit_invalidate_hook.py`
**Effort**: 2 hrs
**Impact**: Biggest single improvement to cache hit rate

### 2.3 Increase Grep/Glob TTLs

**Current**: Glob TTL = 120s, Grep TTL = 300s.
**Problem**: If Claude re-reads 5 minutes later, the entry is already gone.

**Fix**: In `posttool_cache_hook.py`, increase:
- Glob TTL: 120s -> 300s
- Grep TTL: 300s -> 600s

**Files**: `src/mcp/hooks/posttool_cache_hook.py`
**Effort**: 5 min
**Impact**: Entries survive long enough to be re-hit within a session

### 2.4 Add LRU eviction to tool_cache.py

**Bug**: The only storage bound is `PRAGMA max_page_count=8192` (~512 MB). When hit,
SQLite INSERT fails silently (fail-open design). There is no LRU pruning, no age-based
cleanup, no periodic vacuum. `clear()` exists but is never called automatically.

**Fix**: Add `_maybe_evict()` in the `put()` path:
```python
def _maybe_evict(self, conn):
    count = conn.execute("SELECT COUNT(*) FROM tool_cache").fetchone()[0]
    if count < 5000:
        return
    cutoff = conn.execute(
        "SELECT last_hit_at FROM tool_cache ORDER BY last_hit_at DESC LIMIT 1 OFFSET ?",
        (int(count * 0.8),)
    ).fetchone()
    if cutoff:
        conn.execute("DELETE FROM tool_cache WHERE last_hit_at <= ?", (cutoff[0],))
```

Also add a periodic `PRAGMA incremental_vacuum` after eviction.

**Files**: `src/mcp/tool_cache.py`
**Effort**: 2 hrs
**Impact**: Prevents silent 512 MB crash wall

### 2.5 Extract shared config into cache_config.py

**Bug**: `_BASH_WHITELIST`, `_BASH_WHITELIST_EXACT`, `_BASH_DANGEROUS_SUBSTR`,
`_MCP_CACHEABLE`, `_classify_bash()`, `_describe_input()`, and `_log()` are
copy-pasted between `pretool_cache_hook.py` (238 lines) and `posttool_cache_hook.py`
(254 lines). If someone adds a cacheable command to one but not the other, pre and
post silently diverge.

**Fix**: Create `src/mcp/hooks/cache_config.py` with all shared constants and
functions. Both hooks import from it. Both already do
`sys.path.insert(0, str(_HERE.parent))` so a sibling import works.

**Files**: New `src/mcp/hooks/cache_config.py`, edit `pretool_cache_hook.py`,
edit `posttool_cache_hook.py`
**Effort**: 1 hr
**Impact**: Prevents pre/post divergence on whitelist changes

### 2.6 Add access-frequency-based stale entry cleanup

**Bug**: TTL expiry is lazy — entries only deleted when `get()` queries them.
Entries never queried again sit in the DB forever (until the 512 MB crash).

**Fix**: In the `_maybe_evict()` sweep (from 2.4), also delete entries where
`hit_count == 0` AND `created_at` is older than 7 days. This removes one-shot
entries that were cached but never re-hit.

**Files**: `src/mcp/tool_cache.py`
**Effort**: 15 min (extends 2.4)
**Impact**: Keeps the cache lean with high-value entries

---

## Phase 3: Port Cognos Scoring Improvements (Medium)

These improvements matter once Phase 1 populates the memory tables.

### 3.1 Usage-aware decay formula

**Current** (`wizard_db.py:1313`):
```python
retention = math.exp(-age_days / max(strength, 0.1))
```

**Problem**: Ignores `use_count` entirely. A memory accessed 50 times decays at the
same rate as one accessed once if their `strength` values are equal.

**Cognos formula** (`knowledge_base.cpp:1207-1226`):
```python
retention = math.exp(-(age_days * decay_rate) / (1 + math.log1p(use_count)))
```

The `log1p(use_count)` denominator slows decay proportionally to usage frequency.
Frequently-used memories naturally resist forgetting.

**Fix**: Replace the decay formula in `decay_memories()`. Use `use_count` from the
existing schema column. Default `decay_rate` to `1.0 / max(strength, 0.1)` for
backward compatibility.

**Files**: `src/mcp/wizard_db.py` (line ~1313)
**Effort**: 30 min
**Impact**: Frequently-accessed memories persist longer

### 3.2 Fix confidence coefficient in Tier 1 retrieval

**Current** (`wizard_db.py:951`):
```python
score = (rrf * 0.7 + m.get("confidence", 0.5) * 0.01) * max(freshness, 0.05)
```

**Problem**: Confidence contributes 0.01 weight — effectively nothing. A memory with
confidence 1.0 scores 0.01 more than one with confidence 0.0. Cognos uses 0.08 weight.

**Fix**: Change `0.01` to `0.08` and rebalance RRF to `0.62`:
```python
score = (rrf * 0.62 + m.get("confidence", 0.5) * 0.08) * max(freshness, 0.05)
```

Also fix the binary use_count bonus (line 952):
```python
# Before: if m.get("use_count", 0) > 5: score += 0.001
# After:
use_count = m.get("use_count", 0)
if use_count > 0:
    score += math.log1p(use_count) / math.log(8) * 0.04
```

**Files**: `src/mcp/wizard_db.py` (lines ~951-953)
**Effort**: 15 min
**Impact**: Confidence and usage frequency become meaningful retrieval signals

### 3.3 Add truth_status scoring penalties

**Current**: Memories with `epistemic_status` of `disproven` or `superseded` are
hard-filtered out of results (`wizard_db.py:825`). No nuance — they're invisible.

**Cognos approach** (`knowledge_base.cpp:675-678`): Superseded memories score at 70%,
contradicted at 50%. They still appear in results with reduced rank, providing context
about how understanding evolved.

**Fix**: Remove the hard filter. Instead, apply multiplicative penalties in the scoring
block:
```python
status = m.get("epistemic_status", "believed")
if status == "superseded":
    score *= 0.70
elif status in ("disproven", "contradicted"):
    score *= 0.50
```

**Files**: `src/mcp/wizard_db.py`
**Effort**: 15 min
**Impact**: Superseded memories provide evolution context instead of vanishing

### 3.4 Add Jaccard minimum threshold to auto-linking

**Current**: `discover_implicit_associations()` at `wizard_db.py:2836` uses
`shared >= 2` as the linking threshold with no Jaccard minimum and no edge cap.

**Cognos approach** (`knowledge_base.cpp:1605-1695`): Requires Jaccard overlap >= 0.22
and caps at 5 new edges per memory.

**Problem**: The current threshold creates spurious links between memories that share
common words (e.g., "build", "error", "file") but are semantically unrelated.

**Fix**: Add Jaccard check and edge cap:
```python
jaccard = len(shared) / len(union) if union else 0
if jaccard < 0.22:
    continue
# ... existing logic ...
# After creating edges, cap:
if new_edges >= 5:
    break
```

**Files**: `src/mcp/wizard_db.py` (line ~2836)
**Effort**: 10 min
**Impact**: Prevents spurious graph edges, improves graph quality

### 3.5 Add salience floor protection

**Cognos** (`knowledge_base.cpp:648`): High-confidence memories get reduced forgetting
penalty — `penalty -= 0.5 * min(confidence, 1.0)`.

**Fix**: In `_freshness_score()` or the Tier 1 scoring block, reduce the freshness
decay for high-confidence memories:
```python
if m.get("confidence", 0.5) > 0.8:
    freshness = max(freshness, 0.3)  # Floor: high-confidence memories never drop below 30%
```

**Files**: `src/mcp/wizard_db.py`
**Effort**: 10 min
**Impact**: Critical knowledge (procedures, security rules) won't be buried by age

### 3.6 Add `last_decayed_at` column to prevent compound decay

**Problem**: If `decay_memories()` runs multiple times in quick succession (e.g., two
cognitive_pulse hooks fire close together), the same memory gets its confidence reduced
multiple times. The hourly gate in `cognitive_pulse_hook.py` mitigates this, but there's
no per-memory protection.

**Cognos**: Each memory node has a `last_decayed_at` field. Decay is skipped if
`now - last_decayed_at < min_interval`.

**Fix**:
1. `ALTER TABLE structured_memory ADD COLUMN last_decayed_at INTEGER`
2. In `decay_memories()`, skip rows where `last_decayed_at > now - 3600000` (1 hour)
3. Update `last_decayed_at` after applying decay

**Files**: `src/mcp/wizard_db.py`
**Effort**: 30 min
**Impact**: Prevents compound decay on rapidly-accessed memories

---

## Phase 4: Additional Improvements (Backlog)

These are lower priority and can be addressed after Phases 1-3.

### 4.1 Expand Bash cache whitelist

Missing safe read-only commands: `find`, `wc`, `du`, `sqlite3 .schema`, `file`,
`stat`, `which`, `type`, `sha256sum`. These are commonly used by Claude Code but
currently miss the cache.

**Files**: `src/mcp/hooks/pretool_cache_hook.py`, `posttool_cache_hook.py`
(or `cache_config.py` after 2.5)
**Effort**: 30 min

### 4.2 Token savings for large cached reads

Currently `additionalContext` returns the full cached content. For files >10 KB,
return a truncated summary: first 200 lines + "... [X more lines, unchanged since
{timestamp}]". This saves tokens on re-reads.

**Files**: `src/mcp/hooks/pretool_cache_hook.py`
**Effort**: 2 hrs

### 4.3 Content hash for security-critical files

Add opt-in `sha256(content[:4096])` verification on `get()` for files where stale
data could cause security issues (`.env`, `settings.json`, security policies).

**Files**: `src/mcp/tool_cache.py`
**Effort**: 1 hr

### 4.4 Multi-signal retrieval scoring (Cognos 11-factor)

Full port of Cognos weighted scoring: lexical (0.20), dense (0.21), focus (0.12),
phrase (0.09), recency (0.08), trust (0.06), graph (0.07), usage (0.04),
confidence (0.08), visual (0.05), forgetting (-0.14).

This requires adding `source_trust` and `salience` columns, implementing bigram
phrase matching, and wiring graph proximity into the scoring path.

**Files**: `src/mcp/wizard_db.py`
**Effort**: 1 week

### 4.5 Kalman fusion for bayesian_confidence

Replace the additive decibel model in `bayesian_confidence` with proper Kalman
prior+measurement fusion from Cognos `evidence_fusion.cpp:18-113`.

**Files**: `src/mcp/wizard_db.py`
**Effort**: 3 days

---

## Commit Strategy

Group changes into logically connected commits:

1. **"Fix recall_procedure wiring + session_start improvements"**
   - 1.1: Implement `recall_procedure()` in wizard_db.py
   - 1.2: Wire into session_start workflow
   - 1.3: Add `wm_clear` to session_start

1b. **"Consolidate trace_logger into wizard_state.db"**
   - 1.4: Migrate trace_logger JSONL output to tool_usage_log table

2. **"Fix cache hook dead code, eviction, and invalidation"**
   - 2.1: Fix MCP matcher in settings.json
   - 2.2: Narrow Grep/Glob invalidation scope
   - 2.3: Increase Grep/Glob TTLs
   - 2.4 + 2.6: Add LRU eviction with frequency-based cleanup

3. **"Extract shared cache hook config"**
   - 2.5: Create cache_config.py, refactor both hooks

4. **"Port Cognos scoring improvements to memory retrieval"**
   - 3.1: Usage-aware decay formula
   - 3.2: Fix confidence coefficient + use_count scoring
   - 3.3: Truth_status penalties
   - 3.4: Jaccard threshold for auto-linking
   - 3.5: Salience floor protection
   - 3.6: `last_decayed_at` compound decay prevention

---

## Verification Plan

After each commit:
- Run `python -m pytest src/mcp/test_wizard_db.py -v` (memory/DB tests)
- Run `python -m pytest src/mcp/hooks/test_cache_hooks.py -v` (cache hook tests)
- Verify no import errors in modified hooks via dry-run

After all commits:
- Full test suite: `python -m pytest src/mcp/ -v`
- Cache stats baseline: record current `data/cache_stats.json` for before/after comparison
- Spot-check `recall_procedure` from MCP tool interface

---

## Risk Assessment

| Change | Risk | Mitigation |
|--------|------|------------|
| 1.1 recall_procedure | Low — adding missing method | Delegates to existing `find_matching_pattern` |
| 2.2 Narrow invalidation | Medium — could serve stale Grep results | Fallback to full-project purge when no explicit path |
| 2.4 LRU eviction | Low — only fires at >5000 entries | Conservative threshold, deletes by last_hit_at |
| 3.1 Decay formula change | Medium — changes confidence values for existing memories | Backward-compatible: defaults to current behavior when use_count=0 |
| 3.2 Confidence rebalance | Low — reweights existing signals | RRF still dominates, just less so |
| 3.3 Truth_status change | Low — shows more results, not fewer | Penalties still reduce rank |

---

## Findings Summary Table

| # | Finding | Phase | Severity | Effort |
|---|---------|-------|----------|--------|
| 1.1 | `recall_procedure()` missing — silent AttributeError | 1 | Critical | 30 min |
| 1.2 | session_start counts procedures, never recalls | 1 | High | 15 min |
| 1.3 | Working memory never cleared between sessions | 1 | Medium | 5 min |
| 1.4 | trace_logger JSONL duplicates wizard_state.db | 1 | High | 3 hrs |
| 2.1 | MCP tool cache matchers don't reach hooks | 2 | Critical | 5 min |
| 2.2 | Grep/Glob 0% hit rate (over-aggressive invalidation) | 2 | High | 2 hrs |
| 2.3 | TTLs too short for Grep/Glob | 2 | High | 5 min |
| 2.4 | No eviction policy (512 MB crash wall) | 2 | Critical | 2 hrs |
| 2.5 | Pre/post hook config duplication | 2 | High | 1 hr |
| 2.6 | Stale entries waste storage | 2 | Medium | 15 min |
| 3.1 | Decay ignores use_count | 3 | Medium | 30 min |
| 3.2 | Confidence coeff 0.01 is negligible | 3 | Medium | 15 min |
| 3.3 | Disproven memories hard-filtered not penalized | 3 | Medium | 15 min |
| 3.4 | Auto-linking has no Jaccard minimum | 3 | Medium | 10 min |
| 3.5 | No salience floor for critical knowledge | 3 | Low | 10 min |
| 3.6 | No compound decay prevention | 3 | Low | 30 min |
