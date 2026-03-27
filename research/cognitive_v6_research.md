# Cognitive Architecture v6 Research: Metacognition, Spaced Repetition, and Counterfactual Reasoning

**Date**: 2026-03-27
**Status**: Research complete, improvements implemented
**Session**: 6 (continuing from v5 coding workflow automation)

## 1. Research Domains Explored

### 1.1 Metacognitive Monitoring (SOFAI-LM Pattern)

**Core idea**: Not all tasks need the same level of reasoning. A "metacognitive monitor"
decides whether to use fast (compiled procedure, System 1) or slow (deliberative, System 2)
processing — analogous to Kahneman's dual-process theory.

**Key papers**:
- **SOFAI-LM** (IBM Research, AAAI 2026): Coordinates a fast LLM with a slower LRM through
  metacognition. The metacognitive module assesses solution quality and decides whether to
  escalate. Achieves LRM-level accuracy with significantly lower inference time.
  - Source: https://research.ibm.com/publications/sofai-lm-a-cognitive-architecture-for-building-efficient-and-reliable-reasoning-systems-with-llms
- **Language Models Coupled with Metacognition Can Outperform Reasoning Models** (arXiv 2508.17959,
  Aug 2025): SOFAI-LM couples a fast LLM with iterative metacognitive feedback, enabling
  progressive solution refinement.
- **Truly Self-Improving Agents Require Intrinsic Metacognitive Learning** (ICML 2025):
  Three components: metacognitive knowledge (self-assessment), metacognitive planning
  (deciding what/how to learn), metacognitive evaluation (reflecting on learning).
  - Source: https://openreview.net/forum?id=4KhDd0Ozqe
- **Language Models Are Capable of Metacognitive Monitoring and Control** (arXiv 2505.13763,
  Oct 2025): Neurofeedback paradigm showing LLMs can monitor, report, and control
  internal activations.
- **Towards Understanding Metacognition in Large Reasoning Models** (OpenReview 2025):
  Evaluates difficulty awareness, confidence adjustment, task decomposition, strategy revision.

**Implementation for Wizard Erasmus**: Add `metacognitive_route` tool that:
1. Checks if a compiled procedure exists (ACT-R → fast path)
2. Evaluates task complexity (keyword analysis)
3. Checks confidence level for the domain
4. Recommends System 1 (follow procedure) or System 2 (deliberative reasoning)
5. Logs the decision for calibration

### 1.2 Spaced Repetition and Ebbinghaus Forgetting Curves

**Core idea**: Current memory decay is a crude step function (7d=1.0, 30d=0.8, 90d=0.5,
180d+=0.2). Ebbinghaus's forgetting curve shows exponential decay, but memories get
*stronger* each time they're reviewed. The SM-2 algorithm (SuperMemo) formalizes this.

**Key research**:
- **Ebbinghaus (1885)**: R = e^(-t/S) where R=retention, t=time, S=memory strength.
  Strength increases with each successful recall.
- **SM-2 Algorithm** (Wozniak 1987): Tracks `ease_factor` (difficulty), `interval`
  (days between reviews), `repetitions` (successful recalls). After each recall:
  - interval(n+1) = interval(n) * ease_factor
  - ease_factor adjusts based on recall quality
- **Human-like Forgetting Curves in Deep Neural Networks** (arXiv 2506.12034, June 2025):
  Multi-Layer Perceptrons exhibit human-like forgetting curves. Knowledge becomes
  increasingly robust through scheduled reviews.
- **SSP-MMC** (2025): Uses 220M memory behavior records to construct memory models.
  ML-driven adaptive systems reduce unnecessary reviews by 15-20% while improving
  long-term retention by 10-15%.

**Implementation for Wizard Erasmus**:
1. Add `strength`, `ease_factor`, `review_interval`, `next_review` columns to structured_memory
2. Replace step-function freshness with Ebbinghaus exponential: R = e^(-t/S)
3. On each memory access, strengthen: strength *= 1 + 0.1 * ease_factor
4. `spaced_review` tool returns memories due for review (next_review <= now)
5. After successful use, extend interval: interval *= ease_factor

