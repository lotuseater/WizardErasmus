# Team App Live Session Observation 2026-04-22

## Scope

Observed real Team App restore sessions from:

- `C:\Users\Oleh\AppData\Local\wizard_team_app\runs\session_auto_console_7592_console_19528_20260422_071713\session_restore.json`
- `C:\Users\Oleh\AppData\Local\wizard_team_app\runs\session_auto_console_14764_console_13788_20260422_071748\session_restore.json`

The goal was to verify suspicious live states, fix any restore/state bugs found, rebuild, and restore the same sessions again.

## Findings

### 1. Archived `complete` run was actually unfinished

The OpenMythos session had been persisted as `phase=complete`, but the saved validation text was not a real passing verdict.

Observed bad shape before the fix:

- `validation_result` or reviewer transcript contained only interim review prose.
- no explicit `VERDICT: PASS` or `VERDICT: PASS WITH NOTES`
- `FOLLOW_UP: NONE` could still be present, which was not sufficient evidence of completion
- the run had previously been allowed to collapse to `complete` anyway

This matched the user-visible symptom:

- both leaders looked complete
- summary/result still read like unfinished work

### 2. Supervising leaders could show stale `turn complete` transcripts while worker work continued

In the SlavaTask restore lane, the real execution state was still valid:

- `worker-1` remained `working`
- Erasmus and Fenrus were `supervising`

But the leader terminals could still show the last completed leader transcript, which made the session look idle unless the state/meta text was read carefully.

## Fixes

### Validation/restore correctness

Changed restore normalization so archived validation is considered complete only when it contains an explicit passing verdict.

Current contract:

- `VERDICT: PASS`
- `VERDICT: PASS WITH NOTES`

Anything else is treated as non-passing for restore/recovery purposes, including:

- plain review prose
- quoted or narrative mentions of approval
- incomplete reviewer notes with `FOLLOW_UP: NONE`

Concrete behavior after the fix:

- restored runs with non-explicit validation no longer stay `complete`
- they reopen into active rework
- simple mode reopens to `Phase::Execution`
- the executor is resumed again instead of preserving a false completed state

### Direct GUI validation path

Aligned the direct GUI validation parser with the same explicit-verdict contract so non-console paths do not silently treat vague wording like `approved` or `validated` as a pass.

### Supervising-terminal clarity

Kept the earlier GUI terminal-meta clarification:

- when a leader is supervising and only a historical leader transcript is available, the UI explains that the displayed leader transcript is the last completed one while worker lanes continue

## Verification

### Focused automated coverage

Passed:

- `wizard_tests.exe --gtest_filter="SessionRestoreServiceTest.*Validation*:ConsoleShellTest.RestoreSessionFromPathReopens*:ValidationHelpersTest.*"`

Key added/updated coverage:

- archived completed run reopens when reviewer transcript has no explicit pass verdict
- archived completed run reopens when stored `validation_result` has no explicit pass verdict
- explicit `VERDICT: PASS` still normalizes to complete and preserves follow-up extraction

### Real restored sessions after rebuild

Rebuilt:

- `wizard_team_app.exe`
- `wizard_team_app_console.exe`

Restored again into fresh live sessions:

- OpenMythos restore:
  - GUI PID `19476`
  - console PID `25588`
  - restored state now reports `phase=execution`
  - tree agents now persist as:
    - `erasmus=working`
    - `fenrus=supervising`

- SlavaTask restore:
  - GUI PID `16304`
  - console PID `25676`
  - restored state now reports `phase=execution`
  - tree agents now persist as:
    - `erasmus=supervising`
    - `fenrus=supervising`
    - `worker-1=working`

This is the main real-session confirmation that the false-complete restore defect is fixed.

## Remaining caution

The supervising-terminal situation is now less misleading, but it is still fundamentally a historical transcript view when the selected leader has no live terminal stream. The workflow state is correct after restore; the remaining risk is mostly interpretation clarity, not phase/status corruption.
