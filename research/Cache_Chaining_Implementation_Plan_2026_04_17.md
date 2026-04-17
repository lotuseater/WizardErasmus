# Cache Chaining — Implementation Plan (2026-04-17)

Companion to `Cache_Chaining_Analysis_2026_04_17.md`. That doc is the *why*;
this one is the *what/where*. All five phases shipped in this iteration; this
file is the reference for future tuning.

## Phase A — Miss-reason instrumentation

**Files touched:**
- `src/mcp/tool_cache.py`
  - `_SCHEMA`: added `cache_miss_reasons` table + 3 indexes.
  - `_MISS_REASONS`: frozenset enumerating valid reasons.
  - `record_miss_reason(tool_name, reason)`: public helper.
  - `get(key, tool_name_hint=None)`: records `no_entry` / `ttl_expired` /
    `file_dep_changed` on each respective miss path.
  - `miss_reason_stats(since_days)`: aggregator used by the MCP tool.
- `src/mcp/hooks/pretool_cache_hook.py`
  - Calls `tool_cache.record_miss_reason(tool_name, "disabled_for_tool")`
    when `_should_cache()` returns False.
  - Passes `tool_name_hint=tool_name` when calling `tool_cache.get`.
- `src/mcp/wizard_mcp_server.py`
  - `tool_cache_stats(args)` accepts `breakdown='miss_reasons'`.

**Tests:** `src/mcp/test_cache_miss_reasons.py::MissReasonTests` (5 tests)
covers every miss path plus the invalid-reason guard.

## Phase B1 — bash_chain_hook

**File:** `src/mcp/bash_chain_hook.py` (new, ~200 lines).

**Match rules (only one block appended per event):**
- `git status` → `<chained-git-diff>` (runs `git diff --stat` in cwd).
- `git log --oneline` / `git log --pretty` → `<chained-git-log-1-stat>` (runs
  `git log -1 --stat`).
- `ls <dir>` / `Get-ChildItem` → `<chained-ls-stat>` (stats first 5 listed
  names).

**Safety rails:**
- Skip the whole hook if the primary command is a mutator (`>`, `>>`, `rm`,
  `mv`, `cp`, `touch`, `sed -i`, `git commit/push/pull/merge/rebase/reset/
  checkout/add`).
- Skip if primary output contains `fatal:` / `error:` / `traceback` /
  `command not found` / `not a git repository`.
- Chain output capped at 2 KB with truncation marker.
- 4 s timeout per chained subprocess.

**Wiring:** `~/.claude/settings.json` → `PostToolUse` matcher `Bash`, timeout
5 s.

**Tests:** `src/mcp/test_bash_chain_hook.py` (6 tests).

## Phase B2 — grep_prefetch_hook

**File:** `src/mcp/grep_prefetch_hook.py` (new, ~175 lines).

**Activation:** `tool_name == "Grep"` AND
`tool_input.output_mode == "files_with_matches"` AND 1 ≤ matches ≤ 5.

**Behavior:** parses up to 5 paths from the primary output, reads the first 3
that resolve to real files, centers a 200-line window on the first pattern
match (or returns the file head if no regex match), emits one
`<grep-prefetch file="rel/path">` block per file.

**Safety rails:**
- Skip files > 200 KB or with binary extensions (`.png`, `.pdf`, `.zip`,
  `.exe`, `.dll`, `.sqlite`, etc.).
- Skip entirely when matches > 5 (too much guesswork).
- Fail-open on any `re.compile` / file-read exception.

**Wiring:** `~/.claude/settings.json` → `PostToolUse` matcher `Grep`, timeout
4 s.

**Tests:** `src/mcp/test_grep_prefetch_hook.py` (5 tests).

## Phase C — raise memoization hit rate

**File:** `src/mcp/hooks/cache_config.py`.

**Whitelist additions (`_BASH_WHITELIST`):**
- `git config --list`, `git config --get`, `git describe`, `git rev-parse`,
  `git tag`.
- `ctest --test-dir`, `cmake --build` (matched only for read-only variants;
  `_BASH_DANGEROUS_SUBSTR` still filters mutating cases).
- `npm run`, `npm ls`, `npm config list`.
- `env`, `printenv`.
- `find `, `file `, `head `, `tail `, `wc `.

**MCP cacheable additions (`_MCP_CACHEABLE` + matching TTLs):**
| Tool | TTL |
|------|-----|
| `recall_memories` | 300 s |
| `memory_stats` / `enhanced_memory_stats` | 60 s |
| `cache_stats` | 30 s |
| `check_magichat_messages` | 30 s |
| `list_instances` | 30 s |
| `list_instance_dbs` | 120 s |
| `calibration_stats` | 300 s |
| `spaced_review` | 120 s |
| `session_context` | 120 s |

**TTL adjustments:**
- `Glob`: 300 → **1200** s (tree_mutated invalidation covers correctness; the
  TTL was too aggressive).

**Note on Read TTL:** left at 0 (mtime-only). Phase A's miss-reason stats
will tell us whether Read misses are dominated by `file_dep_changed` (can't
help that — the file was genuinely edited) or by `no_entry` (Claude isn't
re-reading the same file). If the former, the current policy is correct.

## Phase D — subagent observability

**File:** `src/mcp/tool_cache.py`.

- Schema migration: `ALTER TABLE tool_cache ADD COLUMN session_scope TEXT`
  + index on `session_scope`.
- `_detect_session_scope()`: reads `CLAUDE_SESSION_ID` /
  `CODEX_SESSION_ID` / `WIZARD_AGENT_SESSION`, falls back to a short hash of
  `CLAUDE_PROJECT_DIR`.
- `put()` accepts explicit `session_scope` OR auto-populates via the
  detector. **Never part of the key** — subagents sharing the parent's write
  is still a shared hit, they just get tagged as different sessions.
- `session_stats()`: SQL rollup grouped by `session_scope, source_agent`,
  sorted by hit count.

**MCP wiring:** `tool_cache_stats(args)` accepts `group_by='session'`.

**Tests:** `test_cache_miss_reasons.py::SessionScopeTests` (2 tests) verifies
the column is populated and NOT part of the key (two sessions UPSERT onto
the same row).

## Phase E — docs + tests + commit

- **Research docs**: this file + `Cache_Chaining_Analysis_2026_04_17.md`.
- **Tests**: 18 new (all passing), 28 existing still passing.
- **Memory**: `project_cache_chaining_2026_04_17.md` + MEMORY.md index line.
- **Commit**: after `analyze_git_diff` + `smart_test`. Push deferred to user.

## Future work (not in this iteration)

- **Phase B4 (Read → related files hints)**: attach `<related-files>` block
  listing import-resolved paths + sizes + mtimes when Read opens a Python or
  C++ file. Needs language-aware import resolution; only worth building if
  the miss-reason data shows Read-after-Read is actually happening.
- **Thick-tool chaining inside `tool_smart_build`**: verify that
  `parse_build_errors` + `error_diagnosis` are already chained server-side
  on failure; if not, wire them in.
- **Cross-agent key normalization**: `tool_cache.py` already case-folds
  Windows paths. `codex_cache_bridge.py` translates `Get-Content` ↔ `Read`.
  Audit whether `Select-String` canonicalizes to `Grep` the same way.
- **Hit-rate review**: after ~2 hours of normal work, read
  `cache_stats(since_days=1, breakdown='miss_reasons')` and decide whether
  to narrow Read's file-dep scope (Phase C.1 in the original plan).
