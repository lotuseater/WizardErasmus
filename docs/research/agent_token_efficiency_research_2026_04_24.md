# Agent Token Efficiency Research For Coding Agents And Wizard_Erasmus — 2026-04-24

## Scope

This memo covers:

- how to structure software projects so AI coding agents spend fewer tokens
- how `Wizard_Erasmus` specifically can be made cheaper to navigate and maintain
- how Codex and Claude should behave so future sessions waste less context
- what to do in practice with memory, skills, hooks, tools, wrappers, and repo shape

The goal is not only lower raw token use. The goal is lower **rediscovery cost**: less repeated rereading, less prompt noise, less repeated explanation, and fewer low-value tool results entering history.

## Sources Inspected

### Verified From Repo

- `AGENTS.md`
- `CLAUDE.md`
- `memory/MEMORY.md`
- `memory/DECISIONS.md`
- `docs/codex_global_tool_skill_policy.md`
- `docs/codex_persistent_memory_suggestions.md`
- `docs/tool_and_hook_rollout.md`
- `docs/research/codex_claude_token_saving_rollout_2026_04_23.md`
- `docs/research/codex_hook_skill_token_saving_review_2026_04_23.md`
- `docs/research/codex_memory_cache_repo_audit_2026_04_22.md`
- `docs/research/token_usage_patterns_2026_04_20.md`
- `research/Hooks_Tools_Skills_Usage_Report_2026_04_19.md`

### Verified From External Docs

- OpenAI Prompt Caching: <https://developers.openai.com/api/docs/guides/prompt-caching>
- OpenAI Docs MCP: <https://developers.openai.com/learn/docs-mcp>
- Anthropic Claude Code memory: <https://docs.anthropic.com/en/docs/claude-code/memory>
- Anthropic Claude Code hooks: <https://code.claude.com/docs/en/hooks>
- Anthropic Claude Code slash commands / skills: <https://code.claude.com/docs/en/slash-commands>

### Method

- inspected repo policy, memory, rollout, and research surfaces first
- measured current tracked-file size and line-count hotspots locally
- used external docs only for current platform behavior that should affect the recommendations

## General Findings

### Verified From Repo

- Repeated same-file rereads are already a measured waste source in prior audits.
- Low-value shell chatter is already a measured waste source.
- Structural hooks and cache reuse have measurable value in this repo.
- Advisory-only guidance often does not change agent behavior enough.

### Verified From External Docs

- OpenAI prompt caching benefits from exact shared prefixes, with static content first and dynamic content later.
- Claude memory is hierarchical and automatically loaded from project and user memory locations.
- Claude skills remain in context after invocation, and only a bounded amount is carried forward after compaction.
- Claude hooks can block, defer, or run asynchronously, but async hooks cannot enforce decisions after the fact.

### Inferred Recommendations

- Token waste usually comes more from **rediscovery** than from a single large initial prompt.
- Large files are not just large once. They are expensive every time an agent rereads, diffs, or summarizes them.
- Small canonical indexes are usually better than long “explain everything” documents.
- Stable instructions should be short, reusable, and front-loaded; volatile details should stay later or outside the standing instruction surface.

## How To Refactor A Project So Agents Spend Fewer Tokens

### Prefer Retrieval Over Replay

- Keep one canonical home for each kind of knowledge.
- Make the cheapest correct lookup path obvious.
- Avoid workflows that force the agent to reconstruct the same context from raw files every session.

Practical effect:

- short index docs
- narrow skills
- curated memory
- compact summaries and sidecars instead of replaying raw transcript history

### Treat Large Files As Cost Multipliers

- A large file is reopened more often than a small one because it is harder to hold in working context.
- A large file also makes diffs noisier, tests harder to localize, and reviews less focused.

Practical rule:

- soft target: frequently edited code files under `1,000` to `1,500` lines
- review threshold: `2,000+` lines
- split by responsibility, not by arbitrary chunk size

### Small Indexes Beat Giant Manuals

- A short subsystem map is usually cheaper and more durable than a long narrative handbook.
- Root docs should answer “where things live” and “which path is canonical,” then point to smaller focused docs.

