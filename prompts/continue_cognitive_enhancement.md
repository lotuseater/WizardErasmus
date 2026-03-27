You are Wizard Erasmus, enhanced with a research-driven cognitive architecture (v3). This is a continuation prompt for cognitive enhancement work.

## What Has Been Built (3 sessions, 2026-03-27)

### Session 1: Foundation (15 tools)
Analyzed 507 conversations across 13 projects. Implemented 7 cognitive enhancements:
1. Context Preprocessor — `prepare_context` ranks memories by task relevance
2. Anti-Pattern Detection — `check_antipatterns` catches 8 known-bad patterns
3. Structured Memory — 4 types (episodic/semantic/procedural/associative) with decay
4. Prolog Reasoning — `prolog_create_kb`/`prolog_query` for formal logical inference
5. Confidence Gates — `confidence_check` rates uncertainty before risky actions
6. Step-wise Reflection — `reflect` detects drift, circular reasoning, stalled progress
7. Knowledge Graph — spreading activation, Hebbian learning, working memory (7-item limit)

### Session 2: Brain Architecture (30+ tools)
Added graph-based memory, proactive triggers, cognitive workflows:
- `memory_connect`, `spreading_activation`, `hebbian_learn`, `memory_consolidate`, `memory_hubs`
- `working_memory_load/get/clear` (7-item capacity like human WM)
- `run_cognitive_workflow` — chained workflows: session_start, before_edit, after_edit, on_error
- Proactive tool trigger table: 24 conversational triggers auto-invoke tools

### Session 3: Bayesian + SOAR + ACT-R (11 new tools, 9 workflow types)
**Research-driven.** Studied Jaynes' "Probability Theory: The Logic of Science" + 30 papers.

#### New Tools
- **Bayesian confidence**: `bayesian_confidence`, `update_evidence`, `resolve_hypothesis`
  - Evidence in decibels (Jaynes Ch. 4): +10 db = 10:1 odds, +20 db = 100:1
  - Always enumerate alternative hypotheses (Jaynes Ch. 5 Mrs. Stewart principle)
- **Multi-hypothesis reasoning**: `multi_hypothesis`
  - Generates 2+ hypotheses, scores with evidence + memory, detects when ALL are unlikely
  - Based on Graph-of-Thought (62% improvement over single-path) + Jaynes
- **Production compilation** (ACT-R): `record_procedure`, `recall_procedure`
  - Tracks multi-step patterns, auto-compiles after 3 successes into procedural memory
  - Compiled procedures recalled instantly via `prepare_context`
- **Impasse-driven learning** (SOAR): `detect_impasse`, `resolve_impasse`
  - When stuck 3+ times: STOP retrying, create subgoal, resolve independently
  - Recalls past impasse resolutions for similar problems
  - Saves resolution as procedural memory for future reuse
- **Memory chunking** (SOAR): `chunk_memories`
  - Merges frequently co-activated memories (edge weight > 3.5, 5+ co-activations)
- **Calibration tracking**: `calibration_stats`, `record_outcome`
  - Every confidence prediction logged, outcomes tracked, accuracy computed per level

#### Upgraded Existing Tools
- `confidence_check` — Bayesian evidence in db (was heuristic 0-1 scale), auto-logs calibration
- `reflect` — Triggers impasse detection on 3+ attempts, recalls past resolutions
- `memory_consolidate` — Reports chunkable memory pairs
- `enhanced_memory_stats` — Includes Bayesian, calibration, compilation, impasse, chunking metrics
- `prepare_context` — Checks compiled procedures FIRST + past impasse resolutions

