# Live Collaboration and Runtime Recovery UX Research

## Scope

This note covers only the Team App experience after execution starts:

- the agent tree
- Leaders Chat
- Agent Terminals
- Summary
- phase and status-bar messaging
- paused, stuck, error, trust, MCP, connectivity, and resume-needed states

It excludes pre-run setup controls and implementation-only refactors.

## Evidence Reviewed

Primary product files:

- `src/team_app/app_window.cpp`
- `src/team_app/app_window.h`
- `src/team_app/README.md`

Runtime surface checkpoints from the code:

- Top-level runtime tabs are `Leaders Chat`, `Agent Terminals`, and `Summary` in `app_window.cpp:1152-1241`.
- Tree selection drives terminal selection and can switch directly into the terminal tab in `app_window.cpp:1456-1475` and `app_window.cpp:1681-1686`.
- The status bar shows only three fields: primary phase, agent count/activity, and `MCP`/`Trust` state in `app_window.cpp:1244-1278` and `app_window.cpp:1783-1796`.
- Oversight is timer-driven and checks long-running or idle agents internally in `app_window.cpp:1757-1805` and `app_window.cpp:2209-2278`.
- Recovery depends on pending resume state, connectivity probes, and the hidden natural-language resume command in `app_window.cpp:2013-2103`, `app_window.cpp:1848-1852`, and `app_window.cpp:3016-3045`.
- Completion auto-builds and opens the Summary tab in `app_window.cpp:2714-2742`.

External research used to frame improvement ideas:

- Anthropic, `How we built our multi-agent research system` (published June 13, 2025): orchestrator-worker delegation, observability, resumability, and checkpointing guidance.
- Microsoft AutoGen docs, `Intro`: common multi-agent patterns and the value of explicit design patterns for collaboration.
- LangGraph interrupt and HITL guidance: explicit interrupts, structured resume points, and resumable human-in-the-loop workflows.

## Current Runtime Journey

### What the user can see today

Once a run starts, the app gives the user four main signals:

- A tree of leaders, workers, and subworkers with inline text statuses like `planning`, `working`, `supervising`, `synthesizing`, `paused`, `error`, `done`, and `complete` in `app_window.cpp:3184-3204`.
- A Leaders Chat transcript where leader replies, system notices, and user messages are mixed into one scrollback in `app_window.cpp:3076-3081`.
- An Agent Terminals view with one tab per visible agent and free-text input routing in `app_window.cpp:1434-1508`, `app_window.cpp:1667-1678`, and `app_window.cpp:1862-1876`.
- A three-part status bar showing phase, agent/session counts, and terse `MCP` / `Trust` tokens in `app_window.cpp:1244-1289` and `app_window.cpp:1783-1796`.

### What the system knows internally but does not surface well

The runtime already computes much richer health data than the UI exposes:

- Oversight prompts include per-agent `run_seconds`, `idle_seconds`, `redirects_without_progress`, status, and a recent transcript excerpt in `app_window.cpp:2157-2179`.
- The app tracks `pending_agent_resumes_`, network state, selected terminal, trust state, and per-agent statuses for automation snapshots in `app_window.h:213-219`, `app_window.cpp:2030-2103`, and `app_window.cpp:3709-3756`.
- The app keeps a run log and automation artifacts that preserve debugging context across failures in `app_window.cpp:3215-3331`.

This means the app is operationally smarter than it looks. The biggest UX gap is presentation, not total lack of runtime state.

## What Works Well

- The collaboration model is visible. Users can see leaders, workers, and subworkers as a live hierarchy instead of a single opaque transcript.
- Tree-to-terminal synchronization is strong. Clicking an agent takes the user to that agent's terminal path quickly in `app_window.cpp:1456-1475` and `app_window.cpp:1681-1686`.
- Supervisor intervention exists. Long-running or idle workers can be redirected or restarted instead of silently stalling in `app_window.cpp:2209-2349`.
- Recovery is not purely manual. The app stores failed prompts, monitors connectivity, and can auto-resume affected agents when the network returns in `app_window.cpp:2030-2103` and `app_window.cpp:3016-3045`.
- The final handoff is concrete. The Summary tab includes the task, worker results, Erasmus synthesis, Fenrus validation, and basic metrics in `app_window.cpp:2714-2742`.

