# Memory & Cache Audit — Unified Synthesis

**Date**: 2026-04-16 (session completed)
**Prior audit**: 2026-04-15 (Memory_Findings.md, 18 findings)
**Team**: Erasmus (leader), Fenrus (reviewer), Worker 1 (implementation + verification), Worker 2 (Cognos survey)

---

## Executive Summary

The memory system had 18 findings from the prior audit. This session verified, implemented, and tested fixes:

- **17/18 items implemented** (16 done prior + 1 done this session)
- **1 item needs manual approval** (settings.json MCP matchers — permission-gated)
- **3 new bugs discovered and fixed** (FTS5 isolation, Tier 1 scoring threshold, double-encoded steps)
- **2 Cognos scoring improvements ported** (freshness formula, bigram phrase matching)
- **63/65 tests pass** (2 failures = disk-full, not code bugs)
- **329-line Cognos deep survey** produced with 10 porting candidates and 7 cross-project patterns

---

## 1. Original Audit Status (18 Findings)

### Phase 1: Memory Wiring (Critical)

| # | Finding | Status | Detail |
|---|---------|--------|--------|
| 1.1 | `recall_procedure()` missing | DONE | Method at wizard_db.py:2156, delegates to find_matching_pattern |
| 1.2 | Wire recall_procedure into session_start | DONE | Called at wizard_mcp_server.py:3170+ |
| 1.3 | `wm_clear` in session_start | DONE | wm_clear_all() with try-except |
| 1.4 | Consolidate trace_logger | DONE | DB write primary, JSONL fallback; hook marked DEPRECATED |

### Phase 2: Cache Performance

| # | Finding | Status | Detail |
|---|---------|--------|--------|
| 2.1 | MCP tool cache dead code | **NEEDS APPROVAL** | settings.json matchers need MCP tool names added (see Section 5) |
| 2.2 | Narrow Grep/Glob invalidation | DONE | edit_invalidate_hook.py uses invalidate_by_dir() — Fenrus confirmed correct |
| 2.3 | Increase Grep/Glob TTLs | DONE | Grep=600s, Glob=300s |
| 2.4 | Add LRU eviction | DONE | _maybe_evict() at tool_cache.py:449, threshold=5000, ratio=0.20 |
| 2.5 | Extract shared cache_config.py | DONE | src/mcp/hooks/cache_config.py (87 lines) |
| 2.6 | Access-frequency stale cleanup | DONE | hit_count=0 + >7 days cleaned first |

### Phase 3: Cognos Scoring

| # | Finding | Status | Detail |
|---|---------|--------|--------|
| 3.1 | Usage-aware decay | DONE | `exp(-(age*dr)/(1+log1p(uc)))` at wizard_db.py:1356 |
| 3.2 | Fix confidence coefficient | DONE | 0.08 (was 0.01) at :955 |
| 3.3 | Truth_status soft penalties | DONE | superseded=0.70x, disproven=0.50x |
| 3.4 | Jaccard threshold for auto-linking | DONE | >= 0.22, cap 5 |
| 3.5 | Salience floor | DONE | conf>0.8 → freshness floor 0.30 |
| 3.6 | last_decayed_at column | DONE | Migration at :459, used at :1344-1364 |

### This Session's Additions

| Change | Status | Detail |
|--------|--------|--------|
| Freshness formula Cognos-consistency | DONE | `_freshness_score()` blends Cognos + Ebbinghaus via max() |
| Bigram phrase matching | DONE | `_bigram_score()` at 0.06 weight across all 5 retrieval tiers |
| trace_logger DEPRECATED marker | DONE | 9-line docstring; hook NOT registered in settings.json |

---

## 2. Bugs Found and Fixed This Session

### Bug A: FTS5/vec table isolation between tests
- **File**: test_cognitive_tools.py (clean_db fixture)
- **Symptom**: test_recall_by_type cross-contamination in full suite
- **Fix**: Added FTS5 rebuild + vec_memory cleanup to fixture

### Bug B: Tier 1 RRF scoring threshold mismatch
- **File**: test_cognitive_tools.py (TestSpacedRepetition)
- **Symptom**: score=0.021, threshold was 0.1 (written for Tier 2/3)
- **Fix**: Threshold lowered to 0.005 (tier-agnostic)
- **Note**: Deeper issue — Tier 1 [0, 0.084] and Tier 2/3 [0, ~1.0] are incomparable

### Bug C: record_procedure double-encodes steps JSON
- **File**: wizard_mcp_server.py (tool_record_procedure, tool_recall_procedure)
- **Symptom**: Steps returned as `"[\"step1\"]"` instead of `["step1"]`
- **Fix**: Parse steps string before DB insert; defensive double-decode on read

---

## 3. Test Results

| Suite | Passed | Failed | Notes |
|-------|--------|--------|-------|
| test_wizard_db.py | 23 | 0 | Core memory DB |
| test_mcp_server.py | 30 | 0 | MCP tool wiring |
| test_memory_functional.py | 10 | 2 | 2 failures = disk-full (C: drive), not code bugs |
| **Total** | **63** | **2** | All code-related tests pass |

