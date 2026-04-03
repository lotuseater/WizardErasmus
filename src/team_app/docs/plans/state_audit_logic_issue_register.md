# Team App State Audit Logic Register

Date: 2026-04-03

This file is the curated tracked register for recurring Team App state-audit rules and confirmed logic defects.
Runtime app sessions write per-run findings to `state_audit_issues.md` inside the run artifact directory.
This tracked file is for durable engineering follow-up, not automatic runtime appends.

## Active Rule IDs

| Rule ID | Meaning | Expected recovery |
|---|---|---|
| `SA-STATUS-001` | Visible agent status disagrees with the underlying runtime state. | Recompute and rewrite the visible status from the authoritative review/process/subplan state. |
| `SA-REVIEW-001` | A completion-review record survived after the subject was already approved. | Drop the stale review state and keep the subject `done`. |
| `SA-REVIEW-002` | Approval is still pending but the required reviewer no longer has an active or pending turn. | Reconstruct the missing review turn and mark the subject `awaiting_review`. |
| `SA-RESTORE-001` | Duplicate recent-session lineage appeared in the recent restore list. | Rebuild the recent-session list and keep only the newest snapshot for each session lineage. |

## Current Expectations

- `done` means the result was reviewed and accepted.
- `awaiting_review` means execution finished but approval is still pending.
- `reviewing_subworkers` means a worker is actively reviewing completed subworker output.
- `supervising` means a leader or worker is supervising active child work, not reviewing a finished result.

## Known Follow-Up Areas

- Expand status-audit coverage if new impossible combinations appear in live sessions.
- Keep the runtime status reason strings aligned with any new worker or leader phases.
- Prefer event-driven supervision signals over increasing the periodic oversight cadence.
