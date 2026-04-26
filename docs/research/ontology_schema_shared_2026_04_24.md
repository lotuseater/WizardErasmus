# Shared Ontology Schema — Wizard ↔ Cognos — 2026-04-24

## Purpose

Wizard_Erasmus (Python, SQLite) and Cognos (C++, in-memory + CGNS binary snapshots) are independent codebases that both implement the ontology-driven memory ideas from Stryzhak/Yaremenko/Gorborukov 2025. Their schemas must use **identical string values** so cross-repo tooling (replay, memory import/export, shared audit reports) can interpret either side without translation.

## Canonical values

### `ontological_role` (added 2026-04-24)

Per the article's `τ : E → T` typing function. String column in both repos.

| Value | Meaning | Wizard heuristic default | Cognos heuristic default |
| --- | --- | --- | --- |
| `"concept"` | Class / taxonomy / timeless definition | `memory_type = "semantic"` | `MemoryKind::Semantic` with non-numeric content |
| `"context"` | Scoping / aspect / dimension | `memory_type = "associative"` | `MemoryKind::Semantic` with scope-tag fact_key |
| `"instance"` | Concrete individual / specific occurrence | `memory_type = "episodic"` | `MemoryKind::Episodic` |
| `"fact"` | Fact-forming element (carries aggregable indicator) | `memory_type = "procedural"` | `MemoryKind::Semantic` with numeric content |
| `""` (empty) | Unspecified — treat downstream as fact | Default on new rows | Default on new nodes |

Enum mirror: `OntologicalRole ∈ {Unspecified, Concept, Context, Instance, Fact}` in both languages.

### `truth_status` (pre-existing; contract changed 2026-04-24)

Existing column. Legal values: `"active" | "superseded" | "contradicted" | "uncertain"`.

**Monotone-extension contract (both repos, as of 2026-04-24):** the field is **never** flipped in place from `"active"` to `"superseded"`. Status transitions happen by emitting an edge (`relation = "supersedes"` from new→old) and deriving effective status via edge traversal. The literal field stays `"active"` on the loser for audit. Readers call `effective_truth_status(id)` (Cognos) / `effective_truth_status` in `wizard_db` (Wizard, when added) to get the derived value.

Legacy data carrying literal `"superseded"` / `"contradicted"` on the field is still honored — the derivation helper returns the literal value when set.

### `supersedes` edge

Emitted by both repos on contradiction-detection. Direction: **new → old** (source_id is the winner, target_id is the loser).

Cognos also emits an inverse `contradicts` edge (old → new, weight 0.9) at the same time — Wizard should consider the same pattern for symmetry if it doesn't already.

## Sync rules

- Either repo adding a new role value MUST update this doc first.
- Either repo adding a new write-path that could violate the monotone contract MUST list the site in its monotonicity audit before landing (Wizard: `docs/research/monotonicity_audit_*.md`; Cognos: `docs/research/monotonicity_audit_2026_04_24.md`).
- Binary/schema format bumps are language-idiomatic (Wizard: SQLite migration; Cognos: CGNS version bump) — they don't need coordination beyond the field-name agreement documented here.

## Parent plans

- Wizard plan: `Wizard_Erasmus/docs/research/ontology_driven_memory_plan_2026_04_24.md`
- Cognos plan: `C:\Users\Oleh\.claude\plans\please-make-a-separate-unified-octopus.md`

## Implementation status (as of 2026-04-24)

| Item | Wizard | Cognos |
| --- | --- | --- |
| `ontological_role` field added | pending | **done** (`knowledge_base.h:55`, CGNS v7) |
| `OntologicalRole` enum + converters | pending | **done** |
| Monotone-extension contract on writes | mostly compliant (pending audit) | **done** (`add_node`, `assert_structured_fact`) |
| `effective_truth_status` helper | pending | **done** (`knowledge_base.cpp`) |
| Audit doc | earlier plan includes it | **done** (`docs/research/monotonicity_audit_2026_04_24.md`) |
| Φ:O→M operator | pending | **done** (`src/memory/ontology_projection.h/.cpp`) |
| Induce hierarchies with acyclicity check | pending | **done** (`induce_hierarchy`) |
| Fact-forming detector | pending | **done** (`fact_forming_nodes`) |
| Schema derivation from edges | partial (`induce_relation_schemas` exists) | **done** (`derive_schemas_from_edges`) |

Wizard's next move: land its own Phase 2 (`ontological_role` column + AGM-compatible `epistemic_status` alignment) and Phase 3 (Python port of `induce_hierarchy` / `fact_forming_nodes`) against the canonical values above.
