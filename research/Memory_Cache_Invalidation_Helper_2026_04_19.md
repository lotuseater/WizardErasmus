# Memory Cache Invalidation Helper (2026-04-19)

Worker 2 follow-up for the server-side memory cache safety pass.

`src/mcp/wizard_mcp_server.py` now includes `_invalidate_current_project_memory_cache()`,
which clears only the current project's cached memory-derived read views via
`tool_cache.clear(tool_name=..., project_dir=...)`.

Covered read tools:

- `mcp__wizard__recall_memories`
- `mcp__wizard__memory_stats`
- `mcp__wizard__enhanced_memory_stats`
- `mcp__wizard__spaced_review`

Unrelated repo-snapshot views such as `mcp__wizard__session_context` are left
alone so memory writes do not over-purge non-memory cache entries.

Implemented write paths that now trigger the helper after success:

- `save_memory`
- `memory_revise`
- `validate_memory`
- `validate_memory_simple`
- `delete_memory`
- `working_memory_load`
- `working_memory_clear`
- `schedule_review`

Focused regression coverage lives in `src/mcp/test_cognitive_tools.py` and verifies
the helper's current-project scoping plus representative write-path invalidation,
including the follow-up `schedule_review` case that affects `spaced_review`.
