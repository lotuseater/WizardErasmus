# Team App: Comprehensive Improvement Roadmap

This document synthesizes all identified improvements, architectural refactors, and logic enhancements for the Wizard Team App. It consolidates findings from recent evaluations, worker research, and high-level architectural planning.

---

## 1. Architectural Rewrite: Fenrus-As-Overseer

The core recommendation is to rework the Team App around a clear `manager (Erasmus) + one blocking overseer (Fenrus)` model. This architecture is designed to outperform a single agent on large, decomposable tasks without introducing excessive "swarm" overhead.

### Key Changes:
- **Explicit Workflow Objects**: Transition from a string-driven state to first-class workflow objects (e.g., `PlanDraft`, `Workstream`, `TaskNode`, `ReviewGate`, `Intervention`, `FollowUpItem`).
- **Single Blocking Authority**: Erasmus owns execution steering, but Fenrus is the *sole* blocking reviewer for plan approval, completion, and final validation.
- **Real Scheduler**: Drive execution based on a task graph rather than just prompt timing. Launch dependency-ready workstreams in parallel and allow Fenrus to freeze specific branches without stalling the whole run.
- **Live-Run Inspectability**: Introduce a "Run Control" view with a workflow graph panel, blocker/intervention panel, and Fenrus decision panel.

---

## 2. Workflow Efficiency & Prompting Logic

### Dynamic & Adaptive Structure:
- **Variable Worker Count**: Replace the hard-coded "exactly 3 workers" with a dynamic 1–3 worker model. Let Erasmus propose the count based on task complexity.
- **Optional Subworker Layer**: Allow workers to execute directly if their task is small (< 200 lines). Skip the mandatory 3-subworker planning/review cycle for simple assignments.

### Improved Coordination:
- **Peer-Aware Worker Prompting**: Inject descriptions of sibling worker assignments into each worker's prompt to minimize overlap and resolve cross-worker dependencies early.
- **Parallel Subplan Review**: Replace serial review gates with parallel reviews by Erasmus and Fenrus. Combine their feedback for a single revision round if necessary.
- **Plan Structure Validation**: Add a controller-level gate to validate Erasmus's initial plan (headings, assignments, and parseability) before dispatching to Fenrus.
- **Cross-Agent Subworker Review**: Shift subworker reviews from the parent worker (which has a conflict of interest) to the team leader (Erasmus).

---

## 3. Verification, Automation & Context

### Execution-Capable Reviews:
- **Verified Subplans**: Allow Fenrus to run `ls`, `grep`, or `read_file` during the subplan review phase to verify file assumptions and project structure before execution starts.
- **Evidence-Based Validation**: Remove the read-only constraint for final validation. Let Fenrus run the project's test suite (`cmake --build`, `pytest`, `ctest`) as the definitive PASS/FAIL criteria.

### Shared Knowledge & Persistence:
- **Shared Blackboard Context (System Facts)**: Implement a mechanism where agents can post `SYSTEM_FACT: <fact>` tags (e.g., "Found active venv at .venv/"). These facts are then injected into all subsequent agent prompts to eliminate redundant reconnaissance.
- **Automated Follow-up Lifecycle**: Support structured follow-ups (`FOLLOW_UP | START | DEFER`) that are automatically scheduled or recorded in the `TEAM_PLAN.md` without manual intervention.
- **Integration Testing Phase**: Add a dedicated phase between Synthesis and Validation where one worker runs the *full* project test suite to verify that parallel worker edits didn't introduce integration regressions.

---

## 4. UI & Runtime Observability

### Incident Control:
- **Persistent Incident Panel**: Explicitly show blocked, paused, trust, and MCP states in the UI.
- **Explicit Resume Actions**: Replace "magic chat words" for resuming with explicit UI buttons for approval, trust granting, and retry.

### Agent Status:
- **Active Contract Display**: Show per-agent assignments, latest updates, and the specific reason for their current status (e.g., "Waiting for Worker 2 to finish `auth_service.h`").
- **Conversation vs. System Separation**: Separate leader conversation from recovery events and system logs to keep the "decision trail" clean.

---

## 5. Performance & Reliability Fixes (Recently Identified)

### Critical Path Improvements:
- **Non-blocking I/O**: Bound the process output read loop (max 32KB per tick) to prevent multiple agents from starving the main thread.
- **Git Root Preference**: Ensure build and test commands run from the repository root (walking up from `.git`) rather than a guessed subdirectory.
- **Trust Resume Logic**: Correct the logic that skips agents during manual trust approvals; `force_resume` should include non-transient paused states.
- **Automation Prefix Support**: Fully implement the `automation_prefix` in `launch_instance` to allow for better isolation of automated runs.

---

## 6. Priority Matrix for Implementation

| Priority | Feature | Impact | Payoff |
|---|---|---|---|
| **P0** | **Dynamic Worker Count / Optional Subworkers** | High | Massive reduction in LLM call overhead (up to 70%). |
| **P0** | **Execution-Capable Validation (Fenrus can test)** | High | Turns "best-guess" reviews into high-confidence verification. |
| **P1** | **Shared Blackboard (System Facts)** | High | Improves team intelligence and reduces token usage for reconnaissance. |
| **P1** | **Parallel Review Gates** | Medium | Halves the wall-clock time spent in planning/review phases. |
| **P1** | **Integration Testing Phase** | Medium | Catches merge conflicts that individual workers miss. |
| **P2** | **Workflow Objects & Scheduler** | High | Required for long-term stability and complex dependency management. |
| **P2** | **Incident Panel & Status Legibility** | High | Essential for operator trust during long-running tasks. |

---

*Compiled from Erasmus evaluation docs, Worker 1 research, and Worker 2 improvement proposals.*
