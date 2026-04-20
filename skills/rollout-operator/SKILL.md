---
name: rollout-operator
description: Use when changing Codex or Claude wrapper settings, hook packs, global CLI launchers, rollout packs, or machine-level tool integrations that need backups, canaries, and rollback discipline.
---

# Rollout Operator

## Workflow

1. Inspect current live state before changing anything:
   - wrapper path
   - settings target
   - current hook config
   - current PATH or launcher resolution
2. Prefer generated packs or installer scripts over manual edits.
3. Back up the current live config before promotion.
4. Promote one capability at a time.
5. Verify with:
   - direct config inspection
   - one startup canary
   - one positive signal case
   - one clean pass case
6. Keep rollback one command away.

## Token rules

- Do not rediscover the rollout process from scratch each time.
- Reuse helper scripts and concise canaries.

## Pairings

- Use `repo-triage` when rollout code or config locations are unclear.
- Use `debug-investigation` if the wrapper or hook path misbehaves after a promotion.