### 1.3 Counterfactual Reasoning

**Core idea**: "What if X had not happened, would Y still happen?" — a reasoning mode
missing from our toolkit. We have deductive, inductive, abductive, but not counterfactual.

**Key papers**:
- **Abstract Counterfactuals for Language Model Agents** (arXiv 2506.02946, 2025):
  Reasons about how agents would behave in alternative settings without white-box access.
  Abstract counterfactuals outperform token-level ones in semantic consistency.
- **Counterfactual Causal Inference in Natural Language** (arXiv 2410.06392, 2025):
  Structured framework for causal reasoning in natural language contexts.
- **CaCo-CoT** (2025): Causal-Consistency Chain-of-Thought framework bolsters
  faithfulness and causality through multi-agent collaboration.
- **Theory of Mind with Counterfactual Reflection** (2025): Agent predicts response,
  compares to actual, then engages in counterfactual thinking to revise model.

**Implementation for Wizard Erasmus**: Add `counterfactual_reason` tool that:
1. Takes an observed outcome and a "what if" scenario
2. Searches memory for similar situations with different conditions
3. Evaluates causal chain: which factors were necessary vs. coincidental
4. Returns alternative outcomes with confidence levels
5. Useful for root cause analysis: "What if I hadn't changed X, would the bug still exist?"

### 1.4 Hierarchical Task Networks (HTN Planning)

**Core idea**: Complex tasks decompose into subtask hierarchies with preconditions.
Enhances the SOAR impasse resolution with structured decomposition.

**Key papers**:
- **ChatHTN** (ICML 2025, arXiv 2505.11814): Interleaves symbolic HTN planning with
  LLM-generated decompositions. Provably sound — any plan correctly achieves input tasks.
  - Source: https://proceedings.mlr.press/v288/munoz-avila25a.html
- **HiP: Hierarchical Planning for Language Agents** (2025): LLMs generate HTN-style
  decompositions, outperforming flat ReAct-style agents on complex tasks.
- **GPT-HTN-Planner** (GitHub): Creates complex plans from natural language, convertible
  to executable form.

**Not implemented this session** — the existing SOAR impasse + subgoal decomposition covers
most of this ground. HTN would add precondition/postcondition tracking and method selection,
which could be a future enhancement.

### 1.5 Experience Replay and Memory Consolidation

**Core idea**: Enhanced "sleep" cycle that replays recent experiences, discovers patterns,
and creates new associations. Current `memory_consolidate` is too simple.

**Key papers**:
- **Language Models Need Sleep** (OpenReview, ICLR 2026): Two stages — Memory Consolidation
  (parameter expansion + knowledge seeding) and Dreaming (self-improvement via synthetic data).
  - Source: https://openreview.net/forum?id=iiZy6xyVVE
- **Memory in the Age of AI Agents** (arXiv 2512.13564, Dec 2025): Comprehensive taxonomy:
  Formation → Evolution → Retrieval. During "sleep", systems reorganize, de-duplicate,
  and abstract memory entries.
- **MAGMA** (2026): Multi-Graph based Agentic Memory Architecture for structured
  long-horizon reasoning.
- **EverMemOS** (2026): Self-Organizing Memory Operating System.
- **Sleep-like unsupervised replay** (Nature Communications 2022): Reduces catastrophic
  forgetting by replaying recently learned memories alongside relevant old memories.

**Implementation for Wizard Erasmus**: Enhance `experience_replay` in memory_consolidate:
1. Find recent episodic memories (last 7 days)
2. Extract common patterns across episodes (co-occurring keywords)
3. Create new semantic memories summarizing patterns
4. Discover implicit associations between memories not yet linked
5. Strengthen links between temporally proximate episodes

