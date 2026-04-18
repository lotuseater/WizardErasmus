# Memory Implementation Status — 2026-04-16

## Scope

Read-only gap analysis comparing the consolidated recommendation set from
`research/Memory_Findings.md` and `research/Memory_Cache_Audit_2026_04_15.md`
against the current `src/mcp/` implementation. Every recommendation is
classified as **IMPLEMENTED**, **PARTIAL**, or **MISSING** with a
`src/mcp/<file>:<line>` citation.

## Constraints

- Read-only. No tests run. No code changes.
- Worker-2 owns verification and implementation.
- No duplication of Cognos cross-reference reads (patterns quoted from source docs only).
- Exit criterion: a single table with every recommendation classified, plus
  per-item rationale, gap summary, and priority-ordered pending list.

## Source Documents

1. `research/Memory_Findings.md` (1562 lines) — full 18-finding audit
   (2026-04-15) with Erasmus/Fenrus/Worker-1/Worker-2 transcript and
   Phase 1/2/3 fix ordering. Worker-1's fix notes at lines 1491–1562.
2. `research/Memory_Cache_Audit_2026_04_15.md` (195 lines) — unified
   synthesis. Section 7 ("Prioritized Next Steps") contains the pending
   work list. Lists top 4 Cognos patterns to port.

---

## Primary Deliverable: Classification Table

