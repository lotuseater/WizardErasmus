# Cognos Deep Survey for Cross-Project Improvements

**Date**: 2026-04-16
**Scope**: 15 previously-unexamined Cognos source files, plus docs and tools
**Context**: Prior audit covered 5/25 files and produced 10 ideas (4 ported). This survey completes the remaining files.

---

## Executive Summary

Cognos is a C++23 local-first hybrid cognitive assistant that combines a native memory graph, grounded corpus store, dual-role orchestration, probabilistic reasoning (ProbLog + SWI-Prolog), and Kalman evidence fusion. Its architecture is fundamentally different from Wizard Erasmus: where Wizard relies on advisory hooks to prompt Claude to call cognitive tools (with a 100% miss rate), Cognos hard-codes cognitive operations in its C++ orchestration loop. **Cognos does NOT solve the advisory-hook problem** because it doesn't have advisory hooks at all. However, it offers 8 patterns worth porting and 7 cross-project improvements.

---

## Files Surveyed

| File | Lines | Key Patterns Found |
|------|-------|--------------------|
| `orchestration/consciousness.cpp/h` | 133 | Thin orchestration layer, periodic decay, auto-episodic memory |
| `core/probability.cpp/h` | 253 | Beta distribution belief engine, action risk assessment |
| `logic/problog_bridge.cpp/h` | 580 | Real ProbLog probabilistic inference via Python subprocess |
| `logic/solver_bridge.cpp/h` | 345 | Real SWI-Prolog embedding, policy validation |
| `orchestration/team_orchestrator.cpp/h` | ~4100 | Dual-role architecture, blackboard, evidence cards, Kalman fusion |
| `orchestration/evidence_fusion.cpp/h` | 178 | Kalman filter sensor fusion engine |
| `training/reliable_knowledge.cpp/h` | 660 | Curated knowledge seeding with source provenance |
| `training/self_knowledge.cpp/h` | 415 | Self-knowledge bootstrapping from docs + command catalog |
| `training/corpus_audit.cpp/h` | 406 | Quality auditing: missing, placeholder, unsearchable detection |
| `vision/perception_replay.cpp/h` | 176 | Visual regression test cases (JSONL store) |
| `common/text_utils.cpp/h` | 80 | Normalize, sanitize_atom, trim (no bigram/phrase code) |
| `orchestration/agent.h` | 26 | Base agent: name + shared KB |
| `IMPROVEMENT_REPORT.md` | 133 | v3.2 changes: IDF scoring, phrase matching, salience decay |
| `docs/cognos_hybrid_architecture_research.md` | 59 | Architecture rationale: local hybrid, dual-role, corpus separation |
| `tools/problog_bridge.py` | 45 | Python helper for ProbLog evaluation |

---

## Answers to Key Questions

### Q1: Does consciousness.cpp ensure cognitive tools actually get called?

**No.** Cognos's `Consciousness` class is a thin wrapper (~90 lines of logic):
- Delegates to `TeamOrchestrator::run_mission()` for all work
- Triggers `decay_memories()` every 10th interaction (`consciousness.cpp:22`)
- Auto-commits episodic memory every 3rd interaction (`consciousness.cpp:73-90`)
- Maintains a 5-item conversation window

**Why it doesn't face the advisory-hook problem**: Cognos is a compiled binary where the orchestration IS the execution. `run_mission()` always calls retrieval, always runs the planner, always reviews with the analytic role, always fuses evidence. There's no LLM deciding whether to follow suggestions.

**Critical architectural insight**: The advisory-hook pattern (`additionalContext` with tool recommendations) fundamentally cannot work because LLMs process context differently from instructions. Cognos teaches that cognitive operations must be **structurally guaranteed** (hard-coded in the execution loop) or **pre-populated** (seeded at startup), not merely recommended.

### Q2: Does probability.cpp offer more principled Bayesian updates?

**Partially.** The `JaynesianConfidence` class uses the identical additive-decibel model (`probability.cpp:25-60`):
```
prob_to_db: 10 * log10(p / (1-p))
update_belief: prior_db + evidence_db
```

**However**, the `BeliefEngine` adds a superior layer (`probability.cpp:83-110`):
- **Beta distribution tracking**: `alpha`/`beta` parameters (conjugate prior for binomial observations)
- **Source reliability weighting**: `weighted_strength = strength * source_reliability`
- **Evidence audit trail**: `support_ids[]` and `contradiction_ids[]` per proposition
- **Action risk assessment**: `success_probability`, `harm_probability`, `expected_utility` with keyword-based action classification (`probability.cpp:138-190`)

