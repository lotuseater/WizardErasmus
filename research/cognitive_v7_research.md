# Cognitive Architecture v7 Research: Argumentation, Tool Routing, Self-Consistency

**Date**: 2026-03-27
**Status**: Research complete, improvements implementing
**Session**: 7 (continuing from v6 cognitive_pulse + usage analysis)

## 1. Research Domains Explored

### 1.1 Dung's Argumentation Framework for Memory Conflict Resolution

**Core idea**: We have Pollock's defeaters (rebutting/undercutting) but lack formal semantics
for determining which memories are "acceptable" given all attacks. Dung's abstract
argumentation framework (AF) provides grounded, preferred, and stable extensions — sets of
arguments that survive all attacks.

**Key papers**:
- **Enhancing Conflict Resolution in Language Models via Abstract Argumentation**
  (ScienceDirect/Neurocomputing, Nov 2025, arXiv 2412.16725): Trains LLMs to compute
  grounded and complete extensions from Dung AFs. Process explanations crucial for learning
  — models with step-by-step labelling outperform Q&A-only training.
  - Source: https://www.sciencedirect.com/science/article/abs/pii/S0925231225027651
- **Dung (1995)**: Original AF formulation. Arguments attack each other; grounded extension
  is the minimal set that defends itself against all attacks.
- **On the evolving relation between Belief Revision and Argumentation** (ResearchGate):
  Maps AGM revision operators to argumentation semantics — our AGM revision + Dung
  extensions would create a unified framework.

**Implementation for Wizard Erasmus**: Add `compute_grounded_extension` that:
1. Builds attack graph from memory_edges (relationship="contradicts") + defeaters table
2. Computes grounded extension via iterative labelling (IN/OUT/UNDEC)
3. Returns which memories are "acceptable" (IN), "defeated" (OUT), or "undecided" (UNDEC)
4. Integrates with `recall_memories` to prefer IN-labelled memories

### 1.2 Tool Transition Graph (AutoTool Pattern)

**Core idea**: Tool invocations follow predictable sequential patterns. By building a
directed graph of tool transitions (which tool follows which), we can predict the next
likely tool call — reducing LLM reasoning overhead and improving cognitive_pulse recommendations.

**Key papers**:
- **AutoTool: Efficient Tool Selection for Large Language Model Agents** (arXiv 2511.14650,
  Nov 2025): Graph-based framework exploiting "tool usage inertia." Constructs directed
  graph from historical trajectories, where nodes=tools and edges=transition probabilities.
  Reduces LLM calls by 15-25% and token consumption by 10-40%.
  - Source: https://arxiv.org/abs/2511.14650
- **Graph-Based Self-Healing Tool Routing for Cost-Efficient LLM Agents** (arXiv 2603.01548,
  Mar 2026): Self-Healing Router treats control-flow as graph routing (Dijkstra) rather than
  LLM reasoning. Matches ReAct correctness while reducing control-plane LLM calls by 93%.
  On failure, reweights edges to infinity and reroutes. Fault-tolerant by design.
  - Source: https://arxiv.org/abs/2603.01548

**Implementation for Wizard Erasmus**: Add `tool_usage_log` table and functions:
1. `log_tool_call(tool_name, context_type)` — record every tool invocation
2. `get_tool_predictions(last_tool, context_type)` — predict next tools from transition graph
3. Integrate into `cognitive_pulse` — recommend tools based on transition probabilities
4. Self-healing: if a tool fails, increase failure count and reduce its recommendation weight

### 1.3 Confidence-Informed Self-Consistency (CISC)

**Core idea**: When evaluating multiple hypotheses, weight each by its confidence score
rather than treating all equally. This is the CISC pattern applied to our multi_hypothesis tool.

**Key papers**:
- **Confidence Improves Self-Consistency in LLMs** (ACL 2025 Findings, arXiv 2502.06233):
  CISC adds confidence scoring to self-consistency voting. Reduces required reasoning paths
  by 40%+ while matching or exceeding accuracy. Within-question confidence evaluation is
  key — standard evaluation methods are poor predictors.
  - Source: https://aclanthology.org/2025.findings-acl.1030/
  - Code: https://github.com/taubenfeld/CISC
- **Automated Consistency Analysis of LLMs** (arXiv 2502.07036, 2026): Self-validation +
  cross-LLM validation for consistency checking.

**Implementation for Wizard Erasmus**: Enhance `multi_hypothesis`:
1. Add confidence weighting to hypothesis scoring (weighted majority vote)
2. Compute agreement ratio — how much hypotheses agree with each other
3. Flag low-agreement scenarios for deeper investigation
4. Already have Bayesian db scores — use them as weights

### 1.4 Context Staleness Detection

**Core idea**: 65% of enterprise AI failures in 2025 were attributed to context drift or
memory loss during multi-step reasoning. Detecting when context is getting stale and
proactively refreshing it prevents these failures.

**Key research**:
- **JetBrains Research: Cutting Through the Noise** (Dec 2025): Observation masking targets
  environment observations only while preserving action and reasoning history. Typical SE
  agent turns heavily skew towards observation content.
  - Source: https://blog.jetbrains.com/research/2025/12/efficient-context-management/
- **Anthropic: Effective Context Engineering for AI Agents** (2026): Context as a
  first-class engineering concern, not an afterthought.
  - Source: https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- **ACON: Optimizing Context Compression** (arXiv 2510.00615, OpenReview ICLR 2026):
  Reduces tokens 26-54% while maintaining performance. Novel hybrid compression approach.
