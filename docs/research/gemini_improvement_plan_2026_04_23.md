# Gemini Improvement Plan — 2026-04-23

## Goal

Improve Gemini session restore, context compression, token saving, and
diagnostics using wrapper and config management first, with bundled-JS patching
only as a fallback.

Success means:

- long sessions keep working without replaying excessive raw history
- checkpointing and compression settings are applied consistently
- large tool output is truncated or distilled before it pollutes history
- wrapper diagnostics explain effective token and context budgets

## Current Leverage Points

- active `gemini` launch already goes through `gemini.ps1`
- runtime is a bundled Node application, not a native PE
- local settings expose relevant controls:
  - `historyWindow.maxTokens`
  - `retainedTokens`
  - per-turn token budgets
  - `truncateToolOutputThreshold`
  - checkpointing
- local state already exposes:
  - `.gemini/history`
  - `.gemini/tmp`
  - `projects.json`
  - `settings.json`

## Planned Changes

### Phase 1: Wrapper and settings management

- add a repo-owned Gemini wrapper in front of `gemini.ps1`
- manage profile-based settings:
  - `full`
  - `compact`
  - `minimal`
  - `long-session`
- for compact and long-session modes:
  - set history compression thresholds
  - set retained token budgets
  - enable checkpointing
  - set tool-output truncation thresholds
- add session diagnostics over `.gemini/history`, `.gemini/tmp`, and
  `projects.json`

### Phase 2: Resume and output distillation

- generate compact per-session summaries for long or stale sessions
- keep raw history and checkpoints on disk
- inject compact summaries into resumed sessions instead of replaying large raw
  state where possible
- distill oversized tool output into compact summaries plus disk references

### Phase 3: Bundle-patch fallback

- only if wrapper-managed settings are not enough
- candidate targets:
  - built-in compression defaults
  - retained token budgets
  - checkpointing defaults
  - built-in diagnostics visibility

## Public Interfaces

- additive wrapper commands:
  - `gemini diag sessions`
  - `gemini diag tokens`
  - `gemini diag config`
- profile selection:
  - `--profile full`
  - `--profile compact`
  - `--profile minimal`
  - `--profile long-session`
- sidecars:
  - compact session summaries
  - token-budget snapshots
  - large-output sidecars

## Test Plan

- verify wrapper-disabled path behaves like stock Gemini
- verify settings changes apply per profile and are visible in effective config
- verify checkpointing and compression reduce replay on long sessions
- verify large tool outputs are truncated or distilled as intended
- verify session resume still works after summary and cleanup logic
- if bundle patching is used, verify patch reapplication on a newer npm version

## Patch Persistence And Rollback

- save a patch pack for any bundle edit:
  - upstream version
  - upstream hash
  - patched hash
  - rewrite script
  - verify script
  - pre/post snippet or textual diff
- prefer anchor-based rewrites over static offsets
- keep wrapper-based settings management working even when no bundle patch is
  applied

## Assumptions

- wrapper and config management should deliver most of the value
- bundle patching is acceptable only when wrapper-managed defaults cannot reach
  the required runtime behavior
- raw session history remains intact