| #  | Recommendation                                                    | Source Doc : Section                             | Status       | Evidence (`src/mcp/<file>:<line>`)                              | Notes                                                                 |
|----|-------------------------------------------------------------------|--------------------------------------------------|--------------|------------------------------------------------------------------|-----------------------------------------------------------------------|
| 1  | `recall_procedure` delegates to `find_matching_pattern`           | Findings : Phase 1 wiring                        | IMPLEMENTED  | `wizard_db.py:2335`, `wizard_mcp_server.py:5315`                 | Defensive `_parse_steps` double-decode present.                       |
| 2  | `session_start` seeds self-knowledge (Cognos port)                | Findings : Phase 1 ; Cache Audit §7 item 3       | IMPLEMENTED  | `wizard_mcp_server.py:2943,3581`                                 | `_seed_self_knowledge()` called inside session_start workflow.        |
| 3  | `session_start` clears working memory                             | Findings : Phase 1                               | IMPLEMENTED  | `wizard_mcp_server.py:3574`                                      | `wm_clear_all()` first step of workflow.                              |
| 4  | `session_start` runs `find_matching_pattern(task)`                | Findings : Phase 1                               | IMPLEMENTED  | `wizard_mcp_server.py:3615`                                      | Pattern match happens after seeding.                                  |
| 5  | `trace_logger_hook` deprecated                                    | Findings : Phase 1 ; Cache Audit bug B           | IMPLEMENTED  | `hooks/trace_logger_hook.py:2`                                   | `"""DEPRECATED — PostToolUse trace-logging hook.`                     |
| 6  | `record_procedure` parses `steps` as JSON                         | Findings : Phase 1 fix                           | IMPLEMENTED  | `wizard_mcp_server.py:5278`                                      | `json.loads(steps)` inside tool body.                                 |
| 7  | `recall_procedure` handles double-encoded steps defensively       | Findings : Phase 1 fix                           | IMPLEMENTED  | `wizard_mcp_server.py:5315`                                      | `_parse_steps()` double-decodes string-of-JSON-string.                |
| 8  | PreToolUse/PostToolUse matchers include MCP memory tools          | Cache Audit §7 item 1 ("NEEDS APPROVAL")         | IMPLEMENTED  | `~/.claude/settings.json:151,203`                                | Matcher now covers `mcp__wizard__project_detect`, Serena tools.       |
| 9  | `invalidate_by_dir` targeted cache invalidation                   | Cache Audit §5 ; Findings : Phase 2              | IMPLEMENTED  | `tool_cache.py:431`                                              | Parses `canonical_input.path`; narrows scope of evict.                |
| 10 | `invalidate_by_project` project-wide purge                        | Cache Audit §5                                   | IMPLEMENTED  | `tool_cache.py:397`                                              | Used for project switch / cross-session cleanup.                      |
| 11 | LRU eviction with sane thresholds                                 | Findings : Phase 2 ; Cache Audit bug A           | IMPLEMENTED  | `tool_cache.py:492`                                              | `_EVICT_THRESHOLD=5000`, `_EVICT_RATIO=0.20`.                         |
| 12 | Zero-hit cleanup (stale entries removed)                          | Findings : Phase 2                               | IMPLEMENTED  | `tool_cache.py:492`                                              | `_EVICT_ZERO_HIT_DAYS=7` controls TTL for never-hit rows.             |
| 13 | Shared cache config extracted to module                           | Findings : Phase 2                               | IMPLEMENTED  | `hooks/cache_config.py`                                          | File exists; hooks and server import from one source.                 |
| 14 | `PRAGMA incremental_vacuum` after eviction                        | Cache Audit §5                                   | IMPLEMENTED  | `tool_cache.py:517`                                              | Reclaims pages after delete.                                          |
| 15 | Usage-aware decay formula (Cognos)                                | Cache Audit §6 ; Findings : Phase 3              | IMPLEMENTED  | `wizard_db.py:1497`                                              | `retention = exp(-(age*dr)/(1+log1p(uc)))`.                           |
| 16 | Freshness = `max(cognos_retention, ebbinghaus)`                   | Cache Audit §6                                   | IMPLEMENTED  | `wizard_db.py:826`                                               | `_freshness_score()` combines both curves.                            |
| 17 | Bigram phrase-matching score                                      | Cache Audit §6                                   | IMPLEMENTED  | `wizard_db.py:848`                                               | `_bigram_score()` → matching_bigrams/query_bigrams.                   |
| 18 | Jaccard auto-linking threshold ≥ 0.22, ≤ 5 edges                  | Findings : Phase 3                               | IMPLEMENTED  | `wizard_db.py:3047,3098,3109`                                    | `discover_implicit_associations` caps edges per-node.                 |
| 19 | Epistemic status column (`believed/known/superseded/disproven`)   | Findings : Phase 3                               | IMPLEMENTED  | `wizard_db.py:460-472` (col at `:461`)                           | Migrated; surfaced in `validate_memory`, `memory_revise`.             |
| 20 | `last_decayed_at` column                                          | Findings : Phase 3                               | IMPLEMENTED  | `wizard_db.py:468`                                               | Used by decay loop to avoid double-decay.                             |
| 21 | `strength` / `ease_factor` schema (SM-2)                          | Findings : Phase 3                               | IMPLEMENTED  | `wizard_db.py:463-466`                                           | Fed by `schedule_review`, `spaced_review`.                            |
| 22 | Self-knowledge seeding (Cognos port)                              | Cache Audit top-4 Cognos patterns                | IMPLEMENTED  | `wizard_mcp_server.py:2943`                                      | Seeds tool/project/anti-pattern memories at session_start.            |
| 23 | Kalman `evidence_fusion` tool                                     | Cache Audit top-4 Cognos patterns                | IMPLEMENTED  | `wizard_mcp_server.py:3138,3152`                                 | 5-line Kalman update; exposed as `evidence_fusion`.                   |
| 24 | Action risk with harm aversion (Cognos port)                      | Cache Audit top-4 Cognos patterns                | IMPLEMENTED  | `wizard_mcp_server.py:3222`                                      | `expected_utility = success − 1.2·harm`; blocks destructive ops.      |
| 25 | Spreading activation fires during recall                          | Findings : Phase 3                               | IMPLEMENTED  | `wizard_mcp_server.py:2380`                                      | Runs inside `recall_memories` path.                                   |
| 26 | TF-IDF reranker in recall                                         | Findings : Phase 3                               | PARTIAL      | `wizard_mcp_server.py:2403`, `wizard_db.py:4705`                 | Applied post-recall only; not in primary Tier 1 scoring.              |
| 27 | Tier 1 RRF score normalization                                    | Cache Audit §7 item "Tier 1 normalization"       | MISSING      | `wizard_db.py:1062` (raw RRF used: `rrf*0.62 + conf*0.08`)       | Cache Audit bug B "partial fix" only lowered test threshold.          |
| 28 | Low-signal token stripping in `recall_memories` tokenization      | Cache Audit §7                                   | MISSING      | `wizard_mcp_server.py:5093`                                      | `stopwords` filter lives only in `multi_hypothesis._terms()`.         |
| 29 | `source_trust` bonus in scoring                                   | Cache Audit §7                                   | MISSING      | `wizard_db.py:1062` (no `source_trust` column, no column bonus)  | No schema column at `:460-472`; no bonus term in `score = …`.         |
| 30 | Beta-distribution belief engine (Cognos `probability.cpp:83-110`) | Cache Audit top-4 Cognos patterns ; §7           | MISSING      | `wizard_db.py:460-472` (no `alpha`/`beta` columns)               | `bayesian_confidence` still uses additive db model (:4966).           |
| 31 | Kalman fusion wired into `multi_hypothesis`                       | Cache Audit §7                                   | MISSING      | `wizard_mcp_server.py:5087`                                      | `multi_hypothesis` uses additive db; Kalman only in `evidence_fusion`. |
| 32 | 2-pass neighbor-support reranking                                 | Cache Audit §7                                   | MISSING      | —                                                                | No neighbor-graph pass in `recall_memories`.                          |
| 33 | Per-memory-type decay rate defaults                               | Cache Audit §7                                   | MISSING      | `wizard_db.py:1497` (single `dr` for all types)                  | Usage-aware term present but type-specific `dr` absent.               |
| 34 | `score_breakdown` struct returned with results                    | Cache Audit §7                                   | MISSING      | `wizard_db.py:1062`                                              | Final score opaque; no per-component breakdown surfaced.              |
| 35 | Query-intent detection (factual vs strategic vs hybrid)           | Cache Audit §7                                   | MISSING      | —                                                                | No router; `recall_memories` treats all queries uniformly.            |
| 36 | Blackboard pattern for evidence accumulation                      | Cache Audit §7                                   | MISSING      | —                                                                | Working memory exists but no formal gather/fuse/decide phases.        |
| 37 | PostToolUse auto-save of episodic memory                          | Cache Audit §7                                   | MISSING      | `~/.claude/settings.json:203`                                    | Matcher updated but no handler saves outcomes as episodic.            |

