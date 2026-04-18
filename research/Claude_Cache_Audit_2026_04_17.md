# Claude Cache Audit on This PC

Date: 2026-04-17

## Scope

This document studies the Claude caching setup currently active on this PC, using:

- `C:\Users\Oleh\.claude\settings.json`
- `C:\Users\Oleh\.claude\cache\tool_cache.sqlite`
- `C:\Users\Oleh\.claude\history.jsonl`
- `C:\Users\Oleh\.claude\projects\...\*.jsonl`
- `data/cache_stats.json`
- `src/mcp/tool_cache.py`
- `src/mcp/hooks/pretool_cache_hook.py`
- `src/mcp/hooks/posttool_cache_hook.py`
- `src/mcp/hooks/cache_config.py`

No implementation changes were made. This is research plus proposed improvements only.

## Executive Summary

There are two distinct cache layers in use on this PC:

1. Anthropic prompt caching inside Claude itself.
2. A local cross-project tool-result cache implemented in Wizard Erasmus hooks.

The prompt cache is already working very well and is carrying most of the real token savings.

The local tool cache is working functionally, but its current real-world hit rate is still low. The strongest evidence is:

- Prompt cache share in a recent `Wizard_Erasmus` session: about `96.0%`
- Prompt cache share in a recent `MagicHat` session: about `79.6%`
- Local tool cache 7-day hit rate: `13.88%`
- Local tool cache 7-day totals: `132 hits`, `819 misses`, `511 invalidations`

Main conclusion:

- Claude’s built-in prompt cache is already very effective.
- The local tool cache is useful, but it currently misses too often on the exact workflows the user does most: repeated partial file reads, code archaeology with varied grep args, and shell commands wrapped in `cd ... && ...` or pipelines.
- The current metrics are also partially polluted by synthetic test data in the production cache DB.

## What Is Implemented Now

### 1. Anthropic prompt cache

Claude transcript JSON includes usage fields such as:

- `cache_read_input_tokens`
- `cache_creation_input_tokens`

This is the server-side prompt/prefix cache. It is not controlled by the local SQLite tool cache.

### 2. Local tool-result cache

`C:\Users\Oleh\.claude\settings.json` confirms active hook wiring:

- `PreToolUse` calls `src/mcp/hooks/pretool_cache_hook.py`
- `PostToolUse` calls `src/mcp/hooks/posttool_cache_hook.py`

The cache DB is:

- `C:\Users\Oleh\.claude\cache\tool_cache.sqlite`

Current schema includes:

- `tool_cache`
- `cache_deps`
- `cache_stats_daily`
- `cache_miss_reasons`

Cacheable tool classes currently include:

- `Read`
- `Grep`
- `Glob`
- selected safe `Bash`
- selected Wizard MCP tools
- selected Serena tools
- selected Context7 tools

Configured TTLs currently include:

- `Read`: `0` seconds, relying on file dependency validation
- `Grep`: `600`
- `Glob`: `1200`
- `Bash`: `60`

## Current Prompt Cache Findings

### Recent `Wizard_Erasmus` session

From:

- `C:\Users\Oleh\.claude\projects\c--Users-Oleh-Documents-GitHub-Wizard-Erasmus\38f07067-064d-447c-8ac6-4583d0621969.jsonl`

Aggregated assistant usage:

- messages: `611`
- input tokens: `926`
- cache read tokens: `66,910,709`
- cache creation tokens: `2,775,815`
- output tokens: `370,634`
- prompt-cache share: about `96.02%`

Recent turns in that session consistently show per-turn `cache_read_input_tokens` around `143k` to `156k`.

### Recent `MagicHat` session

From:

- `C:\Users\Oleh\.claude\projects\c--Users-Oleh-Documents-GitHub-MagicHat\e111a225-a94e-4480-b6ef-c96a5e0dba75.jsonl`

Aggregated assistant usage:

- messages: `35`
- input tokens: `85`
- cache read tokens: `1,570,111`
- cache creation tokens: `402,218`
- output tokens: `25,679`
- prompt-cache share: about `79.60%`

### Interpretation

The built-in prompt cache is already doing the heavy lifting for token savings. Any local cache work should be justified mainly by:

- lower tool latency
- fewer redundant tool invocations
- better session continuity across projects

It should not be sold primarily as the source of the biggest token savings, because Claude’s own prompt cache already dominates that.

## Current Local Tool Cache Findings

### 7-day exported stats

From `data/cache_stats.json`:

- hits: `132`
- misses: `819`
- invalidations: `511`
- hit rate: `0.1388`
- bytes saved: `541,867`
- KB saved: `529.2`
- DB size: `3,612,672`

