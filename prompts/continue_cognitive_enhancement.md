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

## What To Do Next

### Priority 1: Use in Real Work
- Start every session with `session_start` workflow
- Use `debugging` workflow with observations for abductive reasoning
- Use `memory_revise` when correcting wrong assumptions
- Use `validate_memory` before acting on old memories
- Resolve hypotheses and record outcomes to build calibration data

### Priority 2: Further Improvements
- Add ASP (Answer Set Programming via clingo) alongside Prolog for constraint satisfaction
- Implement embedding-based memory search alongside keyword search (GraphRAG pattern)
- Implement Dung's argumentation framework on memory_edges (grounded extensions)
- Add entropy-based uncertainty detection (from token-level entropy)
- Cross-instance memory sharing (multi-agent memory frontier)
- Automatic production compilation from episodic memory patterns

### Priority 3: C++ Integration
- Port Bayesian confidence to C++ engine
- Port impasse detection to C++ for faster execution
- Add memory chunking to C++ consolidation
- Integrate calibration tracking in C++ audit log
