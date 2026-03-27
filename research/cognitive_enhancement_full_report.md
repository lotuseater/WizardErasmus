# Wizard Erasmus Cognitive Enhancement — Full Report

**Date**: 2026-03-27
**Project**: Wizard Erasmus (Claude Code Orchestrator)
**Scope**: Improving AI thinking, reasoning, memory, and self-awareness

---

## 1. The User's Request

Oleh asked to explore how to make a Claude Code instance (Wizard Erasmus) think better:

> "I wonder, can we extend this instance, wizard, capabilities with certain structure of thinking and memory... Logic and prioritising certain parts of context over the other. Let's brainstorm..."

Key points from the request:
- **Study how LLMs think** and their limitations
- **Learn about logical languages** (Prolog) and formal reasoning
- **Study cognition theory** — human and algorithmic
- **Preprocess context and memory** before decisions for more coherent output
- **Analyze past mistakes** — especially repeated ones — understand their nature
- **Create an improvement plan** for the Wizard Erasmus instance

---

## 2. Analysis of Past Mistakes

### 2.1 Data Analyzed
- **13 projects** on the PC with Claude Code sessions
- **507 conversation files** (JSONL) across all projects (~1TB total)
- **41 memory files** across all project memory directories
- **Git history** across Wizard_Erasmus, Serial_to_Google_Doc, Serial_to_Google_Doc_topdown, desktop-automation-bridge, MagicHat, openclaw

### 2.2 Recurring Problems Found

**Problem 1: Context Rot (PRIMARY)**
- After many exchanges, Claude forgets earlier instructions and contradicts prior decisions
- The longest sessions (20MB JSONL files) correspond to the worst outcomes
- `feedback_avoid_reresearch.md` exists in Serial_to_Google_Doc because Claude kept re-analyzing code it already understood
- Instance management in Wizard required 3+ iterations (commits 11707d7, af95781, 4bdf0d7)

**Problem 2: Repeated Mistakes**
- Same bugs reintroduced across sessions: null handling, build configs, Enter-key fixes
- GUI Enter-key handling needed 2 separate fix commits (1951640, b50153a)
- Data leakage in corrections fixed multiple times in Serial_to_Google_Doc
- Memory files exist but are flat, unranked, never auto-saved

**Problem 3: Large Rewrites Going Wrong**
- Serial_to_Google_Doc: direct C++ standalone had MAE 1.923m vs Python's 0.387m (5x worse)
- Multiple memory files warn: `feedback_no_bridge_pipeline.md`, `feedback_bridge_methodology.md`
- LLMs lack "commitment and reconsideration" — don't know when to abandon a failing approach

**Problem 4: Tool/Version Workarounds**
- CMake version hack instead of `pip install cmake --upgrade`
- `feedback_upgrade_dont_workaround.md` stored as explicit correction

**Problem 5: Research Overhead Per Session**
- Each session re-explores what was already documented
- `feedback_avoid_reresearch.md` — user was frustrated by repeated codebase exploration
- No pre-processing of context before starting work

**Problem 6: Scope Creep**
- Claude adds features/refactoring beyond what was asked
- Fixes turn into restructurings

**Problem 7: Cargo Cult Fixes**
- DPI scaling fixes applied incorrectly across projects
- Copying solutions without understanding root cause

**Problem 8: Context Rot Blindness**
- Not noticing that earlier instructions were forgotten
- All long conversations (20MB+ JSONL files) exhibit this

---

## 3. LLM Limitations — Why These Problems Occur

### 3.1 Pattern Matching, Not Reasoning
2025 research confirms: LLM reasoning chains can be "fluent yet logically inconsistent." Surface reasoning is pattern-matched from training data, not genuine inference. The model produces text that *looks* like reasoning but may skip logical steps or contain contradictions.

### 3.2 Context Rot Is Universal and Measurable
Chroma's 2025 study tested 18 frontier models (GPT-4.1, Claude Opus 4, Gemini 2.5):
- **Degradation begins at 500-750 words** for precision tasks
- **Lost-in-the-middle effect**: 30%+ accuracy drop for mid-context information
- Instruction-following collapses by 20-35 points as context grows
- Every model tested degrades — even far below their context limit

