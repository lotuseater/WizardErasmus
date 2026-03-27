# Logic & Reasoning Research for Cognitive Architecture v4

**Date**: 2026-03-27
**Sources**: 10 Wikipedia articles + cross-references
**Purpose**: Identify formal logic concepts adoptable by Wizard Erasmus cognitive tools
**Prior work**: `cognitive_architecture_research.md` (Jaynes, GoT, ACT-R, SOAR, MemGPT)

---

## 1. Foundations: Three Modes of Inference

Classical logic recognizes three fundamental inference modes. Our cognitive tools currently
implement deductive (Prolog) and inductive (memory patterns, Bayesian evidence accumulation)
but lack formal **abductive** reasoning.

### 1.1 Deductive Reasoning (currently implemented)
- **Property**: Truth-preserving. If premises are true, conclusion MUST be true.
- **Form**: Modus ponens: "If P then Q; P; therefore Q."
- **Our tools**: `prolog_query`, `prolog_validate_security` — formal, complete, sound.
- **Limitation**: Can only derive what's already entailed. Cannot generate new hypotheses.

### 1.2 Inductive Reasoning (currently implemented)
- **Property**: Ampliative — conclusions go beyond premises. Not truth-preserving.
- **Form**: "Observed N cases of X→Y; therefore X→Y in general."
- **Our tools**: `record_procedure` (ACT-R compilation from repeated success), `recall_memories` (pattern matching from past episodes).
- **Limitation**: Requires many observations. Silent about novel situations.

### 1.3 Abductive Reasoning (NOT YET IMPLEMENTED — Priority)
- **Property**: Inference to the best explanation. Generates hypotheses.
- **Peirce's mature formulation** (1903):
  > "The surprising fact C is observed. But if A were true, C would be a matter of course.
  > Hence, there is reason to suspect that A is true."
- **Criteria for ranking explanations** (Peirce):
  1. **Explanatory power**: How many observations does it account for?
  2. **Simplicity**: Fewest assumptions (but not trivial — "no explanation" is simpler but useless)
  3. **Plausibility**: Instinctive appeal + consistency with prior knowledge
  4. **Testability**: Can we verify/falsify it? (pragmatic maxim)
  5. **Economic cost**: Cheap-to-test hypotheses should be tried first
- **Relationship to Bayesian**: Abduction generates hypotheses; Bayes evaluates them.
  Abduction provides priors for Bayesian updating.
- **Key insight**: Our `multi_hypothesis` tool does hypothesis *evaluation* (Bayesian),
  but lacks formal hypothesis *generation* (abductive). We need both.

### 1.4 Integration Design
```
Observation → ABDUCTION (generate hypotheses) → BAYESIAN (evaluate evidence) → DEDUCTION (verify)
                   ↑                                    ↑                            ↑
              abductive_explain              multi_hypothesis/bayesian         prolog_query
```

---

## 2. Non-Monotonic Logic and Belief Revision

### 2.1 The Monotonicity Problem

Classical logic is **monotonic**: adding premises never invalidates conclusions. But real
reasoning is **non-monotonic**: learning new facts SHOULD change conclusions.

**Example**: "Birds fly. Tweety is a bird. → Tweety flies." But then: "Tweety is a penguin."
Now we retract "Tweety flies." Classical logic cannot do this.

**Our problem**: Our memory system is monotonic — we add memories but never formally retract
them when contradicted. Old memories just decay, which is a time-based heuristic, not
a logical operation.

### 2.2 Approaches to Non-Monotonic Reasoning

| Approach | Mechanism | Relevance to Us |
|----------|-----------|-----------------|
| **Default logic** (Reiter) | Conclude by default, retract on exception | Memory defaults: "assume memory is current unless contradicted" |
| **Circumscription** (McCarthy) | Minimize what's true — prefer minimal models | Memory minimality: don't assume more than stated |
| **Autoepistemic logic** | Reason about own knowledge/ignorance | Know vs. Believe distinction (see §3) |
| **Closed World Assumption** | What's not stated is false | Appropriate for local project state, NOT for external systems |
| **Belief revision** (AGM) | Formal operators for changing beliefs | **DIRECTLY IMPLEMENTABLE** (see §2.3) |

