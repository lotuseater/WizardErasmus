# Metaphor, Analogy, and Relational Memory Study

Date: 2026-04-18

Scope:
- examined `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`
- examined `C:\Users\Oleh\Documents\GitHub\Cognos`
- checked the local article index in `Wizard_Erasmus/articles`
- reviewed current web literature on metaphor, analogy, and relation-structured reasoning in LLMs

## Short answer

Yes, LLM memory and thinking may benefit from metaphors, but only if "metaphor" is implemented as a relation-preserving abstraction, not as decorative figurative wording.

The useful form is:

- detect that `relation(x1, x2, ... xk)` holds for `(a1, a2, ... ak)`
- detect that a structurally similar relation may hold for `(b1, b2, ... bk)`
- store the abstract pattern plus the mappings
- use it to retrieve, compare, explain, and propose candidate solutions

In practice this is closer to analogy, structure mapping, schema induction, and graph reasoning than to ordinary literary metaphor.

## What is already in the repos

### Wizard_Erasmus

Strong signals already exist:

- `conversation_cognitive_enhancement.md` records a deliberate move toward typed memory, graph edges, spreading activation, working memory, and an `analogical_transfer` tool.
- `src/mcp/wizard_db.py` has `structured_memory`, `memory_edges`, graph traversal, spreading activation, and working-memory support.
- `src/mcp/wizard_mcp_server.py` already exposes `analogical_transfer`, explicitly framed around Gentner-style structure mapping.

Important limitation:

- `analogical_transfer` is still mostly heuristic. It extracts a small set of relation markers like `causes`, `depends_on`, `fixed_by`, `similar_to`, then scores overlap in memory text.
- That is useful, but it is not yet a real explicit relational representation with variables, constraints, role bindings, or k-ary schemas.

So Wizard already has the right direction, but the current analogy layer is shallow.

### Cognos

Cognos is more operational on relation-aware memory:

- `src/training/memory_consolidator.cpp` extracts relation memories such as `causal_support`, `explains`, `depends_on`, `uses`, `produces`, `consumes`, `located_in`, `instance_of`, `enables`, `part_of`, `composed_of`, `related_to`, `procedural_support`, and `contrasts_with`.
- `tests/roadmap_smoke.cpp` contains direct tests that relation memories and relation edges improve retrieval and non-LLM reasoning.
- `src/orchestration/team_orchestrator.cpp` uses relation-aware evidence scoring and synthesizes answers differently for dependency, enablement, usage, production, consumption, location, instance, and structure questions.

Important limitation:

- Cognos mostly works with sentence-level relation extraction and typed edges.
- It is stronger than Wizard on relation-aware retrieval, but it still does not appear to represent general schemas like `X causes Y because of Z` or `controller : controlled-system :: governor : state` as reusable variable-bound abstractions.

### Local article research inside Wizard_Erasmus

`Wizard_Erasmus/articles/README.md` shows a good local article set, but it is mostly about:

- multi-agent collaboration
- working memory for long-horizon tasks
- coordination and agent reduction

That local article set is relevant to control flow and working memory, but it does not directly cover metaphor or analogy as a memory/reasoning primitive. That gap is why the web literature matters here.

## What current web research suggests

### 1. The right cognitive frame is structure mapping

Dedre Gentner's structure-mapping view treats metaphor and analogy as alignment of relational structure, not just shared surface features.

Useful source:
- Gentner and Bowdle, "Metaphor as Structure-Mapping" (Cambridge Handbook of Metaphor and Thought, 2008/2012): https://doi.org/10.1017/CBO9780511816802.008

This is the core theoretical match to your idea. Your `relation(a...)` and `relation(b...)` framing is essentially a structure-mapping problem.

### 2. Analogical prompting and structurally similar exemplars can improve LLM reasoning

Several recent papers support the practical value of relation-preserving analogy:

- Thought Propagation: analogical reuse of related solved problems improved complex reasoning and planning performance. Source: https://arxiv.org/abs/2310.03965
- Learning by Analogy: retrieving examples with similar computational graphs improved math word problem solving. Source: https://arxiv.org/abs/2411.16454
- Inductive Linguistic Reasoning with Large Language Models: analogical prompting improved low-resource linguistic reasoning relative to chain-of-thought baselines. Source: https://aclanthology.org/2025.findings-acl.1171/

The common pattern is not "use poetic metaphors." It is "retrieve or generate structurally aligned examples and let them guide reasoning."

### 3. LLMs still struggle with far analogies and deep metaphor understanding

The benefit is real, but it has limits:

- ARN: Analogical Reasoning on Narratives found that models can recognize near analogies much more easily than far cross-domain analogies; even large models struggled badly zero-shot. Source: https://aclanthology.org/2024.tacl-1.59/
- Sanchez-Bayona and Agerri (ACL Findings 2025) found LLM performance on metaphor interpretation was driven more by lexical overlap and sentence length than by deep metaphor understanding. Source: https://aclanthology.org/2025.findings-acl.898/
- Reimann et al. (JLCL 2025) similarly report weak domain-mapping ability for extended metaphor detection. Source: https://jlcl.org/article/view/287

So the evidence says:

- analogical structure can help reasoning
- raw metaphor understanding is still unreliable
- therefore the system should not trust free-form metaphor alone
- it should extract and score explicit relational structure

### 4. The design implication is "relational abstraction first, metaphor second"

The safest interpretation is:

- metaphor is useful when it exposes a reusable relational skeleton
- metaphor is harmful when it only adds vivid wording without precise role alignment

## Design conclusion for memory

Memory should not store only facts and chunks. It should also store abstractions of the form:

