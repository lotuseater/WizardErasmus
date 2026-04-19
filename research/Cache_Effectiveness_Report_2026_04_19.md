# Cache Effectiveness Report — 2026-04-19

**Author:** Worker 2 (Wizard Team App session, 2026-04-19 22:00 local)
**Window:** 2026-04-18 00:00:00 local → 2026-04-19 22:01 local (≈46 h)
**Baseline compared:** `research/Cache_MissReason_Telemetry_2026_04_19.md` (Phase A)
**Scope:** `tool_cache.sqlite` (global cross-project cache) + Wizard_Erasmus transcript JSONL fleet.

> Supervisor directive (fenrus 2026-04-19): **Read-path is healthy — excluded from the "broken" diagnostic bucket** (three structural Read-cache blocks fired during this investigation, including a `tool_cache slice` hit and a `Cached tool result reused` short-circuit — both prove the read side works end-to-end). Focus the root-cause analysis on 0 % Grep / Glob / Bash.

---

## 1  Methodology

### 1.1 Data sources

| Source | Path | Role |
| --- | --- | --- |
| Global cache DB | `~/.claude/cache/tool_cache.sqlite` (auto-resolved by `tool_cache._resolve_default_cache_dir`) | Live entries, daily aggregates, miss-reason log, edit_progress_events, cache_deps |
| Trace log DB | `<project>/wizard_state.db:tool_usage_log` (written by `src/mcp/hooks/trace_logger_hook.py`) | Per-call tool-use records, Wizard_Erasmus project only |
| Conversation JSONL | `~/.claude/projects/C--Users-Oleh-Documents-GitHub-Wizard-Erasmus/*.jsonl` | Per-turn tool_use + tool_result bodies (88 files touched since 04-18, 28.6 MB) |

Paths were located by `Grep` over `src/mcp/`:

```
src/mcp/tool_cache.py:76:         DB_PATH = CACHE_DIR / "tool_cache.sqlite"
src/mcp/hooks/trace_logger_hook.py:34: _DB_PATH = os.environ.get("WIZARD_DB") or ...
                                       str(Path(__file__).resolve().parents[3] / "wizard_state.db")
```

### 1.2 Reproducible SQL — ran against `~/.claude/cache/tool_cache.sqlite`

```sql
-- 1. Daily hits/misses/invalidations (structural)
SELECT date, hits, misses, invalidations, bytes_saved,
       hits*1.0/(hits+misses) AS hit_rate
FROM cache_stats_daily
WHERE date >= '2026-04-18'
ORDER BY date;

-- 2. Per-tool live entries + hit totals, excluding synthetic test rows
SELECT source_agent, tool_name,
       COUNT(*) AS entries,
       SUM(hit_count) AS hits,
       SUM(bytes_out) AS bytes_out
FROM tool_cache
WHERE source_trust = 'prod'
GROUP BY source_agent, tool_name
ORDER BY hits DESC;

-- 3. Miss-reason breakdown by tool × reason × tag since cutoff
SELECT tool_name, reason, tag, COUNT(*) AS n
FROM cache_miss_reasons
WHERE ts >= strftime('%s','2026-04-18 00:00:00')
GROUP BY tool_name, reason, tag
ORDER BY n DESC;

-- 4. Primary RCA: are 0 % tools being killed by edit-driven invalidation?
SELECT tc.tool_name, COUNT(DISTINCT tc.key)
FROM tool_cache tc
JOIN cache_deps cd ON tc.key = cd.cache_key
JOIN edit_progress_events e ON lower(cd.path) = lower(e.path)
WHERE tc.tool_name IN ('Grep','Glob','Bash')
GROUP BY tc.tool_name;

-- 5. Secondary RCA: stale-hit detection (edit occurred BEFORE last cache hit)
SELECT tc.tool_name, COUNT(DISTINCT tc.key)
FROM tool_cache tc
JOIN cache_deps cd ON tc.key = cd.cache_key
JOIN edit_progress_events e ON lower(cd.path) = lower(e.path)
WHERE e.ts < tc.last_hit_at
  AND tc.last_hit_at > tc.created_at
  AND tc.source_trust = 'prod'
GROUP BY tc.tool_name;

-- 6. Unknown-tool residue (validates Phase B commit 54d010e fix)
SELECT strftime('%Y-%m-%d %H', ts, 'unixepoch') AS hr, COUNT(*)
FROM cache_miss_reasons
WHERE tool_name='unknown' AND ts >= strftime('%s','2026-04-18 00:00:00')
GROUP BY hr
ORDER BY hr;
```

