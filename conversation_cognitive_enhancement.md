# Cognitive Enhancement Conversation — 2026-03-26/27

## Summary

This conversation (spanning 6+ sessions) explored how to improve Wizard Erasmus's thinking, reasoning, and memory capabilities. It involved deep analysis of all Claude Code usage on this PC, cutting-edge research into LLM cognition (55+ papers), and implementation of a full cognitive architecture: **138 MCP tools, 383 tests, 13 DB tables, Bayesian reasoning, SOAR impasse learning, ACT-R production compilation, abductive/counterfactual reasoning, spaced repetition memory, and metacognitive dual-process routing.**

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

---

## Session 2: Bug Fixes + Brain Architecture (2026-03-27)

### Bug Fixes (v2)
Static analysis of 11,387 LOC C++ and ~1,500 LOC Python found:
- **Operator precedence** in `_infer_state` — missing parentheses around ternary
- **Confidence check defaults** — `have_read_target` defaulted to `True` (gave false HIGH confidence)
- **Reflect auto-save duplicates** — added `find_duplicate_memory()` check
- **Self-link prevention** — `link_memories()` now ignores `id1 == id2`

### Enhancements
- Relevance scoring in `recall_memories` (keyword match + freshness + frequency)
- Case-insensitive search (LOWER() on all LIKE queries)
- Memory deduplication before insert
- Memory decay function + `decay_memories` tool
- `delete_memory` tool exposed via MCP
- Tool execution timeout (120s via threading)

