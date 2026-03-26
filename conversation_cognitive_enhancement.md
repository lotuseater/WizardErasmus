# Cognitive Enhancement Conversation — 2026-03-26/27

## Summary

This conversation explored how to improve Wizard Erasmus's thinking, reasoning, and memory capabilities. It involved deep analysis of all Claude Code usage on this PC, cutting-edge research into LLM cognition, and **full implementation of all 7 cognitive enhancements**.

## What Was Analyzed

- **13 projects** on this PC with Claude Code sessions
- **507 conversation JSONL files** across all projects
- **41 memory files** across all project memory directories
- **Git history** across Wizard_Erasmus, Serial_to_Google_Doc, Serial_to_Google_Doc_topdown
- **Global settings** in `C:\Users\Oleh\.claude\settings.json`

## Diagnosed Problems

### 1. Context Rot (PRIMARY)
- All LLMs degrade starting at ~500-750 words for precision tasks (Chroma 2025, 18 models)
- Lost-in-the-middle effect: 30%+ accuracy drop for mid-context information
- Instruction-following collapses by 20-35 points as context grows
- This is why important instructions get "forgotten" — they're pushed into the attention dead zone

### 2. Repeated Mistakes
- Same bugs reintroduced across sessions (null handling, build configs, Enter-key fixes)
- Memory files exist but are flat, unranked, never auto-saved
- No mechanism to detect "I'm about to make the same mistake"

### 3. Large Rewrites Going Wrong
- Serial_to_Google_Doc: direct C++ rewrite had MAE 1.923m vs Python's 0.387m
- LLMs lack "commitment and reconsideration" — don't know when to abandon a failing approach

### 4. Research Overhead Per Session
- Flat memory loading, no task-specific relevance ranking
- Each session re-explores what was already documented

## Research Findings

### LLM Reasoning
- LLM reasoning chains can be "fluent yet logically inconsistent" — pattern-matched, not genuine inference
- Extended thinking does NOT automatically confer meta-cognitive ability (OpenReview 2025)
- Self-consistency voting improves accuracy; ranked voting (Borda, instant-runoff) outperforms naive majority

### Prolog + LLM
- **GPT-4 + Prolog: 100% accuracy vs GPT-4 + CoT: 12.5%** on math word problems
- LoRP framework: NL → FOL → Prolog → deterministic execution
- Production-ready Prolog-MCP server exists (Trealla Prolog, 12ms latency)
- As inference depth increases, LLM degrades but Prolog stays constant

### Memory & Context
- Mem0: 26% uplift, 91% lower latency, 4 memory types (episodic/semantic/procedural/associative)
- ACON: reduces tokens 26-54% while maintaining performance
- Best practice: load LESS context but MORE relevant context

### Cognitive Architecture
- Two critical gaps in LLM agents: commitment/reconsideration + step-wise reflection
- Five canonical agentic patterns: tool use, reflection, ReAct, planning, multi-agent collaboration

## 7 Enhancement Plans Created