The Beta distribution naturally captures something the additive-db model cannot: **uncertainty decreases as evidence accumulates** (alpha + beta grows, posterior concentrates).

### Q3: Does text_utils.cpp have bigram/phrase/tokenization code?

**No.** `text_utils.cpp` contains only: `normalize_text()`, `sanitize_atom()`, `trim()`, `strip_full_stop()`. All phrase matching and tokenization lives in `knowledge_base.cpp` directly (bigram scoring at lines 605-618, tokenization at `tokenize()` private method).

### Q4: Does reliable_knowledge.cpp have validation patterns beyond known/believed/suspected?

**Different approach.** Rather than epistemic status tiers, Cognos uses a **curated seeding pattern**:
- 32 hard-coded reliable facts with source URLs and trust scores (0.97) (`reliable_knowledge.cpp:60-523`)
- Domain coverage: astronomy, biology, CS, earth science, physics
- Dual storage: semantic memories (KB) + procedural memories (Q&A pairs) + corpus documents
- Self-knowledge seeding: command catalog entries + README sections + explicit identity facts (`self_knowledge.cpp:120-380`)
- Curated source bonus in retrieval: +0.12 for `reliable_knowledge_fact`, +0.10 for `self_knowledge_fact` (`knowledge_base.cpp:632-640`)

The validation is front-loaded: high trust at ingestion time rather than post-hoc validation.

### Q5: What patterns from Cognos are useful cross-project?

See **List 2** below. The top cross-project patterns are:
1. Kalman evidence fusion (principled multi-source reasoning)
2. Self-knowledge bootstrapping (cold-start mitigation)
3. Blackboard pattern (evidence accumulation before decisions)
4. Action risk assessment (go/no-go framework)
5. Strict grounding vs general reasoning mode selection

---

## Detailed Technical Analysis

### A. Kalman Filter Evidence Fusion (`evidence_fusion.cpp`)

The most portable and novel pattern. The fusion engine treats evidence sources as sensor readings with individual uncertainty values and fuses them via Kalman updates:

```cpp
// evidence_fusion.cpp:18-25
void kalman_update(FusedEstimate& estimate, const SensorReading& reading) {
    double gain = prior_variance / (prior_variance + measurement_variance);
    estimate.value = value + gain * (measurement - value);
    estimate.uncertainty = (1 - gain) * prior_variance;
}
```

**How it's used** (`team_orchestrator.cpp:3880`): After planning, evidence cards and review decisions become sensor readings. The engine fuses them into three competing hypotheses:
- `grounded_answer` (deliver response)
- `needs_replan` (iterate)
- `stop_or_abstain` (refuse)

The verdict is the highest-scoring hypothesis, with a separation metric for confidence.

**Comparison with wizard_db.py**: `multi_hypothesis` uses simple additive evidence scoring. Kalman fusion properly propagates uncertainty so that unreliable evidence barely shifts the estimate while reliable evidence dominates.

### B. Dual-Role Orchestration (`team_orchestrator.cpp`)

The core architecture: IntuitiveRole (System 1) proposes, AnalyticRole (System 2) critiques, ActionExecutor carries out validated steps.

**Key components**:
- **CognitiveBlackboard** (`team_orchestrator.h:89-126`): Shared workspace with 20+ fields for evidence, plans, reviews, visual facts, fusion traces
- **Plan-Review loop** (`team_orchestrator.cpp:3874-3930`): Up to 3 iterations of plan/review/modify before execution
- **Evidence Cards** (`team_orchestrator.h:63-80`): Normalized evidence abstraction with provenance, trust, confidence_db, contradiction flags, relation depth
- **Mission confidence trace**: Post-mission summary with grounded/replan/stop scores

### C. ProbLog Bridge (`problog_bridge.cpp`)

Real probabilistic Prolog via Python subprocess:
- Generates `.pl` model files with annotated probabilities
- Evaluates `should_execute` and `harmful` queries
- Action safety classification by keyword patterns (destructive, read-only, storage-required, KB-required)
- Visual scene assessment (warning/disabled/OCR coverage -> ready/blocked)

The ProbLog action assessment (`problog_bridge.cpp:290-427`) is particularly relevant: it builds a full probabilistic model with preconditions, safety flags, and human confirmation requirements.

### D. SWI-Prolog Embedding (`solver_bridge.cpp`)

