# Plan — Ontology-Driven Memory Architecture For Wizard / Cognos — 2026-04-24

## Source

Two papers by Stryzhak, Yaremenko, Gorborukov (2025), in `C:\Users\Oleh\Documents\GitHub\SlavaTask\!!PROGRAMS!!!\article\`:

1. *Architecture of Ontology-Driven Multidimensional Analytical Systems Based on Formal Ontologies* (KHAI, EN+UA).
2. *Архітектура онтологічно керованої системи аналізу інтелектуальних та освітніх досягнень* (UA companion).

Two ideas survive the domain transfer (their domain is student-ranking, ours is agent memory):

- **Φ : O → M operator.** A formal ontology `O = ⟨E, R, F⟩` (elements, relations, interpretation functions) is the *primary, invariant* model. The multidimensional analytic model `M = ⟨D, H, P, A, f⟩` (dimensions, hierarchies, indicators, aggregations, fact function) is **derived** by an operator Φ — never hand-designed alongside.
- **Monotone extension.** When new structure appears (a value is reclassified as an object, a memory gets a richer type), the operation must add new elements only — never modify or reinterpret existing ones. Mark superseded; never overwrite.

This plan ports both into Wizard's `wizard_db` memory system and the Cognos cognitive layer, in implementation order: **measure → small additions → induction tools → presentation refactor**.

## Ordered Work Plan

### Phase 1 — Monotonicity Audit Of Existing Write Paths

Before adding anything, inventory the current code's compliance with the monotone-extension contract.

`grep -c 'UPDATE\s+\w+\s+SET' src/mcp/wizard_db.py` reports 30 UPDATE statements today. Each one is either:

- **Mechanical** (timestamp, access count, weight decay, last-seen) — always safe under the contract.
- **Semantic** (content, type, tags, ontological role, confidence, status) — a violation: should be a new row + `superseded` mark on the old one.

Deliverables:

- `docs/research/monotonicity_audit_2026_04_24.md` listing every UPDATE site, classification, and a fix tag.
- Special audit of `memory_revise`, `consolidate_memories`, `induce_relation_schemas`, `decay_memories`, `validate_memory`, `chunk_memories` against the contract. The first three are most likely already compliant; the latter three are most likely to silently overwrite.

Acceptance:

- Every UPDATE statement classified.
- Violations have a follow-up issue or are explicitly waived as mechanical.
- Audit report cross-walked against `memory_audit` and `belief_revision_history` (does the current audit trail let us reconstruct yesterday's belief? where it can't, that's the violation set).

### Phase 2 — Add Ontological Role To Memories (E In `O = ⟨E, R, F⟩`)

Memories today carry `type ∈ {episodic, semantic, procedural, associative}`. The article's `τ : E → T` typing function is finer-grained: each element is *concept*, *context*, *instance*, or *fact*. Add this as a separate column `ontological_role` rather than overloading `type`.

- Migration writes a new column; backfill is itself a monotone extension — add new rows tagged `auto_typed` rather than UPDATE.
- Heuristic backfill:
  - `procedural` → fact-source candidate (action with measurable outcome).
  - `semantic` → concept (timeless project fact).
  - `episodic` → instance (a specific event with date).
  - `associative` → relation (lives mostly in `memory_edges` already).
- Manual override path via `save_memory(ontological_role=...)`.

Acceptance:

- Schema migration applied; rollback script exists.
- Every existing row has a role.
- Backfill creates zero in-place modifications.
- `save_memory` accepts and persists the new field.

### Phase 3 — Fact-Forming Detector (Φ_P)

The article's "fact-forming element" criterion: an element is a fact source iff it carries an interpretation function whose codomain is numeric or ordered. Wizard's analogue: a memory becomes an indicator source iff it has a measurable field (calibration score, success rate, latency, token count, attempt count, defeater count).

- New helper `wizard_db.is_fact_forming(memory_id)` returning `(bool, [(field_name, domain_type)])`.
- Wire into `enhanced_memory_stats`: instead of hardcoding which counters to roll up, *discover* them from the data.
- Same helper feeds `record_outcome`/`calibration_stats`: outcomes are exactly the article's induced facts.

Acceptance:

- `enhanced_memory_stats` returns dimensions and indicators discovered at query time, not from a hardcoded list.
- Adding a new measurable field to any memory automatically appears in stats output without code changes.

### Phase 4 — Hierarchy Induction (Φ_H) From `memory_edges`

The article requires hierarchies to be *transitive and acyclic* — operations like roll-up depend on it. Wizard's `memory_edges` table holds candidate relations (`similar_to`, `parent_of`, `contradicts`, `caused_by`).

- New tool `mcp__wizard__induce_hierarchies` (or fold into existing `induce_relation_schemas`):
  - Walk `parent_of` and similar transitively, compute closure, reject cycles loudly.
  - Emit `(root, depth, leaves[])` triples.
- Use site: `recall_memories` (T3.2 neighbor-rerank from `episodic_t3_2_neighbor_rerank_2026_04_18.md`) gets a structural prior — siblings under the same hierarchy root re-rank higher, not just cosine-near neighbors.

Acceptance:

- Tool emits at least three induced hierarchies on the live memory graph.
- Cycle detection causes a structured failure with the offending edge IDs — never silently produces a wrong rollup.
- T3.2 recall takes the hierarchy prior as an optional input; A/B test versus current ranking in `tests/test_recall_memories_neighbor_rerank.py` (or sibling test).

### Phase 5 — MCP Tool Layer Manifest (Advisory, Not Refactor)

The article's 4-layer architecture (Structuring → Ontological → Analytical → Interpretation) is a clean lens for the ~90 wizard MCP tools. Don't move tools yet — write the manifest first.

- `docs/wizard_tool_layers.md` mapping every tool to one of the four layers.
- Flag tangles: tools that mix layers (e.g., a tool that takes a screenshot *and* writes a memory). Each tangle gets a future-refactor ticket but no code change in this phase.

Acceptance:

- Manifest exists, every tool placed.
- Tangle list reviewed; refactor scoped as a separate work item, not bundled here.

### Phase 6 — Cognos Cross-Port

Per `docs/cognos_codex_synthesis.md`, Cognos and Wizard already share several primitives (`evidence_fusion`, `assess_action`, self-knowledge seeding). The monotone-extension contract and ontological-role field probably need to be aligned across both.

- Cross-walk Phases 1–4 against the Cognos repo.
- Pick canonical names for `ontological_role`, `is_fact_forming`, induced-hierarchy schema. Avoid two repos using `role` vs `kind` for the same column.
- One shared schema doc lives at `docs/research/ontology_schema_shared_2026_04_24.md` (sibling of this plan).

Acceptance:

- Both repos use identical field names and migration shape.
- Shared schema doc reviewed and linked from both repos' `RESEARCH.md`.

### Phase 7 — Validation Loop + Neuro-Ontology Stretch Goal

Article 2's pipeline ends with a *validation* stage that re-checks the induced ontology against the live data. Wizard's analogue: a periodic background `memory_audit` that re-runs Phases 3 and 4 and flags drift.

- Schedule `memory_audit` via the existing `/schedule` machinery — weekly is plenty.
- Drift report: induced hierarchies that no longer hold, fact-forming candidates that lost their measurable field, role assignments contradicted by new evidence.
- Stretch (article 2's neuro-ontological angle): when auto-typing fails (a memory matches no role heuristic), call `abductive_explain` to propose a new role + propose adding it to the role enum. Human-in-the-loop confirmation; never auto-extends the schema.

Acceptance:

- Scheduled audit runs at least one cycle; drift report exists in `memory/audit/` and is readable.
- Auto-typing failures generate abductive proposals, never silent role-assignment errors.

## Out Of Scope

- The student-ranking application domain (belongs to SlavaTask, not Wizard).
- MCDA competitive normalization (not relevant to Wizard's binary `record_outcome`).
- Renaming or moving MCP tools (Phase 5 produces a manifest, not a refactor).
- LLM-driven ontology engineering of the *whole* schema — only the abductive proposal at typing-failure boundaries (Phase 7 stretch).

## Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| Phase 2 backfill mis-types a large fraction of memories | Backfill is itself monotone — wrong assignments get superseded by Phase 7 abductive proposals, never silently rewritten. |
| Phase 4 cycle rejection causes loud failures on legacy edges | This is the desired outcome; silent wrong rollups are the bug being fixed. Provide a one-shot script to mark offending edges `legacy_acyclic_violation` so they're excluded until repaired. |
| Phase 5 manifest invites premature refactor | The plan explicitly defers movement; the manifest is documentation, not a migration. |
| Cognos cross-port drifts if one repo lands first | Schema doc (Phase 6) is the synchronization point; either repo's PR description links it and notes "shared schema must update first." |

## Dependencies

- `induce_relation_schemas` (added 2026-04-18 per `episodic_cross_repo_schema_2026_04_18.md`) is the foundation for Phase 4.
- T3.4 retroactive linking (`episodic_t3_4_retroactive_linking_2026_04_18.md`) populates the edge graph that Phase 4 walks.
- T3.2 neighbor-rerank (`episodic_t3_2_neighbor_rerank_2026_04_18.md`) is the consumer of Phase 4's hierarchy prior.
- `memory_revise` and `belief_revision_history` (cognitive v4) are the existing AGM machinery; Phase 1 audits them, Phase 2 uses them as the backfill mechanism.

## Sequence

Phase 1 produces the audit list that everything else operates on. Phase 2 unblocks Phases 3 and 4 (no role column → no Φ_D / Φ_H). Phase 5 is independent and can run in parallel with 3–4. Phase 6 must follow whichever of Wizard/Cognos lands the role column first. Phase 7 follows everything; it depends on the induced schemas existing.
