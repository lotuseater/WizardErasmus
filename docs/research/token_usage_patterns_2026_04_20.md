# Token Usage Patterns — 2026-04-20

## Context

Scan of 5 recent heavy transcripts (> 1 MB each) in
`C:\Users\Oleh\.claude\projects\*\*.jsonl` over the last 2–3 weeks
(post-cache landing). Goal: find where cache/hooks/tools/skills can cut
real token spend, not just theoretical hit rate.

## Per-conversation token accounting

| Conversation | Input | Output | Cache Read | Cache % | Asst turns | Max/turn |
|---|---|---|---|---|---|---|
| Serial-to-Google-Doc (d238ad55) | 151 K | 2.14 M | 938.6 M | 98 % | 10 104 | ~19 K |
| Serial-to-Google-Doc-topdown (e360577a) | 86.9 K | 940.6 K | 901.0 M | 98 % | 5 178 | ~18 K |
| Wizard-Erasmus (31c9b84a) | 60.0 K | 334.1 K | 174.3 M | 96 % | 1 637 | ~37 K |
| Wizard-Erasmus (bacc28e2) | 17.8 K | 1.16 M | 253.0 M | 96 % | 1 644 | ~11 K |
| Wizard-Erasmus (48b5babe) | 4.2 K | 219.9 K | 140.2 M | 97 % | 1 285 | ~3.3 K |
| **Totals** | 320 K | 4.79 M | **2.41 B** | **97.5 %** | 19 848 | — |

Cache-read tokens are excellent (97 % +). But the cache-creation cost
is substantial (17.75 M written per long session) and conversation
patterns reveal three hotspots the cache alone doesn't fix.

## Three hotspots

### Hotspot 1 — Pathological same-file re-reads

Most-read files per conversation:

- `analysis_engine.py` — **450 reads**
- `report_sections.py` — 305 reads
- `app_window.cpp` — 184 reads
- `method_search.py` — 146 reads
- `json_bridge.cpp` — 124 reads

Every Read re-enters the context as a fresh tool-result until
compaction. Even with 100 % cache hits on the tool call itself, the
conversation carries 450× the content. Conservative estimate:
**~3–5 M tokens wasted on re-read churn across 5 conversations.**

### Hotspot 2 — Low-value Bash chatter

- `cd <project>` invocations: **497 + 310 + 238 = 1 045** across 3
  conversations.
- `python -c` one-liners: 238.

Each is ~200–400 tokens round-trip. Total wasted: **~418 K tokens**
across the 3 sessions. The cache can't help — these are stateful shell
changes, not cacheable reads.

### Hotspot 3 — Cache-creation bloat

Serial-to-Google-Doc writes **17.75 M cache-creation tokens** against
938.6 M cache reads — ~1.9 % write ratio, healthy but large in
absolute terms. If ~30 % of writes don't get reused within the 5 min
TTL window (expired), that's **~1.6 M tokens** paid for ephemeral
context that never pays back.

## Ten proposed interventions

| # | Subsystem | Impl hint | Expected token Δ/conv |
|---|---|---|---|
| 1 | Hook | PreToolUse warning on 3rd+ Read of same file within 3 turns | ~270 K |
| 2 | Skill | `/summarize [file]` produces 500-tok outline, caches it | ~139 K |
| 3 | Tool | **Bash output size cap** (first 4 KiB + last 2 KiB + footer) | **~200 K** |
| 4 | Hook | Suppress redundant `cd X` when cwd already equals X | ~59 K |
| 5 | Cache | TTL bump on `git log --oneline` 300s→1800s | ~50 K |
| 6 | Skill | `/slice [file] [s] [e]` — read line ranges only | ~2.1 M |
| 7 | Hook | PostToolUse warn on > 20 KB Grep result | ~100 K |
| 8 | Memory | **"Hot file" outline saved on 3rd Read** | **~500 K** |
| 9 | Skill | `/context-gc` drops oldest tool_results when cache-read share < 40 % | ~200 K |
| 10 | Hook | Batch identical tool_calls within one turn | ~100 K |

## What we're shipping and why

- **T1 (#3)** — biggest safe single lever. Pure PostToolUse hook;
  preserve the full output in the cache, truncate only what goes back
  into the context.
- **T2 (#8)** — attacks the 450× re-read pattern directly. Stores a
  compact symbol outline so the next turn can Grep line ranges instead
  of re-Reading. Gated on file size > 3 000 lines and specific
  extensions to avoid spurious outlines.

Together these are ~**700 K tokens/conversation** saved on the heavy
cases, with modest code (one new/extended hook + one helper).

## What we're NOT doing (and why)

- **#1 / #7 warnings** — soft nudges; model will ignore them. Ship
  structural hooks (T1, T2) instead.
- **#2 / #6 `/summarize` + `/slice` skills** — great features, but
  deserve their own plan with proper skill scaffolding. T2's outline
  memory is the incremental step toward the same outcome.
- **#4 `cd` suppression** — small gain, low complexity; save for a
  micro-cleanup batch.
- **#5 TTL bump** — already conservative; will need an explicit tag to
  tune safely.
- **#9 `/context-gc`** — proper aggressive compaction belongs to a
  skill redesign; skip for now.
- **#10 in-turn dedup** — rare; the model usually emits one tool-call
  per unique query within a turn.

## References

- Transcripts scanned:
  `C:\Users\Oleh\.claude\projects\*-Serial-to-Google-Doc-*\{d238ad55,e360577a}.jsonl`
  and `…-Wizard-Erasmus\{31c9b84a,bacc28e2,48b5babe}.jsonl`.
- `src/mcp/hooks/posttool_cache_hook.py` — landing point for T1.
- `src/mcp/session_tracker_hook.py:140` — landing point for T2's
  `file_reads` counter.
- `mcp__wizard__search_symbols` — outline extraction for T2.
