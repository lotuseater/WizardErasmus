# Claude Improvement Plan — 2026-04-23

## Goal

Improve Claude caching and token saving as much as possible without sacrificing
session correctness, using wrapper and hook integration first and native binary
patching only as a fallback.

Success means:

- repeated tool usage hits the local cache more often
- resumed long sessions replay less raw context
- prompt-cache reuse improves in suitable modes
- large outputs stop re-entering the conversation as full raw content
- Claude direct CLI and VS Code extension launches can both use the same
  repo-owned integration path

## Current Leverage Points

- active standalone `claude.exe` is the main runtime
- VS Code exposes `claudeCode.claudeProcessWrapper`
- local state already exposes rich signals:
  - `.claude/cache/tool_cache.sqlite`
  - `.claude.json` cache and token counters
  - `.claude/projects/.../*.jsonl`
  - `.claude/sessions`
  - `.claude/history.jsonl`
- existing repo hooks already support Claude PreToolUse and PostToolUse
- existing cache code already selects `~/.claude/cache` automatically in Claude
  context

## Planned Changes

### Stage A: Wrapper-first maximum gains

- add a repo-owned Claude launcher that wraps the real `claude.exe`
- support profile-driven launch modes:
  - `full`
  - `compact`
  - `minimal`
  - `long-session`
- apply cache-friendly defaults by profile:
  - `--exclude-dynamic-system-prompt-sections` where prompt-cache reuse matters
  - `--bare` for minimal and automation-like modes
- install or sync Claude hooks in `~/.claude/settings.json` for:
  - PreToolUse cache short-circuit
  - PostToolUse cache population
  - PostToolUse invalidation
  - large-output distillation
  - pre-compact summary generation
- add pre-resume and pre-continue session distillation:
  - read `.claude/projects/.../*.jsonl`
  - read `.claude/sessions`
  - read `.claude/history.jsonl`
  - generate compact sidecars for long sessions
- add wrapper diagnostics:
  - cache hits and misses
  - cache-read vs cache-create tokens
  - sessions at compaction risk
  - large-output churn

### Stage B: Aggressive token-saving behavior

- store large raw tool output outside model-visible history
- inject compact summaries plus references instead of raw repeated output
- detect pathological same-file re-read patterns and steer toward outlines or
  slices instead of full re-reads
- prefer compact resume for older or larger sessions while preserving the full
  transcript on disk
- add periodic summary sidecars for long-running conversations so resume does
  not depend on replaying the entire transcript

### Stage C: Native patch fallback

- only if wrapper and hook changes still leave a measurable high-cost replay
  path
- candidate native targets:
  - hidden rolling-compaction defaults
  - native resume browser handling of long sessions
  - internal prompt/cache heuristics that flags and hooks cannot influence
- no native patching without a deterministic patch pack and update-reapply path

## Public Interfaces

- additive launcher commands:
  - `claude diag cache`
  - `claude diag tokens`
  - `claude diag sessions`
- profile selection:
  - `--profile full`
  - `--profile compact`
  - `--profile minimal`
  - `--profile long-session`
- sidecar artifacts:
  - compact session summaries
  - large-output sidecars
  - cache and token telemetry snapshots

## Test Plan

- verify direct CLI launch through the wrapper still works for:
  - interactive mode
  - `--print`
  - `--continue`
  - `--resume`
- verify the VS Code extension can launch through the same wrapper path via
  `claudeCode.claudeProcessWrapper`
- verify cache hooks increase `tool_cache` hits on repeated deterministic calls
- verify `cacheReadInputTokens` rises relative to repeated runs on the same
  session pattern
- verify large raw outputs are preserved on disk but reduced in model-visible
  context
- verify resumed long sessions use compact sidecars without breaking correctness
- if native fallback is used, verify patch reapplication on a newer Claude build

## Patch Persistence And Rollback

- save a patch pack for every native fallback patch:
  - upstream hash
  - patched hash
  - patch manifest
  - apply script
  - verify script
- keep wrapper-first behavior functioning even with no native patch applied
- treat native patching as optional and rollbackable at all times

## Assumptions

- maximum practical gains should come from wrapper, hooks, and sidecars before
  touching the Claude binary
- full local transcript history stays intact
- the same wrapper design should serve both direct CLI use and VS Code extension
  use
