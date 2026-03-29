# Multi-Agent Teamwork Research for Wizard Erasmus

Last updated: 2026-03-29

## Executive Summary

The literature is consistent on five points that matter directly for Wizard Erasmus:

1. Role specialization helps, but only when roles are paired with explicit procedures and bounded communication. CAMEL, MetaGPT, and AgentVerse all point in that direction.
2. Multi-agent systems still fail at shared situational awareness. Theory-of-Mind work and LLM-Coordination both suggest that agents often miss what teammates know, need, or are waiting on.
3. Memory needs structure. HiAgent and several newer preprints argue for hierarchical or episodic memory instead of a flat log of context strings.
4. Recovery is not enough without rollback. COLA is especially relevant for Wizard Erasmus because it is about GUI automation and shows why backtracking and non-destructive repair matter.
5. Communication topology should be adaptive. AgentDropout, SC-MAS, AMA, and MiTa all suggest that more agents and more messages are not automatically better.

Inference for Wizard Erasmus: the plugin should evolve from "team status viewer + recovery controls" into a coordination system with explicit beliefs, dependency tracking, structured memory, selective communication, and rollback-capable recovery.

## Sources Reviewed

- [CAMEL: Communicative Agents for “Mind” Exploration of Large Language Model Society](https://openreview.net/forum?id=3IyL2XWDkG)
- [MetaGPT: Meta Programming for A Multi-Agent Collaborative Framework](https://arxiv.org/abs/2308.00352)
- [AgentVerse: Facilitating Multi-Agent Collaboration and Exploring Emergent Behaviors](https://arxiv.org/abs/2308.10848)
- [Theory of Mind for Multi-Agent Collaboration via Large Language Models](https://aclanthology.org/2023.emnlp-main.13/)
- [HiAgent: Hierarchical Working Memory Management for Solving Long-Horizon Agent Tasks with Large Language Model](https://arxiv.org/abs/2408.09559)
- [LLM-Coordination: Evaluating and Analyzing Multi-agent Coordination Abilities in Large Language Models](https://aclanthology.org/2025.findings-naacl.448/)
- [COLA: Collaborative Multi-Agent Framework with Dynamic Task Scheduling for GUI Automation](https://aclanthology.org/2025.emnlp-main.227/)
- [AgentDropout: Dynamic Agent Reduction for Efficient Multi-Agent Collaboration](https://arxiv.org/abs/2503.18891)
- [SC-MAS](https://arxiv.org/abs/2601.09434)
- [AMA: Adaptive Multi-Agent Collaboration Enhances Reasoning and Generalization in Large Language Models](https://arxiv.org/abs/2601.20352)
- [MiTa](https://arxiv.org/abs/2601.22974)

Note: CAMEL, MetaGPT, AgentVerse, HiAgent, AgentDropout, SC-MAS, AMA, and MiTa are preprint-style sources or workshop-style publications. Theory of Mind, LLM-Coordination, and COLA are stronger empirical anchors here because they are published in ACL venues. I treat the 2026 arXiv papers as useful design signals, not final proof.

## Paper Matrix

### CAMEL

- Core idea: role-playing agents with explicit task decomposition and communication rules can sustain longer cooperative problem solving than unconstrained dialogue.
- Useful takeaway: role prompts alone are not enough; there has to be a stable protocol for who proposes, critiques, and resolves.
- Inference for Wizard Erasmus: keep Wizard, workers, reviewer, and helper roles distinct, and encode a compact protocol per role instead of relying on a generic "worker" prompt.

### MetaGPT

- Core idea: software-style multi-agent collaboration works better when each role follows a standard operating procedure and hands off structured artifacts instead of free-form chat.
- Useful takeaway: a team benefits from artifact schemas, not only messages.
- Inference for Wizard Erasmus: completion cards, reassignment cards, review cards, and replacement/resume packets should be first-class data structures in the plugin and DB.

### AgentVerse

- Core idea: multi-agent experimentation benefits from configurable environments, communication modes, and role/task variations.
- Useful takeaway: coordination policy should be configurable, not hardcoded once.
- Inference for Wizard Erasmus: expose team policy profiles such as `strict reviewer`, `fast implementation`, `GUI-risk-sensitive`, and `high-autonomy recovery`.

### Theory of Mind for Multi-Agent Collaboration via Large Language Models

- Core idea: collaboration quality improves when agents explicitly model what teammates know, intend, and need.
- Useful takeaway: failures often come from wrong assumptions about teammate state, not only bad local reasoning.
- Inference for Wizard Erasmus: after each refresh, the overseer should maintain a concise belief card per worker:
  - what the worker is doing
  - what the worker likely believes
  - what the worker is blocked on
  - what other workers depend on this worker

### HiAgent

- Core idea: long-horizon agent performance improves when memory is hierarchical and retrieval is selective instead of dumping everything back into context.
- Useful takeaway: memory should separate immediate working state from higher-level episodic summaries.
- Inference for Wizard Erasmus: replace flat team context growth with a hierarchy:
  - live working memory
  - episode summaries
  - stable project constraints
  - reusable SOPs

### LLM-Coordination

- Core idea: current LLMs still struggle with robust multi-agent coordination even when single-agent reasoning looks strong.
- Useful takeaway: coordination should be measured directly. Do not assume a stronger model automatically fixes teamwork.
- Inference for Wizard Erasmus: add regression scenarios that specifically measure:
  - dependency handoff correctness
  - stale-worker recovery correctness
  - evidence-card completeness
  - unnecessary escalation rate
  - duplicate-work rate

### COLA

- Core idea: GUI automation benefits from dynamic agent scheduling and an interactive rollback/backtracking mechanism instead of full restarts after every error.
- Useful takeaway: specialized agent selection and non-destructive repair are both important in GUI-heavy tasks.
- Inference for Wizard Erasmus: before destructive recovery on GUI tasks, capture a rollback checkpoint with:
  - worker terminal snapshot
  - team context summary
  - last DAB screenshot if available
  - current subtask and last command

### AgentDropout

- Core idea: sometimes performance improves when unnecessary agents are removed rather than added.
- Useful takeaway: more communication and more workers can increase confusion and coordination cost.
- Inference for Wizard Erasmus: add policy rules that can recommend pruning or muting helper agents when they produce redundancy, not just adding more helpers.

### SC-MAS

- Core idea: structured self-critique and constrained communication can improve multi-agent reasoning quality.
- Useful takeaway: critique should be explicit and scheduled, not ad hoc.
- Inference for Wizard Erasmus: add periodic critique checkpoints where reviewer/Fenrus assesses:
  - contradiction with team context
  - missing verification
  - repeated ineffective actions

### AMA

- Core idea: adaptive multi-agent collaboration can outperform fixed coordination patterns, especially when task difficulty or ambiguity changes over time.
- Useful takeaway: the right topology is task-dependent.
- Inference for Wizard Erasmus: support dynamic mode switching:
  - simple task: planner + worker
  - risky task: planner + worker + reviewer
  - GUI/destructive task: planner + worker + reviewer + rollback guard

### MiTa

- Core idea: newer multi-agent work is moving toward learned or reward-shaped deliberation rather than pure static prompting.
- Useful takeaway: the system should learn which coordination moves are worth the cost.
- Inference for Wizard Erasmus: collect recovery and teamwork metrics now so future policy tuning is grounded in actual plugin traces.

## What This Means for Wizard Erasmus

The current plugin is already stronger than a passive tree viewer. It now has recovery suggestions, restart/replace flows, pause/escalation controls, event logging, resume packets, and a Fenrus review path. That aligns with the first layer of the literature.

The biggest remaining gap is shared state quality. Wizard Erasmus can see statuses and events, but it still does not maintain a strong model of:

- who depends on whom
- what each worker currently believes
- which messages were relevant versus noise
- whether a recovery action can be safely rolled back

That gap is exactly where the coordination literature says teams break down.

## Proposed Phase 2 Improvement Plan

### P1: Belief State and Dependency Tracking

Goal: reduce coordination mistakes caused by missing or stale teammate models.

Changes:

- Add `belief cards` for every worker, maintained by the overseer after each refresh.
- Add explicit dependency edges between workers and subtasks.
- Add a `waiting_on` field so workers can be marked as blocked on another worker, tool, or verification.
- Add a team-level `critical path` view in the tree.
- Require handoffs and completion claims to reference dependencies explicitly.

Why this is supported by the literature:

- Theory-of-Mind work and LLM-Coordination both point to teammate-model failures as a major source of coordination errors.

### P2: Hierarchical Memory and Conflict Repair

Goal: stop context rot without turning the team context into a dumping ground.

Changes:

- Split context into:
  - `working_memory`
  - `episodic_summaries`
  - `project_constraints`
  - `role_sops`
- Add automatic summarization of stale context into episodic memory.
- Add conflict detection for contradictory context entries or mismatched worker claims.
- Add a `repair_context` action that asks the overseer/Fenrus to resolve contradictions explicitly.

Why this is supported by the literature:

- HiAgent strongly supports layered memory.
- MetaGPT supports structured artifacts and SOPs.
- SC-MAS suggests explicit critique/repair checkpoints.

### P3: Communication Graph Policies

Goal: reduce noise and redundant work.

Changes:

- Add routing rules for reminders, escalations, and context updates:
  - only notify workers affected by a changed dependency or constraint
  - only escalate to Fenrus when review value is likely positive
  - mute helpers that are duplicating an existing reviewer function
- Add a `prune helper` recommendation when helper value is low.
- Add communication budgets per team so high-chatter teams get throttled and summarized.

Why this is supported by the literature:

- AgentDropout, AMA, and MiTa all imply that adaptive, selective collaboration beats static maximal collaboration.

### P4: Rollback-Capable GUI Recovery

Goal: make destructive recovery safer on Windows/VS Code/DAB tasks.

Changes:

- Before `restart`, `replace`, or destructive GUI actions, store a rollback checkpoint:
  - screenshot
  - OCR snapshot
  - active window identity
  - last team event
  - current subtask and current task
- Add `revert_to_checkpoint` for operator-approved recovery when GUI actions go wrong.
- Show checkpoint availability in the tree tooltip and event log.

Why this is supported by the literature:

- COLA is directly relevant here because it highlights interactive rollback and backtracking in GUI automation.

### P5: Coordination Evaluation Harness

Goal: make coordination regressions visible instead of anecdotal.

Changes:

- Add replayable test scenarios for:
  - stale worker observed then reminded
  - no-progress worker restarted
  - failed restart replaced with resume packet
  - completion-without-evidence converted to review
  - dependency change routed to only affected workers
  - GUI rollback checkpoint captured before replacement
- Track team metrics:
  - duplicate work incidents
  - stale recovery latency
  - unnecessary escalations
  - replacement success rate
  - evidence-card compliance

Why this is supported by the literature:

- LLM-Coordination argues for measuring coordination directly, not inferring it from general reasoning quality.

## Exact Repository Surfaces for Phase 2

### VS Code extension

- `extensions/vscode-wizard-erasmus/package.json`
- `extensions/vscode-wizard-erasmus/src/extension.ts`
- `extensions/vscode-wizard-erasmus/src/team-tree-view.ts`
- `extensions/vscode-wizard-erasmus/src/team-model.ts`
- `extensions/vscode-wizard-erasmus/src/wizard-service.ts`
- `extensions/vscode-wizard-erasmus/src/recovery.ts`

Expected additions:

- belief/dependency models
- selective notification policy
- checkpoint visibility
- new team timeline and critical-path presentation

### MCP / database layer

- `src/mcp/wizard_db.py`
- `src/mcp/wizard_mcp_server.py`

Expected additions:

- belief-card tables or serialized records
- dependency graph storage
- checkpoint metadata storage
- context conflict-repair helpers
- coordination metric aggregation

### GUI / automation boundary

- `src/automation/python/dab.py`
- `src/automation/python/dab_vscode.py`
- `src/mcp/dab_inline.py`

Expected additions:

- checkpoint capture helpers
- screenshot/OCR state bundles
- optional rollback hooks for recoverable GUI actions

### Test surfaces

- `extensions/vscode-wizard-erasmus/test/*.ts`
- `src/mcp/test_wizard_db.py`
- `src/mcp/test_mcp_server.py`
- targeted GUI/DAB regression tests where checkpointing is introduced

## Acceptance Criteria for the Next Improvement Wave

### P1 acceptance

- Every active worker has a belief card and a dependency state visible from the plugin.
- Reassignments and completions reference dependencies explicitly.
- The tree can show who is blocked by whom.

### P2 acceptance

- Team context is split into typed layers instead of one flat list.
- Contradictory context items are detected and surfaced.
- Workers receive only the relevant context layer for their current task.

### P3 acceptance

- Team reminders can target only dependency-affected workers.
- The system can recommend muting or removing a redundant helper.
- Communication volume per team is measurable.

### P4 acceptance

- A rollback checkpoint is recorded before destructive GUI recovery.
- The tree and event log show whether a checkpoint exists.
- Recovery can degrade to checkpoint-assisted escalation instead of blind replacement.

### P5 acceptance

- Coordination regression tests run in CI or a repeatable local suite.
- Reported metrics distinguish coordination failures from local worker failures.
- Plugin changes can be evaluated against a stable teamwork benchmark.

## Prioritized Roadmap

### P1: Implement next

- Belief cards
- Dependency tracking
- Critical-path and waiting-on state
- Completion-card enforcement

### P2: Implement after P1 stabilizes

- Hierarchical memory
- Context conflict repair
- Selective communication policies
- Team communication budgets

### P3: Experimental but high upside

- GUI rollback/checkpointing
- Helper pruning policies
- Coordination benchmark suite with replay traces
- Policy tuning from real team telemetry

## Bottom Line

The research does not support adding more agents by default. It supports adding better structure:

- stronger roles
- stronger artifacts
- stronger teammate models
- stronger memory hierarchy
- stronger rollback and evaluation

Wizard Erasmus already has the beginnings of a coordination operating system. The next major improvement should be making the system aware of beliefs, dependencies, and rollback state, because that is where both the literature and the current plugin telemetry say the biggest teamwork failures still come from.