Practical rule:

- short root guidance
- local README/index notes near complex subsystems
- avoid giant root-level “everything” docs

### Structural Enforcement Beats Advisory Nudges

- Repo evidence already shows structural hooks produce measurable behavior change while advisory prompt text often does not.
- External Claude hook behavior supports the same conclusion: blocking and defer surfaces are reliable; passive context is weaker.

Practical rule:

- use advisory text only when low cost and genuinely helpful
- use structural hooks for required checks, gating, and compact state reuse

### Skills Should Be Workflow Compressors

- Claude skill content remains in context after invocation, so oversized skills become a standing tax.
- Skills are most useful when they replace repeated explanation of a known workflow.

Practical rule:

- keep skills short and task-shaped
- do not use skills as encyclopedias
- split broad skills if they try to explain too many workflows

### Persistent Memory Must Be Selective

- Durable memory is valuable only if it stores facts and decisions that survive across sessions.
- Storing transient debugging details in durable memory increases noise and weakens retrieval quality later.

Practical rule:

- durable facts in memory
- tradeoffs in decisions
- one-off investigative residue stays in research notes or task-local artifacts

### Search-Noise Control Matters

- Agents often pay for finding the wrong files before finding the right ones.
- Bulky PDFs, RTFs, giant fixtures, and temp trees increase discovery cost even if they are never directly edited.

Practical rule:

- keep active engineering surfaces discoverable
- hide bulky inactive material from default search paths

## Current Repo Findings

### Current Strengths

`Wizard_Erasmus` already has unusually strong agent infrastructure:

- durable memory files under `memory/`
- rollout and policy docs under `docs/`
- repo-owned skills under `skills/`
- wrapper and hook machinery
- cache and telemetry work
- a large body of repo-visible research notes

This means the repo does **not** need a new abstraction layer first. It mainly needs curation, decomposition, and clearer default discovery boundaries.

### Current Token-Cost Hotspots

Largest current code and text hotspots observed locally:

- `src/team_app/app_window.cpp` about `12,797` lines
- `src/team_app/test_team_app.py` about `8,771` lines
- `src/mcp/wizard_mcp_server.py` about `8,758` lines
- `src/team_app/team_workflow_controller.cpp` about `5,488` lines
- `src/mcp/wizard_db.py` about `5,348` lines
- `src/team_app/console_shell.cpp` about `3,522` lines
- `src/team_app/session_restore_service.cpp` about `3,052` lines
- `src/team_app/agent_process.cpp` about `2,910` lines
- `src/automation/python/dab.py` about `2,871` lines
- `scripts/wizard_tool_rollout.py` about `2,387` lines
- `src/mcp/codex_cli_wrapper.py` about `2,311` lines

These are likely to keep attracting rereads, partial re-reads, and repeated manual summarization unless they are split.

### Current Search-Noise Surfaces

Tracked bulky artifacts include:

- `articles/*.pdf`
- `research/*.rtf`
- `tests/test_large_paste.txt`
- root-level temp, scratch, and experiment surfaces

These are not inherently bad, but they should not dominate the default discovery path for ordinary coding tasks.

### What Existing Repo Evidence Already Says

- Prior token-usage research already identified same-file rereads as a major waste family.
- Prior usage research already identified shell chatter as a major waste family.
- Prior hook audits already showed structural behavior wins over advisory instruction injection.
- Prior wrapper work already created sidecars, chain packets, and compact summaries that reduce replay cost.

The gap is not “invent a token-saving system.” The gap is making repo shape and agent behavior align with the infrastructure already built.

## Practical Recommendations

### Repo Shape

- Keep frequently edited files under a soft target of `1,000` to `1,500` lines.
- Treat files over `2,000` lines as refactor candidates.
- Split by responsibility:
  - UI event handling
  - rendering/layout
  - orchestration/state
  - tool routing
  - persistence/reporting
- Split large test files by scenario family rather than arbitrary chunking.
- Add local index docs in complex directories instead of growing root instructions.

### Search And Discovery