## Runtime UX Gaps

### 1. The user can usually tell the broad phase, but not the exact reason a run is blocked

The primary status field shows only coarse phases such as `Planning phase`, `Execution phase`, `Synthesis phase`, `Validation phase`, and `Complete` in `app_window.cpp:2492`, `app_window.cpp:2670`, `app_window.cpp:2696`, and `app_window.cpp:2720`.

That helps with orientation, but it does not answer the critical runtime question:

- Which agent is blocked right now?
- Why is it blocked?
- Is the app waiting for the network, trust approval, a human reply, or a retry?
- What is the expected next step?

Today that answer is usually buried in chat lines or terminal text.

### 2. Recovery instructions are transient chat messages, not durable UI affordances

Examples:

- Manual resume is hidden behind natural language like `go on`, `continue`, or `resume` in `app_window.cpp:2013-2019`.
- If resume fails, the only feedback is a chat line saying no paused task was available in `app_window.cpp:2041-2045`.
- Connectivity loss and restoration are announced only as chat lines in `app_window.cpp:2095-2102`.
- Codex execution failures become system chat messages like `paused after a Codex failure` with a suggestion to type `go on` in `app_window.cpp:3032-3045`.

This is functional, but brittle. A user who misses the chat line can easily miss the only recovery instruction.

### 3. The tree shows raw statuses but does not explain them

The tree labels display `agent.label + " [" + status + "]"` in `app_window.cpp:3187-3194`.

That is enough for an experienced operator, but first-time runtime interpretation is weak:

- `supervising` and `synthesizing` are not self-explanatory.
- `paused` and `error` do not reveal whether recovery is automatic or manual.
- `waiting` can mean `not started yet`, `waiting for another agent`, or `eligible but idle`.
- There is no legend, severity icon, last-change timestamp, or `next action` column.

### 4. Oversight logic is sophisticated internally but invisible externally

The app can detect drift, long runtime, idle runtime, and repeated redirects without progress in `app_window.cpp:2209-2349`.

But the user does not see:

- why oversight triggered
- which threshold was crossed
- which supervisor is reviewing which worker
- whether a worker was redirected, stopped, or kept on `CONTINUE`
- whether the intervention improved anything

Instead, the user only gets scattered chat lines like `issued 1 supervisory correction(s)` or `supervision response was not actionable` in `app_window.cpp:2974-2991`.

### 5. Trust and MCP state are visible, but not user-friendly

The status bar shows terse tokens like `MCP: ready`, `missing_codex`, `missing_bridge`, `prompt_required`, or `denied` via `mcp_status_` and `trust_status_` in `app_window.cpp:1795-1796` and `app_window.cpp:3775-3883`.

Problems:

- These values are developer-facing, not user-facing.
- They do not explain impact.
- They do not always tell the user what to do next.
- The trust approval flow is a modal dialog or an automation-only pending state, but the main UI has no persistent explanation for a blocked trust decision in `app_window.cpp:3847-3883`.

### 6. README runtime guidance is behind the actual UI

The README still says `Worker Output` while the actual tab title is `Agent Terminals` in `README.md:11-13`, `README.md:35-37`, and `app_window.cpp:1161-1165`.

That mismatch matters because the runtime mental model changed:

- The UI is no longer only an output viewer.
- It is now a live terminal session router with terminal input and per-agent tabs.
- The README still teaches the older, simpler post-start journey.

### 7. Terminal navigation will become noisy as the team expands

Every visible agent becomes a terminal tab in `app_window.cpp:1434-1454`.

That scales poorly during a live run:

- leaders, workers, and subworkers all compete for the same tab strip
- there is no `active`, `blocked`, or `needs attention` grouping
- there are no badges for `paused`, `error`, or unread changes
- the terminal hint label stays generic instead of reflecting the selected agent's live state in `app_window.cpp:1212-1215`