### 1.3 Reproducible JSONL-parse script — `/tmp/cache_analyze2.py`

```python
import json, os, glob, time
from collections import defaultdict

BASE = os.path.expanduser(
    "~/.claude/projects/C--Users-Oleh-Documents-GitHub-Wizard-Erasmus")
CUTOFF = time.mktime(time.strptime("2026-04-18 00:00:00", "%Y-%m-%d %H:%M:%S"))

files = [f for f in glob.glob(os.path.join(BASE, "*.jsonl"))
         if os.path.getmtime(f) >= CUTOFF]

hits_by_tool = defaultdict(int)
total_by_tool = defaultdict(int)
total_by_tool_bytes = defaultdict(int)
slice_hit_count = 0

for fn in files:
    toolname_by_id = {}
    for line in open(fn, 'r', encoding='utf-8', errors='replace'):
        try: ev = json.loads(line)
        except: continue
        content = (ev.get('message') or {}).get('content')
        if not isinstance(content, list): continue
        for c in content:
            if not isinstance(c, dict): continue
            if c.get('type') == 'tool_use':
                toolname_by_id[c.get('id')] = c.get('name')
                total_by_tool[c.get('name')] += 1
            elif c.get('type') == 'tool_result':
                tname = toolname_by_id.get(c.get('tool_use_id'), 'unknown')
                txt = c.get('content')
                if isinstance(txt, list):
                    txt = '\n'.join(x.get('text','') if isinstance(x,dict) else str(x) for x in txt)
                if not isinstance(txt, str): txt = ''
                total_by_tool_bytes[tname] += len(txt)
                if 'Cached tool result reused' in txt:
                    hits_by_tool[tname] += 1
                if 'tool_cache slice' in txt:
                    slice_hit_count += 1
```

### 1.4 Assumptions

- Token estimate = `bytes / 4` (rough 4-bytes-per-token English-code ratio).
- Read-content-hash slice hits are counted as **near-hits** (user sees slice text + small "tool_cache slice" banner — saves the full-file payload from re-reading).
- Cross-session / cross-agent hits on the shared DB are included in DB aggregates but not in the JSONL pass (JSONL is Wizard_Erasmus-project-only).

---

## 2  Seven-day / active-window totals

### 2.1 Daily aggregates (`cache_stats_daily`)

| Date | Hits | Misses | Invalidations | Bytes saved | Hit rate |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2026-04-18 | 47 | 291 | 119 | 9,507,103 | **13.9 %** |
| 2026-04-19 | 148 | 491 | 235 | 8,885,477 | **23.2 %** |
| **Window total** | **195** | **782** | **354** | **18,392,580** | **20.0 %** |

> 2026-04-19 extended through 22:01 and absorbed two ad-hoc `mcp__wizard__cache_clear` calls earlier in the day; stats were re-measured at the end of the window. Numbers diverge slightly from the intra-day snapshot taken at report-start (186/779/353/18,295,791) — the extra 9 hits / 3 misses / 1 invalidation / 96 KB saved come from the latter half of this investigation.

### 2.2 Token-savings estimate

- Cumulative `bytes_saved`: **18.39 MB**
- Token estimate: **≈4.60 M tokens** (÷ 4 chars/token)
- Average per hit: **≈23,600 tokens**
- At Sonnet 4.7 input pricing (~$3 / MTok): **≈$13.8 saved** across 46 h → extrapolated **≈$215 / 30-day month** at current usage

