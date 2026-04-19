# Memory Cache + Context Follow-up (2026-04-19)

This is the bounded follow-up to:

- `research/Memory_Audit_FirstRun_2026_04_19.md`
- `research/Plan_Memory_And_Thinking_Improvements_for_Claude_on_Wizard_Erasmus.md`

## What landed

### 1. Memory-derived cache invalidation on write paths

`src/mcp/wizard_mcp_server.py` now clears current-project cache entries for the
memory-derived read tools after successful writes/mutations:

- `mcp__wizard__recall_memories`
- `mcp__wizard__memory_stats`
- `mcp__wizard__enhanced_memory_stats`
- `mcp__wizard__spaced_review`

Covered write paths:

- `save_memory`
- `memory_revise`
- `validate_memory`
- `validate_memory_simple`
- `delete_memory`
- `working_memory_load`
- `working_memory_clear`
- `schedule_review`

This keeps the longer-lived tool cache from serving stale memory views after a
belief update or working-memory mutation, without over-purging unrelated cached
repo snapshot tools such as `mcp__wizard__session_context`.

### 2. `prepare_context` token compaction

The context-shaping path was still verbose even after deduping. This pass keeps
the return shape stable but reduces prompt load by:

- shortening memory previews to compact single-line excerpts
- capping the visible section sizes (`relevant_memories`, `past_episodes`,
  warnings, schema examples/counterexamples)
- truncating long compiled procedures to the first 4 steps
- reporting `omitted_counts` so callers still know more context existed
- marking the briefing with `compacted: true`

Net effect: Claude still gets the highest-signal context, but the payload is
smaller and less repetitive.

## Verification

Executed with an isolated temp dir because an earlier shared test DB path was
still locked by a previous process:

```bash
python -m pytest src/mcp/test_wizard_db.py src/mcp/test_memory_audit.py src/mcp/test_cognitive_tools.py src/mcp/hooks/test_cache_hooks.py -q
```

Result: **388 passed, 8 skipped in 77.34s**.

## Non-goals in this follow-up

- No scheduler/cron expansion for memory audit
- No broader schema redesign beyond the in-flight `wizard_db.py` relation work
- No additional cache-core telemetry sweep here
