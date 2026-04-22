# Codex History Repeated Workflows — 2026-04-22

## Scope

This note reviews Codex-local artifacts on this PC to identify repeated task
families, repeated failure modes, and the highest-leverage places to improve
memory, cache, skills, and supporting scripts.

Primary sources inspected:

- `C:\Users\Oleh\.codex\history.jsonl`
- `C:\Users\Oleh\.codex\sessions\`
- `C:\Users\Oleh\.codex\AGENTS.md`
- `C:\Users\Oleh\AGENTS.md`
- existing Wizard skill-pack and rollout docs in this repo

The current `history.jsonl` sample contains `644` prompt entries.

## Observed Facts

### Prompt-family counts

- `live_runtime`: `140`
- `fix_debug`: `115`
- `continue_prompts`: `98`
- `commit_push`: `93`
- `test_verify`: `61`
- `cache_memory`: `39`
- `review_findings`: `26`
- `research_docs`: `19`
- `history_recovery`: `14`

### Top repeated exact prompts

- `implement the plan.`: `42`
- `go on`: `16`
- `go on please`: `12`
- `commit, push`: `11`
- `commit and push please`: `7`
- `commit and push`: `6`
- `please go on`: `3`
- `good, go on`: `3`

### Repeated repo mentions in history

- `Wizard_Erasmus`: `23`
- `SlavaTask`: `17`
- `MagicHat`: `15`
- `Serial_to_Google_Doc_topdown`: `8`
- `AutoEarn`: `3`

### Repeated themes visible from exact prompt text

- terse continuation prompts are common and should keep driving the active path
- commit/push requests are frequent and usually come after verification asks
- live GUI/session inspection is more common than source-only diagnosis
- the user frequently asks for durable Markdown notes in addition to chat output
- system-wide Codex behavior and memory policy changes recur often enough to justify managed rollout paths

## Inferences

### Workflow compression still missing

The current skill pack already covers conversation forensics, interruption
recovery, research-to-md, verified delivery, runtime triage, and rollout
discipline. The remaining gap is not generic repo exploration. The gap is
repeatable audit workflows around:

- memory hygiene
- cache telemetry interpretation
- turning findings into durable memory/AGENTS rules without broadening scope silently

### Cache opportunities are more about repeated paths and commands than one-off prompts

Session sampling still shows hot file-path hints and repeated shell probes such
as `git status`, `rg -n`, and `get-content`. That aligns with prior repo cache
audits: repeated archaeology and rereads matter more than synthetic benchmark wins.

### The most expensive repeated failures are operational, not algorithmic

The frequent combinations are:

- fix/debug after a live session or GUI check
- continue/resume after partial progress
- commit/push after implementation
- test/verify before publication

That means the highest-value additions are narrow workflow helpers and
reporting surfaces, not another broad “smart reasoning” layer.

## Recommended Additions

### Skills

- `memory-hygiene-audit`
- `cache-telemetry-audit`
- `persistent-memory-sync`

### Scripts and tools

- `analyze_codex_history.py` plus `codex_history_report`
- `audit_memory_cache_stack.py` plus `memory_hygiene_report` and `cache_hotspots`
- a managed Codex memory-write binary patch helper with prepare/verify/activate/rollback stages

### Persistent-memory candidates

- continue terse continuation prompts without re-asking
- do the obvious follow-up fix inside the same software-engineering turn
- use repo-visible docs when the user asks for findings, research, or reviews
- prefer explicit rollout and rollback for global Codex changes instead of manual edits under `~/.codex`

## What Not To Add

- another generic conversation-mining skill; `conversation-forensics` already covers it
- another broad repo-triage skill; `repo-triage` is already the right default
- ad hoc global-memory mutation scripts that skip docs, backups, or rollback paths
