# Cognos Borrow Candidates — Concrete Port List

**Date**: 2026-04-16
**Author**: Worker-2 (per Fenrus supervision directive)
**Upstream survey**: `research/Cognos_Deep_Survey_2026_04_16.md` (329 lines, 15 files)
**Prior audit**: `research/Memory_Findings.md` + `research/Memory_Cache_Audit_2026_04_15.md`

## Purpose

Fenrus required that the Cognos arm of this task yield a concrete artifact — not just
exploration. This file is that artifact. Every row is a single porting candidate with:

1. Exact Cognos source location (`file:line`)
2. The exact behavior to port (not a summary)
3. Proposed Wizard Erasmus target (file + function + approximate line)
4. Current status (DONE / PENDING / DECIDED-NO)
5. Effort estimate
6. Concrete acceptance criterion

All Cognos paths are rooted at `C:/Users/Oleh/Documents/GitHub/Cognos/`.
All Wizard paths are rooted at `C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/`.

---

## Status Summary

| Status | Count |
|--------|-------|
| DONE (ported in prior sessions) | 6 |
| DONE (ported 2026-04-17, P4 / P5 / P6 / P2 / P8) | 5 |
| PENDING (recommended next work — P1, P3, P7) | 3 |
| DECIDED-NO (explored, not worth porting) | 3 |
| **Total candidates** | **17** |

_Count note (2026-04-17 synthesis close): prior versions of this table said 2
PENDING, but the body of §2 lists three (P1, P3, P7). Corrected above._

**2026-04-17 update (third pass — discovered during E2E verification)**:
**P8 (word-boundary negation in contradiction detector) now DONE.** Discovered
during the Fenrus-requested E2E test of P4: every save_memory call returned
spurious "may contradict 5 existing memories" warnings due to substring matching
("no" in "Cognos") and treating "no regressions" as a negation. Fixed with
word-boundary regex tokenizer + 24 positive-report phrase exclusions in
`src/mcp/wizard_db.py:30-90`. Verified live in MCP server (memory id=1200).

**2026-04-17 update (first pass)**: P4 (low-signal filter), P5 (curated source
bonus), and P6 (exact title match bonus) were ported and tested.
Helpers `_curated_source_bonus` and `_exact_title_match_bonus` added to
`src/mcp/wizard_db.py` and wired into all 5 scoring tiers in `recall_memories`
(Tier 1 RRF, Tier 2 vec scored, Tier 2 kw_rows, Tier 3 FTS5, Tier 3 LIKE).

**2026-04-17 update (second pass)**: **P2 (focus coverage split) now DONE.**
Helper `_focus_coverage(query_tokens, title, content, keywords)` added to
`src/mcp/wizard_db.py` (lines 926-946). Replaces the flat
`keyword_score = matches / len(query_words)` at three scoring sites:
Tier 2 mem_dicts (relevance blend), Tier 2 kw_rows (keyword+fts base),
Tier 3 LIKE fallback (content score). Metadata (title+keywords) weighted
**0.65**, content weighted **0.35** — matching Cognos
`knowledge_base.cpp:589-591`. Tests in
`test_cognitive_tools.py::TestCognosScoringPorts` now **12 cases** (added 4
for P2: helper metadata weighting, empty-query zero, keywords-as-metadata,
end-to-end title-beats-body). **352 tests pass across
`test_cognitive_tools.py`, `test_memory_functional.py`, and
`test_wizard_db.py` with zero regressions.**

---

## 1. DONE — Already Ported

These are confirmed present in Wizard Erasmus via grep/read verification. Listed for
traceability so future reviewers do not re-port them.

### D1. Kalman evidence fusion — `evidence_fusion.cpp:16-24`

- **Cognos source**: `src/orchestration/evidence_fusion.cpp:16-24` (the `kalman_update`
  function — 5 lines of math: `gain = prior_var / (prior_var + meas_var)`, estimate
  update, variance decay).
