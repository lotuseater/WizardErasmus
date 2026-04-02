# Multi-Agent Collaboration Patterns Relevant to Team App

Date: 2026-04-02
Accessed: 2026-04-02

## Research Quality Bar

- Sources are dated where possible.
- Every external recommendation below is marked as either `Evidence` or `Inference`.
- URLs are included directly so the research set is auditable.

## Source Log

| Source | Type | Publication / Update | URL | Why it matters |
|---|---|---|---|---|
| Anthropic, "How we built our multi-agent research system" | Engineering write-up | Published 2025-06-13 | https://www.anthropic.com/engineering/multi-agent-research-system | Strong production guidance on orchestrator-worker systems, delegation, evals, tool design, and observability. |
| Microsoft Research, "AutoGen: Enabling Next-Gen LLM Applications via Multi-Agent Conversation" | Research paper page | COLM 2024, August 2024 | https://www.microsoft.com/en-us/research/publication/autogen-enabling-next-gen-llm-applications-via-multi-agent-conversation-framework/ | Establishes the case for composing multiple agents with tools and human inputs. |
| AutoGen AgentChat docs | Official framework docs | Crawled 2026, current stable docs | https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/index.html | Useful for concrete design-pattern categories and built-in support for memory, logging, workflows, and teams. |
| AutoGen design patterns intro | Official framework docs | Crawled 2026, current stable docs | https://microsoft.github.io/autogen/stable/user-guide/core-user-guide/design-patterns/intro.html | Explains multi-agent design patterns as message protocols, with group chat and reflection as core examples. |
| AutoGen Human-in-the-Loop docs | Official framework docs | Crawled 2026 | https://microsoft.github.io/autogen/dev/user-guide/agentchat-user-guide/tutorial/human-in-the-loop.html | Useful for explicit team feedback loops during a run and between runs. |
| AutoGen Managing State docs | Official framework docs | Crawled 2026 | https://microsoft.github.io/autogen/dev/user-guide/agentchat-user-guide/tutorial/state.html | Useful for persistence and resuming team state. |
| AutoGen Tracing and Observability docs | Official framework docs | Crawled 2026 | https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/tracing.html | Useful for runtime tracing and debugging guidance. |
| LangChain / LangGraph Interrupts and HITL docs | Official framework docs | Crawled 2026 | https://docs.langchain.com/oss/python/langgraph/human-in-the-loop and https://docs.langchain.com/oss/python/langchain/human-in-the-loop | Useful for durable pause/resume, checkpointing, and explicit approve/edit/reject review flows. |

## External Evidence

### 1. Orchestrator-worker patterns work when task boundaries are explicit

Evidence:

- Anthropic describes an orchestrator-worker pattern where a lead agent plans, spawns specialized subagents, and synthesizes findings.
- Anthropic also says subagents need an objective, output format, tool guidance, and clear task boundaries.
- AutoGen frames multi-agent design patterns as message protocols and highlights group chat for task decomposition and reflection for robustness.

Team App implication:

- `Evidence`: Team App already has explicit Erasmus, Fenrus, and Worker roles, so its best next step is not deeper nesting by default.
- `Inference`: It should preserve visible role boundaries after launch by showing each agent's assignment, expected output, and current contract, not only status strings.

### 2. Multi-agent systems are best for parallelizable work, not every coding task

Evidence:

- Anthropic reports strong gains for breadth-first research tasks and explicitly warns that many coding tasks are not a great fit because they share context and have fewer truly parallelizable branches.
- Anthropic also emphasizes cost and token burn: multi-agent systems spend far more tokens than simpler chat interactions.

Team App implication:

- `Evidence`: Team App should avoid defaulting to maximum fan-out for every software task.
- `Inference`: The UI should make effort budgets and agent count visible, and it should bias toward fewer workers unless the task actually benefits from parallel branches.

### 3. Human feedback should be a first-class runtime mechanism, not a hidden convention

Evidence:

- AutoGen's HITL guidance distinguishes feedback during a run from feedback before the next run, and points to explicit team control via `UserProxyAgent`, termination, and resumed runs.
- LangGraph's HITL docs treat interrupt, saved state, and explicit approve/edit/reject decisions as the core review loop.
- LangGraph's interrupt docs emphasize checkpointed state and resumable execution via an explicit command.

Team App implication:

- `Evidence`: Team App already has paused states, trust prompts, connectivity handling, and pending resumes.
- `Inference`: magic chat phrases such as "resume" or "go on" are below the bar for a mature collaboration UI; they should become durable action cards or incident rows with explicit resume controls.

### 4. State persistence and resumability are part of the product, not just infrastructure

Evidence:

- Anthropic says the lead agent persists plan context because context windows can be truncated.
- AutoGen's state docs recommend saving and loading agent or team state for persistent sessions.
- LangGraph's interrupt model depends on saved state and durable thread identity so execution can pause safely and resume later.

Team App implication:

- `Evidence`: the app already tracks `pending_agent_resumes_`, automation artifacts, and run logs.
- `Inference`: it should promote this from hidden plumbing to a visible run ledger showing what was paused, why, and whether it was resumed, retried, or abandoned.

### 5. Observability is not optional in multi-agent systems

Evidence:

- Anthropic highlights observability and test cases as part of the fast iteration loop, and it stresses evaluation because multi-agent systems have emergent behavior.
- AutoGen exposes logging, tracing, and observability as first-class documentation areas.

Team App implication:

- `Evidence`: Team App already computes status, oversight, redirect counts, trust state, MCP state, and automation snapshots.
- `Inference`: it should add a human-readable incident and trace layer before adding more autonomy.

### 6. Reflection and review patterns fit Fenrus especially well

Evidence:

- AutoGen's design-pattern docs call out reflection as a standard pattern for robustness.
- Anthropic emphasizes that evaluation of agent outputs should be flexible and outcome-oriented rather than tied to one rigid execution path.

Team App implication:

- `Evidence`: Fenrus already exists as a review layer in the product model.
- `Inference`: Fenrus should have a clearer product role in the UI, with explicit review output, unresolved risks, and acceptance or revision state, instead of being just another chat speaker.

## Patterns That Fit Team App Well

1. Orchestrator-worker with explicit task contracts.
2. Reflection and reviewer stage with visible open risks.
3. Structured pause and resume plus trust approval flow.
4. Persisted state and resumable sessions.
5. Logging and traceability for operator confidence.
6. Bounded parallelism with visible effort budgets.

## Patterns That Should Be Used Carefully

1. Deep subworker nesting by default.
   - `Inference`: Team App should only go deeper when the parent worker can state a concrete, non-overlapping subtask.
2. Free-form command override as a primary workflow.
   - `Inference`: this is powerful for experts but too risky as a mainstream path.
3. Hidden runtime control through chat-only conventions.
   - `Inference`: acceptable for prototypes, weak for durable operations.

## Research Summary

The external research does not suggest changing Team App's overall model.
It suggests making the current model more legible, more resumable, and more observable.

The strongest fit is:

- keep the current Erasmus -> Fenrus -> Workers structure
- reduce ambiguity in assignment and state
- promote review, pause, resume, and trace flows to first-class UI objects
- separate advanced technical control from the default operator path