### 1.6 Analogical Reasoning (Structure Mapping)

**Key papers**:
- **Analogical Reasoning as Core AGI Capability** (AI and Ethics, Springer 2025):
  Analogy enables structural generalization, conceptual compression, human-compatible meaning.
- **LLMs as Models for Analogical Reasoning** (arXiv 2406.13803, ScienceDirect 2025):
  LLMs can sometimes match humans in analogical reasoning tasks.
- **Can LLMs Help Improve Analogical Reasoning for Strategic Decisions?** (arXiv 2505.00603):
  Structure mapping between disparate domains.

**Implementation for Wizard Erasmus**: Add `analogical_transfer` tool that:
1. Takes a current problem description
2. Searches across all projects for structurally similar situations
3. Scores by structural similarity (shared relationships, not just keywords)
4. Returns transferred solutions with adaptation notes

### 1.7 Self-Improvement Loops (EvolveR Pattern)

**Key papers**:
- **EvolveR** (arXiv 2510.16079, 2025): Self-evolving agents through experience-driven
  lifecycle: Offline Self-Distillation + Online Interaction phases.
- **SPELL** (arXiv 2509.23863, 2025): Self-Play RL for evolving long-context LMs.
  Model learns to self-evolve by generating and solving its own tasks.
- **iGRPO** (2025): Self-feedback-driven LLM reasoning improvement.
- **ICLR 2026 Workshop on AI with Recursive Self-Improvement**: Algorithmic foundations
  for reliable self-improving AI.

**Not implemented this session** — this requires RL training loops which are outside
the scope of MCP tool enhancement. However, the production compilation (ACT-R) and
calibration tracking already provide a form of self-improvement within the tool framework.

## 2. Implementation Summary

### New Database Columns (structured_memory)
- `strength` REAL DEFAULT 1.0 — memory strength (Ebbinghaus S parameter)
- `ease_factor` REAL DEFAULT 2.5 — SM-2 ease factor
- `review_interval` REAL DEFAULT 1.0 — days between reviews
- `next_review` INTEGER — timestamp when review is due

### New Database Table
- `metacognitive_log` — tracks fast/slow routing decisions and their outcomes

### New MCP Tools (5)
1. `spaced_review` — Get memories due for spaced repetition review
2. `metacognitive_route` — Decide fast (procedure) vs slow (deliberative) approach
3. `counterfactual_reason` — "What if" analysis for debugging and planning
4. `experience_replay` — Enhanced consolidation with pattern discovery
5. `analogical_transfer` — Cross-domain solution transfer via structure mapping

### Enhanced Existing Functions
- `recall_memories` — Ebbinghaus exponential decay instead of step function
- `decay_memories` — Strength-based decay with SM-2 interval scheduling
- Memory access now strengthens memories (SM-2 ease factor adjustment)

## 3. Test Coverage
- New test class: TestSpacedRepetition (SM-2 scheduling, Ebbinghaus decay, review queue)
- New test class: TestMetacognitiveRouting (fast/slow decisions, logging, calibration)
- New test class: TestCounterfactualReasoning (scenario generation, causal analysis)
- New test class: TestExperienceReplay (pattern discovery, association creation)
- New test class: TestAnalogicalTransfer (cross-domain search, structural similarity)

## 4. Scientific Foundation

| Feature | Theory | Key Reference |
|---------|--------|---------------|
| Spaced repetition | Ebbinghaus forgetting curve + SM-2 | Ebbinghaus (1885), Wozniak (1987) |
| Metacognitive routing | Dual-process theory (SOFAI) | Kahneman (2011), IBM SOFAI-LM (2026) |
| Counterfactual reasoning | Causal inference | Lewis (1973), Pearl (2009), arXiv 2506.02946 |
| Experience replay | Sleep consolidation | Nature Comms (2022), ICLR 2026 |
| Analogical transfer | Structure mapping | Gentner (1983), Springer (2025) |
