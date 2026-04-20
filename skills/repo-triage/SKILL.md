---
name: repo-triage
description: Use when grounding in an unfamiliar repo, resuming interrupted work, or finding the minimum file set needed to answer or implement a coding task with low token use.
---

# Repo Triage

Use this workflow to ground quickly without reading half the repo.

## Workflow

1. Start with local truth:
   - `rg --files`
   - targeted `rg`
   - targeted reads of manifests, entrypoints, and nearby tests
2. Read only the smallest file set that explains:
   - entrypoint
   - data flow
   - relevant interfaces
   - current tests
3. Escalate to indexed tools only if shell search gets broad:
   - `search_symbols` for specific definitions
   - `smart_context` for ranked file discovery
4. Summarize the likely edit surface before changing code.

## Token rules

- Prefer slices and targeted reads over whole-file rereads.
- If the same large file is being revisited repeatedly, switch to symbol search
  or summarize the relevant section before rereading again.
- Do not load broad reference material unless the task truly depends on it.

## Pairings

- Use `debug-investigation` once the issue is reproduced.
- Use `rollout-operator` for wrapper, hook, or global Codex configuration work.
