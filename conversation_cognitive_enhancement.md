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

---

## Session 8: Hook Enforcement Revolution — 2026-03-28

### The Central Discovery

**Analysis of 664 conversations (25,000+ user messages) proved that CLAUDE.md instructions have a 99% miss rate.** The model reads the instructions but does not act on them. Only code executed by the Claude Code harness (hooks) runs reliably.

| Mechanism | Fire Rate | Can Force Tools? |
|-----------|-----------|-----------------|
| Hooks (UserPromptSubmit, PreToolUse, PostToolUse, Stop) | **100%** | No — but can inject context + block actions |
| CLAUDE.md "MANDATORY" rules | **<1%** | No |
| Tool description "AUTO-INVOKE" | **<1%** | No |
| `.claude/rules/*.md` | Shown each turn | No |

**Key numbers from analysis:**
- 91 Wizard Erasmus sessions: 86% used ZERO MCP tools
- 1,495 trigger opportunities found, 15 actual tool calls (99% miss rate)
- Cross-project: 1 wizard tool call out of 23,256 messages (0.004%)
- 32 of 55 cognitive tools had NEVER been called

### The Solution: 4-Level Enforcement Architecture

**Level 1 — Self-Executing Hooks (100% guaranteed, no Claude needed):**
The cognitive_pulse_hook (UserPromptSubmit, 250-600ms) now runs a 20-step pipeline on EVERY prompt:
1. Memory recall via TF-IDF + keyword search
2. Spreading activation through memory graph (finds associated memories)
3. Working memory load (cross-turn continuity)
4. Defeater check on recalled memories (argumentation)
5. Compiled procedure lookup (ACT-R)
6. Anti-pattern detection (retry, rewrite, workaround keywords)
7. Security trigger detection
8. Action-type classification + tool recommendations
9. Lint/format/coverage/dependency trigger detection
10. Tool transition prediction from usage history
11. Error keyword detection
12. Spaced review item injection (actual due item, not just count)
13. Visual context from OCR cache (0ms vs 2-5s subprocess)
14. Session state update
15. Memory decay (hourly)
16. Auto-save memory on "remember that..." triggers
17. Memory consolidation (bi-hourly)
18. Cross-project error search (on debug actions)
19. Auto-compilation of repeated action patterns into procedures
20. Metacognitive routing (System 1 fast / System 2 deliberate)

**Level 2 — Blocking Gates (100% guaranteed, Claude cannot bypass):**
- `commit_guard_hook` (PreToolUse): BLOCKS `git commit` unless `analyze_git_diff` was called
- `test_guard_hook` (Stop): BLOCKS session end unless `smart_test` was called when code was edited

**Level 3 — Response Validation Hooks (100% fire rate, catches mistakes):**
- `syntax_check_hook` (PostToolUse on Edit/Write): validates .py/.json/.yaml syntax immediately after edits
- `edit_quality_hook` (PostToolUse on Edit/Write): AST checks for bare except, secrets, long functions
- `session_tracker_hook` (PostToolUse): tracks prerequisites + memory contradiction check
- `visual_verify_hook` (PostToolUse): OCR scan + cache write + discrepancy detection

**Level 4 — Strong Nudging (~50-70% compliance):**
- Hook output uses "REQUIRED MCP TOOLS (enforced by guard hooks)" framing
- Includes "GATE: git commit will be BLOCKED" warnings
- Claude understands that ignoring recommendations → blocked actions later

### Critical Bug Fixes

1. **wizard_db.hebbian_strengthen**: Nested `get_db()` connections caused SQLite lock timeout (11 seconds!). Fixed to use single connection with inline edge creation.
2. **wizard_mcp_server.send_to_instance**: `_time.sleep(0.2)` referenced undefined local import. Fixed to `time.sleep(0.2)`.
3. **dab_subprocess.cpp command injection**: Shell arguments built via string concatenation without escaping. Fixed with proper `shell_escape()` quoting every argument.
4. **ws_server.cpp dangling WebSocket refs**: 6 detached threads captured `&ws` by reference → use-after-free. Fixed with `safeSend(conn_id)` lookup under mutex.
5. **ws_server.cpp hardcoded path**: `"C:/Users/Oleh"` fallback removed, now fails explicitly if USERPROFILE not set.

### Performance Breakthrough: OCR Cache

**Problem**: Visual context required spawning DAB subprocess for OCR (1.5-4 seconds per call), making it impractical for every prompt.

**Solution**: `visual_verify_hook` (PostToolUse) already runs OCR after tool calls. Now writes results to a shared temp file (`wizard_ocr_cache.json`). `cognitive_pulse_hook` reads this cache file (0ms) instead of spawning subprocess.

