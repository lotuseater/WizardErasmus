# Ben — helper subagent

A persistent helper agent for the main Claude Code orchestrator. Ben absorbs read-heavy tasks (file surveys, log triage, refactor slice prep, doc scans, memory synthesis) so the orchestrator's context stays clean.

## What's in here

```
plugins/ben/
├── .claude-plugin/plugin.json   # plugin manifest
├── agents/ben.md                # Ben's system prompt and memory protocol
├── skills/ben-handoff/SKILL.md  # orchestrator-side delegation protocol
└── README.md                    # this file
```

## How it works

- **Default model**: Haiku 4.5 (cheap, fast — Ben is mostly read-and-summarize).
- **Per-call override**: the orchestrator passes `model: sonnet` (or `opus`) when synthesis is needed.
- **Last choice persists**: the chosen model is stored in `~/.claude/ben-memory/last_model.txt` and reused until changed.
- **Memory parity**: Ben has the same file-based memory layout as the orchestrator (MEMORY.md index + per-fact `.md` files), at `~/.claude/ben-memory/`.

## Install (active in this Claude Code instance)

The canonical source is in this repo. To make it active:

```powershell
# Copy or symlink into the user's plugins data dir
Copy-Item -Recurse -Force `
  "C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\plugins\ben" `
  "C:\Users\Oleh\.claude\plugins\data\ben"
```

Then restart Claude Code. Ben appears as `subagent_type: "ben"` and the `/ben-handoff` skill becomes available.

Memory dir is bootstrapped automatically on first run; if you want to seed it manually:

```powershell
New-Item -ItemType Directory -Force -Path "C:\Users\Oleh\.claude\ben-memory"
Set-Content -Path "C:\Users\Oleh\.claude\ben-memory\last_model.txt" -Value haiku -NoNewline
```

## Trigger taxonomy (when the orchestrator delegates)

| Task | Recommended model |
|------|-------------------|
| Inventory / list / count | haiku |
| Survey file < 8K lines | haiku |
| Survey file > 8K lines with grouping | sonnet |
| Coupling / dependency analysis | sonnet |
| Log triage, clear error markers | haiku |
| Log triage, ambiguous failure | sonnet |
| Refactor slice prep | sonnet |
| Memory recall + synthesis | haiku → sonnet if > 10 memories |
| Git history "when did X change" | haiku |
| Doc/spec factual lookup | haiku |
| Doc/spec consistency check | sonnet |

See `skills/ben-handoff/SKILL.md` for the full protocol the orchestrator follows.
