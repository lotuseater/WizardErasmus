#!/usr/bin/env python3
"""Gemini CLI afterAgent hook: one round of self-improvement per session.

Gate:
  WIZARD_GEMINI_SELF_IMPROVE=1    Opt-in. Anything else (including unset) disables
                                  the hook entirely so Gemini replies pass through.

Protocol skip:
  Wizard Team App exchanges coded tags such as ``((oversight-...``, ``((worker-...``,
  ``((erasmus-review-...``, ``((fenrus-validation-...``, ``((subworker-...`` etc.
  Those messages are structured IPC; asking the agent to "improve" them destroys
  the protocol. The marker regex below catches the full tag family.

State file:
  Lives under ``~/.claude/cache/gemini_self_improve/`` (the same root as
  tool_cache) so the state survives TEMP cleanups and reboots. One file per
  session_id; 60s window between "asked to improve" and "accept improvement".

The hook returns {"decision": "allow" | "deny"} — this is the Gemini CLI's
afterAgent schema, NOT Claude Code's PreToolUse schema. Do not copy this
envelope into Claude Code hooks.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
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

# --- Gate ------------------------------------------------------------------
_ENABLED = os.environ.get("WIZARD_GEMINI_SELF_IMPROVE", "").strip() == "1"

# --- Protocol markers ------------------------------------------------------
# Compiled regex so we don't allocate a list comprehension per call. Matches the
# OPENING half of each Wizard Team App tag pair. If any of these appear in the
# response text, treat the message as structured IPC and don't request a rewrite.
_PROTOCOL_MARKER_RE = re.compile(
    r"(?:<<|\(\()"                      # tag opener: "<<" or "(("
    r"(?:oversight|worker|subworker|"    # workers & leaders
    r"erasmus-review|fenrus-review|"     # review tags
    r"fenrus-validation|erasmus|"        # validation / top-level erasmus
    r"review-by|prompt-|verdict-|"       # review routing / outcomes
    r"handoff-|dispatch-|leader-|"       # coordination
    r"session-|plan-)"                   # session & plan
)

# Persistent state root — survives %TEMP% cleanup.
_STATE_ROOT = Path.home() / ".claude" / "cache" / "gemini_self_improve"
try:
    _STATE_ROOT.mkdir(parents=True, exist_ok=True)
except Exception:
    # Fall back to $TEMP if home isn't writable (e.g. CI).
    _STATE_ROOT = Path(os.environ.get("TEMP") or "/tmp")

_IMPROVE_WINDOW_S = 60


def _state_path(session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id or "default")
    return _STATE_ROOT / f"{safe}.json"


def _load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(path: Path, state: dict) -> None:
    try:
        path.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


def _allow(msg: str = "") -> None:
    payload = {"decision": "allow"}
    if msg:
        payload["systemMessage"] = msg
    print(json.dumps(payload))


def main() -> None:
    if not _ENABLED:
        _allow()
        return

    try:
        event = json.load(sys.stdin)
    except Exception:
        _allow()
        return

    response = event.get("prompt_response") or event.get("response") or ""
    session_id = event.get("session_id") or "default"

    # Protocol messages pass through unconditionally.
    if _PROTOCOL_MARKER_RE.search(response):
        _allow()
        return

    state_path = _state_path(session_id)
    state = _load_state(state_path)
    now = time.time()
    last = float(state.get("last_improved_at") or 0.0)

    # Already asked for an improvement; this response IS the improvement — accept it.
    if last > 0 and (now - last) < _IMPROVE_WINDOW_S:
        state["last_improved_at"] = 0
        _save_state(state_path, state)
        _allow()
        return

    # First pass on this turn: ask for one refinement.
    state["last_improved_at"] = now
    _save_state(state_path, state)

    feedback = (
        "Please review your previous answer. Can it be improved? "
        "Check for: clarity, conciseness, technical accuracy, and adherence "
        "to instructions. If it is already optimal, you can repeat it or "
        "slightly polish it. Provide your final, improved response now."
    )
    print(json.dumps({
        "decision": "deny",
        "reason": feedback,
        "systemMessage": "Self-improvement hook: requesting one round of refinement",
    }))


if __name__ == "__main__":
    main()
