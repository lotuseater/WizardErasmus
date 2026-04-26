# Terminal Session Safety

This repo has live Codex and Claude sessions in Windows Terminal. A terminal
window can contain many tabs, and a top-level close action can destroy unrelated
work. Treat terminal close as a session operation, not a window operation.

## Required Workflow

1. Snapshot first:
   `python scripts/session_handoff.py snapshot --include-text --json`
2. Identify the exact tab/session by hwnd plus required visible text.
3. Refuse to close managed loop replacements.
4. Use guarded tab close only:
   `python scripts/session_handoff.py close-tab --hwnd <hwnd> --require-text "<unique text>" --confirm-close-tab --json`
5. Re-snapshot and verify the required text disappeared while loop sidecars still
   exist.

## Hard Rules

- Do not use raw DAB coordinate clicks on Windows Terminal close buttons for
  session cleanup.
- Do not use Alt+F4 against Windows Terminal to close one session.
- Do not close by hwnd alone; hwnd identifies a host window, not a unique
  session tab.
- If guarded tab close reports that target text remains visible, stop and fix
  the tool. Do not improvise with window-level close fallbacks.