1. relation schema
2. role bindings
3. constraints on when transfer is valid
4. confidence and provenance
5. examples where the schema worked and failed

A useful stored unit looks like this:

```text
schema_id: dependency_failure_resolution
relation: depends_on(X, Y) and missing(Y) -> failure(X)
successful_transfer_examples:
  - compile(target) depends_on(header)
  - launch(app) depends_on(config)
  - ui_render(component) depends_on(state)
role_constraints:
  - Y must be prerequisite-like
  - failure must disappear when Y is restored
counterexamples:
  - correlated but non-causal co-occurrence
```

This is more powerful than plain vector memory because it supports:

- compression: one schema covers many episodes
- transfer: new cases can inherit old solution structure
- explanation: the system can say why a memory was retrieved
- controlled generalization: transfer only when role constraints match

## Design conclusion for thinking

Relational/metaphorical abstraction can help thinking in five concrete ways.

### 1. Better retrieval

If the current problem says "the app freezes because the event loop waits on itself," a purely lexical retriever may miss a stored case about "deadlock from self-dependency."

A relation-aware retriever can match:

- `depends_on(X, X)` or
- `waits_on(X, X)` or
- `controller blocks controlled process`

even when wording differs.

### 2. Better hypothesis generation

When the system sees a known schema, it can propose candidate causes:

- "this looks like a missing prerequisite"
- "this looks like a feedback loop"
- "this looks like state desynchronization"

That is exactly where metaphors can help: they generate candidate structure, not final truth.

### 3. Better explanation

Relations let the system answer in a grounded way:

- what depends on what
- what enables what
- what contrasts with what
- what is part of what

Cognos is already partially doing this.

### 4. Better multi-hop reasoning

Once a relation graph exists, the system can chain:

- `A depends_on B`
- `B produced_by C`
- `C blocked_by D`

This is closer to real reasoning than recalling a single chunk.

### 5. Better counterfactuals

If the schema is explicit, the system can ask:

- what if role `Y` had been present?
- what if the causal edge were removed?
- what if a different filler occupied the same role?

That is much harder with flat memories.

## Risks

This approach also has clear failure modes.

### 1. False analogy

Two situations may share vocabulary but not relation structure.

### 2. Over-transfer

The system may import a fix from one domain into another where the role constraints do not hold.

### 3. Surface bias

Current LLMs often confuse lexical similarity with structural similarity. The metaphor literature is a warning sign here.

### 4. Premature abstraction

If schemas are induced too early from too few examples, the memory becomes full of bad generalizations.

## What this means for these repos

### Best immediate fit for Wizard_Erasmus

Wizard should evolve `analogical_transfer` from marker matching into explicit schema matching.

Minimum upgrade path:

1. Extract relation tuples and small schemas from episodic/procedural memories.
2. Store role labels and constraints, not just edge names.
3. Rank analogies by structural fit first, lexical fit second.
4. Track transfer outcomes so good analogies get reinforced and bad analogies get penalized.
5. Add negative analogies: cases that looked similar but failed to transfer.

### Best immediate fit for Cognos

Cognos already has the better substrate for this.

Best next step:

1. Add schema nodes above sentence-level relation memories.
2. Cluster recurring relation patterns across documents and episodes.
3. Retrieve schemas for reasoning before raw relation sentences.
4. Use schema constraints to gate answer synthesis and action proposals.

## Practical representation to add

Both repos would benefit from a memory layer like:

```text
SchemaMemory
- schema_type
- arity
- roles
- relation_graph
- positive_examples
- negative_examples
- transfer_success_rate
- domain_scope
- provenance
- confidence
```

And a retrieval path like:

```text
query
-> extract candidate relation pattern
-> retrieve similar schemas
-> compare role bindings
-> score structural fit
-> retrieve supporting episodes
-> decide whether transfer is safe
```

## Final conclusion

The answer is not "LLMs benefit from metaphors" in the broad literary sense.

The stronger answer is:

- LLM systems can benefit from metaphor-like abstractions when those abstractions preserve relational structure.
- This is most useful for memory compression, retrieval, transfer, explanation, and counterfactual reasoning.
- Current LLMs are not reliable enough to treat free-form metaphor understanding as a trusted reasoning mechanism.
- Therefore the right implementation is explicit relational memory plus structure-mapping, not just prompting the model to "think in metaphors."

## Sources

Repo evidence:
- `Wizard_Erasmus/conversation_cognitive_enhancement.md`
- `Wizard_Erasmus/src/mcp/wizard_db.py`
- `Wizard_Erasmus/src/mcp/wizard_mcp_server.py`
- `Wizard_Erasmus/articles/README.md`
- `Cognos/src/training/memory_consolidator.cpp`
- `Cognos/src/orchestration/team_orchestrator.cpp`
- `Cognos/tests/roadmap_smoke.cpp`
- `Cognos/docs/cognos_implementation_roadmap.md`
- `Cognos/docs/hybrid_system_research_2026_04_13.md`

Web sources:
- Gentner and Bowdle, "Metaphor as Structure-Mapping": https://doi.org/10.1017/CBO9780511816802.008
- Thought Propagation: https://arxiv.org/abs/2310.03965
- Learning by Analogy: https://arxiv.org/abs/2411.16454
- Inductive Linguistic Reasoning with Large Language Models: https://aclanthology.org/2025.findings-acl.1171/
- ARN: Analogical Reasoning on Narratives: https://aclanthology.org/2024.tacl-1.59/
- Metaphor and Large Language Models: When Surface Features Matter More than Deep Understanding: https://aclanthology.org/2025.findings-acl.898/
- The Struggles of Large Language Models with Zero- and Few-Shot (Extended) Metaphor Detection: https://jlcl.org/article/view/287