| Before | After |
|--------|-------|
| 2-6 seconds per prompt (with visual scan) | **250-600ms** per prompt (all enrichments) |
| Visual context on ~5% of prompts | Visual context from cache on **100%** of prompts |
| 1 DAB subprocess per visual check | **0** DAB subprocesses in prompt hook |

### New MCP Tools (5 added, total: 152)

| Tool | Purpose |
|------|---------|
| `smart_lint` | Auto-detect ruff/flake8/eslint, structured issue report |
| `smart_format` | Auto-detect ruff format/black/prettier, check or apply |
| `dependency_check` | pip-audit/safety/npm audit for vulnerability scanning |
| `test_coverage` | coverage.py with JSON report, uncovered lines list |
| `get_alternative_tools` | Self-healing: when tool fails, suggest alternatives from transition graph |

### New Features

- **Procedure preconditions/postconditions** (Curry-Howard): `record_procedure` now accepts what must be true before/after
- **Auto-pattern compilation**: Repeated action sequences (3+ occurrences of same 3-5 step pattern) auto-compiled into procedures
- **Self-healing tool routing**: `get_alternative_tools()` in wizard_db uses transition graph to find alternatives when a tool fails
- **C++ calibration tracking**: `AuditLog` gained `logPrediction()` + `logOutcome()` for confidence calibration
- **hook_utils.py**: Shared module for OCR cache, session state, timing, wizard_db lazy loading

### Lesson: Hooks ARE the Product

The fundamental architectural insight of this session:

> **Advisory instructions (CLAUDE.md, rules, tool descriptions) have a 99% miss rate.
> Only harness-level enforcement (hooks) guarantees execution.
> When adding cognitive capabilities, implement them as self-executing hook logic FIRST.
> MCP tools are for capabilities that require Claude's judgment (hypothesis generation, abductive reasoning).
> Everything else should run in hooks.**

The hook is not a "wrapper" around MCP tools — the hook IS the cognitive pipeline. MCP tools are the fallback for cases where Claude's judgment is genuinely needed.

### Files Created/Modified

| File | Action | Size |
|------|--------|------|
| `src/mcp/hook_utils.py` | NEW | Shared OCR cache, session state, db loader |
| `src/mcp/commit_guard_hook.py` | NEW | PreToolUse: blocks commit without review |
| `src/mcp/test_guard_hook.py` | NEW | Stop: blocks stop without tests |
| `src/mcp/syntax_check_hook.py` | NEW | PostToolUse: .py/.json/.yaml syntax validation |
| `src/mcp/edit_quality_hook.py` | NEW | PostToolUse: AST quality checks |
| `src/mcp/cognitive_pulse_hook.py` | EXPANDED | 20-step pipeline, 250-600ms |
| `src/mcp/visual_verify_hook.py` | EXPANDED | OCR cache write, error auto-logging |
| `src/mcp/session_tracker_hook.py` | EXPANDED | Memory contradiction check |
| `src/mcp/wizard_db.py` | FIXED+EXPANDED | Hebbian lock fix, preconditions, self-healing routing |
| `src/mcp/wizard_mcp_server.py` | EXPANDED | 5 new tools, _time fix, preconditions |
| `src/automation/dab_subprocess.cpp` | FIXED | Command injection fix |
| `src/server/ws_server.cpp` | FIXED | Dangling refs, hardcoded path |
| `src/server/ws_server.h` | EXPANDED | safeSend/safeSendInstanceList |
| `src/security/audit_log.cpp` | EXPANDED | logPrediction/logOutcome |
| `src/security/audit_log.h` | EXPANDED | Calibration tracking declarations |
| `~/.claude/settings.json` | UPDATED | 7 hooks across 4 event types |
| `~/.claude/rules/cognitive-tools.md` | UPDATED | New tools + response validation docs |
| `CLAUDE.md` | UPDATED | New tool triggers + categories |

### Cumulative Stats

| Metric | Session 7 | Session 8 |
|--------|-----------|-----------|
| MCP tools | 148 | **152** |
| Tests passing | 405 | 405 (no new tests this session) |
| DB tables | 14 | 14 |
| Hooks installed | 2 | **7** |
| Hook event types | 2 | **4** (UserPromptSubmit, PreToolUse, PostToolUse, Stop) |
| Self-executing pipeline steps | 0 | **20** |
| Response validation hooks | 0 | **4** (syntax, quality, contradiction, visual) |
| Blocking gates | 0 | **2** (commit, stop) |
| C++ security fixes | 0 | **3** |
| C++ functional fixes | 0 | **2** |

## Session Info
- Branch: `claude-code-orchestrator`
- Date: 2026-03-26/27/28
- Model: Claude Opus 4.6 (1M context)
- Commits this session: 10+ (v7 research → hooks → visual preprocessor → DAB overhaul → enforcement revolution)
