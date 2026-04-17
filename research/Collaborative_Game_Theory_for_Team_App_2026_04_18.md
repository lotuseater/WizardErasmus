# Collaborative Game Theory for Team App and Agent Collaboration

Date: 2026-04-18

## Purpose

This note studies how collaborative game theory can improve the Wizard Erasmus Team App and related agent collaboration flows.

Here, "collaborative game theory" is best interpreted as a mix of:

- cooperative game theory: how a team should form coalitions and divide joint value
- repeated-game theory: how cooperation can be sustained over time
- mechanism design: how the system should shape incentives so local agent behavior helps the whole team
- distributed negotiation protocols: how tasks should be offered, accepted, and reassigned

The practical question is not whether agents are literally selfish economic actors. The question is whether game-theoretic structures give us better coordination rules than ad hoc prompting. For Team App, the answer is yes in several concrete areas.

## Executive Summary

The strongest game-theoretic ideas for Team App are:

1. Use `contract-style task allocation` instead of fixed decomposition whenever worker suitability differs.
2. Use `marginal contribution scoring` for agent credit, but treat it as an audit and routing signal, not a reward oracle.
3. Use `stability checks` from cooperative game theory to detect when a plan will fragment because a subgroup can do better by breaking away or duplicating work.
4. Use `repeated-game incentives` so agents that cooperate well get more autonomy, while noisy or redundant agents get reduced scope.
5. Use `mechanism design` to make the easy local move also the globally useful one: clear handoffs, explicit bids, dependency declarations, and completion proofs.

Inference for Wizard Erasmus: the Team App should evolve from a planner with parallel workers into a coordination market with explicit bids, coalition value estimates, reputation, and blocking-condition checks.

## Relevant Theory

### 1. Coalition value

Cooperative game theory asks what value different subsets of players can produce together. For Team App, the "players" are not humans but roles such as planner, reviewer, workers, subworkers, and tool-specialized helpers.

The useful abstraction is:

- `v(S)` = expected value produced by coalition `S`
- value can be measured as task completion quality, verification confidence, wall-clock speed, or risk reduction

This matters because Team App currently tends to assume that adding more agents is better. Cooperative game theory says that is false. Some coalitions create synergy; some only add coordination cost.

Implication:

- before spawning an extra reviewer/helper, estimate whether that coalition increases expected net value
- if the extra agent mostly duplicates existing review or creates message load, do not add it

### 2. Shapley-style marginal contribution

The Shapley value is the standard cooperative-game concept for distributing joint payoff according to expected marginal contribution across coalition orderings.

For Team App, exact Shapley computation is too expensive, but the concept is still useful. It gives a principled answer to:

- which agent actually moved the task forward
- which reviewer reduced risk versus merely repeated obvious points
- which helper is worth keeping in future runs

Practical adaptation:

- approximate each agent's marginal contribution from observable deltas:
  - progress unlocked
  - defects found
  - tests or evidence added
  - downstream blockers removed
  - tokens/time consumed

This should drive:

- run summaries
- adaptive staffing
- reviewer routing
- post-run analytics

It should not directly drive a simplistic "winner" reward, because contribution in real agent teams is path-dependent and often hard to isolate.

### 3. The core and coalition stability

The core of a cooperative game captures allocations where no subgroup has an incentive to break away and do better on its own.

Translated into Team App terms, a plan is unstable when:

- two workers can solve the critical path faster by bypassing the planner/reviewer loop
- a worker has incentive to redo another worker's task because ownership is unclear
- review is so slow that local execution without review looks better to the team

This is highly relevant to the current architecture. If review gates are too serial or ownership boundaries are weak, the system creates incentives for duplication and informal bypasses.

Design implication:

- every assignment should have a clear owner, dependency set, acceptance condition, and reviewer policy
- plans should be checked for `blocking coalitions`
- a blocking coalition in this context is any smaller group that could plausibly finish faster with less coordination overhead than the assigned structure

That gives Team App a concrete anti-overengineering test:

- if `planner + 1 worker` dominates `planner + reviewer + 3 workers + subworkers`, do not force the larger team

