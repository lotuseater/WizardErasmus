---
name: conversation-forensics
description: Use when the user wants Codex to reread old Codex talks on this PC, inspect conversation/session history, extract repeated task patterns, or write a Markdown note from local conversation artifacts.
---

# Conversation Forensics

Use this when the task is about prior Codex work on this machine rather than the current repo state alone.

## Workflow

1. Start with local artifacts, not assumptions:
   - `~/.codex/history.jsonl`
   - `~/.codex/sessions/`
   - recent repo-visible notes that summarize earlier runs
2. Cluster the asks into repeated task families before writing conclusions.
3. Separate:
   - directly observed prompt patterns
   - inferred workflow pain points
   - proposed reusable skills or automation
4. When the user asked for notes, write one concise repo-visible Markdown doc with evidence, counts, and recommendations.

## Boundaries

- Prefer Codex-local artifacts over broad repo scans.
- Do not treat one noisy session as a general pattern unless the history supports it.
- If the request is really “continue where interrupted”, pair this with `resume-interrupted-work`.