---

## Per-Recommendation Detail

### IMPLEMENTED

**#1 `recall_procedure` → `find_matching_pattern`.**
`wizard_db.py:2335` is the DB-level recall entry; `wizard_mcp_server.py:5315`
exposes the MCP tool. The server tool wraps DB results with a defensive
`_parse_steps()` to survive the historical double-encoding bug (Findings Phase 1).

**#2 Self-knowledge seeding at session_start.**
`_seed_self_knowledge()` defined at `wizard_mcp_server.py:2943` (Cognos port of
`self_knowledge.cpp:120-380`); called from the session_start workflow at
`wizard_mcp_server.py:3581`. Seeds tool, project, and anti-pattern memories —
cold-start elimination as promised by Cache Audit top-4 patterns.

**#3 Working memory cleared at session_start.**
`wm_clear_all()` is the very first call in the session_start workflow
(`wizard_mcp_server.py:3574`), ahead of seeding and pattern match.

**#4 Pattern match on task at session_start.**
`find_matching_pattern(task)` runs at `wizard_mcp_server.py:3615`, after
seeding, so the task is matched against freshly loaded procedures.

**#5 `trace_logger_hook` deprecated.**
Line 2 of `hooks/trace_logger_hook.py` reads
`"""DEPRECATED — PostToolUse trace-logging hook.` — the marker Findings Phase 1
called for is in place.

**#6 `record_procedure` parses `steps` as JSON.**
`wizard_mcp_server.py:5278` performs `json.loads(steps)` inside the tool body,
fixing the historical issue where the string payload was stored verbatim.

**#7 `recall_procedure` defensively double-decodes.**
`_parse_steps()` inside `tool_recall_procedure` at `wizard_mcp_server.py:5315`
handles both "string of JSON" and "string of JSON string" cases.

**#8 Hook matchers cover MCP tools.**
`~/.claude/settings.json:151` (PreToolUse) and `:203` (PostToolUse) both list
`Read|Grep|Glob|Bash|mcp__wizard__project_detect|mcp__plugin_serena_serena__find_symbol|mcp__plugin_serena_serena__get_symbols_overview`.
Cache Audit flagged this as the single "NEEDS APPROVAL" item; it is now applied.

**#9 `invalidate_by_dir`.**
`tool_cache.py:431` parses `canonical_input.path` and evicts scoped to that
directory — the narrowing Cache Audit §5 requested to avoid wholesale purges.

