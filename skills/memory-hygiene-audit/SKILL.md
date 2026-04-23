---
name: memory-hygiene-audit
description: Use when auditing Codex/Wizard memory quality, MEMORY.md drift, duplicate notes, orphan notes, episodic imbalance, or deciding what should be cleaned up or promoted into durable memory.
---

# Memory Hygiene Audit

Use this when the task is about memory quality rather than feature implementation.

## Workflow

1. Start with read-only evidence:
   - `memory_audit`
   - `sync_memory_index`
   - memory type/source counts
   - recent repo docs that describe memory incidents or audits
2. Separate:
   - observed drift or hygiene problems
   - likely causes
   - safe follow-up actions
3. Prefer a compact report or Markdown note over chat-only conclusions.
4. If proposing new durable memory rules, phrase them as explicit candidate rules, not vague observations.

## Boundaries

- Do not silently mutate external memory stores during an audit unless the user explicitly asked for sync/write behavior.
- Do not treat one duplicate or orphan as proof the whole memory system is failing; show counts and examples.
