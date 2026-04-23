# Codex And Claude Token-Saving Rollout

## Scope

This note captures the wrapper-side token-saving and cache-saving work implemented from the April 23, 2026 conversation, plus the guarded routing policy that was added to preserve quality with high probability.

The primary implementation lives in:

- `src/mcp/codex_cli_wrapper.py`
- `src/mcp/claude_cli_wrapper.py`
- `src/mcp/claude_settings_sync.py`
- `src/mcp/hooks/bash_bloat_guard_hook.py`
- `src/mcp/task_family_store.py`
- `src/mcp/task_family_history_audit.py`
- `scripts/analyze_ai_task_families.py`
- `src/mcp/test_codex_cli_wrapper.py`
- `src/mcp/test_claude_cli_wrapper.py`

## Goals

The rollout had four goals:

1. Save tokens on repeated Codex and Claude workflows without losing correctness.
2. Reuse local knowledge before forcing the model to rediscover the same context.
3. Keep full local history intact and optimize only the model-visible path.
4. Route only clearly mechanical tasks to cheaper / lower-effort lanes by default.

## Task-Family Expansion

The original routing implementation was too phrase-heavy. This was extended into a repo-owned task-family layer:

- `config/task_routing/families.json` stores curated task families, examples, aliases, provider policies, and promotion-source metadata.
- `src/mcp/task_family_store.py` now handles prompt normalization, synonym-aware lexical matching, optional embedding similarity, family diagnostics, and evaluation-result storage.
- `src/mcp/task_family_history_audit.py` and `scripts/analyze_ai_task_families.py` mine `~/.codex/history.jsonl` and `~/.claude/history.jsonl`, rank repeated task families by frequency and prompt-token estimate, and join that ranking with cheap-vs-strong evaluation results.

This keeps routing decisions broader than literal fixed phrases while still conservative: low-confidence matches still fall back to the stronger lane.

## Implemented Codex Savings

### Sidecar-backed context reuse

Codex already had wrapper-side sidecars for:

- `continuation`
- `verification`
- `live_runtime`
- `output_distillation`

This pass completed the remaining compact-resume path:

- `resume_summary` sidecars are persisted alongside continuation summaries.
- `thread/resume` and `thread/fork` now mark the next user turn as resume-summary eligible.
- On the first post-resume turn, compact profiles inject a `codex-resume-summary` block ahead of normal continuation guidance.

This keeps older threads from paying for broad replay when a compact local summary is already available.

### Chain-level compact packets

Prompt routing only saved a modest share of total tokens. The next implemented lane was subaction and short-chain reuse.

Codex sidecars now also persist `chain_packets` whenever the assistant output clearly contains reusable chain results such as:

- test/build failure packets
- diff/status packets

These packets are extracted from the same assistant output that already feeds `output_distillation`, but they are narrower and chain-specific:

- `test_failure_packet` captures compact failing-test or build-error signals
- `diff_status_packet` captures changed-file and diff-status signals

The wrapper now injects these packets on:

- continuation prompts
- commit/push prompts
- verification-style prompts

This reduces repeated replay of intermediate diff/test chains on follow-up turns and keeps those chains in a compact reusable form under `~/.codex/wizard_sidecars/chain_packets`.

### New Codex diagnostics and session tooling

The wrapper now exposes:

- `codex sessions`
- `codex diag resume`
- `codex diag compact`
- `codex diag routing`

These are wrapper-native helper commands. They do not replace stock Codex session data; they summarize:

- `~/.codex/state_5.sqlite`
- `~/.codex/session_index.jsonl`
- wrapper sidecars under `~/.codex/wizard_sidecars`

### Conservative Codex routing

The Codex wrapper now classifies explicit prompt-bearing CLI work into:

- `safe-cheap`
- `cheap-candidate`
- `standard`
- `deep`

Routing is intentionally conservative:

- `safe-cheap`: lower reasoning effort automatically
- `cheap-candidate`: lower reasoning effort only, no model downgrade by default
- `standard`: keep the existing lane
- `deep`: keep the stronger lane

Important guardrail:

- Model downgrades are not forced by default.
- The wrapper only auto-injects a cheaper Codex model if `WIZARD_CODEX_SAFE_MODEL` is explicitly set.
- This keeps quality risk low while still saving tokens on mechanical tasks by lowering reasoning effort.

Additional quality gate:

- A dedicated repeated-task audit now tracks which families are frequent, which are expensive, and which have passed real Codex cheap-vs-strong comparisons before broader rollout.
- The current audit note is `docs/research/codex_claude_repeated_task_audit_2026_04_23.md`.

### Codex task families treated as safe-cheap

The default safe-cheap bucket is narrow:

- terse continuation prompts
- `commit, push`
- commit-message drafting
- summarization / condensation / extraction / ranking
- diff / status / test-output condensation

Deep or ambiguous prompts such as architecture, root-cause debugging, refactors, and design remain on the stronger lane.

