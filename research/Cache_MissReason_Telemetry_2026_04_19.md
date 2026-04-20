# Cache Miss-Reason Telemetry — 2026-04-19

Companion to `Claude_Cache_Audit_2026_04_17.md` and
`Cache_Chaining_Analysis_2026_04_17.md`. This is the evidence-gate doc for
the Worker 1 "Cache token-savings extension" lane. Every canonicalization
shipped in Phase B cites a row in the ranked table below.

## Baseline verification (shipped tests must be green)

```
python -m pytest \
  src/mcp/test_read_slice_cache.py \
  src/mcp/test_cache_stats_segregation.py \
  src/mcp/test_cache_miss_reasons.py \
  src/mcp/test_bash_canonicalization.py \
  src/mcp/test_bash_chain_hook.py \
  src/mcp/test_tool_cache.py -v
```

Result: **57 passed in 6.19s** on 2026-04-19 at the start of this extension
lane. Note that `test_cache_hooks.py` named in the original task brief does
not exist at baseline time; the equivalent slice/segregation/miss-reason/bash
pack above covers the same surface and is what's actually shipped in the tree.
`test_cache_hooks.py` will be created in Phase C for the new size-aware write
policy.

## Prod hit rate baseline

Computed from `~/.claude/cache/tool_cache.sqlite.cache_stats_daily` summed
over 2026-04-18..19 (last 2 active days):

| date       | hits | misses | invalidations | bytes_saved |
|-----------:|-----:|-------:|--------------:|------------:|
| 2026-04-18 |   47 |    291 |           119 |   9,507,103 |
| 2026-04-19 |    4 |     31 |             1 |     956,161 |
| **total**  | **51** | **322** | **120**     | **10,463,264** |

**Hit rate = 51 / (51 + 322) = 0.1367 = 13.67 %**.

13.67 % is below the 25 % "extend only if healthy" threshold in the worker
brief. Per the same brief, that means extend **with evidence-led picks only**;
do not pad work. The rest of this document is that evidence.

## Exact queries used

1. Miss-reason ranking (7 days):

```sql
SELECT tool_name, reason, COUNT(*) AS n
  FROM cache_miss_reasons
 WHERE ts >= ?        -- cutoff = time.time() - 7*86400
 GROUP BY tool_name, reason
 ORDER BY n DESC;
```

2. Daily stats (hit-rate denominator):

```sql
SELECT date, hits, misses, invalidations, bytes_saved
  FROM cache_stats_daily
 ORDER BY date DESC LIMIT 10;
```

3. Per-tool live-entry accounting (prod-only view):

```sql
SELECT tool_name,
       COUNT(*)           AS entries,
       SUM(hit_count)     AS cumulative_hits,
       SUM(bytes_out)     AS bytes
  FROM tool_cache
 WHERE source_trust = 'prod'
 GROUP BY tool_name
 ORDER BY cumulative_hits DESC;
```

Equivalent MCP call (identical shape, server-side):

```
mcp__wizard__cache_stats(since_days=7, include_test=false)
```

That tool already exists. The companion
`mcp__wizard__cache_miss_reasons` wrapper is now landed as the direct
Phase D telemetry surface.

## Ranked miss-reason table (1693 misses, last 7 days)

| # | Tool    | Reason            | Count | %    | Phase B lever                                                    |
|--:|---------|-------------------|------:|-----:|------------------------------------------------------------------|
| 1 | Bash    | disabled_for_tool |  732  | 43.2 | **B1** semicolon-form fold + `git ls-files` whitelist            |
| 2 | Read    | no_entry          |  475  | 28.1 | **B3** content-hash fallback (touched-but-same portion)          |
| 3 | unknown | no_entry          |  181  | 10.7 | **B2** `tool_name_hint` propagation (attribution fix)            |
| 4 | Grep    | no_entry          |  123  |  7.3 | **B4** Grep `path`/flag canonicalization                         |
| 5 | Bash    | no_entry          |  110  |  6.5 | partially absorbed by B1's canonicalization fold                 |
| 6 | Read    | file_dep_changed  |   40  |  2.4 | **B3** content-hash fallback (direct)                            |
| 7 | Glob    | no_entry          |   21  |  1.2 | **B5** Glob `path`-fold canonicalization                         |
| 8 | Bash    | ttl_expired       |   11  |  0.6 | not targeted (low, TTL is a policy choice)                        |
|   |         | **total**         | **1693** | **100.0** |                                                          |

