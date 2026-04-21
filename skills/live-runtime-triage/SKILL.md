---
name: live-runtime-triage
description: Use when the user asks to inspect running apps, sessions, processes, logs, screenshots, or other live runtime state before making code changes.
---

# Live Runtime Triage

Use this when the fastest path to truth is the live system, not static code inspection.

## Workflow

1. Inspect the live runtime first:
   - running processes
   - active sessions
   - recent logs/artifacts
   - screenshots or visible UI state when relevant
2. Distinguish:
   - currently live failure
   - stale restore artifact
   - already-fixed but unrestarted binary
3. Reproduce or verify the symptom with the real app path before patching.
4. Only then narrow to the code path that explains the live behavior.

## Boundaries

- Do not jump straight to source-only diagnosis when live state is accessible.
- Preserve valuable live runs unless the user explicitly allows stopping them.
- If the task is mostly about GUI/browser screenshots, pair with `visual-e2e-operator`.