**#10 `invalidate_by_project`.**
`tool_cache.py:397` handles project-level purge when the user switches context
or force-clears.

**#11 LRU eviction thresholds.**
`_maybe_evict()` at `tool_cache.py:492` with `_EVICT_THRESHOLD=5000` rows and
`_EVICT_RATIO=0.20` — evicts 20 % oldest once the cache exceeds 5 k entries.

**#12 Zero-hit cleanup.**
Same function, `_EVICT_ZERO_HIT_DAYS=7`. Rows that were never hit after 7 days
are dropped regardless of LRU position.

**#13 Shared cache config.**
`hooks/cache_config.py` exists; hooks and server import the same constants so
thresholds cannot drift between callers.

**#14 Incremental vacuum.**
`tool_cache.py:517` runs `PRAGMA incremental_vacuum` after eviction, reclaiming
deleted pages.

**#15 Usage-aware decay (Cognos).**
`wizard_db.py:1497`:
`retention = math.exp(-(age_days * dr) / (1 + math.log1p(uc)))`. Usage count
(`uc`) dampens the exponential decay — high-use memories decay more slowly.

**#16 Freshness combines Cognos & Ebbinghaus.**
`_freshness_score()` at `wizard_db.py:826` returns `max(cognos, ebbinghaus)` —
whichever curve is more favorable to retention (formula body at `:842,:845`).

**#17 Bigram phrase score.**
`_bigram_score()` at `wizard_db.py:848` counts `matching_bigrams / query_bigrams`
for phrase-sensitive ranking.

**#18 Jaccard auto-linking.**
`discover_implicit_associations` at `wizard_db.py:3047`; threshold `≥ 0.22` at
`:3098`; 5-edge cap at `:3109`.

**#19 Epistemic status.**
Migration block at `wizard_db.py:460-472` adds `epistemic_status` column at
`:461`; wired into `validate_memory` (promote to `known`) and `memory_revise`
(mark `superseded`).

**#20 `last_decayed_at` column.**
Same migration block, line `wizard_db.py:468`. Decay loop at `:1485` uses it to
skip rows already decayed this cycle.

**#21 SM-2 scheduling columns.**
`strength` (`:463`), `ease_factor` (`:464`), `review_interval` (`:465`),
`next_review` (`:466`) added in the same migration. Used by `spaced_review` and
`schedule_review`.

**#22 Self-knowledge seeding (Cognos port).** — see #2.

**#23 Kalman `evidence_fusion` tool.**
`_kalman_update()` at `wizard_mcp_server.py:3138` — 5-line Kalman update.
Exposed as MCP tool at `:3152`.

**#24 Action risk with harm aversion.**
`assess_action()` at `wizard_mcp_server.py:3222` computes
`expected_utility = success − 1.2·harm`; destructive keywords add to `harm`,
missing preconditions subtract from `success`.

**#25 Spreading activation during recall.**
`wizard_mcp_server.py:2380` runs spreading activation automatically inside the
recall path — confirmed by grep of the server recall wrapper.

### PARTIAL

**#26 TF-IDF reranker.**
`tfidf_score_memories` at `wizard_db.py:4705` computes `IDF = log(N/df)`.
`wizard_mcp_server.py:2403` applies it as a **post-recall reranker**. Primary
Tier 1 scoring at `wizard_db.py:1062` is `rrf*0.62 + conf*0.08` weighted by
freshness — TF-IDF is not in the initial ranking. Cache Audit §7 asks for it in
primary scoring; current state is "reranker only," hence PARTIAL.

### MISSING

**#27 Tier 1 RRF normalization.**
`wizard_db.py:1062` still uses raw RRF: `score = (rrf * 0.62 + conf * 0.08) * max(freshness, 0.05)`.
Cache Audit bug B's "partial fix" only lowered the flakiness threshold in the
test; normalization of RRF against `1/(k+rank)` max was not applied.

**#28 Low-signal token stripping in recall tokenization.**
The `stopwords` set at `wizard_mcp_server.py:5093` is scoped to
`multi_hypothesis._terms()` only. `recall_memories` tokenization in
`wizard_db.py` does not filter common words before feeding FTS5 / bigram
scoring, so high-frequency terms dilute similarity.

**#29 Source-trust bonus.**
No `source_trust` column in the migration block at `wizard_db.py:460-472`. No
`source_trust` term in the scoring expression at `:1062`. Cache Audit §7 called
for both. MISSING end-to-end.

