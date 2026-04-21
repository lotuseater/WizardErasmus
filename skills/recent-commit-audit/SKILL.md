---
name: recent-commit-audit
description: Use when the user asks to study recent commits or the latest changes, review them for problems, and produce concrete findings or an improvement plan before or alongside implementation.
---

# Recent Commit Audit

Use this when the review surface is the latest commit range or active working
changes rather than one isolated file.

## Workflow

1. Inspect the requested recent commit range or latest repo changes first.
2. Focus the audit on:
   - regressions
   - behavior mismatches
   - lifecycle or ownership risks
   - missing tests
3. Produce findings first, then an improvement plan if the user asked for it.
4. If the user also wants fixes, move from audit into implementation only after
   the concrete problems are clear.

## Boundaries

- Do not pad the audit with generic praise.
- Review runtime consequences, not just diff text, when the changed area is operational.
- If the user wants a persistent note, pair with `research-to-md` or `review-to-findings`.
