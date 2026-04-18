# Cross-Repo Relational Schema Implementation Plan

Date: 2026-04-18

Repos:
- `C:\Users\Oleh\Documents\GitHub\Cognos`
- `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`

Goal:
- move both systems from flat relation memories toward reusable schema memories
- keep the implementation grounded in explicit relation structure, not vague figurative wording
- improve retrieval, transfer, explanation, and controlled generalization

## Core design

Each repo should support three layers:

1. Episode / source facts
- concrete memories, chunks, observations, tool outcomes, bug fixes

2. Relation memories
- typed links such as `depends_on`, `explains`, `enables`, `contrasts_with`

3. Schema memories
- abstract reusable patterns with roles and transfer constraints

Minimal schema record:

```text
schema_id
schema_type
roles
relation_pattern
canonical_statement
positive_examples
negative_examples
transfer_success_rate
domain_scope
confidence
provenance
```

## Cognos plan

### Phase 1. Add schema-level relation memories during consolidation

Status: start now

Changes:
- extend `MemoryConsolidator` so recurring extracted relation types also produce schema memories
- add schema fact keys like `schema/depends_on`, `schema/explains`, `schema/enables`
- add graph edges from document summaries to schema memories and from schema memories to grounded relation memories
- expose schema creation counts in `ConsolidationReport`

Why first:
- Cognos already has the cleanest relation extraction path
- this is the smallest change that upgrades it from sentence-level relation memory to reusable pattern memory

Acceptance:
- consolidation emits at least one schema memory when relation memories are extracted
- schema memories are retrievable by abstract questions like "what does it mean when something depends on something else"
- smoke tests cover schema creation and graph wiring

### Phase 2. Bias retrieval toward schema memories for abstract questions

Changes:
- detect abstract relation questions such as:
  - "what does X depend on mean"
  - "what kind of relation is this"
  - "how does enablement work"
- boost `relation_schema` source types for those queries
- prefer schema nodes over noisy sentence nodes when the user asks for a general pattern

Acceptance:
- retrieval returns schema memory ahead of document-specific sentence memory for abstract relation prompts

### Phase 3. Add explicit schema objects above simple edge labels

Changes:
- introduce a structured schema representation in `KnowledgeBase`
- store:
  - relation name
  - role labels
  - canonical pattern text
  - compatibility hints
  - example ids
- persist schema objects with the native model

Acceptance:
- schemas survive save/load
- retrieval can cite supporting examples for a schema

### Phase 4. Add transfer and analogical lookup

Changes:
- extract a coarse relation pattern from the live query
- retrieve matching schemas
- score fit by relation alignment, role compatibility, and topic distance
- pull supporting episodes and relation memories

Acceptance:
- Cognos can propose a grounded analogous pattern, not only a related sentence

### Phase 5. Add failure-aware transfer calibration

Changes:
- log whether a transferred schema led to a good answer or bad transfer
- update schema trust from outcomes
- store negative analogies explicitly

Acceptance:
- repeated bad transfers lower schema priority

## Wizard_Erasmus plan

### Phase 1. Strengthen `analogical_transfer`

Changes:
- replace the current marker-based structure heuristic with explicit extracted relation patterns
- score:
  - structural fit first
  - resolution evidence second
  - lexical overlap last
- return role mappings and confidence notes, not only similar memories

Acceptance:
- `analogical_transfer` can explain which relation pattern matched and why

### Phase 2. Add schema memory to `wizard_db.py`

Changes:
- add schema rows or a dedicated schema table
- connect schema memories to `structured_memory` and `memory_edges`
- support schema provenance, success rate, and negative examples

Acceptance:
- schema memories can be traversed through the knowledge graph

### Phase 3. Integrate schema retrieval into cognitive workflows

Changes:
- `prepare_context` and `cognitive_pulse` should retrieve relevant schemas before raw memories
- `counterfactual_reason` and `abductive_explain` should use schemas as hypothesis templates

Acceptance:
- familiar structural problems produce schema-first briefs

### Phase 4. Add explicit transfer outcome logging

Changes:
- when a schema-guided fix is attempted, record success or failure
- reinforce useful schemas and penalize bad ones

Acceptance:
- Wizard stops reusing bad analogies across projects

## Shared rules for both repos

1. Do not treat figurative phrasing as evidence by itself.
2. Prefer explicit relation patterns over lexical similarity.
3. Keep schema induction conservative.
4. Store counterexamples, not only successful patterns.
5. Explain every transfer with:
   - matched schema
   - matched roles
   - supporting examples
   - uncertainty notes

## Immediate implementation order

1. Cognos Phase 1
2. Cognos Phase 2
3. Wizard Phase 1
4. Wizard Phase 2
5. shared evaluation tasks

## Immediate evaluation tasks

1. A dependency question retrieves `schema/depends_on` plus grounded examples.
2. A "how does this work" question retrieves procedural and explanatory schemas.
3. A structurally similar but lexically different query still finds the right schema.
4. A false analogy is down-ranked when role constraints do not match.
5. A schema survives save/load and remains connected to its examples.
