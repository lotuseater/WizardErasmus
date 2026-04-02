# Live Collaboration and Runtime Recovery UX Plan

## Goal

Make the post-start Team App experience answer four questions at a glance:

1. What is happening right now?
2. What is blocked or risky?
3. What recovered or changed recently?
4. What should I do next, if anything?

This plan stays within runtime UX and recovery behavior. It does not redesign pre-run setup or take on broad implementation refactors.

## Product Outcomes

Success means a running user can:

- identify the current phase without opening chat logs
- spot the exact agent that needs attention
- understand whether the app is waiting on itself, the network, trust, MCP, or the user
- recover a paused run without memorizing chat commands
- see what just changed and whether the run is improving

## Priority Order

### P0. Add a persistent runtime health and next-action strip

Why first:

- The current system already computes the needed state.
- The missing piece is persistent presentation.
- This gives the biggest clarity gain without changing orchestration logic.

Deliverables:

- Add a runtime banner above the tab content or above the status bar.
- Show one primary status sentence such as:
  - `Worker 2 paused after Codex failure`
  - `Waiting for trust approval for <project>`
  - `Network offline, 2 prompts queued for retry`
  - `Fenrus reviewing Erasmus synthesis`
- Show one explicit next action such as:
  - `Retry now`
  - `Approve trust`
  - `Open blocked agent terminal`
  - `No action needed; auto-retry when online`
- Show whether recovery is automatic or manual.

Data sources already available:

- `phase_`
- `pending_agent_resumes_`
- `network_available_`
- `mcp_status_`
- `trust_status_`
- selected agent and agent statuses

Acceptance checks:

- A paused Codex failure is visible even if the user never looks at chat.
- Trust-blocked and MCP-blocked states are understandable without reading raw status tokens.
- The user never has to guess whether the app will auto-recover or needs manual intervention.

### P1. Make agent state legible in the tree

Why next:

- The tree is already the runtime spine of the app.
- Improving its semantics reduces tab and chat hunting.

Deliverables:

- Replace raw bracketed statuses with stronger presentation:
  - icon or color severity
  - short explanation tooltip or side detail
  - `needs action` / `auto-retrying` / `waiting on leader` style states
- Highlight the most recently changed agent.
- Mark agents with unread terminal output or new supervisor directives.
- Preserve current hierarchy, but add optional filters:
  - `All`
  - `Active`
  - `Needs attention`

Acceptance checks:

- A user can identify the blocked agent from the tree alone.
- `paused`, `error`, `supervising`, and `synthesizing` are distinguishable without prior project knowledge.

### P1. Turn recovery from chat syntax into explicit controls

Why:

- `go on` works, but it is hidden and fragile.

Deliverables:

- Add a visible `Resume` / `Retry` action tied to the blocked agent or incident strip.
- Show the blocked prompt reason when available.
- Support agent-specific retry when more than one pending resume exists.
- Keep natural-language resume in chat as a fallback, not the primary path.

Acceptance checks:

- The user can resume a paused agent without typing a hidden phrase.
- When no paused task exists, the UI says so near the action, not only in chat history.

### P1. Expose oversight and supervision in a human-readable way

Why:

- The system already supervises agents using rich runtime data.
- Users should not have to infer whether the app is correcting drift.

Deliverables:

- Add a lightweight supervision feed or event lane.
- Show events such as:
  - `Erasmus redirected Worker 1`
  - `Worker 2 exceeded idle threshold`
  - `Fenrus kept current workers on CONTINUE`
- When a redirect happens, show the affected agent's updated objective.
- Show simple reasons like `idle too long` or `repeated redirects without progress` instead of only free-form chat commentary.

Acceptance checks:

- Users can tell what changed because of supervision.
- Users can tell whether the run is self-correcting or spiraling.

### P2. Improve terminal navigation for live multi-agent work

Why:

- One tab per agent is workable now, but will get noisy as deeper hierarchies appear.

Deliverables:

- Add badges on terminal tabs for `active`, `paused`, `error`, or `done`.
- Group or pin `needs attention` agents first.
- Update the terminal hint/header to show the selected agent's live status and role.
- Consider a split mode:
  - selected transcript
  - compact metadata pane with assignment, status, last completion, and latest supervisor note

Acceptance checks:

- A user can jump from incident to the correct terminal in one step.
- A large number of subworkers does not make the terminal tab strip unusable.

### P2. Add an in-progress summary view

Why:

- The final Summary is strong, but there is no mid-run equivalent.

Deliverables:

- Add a live summary panel or a fourth runtime subview.
- Include:
  - completed agents
  - current blockers
  - latest verified outputs
  - open risks from Fenrus or supervisors
- Refresh it on phase changes and agent completions.

Acceptance checks:

- A user returning to the app mid-run can understand progress in under 30 seconds.

### P2. Fix runtime documentation and naming drift

Why:

- The README still describes `Worker Output`, while the actual UI is `Agent Terminals`.

Deliverables:

- Update README runtime flow to match the live UI.
- Document paused / retry / trust / MCP states explicitly.
- Document that tree selection changes the current terminal target.
- Document the fallback chat-based resume command only as a secondary path.

Acceptance checks:

- A new reader can match README terminology to the actual runtime window.

## Suggested Delivery Sequence

### Phase 1: Clarity without orchestration changes

- Runtime incident strip
- Better tree state presentation
- README runtime terminology fix

### Phase 2: Recovery and supervision UX

- Explicit retry / resume controls
- Supervision event feed
- Better trust and MCP messaging

### Phase 3: Dense-run usability

- Terminal tab badges and grouping
- In-progress summary
- richer `what changed recently` history

## Verification Plan

Each change should be checked against concrete runtime scenarios:

1. Healthy run:
   - user can identify phase, active agents, and recent progress quickly
2. Network loss during execution:
   - UI shows offline state and auto-retry expectation
3. Codex failure with resumable prompt:
   - blocked agent, reason, and recovery action are obvious
4. Trust prompt required:
   - user sees the project path, the block reason, and the approval action
5. Oversight redirect:
   - user sees which supervisor intervened, on whom, and why
6. Run completion:
   - user can distinguish completed work from remaining notes or validation concerns

## Answer to the Core Question

After these changes, the app should make the runtime state legible without requiring the user to reconstruct it from mixed chat and terminal text. The target is not more raw detail everywhere. The target is a small set of durable runtime cues that make blockage, recovery, and next action obvious.

## External References

- Anthropic, `How we built our multi-agent research system`: https://www.anthropic.com/engineering/multi-agent-research-system
- Microsoft AutoGen docs, `Intro`: https://microsoft.github.io/autogen/stable/user-guide/core-user-guide/design-patterns/intro.html
- LangGraph interrupts docs: https://docs.langchain.com/oss/javascript/langgraph/interrupts
