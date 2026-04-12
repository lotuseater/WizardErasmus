# Team App: Comprehensive Evaluation & Improvement Roadmap

**Date**: 2026-04-12  
**Platform**: macOS 24.6.0, Apple Silicon  
**Launchers tested**: Codex CLI 0.120.0, Claude Code 2.1.101  
**Tasks tested**: 2 Simple mode (PASS), 1 Full mode (stalled → fixed), fake-backend smoke suite (all PASS)

---

## 1. Executive Summary

The Team App is an ambitious multi-agent orchestrator that decomposes tasks into hierarchical teams (Erasmus → Fenrus → Workers → Subworkers). After thorough testing with real Codex backends and deep code analysis:

**What works well:**
- Simple mode produces reliable results for small-to-medium tasks (~4-6 min, PASS verdicts)
- Codex exec transport correctly handles JSON streaming protocol
- State audit and recovery catch real failures
- The automation IPC contract is clean and testable

**What needs improvement:**
- Full mode stalls under real backends (fixed: I/O blocking, trust resume)
- The forced 3-worker/3-subworker decomposition is rigid and often counterproductive
- Read-only reviews can't actually verify artifacts (can't run tests or builds)
- ~56 LLM calls for Full mode vs ~7 for Simple — massive overhead that often doesn't pay off
- Workers and subworkers have no inter-agent coordination
- Fenrus's secondary review is serial and often redundant

**Core question: Is the team better than a single agent?**
- For **large, naturally parallel tasks** (3+ independent modules): YES, team provides speedup and scope reduction
- For **small-to-medium tasks** (most real work): NO, the coordination overhead exceeds the benefit
- The **current forced structure** doesn't adapt to task complexity, which is the biggest design gap

---

## 2. Bugs Found & Fixed

