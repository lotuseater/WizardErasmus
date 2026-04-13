# Team App Large-Task Rewrite Plan: Fenrus-As-Overseer

## Summary

Rework Team App around a clear `manager + one blocking overseer` model so it outperforms a single agent on bigger, decomposable tasks without adding more swarm overhead.

Chosen direction:
- Fenrus is the sole blocking reviewer/overseer.
- Fenrus can intervene directly during live runs, like a user proxy.
- This is a full workflow rewrite, not just prompt tuning.

Core product goal:
- Erasmus should maximize delivery throughput on large tasks.
- Fenrus should provide real oversight, plan/work review, follow-ups, redirects, and pauses.
- The app should stay inspectable during long live runs.

## Key Changes

### 1. Replace the current string-driven workflow with explicit workflow objects
Introduce first-class workflow state for:
- `PlanDraft`
- `Workstream`
- `TaskNode`
- `ReviewGate`
- `Intervention`
- `FollowUpItem`
- `RunInspectionState`

Each object must carry:
- owner
- status
- dependencies/blockers
- creation/update timestamps
- source prompt / source phase
- approval policy
- retry/rework policy
- latest rationale / latest reviewer note

This replaces the current loose coupling between prompt text, phase flags, pending resumes, and chat-derived review state.

### 2. Make Fenrus the sole blocking authority
Authority model:
- Erasmus owns planning, decomposition, delegation, synthesis, and normal execution steering.
- Fenrus is the only blocking reviewer for plan approval, completion approval, and final validation.
- Erasmus no longer acts as a second approval authority at review gates.
- Erasmus may still critique or self-check, but that output is advisory, not gate-closing.

Fenrus direct intervention powers:
- pause active execution
- request rework on a task or plan
- redirect a task to a different owner
- inject follow-up work immediately or queue it
- mark a task blocked pending evidence
- ask Erasmus for a narrower re-plan without resetting the whole run

This should eliminate ambiguous dual-review authority and reduce redundant reviews.

### 3. Reduce planning churn by planning only once at the right granularity
Replace “plan -> review -> revise -> parallel sub-plan reviews -> more revisions” with:
- one initial decomposition by Erasmus into `1..3` workstreams
- one blocking Fenrus plan review on structure, ownership, dependencies, and verification intent
- after approval, each workstream gets a bounded execution contract instead of another broad free-form planning loop
- workers may create child tasks only when needed, and those child tasks are scoped as task nodes, not as a mandatory subworker planning phase

Rules:
- no mandatory subworker layer
- no repeated full-plan rewrites after Fenrus comments
- no parallel reviewer prompts that expect each other’s output
- no free-form dependency text without scheduler semantics

### 4. Add a real scheduler for large-task execution
Execution should be driven by task graph state, not by prompt timing alone.

Scheduler behavior:
- launch only dependency-ready workstreams
- allow direct worker execution by default
- allow optional helper child tasks under a worker when the work is independently parallelizable
- allow Fenrus to freeze only the affected branch instead of stalling the whole run
- keep synthesis blocked until required workstreams are accepted or explicitly waived by Fenrus

This is the main path to outperforming a single agent on larger tasks: real parallelism with bounded coordination.

### 5. Turn follow-ups into first-class interventions
Introduce `FollowUpItem` with explicit fields:
- source: user / Fenrus / validation
- mode: immediate / deferred
- scope: run / workstream / task node
- effect: clarify / redirect / rework / expand / validate
- target owner
- priority
- supersedes_current_work

Behavior:
- user follow-ups and Fenrus follow-ups go through the same mechanism
- Fenrus can inject follow-ups directly during execution
- Erasmus consumes follow-ups as workflow inputs, not as ad hoc chat branches
- restore must persist unresolved follow-ups and their scope

## Interfaces and Type Changes

### Internal types
Add or refactor internal state to include:
- workflow object IDs instead of implicit agent/tag coupling
- explicit review-gate state with `requested_by`, `blocking_reviewer`, `decision`, `decision_reason`
- explicit intervention queue and active intervention marker
- explicit inspectability snapshot model for long-running tasks

### Prompting interfaces
Prompt contracts should change to:
- Erasmus: produce structured workstreams and dependencies, not narrative plans
- Workers: execute a bounded task contract, optionally requesting helper tasks
- Fenrus: review against structured artifacts and emit structured decisions/interventions

Remove prompt assumptions that:
- both leaders review in parallel
- Fenrus sees Erasmus review text before it exists
- every worker needs a separate planning/review ceremony before doing work

### Automation / inspectability surface
Extend the automation snapshot/inspect model to expose:
- active workflow graph summary
- current blockers by task/workstream
- current reviewer decision state
- active intervention
- queued follow-ups
- scheduler-ready vs waiting tasks
- control-plane heartbeat / last successful snapshot generation time

Preserve existing fields for compatibility, but make the new structured inspection fields authoritative.

## Live-Run Inspectability

Build a dedicated “run control” view for long tasks.

Primary UI additions:
- workflow graph panel with per-workstream state
- blocker/intervention panel
- Fenrus decision panel
- “why is this waiting?” explainer for every paused/reviewing task
- run-health strip showing snapshot freshness, pending resumes, stalled agents, and scheduler backlog

Operational rules:
- summary generation must not block inspection
- snapshot generation must degrade gracefully under load
- readable terminals stay available, but the default live view for big tasks becomes workflow state, not transcript-first browsing

## Test Plan

### Workflow behavior
- Fenrus is the only blocking authority at plan, completion, and validation gates
- Erasmus critique does not close a gate
- a Fenrus intervention can pause or redirect only one branch without freezing unrelated work
- dependency scheduling launches only ready workstreams
- direct worker execution works without subworkers
- optional child-task spawning works when explicitly requested by a worker

### Planning churn
- a valid large-task plan goes through one Fenrus gate, not repeated whole-plan rewrites
- Fenrus revision requests target only the affected plan/workstream section
- no parallel review prompt depends on another reviewer’s unseen output

### Follow-ups and restore
- Fenrus can inject immediate and deferred follow-ups during execution
- user and Fenrus follow-ups share the same workflow path
- restore preserves active interventions, queued follow-ups, and gate state
- restore resumes a large task without losing inspectability state

### Inspectability and control-plane health
- snapshot/inspect remain responsive during multi-minute runs
- workflow graph and blocker state remain coherent while terminals stream
- automation surface reports stale snapshot generation explicitly instead of silently timing out
- “why waiting” explanations are correct for review, dependency, retry, and follow-up pauses

## Assumptions and Defaults

- Team App simple mode stays as the low-overhead baseline and is not rewritten into the full workflow model.
- Full mode is optimized specifically for bigger, decomposable tasks.
- Fenrus is the only blocking overseer in full mode.
- Erasmus remains the execution manager and synthesis owner.
- Workers and optional child tasks remain capped and bounded; this rewrite improves coordination quality, not team size.
- Backward compatibility is maintained at the automation-contract level by additive fields rather than breaking existing snapshot consumers.