### Per-tool live-entry snapshot (prod-only)

| tool  | entries | hits | bytes     |
|-------|--------:|-----:|----------:|
| Read  |      56 |   20 | 1,718,494 |
| Grep  |       8 |    0 |     4,783 |
| Glob  |       3 |    0 |     4,139 |
| Bash  |       5 |    0 |     5,228 |

Two structural observations:

- `Read` dominates bytes by ~300:1 over all other tools combined. Every KB
  shaved off the Read write path matters more than every KB elsewhere.
- `Grep`, `Glob`, `Bash` have non-zero entries but **zero cumulative hits**
  in prod. That is what rows 1/4/7 in the miss-reason table are telling us:
  keys aren't folding across semantically-identical calls.

## Phase B lever plan (evidence → code)

Each lever is its own commit. Each commit message cites the telemetry row.

### B1 — Bash semicolon fold + `git ls-files` whitelist

**Targets row 1 (732, 43.2 %) and indirectly absorbs some of row 5 (110).**

Today `hooks/cache_config.py:_CD_PREFIX_RE` and
`tool_cache._CD_PREFIX_RE` both only match `cd X && cmd`. Real shell
usage on this PC also fires `cd X ; cmd`. Extend the regex to
`(?:&&|;)` so both forms fold. `_BASH_DANGEROUS_SUBSTR` still holds
`;` as a dangerous substring — but only applied **after** the cd-prefix
strip, so the normalized output `git status` has no semicolon. Safety
unchanged, cacheable surface expanded.

Also add `git ls-files` to `_BASH_WHITELIST`. It's pure read-only and
is a common code-archaeology move.

### B2 — `tool_name_hint` propagation on every miss path

**Targets row 3 (181, 10.7 %).**

`record_miss_reason("unknown", ...)` rows exist because `get()` is
called without `tool_name_hint` from some code paths. Audit all
`get(`/`record_miss_reason(` call sites and pass the tool name. The
181 rows today should become attributable (reclassified as `Read`,
`Grep`, `Bash`, etc.) without a real behavior change — but that
reclassification is what gives future tuning a signal.

### B3 — Read content-hash fallback (256 KB cap)

**Targets row 6 (40, 2.4 %) directly and the touched-but-same portion
of row 2 (475, 28.1 %). Conservative estimate: 40 + ~50 from row 2 ≈
90 misses/week turn into hits.**

Current `_deps_fresh()` returns `False` on any mtime/size drift. But
Claude's own editing loop often bumps mtime while leaving content
identical (save-without-change, format-on-save, git checkout of the
same revision). Add a content-hash fallback:

1. `put()`: when `file_deps` covers files ≤ 256 KB, also store a
   `sha256` of each file's bytes in the deps record.
2. `_deps_fresh()`: when mtime/size drift but size is still ≤ 256 KB
   and a stored hash exists, compute the current hash. If it matches
   the stored hash, treat the dep as fresh (no change), refresh the
   stored `mtime_ns` to current, keep the cache row.

Safety: only kicks in for files ≤ 256 KB (cost-bounded); stale-data
risk remains at the SHA-256 collision level (effectively nil).
Correctness: a mismatched hash still evicts exactly as today.

### B4 — Grep canonicalization

**Targets row 4 (123, 7.3 %).**

