---
name: review-to-findings
description: Use when the user asks for a review of code, recent commits, another agent's work, or a moving tree and wants concrete findings first, often with a repo-visible Markdown note.
---

# Review To Findings

Use this when the user wants review output, not implementation-first work.

## Workflow

1. Review the actual changed code, runtime evidence, or recent commits first.
2. Prioritize findings:
   - bugs
   - regressions
   - missing tests
   - weak assumptions or sequencing risks
3. Present findings before summary.
4. If the user asked for a file, save the findings in a repo-visible Markdown note as well as reporting them in chat.

## Boundaries

- Keep optional refactor advice secondary to concrete problems.
- If the tree is moving, resnapshot before finalizing conclusions.
- If the user asks to take over after review, switch from review mode into implementation only after the findings are established.