Three compounding mechanisms:
1. Lost-in-the-middle (30%+ accuracy drops)
2. Attention dilution (quadratic scaling)
3. Distractor interference

**Source**: [Context Rot Research — Chroma 2025](https://www.trychroma.com/research/context-rot)

### 3.3 Extended Thinking ≠ Better Meta-Cognition
OpenReview 2025: Reasoning models (o1, etc.) "often fail to assess difficulty, monitor uncertainty, or revise incorrect reasoning." More thinking tokens don't automatically mean better self-awareness.

**Source**: [OpenReview 2025 — Metacognition in LRMs](https://openreview.net/forum?id=JGG9EdHyZc)

### 3.4 LLMs Can't Do Probabilistic Sampling
LLMs understand abstract probability laws and can name distributions, but cannot internally sample from distributions (~100% failure rate without code interpreters). Probabilistic reasoning must be externalized to tools.

### 3.5 Context Window Is Not Memory
The context window is a scratchpad, not a filing cabinet. Information degrades with distance, is diluted by irrelevant content, and suffers from the middle-of-context blindspot. Loading more context can actually *decrease* performance.

---

## 4. Research Foundations

### 4.1 Jaynes — Probability as Extended Logic

E.T. Jaynes' *Probability Theory: The Logic of Science* (2003) provides the deepest theoretical foundation for how a reasoning agent should think.

**Key insight**: Probability theory is not about frequencies — it is an extension of deductive logic to handle uncertainty.

**The Weak Syllogisms** (Ch. 1):
- If A then B; B is true; therefore **A becomes more plausible** (not certain)
- The degree of plausibility depends on prior information

**Evidence in Decibels** (Ch. 4):
```
e(H|DX) = e(H|X) + 10 log10[P(D|HX) / P(D|not-H X)]
```
Evidence accumulates additively in dB. +10 dB = 10:1 odds (91%), -10 dB = 1:10 odds (9%).

**Alternative Hypotheses** (Ch. 5): The Mrs. Stewart ESP example — data showing 25.8 standard deviations from chance. Yet we don't believe in ESP because deception hypotheses are more probable. **Never commit to a single explanation without considering alternatives.**

**Entropy Principle** (Ch. 11): Maximum entropy gives the least committal probability distribution consistent with known constraints.

**Model Comparison** (Ch. 20): Bayesian Occam's razor — simpler models that predict data well are automatically preferred over complex ones.

### 4.2 LLM Reasoning Techniques (2022-2026)

| Technique | Paper | Key Result |
|-----------|-------|------------|
| Chain-of-Thought | [Wei et al. 2022, NeurIPS](https://arxiv.org/abs/2201.11903) | Step-by-step reasoning improves accuracy |
| Self-Consistency | [Wang et al. 2023, ICLR](https://arxiv.org/abs/2203.11171) | Multiple paths + voting reduces errors |
| Tree of Thoughts | [Yao et al. 2023, NeurIPS](https://arxiv.org/abs/2305.10601) | Branching + evaluation + pruning |
| Graph of Thoughts | [Besta et al. 2024, AAAI](https://arxiv.org/abs/2308.09687) | 62% quality improvement over ToT, 31% cost reduction |
| Adaptive GoT (AGoT) | [Feb 2025](https://arxiv.org/abs/2502.05078) | 46.2% improvement on scientific reasoning |
| LATS | [ICML 2024](https://arxiv.org/abs/2310.04406) | Monte Carlo Tree Search + LLM, 92.7% on HumanEval |
| Self-Consistency Ranked Voting | [ACL 2025](https://arxiv.org/abs/2505.10772) | Borda count outperforms naive majority |
| Framework of Thoughts | [2025](https://arxiv.org/abs/2602.16512) | Unifying framework for all reasoning topologies |

### 4.3 Prolog + LLM — The Most Dramatic Finding

**GPT-4 + Prolog solves 100% of math word problems where GPT-4 + CoT solves only 12.5%.**

| Approach | Paper | Key Result |
|----------|-------|------------|
| LoRP | [KBS 2025](https://www.sciencedirect.com/science/article/abs/pii/S0950705125011815) | NL → FOL → Prolog → execution. Accuracy improves with inference depth |
| ProSLM | [NeSy 2024](https://arxiv.org/abs/2409.11589) | Prolog + LLM for domain QA |
| Training LMs for Prolog | [Dec 2025](https://arxiv.org/abs/2512.07407) | 3B models effectively use Prolog via RLVR/GRPO |
| FinQA | [2025](https://medium.com/gft-engineering/llm-and-prolog-the-logical-alternative-to-chain-of-thought-reasoning-cdf3f4805153) | Foundation + Prolog (77-80%) matched DeepSeek R3 |
| DSPy + ASP | [ScienceDirect 2025](https://www.sciencedirect.com/science/article/pii/S0893608025001947) | 82-93% accuracy, +25% over CoT |

Key property: As inference depth increases, LLM accuracy degrades but Prolog accuracy stays constant or improves.

### 4.4 Memory Architectures

| System | Paper | Key Insight |
|--------|-------|-------------|
| Mem0 | [Apr 2025](https://arxiv.org/abs/2504.19413) | 26% uplift, 91% lower latency, 4 memory types |
| MemGPT/Letta | [ICLR 2024](https://arxiv.org/abs/2310.08560) | Three-tier memory: core/recall/archival |
| ACON | [Oct 2025](https://arxiv.org/abs/2510.00615) | Reduces tokens 26-54% while maintaining performance |
| GraphRAG | [Microsoft 2024](https://www.microsoft.com/en-us/research/blog/graphrag-unlocking-llm-discovery-on-narrative-private-data/) | Knowledge graphs + RAG |
| Episodic Memory Position | [2025](https://arxiv.org/abs/2502.06975) | Episodic memory is the most underserved type |
| Mem^p | [2025](https://arxiv.org/abs/2508.06433) | Procedural memory: 30-50% improvement on repeated tasks |
| Memory Survey | [Liu et al. 2025](https://arxiv.org/abs/2512.13564) | Five frontiers: automation, RL, multimodal, multi-agent, trust |

### 4.5 Cognitive Architectures

| Architecture | Paper | Key Insight |
|-------------|-------|-------------|
| CoALA | [TMLR 2024](https://arxiv.org/abs/2309.02427) | Maps ACT-R/SOAR to LLM agents |
| Cognitive Design Patterns | [AGI 2025](https://arxiv.org/abs/2505.07087) | Chunking, spreading activation, production compilation, impasse-driven learning |
| Agentic AI Survey | [2025](https://arxiv.org/abs/2601.12560) | Taxonomy: tool use, reflection, ReAct, planning, multi-agent |
| Brain-Inspired Planning | [Nature Comms 2025](https://www.nature.com/articles/s41467-025-63804-5) | Neuroscience-based planning for LLM agents |

Two critical gaps identified in ALL current LLM agents:
1. **Commitment and reconsideration** — knowing when to abandon a failing approach
2. **Step-wise reflection** — continuous self-evaluation at each step

### 4.6 Meta-Cognition

| Finding | Source |
|---------|--------|
| LLMs show metacognitive sensitivity similar to humans | [AAAI 2025](https://ojs.aaai.org/index.php/AAAI/article/view/34723) |
| Extended thinking does NOT improve metacognition | [OpenReview 2025](https://openreview.net/forum?id=JGG9EdHyZc) |
| Verbalized confidence prompts work | [2025](https://arxiv.org/abs/2509.21545) |
| Self-consistency as uncertainty proxy | [Wang et al. 2023](https://arxiv.org/abs/2203.11171) |

---

## 5. The Seven-Point Improvement Plan

### Overview

| # | Enhancement | Code Name | Impact | Status |
|---|------------|-----------|--------|--------|
| 1 | Context Preprocessor | "The Librarian" | CRITICAL | ✅ Complete |
| 2 | Anti-Pattern Detection | "The Sentinel" | HIGH | ✅ Complete |
| 3 | Structured Memory | "The Archive" | HIGH | ✅ Complete |
| 4 | Prolog Reasoning Engine | "The Logician" | HIGH | ✅ Complete |
| 5 | Confidence-Gated Execution | "The Governor of Thought" | MEDIUM-HIGH | ✅ Complete |
| 6 | Step-wise Reflection | "The Mirror" | MEDIUM | ✅ Complete |
| 7 | Cross-Project Knowledge Graph | "The Web" | MEDIUM | ✅ Complete |

Each item followed three phases: **Research → Prompt Engineering → Full Stack (MCP + C++)**

---

### 5.1 Context Preprocessor ("The Librarian")

**Problem**: Memory files load flat — no relevance ranking, no task-specific filtering. Information in the middle of context suffers 30%+ accuracy drops.

**Research**: Chroma 2025 context rot study; ACON framework (26-54% token reduction); Mem0 (26% uplift with ranked context).

**Key insight**: Load LESS context but MORE relevant context. Every byte competes for attention.

**Implementation**:
- CLAUDE.md: "Before Every Task" protocol — parse request, identify domain, rank memory relevance, check past failures, state plan
- CLAUDE.md: Context Placement Rules — critical at START/END, never middle-only, re-state after 15+ exchanges
- MCP tool: `prepare_context(task_description, domain)` — ranks memories by task relevance, returns structured briefing with relevant memories, procedures, past episodes, and warnings

**Sub-plan**: [plan_1_context_preprocessor.md](C:\Users\Oleh\.claude\plans\plan_1_context_preprocessor.md)

---

### 5.2 Anti-Pattern Detection ("The Sentinel")

**Problem**: Claude repeats known bad patterns — large rewrites, tool workarounds, re-researching, retrying failed fixes.

**Research**: 8 anti-patterns catalogued from 507 conversations across 13 projects.

**Catalogued anti-patterns**:
1. Large Rewrite (>50 lines without incremental testing)
2. Tool Workaround (hacking instead of upgrading)
3. Re-Research (exploring already-documented code)
4. Retry Same Fix (applying an approach that already failed)
5. Scope Creep (adding features beyond what was asked)
6. Middle-of-Context Reliance (depending on forgotten information)
7. Cargo Cult Fix (copying without understanding root cause)
8. Context Rot Blindness (not noticing forgotten instructions)

**Implementation**:
- CLAUDE.md: Anti-Pattern Checklist — 7 checks before any action
- MCP tool: `check_antipatterns(proposed_action, lines_changed, is_retry, modifies_config)` — returns warnings with severity and suggestions
- Smart keyword extraction (stop-word filtering) for detecting re-research

**Sub-plan**: [plan_7_antipattern_sentinel.md](C:\Users\Oleh\.claude\plans\plan_7_antipattern_sentinel.md)

---

### 5.3 Structured Memory ("The Archive")

**Problem**: Flat markdown memories with no type distinction, no relevance scoring, no temporal decay.

**Research**: Mem0 four memory types; ACT-R/SOAR memory architectures; CoALA mapping.

**Four memory types** (from cognitive science):
| Type | What | Example | Recall Priority |
|------|------|---------|-----------------|
| Episodic | What happened | "Last time engine.cpp had max macro conflict" | "What happened last time?" |
| Semantic | What is true | "Project uses C++23" | "What is X?" |
| Procedural | How to do things | "To fix build: check vcpkg → CMake → MSVC" | "How do I fix X?" |
| Associative | What relates to what | "DPI → dab.py → multi-monitor → polling" | "What else is related?" |

**Implementation**:
- SQLite `structured_memory` table with type, category, keywords, confidence, use_count, decay_rate, project_scope, related_ids
- Memory freshness rules: today=1.0, this week=0.9, this month=0.7, >1 month=0.4, >3 months=0.2
- MCP tools: `save_memory`, `recall_memories` (OR-logic word search), `validate_memory`, `link_memories`, `memory_stats`
- Later enhanced with: graph edges, spreading activation, Hebbian learning, working memory (7-item limit), memory consolidation, deduplication, decay

**Sub-plan**: [plan_3_structured_memory.md](C:\Users\Oleh\.claude\plans\plan_3_structured_memory.md)

---

### 5.4 Prolog Reasoning Engine ("The Logician")

**Problem**: LLM reasoning degrades with inference depth. Multi-step logic is pattern-matched, not genuine.

**Research**: GPT-4 + Prolog = 100% vs GPT-4 + CoT = 12.5%. LoRP framework. Training 3B models to use Prolog via RLVR/GRPO.

**Key property**: As inference depth increases, LLM accuracy degrades but Prolog accuracy stays constant or improves.

**Implementation**:
- pytholog library (pure Python, zero external dependencies)
- MCP tools: `prolog_create_kb`, `prolog_query`, `prolog_add_facts`, `prolog_list_kbs`
- Later enhanced with: `prolog_validate_security`, `prolog_task_schedule`, `prolog_auto_analyze`
- CLAUDE.md: Logical Reasoning Protocol — list facts, rules, query, trace chain, use Prolog if >3 steps
- Pre-built patterns: dependency ordering, security checking, task scheduling

**Example**: Transitive dependency verification:
```prolog
depends(engine, security_governor).
depends(security_governor, allowlist).
transitive_dep(X,Y) :- depends(X,Y).
transitive_dep(X,Y) :- depends(X,Z), transitive_dep(Z,Y).
% Query: transitive_dep(engine, allowlist) → Yes
```

**Sub-plan**: [plan_2_prolog_logician.md](C:\Users\Oleh\.claude\plans\plan_2_prolog_logician.md)

---

### 5.5 Confidence-Gated Execution ("The Governor of Thought")

**Problem**: Claude proceeds with low-confidence actions without flagging uncertainty.

**Research**: AAAI 2025 metacognition; OpenReview 2025 (extended thinking ≠ metacognition); Jaynes evidence-in-decibels framework.

**Three confidence levels**:
- **HIGH (>80%)**: Proceed — done this before, clear info, no contradictions
- **MEDIUM (50-80%)**: Proceed with caution — state assumptions, note risks
- **LOW (<50%)**: STOP — explain uncertainty, check memory/code, or ask user

**LOW triggers**: Haven't read target file, similar attempt failed before, contradictory approaches, guessing at API/flags, >3 sequential dependencies.

**Implementation**:
- MCP tool: `confidence_check(action, have_read_target, similar_failed_before, dependencies_clear)` — scores based on preparation + past failures in memory
- CLAUDE.md: Confidence Self-Check protocol before any file modification
- Later planned upgrade: Bayesian evidence tracking in decibels (Jaynes Ch. 4)

**Sub-plan**: [plan_4_confidence_gate.md](C:\Users\Oleh\.claude\plans\plan_4_confidence_gate.md)

---

### 5.6 Step-wise Reflection ("The Mirror")

**Problem**: No continuous self-evaluation. Claude can drift from the original goal without noticing.

**Research**: AGI 2025 — step-wise reflection is one of two critical gaps. Nature Comms 2025 brain-inspired planning.

**Reflection checkpoint** (after every significant action):
1. **Goal**: restate original request
2. **Just did**: what action was taken
3. **Result**: what happened
4. **On track?**: yes / no / partially
5. **Next**: what to do and why

**Circular reasoning detection**: If editing the same file for the 3rd time, or switching between approaches — STOP. List all attempts, identify root cause, try fundamentally different approach.

**Implementation**:
- MCP tool: `reflect(goal, current_state, attempts_on_current_step)` — detects drift, circular reasoning, auto-saves episodic memory on issues
- CLAUDE.md: Reflection Checkpoints + Circular Reasoning Detection protocols

**Sub-plan**: [plan_5_stepwise_reflection.md](C:\Users\Oleh\.claude\plans\plan_5_stepwise_reflection.md)

---

### 5.7 Cross-Project Knowledge Graph ("The Web")

**Problem**: Lessons learned in one project are siloed. 13 projects, 41 memory files, no connections.

**Research**: GraphRAG (Microsoft 2024); CoALA memory architecture; spreading activation (ACT-R).

**Graph structure**: Nodes (memories) connected by typed edges (caused_by, fixed_with, similar_to, depends_on, applies_to).

**Implementation**:
- `related_ids` JSON field in structured_memory for associative links
- MCP tools: `traverse_knowledge_graph(start_id, depth)`, `cross_project_search(query)`
- Later enhanced with: `spreading_activation`, `memory_connect`, `memory_hubs`, `hebbian_learn`, `memory_consolidate`

**Sub-plan**: [plan_6_knowledge_graph.md](C:\Users\Oleh\.claude\plans\plan_6_knowledge_graph.md)

---

## 6. Implementation Details

### 6.1 What Was Built

**CLAUDE.md Cognitive Protocols** (10 protocols):
- Before Every Task, Context Placement Rules, Anti-Pattern Checklist, Confidence Self-Check, Reflection Checkpoints, Circular Reasoning Detection, Logical Reasoning Protocol, Memory Types, Memory Freshness, Cross-Project Learning

**MCP Tools** — grew from 76 to 91+ tools across multiple sessions:

| Category | Tools |
|----------|-------|
| Structured Memory | `save_memory`, `recall_memories`, `validate_memory`, `link_memories`, `memory_stats`, `delete_memory`, `enhanced_memory_stats` |
| Context | `prepare_context` |
| Anti-Patterns | `check_antipatterns` |
| Reflection | `reflect` |
| Confidence | `confidence_check` |
| Prolog | `prolog_create_kb`, `prolog_query`, `prolog_add_facts`, `prolog_list_kbs`, `prolog_validate_security`, `prolog_task_schedule`, `prolog_auto_analyze` |
| Knowledge Graph | `traverse_knowledge_graph`, `cross_project_search`, `spreading_activation`, `memory_connect`, `memory_hubs`, `hebbian_learn` |
| Working Memory | `working_memory_load`, `working_memory_get`, `working_memory_clear` |
| Workflows | `run_cognitive_workflow` (session_start, before_edit, after_edit, on_error) |
| Memory Management | `decay_memories`, `memory_consolidate`, `find_duplicate_memory` |

**SQLite Schema** (`wizard_state.db`):
- `structured_memory` table: id, memory_type, category, title, content, keywords, confidence, use_count, created_at, last_accessed, last_validated, decay_rate, project_scope, related_ids, source
- `memory_edges` table: source_id, target_id, edge_type, weight, created_at
- `working_memory` table: slot (1-7), memory_id, loaded_at
- 3 indexes: type, keywords, project

### 6.2 MCP Protocol Fix (Critical)

**Root cause found**: Claude Code sends bare JSON lines over stdio, not Content-Length framed messages. Our MCP server expected Content-Length headers and would parse the JSON as a "header line", get stuck, and never respond.

**Fix**: `read_message()` tries bare JSON first, falls back to Content-Length. `write_message()` outputs JSON lines.

**Configuration**: MCP server registered via `claude mcp add` (stored in `~/.claude.json`), not `.mcp.json` file. The `-s user` flag makes it available to ALL projects.

### 6.3 Tests

| Phase | Tests | Coverage |
|-------|-------|----------|
| Initial cognitive tools | 28 tests | Memory CRUD, anti-patterns, confidence, reflection, Prolog, context, graph |
| v2 bug fixes | +10 tests | Deduplication, decay, case-insensitive search, self-link prevention |
| Proactive workflows | +5 tests | Session start, on_error, before_edit workflows |
| Original server tests | 37 tests | DB operations, MCP protocol, tool registry |
| **Total** | **75-80+ tests** | All passing |

### 6.4 Proactive Tool Triggers

CLAUDE.md includes a conversational trigger table mapping natural language patterns to automatic tool invocations:

| User says... | Auto-invoke |
|---|---|
| "Remember that..." | `save_memory` |
| "What do you remember about X?" | `recall_memories(query=X)` |
| "I want to rewrite X lines" | `check_antipatterns(lines_changed=N)` |
| "Let me try again" | `check_antipatterns(is_retry=true)` |
| "Edit security/auth/governor..." | `confidence_check` |
| "Prove it with Prolog" | `prolog_create_kb` + `prolog_query` |
| "Am I on track?" | `reflect(attempts=N)` |
| "Search all projects for X" | `cross_project_search(query=X)` |
| Any error encountered | `recall_memories(query=error_text)` |

---

## 7. Later Conversations — Additional Enhancements

### 7.1 Cognitive v2 Upgrade (2026-03-27)

A follow-up session performed static analysis of 11,387 LOC C++ and ~1,500 LOC Python, finding:

**4 bugs fixed**:
1. Operator precedence in `_infer_state` — parentheses around ternary
2. Confidence check defaults — `have_read_target` defaulted to `True` (false HIGH confidence)
3. Reflect auto-save duplicates — added `find_duplicate_memory()` check
4. Self-link prevention — `link_memories()` ignores `id1 == id2`

**6 enhancements**:
1. Relevance scoring in `recall_memories` (keyword match ratio + freshness + frequency)
2. Case-insensitive search (LOWER() on all LIKE queries)
3. Memory deduplication before insert
4. Memory decay function + tool
5. Delete memory tool exposed via MCP
6. Tool execution timeout (120s via threading)

### 7.2 Brain Architecture Upgrade (2026-03-27)

Added graph-based memory inspired by neuroscience:
- **Memory edges table** with typed relationships and weights
- **Spreading activation** — graph traversal with decay factor
- **Hebbian learning** — co-activated memories strengthen their connection
- **Working memory** — 7-item limit (Miller's Law), explicit load/get/clear
- **Memory consolidation** — episodic → semantic promotion for validated memories

### 7.3 Proactive Tools Upgrade (2026-03-27)

Key insight: **Tools existed but weren't being used automatically.** The fix was adding "AUTO-INVOKE when:" clauses to tool descriptions — these are what Claude Code reads to decide when to invoke tools.

Added `run_cognitive_workflow` with 4 workflows:
- `session_start`: check MagicHat → recall recent → list instances → consolidate
- `before_edit`: prepare_context → confidence_check → check_antipatterns
- `after_edit`: reflect → save_memory
- `on_error`: search memories → cross-project search → antipattern check

### 7.4 Critical C++ Bugs Found (2026-03-27)

Full code review revealed security-critical issues:
1. **Command injection** in DAB subprocess — string concat without escaping
2. **Dangling WebSocket refs** — lambda captures `&ws` by reference in detached threads
3. **Hardcoded user path** — falls back to `"C:/Users/Oleh"`

### 7.5 Cognitive Architecture Research (2026-03-27)

Deep research session produced [cognitive_architecture_research.md](research/cognitive_architecture_research.md) covering:
- Jaynes' probability theory as extended logic (Chapters 1-5, 11, 20)
- Bayesian confidence in decibels — proposed replacement for heuristic scoring
- Multi-hypothesis reasoning from ToT/GoT literature
- Production compilation from ACT-R (compress repeated procedures)
- Impasse-driven learning from SOAR (decompose blocks into subgoals)
- Answer Set Programming alongside Prolog

**8 concrete improvement proposals** for future work (see Section 8).

---

## 8. Future Improvements (From Research)

| Priority | Proposal | Source | Description |
|----------|----------|--------|-------------|
| 1 | Bayesian Confidence Engine | Jaynes Ch. 4 | Replace heuristic 0-1 scores with evidence in decibels |
| 2 | Multi-Hypothesis Reasoning | ToT/GoT + Jaynes Ch. 5 | Generate 2-3 hypotheses, evaluate each, pick best |
| 3 | Production Compilation | ACT-R/SOAR | Compress repeated multi-step patterns into single procedures |
| 4 | Impasse-Driven Learning | SOAR | When stuck 3+ times, create explicit subgoal instead of retrying |
| 5 | Answer Set Programming | DSPy + ASP 2025 | Add clingo solver for constraint satisfaction |
| 6 | Memory Chunking | SOAR + CoALA | Merge frequently co-activated memories |
| 7 | Calibration Tracking | Ye et al. 2025 | Track prediction accuracy, compute calibration curves |
| 8 | Entropy-Based Uncertainty | TECP 2025 + Jaynes Ch. 11 | Use token entropy to detect when model is uncertain |

---

## 9. Key References

### Primary Sources
- Jaynes, E.T. (2003). *Probability Theory: The Logic of Science*. Cambridge University Press.
- Cox, R.T. (1961). *The Algebra of Probable Inference*. Johns Hopkins Press.
- Shannon, C.E. (1948). "A Mathematical Theory of Communication." Bell System Technical Journal.

### LLM Reasoning
- Wei et al. (2022). "Chain-of-Thought Prompting." NeurIPS. [arXiv:2201.11903](https://arxiv.org/abs/2201.11903)
- Wang et al. (2023). "Self-Consistency Improves CoT Reasoning." ICLR. [arXiv:2203.11171](https://arxiv.org/abs/2203.11171)
- Yao et al. (2023). "Tree of Thoughts." NeurIPS. [arXiv:2305.10601](https://arxiv.org/abs/2305.10601)
- Besta et al. (2024). "Graph of Thoughts." AAAI. [arXiv:2308.09687](https://arxiv.org/abs/2308.09687)
- Besta et al. (2025). "Demystifying Chains, Trees, and Graphs of Thoughts." [arXiv:2401.14295](https://arxiv.org/abs/2401.14295)
- AGoT (2025). "Adaptive Graph of Thoughts." [arXiv:2502.05078](https://arxiv.org/abs/2502.05078)
- LATS (2024). "Language Agent Tree Search." ICML. [arXiv:2310.04406](https://arxiv.org/abs/2310.04406)
- Ranked Voting Self-Consistency (2025). ACL. [arXiv:2505.10772](https://arxiv.org/abs/2505.10772)

### Prolog + LLM
- LoRP (2025). "LLM-based Logical Reasoning via Prolog." [KBS](https://www.sciencedirect.com/science/article/abs/pii/S0950705125011815)
- ProSLM (2024). "Prolog Synergized Language Model." NeSy. [arXiv:2409.11589](https://arxiv.org/abs/2409.11589)
- Training LMs for Prolog (2025). [arXiv:2512.07407](https://arxiv.org/abs/2512.07407)
- DSPy + ASP (2025). Neural Networks. [ScienceDirect](https://www.sciencedirect.com/science/article/pii/S0893608025001947)

### Memory
- MemGPT (2024). ICLR. [arXiv:2310.08560](https://arxiv.org/abs/2310.08560)
- Mem0 (2025). [arXiv:2504.19413](https://arxiv.org/abs/2504.19413)
- ACON (2025). [arXiv:2510.00615](https://arxiv.org/abs/2510.00615)
- Memory Survey (2025). [arXiv:2512.13564](https://arxiv.org/abs/2512.13564)
- Episodic Memory Position (2025). [arXiv:2502.06975](https://arxiv.org/abs/2502.06975)
- Mem^p Procedural Memory (2025). [arXiv:2508.06433](https://arxiv.org/abs/2508.06433)

### Cognitive Architectures
- CoALA (2024). TMLR. [arXiv:2309.02427](https://arxiv.org/abs/2309.02427)
- Cognitive Design Patterns (2025). AGI. [arXiv:2505.07087](https://arxiv.org/abs/2505.07087)
- Agentic AI Survey (2025). [arXiv:2601.12560](https://arxiv.org/abs/2601.12560)
- Brain-Inspired Planning (2025). [Nature Comms](https://www.nature.com/articles/s41467-025-63804-5)

### Context & Uncertainty
- Context Rot (2025). [Chroma Research](https://www.trychroma.com/research/context-rot)
- Metacognition AAAI (2025). [AAAI](https://ojs.aaai.org/index.php/AAAI/article/view/34723)
- Metacognition in LRMs (2025). [OpenReview](https://openreview.net/forum?id=JGG9EdHyZc)
- UQ Survey (2025). ACL Findings.
- Calibration Survey (2025). KDD.
- Context Engineering (2025). [philschmid.de](https://www.philschmid.de/context-engineering-part-2)

---

## 10. Project Files

| File | Purpose |
|------|---------|
| `CLAUDE.md` | Cognitive protocols, proactive tool triggers, behavior rules |
| `src/mcp/wizard_mcp_server.py` | MCP server with 91+ tools |
| `src/mcp/wizard_db.py` | SQLite DAL with structured_memory, edges, working_memory |
| `src/mcp/test_cognitive_tools.py` | 28+ cognitive tool tests |
| `src/mcp/call_tool.py` | Direct tool caller for C++ bridge |
| `research/cognitive_architecture_research.md` | Full research paper (650 lines) |
| `prompts/cognitive_tool_tests.md` | 28 test questions with scoring |
| `prompts/continue_cognitive_enhancement.md` | Continuation prompt for new sessions |
| `conversation_cognitive_enhancement.md` | Conversation summary |

**Branch**: `claude-code-orchestrator`
**Commits**: 5+ commits implementing all enhancements
**Model**: Claude Opus 4.6 (1M context)
