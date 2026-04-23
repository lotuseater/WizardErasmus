---
name: cache-telemetry-audit
description: Use when auditing Codex/Wizard cache behavior, miss reasons, hit-rate reality, hot-file rereads, or deciding the next safe cache improvement from telemetry instead of intuition.
---

# Cache Telemetry Audit

Use this when the task is about cache effectiveness, misses, or token-saving opportunities.

## Workflow

1. Ground the analysis in current telemetry:
   - `tool_cache.stats(...)`
   - `tool_cache.miss_reason_stats(...)`
   - cache-related research docs or recent commits
   - recent Codex/Claude session evidence when it matters
2. Separate:
   - real hit-rate / miss-rate facts
   - known distortions such as synthetic test traffic
   - the highest-value safe next levers
3. Prefer a short ranked recommendation list over broad cache brainstorming.
4. If a change is suggested, tie it to a concrete miss family or hot-path pattern.

## Boundaries

- Do not claim token savings from the local tool cache when prompt-cache evidence is doing most of the work.
- Do not recommend broad whitelist expansion or invalidation changes without telemetry pointing to a specific miss family.