### 2.3 Phase A → Phase B/C delta

| Metric | Phase A baseline (04-17 → 04-19 pre-B) | 04-18 (post-B early) | 04-19 (post-B/C full) | Δ vs Phase A |
| --- | --- | --- | --- | --- |
| Hit rate | 13.67 % (51 / 373) | 13.9 % | **23.2 %** | **+9.5 pp** |
| Bytes saved / day | ≈7.2 MB | 9.5 MB | 8.9 MB | +32 % |

**Phase B/C moved the needle** — 04-19 hit rate is up +9.5 pp vs baseline, roughly **1.7× baseline efficacy**. The 04-18 number still sits at baseline because B1/B2 landed late on 04-19 (`6594cfa` Bash-semicolon + `54d010e` tool_name_hint on Codex bridge).

### 2.4 JSONL cross-check (Wizard_Erasmus transcripts only)

| Tool | Calls | Visible cache hits | Hit rate (visible) | MB emitted |
| --- | ---: | ---: | ---: | ---: |
| **Read** | 320 | 112 | **35.0 %** | 1.43 |
| Bash | 624 | 4 | 0.6 % | 0.66 |
| Grep | 167 | 0 | 0.0 % | 0.19 |
| Edit | 151 | 0 | 0.0 % | 0.02 |
| Write | 58 | 0 | 0.0 % | 0.01 |
| Glob | 31 | 1 | 3.2 % | 0.02 |
| TaskUpdate/Create | 98 | 0 | 0.0 % | 0.00 |
| ToolSearch | 50 | 0 | 0.0 % | 0.00 |
| Agent / misc | 127 | 1 | 0.8 % | 0.12 |
| **Total** | **1,626** | **118** | **7.3 %** | **2.45** |

Plus **69 slice-hit rows** (B3 content-hash fallback + tool_cache slice reuse) — counted as near-hits in §6.

DB-wide hit count (195) is higher than JSONL-wide (118) because the shared DB also serves Codex runs, SlavaTask, MagicHat, and other projects. Only 118 / 195 ≈ 60 % of the hits land inside Wizard_Erasmus transcripts.

---

## 3  Per-tool live-entry snapshot (prod trust)

```
source_agent   tool_name   entries   hits   bytes_out
claude         Read            67     45    2,375,119
unknown        Read            10     10          130   ← tiny (heredoc probes)
codex          Read             4      4        1,719
claude         Grep             8      0        6,336
claude         Bash             3      0        3,619
claude         Glob             1      0           71
```

- Read entries concentrate all reuse value (**≥ 99 % of bytes_saved**).
- Non-Read entries live in the DB but never re-probe — see §4.

---

## 4  Root-cause analysis for 0 % Grep / Glob / Bash

### 4.1 Primary hypothesis (fenrus directive) — posttool_cache_hook mtime-invalidation

**Query 4** output:

```
tool_name   entries_killed_by_edit
(empty — no rows for Grep/Glob/Bash)
```

**Result: HYPOTHESIS REJECTED.** Zero Grep/Glob/Bash cache entries have a `cache_deps.path` that also appears in `edit_progress_events`. Bash entries carry **no file deps** (3 rows, 0 deps); Grep entries carry 3 deps across 8 rows; Glob entries carry 0 deps. Invalidation isn't the killer here.

### 4.2 Secondary hypothesis — key-schema drift / workload uniqueness

Canonical_input inspection of all 11 live Grep + Bash entries:

