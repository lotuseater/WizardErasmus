# Codex Memory And Cache Repo Audit — 2026-04-22

## Scope

This note audits the current `Wizard_Erasmus` memory/cache implementation for
Codex-first system-wide use. Claude cache and history were used as supporting
evidence where they already informed existing repo work, but this audit focuses
on Codex rollout surfaces.

Sources inspected:

- `src/mcp/history_importer.py`
- `src/mcp/codex_memory_importer.py`
- `src/mcp/tool_cache.py`
- `src/mcp/wizard_db.py`
- `src/mcp/wizard_mcp_server.py`
- `scripts/wizard_tool_rollout.py`
- `docs/codex_global_tool_skill_policy.md`
- `docs/tool_and_hook_rollout.md`
- `docs/codex_memory_write_binary_patch_2026-04-22.md`
- cache/memory research docs and recent commits

## Current Strengths

### Memory and history surfaces already present

- `history_importer.py` already understands both Claude and Codex JSONL shapes
- `codex_memory_importer.py` already mines Codex sessions and rewrites cache hints
- `wizard_db.py` already has `memory_audit`, `sync_memory_index`, and tool-usage stats
- `wizard_mcp_server.py` already exposes many read-mostly cognitive tools

### Cache infrastructure is already real, not conceptual

- `tool_cache.py` already tracks daily hit/miss stats, invalidations, and miss reasons
- cache stats already distinguish `codex`, `claude`, and `unknown` source agents
- recent commits productized whitelist tuning, miss tagging, size gates, and read-slice behavior

### Rollout discipline already exists

- `wizard_tool_rollout.py` already manages pack creation, verification, visual pilot checks, system-wrapper install/rollback, and skill-pack install/rollback
- the existing skill pack is manifest-backed and drift-aware

## Current Gaps

### The audit/report lane is fragmented

Useful primitives exist, but there was no single Codex-first report surface for:

- repeated local prompt families
- memory hygiene health
- current cache hotspots
- the next safe improvement candidates

That forced repeated ad hoc research notes instead of one reusable reporting flow.

### Skill coverage still had three narrow gaps

The repo already had the right broad skills, but not the narrow ones for:

- memory hygiene audits
- cache telemetry audits
- persistent-memory target selection

### Broader Wizard capability rollout was still under-documented

The repo already had useful project-database and visual-inspection surfaces, but
they were not yet rolled into one durable staged policy for Codex-first
system-wide usage:

- project-database and telemetry surfaces:
  `project_detect`, `tool_usage_stats`, `codex_history_report`,
  `memory_hygiene_report`, `cache_hotspots`, `cache_stats`
- visual-inspection surfaces:
  `dab_find_window`, `dab_window_check`, `dab_screenshot`, `dab_ocr`,
  `dab_visual_scan`, `dab_element_map`
- guided/control surfaces:
  `dab_navigate`, `dab_smart_click`, and older click/key tools

The missing piece was not raw capability. It was the staged rollout policy:
which of these belong in the portable default, which should stay staged, and
when app-local harnesses should win over generic DAB.

### Binary-level Codex memory-write enablement was documented but not productized

`docs/codex_memory_write_binary_patch_2026-04-22.md` captured the successful
manual patch flow, but there was no managed helper or rollout surface for:

- preparing a patched copy first
- verifying the copy before activation
- retargeting shim/wrapper after verification
- rolling back the activation cleanly

## Recent Commits That Matter

### Skill-pack and rollout commits

- `b7f0fd3` — system-wide Codex skill pack rollout
- `e78a4cf` — second-wave workflow skills

### Cache and memory commits

- `77dfd9c` — audit reports on cache hit rate, memory, and token usage
- `73d29a9` — gate auto-episodic on outcome + `sync_memory_index`
- `cc4a280` — add `smart_context` + `search_symbols` to `_MCP_CACHEABLE`
- `ab5d7c6` — expand Bash whitelist
- `a08d273` — Bash output bloat guard
- `30641ba` — save symbol outline on repeated reads

### Binary-patch documentation commit

- `6a86dcb` — Codex memory-write binary patch note

## Recommended Implementation Direction

### Reuse existing primitives instead of replacing them

- keep `history_importer.py` as the parser foundation
- keep `wizard_db.py` as the memory health source of truth
- keep `tool_cache.py` as the cache stats source of truth
- keep `wizard_tool_rollout.py` as the system-wide promotion path

### Add missing reporting and narrow skills

- add one shared audit/report module
- expose it through scripts and MCP tools
- add only the missing narrow skills

### Promote project-aware read-mostly tools before generic visual control

- expand the portable safe tier to include project detection and memory/cache
  audit reporting
- keep visual inspection in a separate staged lane
- keep direct click/key tooling out of the global default lane
- document the rule that repo-local or app-native visual harnesses should be
  preferred over generic DAB whenever they exist

### Productize the binary patch as a managed lane

The binary-memory-write path should stay cautious:

1. copy stock binary
2. patch the copy only
3. verify the copy directly
4. verify it through the wrapper
5. only then retarget shim/wrapper to the patched copy
6. keep one-command rollback

## What This Repo Should Not Do

- do not patch the stock extension binary in place first
- do not silently sync repo findings into global memory without docs and explicit target selection
- do not add another generic skill when the real need is a narrow audit workflow
