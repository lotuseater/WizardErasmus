# Team App Cross-Cutting Improvement Backlog

Date: 2026-04-02

This backlog merges:

- existing runtime UX research
- internal architecture findings
- external multi-agent collaboration research

## Prioritized Backlog

| Priority | Improvement | Impact | Effort | Why now |
|---|---|---|---|---|
| P0 | Add a persistent incident panel for blocked, paused, trust, network, and MCP states | High | Medium | The runtime already knows this state; users still have to infer it from chat and raw statuses. |
| P0 | Replace chat-only resume conventions with explicit resume and approval actions | High | Medium | Hidden control phrases are below the bar for a multi-agent operator UI. |
| P0 | Publish a launch-surface and JSON-boundary contract doc set | High | Low | The repo already mixes runtime, bridge, and test launch paths. Documentation debt is the cheapest risk to reduce first. |
| P1 | Show per-agent assignment, latest meaningful update, and status reason | High | Medium | Team App's collaboration model is strong, but the current UI hides the active contract between agents. |
| P1 | Separate leader conversation from system and recovery events | High | Medium | Mixed streams make it harder to supervise or recover quickly. |
| P1 | Make structured launcher settings the default and keep raw command override as advanced mode | High | Medium | Better safety, supportability, and operator trust. |
| P1 | Define typed schemas for `project_scanner.py`, codex event streams, and automation payloads | High | Medium | Current dynamic parsing is fast to build but costly to maintain. |
| P2 | Add a live `run so far` summary before final completion | Medium | Medium | The current Summary tab is useful too late. |
| P2 | Add trace or incident IDs for redirects, pauses, resumes, trust prompts, and bridge repair | Medium | Medium | This improves support, debugging, and operator confidence. |
| P2 | Surface local-model preprocessing and fallback decisions | Medium | Low | Hidden optimization behavior weakens trust and slows diagnosis. |
| P3 | Improve terminal tab grouping, badges, and unread or attention markers | Medium | Medium | Needed before deeper multi-agent nesting becomes a normal path. |
| P3 | Align README wording with the current UI and runtime flow | Low | Low | Small change, high clarity payoff for onboarding. |

## Recommended First Slice

If the goal is maximum value with limited implementation time, start here:

1. Incident panel plus explicit resume and trust actions.
2. Launch-surface and JSON-contract documentation.
3. Per-agent assignment and status-reason display.
4. Conversation versus system-event separation.

## Evidence Map

- Runtime UX findings: `research/live_collaboration_and_runtime_recovery_ux.md`
- Internal boundary findings: `research/team_app_internal_architecture_and_boundary_audit.md`
- External research: `research/multi_agent_collaboration_patterns.md`

## What Not To Do First

- Do not increase default agent nesting depth before the current runtime is easier to supervise.
- Do not add more autonomy before blocked state, trust state, and resume state are explicit in the UI.
- Do not treat free-form launcher override as the primary user path.

## Added P0 Item From Supervision

Add explicit Security Governor coverage and operator-facing verdict explanations.
This should sit alongside the incident panel and launch-surface docs because it closes a real safety gap, not a cosmetic one.
