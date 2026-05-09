#!/usr/bin/env python3
"""Claude UserPromptSubmit hook that writes advisory skill-route hints."""

from __future__ import annotations

import json
import os
import sys
# UTF-8 stdout — Windows default cp1251 can't encode em-dashes etc.
# Without this, `print()` raises UnicodeEncodeError → bare-except swallows
# it → the hook silently emits NOTHING. See commit eb5f0cd for context.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

os.environ["WIZARD_HOOK"] = "1"

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
if WIZARD_DIR not in sys.path:
    sys.path.insert(0, WIZARD_DIR)

from skill_route_hints import build_skill_hint, save_skill_hint


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0
    prompt = str(event.get("prompt") or "").strip()
    if not prompt or prompt.startswith("/"):
        return 0
    cwd = str(event.get("cwd") or "")
    session_id = str(event.get("session_id") or event.get("sessionId") or "")
    try:
        hint = build_skill_hint("claude", prompt, cwd=cwd, session_id=session_id, source="UserPromptSubmit")
        if not hint:
            return 0
        written = save_skill_hint("claude", hint, cwd=cwd, session_id=session_id)
        if written and os.environ.get("WIZARD_HOOK_DEBUG_STDOUT") == "1":
            print(json.dumps({"skill_hint_written": True, "paths": written}, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
