# Codex Skill Opportunities From Local Conversation History

Date: 2026-04-21

## Scope

This note reviews local Codex conversation artifacts on this PC to identify
repeated workflows that should be compressed into reusable skills and promoted
system-wide through the Wizard rollout tooling.

Primary artifacts inspected:

- `C:\Users\Oleh\.codex\history.jsonl`
- `C:\Users\Oleh\.codex\sessions\`
- existing Wizard skill-pack and rollout docs in this repo

The quick keyword pass over the current `history.jsonl` sample covered `488`
stored prompts. The counts are approximate, but the repeated shapes are clear:

- `fix / broken / failed / stuck`: about `81`
- continuation prompts like `go on`, `continue`, `resume`: about `80`
- `commit / push`: about `63`
- `plan / research / study / document findings`: about `63`
- `test / verify / check`: about `49`
- visual or live-app inspection prompts: about `43`
- review / findings prompts: about `29`
- tooling / wrapper / MCP / skill prompts: about `23`
- explicit history / interrupted-session recovery prompts: about `14`

## What Existing Skills Already Cover

Current repo/global skills already cover several recurring lanes well:

- `repo-triage`: fast grounding in a repo
- `debug-investigation`: reproduce-first bug work
- `visual-e2e-operator`: visible browser/UI validation
- `data-import-olap`: data-family and OLAP correctness
- `rollout-operator`: machine-level rollout discipline

Those should stay. The missing value is not more generic repo/debug guidance. It
is better support for conversation mining, interruption recovery, research-only
deliverables, live runtime inspection, and end-to-end verified delivery.

## Repeated Task Families That Need New Skills

### 1. Conversation mining and prior-talk rereads

Representative asks:

- “Please see recent conversations with you, try to fix”
- “please reread conversations with Codex on this PC”
- “Look at older Claude talks at this PC to identify better the use cases”

Why a skill helps:

- the workflow is artifact-driven and repeated
- it benefits from a consistent order: history -> sessions -> repo notes ->
  synthesis
- users often want the output as a durable Markdown memo

Recommended skill:

- `conversation-forensics`

### 2. Interrupted-work recovery across repos

Representative asks:

- “continue where stopped”
- “continue where interrupted by reboot”
- “latest Codex session involving current project, but it may started elsewhere”

Why a skill helps:

- the highest-value step is often outside the current cwd
- the repeated failure mode is redoing work instead of locating the true
  unfinished thread
- the user consistently wants low-friction continuation without re-asking

Recommended skill:

- `resume-interrupted-work`

### 3. Research-first tasks that must end in Markdown

Representative asks:

- “create an *.md doc with all your findings”
- “document your findings in an md doc”
- “Don't implement or change anything yet - just propose changes in md doc”

Why a skill helps:

- the expected deliverable is stable and repeated
- the main risk is drifting into implementation too early
- evidence, findings, and recommendations need clean separation

Recommended skill:

- `research-to-md`

### 4. Live runtime triage before code edits

Representative asks:

- “please see currently running team app sessions”
- “please see launched team app instance - it stuck while launching”
- “launch, capture screenshot - see the issues, improve”

Why a skill helps:

- the user repeatedly prefers live-state truth over source-only diagnosis
- many failures are restart, restore, or stale-artifact issues rather than
  source bugs
- preserving valuable runs is a recurring constraint

Recommended skill:

- `live-runtime-triage`

### 5. Verified end-to-end delivery

Representative asks:

- “test and fix till it's working”
- “run and test yourself, till it actually works”
- “commit and push all useful changes”
- “always commit and push verified changes”

Why a skill helps:

- this is one of the highest-frequency end states
- the user wants verification before claims and focused commits in dirty trees
- the repeated mistake to avoid is stopping at analysis or leaving obvious
  repo-controlled follow-up undone

Recommended skill:

- `verified-delivery`

## Rollout Recommendation

The right enablement path is explicit promotion, not background sync.

Why:

- system-wide skill changes should be auditable and reversible
- repo-owned skills can evolve safely without silently mutating
  `C:\Users\Oleh\.codex\skills`
- the repo already has rollout discipline for wrappers and hooks; skills should
  use the same pattern

Recommended commands:

- `list-skill-pack`
- `verify-skill-pack`
- `install-skill-pack`
- `rollback-skill-pack`
- `inspect-skill-pack`

## First Batch Decision

Ship the broader first batch now:

- `conversation-forensics`
- `resume-interrupted-work`
- `research-to-md`
- `live-runtime-triage`
- `verified-delivery`

This is preferable to a one-skill pilot because:

- the patterns are already repeated heavily in local history
- the skills are small workflow compressors, not large reference manuals
- the rollout path is explicit and reversible

## Bottom Line

The main opportunity from local Codex conversation history is not another broad
“smart reasoning” layer. It is a tighter, system-wide skill pack for the exact
high-frequency workflows this user repeats:

- mine prior conversations
- recover interrupted work
- produce research notes in Markdown
- inspect live runtime state first
- finish with verified delivery and clean commit/push behavior

## Additional Second-Wave Skills

After implementing the first batch, three more reusable patterns still stood
out from the same local history:

- `windows-bootstrap-validation`
  - for repeated requests to run the real Windows installer/bootstrap script,
    classify disk/admin/winget/MSI issues, and prove the standard path works
- `launcher-integration-repair`
  - for recurring Codex/VS Code/wrapper/settings failures such as broken launch
    paths or conversations not loading in the UI
- `review-to-findings`
  - for repeated review asks that need findings first and often also need a
    repo-visible Markdown review note

## Additional Third-Wave Skills

The next useful layer from the same local history is:

- `docs-example-hardening`
  - for repeated cases where the real README or docs example was run, failed,
    and then needed both code and doc corrections
- `recent-commit-audit`
  - for requests to inspect recent commits or the latest working changes and
    turn them into concrete findings or an improvement plan
- `team-orchestration-critic`
  - for repeated Erasmus/Fenrus/team-composition prompts where critique,
    worker-count choice, and final-review visibility must materially improve the
    workflow rather than remain ceremonial
