# Review Wait vs Stuck Threshold

## Scope

This note captures one live-state interpretation gap found in the Team App run artifacts on 2026-04-03.
It is limited to distinguishing expected review or revision wait from a genuinely stuck lane.

## Live Evidence

### Expected review flow: done child, unfinished parent

- Live PID `11424`
- Run artifact dir: `C:\Users\Oleh\AppData\Local\wizard_team_app\runs\_auto_11424_20260403_191027_438`
- `session_restore.json` saved at `20260403_211236_597`
- `worker_finished` includes `worker-1-subworker-3`
- `completion_review_states["worker-1"]` still exists with:
  - `primary_reviewer = "erasmus"`
  - `review_round = 3`
  - `primary_review_complete = false`
- `state_audit_issues.md` appended `SA-STATUS-001` corrections at `21:12:26`, `21:12:30`, `21:12:35`, and `21:12:38`, including:
  - `worker-1` corrected to `awaiting_review`
  - reason: `waiting for erasmus to approve the completed result`

This is not, by itself, a stuck condition.
It shows a normal cross-agent state: a subworker can already be `done` while its parent worker is still waiting for its own approval.

### Expected revision flow: reviewed child waiting on resume

- Live PID `22284`
- Run artifact dir: `C:\Users\Oleh\AppData\Local\wizard_team_app\runs\_auto_22284_20260403_194546_377`
- `session_restore.json` saved at `20260403_211231_581`
- `completion_review_states["worker-1-subworker-3"]` shows:
  - `primary_review_complete = true`
  - `primary_wants_revision = true`
  - `primary_reviewer = "worker-1"`
- `pending_agent_resumes` still contains `worker-1-subworker-3`
- The same snapshot also keeps parent `worker-1` in `completion_review_states`
- `state_audit_issues.md` only shows `SA-STATUS-001` corrections for the parent worker, for example:
  - `worker-1` corrected from `planning` or `reviewing_subworkers` to `awaiting_review`

This is also not enough, by itself, to call the lane stuck.
It is a revision loop: the subworker review is complete, revision was requested, and a resume is pending.

## Gap

Current source docs mention blocked or recovery states and mention `pending_agent_resumes_`, while the state-audit register defines `done`, `awaiting_review`, and `reviewing_subworkers`.
What is missing is the explicit threshold:

- `done child + unfinished parent` is expected when the child was already accepted but the parent is still in its own review flow
- `review complete + wants revision + pending resume` is expected revision flow, not a stuck verdict on its own

Without that rule, a live lane can look suspicious even when the persisted state matches normal review or revision sequencing.

## Proposed Missing Audit Rule

Add one follow-up rule to the tracked state-audit register:

- `SA-RESUME-001`: when a subject has a completed review with `primary_wants_revision = true` or `secondary_wants_revision = true`, require a matching `pending_agent_resumes` entry and treat the lane as expected revision flow

Escalate from expected revision flow to `recovery-needed` or `likely stuck` only when the same subject also shows one of these persisted signals across successive snapshots:

- repeated `Recovered Blocked Critical Turn` entries without a change in review or resume ownership
- a lingering `pending_agent_resumes` entry with no corresponding reviewer or supervisor able to advance it
- stale saved state that stops moving while the PID is still live