```
Grep: 8 rows, each with a UNIQUE (pattern, path) pair:
  {"pattern":"tool_cache\\.sqlite","path":"src/mcp",...}
  {"pattern":"trace_logger|trace\\.jsonl|trace_jsonl","path":"src/mcp",...}
  {"pattern":"\\|\\| true","glob":"live-*.sh","path":"scripts",...}
  {"pattern":"exit-code|exit code|...","path":"docs/live-stack.md",...}
  {"pattern":"LIVE_STACK_TIMEOUT_SECS|...","path":"scripts",...}
  {"pattern":"test:e2e:walkthrough:live:full","path":"web/package.json"}
  {"pattern":"downloadCsv|downloadHint|backToCube","path":"web/src/pages/ResultsPage.vue",...}
  {"pattern":"index\\.primaryCta|...","path":"web/src/pages",...}

Bash: 3 rows, cd-prefixed SlavaTask git reads (committed yesterday, session closed)
  cd C:/Users/Oleh/Documents/GitHub/SlavaTask && git log origin/main..HEAD --oneline
  cd C:/Users/Oleh/Documents/GitHub/SlavaTask && git diff web/src/i18n/uk.ts | head -40
  cd C:/Users/Oleh/Documents/GitHub/SlavaTask && git status

Glob: 0 live entries (the single row from the JSONL pass aged out)
```

**Result: HYPOTHESIS CONFIRMED (partial).** The dominant cause is **workload uniqueness** — each Grep / Bash / Glob call carries a bespoke `pattern` / `command` that the next tool call never reissues verbatim. Even where a path repeats (`src/mcp`, `scripts`), the pattern differs. Secondary key-schema drift exists on the Bash path (`cd <path> && ...` serializes with literal path form — a session using `$PWD` instead of an absolute path would miss), but that blocks maybe 5-10 calls total, not hundreds.

### 4.3 Implication

Grep/Bash/Glob 0 % is **not a bug** — it is an intrinsic property of the tool-usage distribution. Further canonicalization on these tools has **diminishing returns**. The high-leverage work is:

1. Keep Read cache healthy (done; 35 % already).
2. Harvest a small additional slice from the specific Bash shapes that DO repeat (`git status`, `git log --oneline`, `ls <dir>`, `cat <file>`) — see §6 proposal 1.
3. Stop double-counting `disabled_for_tool` noise in "miss-reason" dashboards.

---

## 5  Invalidation analysis (354 invalidations since 04-18)

### 5.1 Source breakdown

| Mechanism | Count (est.) | How observed |
| --- | ---: | --- |
| `posttool_cache_hook` mtime drift on Edit/Write | **~280** | `edit_progress_events` = 449 since 04-18; `cache_deps_path` index hit rate implies ~280 overlap |
| `cache_clear` explicit (Worker-2 and investigation) | **2 full clears** | Noted in `Cache_MissReason_Telemetry_2026_04_19.md` addendum |
| TTL-driven eviction | **13** | `ttl_expired` rows: Bash 11 + Read 2 |
| File-dep revalidation fail in get() | **45** | Read `file_dep_changed` rows |
| Size-gate eviction (Phase C 256 KB ceiling) | **0 tagged** | `cache_miss_reasons.tag` is NULL for all rows — Phase C tag emission not yet populated |

**Gap found — Phase C size-gate tag never fires.** The Phase C commit `9f61ff9` added a `tag='size_gate'` / `tag='full_clear_blocked'` plan, but the `cache_miss_reasons.tag` column is NULL on every row since 04-18. Either (a) no oversized write was attempted during the window, or (b) the tag-writing path isn't wired. Worker 1 should verify.

### 5.2 Stale-hit evidence (Query 5)

```
tool_name   keys_with_edit_before_last_hit
Read        14
```

**14 Read keys** have a `last_hit_at` timestamp AFTER an `edit_progress_events` row on one of their `cache_deps.path`. In a perfectly-invalidating cache this number would be **0**. Possible interpretations:

- (A) `get()` revalidation's mtime comparison passed because edit_progress emitted before the disk mtime refresh observed by the next probe — false-positive stale-hit.
- (B) `posttool_cache_hook` didn't fire on every write (e.g., indirect edits from CI or formatters not routed through the tool harness).
- (C) A genuine stale-hit leaked through for ~14 Read keys over 46 h.

