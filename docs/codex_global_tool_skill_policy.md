# Global Codex Tool, Skill, Hook, and Wrapper Policy

This document is the default cross-project policy for Codex on this machine.
It is intentionally global-first: Codex should behave consistently across repos
unless a repo-specific document explicitly narrows the workflow.

## Default escalation order

Use the cheapest reliable source of truth first and only escalate when the
current layer is insufficient.

1. Local shell and targeted file reads
   - Use `rg`, `rg --files`, targeted config reads, and focused test/build runs.
   - Prefer file slices and symbol search over whole-file rereads.
2. Indexed/project-memory tools
   - Use `search_symbols`, `smart_context`, `get_project_notes`,
     `recall_procedure`, and `recall_lessons` when plain shell search is broad,
     noisy, or likely to miss repo history.
3. Skills
   - Use a skill only when the task matches a reusable workflow strongly enough
     to reduce prompt size, duplicate reasoning, or retries.
4. Richer advisory context
   - Use `cognitive_pulse`, `prepare_context`, and `error_diagnosis` for
     higher-risk or higher-complexity tasks, not for routine file lookup.
5. Web
   - Use only when freshness or authoritative external documentation is needed.

## Tool policy by task shape

- Simple lookup or file finding: shell only.
- Repo grounding or continuation after interruption:
  shell first, then `search_symbols` or `smart_context` if the search surface is
  broad.
- Debugging: reproduce first, then logs/tests, then `error_diagnosis` if the
  failure is still unclear.
- Larger edits or refactors: `cognitive_pulse` first if the task spans several
  modules or has high regression risk.
- Visual/browser work: prefer the visible-runner workflow and screenshot/video
  review; use the visual skill rather than re-explaining the same process.
- Rollout or machine-level Codex changes: use the rollout workflow skill and
  existing helper scripts, not ad hoc global edits.

## Skill policy

Skills should be small workflow compressors, not encyclopedias.

Use the built-in system skills only when they clearly match:
- `openai-docs`: official OpenAI/API questions
- `imagegen`: bitmap generation or editing
- `plugin-creator`: Codex plugin scaffolding
- `skill-creator`: creating or updating a skill
- `skill-installer`: installing curated skills

Use the local Wizard skill pack for recurring workflows:
- `repo-triage`
- `debug-investigation`
- `visual-e2e-operator`
- `data-import-olap`
- `rollout-operator`
- `conversation-forensics`
- `resume-interrupted-work`
- `research-to-md`
- `live-runtime-triage`
- `verified-delivery`
- `windows-bootstrap-validation`
- `launcher-integration-repair`
- `review-to-findings`
- `docs-example-hardening`
- `recent-commit-audit`
- `team-orchestration-critic`

Use the newer skills only when the workflow really matches:
- `conversation-forensics`: rereading local Codex talks, mining `history.jsonl`,
  or summarizing repeated patterns from prior sessions
- `resume-interrupted-work`: reboot/interruption recovery and cross-repo
  continuation
- `research-to-md`: research or analysis tasks whose deliverable is a repo-visible
  Markdown note, especially when implementation is out of scope for now
- `live-runtime-triage`: inspect a running app/session/process/log before
  changing code
- `verified-delivery`: end-to-end verify/fix/commit/push requests
- `windows-bootstrap-validation`: run the real Windows installer/bootstrap/build
  path and improve user-facing setup behavior
- `launcher-integration-repair`: repair Codex, VS Code, Cursor, wrapper, and
  launch-path wiring
- `review-to-findings`: review code, commits, or another agent’s work and report
  findings first, optionally in a repo-visible note
- `docs-example-hardening`: run real README/docs examples, then fix and update
  the docs so the documented path matches reality
- `recent-commit-audit`: review the latest commit range or working changes and
  surface concrete findings or an improvement plan
- `team-orchestration-critic`: tighten team composition, critique loops, and
  final-review behavior in Erasmus/Fenrus/worker workflows

Do not trigger a skill when one shell command or one indexed tool call would be
cheaper.

Repo-owned skills should be promoted into `~/.codex/skills` explicitly through
`scripts/wizard_tool_rollout.py`, not by background sync or by coupling them to
wrapper installation.

## Wrapper and hook split

Codex uses two complementary enforcement lanes:

- System wrapper:
  - owns stop hooks and quiet preflight behavior
  - current global stop hooks: `caveat_hedge`, `premature_stop`
- Native Codex hooks (`~/.codex/hooks.json`):
  - own tool-event hooks such as syntax checks, edit-quality warnings, visual
    verification nudges, and commit guards

Use the wrapper for end-of-turn behavior and the native hook file for tool
events. Do not force tool-event checks through the stop-hook path.

## Safe rollout order

For global Codex hook additions, promote one hook at a time:

1. `syntax_check`
2. `edit_quality`
3. `visual_verify` as an opt-in staged profile
4. `commit_guard` as an opt-in staged profile

Global-safe native hook profile:
- `syntax_check`
- `edit_quality`

Staged-only native hook profiles:
- `visual_stage`
- `commit_stage`
- `full_stage`

Each hook should pass:
- direct unit tests
- config generation/install tests
- a fresh `codex exec` startup regression check
- one explicit pass case and one explicit signal-producing case

## Token-saving defaults

- Avoid repeated full-file reads when symbol or line-range inspection is enough.
- Prefer workflow skills for repeated tasks instead of re-explaining the same
  process in every prompt.
- Keep advisory hooks low-noise and structural; avoid soft nag hooks that add
  tokens without changing behavior.
- Treat context as a budget. Silence on low-signal turns is the default.