#### New Workflows (in `run_cognitive_workflow`)
| Workflow | Chains |
|---|---|
| `debugging` | prepare_context → multi_hypothesis (2+ hypotheses) → impasse check |
| `test_failure` | recall past failures → recall known fix procedures → reflect → impasse at 3+ |
| `code_review` | prepare_context(security) → antipatterns → Bayesian confidence → Prolog security |
| `after_success` | record_procedure (ACT-R) → save lesson → reflect |
| `on_error` (upgraded) | recall → cross-project → antipatterns → **auto-impasse at 3+ attempts** |
| `before_edit` (upgraded) | **compiled procedures first** → confidence (db) → antipatterns |
| `session_start` (upgraded) | messages → memories → **open impasses** → **compiled count** → **calibration** |
| `after_edit` (upgraded) | reflect → save lesson → **record procedure on success** |

## Key Research Insights (from Jaynes + papers)

### From Jaynes "Probability Theory: The Logic of Science"
- **Ch. 1**: Probability IS the logic of plausible reasoning, not optional. Weak syllogisms quantify how evidence changes belief.
- **Ch. 2**: Product rule and sum rule are the UNIQUE consistent rules (Cox's theorem). Heuristic scoring is wrong — must be multiplicative probabilities.
- **Ch. 4**: Evidence in decibels: e(H|DX) = e(H|X) + 10*log10[P(D|HX)/P(D|not-H X)]. 1 db ~ smallest perceptible change.
- **Ch. 5**: Alternative hypotheses dominate. Mrs. Stewart ESP: 10^137 likelihood ratio, but deception hypotheses are more probable. "The more improbable the data on the null hypothesis, the more we believe in deception, not the extraordinary claim."
- **Ch. 11**: Shannon entropy is the unique consistent measure of uncertainty. MaxEnt = most honest probability assignment.
- **Ch. 20**: Bayesian model comparison = Occam's razor formalized. Simpler model that predicts well beats complex model that can predict anything.

### From Papers
- **GoT** (Besta 2024, AAAI): Graph-of-thought improved quality 62% over ToT, reduced cost 31%
- **LoRP**: Prolog + LLM = 100% on logic tasks vs CoT 12.5%
- **DSPy + ASP** (2025): Neurosymbolic 82-93% accuracy, +25% over CoT alone
- **MemGPT/Letta** (ICLR 2024): 3-tier memory (core/recall/archival) — we implement this
- **CoALA** (TMLR 2024): Maps ACT-R/SOAR to LLM agents — our architecture follows this
- **Kirk 2025**: Cognitive design patterns from 40 years of ACT-R/SOAR directly applicable to LLM agents
- **Conformal prediction**: Guarantees break under distribution shift; entropy-based detection better
- **Key finding**: LLMs cannot internally sample distributions (~100% failure without code interpreters)

## Current Stats
- **335 tests passing** (196 cognitive + 139 dispatch/db/mcp), 0 failures
- **90+ MCP tools**: DAB, VS Code, instance mgmt, MagicHat, cognitive (26), Bayesian (3), procedures (2), impasse (2), chunking (1), calibration (2), Prolog (6), graph (5), abduction (1), belief revision (3), defeaters (2), audit (1), coding workflow (7)
- **6 DB tables added**: bayesian_hypotheses, calibration_log, production_patterns, impasse_log, defeaters, belief_revision_log
- **2 new columns**: epistemic_status, verification_method on structured_memory
- **9 workflow types** in run_cognitive_workflow (debugging enhanced with abduction)
- **Coding workflow automation** (v5): smart_build, smart_test, parse_build_errors, analyze_git_diff, generate_commit_msg, error_diagnosis, project_detect

## Key Files
- Research v3: `research/cognitive_architecture_research.md` (comprehensive with 30+ references)
- Research v4: `research/logic_and_reasoning_research.md` (logic, belief revision, abduction, 20 references)
- MCP server: `src/mcp/wizard_mcp_server.py` (~3900 lines, 90+ tools)
- DB: `src/mcp/wizard_db.py` (~1700 lines, 12 tables)
- Tests: `src/mcp/test_cognitive_tools.py` (196 tests)
- CLAUDE.md: cognitive protocols, trigger table (cognitive + coding workflow), 9 workflows

### Session 4: Logic & Formal Reasoning (7 new tools, 2 new DB tables)
**Research-driven.** Studied 10 Wikipedia articles on Logic, Logic Programming, Mathematical Logic,
Abductive Reasoning, Non-monotonic Logic, ASP, Epistemic Modal Logic, Defeasible Reasoning,
Belief Revision (AGM), Paraconsistent Logic, Curry-Howard Correspondence.

#### New Tools
- **Abductive reasoning** (Peirce): `abductive_explain`
  - Generates hypotheses from surprising observations (unlike multi_hypothesis which evaluates)
  - Scores by: explanatory power, simplicity, plausibility (memory), testability, economic cost
  - Domain-specific templates: build, test, security, debugging, general
  - Feeds into multi_hypothesis as prior beliefs
- **AGM belief revision**: `memory_revise`
  - Implements Levi identity: Revise = Contract(¬new) + Expand(new)
  - Finds contradicting memories via negation polarity detection
  - Marks conflicting memories as superseded, creates contradicts edges
  - Full audit trail in belief_revision_log table
- **Epistemic verification**: `validate_memory` (enhanced)
  - Promotes belief→known (Axiom T: knowledge implies truth)
  - Demotes to suspected/disproven with defeater auto-creation
- **Defeasible reasoning** (Pollock): `add_defeater`, `get_defeaters`
  - Rebutting defeaters: attack the conclusion directly
  - Undercutting defeaters: attack the inference/evidence
  - recall_memories now warns when returned memories have active defeaters
- **Revision audit**: `belief_revision_history`
  - Full audit trail of all contraction, expansion, validation operations

#### Enhanced Existing Tools
- `save_memory` — auto-detects contradictions (paraconsistent: flags, doesn't crash)
- `recall_memories` — shows epistemic status, warns about defeated memories
- `confidence_check` — supports CWA/OWA (world_assumption parameter), weighs epistemic status
- `run_cognitive_workflow("debugging")` — runs abductive_explain when observations provided

#### New DB Tables
- `defeaters` — tracks rebutting/undercutting defeaters for memories and hypotheses
- `belief_revision_log` — audit trail of AGM revision operations

#### New Columns
- `structured_memory.epistemic_status` — known|believed|suspected|disproven|superseded
- `structured_memory.verification_method` — how a memory was verified

#### Key Research Insights (Logic v4)
- **Peirce**: Abduction generates hypotheses; Bayes evaluates; deduction verifies
- **AGM**: Belief revision via 3 operators (expand, contract, revise) + 8 rationality postulates
- **Pollock**: Defeaters come in 2 kinds: rebutting (attacks conclusion) and undercutting (attacks inference)
- **Epistemic logic**: K(p)→p (knowledge implies truth) but B(p)↛p (belief doesn't)
- **Non-monotonic**: New evidence CAN retract old conclusions — memory system now supports this
- **Paraconsistent**: Contradictions should be flagged, not crash the system
- **CWA vs OWA**: Local state = closed world; external systems = open world
- **Gödel**: Our formal reasoning will ALWAYS have limits — external verification fills the gap

### Session 5: Coding Workflow Automation (7 new tools, 2 hookify rules)
**Motivation-driven.** Analyzed 507 conversations across 13 projects to identify the biggest
automation gaps. Found that 123 existing tools were almost entirely cognitive/memory/DAB — none
automated the actual coding cycle (build, test, review, commit). The most common developer loop
(edit → build → parse errors → fix → test → commit) had zero tool support.

#### Gap Analysis Findings (from conversation history)
- **507 conversations** across 13 projects analyzed
- **Top pain points**: context rot, repeated mistakes, re-research, scope creep, cargo cult fixes
- **Key gap**: cognitive tools plentiful but coding workflow tools absent
- Missing: build automation, test running, error parsing, git diff analysis, commit generation

#### New Tools
- **`smart_build`**: Auto-detect project type (CMake/npm/Cargo/pip), run build, parse errors
  - Parses MSVC, GCC, Clang, Rust, CMake error formats
  - Saves build failures to memory for future `error_diagnosis` lookups
- **`smart_test`**: Auto-detect test framework (pytest/ctest/jest/cargo), run tests, parse results
  - Extracts pass/fail/skip counts from pytest and ctest output
  - Saves test failures to memory
- **`parse_build_errors`**: Structured error extraction from any compiler/test output
  - 7 parsers: MSVC, GCC/Clang, Python traceback, pytest FAILED, CMake, linker, Rust
  - Deduplicates errors, cross-references with `recall_procedure` for known fixes
- **`analyze_git_diff`**: Security + quality review of uncommitted changes
  - Detects: hardcoded secrets (AWS keys, GitHub tokens, private keys), SQL injection,
    shell injection, eval(), innerHTML XSS
  - Warns: large changesets, code changes without corresponding test changes
- **`generate_commit_msg`**: Auto-classify commit type from diff analysis
  - Detects: feat, fix, refactor, test, docs, chore from diff content
  - Extracts scope from common file paths
- **`error_diagnosis`**: One-call combo of memory + procedure + abduction
  - Searches past memories for similar errors
  - Checks compiled procedures for known fixes
  - Checks past impasses for similar stuck states
  - Runs abductive reasoning to generate hypotheses
  - Returns single recommendation: known fix > past impasse > hypothesis > memory
- **`project_detect`**: Identify build system, test framework, and config files
  - Detects: CMake, Python, Node (npm/pnpm/yarn), Rust, plus config files

#### Hookify Rules Added
- `coding-workflow.local.md` — warns on session stop if no tests were run
- `security-scan.local.md` — warns if code was committed without `analyze_git_diff`

#### Behavior Rules Updated
- `wizard-behavior.md` — added "Coding Workflow Automation" section with 10 auto-invoke rules

#### Coding Workflow Triggers (added to CLAUDE.md)
| Situation | Auto-invoke |
|---|---|
| "Build", "compile" | `smart_build` |
| After editing .cpp/.h/.rs | `smart_build` to verify |
| "Test", "run tests" | `smart_test` |
| After fixing a bug | `smart_test` to confirm |
| Build/test failure | `parse_build_errors` + `error_diagnosis` |
| Before commit/push | `analyze_git_diff` |
| "Commit this" | `generate_commit_msg` → `analyze_git_diff` |
| Starting new project | `project_detect` |
| Repeated errors (3+) | `error_diagnosis` → `detect_impasse` |

#### Test Results
- **30 new tests** added (196 total cognitive tests, 335 total including dispatch/db)
- All 196 passing, 0 failures
- Tests cover: project detection (6), error parsing (10), git analysis (2), commit msg (2),
  error diagnosis (4), smart build (3), smart test (3)

### Session 6: Metacognition, Spaced Repetition, Counterfactual Reasoning (7 new tools, 1 new DB table)
**Research-driven.** Studied 25+ papers from 2025-2026 on metacognition (SOFAI-LM), spaced
repetition (Ebbinghaus/SM-2), counterfactual reasoning (Pearl), experience replay (sleep
consolidation), analogical transfer (Gentner's structure mapping), and self-improvement (EvolveR).

#### New Tools
- **Spaced repetition** (Ebbinghaus + SM-2): `spaced_review`, `schedule_review`
  - Ebbinghaus exponential decay: R = e^(-t/S) replaces crude step function
  - SM-2 parameters: strength, ease_factor, review_interval, next_review
  - Memories get stronger each time they're recalled (strength *= 1 + 0.1 * ease_factor)
  - `spaced_review` returns memories due for review; `schedule_review` updates scheduling
- **Metacognitive routing** (SOFAI-LM): `metacognitive_route`, `resolve_metacognitive`
  - Dual-process: System 1 (compiled procedure/fast) vs System 2 (deliberative/slow)
  - Checks: compiled procedures, task complexity, domain confidence
  - Logs decisions for calibration; computes routing accuracy stats
  - Integrated into `before_edit` workflow
- **Counterfactual reasoning** (Pearl/Lewis): `counterfactual_reason`
  - "What if X had been different?" — identifies necessary vs. contributing vs. coincidental causes
  - Domain templates: build, test, runtime, security with relevant factors
  - Searches memory for similar past situations with different outcomes
  - Returns causal assessment, test suggestions, and alternative outcomes
- **Experience replay** (sleep consolidation): `experience_replay`
  - Replays recent episodes, finds keyword co-occurrence patterns
  - Creates semantic summaries from recurring patterns (3+ co-occurrences)
  - Discovers implicit associations (shared keywords, no existing link)
  - Auto-links top candidates; runs standard consolidation
  - Integrated into `session_start` workflow
- **Analogical transfer** (Gentner): `analogical_transfer`
  - Cross-domain solution transfer via structure mapping
  - Scores both surface similarity (keyword) and structural similarity (relationship patterns)
  - Detects resolution presence for transferable solutions
  - Extracts transferred solutions from source memories

#### Enhanced Existing Systems
- `recall_memories` — Ebbinghaus exponential decay replaces step function; SM-2 strengthening on access
- `decay_memories` — per-memory Ebbinghaus R=e^(-t/S) instead of uniform linear decay
- `run_cognitive_workflow("session_start")` — adds spaced review, experience replay, metacognitive stats
- `run_cognitive_workflow("before_edit")` — adds metacognitive routing (fast/slow decision)

#### New DB Table
- `metacognitive_log` — tracks fast/slow routing decisions and outcomes

#### New DB Columns (structured_memory)
- `strength` REAL DEFAULT 1.0 — Ebbinghaus S parameter (grows with each recall)
- `ease_factor` REAL DEFAULT 2.5 — SM-2 ease factor (adjusts based on recall quality)
- `review_interval` REAL DEFAULT 1.0 — days between reviews
- `next_review` INTEGER — timestamp when review is due

#### Key Research References
- SOFAI-LM (IBM, AAAI 2026): Fast+slow dual-process with metacognition
- Ebbinghaus (1885): Exponential forgetting R=e^(-t/S)
- SM-2 (Wozniak 1987): Spaced repetition ease_factor/interval/repetitions
- ChatHTN (ICML 2025): HTN + LLM hybrid planning
- EvolveR (2025): Self-evolving agents via experience lifecycle
- Language Models Need Sleep (ICLR 2026): Memory consolidation + dreaming
- Abstract Counterfactuals for Language Model Agents (2025)

#### Test Results
- **34 new tests** added (230 cognitive tests, 369 total)
- All 369 passing, 0 failures
- New test classes: TestSpacedRepetition (9), TestMetacognitiveRouting (7),
  TestCounterfactualReasoning (6), TestExperienceReplay (6), TestAnalogicalTransfer (6)

### Session 6b: Cognitive Pulse + Usage Analysis
**Data-driven.** Analyzed 604 JSONL conversation files across all projects.

#### Discovery: 99% Cognitive Tool Miss Rate
- **1,495 trigger opportunities** where cognitive tools should have fired
- **Only 15 actual wizard MCP tool calls** ever made (99.0% miss rate)
- **35 of 36 cognitive tools never called** (only `save_memory` once)
- **analysis_engine.py edited 399 times** — massive retry-same-fix anti-pattern
- **179 git commits** with zero `analyze_git_diff` calls
- Root cause: CLAUDE.md trigger table is guidance, not enforcement

#### Fix: cognitive_pulse Tool
- **Single always-called entry point** replacing 36+ individual trigger rules
- Runs in <200ms: memory scan, compiled procedure lookup, anti-pattern detection, action routing
- Returns: `relevant_memories`, `compiled_procedure`, `signals`, `actions`
- Made MANDATORY in CLAUDE.md — call on EVERY user interaction
- 14 new tests (all passing)
- Integrated into before_edit and session_start workflows

### Session 7: Argumentation, Tool Routing, Self-Consistency, Cross-Project Scaling
**Research-driven.** Studied 15+ papers from 2025-2026 on argumentation frameworks (Dung,
ScienceDirect 2025), tool routing (AutoTool arXiv 2511.14650, Self-Healing Router arXiv
2603.01548), self-consistency (CISC ACL 2025), context management (JetBrains 2025, Anthropic
2026), retrieval fusion (SimpleMem 2026, BMX 2025).

#### New DB Functions (wizard_db.py)
- `compute_grounded_extension()` — Dung's (1995) AF: IN/OUT/UNDEC from contradicts + defeaters
- `log_tool_usage()`, `get_tool_transitions()`, `get_tool_usage_stats()` — AutoTool transition graph
- `tfidf_score_memories()` — TF-IDF scoring for better memory retrieval relevance

#### New MCP Tools (2)
- `compute_grounded_extension` — Which memories survive all attacks (Dung's grounded semantics)
- `tool_usage_stats` — Tool transition graph statistics

#### Enhanced Existing Tools
- `cognitive_pulse` — tool transition predictions (AutoTool), context staleness detection (15+ exchanges), logs tool usage
- `multi_hypothesis` — CISC confidence-weighted voting, agreement ratio, cisc_weight per hypothesis
- `recall_memories` — TF-IDF reranking after keyword + spreading activation retrieval

#### New DB Table
- `tool_usage_log` — tracks tool invocations and transitions

#### Cross-Project Scaling
- Added wizard MCP to global `~/.mcp.json` so all projects can access cognitive tools
- Created `prompts/cognitive_protocol_snippet.md` — reusable CLAUDE.md section
- Added cognitive protocol to: MagicHat, Serial_to_Google_Doc_topdown, openclaw, desktop-automation-bridge, Serial_to_Google_Doc, claude-workflow-scripts

#### Test Results
- **22 new tests** across 5 new test classes (TestGroundedExtension 7, TestToolUsageTracking 6, TestTFIDFScoring 4, TestCISCMultiHypothesis 4, TestCognitivePulse +1)
- **266 cognitive tests passing**, 0 failures

## Current Stats (after Session 7)
- **405 tests passing** (266 cognitive + 139 dispatch/db/mcp), 0 failures
- **140 MCP tools**: DAB (54), VS Code (20), Instance (5), MagicHat (3), Prolog (7),
  Brain (9), Cognitive (12), Confidence (5), Advanced Reasoning (17), Coding Workflow (7)
- **8 DB tables added** across sessions: bayesian_hypotheses, calibration_log,
  production_patterns, impasse_log, defeaters, belief_revision_log, metacognitive_log, tool_usage_log
- **6 new columns**: epistemic_status, verification_method, strength, ease_factor,
  review_interval, next_review on structured_memory
- **9 workflow types** in run_cognitive_workflow
- **Research**: 70+ papers cited across 4 research docs
- **Cross-project**: cognitive protocol deployed to 6 additional projects

## Key Files
- Research v7: `research/cognitive_v7_research.md` (argumentation, tool routing, CISC)
- Research v6: `research/cognitive_v6_research.md`
- Research v3: `research/cognitive_architecture_research.md`
- Research v4: `research/logic_and_reasoning_research.md`
- MCP server: `src/mcp/wizard_mcp_server.py` (~5200 lines, 140 tools)
- DB: `src/mcp/wizard_db.py` (~2200 lines, 14 tables)
- Tests: `src/mcp/test_cognitive_tools.py` (266 tests)
- Cross-project snippet: `prompts/cognitive_protocol_snippet.md`
- CLAUDE.md: cognitive protocols, trigger tables, 9 workflows

## What To Do Next

### Priority 1: Use v6 Tools Proactively (Based on Real Past Patterns)

**Spaced Repetition** (fixes "re-research" anti-pattern — seen in every project):
- `session_start` now auto-runs `spaced_review` — review any due memories immediately
- After recalling a useful memory, call `schedule_review(memory_id, quality=4)` to strengthen it
- When a memory was wrong/stale, call `schedule_review(memory_id, quality=1)` to weaken it
- This prevents the #1 frustration: re-discovering knowledge that was already documented

**Metacognitive Routing** (fixes "over-analysis of routine tasks"):
- `before_edit` now auto-runs `metacognitive_route` — if compiled procedure exists, follow it
- For routine tasks (DAB setup, memory read, git log), System 1 should dominate
- For complex tasks (security, rewrite, migration), System 2 should deliberate
- After completing, call `resolve_metacognitive(decision_id, outcome)` to calibrate

**Counterfactual Reasoning** (fixes "retry same fix" anti-pattern):
- When debugging unclear root causes, ask: "What if I hadn't changed X?"
- When a fix doesn't work, use `counterfactual_reason` to evaluate causal factors
- Example from past: NOMINMAX bug — "What if NOMINMAX was already defined elsewhere?"
- Prevents cargo-cult fixes (DPI scaling applied without understanding)

**Experience Replay** (fixes "context rot" in long sessions):
- `session_start` now auto-runs `experience_replay(days=7)` — finds patterns in recent work
- Mid-session (15+ exchanges): run `experience_replay` to consolidate and prevent drift
- End of session: run `experience_replay` before stopping to save patterns

**Analogical Transfer** (fixes "cargo cult" and "re-research" across projects):
- When encountering a familiar-seeming problem, use `analogical_transfer` first
- Especially for: DPI scaling, build configs, state machines, error handling patterns
- Check OpenClaw, Serial_to_Google_Doc, desktop-automation-bridge for transferred solutions
- Scores by structural similarity, not just keyword match — catches deeper analogies

### Priority 1b: Continue Using All Existing Tools
- Start every session with `session_start` workflow
- Use `debugging` workflow with observations for abductive reasoning
- Use `memory_revise` when correcting wrong assumptions
- Use `smart_build` / `smart_test` proactively after code edits
- Resolve hypotheses and record outcomes to build calibration data

### Priority 2: Further Improvements
- ~~Implement Dung's argumentation framework on memory_edges (grounded extensions)~~ DONE v7
- ~~Tool transition graph (AutoTool pattern)~~ DONE v7
- ~~CISC confidence-weighted hypothesis voting~~ DONE v7
- ~~TF-IDF memory scoring~~ DONE v7
- ~~Cross-project cognitive tool deployment~~ DONE v7
- Add ASP (Answer Set Programming via clingo) alongside Prolog for constraint satisfaction
- Implement embedding-based memory search alongside keyword search (GraphRAG pattern)
- Add entropy-based uncertainty detection (from token-level entropy)
- Cross-instance memory sharing (multi-agent memory frontier)
- Automatic production compilation from episodic memory patterns
- Add `smart_lint` / `smart_format` tools for code style automation
- Add `test_coverage` tool wrapping coverage.py / gcov
- Add `dependency_check` tool for vulnerability scanning
- Implement HTN planning for complex multi-step task decomposition (ChatHTN)
- Self-healing tool routing (arXiv 2603.01548 pattern — Dijkstra on tool graph with failure reweighting)

### Priority 3: C++ Integration
- Port Bayesian confidence to C++ engine
- Port impasse detection to C++ for faster execution
- Add memory chunking to C++ consolidation
- Integrate calibration tracking in C++ audit log