### 4. Repeated games and reputation

Repeated-game theory explains why cooperation can persist when agents expect future interaction and future consequences.

This matters because Team App runs are not single-shot in practice. The system can remember:

- who produced reliable artifacts
- who created noise
- who ignored dependencies
- who required repeated reminders
- who recovered well from failure

That supports a reputation layer:

- reliable workers get larger autonomy envelopes
- unreliable workers get narrower assignments and earlier review checkpoints
- redundant helpers are muted or dropped

This is more effective than static role prompts because it changes future opportunities based on past cooperative behavior.

### 5. Mechanism design

Mechanism design asks how to construct rules so individually rational choices lead to good global outcomes.

For Team App, this is the most actionable concept. The system does not need fully rational agents; it needs a protocol where the locally easiest move is also the globally correct move.

Examples:

- require each worker to declare `dependencies`, `expected outputs`, and `verification plan` before execution
- require a worker asking for help to specify what information is missing
- require reviewers to produce either a concrete blocking issue or an explicit approval
- require reassignment requests to include evidence of stall or mismatch

These protocol constraints reduce ambiguity and make coordination less dependent on prompt luck.

### 6. Contract-net style negotiation

The contract net protocol is directly relevant to Team App. It structures distributed work as announcements, bids, awards, and reports rather than top-down static assignment.

This is useful when:

- tasks vary in required tools or context
- some agents are already overloaded
- some agents are better suited to a subtask than others

For Team App, the pattern would be:

1. planner announces subtask with acceptance criteria
2. candidate workers bid with confidence, cost, tool access, and estimated completion time
3. planner awards to the best fit
4. worker reports status and completion evidence

This is superior to blind fixed assignment when worker capability is heterogeneous.

## What This Changes for Team App

### A. Agent creation should be value-aware, not count-based

Current multi-agent systems often overproduce agents. Cooperative game theory argues for coalition selection, not maximum parallelism.

Recommendation:

- replace fixed worker counts with a `coalition selection` step
- estimate whether the next agent adds net value after communication and review costs
- spawn helpers only when they bring a distinct capability or risk-reduction function

### B. Task assignment should become a lightweight market

Team App should support a lightweight internal auction for subtasks.

Suggested bid schema:

- `agent_id`
- `confidence`
- `estimated_time`
- `required_tools`
- `dependency_risk`
- `verification_plan`
- `past_reliability_score`

Award rule:

- optimize for expected utility, not just confidence
- penalize overloaded or noisy agents
- prefer agents whose planned outputs minimize downstream coordination cost

### C. Reviews should be priced as coordination overhead

Review is valuable but not free. In game-theoretic terms, it is a coordination cost that only makes sense when it prevents larger downstream loss.

Recommendation:

- gate review intensity by task risk
- use `cheap review` for low-risk isolated edits
- use `full review` only for cross-cutting, destructive, or security-sensitive work
- treat serial review bottlenecks as coalition-instability signals

### D. Credit assignment should support staffing decisions

Contribution tracking should answer:

- who found the critical bug
- who merely restated known facts
- who unblocked integration
- who consumed effort without increasing outcome quality

This supports:

- prune helper recommendations
- resume/restart decisions
- future task routing
- better post-run summaries for the user

### E. The system should detect blocking coalitions

Before execution, check for plan shapes that invite fragmentation:

- overlapping ownership
- too many approval gates
- critical path hidden behind non-critical reviewers
- subworkers assigned to tightly coupled work that should stay local

If detected, compress the team structure before launch.

## Concrete Product Features

### 1. Coalition Planner

Add a pre-execution step that estimates the best team shape:

- `solo`
- `planner + worker`
- `planner + worker + reviewer`
- `planner + 2 specialized workers`
- `planner + worker + helper`

Selection should depend on:

- task decomposition quality
- dependency graph density
- expected verification burden
- prior reliability of candidate agents

### 2. Bid-Based Subtask Routing

Implement contract-net inspired task routing:

- subtask announcement card
- worker bid card
- award card
- status/progress card
- completion evidence card

This would make assignment decisions inspectable in the UI and testable in logs.

