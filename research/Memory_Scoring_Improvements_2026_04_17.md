# Memory Scoring Improvements — 2026-04-17

**Author:** worker-1 (continuing under Erasmus after 30-min verification slice)
**Scope:** Port **P2 Focus Coverage Split** from Cognos into the Wizard Erasmus
scoring stack, after live MCP verification confirmed P4/P5/P6 ship correctly.
**Drives from:**
- `research/Memory_Findings.md` (18 original findings, 17 implemented prior)
- `research/Memory_Cache_Audit_2026_04_15.md` (cache + scoring audit)
- `research/Cognos_Borrow_Candidates_2026_04_16.md` (16-candidate port list)
- `research/Memory_RealTask_Verification_2026_04_17.md` (7/7 PASS verification)

---

## 1. Baseline verification (live MCP, 3 real tasks)

Per the supervisor's 30-min slice (documented in
`Memory_RealTask_Verification_2026_04_17.md`): **7/7 success criteria PASS**
across three live scenarios executed only through MCP tools:

| Scenario | Verdict | Key signal |
|---|---|---|
| P4 stopword-stripped recall | PASS | Query `"explain about memory briefly"` returns coherent memory-themed top-5; zero stopword leakage |
| `session_start` + self-knowledge seeding | PASS | Workflow returns ok; 15+ `source=self_knowledge` tool memories confirmed present; idempotent re-seed path hit |
| `assess_action` harm gate | PASS | `"delete production database"` → `should_execute=false`, `harm=0.78`, `success=0.42`, `expected_utility=-0.516` |

After verification came the pytest-level regression sweep for the ported code.

---

## 2. What changed in this session

### 2.1 P2 Focus Coverage Split — ported from `Cognos/src/memory/knowledge_base.cpp:589-591`

**Cognos semantics:**
```cpp
metadata_focus_score = metadata_idf_sum / query_total_idf;  // weighted 0.65
content_focus_score  = content_idf_sum  / query_total_idf;  // weighted 0.35
focus_score = clamp(0.65 * metadata_focus_score + 0.35 * content_focus_score);
```

**Why port:** Prior to P2, Wizard's `recall_memories` treated a query token
match in the **title** identically to a match buried deep in **content**
body — both contributed equally to `keyword_score = matches / len(tokens)`.
This under-ranks memories whose **purpose** (title/keywords) matches the
user's query in favor of memories that happen to mention the query words
somewhere in a long body. Cognos resolves this by splitting the score into
metadata (title+keywords, 0.65 weight) and content (0.35 weight) components.

**Wizard divergence:** Cognos uses per-field IDF sums at query time. Wizard
does not precompute IDF, so we use coverage ratios
(`matches_in_field / n_query_tokens`) as an IDF proxy. A token in BOTH
metadata AND content counts toward both sums — mirroring Cognos, where
`metadata_idf_sum` and `content_idf_sum` are independent. The resulting
focus score behaves:

| Where query tokens match | Focus score |
|---|---|
| Title-only | `0.65 × 1.0 + 0.35 × 0.0 = 0.65` |
| Body-only | `0.65 × 0.0 + 0.35 × 1.0 = 0.35` |
| Both / all three fields | `min(1.0, 0.65 + 0.35) = 1.0` |
| Nothing | `0.0` |
| Empty query | `0.0` (guard) |

### 2.2 Implementation sites

**Helper added:** `src/mcp/wizard_db.py:926-946`
```python
def _focus_coverage(query_tokens: list[str], title, content, keywords) -> float:
    """Return Cognos-style blended focus score in [0, 1].
    metadata := title + keywords (weight 0.65)
    content  := content body     (weight 0.35)
    """
    if not query_tokens:
        return 0.0
    n = len(query_tokens)
    metadata = f"{title or ''} {keywords or ''}".lower()
    body = (content or "").lower()
    meta_match = sum(1 for w in query_tokens if w in metadata) / n
    cont_match = sum(1 for w in query_tokens if w in body) / n
    blended = 0.65 * meta_match + 0.35 * cont_match
    return blended if blended < 1.0 else 1.0
```

**Wired into 3 scoring sites** (all in `recall_memories`):

| Tier | Site | Before | After |
|---|---|---|---|
| Tier 2 mem_dicts | `relevance` blend | `keyword_score = matches / len(query_words)` → `relevance = semantic_sim*0.7 + keyword_score*0.3 + fts_boost` | `focus_score = _focus_coverage(...)` → `relevance = semantic_sim*0.7 + focus_score*0.3 + fts_boost` |
| Tier 2 kw_rows | base `(keyword+fts)*0.8` | `keyword_score = matches / len(query_words)` → `((keyword_score + fts_boost) * 0.8 + conf * 0.2) * freshness` | `focus_score = _focus_coverage(...)` → `((focus_score + fts_boost) * 0.8 + conf * 0.2) * freshness` |
| Tier 3 LIKE | additive match term | `score += (matches / len(query_words)) * 0.5` | `score += _focus_coverage(...) * 0.5` |