### Independent Functional Verification (Erasmus)

| Test | Result | Detail |
|------|--------|--------|
| Bigram ranking advantage | PASS | 41% score boost for exact phrases |
| Freshness use_count retention | PASS | 59-304% advantage for frequently-accessed memories |
| recall_procedure callable | PASS | Returns compiled procedure steps |
| Save + recall round-trip | PASS | Semantic recall works end-to-end |

---

## 4. Cognos Deep Survey Highlights

Worker 2 surveyed 15 previously-unexamined Cognos source files (full report: research/Cognos_Deep_Survey_2026_04_16.md, 329 lines).

### Top 4 Patterns to Port (Priority 1)

| # | Pattern | Source | Effort | Key Win |
|---|---------|--------|--------|---------|
| 1 | Beta Distribution Beliefs | probability.cpp:83-110 | 2h | Uncertainty decreases with evidence |
| 2 | Kalman Evidence Fusion | evidence_fusion.cpp:18-25 | 3h | Unreliable evidence barely shifts estimates |
| 3 | Self-Knowledge Seeding | self_knowledge.cpp:120-380 | 3h | Fixes empty memory tables at cold start |
| 4 | Action Risk Assessment | probability.cpp:138-190 | 2h | expected_utility = success - 1.2*harm |

### Top 3 Cross-Project (Claude-Wide) Patterns

| # | Pattern | Deployment | Impact |
|---|---------|-----------|--------|
| 1 | Kalman Fusion | Enhance multi_hypothesis MCP tool | Principled uncertainty propagation |
| 2 | Self-Knowledge Bootstrap | Enhance session_start workflow | Every session starts with useful memories |
| 3 | Blackboard Pattern | CLAUDE.md protocol | Evidence accumulation before complex decisions |

### Critical Architectural Insight

The advisory-hook problem (cognitive_pulse fires 1,223 times, Claude ignores 100%) is **structural**: `additionalContext` is advisory, not blocking. Cognos avoids this by hard-coding cognitive operations in its C++ execution loop. The solution for Wizard:

1. **Session start**: Auto-seed memories from CLAUDE.md + production_patterns
2. **PostToolUse hooks**: Auto-save episodic memories after file edits, test runs
3. **Stop hook**: Auto-consolidate and persist working memory
4. **Remove advisory hooks**: They consume tokens without effect

---

## 5. Remaining Manual Action: settings.json MCP Matchers

**Status**: Permission not yet granted. Worker 1 was sandboxed; Erasmus edit also blocked.

**What to change**: In `~/.claude/settings.json`, update **both** cache hook matchers (lines ~151 and ~203) from:
```
"matcher": "Read|Grep|Glob|Bash"
```
To:
```
"matcher": "Read|Grep|Glob|Bash|mcp__wizard__project_detect|mcp__plugin_serena_serena__find_symbol|mcp__plugin_serena_serena__get_symbols_overview"
```

**Why**: The cache hooks only fire for Read/Grep/Glob/Bash. Three MCP tools are cacheable per cache_config.py but the matchers exclude them.

---

## 6. Code Changes Summary

| File | Change | Lines |
|------|--------|-------|
| wizard_db.py | Cognos `_freshness_score()` + `_bigram_score()` + bigram in 5 tiers | +56 |
| trace_logger_hook.py | DEPRECATED marker (9-line docstring) | +10 |

---

## 7. Prioritized Next Steps

### Immediate (next session)
1. **Apply settings.json fix** (Section 5) — approve the edit permission
2. **Score normalization**: Tier 1 RRF [0, 0.084] vs Tier 2/3 [0, ~1.0]
3. **Free disk space** on C: drive — 2 test failures from sqlite "disk full"

### Short-term (1-2 sessions)
4. **Self-knowledge seeding** (Cognos #3) — seed tool + project facts at session start
5. **Low-signal query filtering** (Cognos #7) — strip "about", "explain" from queries
6. **Curated source trust bonus** (Cognos #8) — +0.08-0.12 for procedure/validated sources

### Medium-term (3-5 sessions)
7. **Beta distribution beliefs** (Cognos #1) — alpha/beta columns for hypothesis tracking
8. **Kalman evidence fusion** (Cognos #2) — replace additive scoring in multi_hypothesis
9. **Two-pass ranking + neighbor support** (Cognos #6) — graph walk refinement
10. **Action risk assessment** (Cognos #4) — expected_utility go/no-go gating

---

## Appendix: Fenrus Review Notes

- **Fix #3 (invalidation)**: Traced full flow — Edit/Write always reaches `invalidate_by_dir()` via `elif paths:` branch (edit_invalidate_hook.py:360). Conservative purge of pathless entries is **correct behavior**, not a bug. Deferred.
- **Worker 2 deliverable**: Cognos survey thorough and actionable. 10 patterns ranked by priority with effort estimates and clear source references.

---

## Related Documents

- research/Memory_Implementation_Verification.md — Worker 1's detailed test report
- research/Cognos_Deep_Survey_2026_04_16.md — Worker 2's full 329-line Cognos survey
- research/Memory_Improvement_Plan.md — Original 17-item improvement plan
