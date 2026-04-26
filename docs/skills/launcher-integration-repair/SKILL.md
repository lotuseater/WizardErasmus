---
name: launcher-integration-repair
description: Use when Codex, VS Code, Cursor, wrappers, hooks, settings, or launch-path integration is broken and the user wants the real launch chain repaired.
---

# Launcher Integration Repair

Use this when the problem is how Codex is launched or integrated into the editor, not the target repo logic itself.

## Workflow

1. Inspect the real launch chain first:
   - `where codex`
   - wrapper launchers
   - `chatgpt.cliExecutable`
   - relevant settings files
   - current `~/.codex` config and hook state
2. Verify where the failure appears:
   - terminal only
   - VS Code visual plugin only
   - cross-project or machine-wide
3. Prefer structural fixes at the actual launch point over prompt-only guidance.
4. Re-test with the real user-facing launcher after the change.
5. For Codex/Claude session handoff tasks, prefer the shared handoff path:
   `python scripts\session_handoff.py discover|resume|resume-loop|handoff`
   or Wizard MCP `terminal_session_*` tools. Do not manually reimplement
   session discovery unless the shared tool is broken.

## Boundaries

- Do not assume the current repo is the only affected scope.
- If the issue is specifically about enabling hooks or wrappers safely, pair with `rollout-operator`.
- If the issue is really about interrupted work recovery after launch failed, pair with `resume-interrupted-work`.
