# Collaborative Game Theory Implementation Roadmap

Date: 2026-04-18

## Goal

Translate the collaborative-game-theory research into concrete Team App implementation steps, ordered by product leverage and implementation risk.

## Summary

The highest-value direction is not "add more agents." It is to improve the rules that govern:

- when extra agents are justified
- how work is assigned
- how dependencies are declared and enforced
- how contribution is measured
- how the system detects overbuilt or unstable team structures

The current codebase already contains partial foundations:

- dynamic `WORKER_COUNT: <1-3>` planning
- dependency parsing from `Dependencies:` lines
- workstream and review-gate objects
- dependency-aware scheduling state
- direct worker execution without mandatory subworkers

That means the most effective near-term work is to strengthen the control plane around those primitives rather than invent a brand-new architecture.

## Recommended Implementation Order

### 1. Plan Stability Guard

Status: implemented in this pass

Why it matters:

- cooperative-game theory says unstable coalitions fragment or deadlock
- Team App was still vulnerable to structurally invalid plans such as missing worker sections, self-dependencies, or dependency cycles
- these failures waste review rounds and can stall execution

What was implemented:

- a structural analysis pass for full-mode Erasmus plans
- automatic rejection of plans that are not safely launchable
- explicit rewrite prompts back to Erasmus before Fenrus review or execution
- validation for:
  - missing launchable worker structure
  - declared worker count mismatch
  - self-dependencies
  - dependency cycles

Why this is the right first step:

- small code surface
- immediate reliability gain
- directly supports the "stability/core" ideas from cooperative game theory

## Next Steps

### 2. Enforced Dependency Contracts

Objective:

- make `Dependencies:` lines operational across both Erasmus plans and worker execution contracts

Current gap:

- plan-level dependencies already affect scheduling
- worker-level contract dependencies are only partially reflected in the runtime model

Implementation:

- when a worker returns a revised execution contract, update workstream/task dependencies from that contract
- surface the active blocker reason in UI and automation snapshots
- record which dependency caused waiting so supervision notes stay specific

Expected benefit:

- fewer false-parallel launches
- cleaner critical-path handling
- better visibility into why a lane is waiting

### 3. Coalition Compression Heuristic

Objective:

- reduce overstaffing before execution starts

Implementation:

- compute a simple `coordination tax` score from:
  - worker count
  - dependency density
  - number of blocking reviews
  - number of materially distinct sections
- if the score suggests overstaffing, ask Erasmus to compress the plan to fewer workers before Fenrus review

Expected benefit:

- fewer decorative worker lanes
- less review drag
- closer match between real task shape and chosen coalition

### 4. Contract-Net Routing Cards

Objective:

- move from fixed assignment toward inspectable task bidding

Implementation:

- introduce lightweight internal artifacts:
  - subtask announcement
  - worker bid
  - award decision
  - completion evidence
- begin with manual, planner-driven bids rather than a full optimizer

Expected benefit:

- better worker-task matching
- clearer assignment rationale
- groundwork for future adaptive staffing

### 5. Marginal Contribution Logging

Objective:

- approximate Shapley-style contribution tracking without expensive exact computation

Implementation:

- add per-agent metrics for:
  - blocker removal
  - accepted artifacts
  - review issues found
  - verification commands run
  - redirection count
  - rework caused
- compute a simple post-run contribution summary

Expected benefit:

- better run summaries
- evidence-based pruning of redundant helpers
- future staffing/reputation policies can use real data

### 6. Repeated-Game Reputation Layer

Objective:

- let past cooperative behavior shape future autonomy

Implementation:

- persist lightweight reliability metrics across runs:
  - estimate accuracy
  - accepted-on-first-review rate
  - reminder count
  - blocked-on-others frequency
  - verification completeness
- use reputation to tune:
  - review strictness
  - task complexity assignment
  - helper eligibility

Expected benefit:

- fewer static prompts
- more adaptive coordination quality

## Suggested File Targets

- `src/team_app/team_workflow_controller.cpp`
  - scheduling rules
  - dependency enforcement
  - stability and compression heuristics
- `src/team_app/team_types.h`
  - parsed dependency helpers
  - contribution/reputation data structs
- `src/team_app/team_prompt_builder.cpp`
  - planner and reviewer prompts
  - bid / contract card wording
- `src/team_app/automation_controller.cpp`
  - expose workstream blockers, contribution data, and coalition diagnostics
- `src/team_app/app_window_rendering.cpp`
  - surface blocked reasons, coalition warnings, and scorecard summaries
- `src/team_app/test_team_app.py`
  - regression cases for structural plan rejection, dependency waiting, and coalition compression

## Practical Recommendation

The next implementation pass should focus on `enforced dependency contracts` plus a small amount of automation/UI exposure for blocker reasons.

Reason:

- it builds directly on the stability guard added here
- it improves real coordination quality without requiring a new planner
- it makes the existing `Dependencies:` protocol matter more than just in prompts

## Bottom Line

The practical path is:

1. reject unstable plans early
2. enforce declared dependencies at runtime
3. compress overbuilt coalitions
4. add lightweight bid artifacts
5. measure contribution and reliability

That sequence keeps the implementation incremental while moving Team App toward a true coordination system instead of a fixed agent hierarchy.