## Implemented Claude Savings

### Existing profile behavior retained

The Claude wrapper still supports:

- `compact`
- `minimal`
- `long-session`

These profiles continue to add cache-friendly flags such as:

- `--exclude-dynamic-system-prompt-sections`
- `--bare` in the minimal lane

### Claude chain and bloat protections

The repo already had hook-based chain reuse for Claude:

- `bash_chain_hook.py`
- `grep_prefetch_hook.py`

This rollout added one important missing live integration step: `claude_settings_sync.py` now installs the existing `hooks/bash_bloat_guard_hook.py` into the synced `PreToolUse` hook pack.

That matters because PostToolUse hooks can only add context; they cannot shrink a huge Bash result that was already sent to the model. The bloat guard blocks known high-volume recursive Bash shapes before they run and points Claude to narrower alternatives instead.

Live rollout result on this PC:

- `C:\Users\Oleh\.claude\settings.json` was re-synced
- backup saved at `C:\Users\Oleh\.claude\backups\settings.wizard-backup-20260423-053230.json`

This is a more meaningful token-saving lever than broader prompt-family routing by itself, because it prevents large subaction outputs from entering prompt-visible history in the first place.

### Automatic Claude routing

Claude now also classifies prompt-bearing CLI work into:

- `safe-cheap`
- `cheap-candidate`
- `standard`
- `deep`

Default behavior:

- `safe-cheap`: route to `haiku` with `--effort low`
- `cheap-candidate`: keep the current model lane but lower effort to `low`
- `standard`: keep existing behavior
- `deep`: keep the stronger reasoning lane

This is intentionally stricter than “always use cheaper models for simple tasks.” The wrapper only promotes very bounded helper-style tasks automatically.

### Claude routing diagnostics

The wrapper now exposes:

- `claude diag routing`

This reports:

- classification
- selected model
- selected effort
- active wrapper profile
- Gemini helper eligibility state

## Gemini Helper Gating

This work also added helper-lane eligibility checks for Gemini in both routing payloads. The wrappers inspect:

- `gemini` executable presence
- `~/.gemini/google_accounts.json`
- `~/.gemini/wizard_circuit_breaker.json`
- `WIZARD_ENABLE_GEMINI_HELPER`

Current policy is deliberately conservative:

- Gemini is treated as a bounded helper lane only.
- It is not promoted to the primary coding path.
- The wrappers report Gemini eligibility in routing diagnostics, but the safe default remains local Codex / Claude routing first.

This preserves quality while keeping the later Gemini-helper path available.

## Quality-Preservation Policy

The user requirement was to keep the same quality with high probability. The implementation therefore follows these rules:

1. Only clearly mechanical tasks get auto-routed to cheap lanes.
2. Ambiguous or deep tasks stay on the stronger lane.
3. Codex model downgrades are opt-in via environment variable.
4. Claude defaults to Haiku only for bounded helper tasks.
5. Gemini remains gated and non-primary.

The result is a savings-first system that still defaults to the stronger path whenever task risk is non-trivial.

## Estimated Savings

These are engineering estimates based on observed prompt families and the implemented controls, not a full server-side billing audit.

### Codex

- continuation / commit / summary turns with warm sidecars: roughly `50%` to `80%` lower prompt-visible replay on affected turns
- compact resume on older threads: roughly `8%` to `18%` less input-token waste on resume-heavy workflows
- conservative low-effort routing on safe-cheap tasks: roughly `3%` to `8%` overall input-token savings, with higher upside on affected helper turns

### Claude

- cache-friendly profile use plus wrapper-side summary reuse: lower repeated local rediscovery on long sessions
- safe-cheap routing to `haiku --effort low` for bounded helper tasks: roughly `2%` to `7%` overall token savings, with larger savings on affected helper turns

### Gemini helper path

- not enabled as a primary path yet
- expected savings remain contingent on later bounded-helper rollout and quality checks

## Verification

Verified locally with focused test lanes:

```text
py -3.14 -m pytest --basetemp=build\pytest-chain-tmp src\mcp\test_codex_cli_wrapper.py src\mcp\test_claude_settings_sync.py src\mcp\test_bash_chain_hook.py src\mcp\test_grep_prefetch_hook.py -q
```

Observed results during this rollout:

- focused chain/sync lane: `55 passed`

The test additions cover:

- compact resume injection
- session listing from Codex state DB
- resume and compact diagnostics
- routing diagnostics
- cheap-route argument rewriting
- Claude routing classification and cheap-lane application

## Follow-Up Boundary

The highest-value remaining work is still wrapper-side, not binary-side:

- more measured task-family evaluation for cheap routes
- optional Codex model downgrade once a preferred cheap model is explicitly chosen
- bounded Gemini helper execution with circuit-breaker persistence
- broader session-side benchmarking of token deltas before enabling wider cheap routing

Native binary edits remain a separate fallback path and were intentionally not used in this rollout.
