#!/usr/bin/env python3
"""PostToolUse:Agent — auto-populate `ben_agent_id` from Ben spawn results.

Forensic context (2026-05-10): the L5a Ben-thread-reuse mechanism shipped
with `ben_thread_state.get_or_spawn()` and the `ben-handoff` skill, but the
orchestrator routinely skipped Step 5 of the skill and called fresh
``Agent(subagent_type="ben", ...)`` without recording the returned
``agentId``. Result: every Ben spawn paid the ~12K-token cold-start cost
even when reuse was viable.

This hook structurally closes the gap. After any successful
``Agent(subagent_type="ben")`` call, parse the agentId from the
tool_response text (Claude Code formats it as
``(use SendMessage with id <hex> to continue this agent)``) and persist
it via ``ben_thread_state.record_spawn``. After any successful
``SendMessage`` call to a Ben agentId, increment the reuse counter via
``ben_thread_state.record_reuse``.

Without this hook, ``ben_agent_id`` is never set in session_state and the
companion ``ben_thread_reuse_guard_hook`` has nothing to gate on.

Modes via ``WIZARD_BEN_THREAD_RECORD_MODE``:
  off   — disable entirely
  on    — record (DEFAULT)

Fail-open: any exception emits empty stdout (passthrough).
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# UTF-8 stdout/stdin — Windows default cp1251 can't encode em-dashes etc.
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

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))  # src/mcp/
sys.path.insert(0, str(_HERE))          # src/mcp/hooks/

# Match Claude Code's stock format for surfacing a continuable agentId.
# Examples seen in tool_response:
#   "(use SendMessage with id 0123abcd to continue this agent)"
#   "(use SendMessage with id: 'ab12cd34' to continue this agent)"
_AGENT_ID_RE = re.compile(
    r"SendMessage\s+with\s+(?:id|to)[:\s]+['\"]?([0-9a-f]{6,})['\"]?",
    re.IGNORECASE,
)


def _mode() -> str:
    val = (os.environ.get("WIZARD_BEN_THREAD_RECORD_MODE") or "on").strip().lower()
    if val in ("off", "0", "false", "no", "disabled"):
        return "off"
    return "on"


def _extract_agent_id(tool_response) -> str | None:
    """Pull a hex agentId out of the tool_response text. Returns None if
    the response doesn't contain the standard SendMessage hint."""
    text = ""
    if isinstance(tool_response, str):
        text = tool_response
    elif isinstance(tool_response, list):
        for blk in tool_response:
            if isinstance(blk, dict) and blk.get("type") == "text":
                text += (blk.get("text") or "")
    elif isinstance(tool_response, dict):
        text = tool_response.get("content") or tool_response.get("text") or ""
        if isinstance(text, list):
            buf = []
            for blk in text:
                if isinstance(blk, dict) and blk.get("type") == "text":
                    buf.append(blk.get("text") or "")
            text = "\n".join(buf)
    if not text:
        return None
    m = _AGENT_ID_RE.search(text)
    return m.group(1) if m else None


def _resolve_session(event: dict) -> tuple[str, str]:
    cwd = (event.get("cwd")
           or os.environ.get("CLAUDE_PROJECT_DIR")
           or os.getcwd())
    session_id = (event.get("session_id") or event.get("sessionId") or "")
    return cwd, session_id


def _handle_agent_spawn(event: dict) -> None:
    """Record agentId after a fresh Agent(subagent_type='ben') call."""
    inp = event.get("tool_input") or {}
    if not isinstance(inp, dict):
        return
    if (inp.get("subagent_type") or "").lower() != "ben":
        return

    agent_id = _extract_agent_id(event.get("tool_response"))
    if not agent_id:
        return

    cwd, session_id = _resolve_session(event)
    try:
        import ben_thread_state  # type: ignore
        ben_thread_state.record_spawn(agent_id, cwd=cwd, session_id=session_id)
    except Exception:
        pass


def _handle_sendmessage_reuse(event: dict) -> None:
    """Increment reuse counter after a successful SendMessage call.

    SendMessage's tool_input has a ``to`` field with the agentId; we only
    bump the counter if it matches the persisted ``ben_agent_id``.
    """
    inp = event.get("tool_input") or {}
    if not isinstance(inp, dict):
        return
    target = inp.get("to") or inp.get("agent_id") or ""
    if not target or not isinstance(target, str):
        return

    cwd, session_id = _resolve_session(event)
    try:
        from hook_utils import load_session_state  # type: ignore
        import ben_thread_state  # type: ignore
        state = load_session_state(cwd, session_id) or {}
        if state.get("ben_agent_id") != target:
            return  # SendMessage to a different agent — not Ben.
        ben_thread_state.record_reuse(cwd=cwd, session_id=session_id)
    except Exception:
        pass


def main() -> int:
    if _mode() == "off":
        return 0
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    tool_name = event.get("tool_name") or ""
    if tool_name == "Agent":
        _handle_agent_spawn(event)
    elif tool_name == "SendMessage":
        _handle_sendmessage_reuse(event)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
