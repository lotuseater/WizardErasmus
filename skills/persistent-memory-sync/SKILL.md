---
name: persistent-memory-sync
description: Use when converting repo findings into durable system-wide Codex memory or AGENTS rules, deciding what belongs in repo docs versus external memory, and keeping that sync explicit and reviewable.
---

# Persistent Memory Sync

Use this when findings should become durable rules beyond one repo note.

## Workflow

1. Start from explicit source artifacts:
   - repo-visible findings docs
   - current `MEMORY.md` / memory summary entries
   - relevant `AGENTS.md` rules
2. Distill only durable guidance:
   - execution defaults
   - repeated failure-prevention rules
   - tool/skill/script usage rules
3. Decide the target surface explicitly:
   - repo doc
   - `~/.codex` memory
   - `C:\Users\Oleh\AGENTS.md`
   - `C:\Users\Oleh\.codex\AGENTS.md`
4. Keep wording short, reusable, and policy-like.

## Boundaries

- Do not silently broaden a repo-local observation into a global rule without stating why it generalizes.
- Do not duplicate the same rule in multiple surfaces unless each target has a distinct purpose.
