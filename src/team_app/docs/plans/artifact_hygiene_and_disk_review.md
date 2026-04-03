# Team App Artifact Hygiene and Disk Review

Date: 2026-04-03

## Classification

### Intentional durable runtime state

- `wizard_state.db`
- `.wizard_project_graph.db`
- `.wizard_erasmus.sqlite`

These files are part of the current product design and are not treated as scratch artifacts in this pass.

### Build outputs

- `build/`
- `build_verify_msvc/`

These directories are expected to be large and should be handled as build-tree lifecycle decisions, not Team App runtime cleanup.

### Scratch or generated Team App artifacts

- transient automation files such as `_auto_*`, `_wp_*`, `_wr_*`
- run artifact folders under `%LOCALAPPDATA%/wizard_team_app/runs` or the configured test artifact root
- fake backend state and capture files used by `src/team_app/test_team_app.py`
- temporary `TEAM_PLAN.md` or one-off output files created by tests when the target path is the repo root

## Current Policy

- Runtime scratch belongs under the configured temp or run-artifact roots, not the repo root.
- Tests should create output files under their per-test artifact root unless a test is explicitly validating writes to a target project repo.
- Startup may prune stale empty artifact directories, but it should not delete durable DBs or active run logs.
- Run-artifact cleanup stays conservative: keep logs when a run had errors, pending resumes, or an abnormal shutdown.