Real SWI-Prolog via `PL_initialise` and `PL_call`:
- Module isolation per bridge instance (`solver_bridge.cpp:116-121`)
- Default policy rules: `forbidden`, `blocked`, `requires_confirmation` (`solver_bridge.cpp:235-249`)
- 5-level action verdicts: Valid, MissingPreconditions, RequiresConfirmation, Blocked, Forbidden
- Thread-safe (global mutex for Prolog calls)

### E. Two-Pass Retrieval Scoring (`knowledge_base.cpp:507-735`)

The retrieval scoring is the most mature part of Cognos. Weights:

| Signal | Weight | Wizard equivalent |
|--------|--------|------------------|
| Lexical (IDF) | 0.20 | Via FTS5 bm25 |
| Dense (embedding) | 0.21 | Via sqlite-vec/numpy cosine |
| Focus coverage | 0.12 | Not implemented |
| Phrase (bigrams) | 0.09 | Implemented (`_bigram_score`, 0.06 weight) |
| Recency | 0.08 | Via Ebbinghaus decay |
| Source trust | 0.06 | Via confidence field |
| Graph proximity | 0.07 | Via memory_edges (if used) |
| Usage | 0.04 | Via use_count |
| Confidence | 0.08 | Via confidence field |
| Visual | 0.05 | N/A |
| Forgetting penalty | -0.14 | Via decay_rate |
| Curated source bonus | +0.08-0.12 | Not implemented |

**Novel elements**:
- **Focus coverage split**: 0.65 * metadata_focus + 0.35 * content_focus (`knowledge_base.cpp:591`)
- **Low-signal term filtering**: Strips "about", "explain", "describe" etc. from queries (`knowledge_base.cpp:523-530`)
- **Neighbor support refinement pass**: After initial sort, top candidates get neighbor graph walk scoring, then re-sorted (`knowledge_base.cpp:712-731`)
- **Exact prompt match bonus**: +0.40 if query exactly matches a stored prompt (`knowledge_base.cpp:669-671`)

---

## List 1: Cognos -> Wizard Erasmus (Patterns Worth Porting)

### Priority 1 (High impact, addresses real problems)

| # | Pattern | Source | Replaces/Augments | Effort |
|---|---------|--------|-------------------|--------|
| 1 | **Beta Distribution Belief Engine** | `probability.cpp:83-110` | `bayesian_confidence` additive-db model | 2h |
| 2 | **Kalman Filter Evidence Fusion** | `evidence_fusion.cpp:18-25` | `multi_hypothesis` additive scoring | 3h |
| 3 | **Self-Knowledge Seeding** | `self_knowledge.cpp:120-380` | Empty memory tables at cold start | 3h |
| 4 | **Action Risk Assessment** | `probability.cpp:138-190` | `confidence_check` (currently advisory-only) | 2h |

**#1 Beta Distribution Belief Engine**: Port `BeliefEngine.reinforce()` to `wizard_db.py`. Add `alpha`, `beta` columns to the hypothesis tracking table. The key win: uncertainty decreases with evidence (additive-db doesn't track this).

**#2 Kalman Evidence Fusion**: Replace the additive evidence scoring in `multi_hypothesis` with Kalman updates. Each evidence item becomes a `SensorReading` with uncertainty. Port `kalman_update` (5 lines of math). The key win: unreliable evidence barely shifts estimates.

**#3 Self-Knowledge Seeding**: At `session_start`, seed the memory with:
- Known Wizard tools and their purposes (from CLAUDE.md tool table)
- Project-specific knowledge (from CLAUDE.md project section)
- Common patterns (from `production_patterns` table)
This directly attacks the population problem: memories exist even before any user interaction.

**#4 Action Risk Assessment**: Port `assess_action()` to enhance `confidence_check`. Instead of just "high/medium/low", compute `success_probability`, `harm_probability`, `expected_utility` and gate on `expected_utility > 0`.

### Priority 2 (Quality improvements)

| # | Pattern | Source | Replaces/Augments | Effort |
|---|---------|--------|-------------------|--------|
| 5 | **Focus Coverage Scoring** | `knowledge_base.cpp:563-603` | `recall_memories` scoring | 2h |
| 6 | **Two-Pass Ranking + Neighbor Support** | `knowledge_base.cpp:712-731` | `recall_memories` ranking | 3h |
| 7 | **Low-Signal Query Term Filtering** | `knowledge_base.cpp:523-530` | `recall_memories` query processing | 30m |
| 8 | **Curated Source Trust Bonus** | `knowledge_base.cpp:631-640` | `recall_memories` scoring | 1h |

