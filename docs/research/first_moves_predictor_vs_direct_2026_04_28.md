# first_moves predictor vs. direct exploration — gap analysis

Date: 2026-04-28
Test prompt: "study the memory architecture of Cognos — how does its retrieval scoring, monotonicity, and corpus storage work? Find ideas applicable to Wizard_Erasmus first_moves."
Project root: `C:\Users\Oleh\Documents\GitHub\Cognos`

## What the predictor surfaced

`mcp__wizard__first_moves_predict` returned a 4-move bundle (intent=`explore`, confidence=0.95):

| # | Path | Confidence | Reason |
|---|---|---|---|
| 1 | `Cognos\CLAUDE.md` | 0.95 | project baseline |
| 2 | `Cognos\AGENTS.md` | 0.95 | project baseline |
| 3 | `Cognos\README.md` | 0.60 | project baseline |
| 4 | `Cognos\CMakeLists.txt` | 0.60 | project baseline |

No embedding-NN matches over 0.55 cosine threshold. No cooccurrence partners (the corpus mining had only just integrated this signal — entries for Cognos paths were thin). No per-repo `.first_moves.db` history (this session was the first to fire there).

## What direct exploration would have surfaced

A human (or an unconstrained Claude) doing the same task would actually need:

1. `src/memory/knowledge_base.h` — the canonical header with `MemoryNode`, `MemoryEdge`, `RetrievalFilters`, **`RetrievalScoreBreakdown`**, `RetrievedMemory`, `RelatedMemory`, `RelationSchema`, `SchemaAnalogyMatch`, the `KnowledgeBase` class API.
2. `src/memory/knowledge_base.cpp` — implementation, including the monotonicity-violation sites called out in the audit.
3. `src/memory/ontology_projection.h/cpp` — the Φ:O→M operator from Stryzhak.
4. `src/training/memory_consolidator.h/cpp` — consolidation rules (decay / forgetting). 
5. `docs/research/monotonicity_audit_2026_04_24.md` — the most relevant research note.
6. `tests/monotone_extension.cpp` — to see invariants enforced by tests.
7. `tests/phi_operator.cpp` — Φ-operator verification.

The predictor surfaced **0 of 7** of these.

## Why the gap

The predictor's heuristics in priority order:

1. **Explicit path mentions** — the prompt said "study the memory architecture" but didn't name any files; nothing to extract.
2. **Project baseline files** (CLAUDE.md, AGENTS.md, README.md, etc.) — these are useful as orientation but don't include any of the actual implementation files.
3. **Per-project corpus frequency** — Cognos hadn't been used much in past sessions, so the per-project ranking was empty/thin.
4. **Per-repo `.first_moves.db`** — first fire here; nothing learned yet.
5. **Embedding-NN** — top neighbours were below the 0.55 cosine floor for this prompt phrasing.
6. **Cooccurrence** — needs a path A in the bundle to lookup partners B; the bundle had only top-level docs, so cooccurrence had nothing to bootstrap from.
7. **Intent-driven Bash hints** — `explore` doesn't currently emit any Bash hints (only `commit/review/fix/test` do).

The bundle is **all orientation, no implementation**. CLAUDE.md/AGENTS.md/README.md are useful starting points but a real "study the memory architecture" task needs to land on the headers and tests.

## Concrete improvements proposed

### A. Lexical similarity over the corpus (highest priority)

Cognos's own `RetrievalScoreBreakdown` includes a `lexical` signal — token-overlap between query and document. The predictor today has zero lexical layer: a prompt mentioning "memory" / "retrieval" / "monotonicity" doesn't bias toward files whose path/content contains those terms.

**Implementation**: when the predictor runs and the bundle is short on per-project / cooccurrence / NN signal, do a quick `Grep` against the project's source tree (capped to `**/*.{h,hpp,c,cpp,py,rs,ts}` and ≤100 hits) for keyword tokens extracted from the prompt. Each filename that matches → add as a low-confidence Read move.

### B. Surface `src/<topic>/` directories when the prompt names a subsystem

When the prompt contains nouns matching a top-level subdir under `src/` (e.g. "memory architecture" → `src/memory`), the predictor should:
- Glob `src/memory/*.h` and `*.cpp`
- Surface the smallest 3-4 by line count as Reads (typically the public headers)

This is keyword routing for source-tree topology, distinct from path-mention extraction.

### C. Test files for verification-mode prompts

When intent contains keywords like "verify", "tests", "invariants", "correctness", surface files under `tests/` that match topical keywords.

### D. Lower the embedding-NN cosine floor when the bundle is thin

Right now `min_similarity=0.55` is a global cutoff. When the predictor would otherwise return only baseline files, lower the floor adaptively (e.g. 0.40) — better to surface a marginal NN match than nothing.

## What's getting implemented in this commit

**A** + **B** are the highest-leverage. Implementing both:

1. `move_predictor.predict` adds a step 3e: **lexical Grep fallback**. Triggered when fewer than 3 high-confidence (>0.70) reads surfaced. Strips stopwords from the prompt, takes the top 4 distinctive nouns, runs a bounded Grep against the project's source extensions, surfaces files that match ≥ 2 prompt tokens with confidence 0.50.

2. `move_predictor.predict` adds a step 3f: **subsystem-directory routing**. If the prompt mentions a noun matching an existing `src/<noun>/` directory (or `<noun>/` at project root), Glob its `*.{h,hpp,cpp,py}` and surface the 3 smallest files (typically the public headers / API).

Both fall through silently when no signal is available; neither blocks on disk I/O for more than a few hundred ms.

## Verification plan

Re-run the same Cognos prompt after the changes ship and verify the bundle now includes at least:
- `src/memory/knowledge_base.h` (lexical match on "memory" + "retrieval" + subsystem-dir routing on "memory")
- `src/memory/ontology_projection.h` (subsystem-dir routing)
- One of the test/research files

Aim for at least 3 of the 7 ideal targets to surface, up from 0.