- **Memory Blocks (Letta)**: Structures context window into discrete functional units.
- **TTT-E2E (NVIDIA)**: Compresses long context into model weights, 2.7x speedup at 128K.

**Implementation for Wizard Erasmus**: Not a tool but a protocol enhancement:
1. Track conversation exchange count in cognitive_pulse
2. After 15+ exchanges, auto-flag "CONTEXT_STALE" signal
3. Recommend re-reading critical files / re-stating constraints
4. Track which memories were loaded at conversation start vs. now

### 1.5 Multi-Modal Retrieval Fusion (SimpleMem Pattern)

**Core idea**: Our current memory search is keyword-based LIKE queries. The state of the
art uses multiple retrieval strategies in parallel: semantic, lexical, graph, temporal —
then fuses results with reranking. Multiple retrievers achieve 91.4% on LongMemEval vs.
single-strategy approaches.

**Key research**:
- **SimpleMem** (2026): Three complementary retrieval layers:
  1. Semantic (dense): 1024-dimensional embeddings
  2. Lexical (sparse): BM25-style keyword indexing
  3. Symbolic (metadata): Structured filters (timestamps, entities)
  - Source: https://www.blog.brightcoding.dev/2026/03/03/simplemem
- **BMX** (2025): Extends BM25 with entropy-weighted similarity + semantic augmentation
  via LLM-generated paraphrases. +1-2 nDCG@10 points.
- **Cross-Encoder BM25 Rediscovery** (2025): A cross-encoder trained for relevance
  rediscovers a semantic variant of BM25, suggesting BM25 captures fundamental retrieval
  structure.
  - Source: https://www.shaped.ai/blog/cross-encoder-rediscovers-a-semantic-variant-of-bm25

**Implementation for Wizard Erasmus**: Enhance memory search without embeddings:
1. Add TF-IDF scoring to `recall_memories` (term frequency weighting)
2. Add graph-based retrieval (spreading activation from keyword matches)
3. Fuse keyword + graph + temporal scores with weighted combination
4. Full embedding search deferred until embedding service available

### 1.6 Self-Healing Tool Routing

**Core idea**: When a tool fails, don't just retry — reroute through an alternative path.
The Self-Healing Router (arXiv 2603.01548) uses a cost-weighted graph where tool failures
trigger edge reweighting and path recomputation via Dijkstra.

**Not implemented this session** — would require significant refactoring of the workflow
system. The tool transition graph (1.2) provides a lighter-weight version of this pattern.
Full self-healing routing could be a future enhancement.

### 1.7 HTN Planning (ChatHTN Pattern)

**Key papers**:
- **ChatHTN** (ICML 2025, arXiv 2505.11814): Interleaves symbolic HTN planning with
  LLM-generated decompositions. Provably sound plans.
- **Towards a General Framework for HTN Modeling with LLMs** (ICAPS 2025): LLM-assisted
  HTN method creation.

**Not implemented this session** — existing SOAR impasse + subgoal decomposition covers
most use cases. HTN adds precondition/postcondition tracking for method selection.

## 2. Implementation Summary

### New Database Table
- `tool_usage_log` — tracks tool invocations and transitions for AutoTool pattern

### New DB Functions (wizard_db.py)
1. `compute_grounded_extension()` — Dung's argumentation on memory attack graph
2. `log_tool_usage(tool_name, context_type, success)` — record tool invocations
3. `get_tool_transitions(last_tool, context_type)` — predict next tools
4. `get_tool_usage_stats()` — overall tool usage statistics

### New MCP Tools (2)
1. `compute_grounded_extension` — Determine which memories survive all attacks
2. `tool_usage_stats` — View tool transition graph and usage patterns

### Enhanced Existing Tools
- `cognitive_pulse` — now uses tool transition graph for smarter recommendations
- `multi_hypothesis` — CISC-style confidence weighting for hypothesis scoring
- `recall_memories` — TF-IDF scoring boost + graph-aware retrieval

### Enhanced Workflows
- `cognitive_pulse` signals "CONTEXT_STALE" after 15+ exchanges
- `cognitive_pulse` uses tool_usage_log transition probabilities for action recommendations

## 3. Cross-Project Scaling Strategy

**Problem**: cognitive_pulse and 138 MCP tools exist but only in Wizard_Erasmus. Other
projects have the MCP server available but don't have the cognitive protocols in CLAUDE.md.

**Solution**: Create a reusable cognitive CLAUDE.md snippet that can be included in any
project. The key sections are:
1. The Cognitive Pulse Rule (mandatory per-interaction call)
2. Conversational triggers → tool mapping table
3. Coding workflow triggers → tool mapping table

## 4. Scientific Foundation

| Feature | Theory | Key Reference |
|---------|--------|---------------|
| Grounded extensions | Dung's AF (1995) | ScienceDirect (2025) arXiv 2412.16725 |
| Tool transition graph | Usage inertia | AutoTool (2025) arXiv 2511.14650 |
| Self-healing routing | Graph-based routing | arXiv 2603.01548 (2026) |
| CISC weighted voting | Self-consistency | ACL 2025, arXiv 2502.06233 |
| Context staleness | Context engineering | JetBrains Research (2025), Anthropic (2026) |
| Multi-modal retrieval | Retrieval fusion | SimpleMem (2026), BMX (2025) |
| HTN planning | Hierarchical decomposition | ChatHTN ICML 2025, ICAPS 2025 |