**#5 Focus Coverage**: Split the keyword scoring into metadata-focus (0.65 weight) and content-focus (0.35 weight). This ensures that a memory whose title/topic matches the query ranks higher than one with an incidental keyword in the content.

**#6 Two-Pass Ranking**: After initial RRF/scoring sort, compute `neighbor_focus_support_score` for the top 4*limit candidates by walking the memory_edges graph at depth 2. Re-sort. This promotes memories that are graph-neighbors of other high-scoring memories.

**#7 Low-Signal Filter**: Strip terms like "about", "explain", "describe", "general", "works" from queries before scoring. These dilute the signal in IDF-weighted scoring.

**#8 Curated Source Bonus**: Add +0.08-0.12 to scoring for memories from verified sources (e.g., `source='procedure'` or `source='validated'`).

### Priority 3 (Nice to have)

| # | Pattern | Source | What it adds | Effort |
|---|---------|--------|-------------|--------|
| 9 | **Corpus Audit** | `corpus_audit.cpp:190-298` | Memory quality auditing tool | 4h |
| 10 | **Exact Prompt Match Bonus** | `knowledge_base.cpp:669-671` | +0.40 for exact Q&A match in recall | 30m |

---

## List 2: Cognos -> Claude System-Wide (Cross-Project Improvements)

### Priority 1 (Applicable to all Claude Code projects)

| # | Pattern | What it improves | Deployment mechanism |
|---|---------|-----------------|---------------------|
| 1 | **Kalman Evidence Fusion** | Multi-hypothesis evaluation with proper uncertainty | MCP tool: enhance `multi_hypothesis` in wizard_db.py |
| 2 | **Self-Knowledge Bootstrapping** | Cold-start / empty memory problem | MCP tool: enhance `session_start` workflow to seed project-specific knowledge |
| 3 | **Blackboard Pattern** | Complex task evidence accumulation | CLAUDE.md protocol: "For tasks requiring multiple evidence sources, accumulate findings in working memory before deciding" |

**#1 Kalman Fusion**: Every Claude Code project benefits from principled multi-source reasoning. When evaluating competing hypotheses (bug cause, refactoring approach, security assessment), Kalman fusion gives proper weight to high-certainty evidence and discounts uncertain readings. The 5-line `kalman_update` function is trivially portable.

**#2 Self-Knowledge Bootstrap**: Every new Claude Code session starts with empty memory tables. The Cognos pattern of seeding curated knowledge at startup means:
- Common project patterns are always available
- Tool capabilities are pre-loaded
- Known anti-patterns are immediately retrievable
Deploy via: enhance `run_cognitive_workflow(workflow="session_start")` to auto-seed from CLAUDE.md content.

**#3 Blackboard Pattern**: Cognos's `CognitiveBlackboard` is a shared workspace where evidence accumulates from multiple passes (retrieval, corpus search, belief state, visual facts, execution results). For Claude Code, this translates to: "before making a complex decision, accumulate evidence in working_memory from multiple sources (file reads, grep results, test results, memory recalls), then synthesize." Deploy as a CLAUDE.md protocol for complex tasks.

### Priority 2 (Broadly useful)

| # | Pattern | What it improves | Deployment mechanism |
|---|---------|-----------------|---------------------|
| 4 | **Action Risk Assessment** | Go/no-go decisions for destructive actions | MCP tool or CLAUDE.md rule |
| 5 | **Beta-Binomial Belief Tracking** | Confidence calibration with uncertainty | wizard_db.py enhancement |
| 6 | **Strict Grounding vs General Mode** | Query routing: evidence-grounded vs. free reasoning | CLAUDE.md protocol |

**#4 Action Risk Assessment**: Cognos computes `expected_utility = success - 1.2 * harm` before any action. This is directly applicable to Claude Code's "measure twice, cut once" principle. The 1.2x harm penalty means: "the cost of a mistake is higher than the benefit of success." Deploy as: enhance `confidence_check` to output expected_utility.

**#5 Beta-Binomial**: Replace pure additive-db tracking with Beta distribution when accumulating evidence from multiple observations. The key cross-project win: after 10 observations, the posterior is much tighter than after 2, which the additive model doesn't capture. This improves `calibration_stats` accuracy.