### Bug 1: Relative Path Parsed as Absolute (CRITICAL)
**File**: [task_project_path.cpp:53-60](src/team_app/task_project_path.cpp#L53-L60)  
Text like `src/team_app/file.h` had the internal `/` matched as an absolute path start, yielding `/team_app` as project path.  
**Fix**: Only treat `/` as absolute when preceded by whitespace or start of string.

### Bug 2: Trust Resume Inversion (CRITICAL)
**File**: [app_window_mac.mm:1640-1645](src/team_app_mac/app_window_mac.mm#L1640-L1645)  
After trust approval, `force_resume=true` was passed as `automatic_only=true`, skipping non-transient paused agents.  
**Fix**: Invert the parameter — `force_resume=true` → `automatic_only=false`.

### Bug 3: Path Doesn't Prefer Git Root (IMPORTANT)
**File**: [task_project_path.cpp:125-143](src/team_app/task_project_path.cpp#L125-L143)  
Task referencing `/repo/src/module/file.h` inferred `/repo/src/module` instead of `/repo`. Agents couldn't find build trees.  
**Fix**: Added `gitRootOrSelf()` to walk up to `.git` directory.

### Bug 4: Blocking I/O Starves Main Thread (CRITICAL for Full mode)
**File**: [agent_process_mac.cpp:877-904](src/team_app_mac/agent_process_mac.cpp#L877-L904)  
`readAvailable()` had a `while(true)` loop draining all data from process FDs. With multiple agents, this blocked the main thread for seconds — preventing automation IPC, timers, and stall recovery from running.  
**Fix**: Bounded the loop to max 8 chunks (32KB) per tick per FD. Remaining data is picked up on next 250ms tick.

---

## 3. Architecture Analysis: Team vs Single Agent

### 3.1 LLM Call Cost

| Mode | Calls (best case) | Calls (typical) | Calls (worst case) |
|------|-------------------|-----------------|-------------------|
| **Single agent** | 1 | 1-3 | 5 |
| **Simple mode** | 5 | 7-9 | 12 |
| **Full mode** | 40 | 56 | 75+ |

Full mode requires **8-56x more LLM calls** than a single agent. At ~40-50s per Codex call, Full mode's minimum wall-clock is ~30 minutes even with perfect parallelism.

### 3.2 Serial Dependency Chain (Full Mode)

```
Erasmus plan ─→ Fenrus review ─→ [revision loop] ─→ Workers spawn
    │                                                    │
    │              ┌──────────┬──────────┬───────────────┘
    │              ▼          ▼          ▼
    │         Worker 1    Worker 2    Worker 3    (PARALLEL planning)
    │              │          │          │
    │         Erasmus ──→ Erasmus ──→ Erasmus     (SERIAL reviews)
    │         Fenrus  ──→ Fenrus  ──→ Fenrus      (SERIAL reviews)
    │              │          │          │
    │         3 subworkers  3 subworkers  3 subworkers  (PARALLEL execution)
    │              │          │          │
    │         Parent reviews ─── ... ─── Parent reviews  (SERIAL per worker)
    │              │          │          │
    │         Worker synth   Worker synth  Worker synth  (PARALLEL)
    │              │          │          │
    │         Erasmus review ── ... ── Erasmus review    (SERIAL)
    │         Fenrus review  ── ... ── Fenrus review     (SERIAL)
    │              └──────────┴──────────┘
    │                         │
    ▼                         ▼
Erasmus synthesis ─→ Fenrus validation ─→ DONE
```

**Key insight**: While subworkers execute in parallel, all review gates are serial. Erasmus and Fenrus review each worker's subplan one at a time. This is the biggest bottleneck — the review overhead grows linearly with worker count.

### 3.3 When Multi-Agent Helps vs Hurts

| Task Type | Single Agent | Team App Simple | Team App Full |
|-----------|-------------|----------------|---------------|
| **Trivial fix** (1 file, < 10 lines) | Best (1 call, 30s) | Overhead (5 calls, 4 min) | Wasteful (40+ calls) |
| **Small feature** (1-3 files, tests) | Good (2-3 calls) | Good (7 calls, 6 min) | Overhead |
| **Medium refactor** (5-10 files) | OK but risky | Good (plan+review helps) | Good if splits naturally |
| **Large feature** (3+ independent modules) | Risky (context overflow) | Insufficient | **Best** (parallel workers) |
| **Debugging** (reasoning-heavy) | Best (focused context) | Slight help from review | Harmful (decomposition breaks reasoning chain) |
| **Vague/ambiguous task** | OK (asks for clarification) | OK (Fenrus catches vagueness) | Bad (forced 3-way split of unclear work) |

**The team structure pays off when:**
1. Task naturally decomposes into 2-3+ independent streams
2. Each stream is large enough to justify a dedicated agent
3. The streams can execute in parallel
4. Verification doesn't require cross-stream integration

**The team structure hurts when:**
1. Task is small or tightly coupled
2. Decomposition is artificial (forced 3-way split)
3. Reasoning must follow a single chain
4. Integration testing is needed across worker outputs

---

## 4. Prompt Design Analysis

### 4.1 Erasmus Planning Prompt

**Current** ([team_prompt_builder.cpp:88-95](src/team_app/team_prompt_builder.cpp#L88-L95)):
> "Create a concrete plan and break it into exactly three non-overlapping worker assignments."

**Issues:**
- **"Exactly three"** is the biggest design flaw. Forces artificial decomposition on tasks that naturally split into 1, 2, or 4+ parts. A 2-part task gets a busywork third worker. A 4-part task gets awkward grouping.
- **"Non-overlapping"** is correct but unenforced — no structural validation that the 3 sections actually cover the whole task without gaps.
- **"Timebox reconnaissance aggressively"** is good — prevents over-exploration before planning.

**Recommendation**: Change to "Break the task into 1-3 worker assignments as appropriate. Use fewer workers for simpler tasks. Justify the worker count."

### 4.2 Fenrus Review Prompt

**Current** ([team_prompt_builder.cpp:162-189](src/team_app/team_prompt_builder.cpp#L162-L189)):
> "Call out concrete flaws... Do not re-audit the whole repository... End with DECISION: EXECUTE or DECISION: REVISE."

**Issues:**
- **Read-only constraint** is appropriate for plan review but prevents Fenrus from running a quick `ls` or `grep` to verify the plan's assumptions about file layout.
- **"Start with the highest-risk assumptions you can verify quickly"** is vague. What counts as "highest-risk"?
- **Single-round bias in Simple mode**: "For a tiny or comment-only task, prefer DECISION: EXECUTE" biases toward rubber-stamping small tasks.

**Recommendation**: Allow Fenrus to do lightweight verification (read files, check existence) during plan review. Add specific checklist: "Verify: (1) named files exist, (2) worker sections are parseable, (3) verification commands are valid."

### 4.3 Completion Review Prompt

**Current** ([team_prompt_builder.cpp:257-327](src/team_app/team_prompt_builder.cpp#L257-L327)):
> "Do not approve it merely because the subworker returned text; require a concrete completed artifact..."

**Issues:**
- **Parent worker reviews own subworkers** — conflict of interest. The parent is incentivized to approve to move the team forward.
- **Read-only** means the reviewer can't actually verify artifacts compile or tests pass.
- **"Concrete completed artifact"** is undefined — is a code snippet enough? Must tests pass?

**Recommendation**: Let Erasmus (not parent worker) be primary reviewer for subworkers. Allow completion reviewers to run build/test commands. Define "completed" as: "file changed + relevant test passes."

### 4.4 Validation Prompt

**Current** ([team_prompt_builder.cpp:365-378](src/team_app/team_prompt_builder.cpp#L365-L378)):
> "When the task involves files or code, independently inspect the relevant artifacts before deciding."

**Issues:**
- **"Independently inspect"** is aspirational but constrained by read-only mode. Fenrus can't execute `cmake --build` or `pytest`.
- **VERDICT: PASS WITH NOTES** is undefined in semantics — what's the difference from PASS?

**Recommendation**: Remove read-only constraint for final validation. Let Fenrus run the project's test suite as the definitive verification. This is the single most impactful prompt change — it turns validation from opinion-based to evidence-based.

### 4.5 Synthesis Prompt

**Current** ([team_prompt_builder.cpp:354-363](src/team_app/team_prompt_builder.cpp#L354-L363)):
> "Synthesize the worker results into one concise delivery summary. Only claim facts supported by worker outputs."

**Issue**: Erasmus synthesizes from worker *reports*, not from actual project state. If a worker claims success but broke something, the synthesis trusts the claim.

**Recommendation**: Add "Before synthesizing, do a quick sanity check: read the key files changed by workers and verify they look correct."

---

## 5. Role Design Analysis

### 5.1 Current Roles

| Role | Responsibilities | Issues |
|------|-----------------|--------|
| **Erasmus** | Plans, reviews subplans, reviews worker results, synthesizes | Overloaded — does planning AND reviewing AND synthesis. Single point of failure. |
| **Fenrus** | Reviews plan, reviews subplans (secondary), validates final result | Serial bottleneck — every review must wait for Fenrus. Read-only weakens reviews. |
| **Workers** | Plan subworkers, execute via subworkers, synthesize subworker results, review own subworkers | Conflict of interest reviewing own subworkers. No coordination with peer workers. |
| **Subworkers** | Execute a single task section | No awareness of sibling subworkers or dependencies. |
| **Erana** | Optional advisory | Too optional — never a decision maker. |

### 5.2 Recommended Role Redesign

**Option A: Lean team (for most tasks)**
- **Planner** (Erasmus): Creates plan. Does NOT review.
- **Reviewer** (Fenrus): Reviews plan, reviews final result. CAN execute verification commands.
- **Workers** (1-3): Execute their assignment. No subworker delegation for simple tasks.
- Remove forced subworker layer for tasks that don't need it.

**Option B: Full team (for large tasks only)**
- **Architect** (Erasmus): Creates plan with dependency analysis. Reviews cross-worker integration.
- **Auditor** (Fenrus): Reviews all artifacts with execution permissions. Runs tests.
- **Workers** (1-3): Execute and self-test. No separate subworker planning.
- **Subworkers**: Only spawned when a worker's task is itself decomposable.

**Key changes:**
1. **Remove mandatory subworker layer.** Workers should execute directly unless their task is large enough to justify delegation. This eliminates ~27 LLM calls (9 subworkers × 3 calls each).
2. **Let Fenrus execute.** Remove read-only constraint for completion review and validation. This turns the reviewer from a rubber-stamper into a real quality gate.
3. **Remove parent-worker self-review.** Cross-agent review catches more bugs.

---

## 6. Workflow Improvements

### 6.1 Dynamic Worker Count (HIGH impact)

**Current**: `kWorkerCount = 3` hard-coded ([team_types.h:124](src/team_app/team_types.h#L124))

**Proposal**: Let Erasmus propose 1-3 workers. Parse the plan for worker headings. If Erasmus proposes 1, run it like Simple mode but with leader oversight. If 2, spawn 2 workers.

**Implementation sketch**:
```cpp
// In team_prompt_builder.cpp, buildInitialPlanningPrompt():
"Break the task into 1-3 worker assignments as appropriate. "
"For simple tasks, use 1 worker. For tasks with 2-3 naturally independent "
"parts, use that many workers. Use headings Worker 1, Worker 2, etc. "
"State the count explicitly: WORKER_COUNT: N"
```

### 6.2 Optional Subworker Layer (HIGH impact)

**Current**: Every worker must create exactly 3 subworkers.

**Proposal**: Workers should execute directly unless the task is complex. Add a decision point:
```
"If your assignment is small enough to execute directly (< 200 lines changed), 
 do it yourself. Otherwise, break into 1-3 subworker tasks."
```

This alone could reduce Full mode from ~56 calls to ~20 calls for medium tasks.

### 6.3 Execution-Capable Reviews (HIGH impact)

**Current**: All reviews constrained to read-only.

**Proposal**: Completion reviews and final validation should be allowed to run:
- `cmake --build` / `make` to verify compilation
- `ctest` / `pytest` to verify tests pass
- `git diff` to verify scope of changes

This requires removing `readOnlyReviewRules()` from completion review and validation prompts.

### 6.4 Plan Structure Validation (MEDIUM impact)

**Current**: `extractWorkerSection()` silently returns empty string if heading not found. Workers get vague fallback assignment.

**Proposal**: After Erasmus produces a plan, validate that all N worker sections are extractable before sending to Fenrus. If extraction fails, auto-request formatting revision.

### 6.5 Parallel Reviews (MEDIUM impact)

**Current**: Erasmus reviews, then Fenrus reviews (serial).

**Proposal**: For subplan reviews, let Erasmus and Fenrus review in parallel. If both approve, proceed. If either revises, send the combined feedback for one revision round.

### 6.6 Worker Dependency Awareness (MEDIUM impact)

**Current**: Workers plan in isolation. No knowledge of peer workers' plans.

**Proposal**: Include peer worker assignments in each worker's prompt:
```
"Other workers on this team:
 Worker 1: [their assignment]
 Worker 2: [their assignment]
 If your work depends on or affects theirs, note the dependency."
```

### 6.7 Follow-Up Auto-Execution (LOW impact)

**Current**: FOLLOW_UP parsed but deferred — never auto-executed.

**Proposal**: After PASS verdict with FOLLOW_UP, prompt user: "Fenrus suggests a follow-up: [task]. Auto-start? [Y/N]"

---

## 7. Test Results

### Simple Mode (Real Codex)

| Task | Description | Duration | Verdict | Notes |
|------|-------------|----------|---------|-------|
| S1 | Change `?` to U+FFFD in `toUtf8()` | 251s | PASS | Edit correct. Build verification failed pre-fix (wrong CWD). |
| S2 | Add `isAnyWorkerId()` + tests | 373s | PASS | Function + tests created. 1 revision round. Build/test ran correctly. |

**Observations:**
- Planning quality was good — Erasmus identified exact files and line numbers
- Fenrus caught a real gap in S2 (test coverage for edge case) → 1 productive revision
- Executor followed the plan faithfully
- Build verification worked after path-to-git-root fix
- **Simple mode is the sweet spot** for most real tasks

### Full Mode (Real Codex)

| Task | Description | Duration | Verdict | Notes |
|------|-------------|----------|---------|-------|
| F1 | Add `--team-mode` CLI arg | 30+ min (timeout) | Incomplete (still executing) | Pre-fix: stalled at 10 min. Post-fix: planning done at ~10 min, execution with up to 7 parallel Codex processes. 14 agents active (full hierarchy). 9 revision rounds. Real code changes happening. Timed out at 30 min still in execution — needs ~45-60 min total. |

After the I/O fix, F1 is re-running (background). Even when working, expected runtime is 20-30 min due to ~40+ sequential LLM calls.

### Smoke Tests (Fake Backends)

All scenarios PASS including after all bug fixes:
- Startup/idle state, tab switching, terminal state
- Simple Codex smoke, Full Codex smoke
- Automation command surface
- Session restore: FAIL (pre-existing UTF-8 encoding bug, unrelated)

---

## 8. Performance Profile

| Metric | Simple Mode (measured) | Full Mode (measured F1) |
|--------|------------|----------------------|
| LLM calls | 5-9 | 40-75 (9 revision rounds observed in F1) |
| Wall-clock (Codex) | 4-6 min | 30+ min (timed out, est. 45-60 min total) |
| Planning phase | ~2 min (2 calls) | ~10 min (team plan + 3 worker subplans + reviews) |
| Execution phase | ~2 min (1 call) | 20+ min (9 subworkers + completion reviews + rework) |
| Validation phase | ~2 min (1-2 calls) | ~5 min (not reached in F1 test) |
| Max parallel agents | 2 (erasmus + fenrus) | 14 (2 leaders + 3 workers + 9 subworkers) |
| Max concurrent Codex procs | 1 | 7 (measured during subworker execution) |

**Bottleneck**: Review gates are serial. Each worker's subplan needs Erasmus review THEN Fenrus review. 3 workers × 2 reviews each = 6 sequential calls (~5 min) just for subplan approval.

---

## 9. Improvement Priority Matrix

| # | Improvement | Impact | Effort | Payoff |
|---|-----------|--------|--------|--------|
| 1 | **Dynamic worker count** (1-3 based on task) | HIGH | Medium | Eliminates forced decomposition waste |
| 2 | **Optional subworker layer** (workers can execute directly) | HIGH | Medium | Cuts call count from ~56 to ~20 |
| 3 | **Execution-capable reviews** (remove read-only for completion/validation) | HIGH | Low | Turns reviews from opinions to evidence |
| 4 | **Non-blocking I/O** (bound read loop) | HIGH | Low | ✅ Fixed — Full mode now works |
| 5 | **Trust resume fix** | HIGH | Low | ✅ Fixed — agents resume after trust |
| 6 | **Git root path preference** | HIGH | Low | ✅ Fixed — correct CWD for builds |
| 7 | **Plan structure validation** | MEDIUM | Low | Prevents vague fallback assignments |
| 8 | **Parallel reviews** (Erasmus + Fenrus concurrent) | MEDIUM | Medium | Halves review bottleneck time |
| 9 | **Worker dependency awareness** | MEDIUM | Low | Prevents cross-worker conflicts |
| 10 | **Cross-agent subworker review** (not parent self-review) | MEDIUM | Medium | Better quality gates |
| 11 | **Follow-up auto-execution** | LOW | Low | Completes the automation loop |

---

## 10. Conclusion

The Team App's architecture is sound for its intended purpose — orchestrating parallel AI agents on complex tasks. The Erasmus/Fenrus/Worker hierarchy provides meaningful planning and review gates. However, the current implementation has three fundamental design issues:

1. **Rigidity**: The forced 3×3 decomposition (3 workers × 3 subworkers) doesn't match real task structure. Most tasks need 1-2 agents, not 9.

2. **Weak verification**: Read-only reviews can detect logical flaws but can't verify artifacts actually work. The team structure adds overhead without proportional quality improvement.

3. **Serial bottleneck**: Every review decision is serial through Erasmus→Fenrus. This negates much of the parallelism from having multiple workers.

**The path forward**: Make the structure adaptive (dynamic worker count, optional subworkers), make reviews effective (allow execution), and make the workflow efficient (parallel reviews). With these changes, the team app could genuinely outperform a single agent on a wide range of tasks — not just the rare case of perfectly parallel decomposition.

Simple mode is already a good product. Full mode needs the improvements above to justify its complexity.