### 3. Marginal Contribution Dashboard

For each run, estimate per-agent contribution:

- progress contribution
- risk reduction
- blocker removal
- evidence quality
- coordination cost imposed

This should feed:

- run summary
- worker scorecards
- staffing suggestions

### 4. Stability Checker

Add a planner-side validator that flags:

- overstaffed coalitions
- duplicate functional roles
- missing ownership boundaries
- serial approval chains on the critical path
- subteams likely to work around official routing

### 5. Reputation and Reciprocity Layer

Track repeated-game style cooperation signals across runs:

- promise kept vs missed
- estimate accuracy
- evidence completeness
- reminder count
- successful handoff rate
- restart frequency

Use the result to tune:

- autonomy level
- review frequency
- allowed task complexity
- future assignment priority

### 6. Coordination Tax Budget

Give each run an explicit communication and review budget.

Why:

- game theory repeatedly shows that friction and incentive shape behavior
- if communication is unbounded, teams spam
- if review is free, the system over-reviews

Budget examples:

- max review passes per task
- max broadcast reminders
- max active helpers on one subtask

This forces the system to spend coordination where it matters.

## Implementation Priority

### High value, low risk

- bid cards for subtask routing
- contribution logging fields
- reviewer policies by task risk
- reputation metrics for reminders, blockers, and proof quality

### High value, medium risk

- coalition planner
- stability checker
- helper-pruning logic based on marginal contribution

### Longer-horizon

- approximate Shapley-style contribution model
- adaptive auction policies trained from run history
- automated coalition compression when instability is predicted

## Risks and Limits

Game theory helps most when the protocol is explicit. It helps less if the system remains mostly free-form chat.

Main limits:

- exact cooperative-game calculations are expensive
- agent "payoffs" are proxy metrics, not true utilities
- contribution is confounded by ordering and hidden dependencies
- too much formalism can slow down simple tasks

So the right use is:

- use theory to shape protocols and diagnostics
- do not overfit to mathematically pure solutions
- prefer lightweight approximations that improve routing and review decisions

## Bottom Line

Collaborative game theory does not suggest that Team App needs more agents. It suggests the opposite: the system needs better rules for when agents should exist, how they should win work, how to measure contribution, and how to avoid unstable over-coordination.

The most useful practical upgrades are:

1. contract-net style task bidding
2. coalition selection instead of fixed worker counts
3. marginal-contribution analytics for staffing and summaries
4. stability checks that detect overbuilt team structures
5. repeated-game reputation so cooperation quality changes future routing

If implemented well, these changes should reduce duplicate work, cut serial review drag, improve trust in handoffs, and make Team App feel less like parallel prompting and more like a real coordination system.

## References

- Reid G. Smith, "The Contract Net Protocol: High-Level Communication and Control in a Distributed Problem Solver" (1980): https://cse-robotics.engr.tamu.edu/dshell/cs631/papers/smith80contract.pdf
- Alexandre Heuillet, Fabien Couthouis, Natalia Diaz-Rodriguez, "Collective eXplainable AI: Explaining Cooperative Strategies and Agent Contribution in Multiagent Reinforcement Learning with Shapley Values" (2021): https://arxiv.org/abs/2110.01307
- Weiqiang Jin et al., "A Comprehensive Survey on Multi-Agent Cooperative Decision-Making: Scenarios, Approaches, Challenges and Perspectives" (2025): https://arxiv.org/abs/2503.13415
- Qin Yang, Ramviyas Parasuraman, "A Hierarchical Game-Theoretic Decision-Making for Cooperative Multi-Agent Systems Under the Presence of Adversarial Agents" (2023): https://arxiv.org/abs/2303.16641
- Vaigarai Sathi, Sabahat Shaik, Jaswanth Nidamanuri, "Cooperation Dynamics in Multi-Agent Systems: Exploring Game-Theoretic Scenarios with Mean-Field Equilibria" (2023): https://arxiv.org/abs/2309.16263
- Ramen Ghosh, "Optimal Transport and Incentive Design in Multi-Agent Economic Control" (2026): https://doi.org/10.1016/j.rico.2026.100656