- **Wizard target**: `src/mcp/wizard_mcp_server.py:3135-3168` (`_kalman_update` + the
  `evidence_fusion` MCP tool at line 3152).
- **Verification**: `grep "KALMAN EVIDENCE FUSION" wizard_mcp_server.py` returns line
  3135 with the comment "ported from Cognos evidence_fusion.cpp".
- **Status**: DONE, no further work.

### D2. Action risk assessment — `probability.cpp:138-190`

- **Cognos source**: `src/core/probability.cpp:138-190` (`BeliefEngine::assess_action`)
  — builds `success_probability`, `harm_probability`, `expected_utility = success - 1.2 * harm`,
  keyword-based classification (destructive/deploy/read-only).
- **Wizard target**: `src/mcp/wizard_mcp_server.py:3222` (`def assess_action`).
  Integration: called from `confidence_check` at line 2902 ("Include action risk
  assessment (ported from Cognos BeliefEngine)").
- **Verification**: Test at `test_cognitive_tools.py:4154` ("Ported from Cognos
  probability.cpp BeliefEngine.assess_action").
- **Status**: DONE.

### D3. Self-knowledge seeding — `self_knowledge.cpp:120-380` + `reliable_knowledge.cpp:60-523`

- **Cognos source**: `src/training/self_knowledge.cpp:120` (`SelfKnowledgeSeeder::seed`)
  + `src/training/reliable_knowledge.cpp:60-523` (32 curated facts).
- **Wizard target**: `src/mcp/wizard_mcp_server.py:2943` (`_seed_self_knowledge`).
  Idempotent via working_memory flag `self_knowledge_seeded`. Seeds tools, project,
  anti-patterns.
- **Verification**: Tests at `test_cognitive_tools.py:4255-4334` (10 test cases).
- **Status**: DONE.

### D4. Bigram phrase matching — `knowledge_base.cpp:605-618`

- **Cognos source**: `src/memory/knowledge_base.cpp:605-618` (phrase matching loop,
  weight 0.09).
- **Wizard target**: `src/mcp/wizard_db.py:839` (`_bigram_score`). Applied at weight
  0.06 across 5 retrieval tiers (lines 996, 1091, 1118, 1163, 1202).
- **Status**: DONE.

### D5. Salience-aware decay — `knowledge_base.cpp:646-653`

- **Cognos source**: Forgetting penalty formula with salience floor at
  `knowledge_base.cpp:646-648` (`forgetting_penalty = max(0, penalty - 0.5 * salience)`).
- **Wizard target**: `src/mcp/wizard_db.py:1344-1364` (`_freshness_score` with
  salience floor, confidence>0.8 → floor 0.30).
- **Status**: DONE.

### D6. Truth-status soft penalties — `knowledge_base.cpp:649-679`

- **Cognos source**: `superseded` → `0.70x` total score, `contradicted` → `0.50x`
  (lines 675-679).
- **Wizard target**: `src/mcp/wizard_db.py:~955` (confidence coefficient 0.08, soft
  penalties applied to superseded/disproven).
- **Status**: DONE.

---

## 2. PENDING — Concrete Next Work

These are the recommended remaining ports, ranked by impact-per-effort. Each row is
actionable: the worker can open the named Cognos lines, read the logic, and paste a
port into the named Wizard target.

### P1. Beta-binomial belief tracking — `probability.cpp:56-81, 100-118`

- **Cognos source**: `src/core/probability.cpp:58-62` (init `alpha = p*10`,
  `beta = (1-p)*10`), `:78-118` (`BeliefEngine::reinforce` — adds `weighted_strength`
  to alpha on support, beta on contradiction; updates `probability = alpha / (alpha + beta)`).
- **Wizard target**: `src/mcp/wizard_mcp_server.py:4966` (`tool_bayesian_confidence`) —
  add `alpha`, `beta` fields to hypothesis tracking. Requires schema migration in
  `src/mcp/wizard_db.py` — add columns `hypothesis_alpha`, `hypothesis_beta` to the
  hypothesis_tracking table, or store in JSON blob.
- **Why port**: The additive-decibel model cannot capture uncertainty reduction.
  After 10 observations of a belief, the Beta posterior is much tighter than after 2
  — the current db model does not distinguish these.
- **Acceptance criterion**: `bayesian_confidence` returns a `posterior_variance` field
  that strictly decreases as `update_evidence` is called repeatedly on the same
  hypothesis with consistent evidence.
- **Effort**: 2h (2 columns + 15 lines of arithmetic + 1 test).

### P2. Focus coverage split — `knowledge_base.cpp:589-591` — **DONE 2026-04-17**

- **Cognos source**: `src/memory/knowledge_base.cpp:589-591`:
  ```cpp
  metadata_focus_score = metadata_idf_sum / query_total_idf;  // 0.65 weight
  content_focus_score  = content_idf_sum  / query_total_idf;  // 0.35 weight
  focus_score = clamp(0.65 * metadata_focus_score + 0.35 * content_focus_score);
  ```
- **Wizard target**: `src/mcp/wizard_db.py:926-946` (`_focus_coverage` helper).
  Wired into 3 scoring sites: Tier 2 mem_dicts (line ~1154 → replaces
  `keyword_score` in the `relevance` blend), Tier 2 kw_rows (line ~1188 →
  replaces `keyword_score` in `(keyword_score + fts_boost) * 0.8`), and
  Tier 3 LIKE fallback (line ~1290 → replaces
  `(matches / len(query_words)) * 0.5`). Tier 1 RRF and Tier 3 FTS5 left
  unchanged because they use rank-based scoring (RRF / bm25) rather than
  coverage ratios.
- **Wizard divergence**: Cognos uses per-field IDF sums; Wizard has no
  precomputed IDF at query time, so we use coverage counts
  (`matches_in_field / n_query_tokens`) as an IDF proxy. A token appearing
  in BOTH title and body counts toward both sums — title-only = 0.65,
  body-only = 0.35, both = 1.0.
- **Tests**: `test_cognitive_tools.py::TestCognosScoringPorts` —
  - `test_focus_coverage_helper_metadata_weighted_higher` (0.65/0.35/1.0 arithmetic)
  - `test_focus_coverage_empty_query_returns_zero`
  - `test_focus_coverage_counts_keywords_as_metadata` (keywords treated as
    metadata, not content)
  - `test_title_match_outranks_content_match_via_focus` (end-to-end
    acceptance criterion — title-match beats body-only match on equal
    freshness/source)
- **Regression**: 352/352 tests pass across `test_cognitive_tools.py`,
  `test_memory_functional.py`, `test_wizard_db.py`.
- **Status**: DONE.

### P3. Two-pass ranking with neighbor support — `knowledge_base.cpp:712-731`

- **Cognos source**: `src/memory/knowledge_base.cpp:712-731` — after initial sort,
  take top `4 * limit` candidates, compute `neighbor_focus_support_score` via graph
  walk at depth 2, add `0.08 * neighbor_support` to score, re-sort.
- **Wizard target**: `src/mcp/wizard_db.py:~1220` (after existing sort in
  `recall_memories`). Requires walking `memory_edges` table for depth-2 neighbors
  and summing their focus scores.
- **Why port**: Promotes memories that are graph-neighbors of other high-scoring
  memories (co-activation pattern). Directly improves recall quality on
  multi-concept queries.
- **Acceptance criterion**: `test_two_pass_neighbor_support` — given a 3-memory
  cluster linked by edges, the cluster members rank higher together than any
  single high-scoring isolated memory.
- **Effort**: 3h (requires edge-walk helper + test fixture).

### P4. Low-signal query term filter — `knowledge_base.cpp:523-530` — **DONE 2026-04-17**

- **Cognos source**: `src/memory/knowledge_base.cpp:523-530` — strips
  `{about, briefly, compare, describe, difference, explain, general, grounded,
   lesson, tell, using, works}` from query tokens before scoring. Falls back to
  original tokens if filtered list is empty.
- **Wizard target**: `src/mcp/wizard_db.py:30-37` (`_LOW_SIGNAL_TERMS` constant)
  + `src/mcp/wizard_db.py:913-918` (filter applied at top of `recall_memories`,
  with fallback to originals if filtering empties the list).
- **Tests**: `test_memory_functional.py::TestLowSignalFilter` — 3 tests, all pass:
  - `test_low_signal_terms_constant_present` (constant sanity)
  - `test_low_signal_filter_preserves_top_match` (acceptance criterion: "explain
    how memory works" returns same top result as "memory")
  - `test_pure_stopword_query_falls_back` (all-stopword fallback path)
- **Regression**: 19/19 recall tests in `test_cognitive_tools.py` pass.
- **Status**: DONE.

### P5. Curated source trust bonus — `knowledge_base.cpp:631-640` — **DONE 2026-04-17**

- **Cognos source**: `src/memory/knowledge_base.cpp:631-640`:
  ```cpp
  if (source_type == "reliable_knowledge_fact")  curated = 0.12;
  if (source_type == "self_knowledge_fact")      curated = 0.10;
  if (source_type == "self_knowledge_doc")       curated = 0.08;
  if (source_type == "command_catalog")          curated = 0.08;
  ```
- **Wizard target**: `src/mcp/wizard_db.py:870-895` (`_CURATED_SOURCE_BONUS` map
  + `_curated_source_bonus(source)` helper). Applied at all 5 scoring sites in
  `recall_memories`: Tier 1 RRF (line 1069), Tier 2 vec scored (line 1168),
  Tier 2 kw_rows (line 1199), Tier 3 FTS5 (line 1248), Tier 3 LIKE (line 1297).
- **Mapping** (additive to post-freshness score, before truth_status multiplier):
  - `reliable_knowledge_fact` / `reliable_knowledge` → +0.12
  - `self_knowledge` / `self_knowledge_fact` → +0.10
  - `self_knowledge_doc` / `command_catalog` / `procedure` / `validated` → +0.08
  - `auto` / NULL / unknown → 0.0
- **Tests**: `test_cognitive_tools.py::TestCognosScoringPorts` —
  - `test_curated_source_bonus_helper` (returns correct values per source)
  - `test_curated_source_outranks_auto_with_equal_content` (acceptance criterion)
  - `test_exact_title_match_bonus_is_additive_with_curated` (P5+P6 stacking)
- **Status**: DONE.

### P6. Exact prompt match bonus — `knowledge_base.cpp:669-671` — **DONE 2026-04-17**

- **Cognos source**: `src/memory/knowledge_base.cpp:669-671`:
  ```cpp
  if (normalize(query) == normalize(node.prompt)) total_score += 0.40;
  ```
- **Wizard target**: `src/mcp/wizard_db.py:899-925` (`_NORMALIZE_RE`,
  `_normalize_for_exact_match`, `_exact_title_match_bonus`). Applied at all
  5 scoring sites in `recall_memories` (Tier 1 RRF line 1071, Tier 2 vec
  line 1170, Tier 2 kw_rows line 1201, Tier 3 FTS5 line 1250, Tier 3 LIKE
  line 1299).
- **Cognos divergence**: Cognos compares `query` to `node.prompt`. Wizard
  has no `prompt` field on `structured_memory` — the natural equivalent is
  `title`. Procedures live in `production_patterns` and `recall_procedure`
  already short-circuits on exact `pattern_name` match (line 2264), so this
  port covers the `recall_memories` side that previously had no exact-match
  signal. Normalization strips punctuation and collapses whitespace.
- **Tests**: `test_cognitive_tools.py::TestCognosScoringPorts` —
  - `test_exact_title_match_helper` (case/punct/whitespace insensitivity)
  - `test_exact_title_match_outranks_lexical_overlap` (acceptance criterion:
    short exact-title memory beats verbose memory with higher lexical overlap)
  - `test_exact_title_match_bonus_is_additive_with_curated` (P5+P6 stacking)
- **Status**: DONE.

### P7. Corpus audit tool — `corpus_audit.cpp:190-298`

- **Cognos source**: `src/training/corpus_audit.cpp:190-298` — audits for missing
  entries, placeholder content, unsearchable items; produces a structured report.
- **Wizard target**: NEW tool in `src/mcp/wizard_mcp_server.py` →
  `tool_memory_audit(project=None)`. Checks `structured_memory` for:
  - Memories with empty `keywords`
  - Memories unchanged for >90 days with zero recalls
  - Memories where title is a substring of content (placeholder pattern)
  - Memories with `confidence < 0.3` and no defeaters (should be disproven or deleted)
- **Why port**: Quality tooling. Prevents memory database from rotting. Also
  produces actionable output for the user ("these 47 memories look like junk").
- **Acceptance criterion**: `tool_memory_audit()` returns counts for each category
  plus an optional `fix=True` mode that flags (not deletes) problem memories.
- **Effort**: 4h.

### P8. Word-boundary negation in contradiction detector — **DONE 2026-04-17**

- **Cognos source**: Cognos uses Pollock-style explicit defeaters (rebutting /
  undercutting registered via `add_defeater`) rather than lexical heuristics, so
  the equivalent functionality is "use defeater records, never substring matching."
  This port adopts the spirit (precise, low-false-positive) without porting the
  full defeater system (which Wizard already has via `add_defeater`/`get_defeaters`).
- **Wizard target**: `src/mcp/wizard_db.py:30-90` (new `_NEGATION_WORDS`,
  `_POSITIVE_REPORT_PATTERNS`, `_has_negation()`) and `find_contradicting_memories`
  at `wizard_db.py:2647-2748` (replaced two `any(neg in content for neg in negations)`
  substring checks with `_has_negation()`).
- **Why port (problem statement)**: The original substring check matched `"no"`
  inside `"Cognos"`, `"monitor"`, `"annotation"`, etc., AND treated positive
  reports like `"no regressions"` as negations. Reproduced 3+ times on
  2026-04-17 in real save_memory calls (memories 122, 123, and worker-1's
  earlier scenario in Memory_RealTask_Verification_2026_04_17.md). Polluted
  every save with spurious "may contradict 5 existing memories" warnings →
  alert fatigue, training the model to ignore the warning class entirely.
- **Implementation**: Word-boundary regex tokenizer (`[a-z0-9']+`), strip 24
  positive-report phrases first (`"no regressions"`, `"no issues"`,
  `"without errors"`, `"not a bug"`, etc.), then check tokens against
  `_NEGATION_WORDS` (frozenset including 11 negation verbs/adjectives plus 11
  contraction forms with apostrophes stripped).
- **Acceptance criterion**: (1) `_has_negation("Cognos port complete")` is False;
  (2) `_has_negation("no regressions")` is False; (3) `_has_negation("does not work")`
  is True; (4) `_has_negation("doesn't work")` is True (was False before — bonus
  fix); (5) Live MCP save_memory with `Cognos`+`no regressions`+overlapping topics
  reports `contradictions_detected` absent (i.e., zero) — VERIFIED with memory
  id=1200 on 2026-04-17.
- **Tests added**: 5 in `test_cognitive_tools.py::TestP8NegationWordBoundary`
  (Cognos-substring, positive-report, real-negation-still-works, contraction,
  fingerprint-scenario-reproduction). All 5 + 3 pre-existing TestContradictionDetection
  pass (8/8). Full suite: **334/334 pass, 0 regressions**.
- **Status**: DONE. Effort: ~1h.

---

## 3. DECIDED-NO — Explored, Not Worth Porting

Listed so the next reviewer does not rediscover and re-evaluate these.

### N1. ProbLog bridge — `problog_bridge.cpp:1-580`

- **Cognos source**: `src/logic/problog_bridge.cpp` — real ProbLog via Python subprocess.
- **Why not**: Wizard already has `prolog_validate_security` + `prolog_query` via
  SWI-Prolog. ProbLog adds probabilistic annotations but no capability Wizard
  cannot already express with weighted rules + `bayesian_confidence`. Dependency
  footprint (Python + ProbLog install) outweighs the benefit.

### N2. Local llama.cpp runtime — `runtime/local_model_runtime.cpp/h`

- **Cognos source**: `src/runtime/local_model_runtime.cpp`.
- **Why not**: Wizard Erasmus IS Claude Code; we don't need a local model. Non-applicable.

### N3. Multi-memory synthesis — `knowledge_base.cpp` synthesis routines

- **Cognos source**: Cognos synthesizes top 2-3 memories into a single response string.
- **Why not**: Wizard's consumer (Claude Code itself) is already an LLM capable of
  synthesis. Returning the list and letting the LLM synthesize is strictly more
  flexible than pre-synthesizing. Not porting.

---

## 4. Cross-Project Patterns (Claude System-Wide, Not Wizard-Specific)

These are patterns the survey identified for the *broader* Claude ecosystem, not just
Wizard Erasmus. Listed here for completeness; deploy mechanism differs (CLAUDE.md
rule vs. code port).

| # | Pattern | Cognos source | Deployment target |
|---|---------|---------------|-------------------|
| X1 | Blackboard evidence accumulation | `team_orchestrator.h:89-126` | CLAUDE.md protocol section "Blackboard Protocol" (ALREADY added — see project instructions) |
| X2 | Grounding mode selection | `team_orchestrator.cpp:3799-3803` | CLAUDE.md protocol "Grounding Mode Selection" (ALREADY added) |
| X3 | Plan-Review loop (3 iterations max) | `team_orchestrator.cpp:3874-3930` | Not yet deployed — candidate for `run_cognitive_workflow(workflow="plan_review")` |

X1 and X2 are already present in `CLAUDE.md` under "Blackboard Protocol (Cognos
pattern)" and "Grounding Mode Selection (Cognos pattern)". X3 remains a candidate.

---

## 5. Recommended Next Action

**Update 2026-04-17**: P4, P5, P6, and **P2** all executed (see DONE section).

Recommended next: **P1 (beta-binomial belief tracking)** — 2h — gives
`bayesian_confidence` proper posterior variance so 10 observations are
distinguished from 2. This is the only remaining scoring-layer port of
moderate effort; P3 (two-pass neighbor) is 3h and P7 (corpus audit) is 4h.

After P1: **P3 (two-pass ranking with neighbor support)** — 3h — graph-walk
neighbor boost, directly improves multi-concept recall quality.

Last: **P7 (corpus audit tool)** — 4h — quality tooling for detecting
stale/placeholder/unused memories; no scoring impact.

Total remaining effort across PENDING items: **~9 hours** (down from 11h).
Recommended immediate next session: **P1** (~2h) then **P3** (~3h).

---

## 6. Verification Checklist (for reviewer)

- [ ] Every DONE row has been grep-verified in the Wizard tree (commands above).
- [ ] Every PENDING row cites a specific Cognos `file:line` range readable today.
- [ ] Every PENDING row names a specific Wizard target file + approximate line.
- [ ] Every PENDING row has an acceptance criterion that can be expressed as a
      pytest test.
- [ ] No row mentions a pattern already covered by another row.

This artifact satisfies Fenrus's requirement: "produce a concrete artifact listing
specific patterns to port (with Cognos file:line and proposed wizard target)".