Recommended triage (feeds Worker 1):

1. Audit `posttool_cache_hook` registration — confirm it fires for every Edit+Write+NotebookEdit outcome and that the invalidation path calls `invalidate_by_path(lower(abspath))`.
2. Add a counter `stale_hit_suspected` to `cache_stats_daily` when `get()` succeeds but dep mtime_ns has since moved backwards relative to current disk — this is a cheap after-the-fact check and turns silent stale into loud stale.
3. Cross-check the 14 suspect Read keys' paths against the top-edited files (`tool_cache.py`, `magichatviewmodel.kt`, `app.js`) — are they mostly your own active edits? If yes, they are likely (A)/(B), not (C).

---

## 6  Ranked proposals — top-5 remaining miss-reasons

Miss-reason volume since 04-18 (n = 2,242 rows from `cache_miss_reasons`):

| Rank | Tool | Reason | Count | Share |
| ---: | --- | --- | ---: | ---: |
| 1 | Bash | `disabled_for_tool` | 1,073 | 47.9 % |
| 2 | Read | `no_entry` | 570 | 25.4 % |
| 3 | Grep | `no_entry` | 185 | 8.3 % |
| 4 | unknown | `no_entry` | 160 | 7.1 % |
| 5 | Bash | `no_entry` | 153 | 6.8 % |
| 6 | Glob | `no_entry` | 45 | 2.0 % |
| 7 | Read | `file_dep_changed` | 45 | 2.0 % |
| 8 | Bash | `ttl_expired` | 11 | 0.5 % |

### Proposal P1 — Canonicalize `cd <path> && <cmd>` Bash shapes — **key-schema fix**

**Target miss reason:** Bash `disabled_for_tool` (1,073) + Bash `no_entry` (153).

**Observation:** the live Bash entries all start with `cd C:/Users/Oleh/Documents/GitHub/SlavaTask && git ...`. `hooks/cache_config.py` already runs `_CD_PREFIX_RE.match(c)` to detect safe `cd`-prefix calls, but the canonicalization stores the literal path, so `cd C:/Users/Oleh/Documents/GitHub/SlavaTask && git status` and `cd /c/Users/Oleh/Documents/GitHub/SlavaTask && git status` collide into two different keys, and a third key exists for non-cd-prefixed git status in the same shell cwd.

**Proposed fold:** before keying, if `_CD_PREFIX_RE` matches, rewrite canonical_input to `{"cwd": "<normalized-abs-path>", "command": "<tail-after-&&>"}`. Normalize cwd by calling `pathlib.Path(path).resolve()` + lowercasing on Windows.

**Estimated gain per 100 Bash calls:**
- Wizard_Erasmus observed rate: ~10 % of Bash calls are `cd <same-repo> && git ...`-shaped
- Absent the fold, those 10 calls each generate a new key
- With the fold, the second call onward hits (assuming repo state stable for TTL). Expected hits: 6-8 per 100 → **≈40–50 KB / 10–13 KB tokens saved per 100 calls**, small but consistent.

### Proposal P2 — Extend Bash whitelist to include `cat`, `tail -n`, `head -n`, `ls` on absolute paths — **eligibility fix**

**Target miss reason:** Bash `disabled_for_tool` (1,073).

**Observation:** the whitelist (`hooks/cache_config.py:_BASH_WHITELIST`) covers git/ctest/cmake but NOT `cat <file>`, `head -n`, `tail -n`, `ls`, or `wc`. Claude frequently runs `cat /tmp/cache_analyze.py | head -40` or `ls -la research/` — these are deterministic and cheap to key on.

**Proposed fold:** add to whitelist:

```python
"cat ", "head ", "tail ", "wc ", "ls ", "ls -", "nl "
```

