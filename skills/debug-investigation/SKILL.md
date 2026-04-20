---
name: debug-investigation
description: Use when investigating a bug, failure, regression, or flaky behavior and you need a reproduction-first workflow before deeper context expansion.
---

# Debug Investigation

## Workflow

1. Reproduce the issue with the cheapest reliable command.
2. Capture the concrete failure signal:
   - error text
   - failing test
   - stack trace
   - visible UI state if relevant
3. Narrow the scope with shell search first.
4. Escalate only when needed:
   - `error_diagnosis` for structured root-cause analysis
   - `recall_lessons` for repeated failure patterns
   - `prepare_context` only if the failure spans several modules
5. Verify the fix with the same reproduction path.

## Token rules

- Do not front-load broad context before reproduction.
- Prefer one known failing command over several speculative inspections.
- Keep notes concrete: cause, changed surface, verification.

## Pairings

- Use `repo-triage` first if the repo is unfamiliar.
- Use `visual-e2e-operator` if the bug is browser or UI visible.
