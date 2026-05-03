#!/usr/bin/env python3
"""Per-session idle/busy signal for the Wizard loop driver.

Fired by Claude Code's ``Stop`` and ``UserPromptSubmit`` hooks. When invoked
under a managed loop session (env var ``WIZARD_LOOP_SESSION_ID`` set), writes
``idle.json`` or ``busy.json`` into the session's signal directory with a
unix timestamp.

The IdleWatchLoop polls these two files' mtimes to know whether the agent is
idle (``Stop`` was last) or busy (``UserPromptSubmit`` was last). This is the
authoritative signal: there is no need to OCR-match the TUI to recognize
``❯`` vs ``›`` vs box-drawing corners.

Non-loop Claude sessions are no-ops — without ``WIZARD_LOOP_SESSION_ID``, the
hook exits 0 immediately so it never affects unrelated work.

Argv[1] selects the event:
    ``idle``  — written from the Stop hook (agent finished its response)
    ``busy``  — written from the UserPromptSubmit hook (a new prompt arrived)

Signal directory resolution order:
    1. ``WIZARD_LOOP_SIGNAL_DIR`` env (the wrapper sets this explicitly)
    2. ``%LOCALAPPDATA%\\WizardLoops\\<session_id>\\``
    3. ``~/.wizard/loops/<session_id>/`` (POSIX fallback)
"""
from __future__ import annotations

import json
import os
import sys
import time


def _resolve_signal_dir(session_id: str) -> str:
    explicit = os.environ.get("WIZARD_LOOP_SIGNAL_DIR", "").strip()
    if explicit:
        return explicit
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return os.path.join(local, "WizardLoops", session_id)
    return os.path.join(os.path.expanduser("~"), ".wizard", "loops", session_id)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    session_id = os.environ.get("WIZARD_LOOP_SESSION_ID", "").strip()
    if not session_id:
        return 0
    event = (args[0] if args else "idle").strip().lower()
    if event not in ("idle", "busy"):
        return 0
    signal_dir = _resolve_signal_dir(session_id)
    try:
        os.makedirs(signal_dir, exist_ok=True)
        target = os.path.join(signal_dir, f"{event}.json")
        payload = {
            "timestamp": time.time(),
            "session_id": session_id,
            "event": event,
        }
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp, target)
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
