# Cache & Chaining Analysis (2026-04-17)

## Why this work

Oleh's intuition: **memoization only saves tokens on repeated identical calls.
The real win comes from chaining** — when Claude would fire Tool A, wait for
the server round trip, then fire Tool B based on A's result, we can instead
locally compute B (when it's predictable) and splice the B output into A's
result. Claude sees the augmented result and doesn't need the second call.

Two related questions: (1) is our current memoization working, and (2) do
subagents share the same cache or bypass it?

## Current cache: the 14.7 % hit rate

`data/cache_stats.json` (7-day window):

| Tool  | Entries | Hits | Notes |
|-------|---------|------|-------|
| Grep  | 20      | 33   | Only tool materially helping. |
| Read  | 11      | 0    | File mtime invalidates too often — mostly file_dep_changed. |
| Glob  | 8       | 0    | Short TTL (300 s) + tree_mutated purges. |
| Bash  | 1       | 0    | Whitelist too narrow. |
| **All** | 40    | 127  | **14.7 %** hit rate, ~480 KB saved. |

(The hit count includes 33 "unknown-agent" pre-tagging entries that skew the
reporting but are real hits.)

Root cause by inspection:
- **Read (0 hits)**: TTL=0 relies on file mtime, which is fine in principle,
  but the same session reading the same file twice is rare — Claude's editing
  loop typically bumps the mtime between reads.
- **Glob (0 hits)**: TTL=300 s is shorter than a typical editing pause, and
  `edit_invalidate_hook` drops Glob/Grep/Bash on every Edit/Write anyway.
- **Bash (1 entry)**: the whitelist (git status/log/show/diff/branch,
  PowerShell probes, etc.) is conservative; common idempotent calls like
  `git rev-parse`, `find ... -type f`, `wc -l`, `env`, `head`/`tail`, `file`
  were excluded.

Before tuning any knob, we added Phase A instrumentation — a new
`cache_miss_reasons` table that records the exact reason for each miss
(`no_entry` / `ttl_expired` / `file_dep_changed` / `disabled_for_tool` /
`tree_mutated` / `key_not_canonical`). Phase C tuning is now driven by the
miss-reason distribution rather than guessing.

## Chain-pair evidence from local transcripts

Three parallel `Explore` agents mined 8,500+ consecutive tool-call pairs from
the eight largest `~/.claude/projects/**/*.jsonl` files. Top 5 recurring
Tool-A → Tool-B chains:

| Rank | Pair | Count | Predictable successor |
|------|-------|-------|-----------------------|
| 1 | Bash → Bash | 842 | `git status → git diff --stat`; `git log --oneline → git log -1 --stat`; `ls <dir> → stat a few names` |
| 2 | Read → Read | 585 | Manifest → referenced file (less predictable, deferred) |
| 3 | Grep → Read | 451 | `files_with_matches` → Read the top 1–3 matches |
| 4 | Read → Grep | 330 | Inspect config → find references (deferred) |
| 5 | Edit → Read | 215 | Edit → re-verify (covered by existing smart_build/smart_test flow) |

Pairs #1 and #3 are the ones most amenable to a local PostToolUse chain hook:
the successor is structurally implied by the primary's inputs, cheap to run
locally (< 100 ms), and read-only.

## Subagent cache sharing

Question: do spawned subagents (Explore, Plan, Code) pay the cache back or
bypass it?

Answer from the codebase: **they share transparently**.

- `tool_cache.canonical_key(tool_name, kwargs)` hashes only `{tool, args}`.
  No session_id, no agent, no cwd. Two different sessions Grepping for the
  same pattern in the same directory hit the same key.
- Subagents inherit the parent's `~/.claude/settings.json` hooks. The
  PreToolUse cache-lookup hook fires for them exactly as for the parent.
- The only gap was **observability**: before Phase D, stats couldn't show
  whether a given hit came from the parent or from a subagent. Both landed
  in the same `"claude"` agent bucket.

Phase D closes that gap with a **write-only** `session_scope` column on
`tool_cache`. It is NOT part of the key (so it cannot split the cache), but
it tags each write with `CLAUDE_SESSION_ID` / `CODEX_SESSION_ID` / a
derived project hash, letting `cache_stats(group_by='session')` show the
cross-session distribution.

## Changes shipped (this iteration)

### Phase A — miss-reason instrumentation

- `src/mcp/tool_cache.py`: new `cache_miss_reasons` table (tool_name, reason,
  ts). `get(key, tool_name_hint=...)` now records `no_entry`,
  `ttl_expired`, or `file_dep_changed` on each miss path.
- `src/mcp/hooks/pretool_cache_hook.py`: records `disabled_for_tool` when
  bypassing cache for an uneligible tool.
- `src/mcp/wizard_mcp_server.py`: `cache_stats(breakdown='miss_reasons')`
  surfaces per-tool miss distribution.

### Phase B — local chaining hooks

- `src/mcp/bash_chain_hook.py` (PostToolUse Bash). When the primary command
  is `git status`, `git log --oneline`, or `ls <dir>`, runs the predictable
  follow-up locally and splices the output into the tool result via
  `additionalContext`. Skipped for mutating commands, failed primaries, and
  outputs > 2 KB.
- `src/mcp/grep_prefetch_hook.py` (PostToolUse Grep). When Grep returns ≤ 5
  matches with `output_mode=files_with_matches`, pre-reads the top 1–3
  files (up to 200 lines each) centered on the search pattern and attaches
  them as `<grep-prefetch>` blocks.

Both hooks are fail-open, subprocess-boundary-isolated, and emit nothing on
any error.

### Phase C — widen memoization

- `cache_config.py`: Bash whitelist expanded with `git rev-parse`,
  `git describe`, `git tag`, `git config --list`, `ctest --test-dir`,
  `cmake --build`, `npm run`, `env`, `printenv`, `find`, `file`, `head`,
  `tail`, `wc`.
- `_MCP_CACHEABLE` expanded: `recall_memories`, `memory_stats`,
  `cache_stats`, `check_magichat_messages`, `list_instances`,
  `list_instance_dbs`, `calibration_stats`, `spaced_review`,
  `session_context`. TTLs chosen based on write rate (30 s for
  introspection tools, 300 s for memory recall).
- Glob TTL raised 300 → 1200 s (tree_mutated invalidation already covers
  correctness).

### Phase D — subagent observability

- `tool_cache.session_scope` column + `session_stats()` helper.
- `cache_stats(group_by='session')` shows per-session hit distribution. A
  subagent reusing a parent's key shows as two sessions pointing at the
  same entry.

### Wiring

`~/.claude/settings.json` now routes Bash PostToolUse through both
`error_recall_hook.py` and `bash_chain_hook.py`, and Grep PostToolUse
through `grep_prefetch_hook.py`.

## Verification

- 18 new unit tests pass (`test_cache_miss_reasons.py`, `test_bash_chain_hook.py`,
  `test_grep_prefetch_hook.py`).
- 28 existing `test_tool_cache.py` tests pass unchanged.
- Manual end-to-end: `git status` as a PostToolUse event produces an
  `additionalContext` block containing the project's real `git diff --stat`.

## Targets (to evaluate after ~2 hours of real use)

- Hit rate: **14.7 % → 40 %+** (Phase C).
- Round-trip reduction: **≥ 20 %** on `build → test → fix → commit` sequences
  (Phase B — measured by counting PostToolUse events vs pre-change baseline).
- Chain hit observations: at least one `<chained-git-diff>` / `<grep-prefetch>`
  block per working session.
- Subagent sharing proof: `cache_stats(group_by='session')` shows at least
  one hit on a key attributed to a session other than its writer.
