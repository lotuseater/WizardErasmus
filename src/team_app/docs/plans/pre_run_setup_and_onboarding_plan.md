# Pre-Run Setup And Onboarding Improvement Plan

Date: 2026-04-02
Scope: pre-execution setup, onboarding, and safe-start flow only

## Goal

Make the first run understandable and safe without requiring hidden knowledge about Codex, trust prompts, legacy launchers, or internal command flags.

## Success criteria

After this plan is implemented, a first-time user should be able to:

1. Launch the app and identify the recommended path in under 30 seconds.
2. Understand which settings are optional versus advanced.
3. Know what `Dangerous mode` or its replacement actually does before enabling it.
4. See launcher readiness and project trust status before pressing `Go`.
5. Complete a safe first run by following either the UI or the README alone.

## Non-goals

- Runtime recovery and paused/error UX after execution begins
- Agent tree, chat, summary, or post-start collaboration surfaces
- Theme/system refactors that do not change pre-run understanding

## Priority order

### Phase 1: Fix the words before changing the workflow

This is the fastest way to reduce hidden knowledge.

Changes:

- Rewrite the README run section into:
  - `Prerequisites`
  - `Recommended first run`
  - `What each setup control means`
  - `What happens the first time Codex runs`
  - `Common setup failures`
- Add a short onboarding panel or banner in the app header with:
  - recommended launcher
  - recommended safe mode
  - one-sentence explanation of first-run trust
- Add a task prompt placeholder with one concrete example task.
- Replace vague helper copy with consequence-focused helper copy.

Examples of better copy direction:

- `Launcher` -> `Runner`
- `Dangerous mode` -> `Full access (no approvals or sandbox)`
- `Command Override` -> `Custom launch command (advanced)`

Acceptance check:

- A new user can explain what each visible control is for without opening the code.
- The README contains a complete safe-first-run path.

### Phase 2: Replace the dangerous checkbox with an explicit execution policy

The current boolean is too opaque for a major safety decision.

Changes:

- Replace `Dangerous mode` with a mode selector such as:
  - `Safe review (recommended)`
  - `Auto edit`
  - `Full access`
- Show one-line descriptions under the selector.
- Keep `Full access` behind an explicit confirmation.
- Default to the safest useful mode, not the most permissive mode.

Mapping direction:

- Codex:
  - safe review -> approval-based mode
  - auto edit -> automatic edits with command review
  - full access -> current dangerous path
- Claude path:
  - mirror Claude Code terminology where possible instead of inventing different concepts

Acceptance check:

- Users can choose a safety level without needing to know command-line flags.
- No high-risk mode is enabled silently by default.

### Phase 3: Add a preflight readiness strip before `Go`

The app already knows how to check many prerequisites. It should expose that knowledge proactively.

Changes:

- Add preflight indicators for:
  - selected launcher available
  - authentication/config present if detectable
  - MCP bridge ready when required
  - project trust status
  - target project path detected or missing
- Run those checks on app start and whenever launcher settings change.
- Turn current `not_checked` status into user-facing states:
  - `Ready`
  - `Needs setup`
  - `Needs trust`
  - `Using advanced override`
- Provide direct next-step text next to each failing check.

Acceptance check:

- A user can see why `Go` is risky or blocked before starting a run.
- Missing Codex or missing trust is presented as setup guidance, not as a runtime surprise.

### Phase 4: Reorder the toolbar around the task, not the transport

The screen should teach the work model first and the transport model second.

Changes:

- Keep the task prompt and `Go` in the primary row.
- Move model override and custom command into an `Advanced` disclosure panel.
- Keep only the recommended runner and safety policy visible by default.
- Add a compact pre-run summary card near `Go`:
  - runner
  - safety policy
  - detected project path
  - whether trust will be requested

Acceptance check:

- A first-time user can ignore advanced settings and still launch correctly.
- Advanced users can still find the overrides in one click.

### Phase 5: Create a guided first-run path

The app should acknowledge that the first launch is different from the tenth.

Changes:

- Show a first-run checklist until the user completes a successful run:
  - enter task
  - confirm runner
  - review safety mode
  - confirm trust if prompted
  - watch planning begin
- Add starter tasks users can click into the prompt.
- If the selected launcher is Codex and trust is not yet granted, show a preview note before `Go`.

Acceptance check:

- Users are not surprised by the trust dialog.
- The first run feels guided rather than exploratory.

## Recommended implementation order

1. README rewrite and inline helper-copy changes
2. execution-policy redesign
3. readiness strip and preflight checks
4. advanced-settings disclosure
5. first-run checklist and starter tasks

## File-level touchpoints for a future implementation

- `src/team_app/README.md`
- `src/team_app/app_window.cpp`
- `src/team_app/app_window.h`
- `src/team_app/resources.h` if control IDs or layout need expansion

## Risks and tradeoffs

1. Adding more inline copy can clutter the toolbar.
- Mitigation: keep the primary row simple and move advanced guidance into an expandable panel.

2. Preflight checks can create false confidence if they overclaim readiness.
- Mitigation: label checks narrowly, for example `Codex found` instead of `Codex fully configured` unless that is explicitly verified.

3. Aligning Codex and Claude safety language may require some launcher-specific nuance.
- Mitigation: use a shared top-level safety model with launcher-specific help text underneath.

## What should happen first

If only one improvement ships first, it should be this:

- change the current default from implicit full-access behavior to an explicitly recommended safe mode, and explain that choice in both the UI and the README

That single change would remove the largest hidden-risk gap in the current first-run experience.

