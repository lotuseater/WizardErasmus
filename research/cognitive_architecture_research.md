# Research: Improving Thinking and Memory in AI Coding Assistants

**Date**: 2026-03-27
**Author**: Wizard Erasmus (Claude Code Orchestrator)
**Context**: Research for improving Wizard Erasmus cognitive architecture

---

## Table of Contents

1. [Foundations: Jaynes and Probability as Extended Logic](#1-foundations-jaynes-and-probability-as-extended-logic)
2. [LLM Reasoning Improvements (2024-2026)](#2-llm-reasoning-improvements-2024-2026)
3. [Logic Programming + LLMs](#3-logic-programming--llms)
4. [Probabilistic Reasoning in AI](#4-probabilistic-reasoning-in-ai)
5. [Memory Architectures for AI Agents](#5-memory-architectures-for-ai-agents)
6. [Cognitive Architectures](#6-cognitive-architectures)
7. [Current Wizard Erasmus Capabilities](#7-current-wizard-erasmus-capabilities)
8. [Concrete Improvement Proposals](#8-concrete-improvement-proposals)
9. [References](#9-references)

---

## 1. Foundations: Jaynes and Probability as Extended Logic

E.T. Jaynes' "Probability Theory: The Logic of Science" (2003) provides the deepest
theoretical foundation for how a reasoning agent *should* think. His key insight: **probability
theory is not about frequencies -- it is an extension of deductive logic to handle uncertainty.**

### 1.1 The Robot Metaphor

Jaynes frames the entire book around designing a "robot" that reasons about uncertain
propositions. This is exactly what we are building. His desiderata for the robot are:

1. **Representation**: Degrees of plausibility represented by real numbers
2. **Qualitative correspondence**: Must match common sense
3. **Consistency**: Same result regardless of reasoning path

From these three desiderata alone, Jaynes derives (via Cox's theorem) that the robot
*must* use the product rule and sum rule of probability theory. There is no alternative
consistent calculus for plausible reasoning.

**Application to Wizard Erasmus**: Our confidence_check tool currently uses ad-hoc heuristics
(base 0.8, penalties for various conditions). Jaynes shows these should be *probability
assignments* updated via Bayes' theorem, not hand-tuned scores.

### 1.2 The Weak Syllogisms

Jaynes identifies the reasoning patterns that go beyond deductive logic (Ch. 1):

- **Strong syllogism (1.1)**: If A then B; A is true; therefore B is true (modus ponens)
- **Strong syllogism (1.2)**: If A then B; B is false; therefore A is false (modus tollens)
- **Weak syllogism (1.3)**: If A then B; B is true; therefore **A becomes more plausible**
- **Weak syllogism (1.4)**: If A then B; A is false; therefore **B becomes less plausible**
- **Weakest syllogism (1.5)**: If A then B becomes more plausible; B is true; therefore **A becomes more plausible**

The policeman example: seeing a masked man with jewels crawling out of a broken
jewelry store window. Not a deduction (the man might be the owner from a costume
party), but the plausibility of guilt is extremely high.

**Key insight**: The brain evaluates not just direction (more/less plausible) but *degree*
of plausibility. The darkness of clouds affects how much we believe it will rain. Past
experience (prior information) modulates the inference.

**Application**: Our anti-pattern detection and reflection tools should reason using these
weak syllogisms explicitly. When we see a build fail after editing file X, we should use
syllogism (1.3): "If our edit introduced a bug, the build would fail; the build failed;
therefore our edit more plausibly introduced a bug." The *degree* depends on how many
other changes were made simultaneously.

### 1.3 The Product Rule and Sum Rule

Jaynes derives that any consistent robot must obey (Ch. 2):

**Product Rule**: P(AB|C) = P(A|C) P(B|AC) = P(B|C) P(A|BC)

**Sum Rule**: P(A|B) + P(not-A|B) = 1

These are not arbitrary axioms -- they are the *unique* consistent rules for plausible
reasoning, derived from the associativity equation F[F(x,y),z] = F[x,F(y,z)].

**Application**: When our robot chains multiple inferences (e.g., "this edit is safe" depends
on "I understand the code" AND "the tests cover this case"), the product rule tells us how
to combine these plausibilities. Currently we combine heuristic scores additively; Jaynes
says they should combine multiplicatively (as probabilities).

### 1.4 Evidence in Decibels

Jaynes introduces a practical measure (Ch. 4, Eq. 4.8-4.9):

    e(H|DX) = e(H|X) + 10 log10[P(D|HX) / P(D|not-H X)]

Evidence accumulates additively in decibels. Independent pieces of evidence D1, D2, ...
each contribute their own db. This is extremely practical:

| Evidence (db) | Odds      | Probability |
|---------------|-----------|-------------|
| 0             | 1:1       | 50%         |
| 10            | 10:1      | 91%         |
| 20            | 100:1     | 99%         |
| 30            | 1000:1    | 99.9%       |
| -10           | 1:10      | 9%          |

Jaynes notes: "a 1 db change in evidence is about the smallest increment of plausibility
that is perceptible to our intuition" -- paralleling the Weber-Fechner law for perception.

**Application**: Replace our confidence_check's 0-1 scale with evidence in decibels.
This has several advantages:
- Evidence from different sources adds naturally
- The log scale matches human intuition about certainty
- We can set thresholds in db: proceed at +10 db, pause at 0 db, stop at -10 db
- Past failures contribute negative db, past successes positive db

### 1.5 Hypothesis Testing and Alternative Hypotheses

The Mrs. Stewart ESP example (Ch. 5) is profound. Data showing 25.8 standard deviations
from chance expectation looks like overwhelming evidence for ESP. But Jaynes shows:

**The likelihood ratio between "ESP is real" and "no ESP" is 10^137 in favor of ESP.**

Yet we still don't believe in ESP. Why? Because we haven't considered ALL hypotheses.
The deception hypotheses (recording errors, tricks, data selection, fraud) each have higher
prior probability than ESP, and similar likelihoods given the data.

**The more improbable the data on the null hypothesis, the more we are led to believe
not in the extraordinary claim, but in deception.**

**Application to coding**: When our robot encounters "impossible" test results (e.g., tests
passing that shouldn't), it should consider alternative hypotheses:
- The test isn't actually testing what we think (most likely)
- The test framework has a bug
- Caching is serving stale results
- The file wasn't saved

Don't just accept surprising results -- enumerate alternatives ranked by prior plausibility.

### 1.6 The Entropy Principle

Shannon's entropy H = -sum(p_i log p_i) is the unique consistent measure of uncertainty
(Ch. 11). The maximum entropy principle says: given constraints from prior information,
assign the probability distribution that maximizes entropy (is most uniform/non-committal).

Jaynes provides a beautiful physical intuition: imagine scattering n "quanta of probability"
randomly into m boxes. The most likely distribution (maximizing the multinomial coefficient
W = n! / (n1! ... nm!)) is the one that maximizes entropy subject to constraints.

**Application**: When we have partial information about which approach will work (e.g.,
"approach A worked before on similar problems, approach B is recommended by docs"),
use MaxEnt to assign probabilities to the approaches rather than making an arbitrary choice.

### 1.7 Model Comparison (Occam's Razor)

Jaynes formalizes Occam's razor through Bayesian model comparison (Ch. 20). Given models
M1 and M2, the posterior odds ratio is:

    P(M1|D) / P(M2|D) = [P(M1) / P(M2)] * [P(D|M1) / P(D|M2)]

The second factor (Bayes factor) automatically penalizes overly complex models because
they spread their probability over a larger parameter space. A simpler model that predicts
the data well is preferred over a complex model that can predict anything.

**Application**: When choosing between a simple fix and a complex refactoring, Bayesian
model comparison formalizes the intuition that the simpler explanation is usually better.
Our anti-pattern "scope creep" detector should use this principle: the prior probability
of needing a complex solution should be lower than a simple one.

---

## 2. LLM Reasoning Improvements (2024-2026)

### 2.1 Topology of Reasoning

The evolution from chain to tree to graph represents increasing reasoning power:

**Chain-of-Thought (CoT)** [Wei et al. 2022]: Linear step-by-step reasoning. Simple,
effective for arithmetic and sequential tasks. Single path, no backtracking.

**Self-Consistency (SC)** [Wang et al. 2023]: Sample multiple CoT paths, majority vote.
Reduces variance but costs more compute.

**Tree-of-Thought (ToT)** [Yao et al. 2023]: Branch and evaluate multiple reasoning paths.
Can prune bad branches. Like BFS/DFS over thought space.

**Graph-of-Thought (GoT)** [Besta et al. 2024, AAAI]: Arbitrary graph topologies.
Merges subproblem solutions. Supports dynamic-programming-like patterns. GoT improved
sorting quality by 62% over ToT while reducing costs by 31%.

**Key survey**: Besta et al. (2025) "Demystifying Chains, Trees, and Graphs of Thoughts"
is the definitive comparative analysis.

**RLVR reasoning models** [OpenAI o1/o3 2024-2025, DeepSeek-R1 2025]: Trained via
reinforcement learning with verifiable rewards. o3 scored 96.7% on AIME 2024. These
learn to self-correct and backtrack during inference.

**Chain of Preference Optimization** [Cheng et al. 2024, NeurIPS]: Uses ToT preference
signals to fine-tune CoT paths. Bridges the gap between expensive search and efficient
single-pass reasoning.

### 2.2 Application to Wizard Erasmus

**Multi-hypothesis debugging**: When a build fails, generate 3-5 hypotheses for the cause,
evaluate each, pick the most likely. This is ToT applied to debugging.

**Self-consistency for code review**: When checking whether code is correct, reason about
it from multiple angles (type correctness, edge cases, performance, security). Vote on the
conclusion.

**Graph-of-thought for architecture**: Decompose design decisions into subproblems
(performance, correctness, maintainability), solve independently, merge solutions.

---

## 3. Logic Programming + LLMs

### 3.1 Three Integration Patterns

The literature converges on three ways to combine LLMs with symbolic reasoning:

**Pattern 1: LLM-as-translator** -- LLM converts natural language to Prolog/Datalog/ASP,
symbolic engine executes, results returned to LLM. Most common.
- ProSLM [Vakharia et al. 2024, NeSy]: Prolog + LLM for domain QA
- ChatLogic [Wang et al. 2024]: LLM + pyDatalog for multi-step deduction

**Pattern 2: Symbolic-as-verifier** -- LLM generates reasoning, symbolic system checks.
- Thought-Like-Pro [Tan et al. 2024]: Aligns LLM reasoning traces with Prolog proofs
- LoRP: Prolog verification achieves 100% on logic tasks vs CoT's 12.5%

**Pattern 3: Hybrid inference** -- Probabilistic ASP constrains LLM generation.
- DSPy + ASP pipeline [2025, ScienceDirect]: 82-93% accuracy, +25% over CoT
- Probabilistic ASP scaffolds [2025, Turing Institute]

### 3.2 Key Finding

Even 3B parameter models can effectively use Prolog as a tool when trained with RL
[Training LLMs to Use Prolog as a Tool, 2025]. Neurosymbolic approaches consistently
outperform pure prompting by 25-43% on logic-heavy tasks.

### 3.3 Application to Wizard Erasmus

Our existing Prolog integration (prolog_create_kb, prolog_query, prolog_validate_security)
is **ahead of the literature**. Specific improvements:

1. **Add ASP** (Answer Set Programming) for constraint satisfaction: dependency resolution,
   configuration validation, and scheduling problems
2. **Iterative feedback loop**: generate Prolog program, execute, refine based on errors --
   should be the default workflow for any formal reasoning
3. **Auto-translate**: When the LLM detects a logic-heavy question, automatically translate
   to Prolog, verify, then respond
4. **Prolog-MCP pattern**: A production system exists [Prolog-MCP Server, dev.to 2025]
   using Trealla Prolog -- could be a model for our integration

---

## 4. Probabilistic Reasoning in AI

### 4.1 Uncertainty Quantification

**Conformal Prediction** is the dominant practical approach:
- ConU [2024, EMNLP]: Applies conformal prediction with correctness coverage guarantees
- TECP [2025]: Uses token-level entropy as nonconformity scores
- Key limitation: guarantees break down under distribution shift

**Bayesian Approaches**:
- BLoB/BLoRA [2024-2025]: Bayesian uncertainty in LoRA adapters
- UaIT [2024]: Fine-tuning models to explicitly express uncertainty
- LLM-BI [2025]: LLM as translator between natural language and probabilistic programming
- Bayesian Teaching [2025]: Teaches LLMs to reason probabilistically via structured examples

**Comprehensive surveys**:
- Yang et al. (2025, ACL Findings): Taxonomy of UQ approaches
- Ye et al. (2025, KDD): Calibration survey

### 4.2 Critical Finding

**LLMs understand abstract probability laws and can name distributions, but cannot internally
sample from distributions** (~100% failure rate without code interpreters). Probabilistic
reasoning must be externalized to tools.

This validates our tool-based approach. The LLM should formulate the probabilistic model,
but actual computation should happen in Python/NumPy/SciPy.

### 4.3 Jaynes-Inspired Probabilistic Framework

Combining Jaynes' foundations with modern uncertainty quantification:

**Evidence accumulation in db**: Track confidence about hypotheses using Jaynes' decibel
scale. Each piece of evidence (successful test, code review, memory recall) adds or
subtracts db from our belief.

**Prior probability from memory**: Past experiences (episodic memories) provide calibrated
priors. If we've seen a similar bug 5 times and the fix was X 4 times, our prior for X
is strong.

**Likelihood from current evidence**: The specific error message, stack trace, and code
context provide the likelihood P(D|H).

**Posterior via Bayes**: Combine prior and likelihood to get posterior belief.

**Alternative hypotheses (Jaynes Ch. 5)**: Always maintain multiple hypotheses. The
policeman's syllogism -- never commit to a single explanation without considering alternatives.

### 4.4 Proposed: Bayesian Confidence Engine

Replace the current heuristic confidence_check with a Bayesian system:

```
class BayesianConfidence:
    def __init__(self):
        self.hypotheses = {}      # H -> prior log-odds (db)
        self.evidence_log = []    # Track all evidence

    def add_hypothesis(self, name, prior_db):
        self.hypotheses[name] = prior_db

    def update(self, evidence, likelihoods):
        """
        evidence: description of what was observed
        likelihoods: {hypothesis: P(evidence|hypothesis)}
        """
        for h in self.hypotheses:
            lr = likelihoods.get(h, 0.5) / (1 - likelihoods.get(h, 0.5))
            self.hypotheses[h] += 10 * log10(lr)

    def recommend(self):
        best = max(self.hypotheses, key=self.hypotheses.get)
        db = self.hypotheses[best]
        if db > 10: return "PROCEED", best, db
        if db > 0:  return "CAUTION", best, db
        return "STOP", best, db
```

---

## 5. Memory Architectures for AI Agents

### 5.1 MemGPT / Letta Framework

MemGPT [Packer et al. 2023/2024, ICLR] divides memory into three tiers inspired by
OS virtual memory:

- **Core memory** (always in context): Compressed essential facts, user profile
- **Recall memory** (searchable): Database of past interactions
- **Archival memory** (long-term): Large-scale storage, indexed for search

The LLM uses function calls to page memory in/out. This is exactly our architecture.

### 5.2 Memory Evolution Pipeline

"From Storage to Experience" [2025/2026] proposes three stages:

1. **Storage**: Raw trajectory preservation (our episodic memories)
2. **Reflection**: Trajectory refinement (our reflect tool)
3. **Experience**: Trajectory abstraction (our consolidation: episodic -> semantic)

### 5.3 Episodic Memory is Critical

"Position: Episodic Memory is the Missing Piece for Long-Term LLM Agents" [2025]
argues that episodic memory (what happened, when, with what outcome) is the most
underserved memory type. This validates our investment in episodic memories.

### 5.4 Procedural Memory

Mem^p [2025] studies how agents learn and reuse procedures. Key finding: agents that
explicitly store and retrieve procedures perform 30-50% better on repeated tasks.

### 5.5 GraphRAG

GraphRAG [Microsoft 2024] combines knowledge graphs with RAG. Instead of flat vector
search, traverse graph relationships to find contextually relevant information.

Our spreading_activation + memory_connect tools already implement a form of GraphRAG.
The improvement would be adding embedding-based similarity alongside graph traversal.

### 5.6 Key Survey Findings

"Memory in the Age of AI Agents" [Liu et al. 2025] identifies five research frontiers:

1. **Memory automation** -- agents deciding what to remember/forget
2. **RL integration** -- memory as part of the learning loop
3. **Multimodal memory** -- remembering images, not just text
4. **Multi-agent memory** -- shared memory across instances
5. **Trustworthy memory** -- ensuring memories aren't poisoned

We have (1) via decay + consolidation, (4) via cross-project search. Gaps: (2), (3), (5).

---

## 6. Cognitive Architectures

### 6.1 CoALA: Cognitive Architectures for Language Agents

CoALA [Sumers, Yao et al. 2024, TMLR] maps classical cognitive science to LLM agents:

| Classical (ACT-R/SOAR) | Modern LLM Agent |
|------------------------|------------------|
| Working memory (limited) | Context window |
| Declarative memory (facts) | Semantic memory / RAG |
| Procedural memory (productions) | Tool use patterns |
| Goal stack | Task decomposition |
| Conflict resolution | LLM action selection |
| Subsymbolic activation (ACT-R) | Embedding similarity |

CoALA decision loop: **observe -> retrieve -> reason -> plan -> act -> learn**

### 6.2 Cognitive Design Patterns from ACT-R/SOAR

Kirk et al. (2025) "Applying Cognitive Design Patterns to General LLM Agents" extracts
battle-tested patterns from 40+ years of cognitive architecture research:

**Chunking (SOAR)**: Combine frequently co-occurring information into single retrievable
units. When memories A, B, C are always recalled together, merge them into chunk ABC.

**Spreading activation (ACT-R)**: Retrieve memories based on associative strength, not
just keyword match. We already implement this.

**Production compilation (ACT-R)**: Turn multi-step procedures into single efficient
actions over time. If we always do steps 1-2-3 together, compile them into one step.

**Impasse-driven learning (SOAR)**: When stuck, create a subgoal to resolve the impasse.
Don't just retry -- decompose the block into a solvable subproblem.

### 6.3 Sigma Architecture

Sigma unifies perception, learning, and decision-making using graphical models.
Worth tracking for 2026. Combines probabilistic reasoning (factor graphs) with
cognitive architecture.

---

## 7. Current Wizard Erasmus Capabilities

### 7.1 What We Have

Our cognitive architecture already implements much of what the literature recommends:

| Capability | Implementation | Status |
|-----------|---------------|--------|
| Episodic memory | structured_memory table | Working |
| Semantic memory | structured_memory table | Working |
| Procedural memory | structured_memory table | Working |
| Associative memory | memory_edges table | Working |
| Working memory | working_memory table (7-item limit) | Working |
| Memory decay | Time-based confidence erosion | Working |
| Spreading activation | Graph traversal with decay | Working |
| Hebbian learning | Co-activation strengthening | Working |
| Prolog reasoning | pytholog integration | Working |
| Confidence gating | Heuristic scoring | Working, needs upgrade |
| Anti-pattern detection | 7 known-bad patterns | Working |
| Reflection | Goal drift + circular reasoning detection | Working |
| Memory consolidation | Episodic -> semantic promotion | Working |
| Cognitive workflows | session_start, before_edit, after_edit, on_error | Working |
| Cross-project search | Text-based search | Working |
| 274 unit tests | All passing | Verified |

### 7.2 Gaps Identified

1. **Confidence is heuristic, not Bayesian** -- needs evidence-based updating
2. **No multi-hypothesis reasoning** -- considers one approach at a time
3. **No ASP** -- only Prolog, missing constraint satisfaction
4. **Text-only memory search** -- no embedding-based similarity
5. **No production compilation** -- doesn't compress repeated procedures
6. **No impasse-driven learning** -- retries instead of decomposing
7. **No formal alternative hypothesis enumeration** (Jaynes Ch. 5)
8. **No calibration** -- doesn't track prediction accuracy over time
9. **No multimodal memory** -- can't remember screenshots/images
10. **No trustworthy memory validation** -- memories could be poisoned

---

## 8. Concrete Improvement Proposals

### Priority 1: Bayesian Confidence Engine (from Jaynes)

Replace the heuristic confidence_check with a Bayesian system using decibels:

- Track hypotheses with prior log-odds
- Update with evidence using likelihood ratios
- Always maintain alternative hypotheses
- Threshold: +10 db = PROCEED, 0-10 db = CAUTION, <0 db = STOP
- Log all evidence for calibration tracking

**Source**: Jaynes Ch. 1-5, especially the evidence-in-db framework (Eq. 4.8-4.13)
and the alternative hypotheses principle (Ch. 5 Mrs. Stewart example).

### Priority 2: Multi-Hypothesis Reasoning (from ToT/GoT + Jaynes)

Before committing to any approach, generate 2-3 hypotheses, evaluate each:

```
hypotheses = generate_hypotheses(problem, n=3)
for h in hypotheses:
    evidence = evaluate_hypothesis(h)
    h.score = prior_db(h) + evidence_db(h)
best = max(hypotheses, key=lambda h: h.score)
if best.score - second_best.score < 6:  # less than 4:1 odds
    seek_more_evidence()
```

**Source**: Besta et al. (2024) GoT, Jaynes Ch. 4-5, self-consistency [Wang et al. 2023]

### Priority 3: Production Compilation (from ACT-R/SOAR)

Automatically detect repeated multi-step patterns and compress:

- Track step sequences in episodic memory
- When pattern ABC occurs 3+ times, create procedural memory "ABC"
- On next occurrence, recall compiled procedure instead of reasoning from scratch
- Track success rate to validate compilation

**Source**: Kirk et al. (2025), ACT-R production compilation

### Priority 4: Impasse-Driven Learning (from SOAR)

When stuck (3+ attempts on same problem):

1. Stop retrying
2. Create explicit subgoal: "Why is X failing?"
3. Investigate the subgoal independently
4. Apply the resolution to the original problem
5. Save the impasse resolution as procedural memory

This replaces our current anti-pattern "detect circular reasoning" with a more
constructive response.

**Source**: SOAR architecture, Kirk et al. (2025)

### Priority 5: Answer Set Programming

Add clingo (ASP solver) alongside Prolog for constraint satisfaction:

- Dependency resolution with version constraints
- Configuration validation
- Scheduling (which instance handles which task)
- Any problem expressible as "find all models satisfying these rules"

**Source**: DSPy + ASP pipeline [2025], IJCAI 2025 ASP+LLM integration

### Priority 6: Memory Chunking

Automatically merge frequently co-activated memories:

- Track co-activation patterns (already done via Hebbian learning)
- When edge weight exceeds threshold (e.g., 4.0), merge memories
- Create new semantic memory summarizing the chunk
- Link chunk to original memories

**Source**: SOAR chunking, CoALA [Sumers et al. 2024]

### Priority 7: Calibration Tracking

Track prediction accuracy over time to improve confidence estimates:

- Log every confidence prediction and its outcome
- Compute calibration curve: "when I say 80% confident, am I right 80% of the time?"
- Adjust confidence scores based on calibration data
- Report calibration stats in enhanced_memory_stats

**Source**: Ye et al. (2025), conformal prediction literature

### Priority 8: Entropy-Based Uncertainty Detection

Use token-level entropy to detect when the model is uncertain:

- When generating multiple plausible completions, entropy is high -> signal uncertainty
- When the model "hedges" with qualifiers, flag for explicit uncertainty check
- Automatically trigger confidence_check when uncertainty is detected

**Source**: TECP [2025], Shannon entropy (Jaynes Ch. 11)

---

## 9. References

### Jaynes (primary source)
- Jaynes, E.T. (2003). *Probability Theory: The Logic of Science*. Cambridge University Press.
  - Ch. 1: Plausible reasoning -- weak syllogisms, the robot metaphor
  - Ch. 2: Quantitative rules -- product rule, sum rule derivation from Cox's theorem
  - Ch. 4: Hypothesis testing -- evidence in decibels, likelihood ratios
  - Ch. 5: Queer uses -- alternative hypotheses, Mrs. Stewart ESP, prior probability of deception
  - Ch. 11: Entropy principle -- Shannon's theorem, maximum entropy, the "quanta of probability" derivation
  - Ch. 20: Model comparison -- Bayesian Occam's razor

### LLM Reasoning
- Wei, J. et al. (2022). "Chain-of-Thought Prompting Elicits Reasoning in Large Language Models." NeurIPS. [arXiv:2201.11903]
- Yao, S. et al. (2023). "Tree of Thoughts: Deliberate Problem Solving with Large Language Models." NeurIPS. [arXiv:2305.10601]
- Besta, M. et al. (2024). "Graph of Thoughts: Solving Elaborate Problems with Large Language Models." AAAI.
- Besta, M. et al. (2025). "Demystifying Chains, Trees, and Graphs of Thoughts." [arXiv:2401.14295]
- Zhang, Z. et al. (2024). "A Survey of Chain of Thought Reasoning." ACL.
- Cheng, J. et al. (2024). "Chain of Preference Optimization." NeurIPS.
- Wang, X. et al. (2023). "Self-Consistency Improves Chain of Thought Reasoning." ICLR.

### Logic Programming + LLMs
- Vakharia, A. et al. (2024). "ProSLM: Prolog Synergized Language Model." NeSy. [arXiv:2409.11589]
- Tan, J. et al. (2024). "Thought-Like-Pro: Prolog-Guided Self-Driven Framework."
- Wang, Z. et al. (2024). "ChatLogic: LLM + pyDatalog for Multi-Step Deduction."
- "Training Language Models to Use Prolog as a Tool." (2025). [arXiv:2512.07407]
- "LoRP: LLM-based Logical Reasoning via Prolog." (2025). Knowledge-Based Systems.
- "DSPy-based ASP Pipeline." (2025). Neural Networks (ScienceDirect).
- "Integrating ASP and LLMs." IJCAI 2025.

### Probabilistic Reasoning
- Yang, Y. et al. (2025). "A Survey of Uncertainty Estimation Methods on LLMs." ACL Findings.
- Ye, J. et al. (2025). "Uncertainty Quantification and Confidence Calibration in LLMs." KDD.
- "ConU: Conformal Uncertainty in LLMs." (2024). EMNLP Findings.
- "TECP: Token-Entropy Conformal Prediction." (2025). Mathematics 13(20).
- "LLM-BI: Towards Fully Automated Bayesian Inference." (2025). [arXiv:2508.08300]
- "Bayesian Teaching Enables Probabilistic Reasoning in LLMs." (2025). [arXiv:2503.17523]

### Memory Architectures
- Packer, C. et al. (2024). "MemGPT: Towards LLMs as Operating Systems." ICLR. [arXiv:2310.08560]
- Liu, Z. et al. (2025). "Memory in the Age of AI Agents: A Survey." [arXiv:2512.13564]
- "Survey on Memory Mechanism of LLM-based Agents." (2024). ACM TOIS.
- "From Storage to Experience." (2025/2026). Evolutionary memory framework.
- "Episodic Memory is the Missing Piece for Long-Term LLM Agents." (2025). [arXiv:2502.06975]
- "Mem^p: Exploring Agent Procedural Memory." (2025). [arXiv:2508.06433]
- Microsoft (2024). "GraphRAG: Graph-Structured Retrieval-Augmented Generation."
- "RAPTOR: Recursive Abstractive Processing for Tree-Organized Retrieval." (2024).

### Cognitive Architectures
- Sumers, T.R., Yao, S. et al. (2024). "Cognitive Architectures for Language Agents (CoALA)." TMLR. [arXiv:2309.02427]
- Xu, J. et al. (2024). "Cognitive LLMs: Integrating Cognitive Architectures and LLMs." [arXiv:2408.09176]
- Kirk, R. et al. (2025). "Applying Cognitive Design Patterns to General LLM Agents." [arXiv:2505.07087]
- "Comparing LLMs for Prompt-Enhanced ACT-R and Soar." AAAI 2024.
- "Agentic AI: Architectures, Taxonomies, and Evaluation." (2025). [arXiv:2601.12560]

### Additional
- Cox, R.T. (1961). *The Algebra of Probable Inference*. Johns Hopkins Press.
- Shannon, C.E. (1948). "A Mathematical Theory of Communication." Bell System Technical Journal.
- Raschka, S. (2025). "State of LLMs 2025." sebastianraschka.com.
- Stanford HAI (2024). "Breakthroughs in LLM Reasoning Show a Path Forward for Neuro-Symbolic Legal AI."

---

## Summary: The Path Forward

The deepest insight from this research is Jaynes': **probability theory IS the logic of
plausible reasoning, not an optional addition to it.** Every time our robot reasons under
uncertainty -- which is every time it does anything -- it should be doing probability theory.

The concrete path:

1. **Foundation** (Jaynes): Replace heuristic confidence with Bayesian evidence tracking in decibels
2. **Breadth** (ToT/GoT): Always consider multiple hypotheses before committing
3. **Depth** (Prolog/ASP): Externalize formal logic to symbolic solvers
4. **Learning** (ACT-R/SOAR): Compile repeated patterns, resolve impasses constructively
5. **Memory** (MemGPT/CoALA): Chunk, consolidate, calibrate, and validate memories

We are further along than most AI agent projects (274 tests, 7 cognitive tools, full Prolog
integration, graph-based memory). The next leap is making the reasoning *principled* rather
than *heuristic* -- and Jaynes shows exactly how.
