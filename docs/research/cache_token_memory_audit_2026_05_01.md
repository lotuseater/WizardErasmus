# Cache, Token, and Memory Audit

Date: 2026-05-01

Scope:

- `C:\Users\Oleh\Documents\GitHub\open_ai\codex`
- `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`
- `C:\Users\Oleh\Documents\GitHub\Cognos`
- shared runtime state under `~\.codex` and `~\.claude`

## Evidence

Shared operation cache telemetry from `Wizard_Erasmus/src/mcp/tool_cache.py`:

- Window: 7 and 30 days currently report the same aggregate counters.
- `cache_stats_daily`: `227` hits, `1712` misses, `1478` invalidations, hit rate `11.71%`, `13,302,517` bytes saved.
- Persisted `tool_cache` rows: `307` prod entries, but only `3` persisted hit-counts across rows.
- Per-agent rows: Codex has `13` entries / `2` hits / `110,625` bytes; Claude has `294` entries / `1` hit / `3,378,153` bytes.
- Project warm cache currently has rows for `Logs` and `Wizard_Erasmus`; it has no current-project row for `open_ai/codex`.
- Miss reasons over 30 days: `disabled_for_tool=1954`, `no_entry=1683`, `file_dep_changed=8`, `stored=5`.
- Top disabled tags: `grep=443`, `git=303`, `sed=146`, `ls=125`, `cd=111`, `find=93`, `npx=85`, `cmake=51`, `py=49`.
- Top no-entry tools: `Read=868`, `Grep=473`, `Bash=251`, `Glob=77`.

Memory telemetry from `Wizard_Erasmus/src/mcp/wizard_db.py`:

- Total structured memories: `51`.
- Type split: `semantic=41`, `procedural=9`, `episodic=1`.
- Fresh within 7 days: `41`; stale over 30 days: `0`.
- Audit issues: `1` empty/trivial, `1` duplicate title group, `2` disproven-without-defeater, `4` orphan memories, `0` stale file references.
- Default `sync_memory_index()` currently resolves to a doubled path:
  `C:\Users\Oleh\.claude\projects\C--C--Users-Oleh-Documents-GitHub-Wizard_Erasmus\memory\MEMORY.md`.
  That file does not exist, so the default drift check is not usable without an explicit index path.

Cognos memory/code evidence:

- Cognos has explicit memory types: `Working`, `Episodic`, `Semantic`, `Procedural`, `Visual`.
- Retrieval already blends lexical, dense hash embedding, recency, source trust, graph proximity, focus coverage, usage, confidence, visual match, phrase match, and forgetting penalty.
- Cognos also has ontological roles: concept, context, instance, fact.
- Prompt construction uses fixed small caps in several places, such as `format_evidence_for_prompt(..., 4)`.
- `PromptPrefixCache` is present. This is a CPU/latency cache, not an API-token cache unless the upstream provider also supports prompt prefix caching.
- Storage already separates `ocr_cache` and `visual_replay`.

Codex/global state evidence:

- `~\.codex\logs_2.sqlite` is large, around `844 MB`.
- `~\.codex\state_5.sqlite` is around `140 MB`.
- `~\.codex\memories` contains many rollout summaries plus `MEMORY.md`, `memory_summary.md`, and `raw_memories.md`.
- The current custom Codex wrapper uses the shared Wizard operation cache at `~\.claude\cache\tool_cache.sqlite`.

## Main Conclusions

1. The operation cache is real but not yet broadly effective.

   The measured hit rate is low, and persisted row hit counts show very little reuse. The best near-term work is not a broad whitelist expansion. It is better miss attribution, project warm state, and focused caching for deterministic read/search shapes.

2. Current cache telemetry mixes different meanings.

   `cache_stats_daily` is global and not agent-tagged, while row-level counters are agent-tagged. This makes `cache_stats --agent=codex` useful for row inventory but misleading for hit-rate claims. Synthetic canary traffic also still distorts historical counters.

3. The highest-value cache misses are deterministic exploration patterns.

   `Read`, `Grep`, and bounded shell searches dominate no-entry traffic. The disabled Bash tags include many unsafe or mutation-adjacent commands, but also many deterministic discovery commands such as `grep`, `sed`, `ls`, `find`, `head`, `tail`, `wc`, and bounded `git` inspection.

4. Wizard memory hygiene is mostly healthy but has two concrete issues.

   The memory corpus is small and fresh, but `sync_memory_index()` has a broken default path in this environment, and the audit found a few orphan/duplicate/disproven rows. These are small but worth fixing because memory tools are used for grounding.

5. Cognos has the right memory taxonomy but needs token-budget-aware retrieval.

   Cognos should not simply retrieve more. It should select a bounded mix across working, episodic, semantic, procedural, and visual memory based on marginal evidence value per estimated token.

## Recommended Improvements

### P0: Fix Telemetry Semantics

Add agent/project dimensions to daily cache counters, or compute hit rate from row-level counters when an agent filter is requested.

Why:

- Current `cache_stats --agent=codex` can report global hit/miss totals while only filtering row inventory.
- This can overstate Codex cache effectiveness and make tuning decisions noisy.

Concrete shape:

- Extend `cache_stats_daily` with optional `source_agent` and `project_dir`, or add a new `cache_events_daily` table.
- Keep backwards compatibility by still aggregating all-agent totals.
- Update `cache_hotspots` to show both "global daily" and "filtered row-level" counters explicitly.