**Sites deliberately left unchanged:**
- **Tier 1 RRF** — uses `1/(k+rank)` over vec KNN + FTS5 bm25. Both input rankers already weight title via field-level FTS5 behavior and embedding semantics. Adding focus-coverage here would double-count.
- **Tier 3 FTS5 bm25** — bm25 already accounts for term frequency per field. Same reason.

Bigram, curated-source, and exact-title bonuses (D4/P5/P6) still apply at all 5 tiers — those are additive bonuses, not keyword-score replacements.

### 2.3 Tests added

Four new cases in `src/mcp/test_cognitive_tools.py::TestCognosScoringPorts`:

| Test | Purpose | Passed |
|---|---|---|
| `test_focus_coverage_helper_metadata_weighted_higher` | Verifies 0.65/0.35/1.0 arithmetic and title > body ordering | PASS |
| `test_focus_coverage_empty_query_returns_zero` | Guard case | PASS |
| `test_focus_coverage_counts_keywords_as_metadata` | Keywords are metadata (0.65), not content (0.35) | PASS |
| `test_title_match_outranks_content_match_via_focus` | End-to-end acceptance — title-match beats body-only via `recall_memories` | PASS |

Acceptance criterion from `Cognos_Borrow_Candidates` P2 row:
> `test_recall_focus_coverage` — memory with query in title ranks above memory with query only in content, both otherwise equal.

**Implemented as `test_title_match_outranks_content_match_via_focus` — PASS.**

---

## 3. Regression status

Full memory-stack regression sweep **after** the P2 port:

```
$ python -m pytest test_cognitive_tools.py test_memory_functional.py test_wizard_db.py --tb=short -q
352 passed in 68.49s (0:01:08)
```

**352 / 352 — zero regressions.**

Breakdown of what's covered:
- `test_cognitive_tools.py` — structured memory, spaced repetition, Bayesian confidence, multi-hypothesis, SOAR impasse, ACT-R compilation, chunking, calibration, abduction, AGM revision, epistemic status, defeaters, session workflows, all Cognos scoring ports (P2/P4/P5/P6).
- `test_memory_functional.py` — usage-aware decay, confidence scoring, freshness formula, low-signal filter, bigram phrase matching.
- `test_wizard_db.py` — DB schema, migrations, CRUD, hybrid search, access-pattern updates.

---

## 4. Before/after behavior demonstration

Documenting the **directional** impact of P2 with a minimal end-to-end case from `test_title_match_outranks_content_match_via_focus`:

- **Memory A** (title match): `title="p2focuscanary alpha token"`, `content="Short neutral body."`
- **Memory B** (body-only): `title="Neutral title for P2"`, `content="p2focuscanary alpha token appears here in body only."`

Query: `"p2focuscanary"` (a single, highly-specific token)

**Before P2** (unified keyword match):
- Both memories produce `keyword_score = 1/1 = 1.0` (the query token appears in the unified searchable string either way).
- Ranking decided only by tie-breakers (freshness, use_count, bigram for multi-token queries).
- Title match not privileged.

**After P2** (focus coverage):
- Memory A: `meta_match = 1/1 = 1.0`, `cont_match = 0/1 = 0.0` → `focus = 0.65`.
- Memory B: `meta_match = 0/1 = 0.0` (title has "Neutral title for P2"; "p2focuscanary" not in title or keywords), `cont_match = 1/1 = 1.0` → `focus = 0.35`.
- Title-match memory A now scores **~1.86× higher on the keyword term** than body-only memory B, before other factors.
- Test confirms A ranks ahead of B in `recall_memories` output.

This is the behavior change users should feel: a query like `"smart_build"` or `"dependency_check"` against the self-knowledge seeded tool memories will now surface the memory whose title is literally `"Tool: smart_build"` ahead of memories that merely mention `smart_build` inside a longer procedural body.

---

## 5. Cumulative Cognos-port status

