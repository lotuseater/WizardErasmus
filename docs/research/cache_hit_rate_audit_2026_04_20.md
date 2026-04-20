# Cache Hit-Rate Audit — 2026-04-20

## Context

After Phase A–C landed (probe/record_hit split, size gate, memory cache
invalidation, shell canonicalization, Read envelope wrapping), live
telemetry over the last 7 days shows the engine is working but whitelist
coverage is leaving most of the opportunity on the floor.

## Current stats (7-day window)

From `data/cache_stats.json`:

- **Hit rate: 14.3 %** (50 hits / 349 lookups)
- **Invalidations: 155** (44 % of all cache churn)
- **Bytes saved: 1.68 MiB** in a 3.77 MiB DB
- **Agent split:** Codex 5 entries / 9 hits (per-entry 1.8×). Claude 74
  entries / 6 hits (per-entry 0.08×). Codex is reusing cache entries
  better — Claude is writing many one-shot entries.
- **Per-tool:**
  - `Read`: 43 entries, 15 hits → **34.9 % hit rate**.
  - `Grep`: 36 entries, **0 hits** → regex-flag fragmentation.
  - `Bash`: 687 `disabled_for_tool` misses → **95.5 % of all miss reasons**.

## Top miss tags

Derived from `cache_miss_reasons` table:

| Tag | Count | What it means |
|---|---|---|
| `disabled_for_tool` (Bash) | 687 | Command not on `_BASH_WHITELIST` |
| `freshness_dep_changed` | ~30 | File dep mtime changed, entry invalidated |
| `probe_low_hit_prob` | small | Size gate blocked (Laplace-smoothed) |
| `full_clear_blocked` | small | `confirm_full_clear=False` |
| `read_offset_limit_miss` | small | Slice key mismatch |

## Code survey (one-sentence each)

- `src/mcp/tool_cache.py` — SQLite backend; `probe/record_hit/put/get`
  API; mtime + content-hash drift detection; Laplace-smoothed hit-prob
  gate at 256 KiB.
- `src/mcp/hooks/cache_config.py` — central whitelist: `_BASH_WHITELIST`
  (~50 commands), `_MCP_CACHEABLE` set, `_TTL_BY_TOOL` table,
  `_shell_to_canonical` translation for Codex parity.
- `src/mcp/hooks/pretool_cache_hook.py` — PreToolUse interceptor; on hit
  returns cached data; slice fallback via `probe()`.
- `src/mcp/hooks/posttool_cache_hook.py` — PostToolUse recorder;
  populates on success; exports stats every 60 s.
- `src/mcp/hooks/codex_cache_bridge.py` — Codex-side parity: Read
  envelope wrapping, `shell_command → canonical` translation.
- `src/mcp/hooks/edit_invalidate_hook.py` — Edit/Write invalidator;
  currently purges all Grep/Glob/Bash for the project on any edit.

## Eight opportunities identified

1. **Expand `_BASH_WHITELIST`** — top missing: `git rev-list`,
   `git show-ref`, `git status --porcelain`, `git log --oneline --all`,
   `git diff --stat`, `rg -l`, `find -type`, `which`, `wc`. **+3–4 pp.**
2. **Grep regex-flag folding** — `-i/-v/-w` semantic equivalence.
   **+5–10 hits/week.**
3. **Tighten eviction threshold** 5000→500 — DB bloat reduction only;
   no hit-rate change.
4. **Codex shell translation instrumentation** — log when
   `_shell_to_canonical` returns `None` to find missing patterns.
   **+50–100 hits/week potential.**
5. **Precompute Read content-hash** for <64 KiB files — avoid mtime
   false-positive on format-on-save / checkout. **+5–10 pp.**
6. **Add `mcp__wizard__smart_context` + `search_symbols`** to
   `_MCP_CACHEABLE`. **+2–5 hits/week.**
7. **Glob empty-pattern short-circuit** in `_should_cache`. Small.
8. **Narrow `edit_invalidate_hook` scope** from project-wide to
   affected-directory. **+10–15 pp.**

## What we're shipping and why

- **C1** (#1) — highest absolute gain, low risk, safe whitelist items.
- **C2** (#6) — smallest change; covers session-start hot path.
- **C3** (#8) — biggest multiplier for long edit-heavy sessions; the
  only correctness-adjacent item, mitigated with a regression test.

## What we're NOT doing (and why)

- **#2 Grep folding** — low volume; defer until Grep traffic grows.
- **#3 eviction threshold** — DB has ~100 entries; premature.
- **#4 Codex shell audit** — needs a separate instrumentation pass; not
  surgical.
- **#5 content-hash precompute** — defer until the mtime false-positive
  pattern is proven with a new telemetry miss tag.
- **#7 Glob empty-pattern** — 2–4 hits/week; not worth a commit.

## References

- `data/cache_stats.json` — current stats snapshot.
- `src/mcp/tool_cache.py:300–500` — core probe/get/put.
- `src/mcp/hooks/cache_config.py:42–125` — whitelists + TTLs.
- `src/mcp/hooks/edit_invalidate_hook.py` — scope-narrowing target.
- Commit `f98283d` — Phase C probe/record_hit split + size gate.