Today `canonical_key` only case-folds paths that start with `/`,
`\`, or a Windows drive letter. Grep's `path` argument is usually a
relative path like `src/mcp/hooks`. Case-fold all string values of
`path` for Grep specifically. Also fold `-C` (documented shorthand)
onto `context`, drop `-n: True` (documented default) from the key.
Guard the normalization to Grep only so other tools with their own
key surface (e.g. a user-defined MCP tool that uses `path` as a
string that actually matters) are untouched.

Not attempted (out of scope given low ROI for effort):
`head_limit` fold. The correctness envelope requires knowing whether
the truncated vs. untruncated content is identical, which requires
storing the un-truncated output and that inflates Read-like storage
costs — not justified by row 4's 7.3 % alone.

### B5 — Glob canonicalization

**Targets row 7 (21, 1.2 %).**

When `path` is None/empty and when it equals the session's cwd, those
should fold to the same key. Drop `path` from the Glob key when unset
or empty.

## Size-aware write policy (Phase C, also evidence-led)

Per-tool averages (from the per-tool query above):

- `Read`: 1,718,494 B / 56 entries = **30.7 KB avg** — typical reads
  fit under a 256 KB ceiling. A one-shot 500 KB log read pushes that
  average up; the size gate catches those.
- `Grep`, `Glob`, `Bash`: all << 1 KB avg. The gate never trips for
  these in practice.

Policy:

1. If the output is < 256 KB → store as today.
2. If the output is ≥ 256 KB **and** `hit_prob_score(tool_name,
   project_dir) < 0.25` → skip the write, record miss reason
   `disabled_for_tool` with a specific tag so we can tell
   size-gate-blocked writes apart from classifier rejections.
3. If the output is ≥ 256 KB **and** `hit_prob_score ≥ 0.25` → store.
   This means the cache is learning: large files only get cached when
   historical evidence shows similar writes have been paying off.

`hit_prob_score(tool_name, project_dir)` =
`SELECT SUM(hit_count) * 1.0 / NULLIF(COUNT(*), 0) FROM tool_cache
 WHERE tool_name = ? AND project_dir = ? AND source_trust = 'prod'`.

Threshold 0.25 chosen to match the overall hit-rate we're trying to
improve *past*: if a tool's historical avg hits/entry is already at
least a quarter, large writes earn their bytes.

## cache_miss_reasons MCP tool (Phase D)

Landed as `mcp__wizard__cache_miss_reasons` in
`src/mcp/wizard_mcp_server.py`.

It wraps `tool_cache.miss_reason_stats(since_days)` and returns the top
`(tool, reason, count, pct)` rows directly from MCP so miss distribution
checks no longer require a SQLite shell or `cache_stats(..., breakdown=...)`
as a proxy.

Focused verification lives in `src/mcp/test_cache_miss_reasons.py`.

## Current synthesis (2026-04-19)

Concrete cache wins now in-tree:

- Bash semicolon-form folding plus `git ls-files` coverage
- miss attribution via `tool_name_hint` instead of leaking into `unknown`
- Read content-hash fallback for touched-but-unchanged small files
- Grep / Glob canonicalization improvements
- PowerShell `Get-Content` / `gc` parity for shared Read and Read-slice keys
- silent whole-file `probe()` checks for Claude/Codex slice fallback paths, so
  a missing full-file row no longer adds a second fake `Read/no_entry`
- direct `mcp__wizard__cache_miss_reasons` telemetry access

Remaining follow-up risk:

- Any future call site that uses `tool_cache.get()` as a presence probe
  instead of `tool_cache.probe()` will inflate `no_entry` telemetry and
  muddy the miss-reason signal. The current Read warmup path already uses
  `probe()`, the Claude/Codex slice fallback paths now do too, and
  `src/mcp/test_cache_miss_reasons.py` guards the contract. Any other
  `get()`-for-existence cleanup should be treated as separate follow-up
  scope, not a blocker on this landed telemetry fix.

## Definition of done for this lane

- All 5 canonicalization commits land green.
- Size-policy commit lands green.
- `cache_miss_reasons` MCP tool commit lands green.
- Re-run `cache_stats(since_days=7, include_test=false)` after ~4
  hours of real use and compare. Target: **row 1 (Bash disabled) drops
  by > 50 %, row 3 (unknown) drops to near zero**, overall hit-rate
  moves from 13.7 % into the 25–35 % band. (Full 40 % target is
  longer-horizon and depends on Claude's workflow shape, not local
  cache logic alone.)

## Non-goals for this lane

Memory store, Beta-binomial, memory_audit scheduling, and metaphor
relations are Worker 2's territory. This lane does not touch
`src/mcp/wizard_db.py` or anything memory-side.

## Addendum — baseline contamination notice (2026-04-19, post-W2 cache_clear)

After this document was written, Worker 2 invoked `mcp__wizard__cache_clear`
twice during their lane (no `tool_name=` filter, no `confirm_full_clear`
gate — see episodic memory id 10315 for the destructive-default writeup).
A re-run of `cache_stats(since_days=7, include_test=false)` at the start
of Worker 1's Phase B work returned the following:

| metric                              | this doc's baseline | post-W2 re-check |
|-------------------------------------|--------------------:|-----------------:|
| window hits                         | 51                  | 57               |
| window misses                       | 322                 | 374              |
| total miss-reason rows              | 1693                | 1782             |
| **prod live entries (per_tool sum)**| **72**              | **10**           |
| cumulative hits in live entries     | 20                  | 0                |
| per_tool snapshot                   | Read 56 / Grep 8 / Glob 3 / Bash 5 | Read 9 / Glob 1 |

The daily counters (`cache_stats_daily.hits/misses`) survived because they
are append-only aggregations, not row scans of `tool_cache`. The live-entry
view above (the Phase C size-policy denominator and the natural input to any
hit-rate before/after measurement) did not — every surviving entry is from
the verifying session itself, age ≤ 325 s, hit_count = 0.

**Implication for Phase B acceptance criteria.** The "row 1 drops > 50 %,
row 3 drops to near zero, overall hit-rate moves into 25–35 %" target in
the previous section was written against the 72-entry / 13.67 %-hit-rate
state above the line. A naive re-run of `cache_stats` after Phase B lands
will instead compare against a near-empty cache and either over-credit or
under-credit the canonicalization work depending on how warmup races the
measurement window.

**Adjusted protocol** (do this BEFORE measuring Phase B impact):

1. After all 5 Phase B commits land, **do not** measure immediately.
2. Run a 4-hour real-use warmup window (the same one called out in the
   "Definition of done" section, but now mandatory rather than nominal).
3. Re-snapshot per-tool live entries with the prod-only query in
   "Exact queries used → 3" and confirm Read entry count is back into
   the same order of magnitude as the original 56. If it isn't, extend
   the warmup; the canonicalization work may be folding more keys (good)
   but you cannot tell apart fold-from-canonicalization vs. low-throughput
   without that recovered baseline.
4. Then compare miss-reason percentages and hit-rate. The acceptance
   criteria from "Definition of done" still hold, but they are now read
   against the post-warmup re-baseline, not the 2026-04-18..19 numbers
   in this document.
5. Note the warmup-and-re-baseline step in the Phase B PR description so
   the comparison can be reproduced.

**Not a Phase B blocker.** B1–B5 code can land on schedule; the addendum
only constrains the *measurement* step at the end of the lane. The
existing test pack (57 tests in "Baseline verification") still gates
correctness independently of cache warmth.

**Cross-reference.** The destructive-default pattern that caused this
contamination is logged as episodic memory 10315 alongside the parallel
`memory_revise` matcher incident — same shape, different domain. A
follow-up lane (not this one) should add precondition gates to both
tools.