All plans at `C:\Users\Oleh\.claude\plans\`:

| # | Enhancement | Code Name | Impact |
|---|------------|-----------|--------|
| 1 | Context Preprocessor | "The Librarian" | CRITICAL |
| 2 | Prolog Reasoning Engine | "The Logician" | HIGH |
| 3 | Structured Memory | "The Archive" | HIGH |
| 4 | Confidence-Gated Execution | "The Governor of Thought" | MEDIUM-HIGH |
| 5 | Step-wise Reflection | "The Mirror" | MEDIUM |
| 6 | Cross-Project Knowledge Graph | "The Web" | MEDIUM |
| 7 | Anti-Pattern Detection | "The Sentinel" | HIGH |

### Plan Files
- `shimmying-spinning-hearth.md` — Master plan
- `plan_1_context_preprocessor.md` — Context ranking and filtering
- `plan_2_prolog_logician.md` — Formal logic reasoning
- `plan_3_structured_memory.md` — Typed memory with decay
- `plan_4_confidence_gate.md` — Uncertainty-gated execution
- `plan_5_stepwise_reflection.md` — Continuous self-evaluation
- `plan_6_knowledge_graph.md` — Cross-project knowledge links
- `plan_7_antipattern_sentinel.md` — Known-bad pattern detection

## Execution Approach
For each item: Research → Prompt Engineering → Full Stack (MCP + C++)
After each completed item: spawn enhanced Wizard Erasmus instance to continue

## Key References
- AGoT: arxiv.org/abs/2502.05078
- LATS (ICML 2024): arxiv.org/abs/2310.04406
- LoRP (Prolog): sciencedirect.com/science/article/abs/pii/S0950705125011815
- Context Rot: trychroma.com/research/context-rot
- ACON: arxiv.org/abs/2510.00615
- Mem0: arxiv.org/abs/2504.19413
- Cognitive Patterns: arxiv.org/abs/2505.07087
- Metacognition: ojs.aaai.org/index.php/AAAI/article/view/34723

## Implementation Status — ALL 7 ITEMS COMPLETE

### What Was Built

**CLAUDE.md Cognitive Protocols (prompt-level):**
- Before Every Task protocol (parse, identify domain, rank memory, check failures, plan)
- Context Placement Rules (start/end, never middle-only, re-state after 15+ exchanges)
- Anti-Pattern Checklist (7 checks before any action)
- Confidence Self-Check (HIGH/MEDIUM/LOW with triggers)
- Reflection Checkpoints (goal/action/result/on-track/next)
- Circular Reasoning Detection (3rd attempt = stop)
- Logical Reasoning Protocol (facts/rules/query/trace)
- Memory Types (episodic/semantic/procedural/associative with recall priority)
- Memory Freshness (decay from 1.0 today to 0.2 after 3 months)
- Cross-Project Learning (domain-specific project references)

**Memory Restructuring:**
- All 5 existing memory files: enhanced frontmatter (memory_type, relevance_keywords, priority, last_useful, decay_rate)
- New: `episodic_antipatterns_catalog.md` — 8 known-bad patterns from 507 conversations
- New: `project_cognitive_enhancement.md` — tracking this initiative
- MEMORY.md reorganized by type (User, Feedback/Procedural, Project/Semantic, Episodic)

**MCP Tools (15 new tools, 91 total):**

| Tool | Category | Purpose |
|------|----------|---------|
| `save_memory` | Cognitive | Save typed memory (episodic/semantic/procedural/associative) |
| `recall_memories` | Cognitive | Search memories with type/category/recency filters |
| `validate_memory` | Cognitive | Mark memory as still valid (reset decay) |
| `link_memories` | Cognitive | Create associative links between memories |
| `memory_stats` | Cognitive | Overview by type/category/freshness |
| `prepare_context` | Context | Rank all context by task relevance, build briefing |
| `check_antipatterns` | Anti-Pattern | Check action against 7 known-bad patterns |
| `reflect` | Reflection | Evaluate progress, detect drift and circular reasoning |
| `confidence_check` | Confidence | Rate confidence before risky actions |
| `prolog_create_kb` | Prolog | Create knowledge base with facts/rules |
| `prolog_query` | Prolog | Query for logical inference |
| `prolog_add_facts` | Prolog | Add facts to existing KB |
| `prolog_list_kbs` | Prolog | List active knowledge bases |
| `traverse_knowledge_graph` | Graph | Follow associative links between memories |
| `cross_project_search` | Graph | Search across all projects |

**SQLite Schema Extension:**
- New `structured_memory` table in wizard_state.db
- 3 indexes (type, keywords, project)
- Full CRUD + graph traversal + cross-project search

**Tests:** All 37 existing tests pass, no regressions.

## Session Info
- Branch: `claude-code-orchestrator`
- Date: 2026-03-26/27
- Model: Claude Opus 4.6 (1M context)
