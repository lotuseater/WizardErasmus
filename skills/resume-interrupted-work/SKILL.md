---
name: resume-interrupted-work
description: Use when the user says continue where stopped, continue where interrupted, resume after reboot, or says the latest Codex session may have started in another repo and must be recovered first.
---

# Resume Interrupted Work

Use this when the main problem is recovering the real unfinished thread, not starting fresh.

## Workflow

1. Search interruption evidence first:
   - `~/.codex/history.jsonl`
   - `~/.codex/sessions/`
   - repo artifacts that record the last failing run
2. Verify the current repo state before retrying anything.
3. Identify the highest-value unfinished path:
   - closest to a completed outcome
   - least dependent on missing external input
4. Resume from verified state instead of replaying the whole previous turn.

## Boundaries

- Cross-repo recovery is normal; do not assume the interrupted session started in the current cwd.
- Treat short prompts like `go on`, `continue`, and `resume` as authorization to continue the most relevant unfinished path after verification.
- If the task is about analyzing the old session rather than resuming it, pair with `conversation-forensics`.