Per-tool snapshot:

- `Grep`: `14` entries, `33` hits
- `Read`: `21` entries, `1` hit
- `mcp__wizard__project_detect`: `1` entry, `1` hit
- `Bash`: `6` entries, `0` hits
- `Glob`: `7` entries, `0` hits

### Direct DB findings

From `tool_cache.sqlite`:

- live rows: `49`
- total hit_count across rows: `35`
- total bytes stored in rows: `148,030`
- distinct projects represented: `3`
- distinct tools represented: `5`

Per-project live rows and accumulated hits:

- `c:/users/oleh/documents/github/magichat`: `31` rows, `1` hit
- `c:/users/oleh/documents/github/wizard_erasmus`: `21` rows, `1` hit
- `c:/users/test/project_b`: `1` row, `33` hits

### Miss reason findings

From `cache_miss_reasons` over the last 14 days:

- `no_entry`: `39`
- `disabled_for_tool`: `33`

Breakdown:

- `Bash` + `disabled_for_tool`: `33`
- `Read` + `no_entry`: `26`
- `Bash` + `no_entry`: `6`
- `Grep` + `no_entry`: `6`

### Important distortion in current stats

The top hit entry is:

- tool: `Grep`
- project: `c:/users/test/project_b`
- canonical input preview: `grep foo`
- hit_count: `33`

This is clearly synthetic/test data and currently dominates the visible tool-cache hit picture.

That means the current cache metrics overstate practical success in real project work. Real human workflows in `Wizard_Erasmus` and `MagicHat` show many cache stores, but very few actual hits.

## What Older Claude Talks on This PC Suggest About Use Cases

### Project distribution

From `C:\Users\Oleh\.claude\history.jsonl`, the top projects by prompt count are:

- `Wizard_Erasmus`: `514`
- `Serial_to_Google_Doc_topdown`: `87`
- `DonutGame`: `20`
- `wa-bulk`: `18`
- `lr11xx_DevKit_ranging_demo`: `17`

This strongly supports a cross-project cache design. The user is not working in one repo only.

### Repeated continuation prompts

Repeated prompt counts include:

- `please go on`: `19`
- `go on`: `7`
- `go on please`: `4`

This matters for caching because the user often resumes long-running exploratory work. That means repeated reads and re-greps are a normal workflow pattern, not an edge case.

### Repeated task types seen in history

Older prompts show recurring patterns:

- repo audits and readiness reviews
- reading multiple research docs before implementation
- code archaeology across large repos
- repeated tests and verification runs
- cross-project comparison and borrowing ideas from other repos
- safety/governor verification work

### Concrete examples from transcripts

In `Wizard_Erasmus` session logs:

- many repeated `Read` calls against large research markdown files
- many `Grep` probes in `src/mcp`
- repeated inspection of hook/cache code itself
- frequent git and test shell commands

In `MagicHat` session logs:

- review flow using `ls`, `Read`, `Grep`, tests in `host` and `relay`
- codebase survey behavior that should be cache-friendly in theory

### What these use cases imply

The most valuable cache targets on this PC are not arbitrary. They are:

- repeated file reads of the same file with different offsets/limits
- repeated directory/codebase search with slightly varied grep parameters
- repeated cross-project discovery commands
- repeated read-only shell inspection commands

## Main Problems Observed

### 1. Real tool-cache hits are much lower than the headline stats suggest

The biggest current hit source is a synthetic `grep foo` test key. Real project usage is mostly stores with very few reuses.

### 2. `Read` is underperforming badly

`Read` has many entries but only `1` real hit in current data.

Likely reason:

- reads with different `offset` / `limit` values become different cache keys

Observed examples show the same file being read multiple times with different slices. The cache stores each slice separately, so repeated file work does not coalesce into strong reuse.

This is probably the single biggest local-cache design weakness right now.

### 3. `Bash` is mostly blocked by the whitelist/classifier

`disabled_for_tool` miss reasons are dominated by `Bash`.

Why:

- many real shell commands are wrapped in `cd ... && ...`
- many use pipelines like `| tail -40`
- current safe classifier rejects many such commands

This is correct from a safety perspective, but it means current Bash caching captures only a narrow subset of real read-only shell work.

### 4. `Glob` currently has no visible real wins

Current stats show:

- `Glob`: `7` entries, `0` hits

Possible reasons:

- globs are too unique
- invalidation is too aggressive relative to actual reuse window
- the same tree walks are being expressed with slightly different paths/patterns

### 5. Metrics mix real usage with test traffic