**#6 Grounding Mode**: Cognos routes queries into two modes (`team_orchestrator.cpp:3799-3803`):
- **Strict grounding**: "from the corpus", "who wrote", "according to" -> answer ONLY from retrieved evidence
- **General reasoning**: Everything else -> reason freely, optionally cite evidence
Deploy as CLAUDE.md rule: "When the user asks a factual question about the codebase (what, where, who), ground the answer in file reads or memory. When they ask for approach/strategy, reason freely."

### Priority 3 (Specialized)

| # | Pattern | What it improves | Deployment mechanism |
|---|---------|-----------------|---------------------|
| 7 | **Two-Pass Retrieval Scoring** | Memory recall quality | wizard_db.py recall_memories enhancement |

---

## Critical Synthesis: The Population Problem

**The root problem**: Wizard's cognitive_pulse hook fires 1,223 times as `additionalContext` but Claude ignores 100% of its tool-call recommendations. Memory tables remain empty because the save/recall tools never get called.

**Does Cognos solve this?** Not via advisory hooks (it doesn't have them), but it offers two structural solutions:

### Solution A: Self-Knowledge Seeding (from reliable_knowledge.cpp + self_knowledge.cpp)
Pre-populate the memory database at session start with:
1. **Tool knowledge**: What each MCP tool does, when to use it
2. **Project knowledge**: Key files, architecture, build commands (from CLAUDE.md)
3. **Compiled procedures**: Previously-successful multi-step patterns
4. **Anti-patterns**: Known-bad patterns to avoid

This doesn't make Claude call the tools, but it means `recall_memories` returns useful results even when no prior saves have happened.

### Solution B: Structural Execution (from team_orchestrator.cpp)
The Cognos lesson is: **if a cognitive operation must happen, hard-code it in the execution path, don't advise.** For Wizard, this means:
1. Move critical operations from advisory `additionalContext` to **blocking hooks** (PreToolUse hooks that execute the operation as a side effect)
2. Use **PostToolUse hooks** to automatically save memories after successful tool calls
3. Use **Stop hooks** to force consolidation before session end

The pretool_cache_hook.py already demonstrates this pattern (it blocks and replaces, not advises). The cognitive pulse should work the same way: **execute** the memory scan/save, don't suggest it.

### Recommended Combined Approach
1. **Session start**: Auto-seed from CLAUDE.md + production_patterns (Solution A)
2. **PostToolUse hooks**: Auto-save episodic memories after file edits, test runs, builds (Solution B)
3. **Stop hook**: Auto-consolidate (experience_replay) and persist working memory (Solution B)
4. **Remove advisory hooks entirely**: They consume tokens without effect

---

## Previously Ported Patterns (Status Check)

From the original Memory_Findings.md audit (5 files, 10 ideas, 4 ported):

| Pattern | Status | Notes |
|---------|--------|-------|
| IDF scoring | Ported | In wizard_db.py via FTS5 bm25 |
| Phrase matching | Ported | Bigram scoring in recall |
| Salience-aware decay | Ported | Ebbinghaus decay + confidence floor |
| Contradiction lineage | Ported | Via epistemic_status + memory_edges |
| Multi-memory synthesis | Not ported | Cognos uses top 2-3 memories; wizard returns list without synthesis |
| Auto-link related | Not ported | `auto_link_related()` in knowledge_base.cpp; wizard has edges but doesn't auto-create them |
| Focus coverage split | Not ported | See #5 above |
| Neighbor support scoring | Not ported | See #6 above |
| forget_node cleanup | Not ported | wizard has delete_memory but doesn't cleanup DF indexes |
| top_salient_nodes | Not ported | wizard has no equivalent accessor |

---

## Files NOT Examined (Outside Scope)

These Cognos files were not in the survey list but exist and may contain additional patterns:
- `runtime/local_model_runtime.cpp/h` — llama.cpp integration (not applicable to Claude)
- `training/trainer.cpp/h` — Native model training (not applicable)
- `training/adapter_manager.cpp/h` — LoRA adapter management (not applicable)
- `training/corpus_ingestor.cpp/h` — PDF/document ingestion (partially relevant for corpus building)
- `training/eval_runner.cpp/h` — Evaluation framework (could inform test_coverage tool)
- `vision/scene_bridge.cpp/h` — Visual scene analysis (DAB has its own approach)
- `vision/vision_backend.cpp/h` — Vision backend registry (not applicable)
- `vision/visual_processor.cpp/h` — Visual feature extraction (not applicable)
- `common/command_catalog.cpp/h` — Command matching (simple keyword search)
- `common/source_identity.cpp/h` — Source ID normalization (trivial)
- `common/storage_paths.cpp/h` — Path discovery (platform-specific)