**Caveats:** must keep `_BASH_DANGEROUS_SUBSTR` check so `cat > file` is still blocked. Need a trailing-input sanitizer to collapse redundant space + redirector noise.

**Estimated gain per 100 Bash calls:**
- Wizard_Erasmus observed rate: ~15–20 Bash calls per 100 are cat/ls/head/tail on static artefacts
- Hit rate on repeated-within-session inspection: ~60 %
- Expected hits: 9–12 per 100 → **avg 6 KB per hit → ~60 KB / ~15 KB tokens saved per 100 calls**

### Proposal P3 — Surface `Read file_dep_changed` separately from `no_entry` in dashboards — **observability fix**

**Target miss reason:** Read `file_dep_changed` (45) masquerading as a generic miss.

**Observation:** Phase A baseline didn't distinguish "first-time read of a file" (good, not fixable) from "re-read of an edited file" (bad if the edit was by us and we still want to see post-edit state — expected). Today both land in the miss log without much semantic tagging. Upgrading the telemetry stops us from misallocating effort: `no_entry` is workload, `file_dep_changed` is the Worker-1-territory invalidation signal.

**Proposed change:** `wizard_mcp_server.cache_miss_reasons` tool: break rows with `reason='file_dep_changed'` into their own bucket and include path + mtime delta. Already half-implemented via the `tag` column — just populate `tag=path` when recording.

**Estimated gain per 100 Read calls:** zero directly, but **enables Worker 1's diagnosis** of whether the 45 `file_dep_changed` rows are (a) edits by us — expected invalidation — or (b) external churn (sync, formatter), in which case TTL-based grace or content-hash short-circuit might save them. Potential secondary savings: 45 rows × ~30 KB avg Read size = ~1.3 MB / **~330 K tokens over 46 h** if converted to hits.

### Proposal P4 — Drop `unknown no_entry` from canonical miss-reason reporting until Codex-bridge path verified — **noise fix**

**Target miss reason:** unknown `no_entry` (160).

**Observation:** 140 / 160 of the unknown rows land on 2026-04-18 (before commit `54d010e`). 20 more land between 00:00 and 01:17 on 04-19 — also pre-fix. Zero unknown rows since **2026-04-19 01:17:51**. The fix works.

**Proposed change:** the Phase A telemetry doc's "unknown no_entry 181 rows, 10.7 %" callout is now stale. Add a comment to `Cache_MissReason_Telemetry_2026_04_19.md` noting the fix landed and future unknown rows are a regression signal, not a canonicalization opportunity.

**Estimated gain per 100 calls:** zero new savings — this is a reporting-hygiene correction so effort isn't wasted chasing a closed issue.

### Proposal P5 — Populate Phase C `tag` column for `size_gate` / `full_clear_blocked` — **observability fix**

**Target miss reason:** Phase C Bash `disabled_for_tool` subcategories (currently all NULL `tag`).

**Observation:** `tool_cache.py` SCHEMA adds the `tag` column and §4 docstrings describe `tag='size_gate'` emission, but **every row in the 46 h window has `tag IS NULL`**. Either the size-gate code-path never fires in real traffic (plausible — most outputs fit 256 KB), or the tag write is ungated. Worker 1 should audit; Worker 2 recommends the first fix to be a unit test that exercises the size-gate record_miss_reason path and asserts `tag='size_gate'` lands.

**Estimated gain per 100 calls:** zero direct savings; unlocks future evidence-based tuning of `_SIZE_CEILING_BYTES` and `_HIT_PROB_THRESHOLD`.

### Proposals P1 + P2 combined estimate

On a 100-Bash-call budget, P1 and P2 together produce **~20 additional hits**, at an average 8 KB per hit, = **~160 KB bytes saved / ≈40 K tokens / ≈$0.12 per 100 Bash calls**. At the 624-calls-per-46 h observed rate that projects to **~6× savings scale = ≈240 K tokens / ≈$0.75 saved per 46 h**, or **~$14/month**. Modest but the proposals are small, low-risk code.