### Brain Architecture
Added graph-based memory inspired by neuroscience:
- **memory_edges table** — typed relationships (caused_by, fixed_with, similar_to, depends_on, contradicts) with weights
- **Spreading activation** — BFS through graph with decay factor per hop
- **Hebbian learning** — "neurons that fire together wire together" — co-recalled memories strengthen connections
- **Working memory** — 7-item limit (Miller's Law), explicit load/get/clear
- **Memory consolidation** — episodic → semantic promotion for high-use memories, orphan pruning, edge decay

**Tests:** 75 passing.

---

## Session 3: Proactive Workflows + Bayesian + SOAR + ACT-R (2026-03-27)

### Proactive Tools
Key insight: **Tools existed but weren't being used automatically.** Fix: added "AUTO-INVOKE when:" clauses to tool descriptions and created `run_cognitive_workflow` with 4 initial workflows:
- `session_start`: MagicHat → recall recent → list instances → consolidate
- `before_edit`: prepare_context → confidence_check → check_antipatterns
- `after_edit`: reflect → save_memory
- `on_error`: search memories → cross-project search → antipattern check

Added 24 conversational trigger patterns mapping natural language to auto-invocations.

### Bayesian Confidence (Jaynes Ch. 4)
- `bayesian_confidence` — evidence in decibels: +10 dB = 10:1 odds
- `update_evidence` — accumulate evidence for hypotheses
- `resolve_hypothesis` — mark correct/incorrect for calibration
- `multi_hypothesis` — Graph-of-Thought: score 2+ hypotheses, detect when ALL are unlikely
- Upgraded `confidence_check` from heuristic 0-1 to Bayesian evidence in dB

### Production Compilation (ACT-R)
- `record_procedure` — tracks multi-step patterns, compiles after 3 successes
- `recall_procedure` — instant recall of compiled procedures
- `prepare_context` upgraded to check compiled procedures FIRST

### Impasse-Driven Learning (SOAR)
- `detect_impasse` — when stuck 3+ times, STOP retrying, create subgoal
- `resolve_impasse` — save resolution as procedural memory
- `reflect` upgraded to auto-trigger impasse at 3+ attempts

### Memory Chunking + Calibration
- `chunk_memories` — merge frequently co-activated memory pairs (SOAR pattern)
- `calibration_stats` + `record_outcome` — track prediction accuracy over time

**New DB tables:** bayesian_hypotheses, calibration_log, production_patterns, impasse_log.
**New workflows:** debugging, test_failure, code_review, after_success.
**Tests:** 234 passing.

---

## Session 4: Logic & Formal Reasoning (2026-03-27)

### Research
Studied 10+ topics: Abductive Reasoning, Non-monotonic Logic, ASP, Epistemic Modal Logic,
Defeasible Reasoning, Belief Revision (AGM), Paraconsistent Logic, Curry-Howard Correspondence.

### Abductive Reasoning (Peirce)
- `abductive_explain` — generates hypotheses from surprising observations (unlike multi_hypothesis which evaluates)
- Scores by: explanatory power, simplicity, plausibility (memory), testability, cost
- Domain-specific templates: build, test, security, debugging

### AGM Belief Revision
- `memory_revise` — Levi identity: Revise = Contract(¬new) + Expand(new)
- Finds contradicting memories via negation polarity detection
- Marks conflicting memories as superseded, creates `contradicts` edges
- Full audit trail in `belief_revision_log` table

### Epistemic Status (Know vs Believe)
- `validate_memory` enhanced — promotes believed→known (Axiom T: K(p)→p), demotes to suspected/disproven
- New columns: `epistemic_status` (known|believed|suspected|disproven|superseded), `verification_method`

### Defeasible Reasoning (Pollock)
- `add_defeater` / `get_defeaters` — rebutting (attacks conclusion) vs undercutting (attacks inference)
- `recall_memories` now warns about defeated memories
- `belief_revision_history` — full audit trail

### Enhanced Existing Tools
- `save_memory` — auto-detects contradictions (paraconsistent: flags, doesn't crash)
- `confidence_check` — supports CWA/OWA (`world_assumption` parameter), weighs epistemic status

**New DB tables:** defeaters, belief_revision_log.
**Tests:** 305 passing.

---

## Session 5: Coding Workflow Automation (2026-03-27)

### Gap Analysis
Analyzed 507 conversations: 123 existing tools were cognitive/memory/DAB — **none automated the actual coding cycle** (edit → build → test → commit). This was the biggest automation gap.

### New Tools (7)
- `smart_build` — auto-detect project (CMake/npm/Cargo/pip), build, parse errors
- `smart_test` — auto-detect test framework (pytest/ctest/jest/cargo), run tests, parse results
- `parse_build_errors` — 7 parsers: MSVC, GCC/Clang, Python traceback, pytest, CMake, linker, Rust
- `analyze_git_diff` — security scan (secrets, injection, XSS) + quality review (scope, test coverage)
- `generate_commit_msg` — auto-classify commit type from diff (feat/fix/refactor/test/docs)
- `error_diagnosis` — combo: recall_memories + recall_procedure + abductive_explain in one call
- `project_detect` — identify build system, test framework, config files

### Hookify Rules
- `coding-workflow.local.md` — warns if no tests run before session stop
- `security-scan.local.md` — warns if code committed without `analyze_git_diff`

### Critical C++ Bugs Found
Full code review revealed security-critical issues:
1. **Command injection** in DAB subprocess — string concat without escaping
2. **Dangling WebSocket refs** — lambda captures `&ws` by reference in detached threads
3. **Hardcoded user path** — falls back to `"C:/Users/Oleh"`

**Tests:** 335 passing (196 cognitive + 139 dispatch/db/mcp).

---

## Session 6: Metacognition, Spaced Repetition, Counterfactual Reasoning (2026-03-27)

### What Was Researched
Searched 25+ scientific papers from 2025-2026 across 7 domains:

| Domain | Key Paper | Key Finding |
|--------|-----------|-------------|
| Metacognition | SOFAI-LM (IBM AAAI 2026) | Fast LLM + slow LRM coordinated through metacognition; matches LRM accuracy at lower cost |
| Spaced Repetition | Ebbinghaus (1885), SM-2 (1987) | Exponential decay R=e^(-t/S); strength grows with reviews |
| Counterfactual | Abstract Counterfactuals (arXiv 2025) | "What if" reasoning without white-box access; semantic consistency improvement |
| Experience Replay | Language Models Need Sleep (ICLR 2026) | Memory consolidation + dreaming phases; replay reduces catastrophic forgetting |
| Analogical Transfer | Gentner Structure Mapping (Springer 2025) | Structural similarity > surface similarity for solution transfer |
| HTN Planning | ChatHTN (ICML 2025) | Symbolic HTN + LLM hybrid; provably sound plans |
| Self-Improvement | EvolveR (2025), SPELL (2025) | Experience-driven self-evolution; self-play RL for long-context |

### What Was Implemented

**7 new MCP tools**:
1. `spaced_review` — Get memories due for SM-2 review
2. `schedule_review` — Record review quality and update scheduling
3. `metacognitive_route` — Decide System 1 (fast/procedure) vs System 2 (slow/deliberative)
4. `resolve_metacognitive` — Record routing outcome for calibration
5. `counterfactual_reason` — "What if X had been different?" causal analysis
6. `experience_replay` — Sleep-like consolidation with pattern discovery
7. `analogical_transfer` — Cross-domain solution transfer via structure mapping

**Core memory system upgrade**: Ebbinghaus exponential decay replaces step function.
SM-2 parameters (strength, ease_factor, review_interval, next_review) added.
Memories now get stronger each time they're recalled.

**Workflow integration**: `session_start` now includes spaced review + experience replay.
`before_edit` now includes metacognitive routing (fast/slow decision).

**New DB table**: `metacognitive_log` for tracking fast/slow decisions and outcomes.
**4 new columns** on `structured_memory`: strength, ease_factor, review_interval, next_review.

### Test Results
- **34 new tests** added across 5 new test classes
- **369 total tests passing** (230 cognitive + 139 other), 0 failures

### Key Gaps Identified (Not Yet Implemented)
- ASP (Answer Set Programming via clingo)
- Embedding-based memory search (GraphRAG pattern)
- Dung's argumentation framework
- HTN planning (ChatHTN pattern)
- Cross-instance memory sharing
- Entropy-based uncertainty detection

---

## Session 6b: Cognitive Pulse + Usage Analysis (2026-03-27)

### The 99% Miss Rate Discovery
Analyzed 604 JSONL conversation files across all projects for actual MCP tool usage:

| Metric | Value |
|--------|-------|
| Trigger opportunities found | 1,495 |
| Actual wizard tool calls | 15 |
| **Miss rate** | **99.0%** |
| Cognitive tools never called | 35 of 36 |
| Top missed: commit-related | 482 |
| Top missed: build-related | 256 |
| Top missed: test-related | 231 |
| Top missed: error diagnosis | 187 |
| Worst anti-pattern: analysis_engine.py | 399 edits to same file |
| Git commits without review | 179 |

**Root cause**: The trigger table in CLAUDE.md is guidance text, not enforcement. Claude reads it but doesn't consistently follow it. Tools exist, tests pass, but they're never invoked in real work.

### Fix: cognitive_pulse Tool
Created a single always-called entry point replacing 36+ individual trigger rules:
- **Memory scan**: finds relevant memories from past work
- **Compiled procedure lookup**: fast path if known solution exists (ACT-R)
- **Anti-pattern detection**: retry, rewrite, workaround, scope creep
- **Confidence signals**: security-sensitive operations flagged
- **Error detection**: error/crash/traceback keywords trigger error_diagnosis
- **Spaced review**: flags memories due for SM-2 review
- **Action routing**: suggests specific tools for build/test/commit/debug

Made **MANDATORY** in CLAUDE.md — call on every user interaction.

### Proactive Usage Patterns (from analyzing real conversations)
| New Tool | Fixes This Anti-Pattern | Evidence |
|----------|------------------------|----------|
| `spaced_review` | Re-research (knowledge forgotten between sessions) | "Avoid re-research" feedback in 3 projects |
| `metacognitive_route` | Over-analysis of routine tasks | Compiled procedures exist but never used |
| `counterfactual_reason` | Retry same fix | 399 edits to one file, no root cause analysis |
| `experience_replay` | Context rot in long sessions | 20MB+ JSONL sessions = worst outcomes |
| `analogical_transfer` | Cargo cult fixes across projects | DPI scaling applied wrong in 2+ projects |

### Live Testing
- Tested via direct Python invocation: all signals fire correctly
- Tested via MCP protocol round-trip (stdin JSON-RPC): works end-to-end
- Tested via live MCP tools: `run_cognitive_workflow`, `save_memory`, `abductive_explain`, `reflect` all working
- 14 new tests added (383 total, 0 failures)

---

## Session 7: Argumentation, Tool Routing, CISC, Cross-Project Enforcement (2026-03-27)

### What Was Researched
15+ papers from 2025-2026 across argumentation (Dung, ScienceDirect), tool routing (AutoTool,
Self-Healing Router), self-consistency (CISC ACL 2025), context management (JetBrains, Anthropic),
retrieval fusion (SimpleMem, BMX).

### What Was Implemented

**New cognitive tools (v7):**
- `compute_grounded_extension` — Dung's (1995) AF: iterative labelling IN/OUT/UNDEC from
  contradicts edges + active defeaters. Tells which memories are "acceptable" given all attacks.
- `tool_usage_stats` — View tool transition graph and usage patterns (AutoTool pattern).
- Enhanced `multi_hypothesis` with CISC confidence-weighted voting + agreement ratio.
- Enhanced `recall_memories` with TF-IDF reranking (term frequency * inverse doc frequency).
- Enhanced `cognitive_pulse` with tool transition predictions + context staleness detection (15+ exchanges).

**New DB table:** `tool_usage_log` — tracks tool invocations and transitions.

**New DB functions:** `compute_grounded_extension`, `log_tool_usage`, `get_tool_transitions`,
`get_tool_usage_stats`, `tfidf_score_memories`.

**DAB helper tools:** `quick_claude_test` (automated VS Code + Claude + prompt + OCR),
`check_hook_log` (view hook invocations across all projects).

### The Critical Discovery: CLAUDE.md Instructions Have 99% Miss Rate

**Test methodology:**
1. Added wizard MCP server to global `~/.mcp.json` — confirmed working (server log: "140 tools registered")
2. Added cognitive protocol to Serial_to_Google_Doc_topdown CLAUDE.md with "MANDATORY" cognitive_pulse rule
3. Launched Claude Code instance, sent complex C++ porting task
4. **Result: ZERO wizard tool calls despite 140 tools being available**

The MCP server log proves the tools were registered and the server was running. Claude simply
chose not to call them. CLAUDE.md "MANDATORY" and "No exceptions" are guidance text that LLMs
don't consistently follow when focused on complex tasks.

### The Fix: UserPromptSubmit Hook (0% Miss Rate)

Created `src/mcp/cognitive_pulse_hook.py` — a Claude Code hook that **programmatically** runs
cognitive_pulse on every user interaction and injects results as `additionalContext`.

**How it works:**
1. Installed globally in `~/.claude/settings.json` under `hooks.UserPromptSubmit`
2. Hook script receives user prompt JSON on stdin
3. Imports wizard_db directly, runs memory scan + anti-pattern detection + action routing
4. Outputs `{"additionalContext": "<cognitive-pulse-hook>...results...</cognitive-pulse-hook>"}`
5. Claude sees the results as mandatory context — no choice to ignore

**Verified working cross-project:**
| Time | Project | Action Detected |
|------|---------|-----------------|
| 15:45:31 | desktop-automation-bridge | review |
| 15:41:36 | desktop-automation-bridge | test |
| 15:29:01 | Serial_to_Google_Doc_topdown | build |
| 15:28:54 | Serial_to_Google_Doc_topdown | edit |

**Action classification test results (14/14):**
- Build errors → `smart_build` + `error_diagnosis`
- Test requests → `smart_test`
- Commits → `analyze_git_diff` + `generate_commit_msg`
- Debug/crash → `error_diagnosis` + `counterfactual_reason`
- Edit/port → `prepare_context`
- Security review → `confidence_check`
- Retry anti-pattern → ANTI-PATTERN signal
- Rewrite anti-pattern → ANTI-PATTERN signal
- Workaround → ANTI-PATTERN signal
- Security/delete → CAUTION signal + `confidence_check`
- Error/traceback → ERROR signal + `error_diagnosis`
- Slash commands → skipped (by design)
- Short greetings → skipped (by design)

### Cross-Project Scaling
- Wizard MCP server added to global `~/.mcp.json`
- Cognitive protocol snippet added to 6 project CLAUDE.md files
- Hook installed globally — works for ALL projects automatically
- DAB finding: PowerShell terminals in VS Code lack npm PATH — use `bash -c` or full path

### Key Insight
**CLAUDE.md is guidance. Hooks are enforcement.** For any behavior that MUST happen on every
interaction, use a hook, not an instruction. This applies to cognitive_pulse, but the principle
extends to any mandatory tool invocation pattern.

### Visual Preprocessor & Structured Scene Analysis

Built `dab_visual_scan` — replaces the slow screenshot → read image → analyze cycle with
a single structured call. OCR → scene graph with:
- **UI zones** (top/middle/bottom) with grouped text elements
- **Pattern detection**: terminal, Claude, prompts, errors, tasks, bypass
- **Clickable element map**: every word with center coordinates for clicking
- **Diff with previous scan**: new/removed text, pattern changes, zone shifts
- Caches per window handle for change detection between scans

### Visual Verification Hooks (PostToolUse)

Created `visual_verify_hook.py` — auto-scans VS Code windows after:
- Bash commands containing build/test/run keywords (50 missed opportunities found)
- DAB interaction tools: click, type_text, send_keys (11 missed)
- smart_build / smart_test completions
- Any tool output containing error keywords

Detects **tool-vs-visual discrepancies** — e.g., tool reports success but screen shows errors.
Installed globally in `~/.claude/settings.json` under `hooks.PostToolUse`.

Enhanced `cognitive_pulse_hook.py` to auto-scan when prompt mentions visual triggers:
"check", "verify", "look", "instance", "running", "monitor", "progress", "screenshot".
Injects VISUAL CONTEXT section with window title, patterns, and terminal lines.

### DAB Conversation Mining (112 Missed Opportunities)

Analyzed 604+ JSONL conversation files across 3 projects. Key findings:

| Pattern | Missed Count | Fix |
|---------|-------------|-----|
| After Bash: no visual check | 50 | `visual_verify_hook` (PostToolUse) |
| Verification claims without looking | 21 | Enhanced `cognitive_pulse_hook` |
| Instance monitoring without visual | 14 | Auto-scan on "check/running/progress" |
| GUI interactions without confirm | 11 | `visual_verify_hook` (PostToolUse) |
| Error investigation without visual | 10 | Auto-scan on error keywords |

**DAB Interaction Maturity: 4.4/10 → improved with:**

### Smart DAB Tools (Mouse + Keyboard Enhancement)

**`dab_smart_click(hwnd, text)`** — Click elements by text label, not coordinates:
- Scans window via OCR, builds element map, finds matching text, clicks center
- Exact match → contains match → fuzzy fallback
- Returns available elements if target not found (no more blind guessing)

**`dab_element_map(hwnd)`** — Full clickable element map:
- Every visible text element with click coordinates
- Categorized: `ui_controls` (menus, buttons, tabs) vs `interactive` (prompts, checkboxes)
- Compact row-based format: `y≈30: File(101,39) Edit(165,39) View(353,39)`

**`dab_navigate(hwnd, target)`** — Keyboard shortcuts for 20+ VS Code targets:
- terminal, editor, sidebar, problems, output, explorer, search, git, extensions
- command_palette, quick_open, next/prev tab, find, replace, goto_line
- Optional `then_type` to chain typing after navigation

**`dab_window_check(hwnd)`** — Pre-flight window validation + recovery:
- Validates window handle still alive before any interaction
- Optional `recover_title` regex to auto-find replacement if window is gone

**`validate_window()` / `safe_dab()`** — Internal infrastructure:
- `validate_window(hwnd)` — pre-flight check, returns validity + title + rect
- `safe_dab(hwnd, action, ...)` — validates + auto-focuses + optional title-based recovery
- Used by `dab_smart_click` and `dab_navigate` for reliable interactions

### Past Conversation DAB Analysis Results

From 67 DAB calls analyzed in Wizard_Erasmus project:

| Aspect | Before | After |
|--------|--------|-------|
| Element location | 80% hardcoded coords (3/10) | Smart click by text label |
| Visual verification | 35% with screenshot (4/10) | Auto via PostToolUse hook |
| Window validation | No pre-flight checks (2/10) | validate_window + safe_dab |
| Error recovery | No recovery on window loss (2/10) | dab_window_check with recover_title |
| Keyboard navigation | Manual send_keys (5/10) | dab_navigate with 20+ targets |
| Sync mechanism | sleep(1) only (5/10) | focus + validate + timed delays |

---

## Cumulative Stats (All Sessions)

| Metric | Session 1 | Session 3 | Session 5 | Session 6b | Session 7 |
|--------|-----------|-----------|-----------|------------|-----------|
| MCP tools | 91 | 102 | 130 | 138 | **148** |
| Tests passing | 37 | 234 | 335 | 383 | **405** |
| DB tables | 5 | 9 | 11 | 13 | **14** |
| Cognitive workflows | 0 | 4 | 9 | 9 | **9** |
| Research papers cited | 8 | 30+ | 30+ | 55+ | **70+** |
| Hooks installed | 0 | 0 | 0 | 0 | **2** |

## Key Files (Current)

| File | Size | Purpose |
|------|------|---------|
| `CLAUDE.md` | ~450 lines | Cognitive protocols, trigger tables, mandatory pulse rule |
| `src/mcp/wizard_mcp_server.py` | ~5800 lines | MCP server with 148 tools |
| `src/mcp/wizard_db.py` | ~2200 lines | SQLite DAL with 14 tables |
| `src/mcp/test_cognitive_tools.py` | ~3700 lines | 266 cognitive tool tests |
| `src/mcp/cognitive_pulse_hook.py` | ~280 lines | **Enforced** cognitive pulse + visual context (UserPromptSubmit) |
| `src/mcp/visual_verify_hook.py` | ~220 lines | **Auto** visual verification after tools (PostToolUse) |
| `research/cognitive_v7_research.md` | | Argumentation, tool routing, CISC, context mgmt research |
| `research/cognitive_v6_research.md` | | Metacognition + spaced repetition + counterfactual research |
| `research/cognitive_architecture_research.md` | 650 lines | Jaynes + LLM reasoning + memory research |
| `research/logic_and_reasoning_research.md` | 547 lines | Logic, AGM, Peirce, Pollock research |
| `prompts/continue_cognitive_enhancement.md` | | Continuation prompt (all sessions) |
| `prompts/cognitive_protocol_snippet.md` | | Reusable CLAUDE.md snippet for any project |

## Session Info
- Branch: `claude-code-orchestrator`
- Date: 2026-03-26/27
- Model: Claude Opus 4.6 (1M context)
- Commits this session: 10 (v7 research → hooks → visual preprocessor → DAB overhaul)
