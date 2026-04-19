# Cache Follow-up — Codex Read Slice Bridge (2026-04-19)

This note is the bounded follow-up to
`research/Cache_MissReason_Telemetry_2026_04_19.md`.

## Refreshed current-tree snapshot

The 2026-04-19 telemetry doc already justified and shipped B1-B5:

- Bash `cd ... ; ...` / safe-pipe normalization
- `tool_name_hint` propagation
- Read content-hash fallback
- Grep canonicalization
- Glob empty-path fold

A direct code-path re-check of the active Claude/Codex bridge found the next
high-value residual gap in the hot Windows read path instead of in the already
landed telemetry rows:

1. `Get-Content -TotalCount N ...` was still collapsing onto the **whole-file**
   `Read(file_path=...)` key.
2. `Get-Content ... | Select-Object -Skip/-First ...` was not sharing Claude's
   `Read(offset, limit)` keyspace.
3. Codex whole-file `Read` cache entries were stored as raw text, while
   Claude's slice reuse expects the JSON Read envelope.

That combination meant:

- a truncated Codex shell read could poison the shared whole-file Read key
- Codex whole-file reads could not reliably satisfy later Claude/Codex slice
  requests from cache
- cross-agent key collision existed, but payload-shape reuse was incomplete

## Levers shipped in this patch

### 1. Preserve slice semantics in `cache_config._shell_to_canonical`

Added narrow parsing for the common PowerShell shapes:

- `Get-Content -Path X -TotalCount N` -> `Read(file_path=X, limit=N)`
- `Get-Content -Path X | Select-Object -First N` -> `Read(file_path=X, limit=N)`
- `Get-Content -Path X | Select-Object -Skip M -First N` ->
  `Read(file_path=X, offset=M+1, limit=N)`

Unsafe / non-equivalent forms such as `-Tail` still fall back to exact shell
keying instead of pretending to be Claude `Read`.

### 2. Normalize Codex Read payloads to Claude's envelope

`src/mcp/hooks/codex_cache_bridge.py` now stores canonicalized `Read` results in
the same JSON envelope Claude uses:

```json
{"type":"text","file":{"filePath":"...","content":"..."}}
```

This makes the shared cache entry reusable by both agents, not just key-equal.

### 3. Add Codex-side whole-file -> slice reuse

When a Codex Read-slice request misses its exact key, the bridge now checks the
whole-file Read key and slices the cached content in-process, mirroring Claude's
existing pretool slice logic.

## Verification

Executed:

```bash
python -m pytest src/mcp/test_codex_cache_bridge.py src/mcp/test_xproj_cache.py src/mcp/test_read_slice_cache.py src/mcp/test_cache_stats_segregation.py src/mcp/test_cache_miss_reasons.py src/mcp/test_bash_canonicalization.py src/mcp/test_bash_chain_hook.py src/mcp/test_tool_cache.py src/mcp/hooks/test_cache_hooks.py -q
```

Result: **136 passed in 26.94s**.

Added regression coverage for:

- `Get-Content -TotalCount` hashing to a slice key instead of the whole-file key
- `Get-Content | Select-Object -Skip/-First` hashing to Claude's `Read(offset, limit)` key
- PowerShell `gc` alias hashing to the same shared `Read` / `Read(offset, limit)` keys
- Codex whole-file cached reads satisfying later Codex slice reads
- Claude whole-file cached reads satisfying later Codex slice reads

## Narrow telemetry follow-up

The slice fallback helpers in both Claude's pretool hook and Codex's bridge now
use `tool_cache.probe()` for the whole-file existence check before synthesizing
a slice hit. This keeps the exact slice miss as the only logged `Read/no_entry`
row when the whole-file cache entry is absent, instead of double-counting the
fallback lookup as a second miss.

This probe-only telemetry fix is separately reviewable from the `gc` alias
parity follow-up above; one does not block the other.

Focused verification:

```bash
python -m pytest src/mcp/test_read_slice_cache.py -k "probe" -q
python -m pytest src/mcp/test_codex_cache_bridge.py -k "miss_attributes or double_log_full_file_probe" -q
```

Result: **4 passed**.

## Non-goals in this follow-up

- No new telemetry sweep beyond the bounded code-path check above
- No memory/cache invalidation changes
- No Bash whitelist widening
