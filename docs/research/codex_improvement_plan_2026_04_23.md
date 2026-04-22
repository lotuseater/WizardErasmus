# Codex Improvement Plan — 2026-04-23

## Goal

Improve Codex session handling, cache observability, token efficiency, and long
conversation behavior with a wrapper-first approach that preserves the stock
runtime as the source of truth wherever possible.

Success means:

- older sessions list quickly
- resumed long sessions consume fewer replay tokens
- large tool and shell outputs stop bloating model-visible history
- cache, token, and compaction state become inspectable from wrapper commands
- the launcher remains easy to roll back after upstream Codex updates

## Current Leverage Points

- existing system wrapper chain already fronts `codex.exe`
- current patched-binary path is already versioned and launcher-controlled
- app-server exposes:
  - `thread/tokenUsage/updated`
  - `cachedInputTokens`
  - `thread/compact/start`
  - `thread/compacted`
  - thread start, resume, fork, and list operations
- local state already contains:
  - `state_5.sqlite`
  - `session_index.jsonl`
  - `models_cache.json`
  - `logs_2.sqlite`

## Planned Changes

### Phase 1: Wrapper-side diagnostics and compact-resume support

- add session diagnostics commands on top of the current wrapper:
  - session sources and index status
  - token usage summary
  - compaction history summary
  - model metadata summary
- add a fast external session browser based on:
  - `state_5.sqlite`
  - `session_index.jsonl`
  - rollout metadata
- add per-thread compact summary sidecars for long sessions
- add large-output distillation so long shell or tool results are stored on disk
  while only compact summaries become model-visible

### Phase 2: Token-saving launch behavior

- add wrapper profiles:
  - `full`
  - `compact`
  - `minimal`
  - `long-session`
- in compact and long-session modes:
  - prefer summarized resume for older threads
  - prefer external sidecar summaries over raw replay
  - emit wrapper-visible token telemetry from app-server notifications
- keep full local history intact; only optimize the model-visible path

### Phase 3: Native patch fallback

- patch native `resume` and `fork` picker behavior only if wrapper-side fast
  browsing is not enough
- patch native hidden replay or compaction defaults only if wrapper-side compact
  resume still leaves a large token burn
- any native patch must be:
  - versioned
  - reproducible
  - rebuildable against updated upstream versions

## Public Interfaces

- additive wrapper commands:
  - `codex sessions`
  - `codex diag resume`
  - `codex diag tokens`
  - `codex diag cache`
- profile selection:
  - `--profile full`
  - `--profile compact`
  - `--profile minimal`
  - `--profile long-session`
- sidecar artifacts:
  - session summary index
  - per-session compact summaries
  - token and compaction telemetry snapshots

## Test Plan

- verify the wrapper-disabled path still behaves like stock Codex
- measure recent and old-session listing latency before and after wrapper changes
- verify long-session resume reduces model-visible replay size
- verify `cachedInputTokens` and compaction events are surfaced correctly
- verify raw rollout history remains intact after compact resume
- verify patched-binary fallback can be reapplied to a new upstream version

## Patch Persistence And Rollback

- save original and patched hashes for every patched Codex binary
- save a deterministic patch script and verification script
- keep the launcher pointed at a stable versioned patched-copy path
- only switch launcher target after:
  - patch verification
  - smoke verification
  - rollback backup

## Assumptions

- wrapper-first improvements are preferred over native patching whenever the
  native UX is not a hard requirement
- full local history remains the archive of truth
- native patching is justified only for resume-picker UX and hidden replay or
  compaction behavior that wrappers cannot steer cleanly