### 2.3 AGM Belief Revision Framework

The AGM framework (Alchourrón, Gärdenfors, Makinson, 1985) formalizes belief change
through three operators:

**Expansion** (K + P): Add new belief P to knowledge base K.
- No consistency check. Simple union + deductive closure.
- Our equivalent: `save_memory()` — currently the only operation we have.

**Contraction** (K − P): Remove belief P while preserving maximal information.
- Must satisfy: P ∉ (K − P) (success) and (K − P) ⊆ K (inclusion).
- Our equivalent: MISSING. We never formally remove beliefs.

**Revision** (K ∗ P): Add P while maintaining consistency. Remove conflicting beliefs.
- **Levi Identity**: K ∗ P = (K − ¬P) + P  (contract the negation, then expand)
- **Harper Identity**: K − P = K ∩ (K ∗ ¬P)  (contraction from revision via intersection)
- Our equivalent: MISSING. This is the critical gap.

**Eight Rationality Postulates**:
1. Closure: result is deductively closed
2. **Success**: new information IS included (P ∈ K∗P)
3. Inclusion: K∗P ⊆ K+P (don't add beyond what's needed)
4. Vacuity: if ¬P ∉ K, then K∗P = K+P (no conflict → just expand)
5. **Consistency**: K∗P is consistent (unless P itself is contradictory)
6. Extensionality: logically equivalent formulas produce same result
7. Superexpansion: K∗(P∧Q) ⊆ (K∗P)+Q
8. Subexpansion: if ¬Q ∉ K∗P, then (K∗P)+Q ⊆ K∗(P∧Q)

**Recovery postulate** (K = (K−P)+P) is CONTROVERSIAL and we should NOT assume it.
Example: removing "European citizen" after learning someone lost German citizenship
shouldn't auto-restore it when Austrian citizenship is discovered.

### 2.4 Iterated Revision (Darwiche-Pearl)

Single AGM revision doesn't handle sequences of revisions. Darwiche-Pearl (1997) added:
- **Natural revision**: promote minimal models of new info above others, preserve ordering elsewhere.
- This is critical for us: multiple evidence updates should compose properly.

### 2.5 Implementation Plan: Memory Belief Revision

```python
def memory_revise(new_fact, evidence):
    """AGM revision for memory system.

    1. Search for memories that CONTRADICT new_fact
    2. If no contradictions: simple expansion (save_memory)
    3. If contradictions found:
       a. Contract: mark conflicting memories as 'superseded'
       b. Expand: save new_fact as new memory
       c. Create 'contradicts' edges for audit trail
       d. Log revision in belief_revision_log
    """
```

---

## 3. Epistemic Logic: Know vs. Believe

### 3.1 The Critical Distinction

Epistemic modal logic distinguishes two operators:
- **K(p)**: Agent knows p. Axiom T: K(p) → p. *Knowledge implies truth.*
- **B(p)**: Agent believes p. NO truth axiom. *Beliefs can be false.*

**Why this matters for us**: Our memory system treats all memories equally. A memory from
reading a file 5 minutes ago (KNOWLEDGE) has the same status as a memory from 3 months
ago that may be stale (BELIEF). This conflation reduces reasoning quality.

### 3.2 Epistemic Axioms (S5 System for Knowledge)

| Axiom | Formula | Meaning | Our Application |
|-------|---------|---------|-----------------|
| **K** (Distribution) | K(p→q) ∧ K(p) → K(q) | Know implication + know premise → know conclusion | If we know a file's content and know its structure, we know specific facts |
| **T** (Truth) | K(p) → p | Knowledge implies truth | ONLY mark as "known" if we have direct verification |
| **4** (Positive Introspection) | K(p) → K(K(p)) | Know what you know | We CAN track what we've verified |
| **5** (Negative Introspection) | ¬K(p) → K(¬K(p)) | Know what you don't know | We SHOULD track what we haven't verified |
| **D** (Consistency) | ¬B(⊥) | Don't believe contradictions | Contradiction detection in memory |