**#30 Beta-distribution belief engine.**
No `alpha`/`beta` columns in schema (`wizard_db.py:460-472`).
`tool_bayesian_confidence` at `wizard_mcp_server.py:4966` still uses the
additive-decibel model, not Beta(α,β) reinforce as in Cognos
`probability.cpp:83-110`.

**#31 Kalman into `multi_hypothesis`.**
`tool_multi_hypothesis` at `wizard_mcp_server.py:5087` uses additive db
summation over evidence. Kalman is only invoked by the standalone
`evidence_fusion` tool. The two reasoning paths are not unified.

**#32 2-pass neighbor-support reranking.**
No code path re-ranks Tier 1 survivors by their neighbors' scores. Would require
a second pass over the knowledge graph after primary retrieval.

**#33 Per-memory-type decay rate.**
`wizard_db.py:1497` uses a single `dr` value across all memory types
(EPISODIC/SEMANTIC/PROCEDURAL/ASSOCIATIVE). Cache Audit §7 asks for defaults
differentiated by type (procedural decays slower than episodic, etc.).

**#34 Score breakdown in results.**
The final score at `wizard_db.py:1062` is returned as a single scalar.
No structured `{rrf, freshness, conf, bigram, tfidf}` breakdown surfaces to
callers, preventing post-hoc analysis of why a result ranked where it did.

**#35 Query-intent detection.**
No router classifies incoming queries as factual / strategic / hybrid (per the
CLAUDE.md grounding-mode selection protocol). `recall_memories` treats all
queries uniformly. Adding a lightweight intent classifier is the prerequisite
for differential recall strategies.

**#36 Blackboard pattern.**
Working memory exists (`working_memory_load`, `working_memory_get`,
`working_memory_clear`) but there is no formalized Gather → Fuse → Decide cycle
as described in the Cognos Blackboard pattern. Evidence cards are stored but
fusion is ad-hoc per tool.

**#37 PostToolUse auto-save episodic.**
`~/.claude/settings.json:203` lists the matcher, but no handler on the Python
side extracts tool outcomes and stores them as episodic memories. The hook
fires; the save does not happen.

---

## Gap Summary

| Status       | Count |
|--------------|-------|
| IMPLEMENTED  | 25    |
| PARTIAL      | 1     |
| MISSING      | 11    |
| **Total**    | **37** |

### MISSING / PARTIAL Items — Priority Order

Priority derived from (a) impact on recall quality, (b) Cache Audit §7 ordering,
(c) prerequisite-depth (some items unblock others).

**High priority**
1. **#27 Tier 1 RRF normalization** — raw-RRF scoring interacts badly with
   variable corpus sizes; fixing unblocks reliable threshold tuning.
2. **#28 Low-signal token stripping** — cheap change, broad quality win, no new
   schema required.
3. **#26 TF-IDF into primary scoring (PARTIAL → promote)** — reranker already
   exists; move it into the Tier 1 formula next to RRF and confidence.

**Medium priority**
4. **#30 Beta belief engine** — biggest Cognos port still outstanding; requires
   `alpha`/`beta` columns and rewrite of `bayesian_confidence`. Blocks #31.
5. **#31 Kalman into `multi_hypothesis`** — after #30, unify the three
   confidence paths (additive-db, Beta, Kalman) so reasoning tools agree.
6. **#29 Source-trust bonus** — needs migration + scoring edit; modest.
7. **#33 Per-memory-type decay rates** — one-line change per type default,
   meaningful curve differentiation.

**Low priority / research**
8. **#34 Score breakdown struct** — debuggability, not correctness.
9. **#32 2-pass neighbor reranking** — meaningful only once #26/#27 settle.
10. **#37 PostToolUse auto-save episodic** — matcher is live but write-path
    missing; useful once episodic decay curves stabilize.
11. **#35 Query-intent detection** — requires classifier choice; research task.
12. **#36 Blackboard pattern** — architectural refactor; defer until the
    scoring floor (items 1-3) is settled.

---

## Footer

No code changes made. No tests executed. Worker-2 owns implementation and
verification.

`wizard_db.py` citations re-verified 2026-04-17 (file grew ~91 lines after the
initial survey; all `wizard_mcp_server.py` cites unchanged).