Synthetic cache rows are in the same production DB and skew understanding.

That makes it harder to answer:

- what helps the user in normal work
- which tools deserve more investment

### 6. Agent attribution is incomplete

`data/cache_stats.json` shows:

- `unknown`: `33` hits
- `claude`: `2` hits

That is a sign attribution is not fully clean, at least for historical/test entries.

### 7. High invalidation volume

7-day invalidations are `511`, which is large relative to `132` hits.

That suggests one or more of:

- working sets are very volatile
- invalidation scope is broad
- cache entries are not aligned well with stable units of reuse

## Proposed Improvements

These are proposals only. Nothing below has been implemented in this audit.

### 1. Separate production cache stats from synthetic/test cache traffic

Proposal:

- keep test keys out of the user’s main cache DB, or
- add an explicit namespace/source field for tests and exclude them from default stats

Why:

- current stats are misleading because `c:/users/test/project_b` dominates hit counts

### 2. Change `Read` caching from slice-based reuse to file-based reuse

Proposal:

- cache full-file content keyed by normalized file path + file identity
- satisfy `offset` / `limit` reads by slicing a cached full file in memory

Why:

- current user workflow repeatedly reads different slices of the same file
- current keying treats these as unrelated cache entries
- this is likely the largest realistic hit-rate improvement available

Risk:

- large files need size caps
- binary/huge file behavior must remain safe

### 3. Canonicalize `Read` inputs more aggressively

Proposal:

- normalize missing/default `offset`/`limit`
- optionally collapse equivalent reads where safe

Why:

- same semantic read currently becomes multiple keys too easily

### 4. Improve safe `Bash` normalization instead of only widening the whitelist

Proposal:

- recognize read-only wrappers like `cd <dir> && git status`
- normalize quoting, redundant whitespace, and obvious Windows path variants
- treat some read-only pipeline shapes as safe when both sides are known read-only

Why:

- real shell usage on this PC often uses `cd ... && ...`
- current classifier loses many likely hits without any functional gain

Constraint:

- do not weaken the safety model
- do not cache mutating commands
- the governor requirement remains mandatory

### 5. Improve `Grep` canonicalization

Proposal:

- normalize default parameters such as `head_limit`, `output_mode`, and path formatting
- reduce key fragmentation from harmless argument ordering or representation differences

Why:

- current `Grep` is the strongest real cache candidate
- it already shows some value, so improving canonicalization should pay off

### 6. Add first-class observability for real human value

Proposal:

- report stats by:
  - real vs test
  - project
  - tool
  - miss reason
  - repeat-file families for `Read`

Especially useful metrics:

- hit rate excluding synthetic entries
- top files read repeatedly with different offsets
- top rejected Bash commands that were probably safe/read-only
- top near-duplicate grep signatures

### 7. Warm the cache from prior hot reads at session start

Proposal:

- on session start, preload or prioritize the most reused files/searches for the current project

Why:

- user behavior includes long exploratory sessions and continuation prompts
- repeated startup/context rebuild is common

This should be done carefully. It should optimize common repeated reads, not create large amounts of speculative churn.

### 8. Review invalidation granularity

Proposal:

- inspect what is driving the `511` invalidations
- reduce overly broad invalidation where correctness still remains strong

Why:

- the current invalidation-to-hit ratio looks unfavorable

### 9. Keep positioning honest: tool cache is mainly about latency, not the biggest token savings

Proposal:

- document and present the cache as:
  - strong for latency and repeated tool calls
  - complementary to Anthropic prompt caching

Why:

- prompt cache is already providing much larger token benefits
- expectations should match the actual architecture

## Priority Order

If improvements are implemented later, the highest-value order appears to be:

1. Separate synthetic/test cache traffic from production stats.
2. Rework `Read` caching around whole-file reuse plus slicing.
3. Improve safe `Bash` normalization for common read-only wrappers.
4. Improve `Grep` canonicalization.
5. Add better observability focused on real usage, not synthetic totals.
6. Review invalidation scope and session-start warming.

## Bottom Line

Claude caching on this PC is not one thing; it is two layers.

Anthropic prompt caching is already very strong and clearly effective.

The local cross-project tool cache is implemented and functioning, but in its current form it is not yet aligned tightly enough with the user’s real repeated workflows. The biggest gap is repeated partial file reads being cached as separate slices instead of as reusable file content. The second-biggest gap is that many real read-only shell commands are excluded from caching because they are wrapped in forms the current classifier does not normalize.

The next work, if desired, should focus on making the local cache match actual usage patterns rather than expanding it blindly.