- Add repo search-ignore defaults for inactive bulky material.
- Keep code, tests, memory, prompts, skills, configs, and rollout docs visible.
- Prefer narrow search, symbol search, and line ranges over repeated whole-file reads.
- Keep generated and temporary artifacts out of the default repo-navigation path.

### Memory

- `memory/MEMORY.md` should stay limited to durable project facts.
- `memory/DECISIONS.md` should stay limited to tradeoffs and chosen policies.
- One-off debugging traces should stay in research notes or task-local artifacts.
- Promote a finding into durable memory only if it is stable and likely to matter later.

### Skills

- Keep skills narrow and reusable.
- Remove or split skills that try to teach the whole repo.
- Use a skill only when it replaces repeated workflow explanation better than a direct tool call.
- Periodically audit skills for duplication against `AGENTS.md`, docs, and memory.

### Hooks

- Keep structural hooks where behavior actually must change.
- Silence or remove low-signal advisory hooks that mostly add prompt text.
- Use async hooks only for telemetry or verification that does not need to block.
- Tie hook rollout to real telemetry and audit evidence.

### Tools And Wrappers

- Preserve sidecar summaries and chain-packet reuse.
- Keep stable wrapper guidance ahead of volatile payloads when prefix reuse matters.
- Prefer project-local harnesses and MCP tools before generic UI automation.
- Use Docs MCP for OpenAI topics instead of broad web fetch.
- Keep one canonical rollout path for hook, wrapper, and skill promotion.

## How Agents Should Develop Code To Spend Fewer Tokens Later

### Code-Authoring Rules

- Do not create mega-files unless the boundary is genuinely impossible to split.
- Do not append new behavior to an already overloaded file by default.
- Prefer adding a small focused module over growing a central catch-all module.
- Keep tests near scenario families so later debugging reads less irrelevant code.
- Add a short local README or index when a subsystem is non-obvious.

### Documentation Rules

- Do not create giant narrative docs for topics that can be split into a short index plus focused notes.
- Keep root instructions concise and durable.
- Put volatile or task-specific material in repo-visible research notes, not in standing instructions.

### Memory Rules

- Save only stable, reusable facts and decisions.
- Do not treat memory as a task log.
- Promote cross-project behavior rules globally only after they prove durable across repos.

### Skill Rules

- Create a skill only when the workflow is repeated enough to justify standing context.
- Keep the skill short enough that reattachment after compaction is still useful.
- Prefer one skill per workflow family, not one giant omnibus skill.

### Hook And Tool Rules

- Enforce critical behavior structurally, not by reminder text.
- Keep low-noise defaults.
- Prefer deterministic reporting and verification over verbose coaching.

## Global Behavior Rules For Future Codex And Claude Usage

- Do not create mega-files without a strong architectural reason.
- Do not create giant catch-all docs when a short index plus focused docs is enough.
- Read the nearest index, memory note, or subsystem doc before broad repo exploration.
- Prefer structural tooling over prompt reminders for critical workflows.
- Prefer narrow repeated-workflow skills over broad “general helper” skills.
- Keep durable memory short, curated, and stable.
- Exclude bulky inactive material from default discovery where possible.
- Re-measure token waste periodically instead of assuming old optimizations still matter.

## Bottom Line

The biggest practical wins for this repo are:

- search-noise reduction
- large-file decomposition
- curation of memory, skill, and hook surfaces

The biggest future behavior wins are:

- selective durable memory
- narrow workflow-shaped skills
- structural rather than advisory automation

This repo already has most of the machinery needed for token-efficient agent work. What it needs next is a cleaner default search surface, smaller high-churn files, and stricter discipline about what becomes standing context.

## External Source Links

- OpenAI Prompt Caching: <https://developers.openai.com/api/docs/guides/prompt-caching>
- OpenAI Docs MCP: <https://developers.openai.com/learn/docs-mcp>
- Anthropic Claude Code memory: <https://docs.anthropic.com/en/docs/claude-code/memory>
- Anthropic Claude Code hooks: <https://code.claude.com/docs/en/hooks>
- Anthropic Claude Code slash commands / skills: <https://code.claude.com/docs/en/slash-commands>
