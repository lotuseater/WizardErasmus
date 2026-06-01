#!/usr/bin/env python
"""PreCompact stamp hook for Claude Code.

Wired into the PreCompact event in ~/.claude/settings.json. Fires before EVERY
compaction -- native auto-compact (CLAUDE_CODE_AUTO_COMPACT_WINDOW), a manual
``/compact``, or a keystroke-injected ``/compact`` from self_compact.ps1.

Its single job: stamp ~/.claude/.last_self_compact.txt = now, so the hourly
time-gate (selfcompact_time_gate_hook.py on Stop, and ~/bin/compact_watcher.ps1)
resets its 60-minute timer regardless of what caused the compaction. This is the
single sync point that prevents the token-side (native) and time-side (hook)
guarantees from double-firing.

Contract: drains stdin, writes the stamp in an offset-aware ISO-8601 format that
matches PowerShell's ``(Get-Date).ToString('o')`` (so Python ``fromisoformat`` and
the PS readers agree), clears any in-flight self-compact sentinel, prints NOTHING,
and ALWAYS exits 0 -- it must never block or delay compaction.
"""
import sys
from pathlib import Path
from datetime import datetime


def main() -> int:
    # Drain stdin best-effort (avoids broken-pipe on the writer side); payload unused.
    try:
        sys.stdin.read()
    except Exception:
        pass
    try:
        claude = Path.home() / ".claude"
        claude.mkdir(parents=True, exist_ok=True)
        (claude / ".last_self_compact.txt").write_text(
            datetime.now().astimezone().isoformat(), encoding="utf-8")
        try:
            (claude / ".self_compact_pending").unlink()
        except OSError:
            pass  # sentinel absent -> nothing to clear
    except Exception:
        pass  # never let a stamp failure surface or block compaction
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