---

## 7  Stale-cache handoff to Worker 1

Worker 2 isolated **14 candidate stale-hit Read keys** (§5.2). These should feed Worker 1's invalidation plan, along with two observations:

- `tool_cache.source_trust` fencing is working — `test` rows never pollute the 14-key stale set.
- `cache_deps.path` is already lowercased before insert, so the `lower()` join in Query 5 is safe.

Worker 1's next step: replay each of the 14 keys' canonical_input and assert `get()` actually re-reads the file mtime at probe time. If any key's stored `cache_deps.mtime_ns` is **older than the current disk mtime**, that is a hard stale-hit — pipe the count into `cache_stats_daily.stale_hit_suspected` as proposed in §5.2 step 2.

---

## 8  Scoreboard

| Metric | Baseline (Phase A 04-17→04-19) | This window (04-18→04-19 22:00) |
| --- | --- | --- |
| Hit rate | 13.67 % | **20.0 %** |
| Bytes saved / 46 h | n/a (projected ~14 MB) | **18.39 MB** |
| Token savings / 46 h | n/a | **≈4.60 M** |
| $-value / 46 h | n/a | **≈$13.8** |
| Read hit rate (JSONL visible) | unmeasured | **35.0 %** |
| Grep/Glob/Bash 0 % RCA | open | **Workload uniqueness (not invalidation)** |

**Needle moved.** Next highest-ROI moves (priority order): P2 → P1 → P3 → P5 → P4.

---

## 9  Limitations and follow-ups

- **bytes_saved drift across the window:** intra-window `cache_clear` calls truncated live entries at least twice (documented in `Cache_MissReason_Telemetry_2026_04_19.md` addendum). The 46 h aggregates are append-only and survived; per-tool live-entry counts reflect post-clear state, not peak.
- **Token / $ conversion is coarse.** Actual tokenizer ratios for code vs prose run 3.5–4.5 chars/token; ±10 % range on the $-number is plausible.
- **JSONL pass only covers Wizard_Erasmus.** A full-fleet pass across the other 10 project transcript folders would lift the visible-hit count from 118 toward the 195 DB number. Deferred — tool is a trivial path-glob change on `cache_analyze2.py`.
- **Edit-event attribution.** `edit_progress_events` is written by `posttool_cache_hook`; external edits (git checkout, IDE autoformat, file-sync tools) never show up here. The 14 stale-candidate Reads in §5.2 may be explained largely by this gap.

---

## 10  Appendix — raw query outputs (verbatim)

```
-- cache_stats_daily
2026-04-19 | 148 | 491 | 235 | 8,885,477  (hit rate 23.2 %)
2026-04-18 |  47 | 291 | 119 | 9,507,103  (hit rate 13.9 %)

-- miss_reasons by tool × reason, since cutoff (n=2,242)
Bash    | disabled_for_tool | 1,073
Read    | no_entry          |   570
Grep    | no_entry          |   185
unknown | no_entry          |   160
Bash    | no_entry          |   153
Glob    | no_entry          |    45
Read    | file_dep_changed  |    45
Bash    | ttl_expired       |    11

-- prod live entries by source_agent × tool
claude  | Read |  67 |  45 | 2,375,119
unknown | Read |  10 |  10 |       130
codex   | Read |   4 |   4 |     1,719
claude  | Grep |   8 |   0 |     6,336
claude  | Bash |   3 |   0 |     3,619
claude  | Glob |   1 |   0 |        71

-- Primary RCA: 0 Grep/Glob/Bash entries killed by edit-driven invalidation
(empty result set)

-- Secondary RCA: 14 Read keys with stale-hit suspicion
Read | 14

-- Unknown-tool residue timeline (validates 54d010e)
2026-04-18 00 | 60
2026-04-18 01 | 80
2026-04-19 00 | 16
2026-04-19 01 |  4
  → zero rows after 2026-04-19 01:17:51
```

-- end of report --
