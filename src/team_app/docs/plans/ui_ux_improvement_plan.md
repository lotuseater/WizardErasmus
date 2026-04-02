# Team App UI and UX Improvement Plan

Date: 2026-04-02

Inputs:

- `research/live_collaboration_and_runtime_recovery_ux.md`
- `research/team_app_internal_architecture_and_boundary_audit.md`
- `research/multi_agent_collaboration_patterns.md`

## Goal

Make the running team understandable without opening raw terminal output or remembering magic recovery phrases.

## Priority 0: Clarify blocked state and next action

### Change

Add a persistent runtime incident panel or banner that answers:

- what is blocked
- why it is blocked
- which agent is affected
- whether recovery is automatic, manual, or waiting on trust or network
- what action the user can take now

### Why

The app already tracks pause, trust, MCP, connectivity, and redirect state.
The problem is that this state is mostly visible only through chat lines and terse status tokens.

### Success criteria

- A user can identify the blocked agent and next action in under 10 seconds.
- Recovery guidance no longer depends on noticing one chat line.

## Priority 1: Replace magic chat recovery with explicit actions

### Change

Turn resume and approval flows into visible controls:

- `Resume worker`
- `Approve trust request`
- `Retry after connectivity restored`
- `Review launch error`

### Why

External HITL guidance consistently favors structured pause and resume flows over implicit text commands.

### Success criteria

- The app can display pending resume items as structured rows.
- Chat remains useful as narrative context, not the sole control surface.

## Priority 1: Show each agent's current assignment and latest meaningful update

### Change

For the selected agent, display:

- assignment or current objective
- latest supervisor revision, if any
- last meaningful output time
- current status reason, not only status word

### Why

The current tree is good at showing hierarchy but weak at showing contract and intent.
This is the fastest way to make multi-agent work legible.

### Success criteria

- A user can answer "what is this agent supposed to do right now?" without opening a long transcript.

## Priority 1: Separate conversation from system events

### Change

Split the current mixed leaders chat into:

- leader conversation
- system events and recovery log

### Why

System notices, trust prompts, oversight actions, and completion messages currently compete with real collaboration content.

### Success criteria

- Recovery and status events remain visible even in long conversations.
- Leader dialogue becomes easier to scan for plan quality and review quality.

## Priority 2: Improve terminal navigation for larger teams

### Change

Add grouping and attention markers for terminal tabs:

- leaders
- active workers
- paused or errored agents
- unread activity

Also update the terminal hint area to reflect the selected agent's live state.

### Why

The tab-per-agent model is workable for small runs but will get noisy as the app spawns more workers or subworkers.

### Success criteria

- Operators can jump directly to agents that need attention.
- Paused and errored sessions are visible without tab hunting.

## Priority 2: Add an in-progress summary view

### Change

Keep the final Summary tab, but add a `run so far` section during execution that shows:

- completed workers
- pending workers
- open risks from Fenrus
- active incidents
- most recent supervision changes

### Why

The current Summary tab becomes useful too late.
The app needs a live synthesis layer before completion.

### Success criteria

- Users can assess run health without reconstructing it from chat and terminals.

## Priority 3: Align wording across UI and docs

### Change

Bring `src/team_app/README.md` and UI labels back into sync:

- `Worker Output` versus `Agent Terminals`
- runtime instructions for replies, incidents, and summary usage

### Why

Terminology drift makes onboarding harder and weakens operator trust.

### Success criteria

- README walkthrough matches what the window actually shows.

## Recommended Delivery Order

1. Incident panel and structured resume actions.
2. Agent assignment and status-reason display.
3. Conversation versus system-event separation.
4. In-progress summary.
5. Terminal grouping and unread badges.
6. README and terminology cleanup.