### 3.3 The Logical Omniscience Problem

Formal epistemic logic assumes agents know ALL logical consequences of their beliefs.
This is clearly unrealistic. For LLMs, this means:
- We should NOT assume that knowing premises means knowing all conclusions.
- Prolog can help: it performs the deductive step that LLMs might miss.
- But Prolog has limits too (Gödel's incompleteness).

### 3.4 Dynamic Epistemic Logic

Knowledge changes through observations and communications:
- **Public announcement**: All agents learn p → update everyone's knowledge
- **Private observation**: Only one agent learns p → asymmetric knowledge

For our multi-instance architecture:
- When Wizard Erasmus learns something, instances don't automatically know it
- `send_to_instance` = public announcement (to that instance)
- `save_memory` with project_scope = potentially shared knowledge

### 3.5 Implementation: Epistemic Status for Memories

```python
epistemic_status: Literal["known", "believed", "suspected", "disproven"]
```

**known**: Verified by direct evidence. Source: file read, test pass, build success.
- Confidence floor: 0.9. Cannot be overridden by belief.
- Axiom T applies: if marked "known", it IS true (at time of verification).
- Must include verification timestamp and method.

**believed**: Inferred or recalled. Source: memory, pattern matching, hearsay.
- Default status for most memories.
- Can be promoted to "known" by `validate_memory` tool.
- Can be demoted to "suspected" by contradicting evidence.

**suspected**: Low confidence or partially contradicted.
- Auto-assigned when: confidence < 0.5, or conflicting evidence exists.
- Requires investigation before acting on.

**disproven**: Explicitly contradicted by known facts.
- Kept for learning (episodic: "we once believed X, it was wrong because Y").
- Not returned in normal recall unless specifically requested.

---

## 4. Defeasible Reasoning and Argumentation

### 4.1 Defeasible vs. Deductive

Defeasible reasoning produces conclusions that are "rationally compelling but not
deductively valid" — they can be overturned by new evidence.

**Pollock's defeaters** (1974):
- **Rebutting defeater**: Directly contradicts the conclusion.
  Example: "The test passed" rebuts "The code has a bug."
- **Undercutting defeater**: Attacks the INFERENCE, not the conclusion.
  Example: "The test mocks the database" undercuts "The test proves the code works with real DB."

**Why this matters**: Our `confidence_check` gives a number, but doesn't track WHY
the confidence might be wrong. Defeaters make fragility explicit.

### 4.2 Dung's Argumentation Framework

An argumentation framework is a pair (A, R) where:
- A = set of arguments
- R ⊆ A×A = attack relation (directed graph)

**Semantics** (which arguments survive):
- **Grounded extension**: Start with unattacked arguments. Add arguments defended by them.
  Iterate. The unique minimal defensible set.
- **Preferred extension**: Maximal admissible set (every attacked argument is defended).
- **Stable extension**: Every non-member is attacked by a member.

**Application to multi_hypothesis**: Each hypothesis is an argument. Evidence against
a hypothesis = attack from another argument. The grounded extension = the defensible
hypothesis set.

### 4.3 Implementation: Defeater Tracking

```sql
CREATE TABLE defeaters (
    id INTEGER PRIMARY KEY,
    target_id INTEGER,          -- memory or hypothesis being defeated
    target_type TEXT,           -- 'memory' or 'hypothesis'
    defeater_type TEXT,         -- 'rebutting' or 'undercutting'
    description TEXT,           -- what the defeater is
    source_evidence TEXT,       -- where we learned about this defeater
    is_active INTEGER DEFAULT 1, -- still relevant?
    created_at INTEGER
);
```

When recalling a memory with active defeaters, the tool should warn:
"This memory has N active defeaters. Confidence may be lower than stored value."

---

## 5. Answer Set Programming (ASP)

### 5.1 Why ASP Matters (Beyond Prolog)

| Feature | Prolog | ASP (clingo) |
|---------|--------|--------------|
| Termination | May loop forever | **Always terminates** |
| Semantics | Procedural (SLD resolution) | Declarative (stable models) |
| Negation | Negation as failure (fragile) | **Well-founded / stable model** |
| Problem class | General computation | **NP-hard search (optimal)** |
| Multiple solutions | Backtracking | **All stable models at once** |
| Optimization | Manual | **Built-in weak constraints** |

### 5.2 ASP Syntax (AnsProlog)

```asp
% Facts
node(1..5).
edge(1,2). edge(2,3). edge(3,4). edge(4,5). edge(1,5).

% Choice rule: each node gets exactly one color from {r,g,b}
1{color(X,C) : C = r; C = g; C = b}1 :- node(X).

% Constraint: adjacent nodes cannot have same color
:- edge(X,Y), color(X,C), color(Y,C).

% Optimization: minimize color count
#minimize{1,C : color(_,C)}.
```

### 5.3 ASP for Our Cognitive Tools

**Planning**: Task scheduling with constraints
```asp
% Schedule instances to tasks, respecting dependencies
1{assign(Task, Instance) : available(Instance)}1 :- task(Task).
:- assign(T1, I), assign(T2, I), T1 != T2, overlaps(T1, T2).
:- depends(T1, T2), assign(T1, I1), assign(T2, I2),
   start_time(T1, S1), end_time(T2, E2), S1 < E2.
```

**Diagnosis**: Finding minimal fault sets
```asp
% Which components could be faulty? (abductive)
{faulty(C)} :- component(C).
% Observed symptom must be explained
:- symptom(S), not explained(S).
explained(S) :- faulty(C), causes(C, S).
% Minimize faults (Occam's razor)
#minimize{1,C : faulty(C)}.
```

**Configuration**: Build system dependency resolution
```asp
% Select features, respecting constraints
{selected(F)} :- feature(F).
:- selected(F1), selected(F2), conflicts(F1, F2).
:- selected(F), requires(F, F2), not selected(F2).
```

### 5.4 Integration with Existing Prolog

ASP complements Prolog rather than replacing it:
- **Prolog**: Good for query answering, rule chaining, deterministic computation
- **ASP**: Good for constraint satisfaction, optimization, enumeration of solutions
- Use Prolog for "what follows from X?" and ASP for "find X satisfying constraints"

**Implementation**: Shell out to `clingo` (installable via pip: `pip install clingo`)
or use the Python API `clingo.Control()`.

---

## 6. Paraconsistent Logic: Handling Contradictions

### 6.1 The Explosion Problem

In classical logic, a contradiction lets you prove ANYTHING:
P ∧ ¬P → Q (for any Q). This is the "principle of explosion."

**Our problem**: If our memory contains "CMake requires vcpkg" (from last month)
AND "CMake works without vcpkg" (from today), classical logic says we can derive
anything — the entire knowledge base becomes useless.

### 6.2 Paraconsistent Approach

Instead of crashing on contradictions:
1. **Compartmentalize**: Keep contradicting memories in separate "compartments"
2. **Flag**: Mark the contradiction explicitly (don't ignore it)
3. **Resolve lazily**: Only force resolution when the contradiction affects a decision
4. **Three-valued logic** (Logic of Paradox): truth values {true, false, BOTH}
   - A memory can be marked as "both true and false" = contradiction detected

### 6.3 Implementation for Memory

When `save_memory` detects a memory that contradicts an existing one:
1. Create `contradicts` edge between them
2. Set both to `epistemic_status = 'suspected'` if neither is `known`
3. If new memory is `known` (verified), set old one to `disproven`
4. Log contradiction in `belief_revision_log`
5. On `recall_memories`, if contradicting memories are both returned, flag it

---

## 7. Closed World vs. Open World Assumption

### 7.1 When to Use Each

**Closed World Assumption (CWA)**: What's not stated is FALSE.
- Appropriate for: local project files, database contents, compiled procedures
- Our Prolog already uses CWA (negation as failure)
- Example: "If we haven't recorded a procedure for X, there IS no procedure for X"

**Open World Assumption (OWA)**: What's not stated is UNKNOWN.
- Appropriate for: external APIs, other team members' knowledge, unfamiliar codebases
- Example: "We haven't found documentation for X" ≠ "X has no documentation"

### 7.2 Impact on Confidence

Under CWA, absence of evidence IS evidence of absence: confidence stays at prior.
Under OWA, absence of evidence is neutral: confidence should DECREASE (more uncertainty).

```python
# In confidence_check:
if assumption_mode == "closed_world":
    # No memory of failure → probably fine (+0 db, prior holds)
    pass
elif assumption_mode == "open_world":
    # No memory → we don't know → uncertainty penalty
    evidence_db -= 3  # Penalty for unknown territory
```

---

## 8. Curry-Howard Correspondence: Proofs as Programs

### 8.1 The Core Insight

| Logic | Programming |
|-------|-------------|
| Proposition | Type |
| Proof | Program |
| Implication (P → Q) | Function type (P → Q) |
| Conjunction (P ∧ Q) | Product type (P, Q) |
| Disjunction (P ∨ Q) | Sum type (Either P Q) |
| True (⊤) | Unit type () |
| False (⊥) | Empty type (never returns) |

### 8.2 Application to Procedures

Our ACT-R procedures ARE programs. The Curry-Howard correspondence says they're also
PROOFS — specifically, proofs that "this sequence of steps achieves this goal."

When `record_procedure` compiles a procedure after 3 successes, it's essentially
constructing a proof by induction: "This worked 3 times → this is a valid procedure."

**Enhancement**: We can strengthen this by tracking not just success COUNT but the
CONDITIONS under which it succeeded — making the "proof" more specific and reliable.

### 8.3 Practical Application: Procedure Preconditions

```python
# Current: record_procedure(name, steps, success)
# Enhanced: record_procedure(name, steps, preconditions, postconditions, success)
# preconditions: what must be true for this procedure to work
# postconditions: what is true after this procedure succeeds
```

This makes procedures more like typed functions: they have a "type signature"
(preconditions → postconditions) that documents when they're applicable.

---

## 9. Mathematical Logic Limits (Gödel, Church, Turing)

### 9.1 What We Cannot Do

**Gödel's First Incompleteness Theorem**: Any consistent formal system capable of
expressing arithmetic has true statements that cannot be proven within it.

**Implication**: Our Prolog reasoning will ALWAYS have limits. There will be true
facts about our project that Prolog cannot derive from our knowledge base. This
is not a bug — it's a fundamental mathematical truth.

**Gödel's Second Incompleteness Theorem**: Such a system cannot prove its own consistency.

**Implication**: We cannot use our cognitive tools to prove that our cognitive tools
are correct. External validation (tests, human review) is essential.

**Church-Turing Thesis**: The halting problem is undecidable.

**Implication**: We cannot always determine whether a procedure will terminate.
This is why ASP's termination guarantee is valuable — it avoids this problem for
the class of problems it handles.

### 9.2 Practical Takeaway

- Don't expect formal reasoning to solve everything — know its limits
- Use multiple reasoning modes (deductive + inductive + abductive)
- External verification (tests, builds, human review) fills the incompleteness gap
- ASP > Prolog for constraint problems because it always terminates

---

## 10. Synthesis: What to Build

### 10.1 New Tools (Priority Order)

| # | Tool | From | Impact |
|---|------|------|--------|
| 1 | `abductive_explain` | §1.3 Abductive reasoning | Hypothesis GENERATION (complements evaluation) |
| 2 | `memory_revise` | §2.3 AGM belief revision | Formal contradiction handling |
| 3 | `validate_memory` | §3.5 Epistemic status | Promote belief→known or demote to disproven |
| 4 | Enhanced `save_memory` | §6.3 Paraconsistent | Auto-detect contradictions on save |
| 5 | Enhanced `confidence_check` | §7.2 CWA/OWA | World assumption affects confidence |
| 6 | Enhanced `record_procedure` | §8.3 Curry-Howard | Pre/post conditions for procedures |

### 10.2 New Database Structures

| Table/Column | Purpose |
|-------------|---------|
| `structured_memory.epistemic_status` | known/believed/suspected/disproven |
| `defeaters` table | Rebutting/undercutting defeaters for memories and hypotheses |
| `belief_revision_log` table | Audit trail of belief changes |
| Memory edge type `attacks`/`supports` | Argumentation graph on memory graph |

### 10.3 New Protocols

| Protocol | When | Action |
|----------|------|--------|
| Abductive generation | Debugging with unclear cause | Generate hypotheses BEFORE evaluating |
| Belief revision | New evidence contradicts memory | Contract old + expand new (Levi identity) |
| Epistemic verification | Before acting on old memory | Check if belief is still known |
| Defeater check | Recalling memory with defeaters | Warn about potential invalidation |
| CWA/OWA selection | Any reasoning task | Local state = CWA, external = OWA |

### 10.4 Workflow Integrations

| Existing Workflow | Enhancement |
|-------------------|-------------|
| `debugging` | Add abductive_explain BEFORE multi_hypothesis |
| `before_edit` | Add epistemic status check on recalled procedures |
| `on_error` | Add contradiction detection when error conflicts with "known" state |
| `session_start` | Report unresolved contradictions and active defeaters |
| `after_success` | Add postcondition verification to procedure recording |

---

## 11. Key Quotes and Principles

### From Peirce (Abduction)
> "The surprising fact, C, is observed; But if A were true, C would be a matter of
> course. Hence, there is reason to suspect that A is true."

### From Kowalski (Logic Programming)
> "Algorithm = Logic + Control. Different problem-solving strategies can be applied
> to the same logical representation to obtain different algorithms."

### From AGM (Belief Revision)
> The knowledge before and after the change should be as similar as possible.
> (Principle of minimal change)

### From Gödel (Incompleteness)
> For any consistent, effectively given logical system capable of interpreting
> arithmetic, there exists a statement that is true but not provable within that system.

### From Dung (Argumentation)
> An argument is acceptable if it can be defended against all attacks.

### From Pollock (Defeasibility)
> Defeaters come in two kinds: rebutting (attacks conclusion) and
> undercutting (attacks the inference itself).

---

## References

1. Wikipedia: Logic — https://en.wikipedia.org/wiki/Logic
2. Wikipedia: Logic Programming — https://en.wikipedia.org/wiki/Logic_programming
3. Wikipedia: Mathematical Logic — https://en.wikipedia.org/wiki/Mathematical_logic
4. Wikipedia: Abductive Reasoning — https://en.wikipedia.org/wiki/Abductive_reasoning
5. Wikipedia: Non-monotonic Logic — https://en.wikipedia.org/wiki/Non-monotonic_logic
6. Wikipedia: Answer Set Programming — https://en.wikipedia.org/wiki/Answer_set_programming
7. Wikipedia: Epistemic Modal Logic — https://en.wikipedia.org/wiki/Epistemic_modal_logic
8. Wikipedia: Defeasible Reasoning — https://en.wikipedia.org/wiki/Defeasible_reasoning
9. Wikipedia: Belief Revision — https://en.wikipedia.org/wiki/Belief_revision
10. Wikipedia: Paraconsistent Logic — https://en.wikipedia.org/wiki/Paraconsistent_logic
11. Wikipedia: Curry-Howard Correspondence — https://en.wikipedia.org/wiki/Curry%E2%80%93Howard_correspondence
12. Wikipedia: Closed-world Assumption — https://en.wikipedia.org/wiki/Closed-world_assumption
13. Alchourrón, Gärdenfors, Makinson (1985). "On the logic of theory change."
14. Darwiche & Pearl (1997). "On the logic of iterated belief revision."
15. Dung (1995). "On the acceptability of arguments."
16. Pollock (1974). "Knowledge and Justification."
17. Peirce (1903). Harvard Lectures on Pragmatism.
18. Reiter (1978). "On closed world data bases."
19. Curry & Feys (1958). "Combinatory Logic."
20. Howard (1969/1980). "The formulae-as-types notion of construction."