### P0: Fix `sync_memory_index()` Default Path

The default path builder currently produces `C--C--...` for `Wizard_Erasmus`.

Why:

- Memory drift checks are effectively disabled unless callers pass an explicit index path.
- This makes orphan/missing memory docs less visible.

Concrete shape:

- Normalize the project path once.
- Add a unit test for an already-prefixed Windows-safe project path.
- Keep the function read-only.

### P1: Add Focused Cache Support for Deterministic Read/Search

Do not whitelist broad Bash. Instead, add canonical handlers for safe deterministic shapes:

- `rg --files`
- `rg -n PATTERN PATH` with stable flags
- `Get-Content -LiteralPath/-Path ... -Raw`
- `Get-Content ... -TotalCount/-Tail`
- `git status --short`, `git diff --stat`, `git diff --name-only`, `git rev-parse`, `git branch --show-current`
- `ls`/`Get-ChildItem` only when bounded and non-recursive, or when dependency tracking covers directory mtimes

Why:

- Miss telemetry shows high `disabled_for_tool` tags for shell-style discovery.
- These commands are common opening moves and repeated across Codex/Claude sessions.

Guardrails:

- Record exact command family tags.
- Require bounded output or size gate.
- Track file or directory dependencies.
- Never cache mutating commands or commands with network/process-control side effects.

### P1: Add Project Warm State for Codex and Cognos

Project warm cache currently has no row for `open_ai/codex`, and Cognos has a `.first_moves.db` but Codex does not.

Why:

- Opening sweeps are where token waste is predictable.
- Warm state should include stable navigation files, AGENTS/CLAUDE instructions, repo maps, and recent audit docs.

Concrete shape:

- For Codex: seed `AGENTS.md`, `docs/local-codex-build-optimization.md`, `docs/operation-cache-status.md`, `codex-rs/tui/styles.md`, and focused navigation docs when present.
- For Wizard: keep existing `repo_navigation_index.md` / `mcp_navigation_index.md` as warm entries.
- For Cognos: seed `AGENTS.md`, `docs/command_catalog.jsonl`, `src/memory/knowledge_base.h`, `src/orchestration/team_orchestrator.h`, and a compact generated repo map.

### P1: Restore First-Moves Availability for Codex

The current Codex instructions say to call `mcp__wizard_codex__.first_moves_predict`, but this session only exposed GitHub app tools after tool discovery.

Why:

- The predictor has value only at the opening sweep.
- If the tool is absent, Codex falls back to normal search and loses the intended token saving.

Concrete shape:

- Verify MCP wiring for the Wizard Codex server in Codex sessions.
- Add a smoke check that `first_moves_predict` is discoverable from Codex.
- Log predictor hit/miss counts into the per-repo `.first_moves.db` so the value can be measured.

### P2: Make Cognos Retrieval Token-Budget Aware

Replace fixed count limits such as "top 4 evidence items" with a budgeted selector.

Suggested selector:

- Reserve small budgets per memory type:
  - working: current objective/state
  - procedural: verified how-to guidance
  - semantic: stable facts
  - episodic: recent lessons only when the query asks for history or debugging context
  - visual: structured scene facts only for visual/UI tasks
- Score by `retrieval_score / estimated_tokens`.
- Keep high-trust procedural and semantic facts from crowding out fresh working state.

Why:

- Cognos already has rich scoring. The missing piece is a token-aware packaging stage.
- This should improve answer grounding without expanding prompts.

### P2: Add Memory Promotion Rules Across Wizard/Cognos

Use the same durable-memory discipline in both systems:

- Working memory expires quickly unless refreshed.
- Episodic memory is retained only for outcome-bearing task summaries.
- Semantic memory requires stable factual content and source trust.
- Procedural memory requires repeated success or explicit verification.
- Visual memory stores structured objects/relations and confidence, not full screenshots or verbose OCR dumps.

Why:

- Wizard's current type split is heavily semantic with almost no episodic rows.
- Cognos has all five types, so promotion rules matter more than adding more retrieval.

### P2: Compact Codex Global Memory Surfaces

Codex has many rollout summaries and large local SQLite state.

Recommended policy:

- Load `MEMORY.md` and `memory_summary.md` first.
- Treat `raw_memories.md` and rollout summaries as searchable archive, not default context.
- Periodically generate a deduped "top durable rules" view from rollout summaries.
- Keep large SQLite files as operational history, not prompt material.

Why:

- This saves prompt tokens without deleting useful historical evidence.

## What Not To Do

- Do not broadly cache arbitrary Bash.
- Do not claim token savings from the operation cache when prompt-cache or context narrowing is doing the work.
- Do not expand Cognos retrieval limits to "more memories" without a token budget.
- Do not silently mutate external memory stores during audits.
- Do not delete build caches to save memory/token space; build cache and prompt/tool cache are different resources.

## Suggested Implementation Order

1. Fix cache telemetry semantics for agent/project-filtered hit rates.
2. Fix `sync_memory_index()` default path and add a regression test.
3. Add safe deterministic command-family caching for `rg`, bounded `Get-Content`, and read-only `git` inspection.
4. Add project warm-state coverage for Codex and Cognos.
5. Restore and smoke-test first-moves predictor availability in Codex sessions.
6. Add Cognos token-budgeted memory packaging before prompt construction.
7. Add cross-system memory promotion rules and a compact Codex durable-memory view.