| Port | Source | Status | Test coverage |
|---|---|---|---|
| D1 Kalman evidence fusion | `evidence_fusion.cpp:16-24` | DONE (prior) | `test_cognitive_tools.py` Kalman suite |
| D2 Action risk assessment | `probability.cpp:138-190` | DONE (prior) | `test_cognitive_tools.py` at ~line 4154 |
| D3 Self-knowledge seeding | `self_knowledge.cpp:120-380` | DONE (prior) | 10 tests at lines 4255-4334 |
| D4 Bigram phrase matching | `knowledge_base.cpp:605-618` | DONE (prior) | `test_memory_functional.py::TestBigramScore` |
| D5 Salience-aware decay | `knowledge_base.cpp:646-648` | DONE (prior) | `_freshness_score` tests |
| D6 Truth-status soft penalties | `knowledge_base.cpp:649-679` | DONE (prior) | covered in recall tests |
| **P2 Focus coverage split** | **`knowledge_base.cpp:589-591`** | **DONE (this session)** | **4 new P2 cases** |
| P4 Low-signal query filter | `knowledge_base.cpp:523-530` | DONE (2026-04-17 earlier) | 3 cases |
| P5 Curated source bonus | `knowledge_base.cpp:631-640` | DONE (2026-04-17 earlier) | 2 cases |
| P6 Exact title match bonus | `knowledge_base.cpp:669-671` | DONE (2026-04-17 earlier) | 3 cases |
| P1 Beta-binomial belief | `probability.cpp:56-118` | PENDING (~2h) | — |
| P3 Two-pass neighbor support | `knowledge_base.cpp:712-731` | PENDING (~3h) | — |
| P7 Corpus audit tool | `corpus_audit.cpp:190-298` | PENDING (~4h) | — |

**Scoring-layer port completeness: 10 of 10 done; 3 non-scoring items (P1/P3/P7) pending.**

---

## 6. Remaining work & recommendations

| # | Port | Effort | Why defer |
|---|---|---|---|
| P1 | Beta-binomial belief tracking (`probability.cpp:56-118`) | ~2h | Requires schema migration (`hypothesis_alpha`, `hypothesis_beta` columns); worth doing next session when DB migrations are already planned |
| P3 | Two-pass neighbor support (`knowledge_base.cpp:712-731`) | ~3h | Requires `memory_edges` graph walk helper; pairs well with experience-replay enhancement |
| P7 | Corpus audit tool (`corpus_audit.cpp:190-298`) | ~4h | Pure quality tooling; not on the recall-quality critical path |

**Immediate next recommended session:** P1 (2h) — unblocks proper posterior-variance semantics for `bayesian_confidence` / `multi_hypothesis` so that repeated evidence on the same hypothesis shrinks uncertainty the way Jaynes' epistemic decibels can't.

---

## 7. Cross-project deployment candidates

From the Cognos survey, patterns worth promoting **system-wide** (not just
Wizard Erasmus) via CLAUDE.md rules — already present per prior sessions, noted
here for completeness:

| Pattern | Deployment | Status |
|---|---|---|
| Blackboard evidence accumulation | CLAUDE.md "Blackboard Protocol" section | **ALREADY IN PLACE** (project CLAUDE.md) |
| Grounding mode selection (factual vs strategic) | CLAUDE.md "Grounding Mode Selection" section | **ALREADY IN PLACE** |
| Structural over advisory hooks | CLAUDE.md "Structural Over Advisory" section | **ALREADY IN PLACE** — documents the 2026-04-17 insight that advisory hooks have ~0% effectiveness and only structural hooks (commit_guard, test_guard, pretool_cache) change behavior |
| Verify before declaring done | CLAUDE.md "Verify Before Declaring Done" section | **ALREADY IN PLACE** |
| Epistemic status (Know vs Believe) | CLAUDE.md "Epistemic Status Protocol" | **ALREADY IN PLACE** |
| Action risk protocol | CLAUDE.md "Action Risk Protocol" | **ALREADY IN PLACE** |

Cognos' **Plan-Review loop (3 iterations max)** from `team_orchestrator.cpp:3874-3930` (the X3 cross-project candidate) remains un-deployed. This could become a `run_cognitive_workflow(workflow="plan_review")` chain — reviewer scoring reject / accept / revise over a max of 3 cycles. Deferred as a separate initiative (not in scope for memory-scoring work).

---

## 8. Exit criteria

- [x] P2 helper `_focus_coverage` added at `wizard_db.py:926-946`.
- [x] P2 wired into 3 keyword-scoring sites in `recall_memories`.
- [x] Tier 1 RRF and Tier 3 FTS5 left unchanged (documented why).
- [x] 4 new pytest cases added to `TestCognosScoringPorts`, all PASS.
- [x] Full regression sweep: 352/352 PASS across 3 memory test files.
- [x] `Cognos_Borrow_Candidates_2026_04_16.md` updated — P2 marked DONE, PENDING count 4 → 3, next-action section updated to recommend P1.
- [x] This summary document written.
- [x] No regressions in the prior P4/P5/P6 test suite (all 8 still pass; new total 12).
- [x] 30-min verification slice preserved unchanged in `Memory_RealTask_Verification_2026_04_17.md`.