### 8. Completion is strong, but in-progress summarization is weak

The Summary tab becomes useful only after validation completes in `app_window.cpp:2714-2742`.

During execution, synthesis, and validation there is no persistent `run so far` view that answers:

- what has already completed
- which workers have verified output
- which risks remain open
- whether the team is trending toward success or needs intervention

The user must infer that from mixed chat and terminals.

## Multi-Agent Collaboration Research Applied to Team App

### Explicit delegation should stay visible after launch

Anthropic's production write-up emphasizes that the orchestrator must give subagents clear task boundaries, output expectations, and effort budgets. Team App already does this well in prompts, but the UI does not keep those boundaries visible once the run is underway. The user sees statuses, not the current contract between agents.

Implication for Team App:

- show each agent's assignment and latest objective in the runtime UI
- show when a supervisor changed that objective
- make `what this agent is supposed to be doing now` visible without opening raw transcript text

### Resume points should be structured, not hidden in chat phrasing

LangGraph's interrupt model treats human intervention and resumption as first-class runtime states. Team App already stores resumable prompts internally, which is a strong base, but the actual UX still depends on noticing chat text and typing a magic phrase.

Implication for Team App:

- surface pending resume items as structured incidents
- show whether retry is automatic, manual, or blocked on trust/network
- give the user a clear button or action target for each pending resume

### Observability should help humans, not only supervisors and automation

Anthropic's production guidance stresses tracing, checkpoints, and understanding interaction patterns. Team App already has rich internal observability for supervisors and automation snapshots. The missing step is mirroring a small, curated slice of that state to the human operator.

Implication for Team App:

- surface idle time, redirect count, last meaningful output time, and pending resumes in the main window
- separate system events from leader conversation
- preserve recovery history somewhere durable in the UI

### Multi-agent patterns work best when the structure is legible

AutoGen's design-pattern guidance matches what Team App is already trying to do: orchestrator-worker planning, concurrent execution, and reflection/review. The UX should reinforce that structure with dedicated views instead of mixing everything into one transcript plus a raw tree.

Implication for Team App:

- make `plan`, `execute`, `supervise`, `synthesize`, and `validate` feel like explicit runtime modes
- keep the current tree, but add a clearer explanation layer around it

## Answers to the Core Questions

### Can a running user tell what is happening?

Partly.

They can usually tell the broad phase and inspect specific transcripts, but the app does not provide a compact `current situation` summary once multiple agents are active.

### Can a running user tell what is blocked?

Not reliably.

The app internally knows about paused runs, trust prompts, connectivity loss, and stalled workers, but blocked state is usually communicated only through chat lines and raw status strings.

### Can a running user tell what recovered?

Only if they happened to see the right chat message.

Recovery events like network restoration and resumed prompts are not pinned anywhere persistent.

### Can a running user tell what they should do next to keep the team moving?

Not consistently.

The app sometimes tells the user exactly what to do, but the instruction is often transient and phrased as a chat message instead of a dedicated action surface.

## Bottom Line

Team App already contains meaningful runtime orchestration, supervision, and recovery mechanics. The main weakness is not missing back-end logic. It is that the human operator sees too little of the system's runtime intent, blockage reason, and next-action guidance.

The highest-value runtime UX improvements are:

- a persistent runtime incident / next-action surface
- clearer blocked and recovered state presentation
- stronger agent-state semantics in the tree and terminal tabs
- a README and in-app model that consistently describe the live terminal workflow
- an in-progress summary layer, not only an end-of-run summary

## External Sources

- Anthropic, `How we built our multi-agent research system`: https://www.anthropic.com/engineering/multi-agent-research-system
- Microsoft AutoGen docs, `Intro`: https://microsoft.github.io/autogen/stable/user-guide/core-user-guide/design-patterns/intro.html
- LangGraph interrupts docs: https://docs.langchain.com/oss/javascript/langgraph/interrupts
