---
name: docs-example-hardening
description: Use when README or docs examples failed in real use, and the user wants the examples, manual commands, and related tests updated so the documented path matches reality.
---

# Docs Example Hardening

Use this when the user reports that a documented example, command, or quickstart
did not actually work.

## Workflow

1. Run the documented example or command exactly as written.
2. Fix the real code or CLI issue first if the example exposed a true bug.
3. Then harden the docs:
   - correct syntax for the target shell
   - add manual command sequences when useful
   - add representative examples
   - trim misleading or stale steps
4. Add or extend tests when the docs exposed a repeatable behavior gap.

## Boundaries

- Do not update docs purely from assumption; run the real example first.
- Prefer PowerShell-safe examples on this machine unless the doc is explicitly Bash-only.
- If the task is mainly a review of docs quality without execution, pair with `review-to-findings`.
