#!/usr/bin/env python3
"""PreToolUse:Agent — deny fresh Ben spawn when a warm thread is available.

Companion to ``ben_thread_record_hook``. The recorder populates
``ben_agent_id`` in session_state after a successful Ben spawn; this guard
reads that state and, if a live warm thread exists, denies the next
fresh ``Agent(subagent_type="ben", ...)`` call with a redirect telling
the orchestrator to use ``SendMessage(to=<agent_id>, prompt=...)``.

Why structural enforcement matters here
---------------------------------------
The ``ben-handoff/SKILL.md`` documents Step 5 (spawn-vs-reuse decision)
but the orchestrator skipped it twice in the 2026-05-10 DonutGame
session, paying ~24K tokens of cold-start that warm reuse would have
saved. Per Cognos memory: advisory hooks that compete with foreground
reasoning have ~0% effectiveness; structural deny hooks are the only
reliable mechanism. This hook mirrors the pattern of
``smart_tool_gate_hook`` and ``large_read_to_ben_hook``.

Live thread criteria (must ALL hold)
------------------------------------
* ``state["ben_agent_id"]`` is a non-empty string
* ``state["ben_agent_spawned_ts"]`` is within ``MAX_AGENT_AGE_SECONDS``
  (30 min — beyond that the framework likely expired the thread)
* ``state["ben_reuse_count"] < MAX_REUSES`` (10 — beyond that we want a
  fresh thread + handoff memory, per the L5c protocol)

Modes via ``WIZARD_BEN_REUSE_GUARD_MODE``:
  off   — disable entirely
  hint  — emit additionalContext, allow fresh spawn (DEFAULT)
  deny  — block fresh spawn outright

Default changed 2026-05-12 from ``deny`` to ``hint``: SendMessage is the
tool the deny redirect points at, but in the current Claude Code build
SendMessage is not exposed to the orchestrator (verified via ToolSearch
2026-05-12). Denying a fresh spawn while the suggested alternative is
unavailable would deadlock the orchestrator. Hint mode preserves the
"there's a warm thread, here is its agentId" signal without blocking.
Set ``WIZARD_BEN_REUSE_GUARD_MODE=deny`` explicitly once SendMessage is
confirmed in your Claude Code version.

Fail-open: any exception emits empty stdout (passthrough).
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# UTF-8 stdout/stdin — Windows default cp1251 can't encode em-dashes etc.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))  # src/mcp/
sys.path.insert(0, str(_HERE))          # src/mcp/hooks/

# Mirror the ben_thread_state constants directly — keep this hook
# importable even if ben_thread_state.py temporarily unavailable.
MAX_AGENT_AGE_SECONDS = 30 * 60
MAX_REUSES = 10


def _mode() -> str:
    # Default changed 2026-05-12 from "deny" to "hint" — SendMessage (the
    # tool the deny redirect points at) is not available in the current
    # Claude Code build. Denying a fresh spawn while the alternative is
    # unavailable would deadlock the orchestrator. Set explicitly to "deny"
    # once SendMessage is confirmed available.
    val = (os.environ.get("WIZARD_BEN_REUSE_GUARD_MODE") or "hint").strip().lower()
    if val in ("off", "0", "false", "no", "disabled"):
        return "off"
    if val in ("deny", "block", "blocking"):
        return "deny"
    return "hint"


def _resolve_session(event: dict) -> tuple[str, str]:
    cwd = (event.get("cwd")
           or os.environ.get("CLAUDE_PROJECT_DIR")
           or os.getcwd())
    session_id = (event.get("session_id") or event.get("sessionId") or "")
    return cwd, session_id


def _is_warm(state: dict) -> tuple[bool, dict]:
    """Return (warm, info). Info has agent_id / age_seconds / reuse_count
    so the deny message can be informative."""
    agent_id = state.get("ben_agent_id")
    if not agent_id or not isinstance(agent_id, str):
        return False, {}
    spawned_ts = state.get("ben_agent_spawned_ts", 0)
    if not isinstance(spawned_ts, (int, float)) or spawned_ts <= 0:
        return False, {}
    age = time.time() - float(spawned_ts)
    if age > MAX_AGENT_AGE_SECONDS:
        return False, {}
    reuse_count = int(state.get("ben_reuse_count", 0) or 0)
    if reuse_count >= MAX_REUSES:
        # Cap reached — caller should request handoff memory + spawn fresh.
        # We let this through (don't deny) so the spawn_after_handoff
        # path can run; the orchestrator's skill handles the handoff.
        return False, {"agent_id": agent_id, "age_seconds": age,
                       "reuse_count": reuse_count, "cap_reached": True}
    return True, {"agent_id": agent_id, "age_seconds": age,
                  "reuse_count": reuse_count, "cap_reached": False}


def _build_redirect(info: dict) -> str:
    return (
        f"<ben-warm-thread>\n"
        f"Ben thread is already warm in this session.\n"
        f"  agent_id:    {info['agent_id']}\n"
        f"  age:         {info['age_seconds']:.0f}s "
        f"(cap {MAX_AGENT_AGE_SECONDS}s)\n"
        f"  reuse_count: {info['reuse_count']}/{MAX_REUSES}\n"
        f"\n"
        f"Use SendMessage to continue the warm thread instead of paying\n"
        f"the ~12K-token cold-start cost of a fresh Agent spawn:\n"
        f"\n"
        f"  SendMessage(to=\"{info['agent_id']}\", prompt=\"<self-contained brief>\")\n"
        f"\n"
        f"To force a fresh spawn (e.g., the new task is a sharply\n"
        f"different domain), first invalidate the cached id:\n"
        f"\n"
        f"  python -c \"import sys; sys.path.insert(0, r'<repo>/src/mcp');\n"
        f"             import ben_thread_state; ben_thread_state.invalidate(\n"
        f"               reason='domain_shift')\"\n"
        f"\n"
        f"Or set WIZARD_BEN_REUSE_GUARD_MODE=off in the spawning env to\n"
        f"disable this gate entirely.\n"
        f"</ben-warm-thread>"
    )


def main() -> int:
    mode = _mode()
    if mode == "off":
        return 0

    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    if (event.get("tool_name") or "") != "Agent":
        return 0
    inp = event.get("tool_input") or {}
    if not isinstance(inp, dict):
        return 0
    if (inp.get("subagent_type") or "").lower() != "ben":
        return 0

    cwd, session_id = _resolve_session(event)
    try:
        from hook_utils import load_session_state  # type: ignore
        state = load_session_state(cwd, session_id) or {}
    except Exception:
        return 0

    warm, info = _is_warm(state)
    if not warm:
        return 0

    redirect = _build_redirect(info)
    if mode == "deny":
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": redirect,
            }
        }
    else:
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": redirect,
            }
        }
    try:
        print(json.dumps(payload, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
