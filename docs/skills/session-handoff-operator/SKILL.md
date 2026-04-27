---
name: session-handoff-operator
description: Use when Codex needs to find a specific Codex or Claude terminal/session by text, project, title, hwnd, process id, or session id; restart/resume it normally or in loop mode; monitor the replacement; or close the original safely.
---

# Session Handoff Operator

Use the deterministic repo tool before manual DAB/window archaeology.

## Primary Tool

From `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`, use:

```powershell
python scripts\session_handoff.py <subcommand> [selectors] [options]
```

Subcommands are independently useful:

- `inventory`: fast current terminal overview; use this first for live terminal
  navigation.
- `discover`: find ranked candidates only.
- `inspect`: inspect one selected candidate.
- `resume`: build or launch a normal resume.
- `resume-loop`: build or launch a looped resume.
- `monitor`: observe a managed session for healthy state.
- `close-original`: close only the matched original, with explicit confirmation.
- `handoff`: compose loop resume, optional monitor, and optional original close.

## Selector Pattern

Prefer the narrowest reliable selector:

```powershell
python scripts\session_handoff.py discover --provider codex --match-text "unique text" --json
python scripts\session_handoff.py discover --provider codex --project SlavaTask --title SlavaTask --json
python scripts\session_handoff.py inventory --json
python scripts\session_handoff.py inventory --include-text --json
python scripts\session_handoff.py resume-loop --session-id <id> --period 60 --dry-run --json
python scripts\session_handoff.py resume-loop --session-id <id> --visible-terminal
```

Use `inventory` before `snapshot`, `discover`, or manual DAB calls when the
task is to understand currently visible PowerShell/Windows Terminal state. The
default output is metadata-only and fast: windows, titles, hwnds, managed
session ids, target/sidecar PIDs, update times, and relevant processes. Add
`--include-text` only when terminal text is needed, because text extraction can
be slower.

Use `--first` only after checking candidate ranking or when the selector is exact.
Use `--no-windows` when live DAB window discovery is unnecessary.
Use `--period 60` for short verification runs; omit `--period` for the loop
wrapper's production default period.
Use `--visible-terminal` when the replacement must be visible to the user.

## Safety Rules

- Do not close originals until the replacement is verified.
- `close-original` requires `--confirm-close-original`.
- Use `--allow-focus-fallback` only when a tab close needs foreground keyboard input.
- Use `--force-kill-original` only when explicitly requested or when graceful close is impossible and safe.
- Hooks are advisory only; do not use hooks to restart or close live sessions.
- Never use raw DAB coordinate clicks, Alt+F4, or top-level window close buttons
  on Windows Terminal hosts while trying to close one session tab. Use
  `snapshot` and `close-tab` with required visible text. If the guarded close
  fails or the same text remains visible, stop and improve the tool instead of
  falling back to window-level close.

## MCP Tools

When Wizard MCP is available, prefer:

- `terminal_session_discover`
- `terminal_session_inventory`
- `terminal_session_handoff`
- `terminal_session_monitor`
- `terminal_session_close_original`

These call the same shared script and preserve the same safety defaults.
