#!/usr/bin/env python3
"""SessionStart + UserPromptSubmit hook — surface pending auto-compact markers.

Forensic context (2026-05-11, three-session audit):
  - codex      474 turns, 92M  cache_read, /compact fired 0×
  - topdown   1422 turns, 277M cache_read, /compact fired 0×
  - applehedge ???   turns,            ?, /compact fired 0×

The dispatcher (claude_auto_compact_dispatcher.py) writes
``~/.claude/cache/auto_compact_pending.json`` on every milestone (build_success,
test_pass, git_commit). It tries two delivery channels: wizard pwsh injector
and WIZARD_PWSH_CONTROL_PIPE. Both require a wizard-managed terminal. In
user-launched Claude sessions (VS Code terminal, plain pwsh) neither resolves
→ ``delivered: false`` → marker rotting on disk, orchestrator never aware.

This hook is the structural safety net. On every SessionStart AND
UserPromptSubmit it reads the marker file. If a pending dispatch exists
(``delivered=false`` and ``ts`` within the last 60 minutes), it surfaces
that fact as ``additionalContext`` so the orchestrator can type ``/compact``
itself. Per-session surface count is tracked to avoid spamming every prompt
forever — after MAX_SURFACES emissions the marker is cleared.

Why structural-on-input matters (Cognos 2026-04-17 insight):
  Advisory hooks ~0% effective. The dispatcher already wrote what should
  happen; this hook just ensures the orchestrator SEES it on the next prompt.
  Because UserPromptSubmit fires guaranteed before every orch reply, the
  notice lands in the model's context window where it can actually act.

DISABLED BY DEFAULT (2026-06-03): native auto-compact now succeeds with zero
keystrokes, so the "delivery failed -> type /compact" notice below is obsolete.
Re-enable with ``WIZARD_AUTO_COMPACT_MARKER=on`` only where automatic /compact
delivery genuinely fails (bypass to force-off: ``WIZARD_AUTO_COMPACT_MARKER=0``).
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# UTF-8 stdout — Windows default cp1251 can't encode em-dashes etc.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))   # src/mcp/
sys.path.insert(0, str(_HERE))           # src/mcp/hooks/

# A marker becomes irrelevant after this many seconds — the win it represented
# (deferred /compact opportunity) has passed; new context has accumulated.
MAX_MARKER_AGE_SECONDS = 60 * 60        # 60 min

# How many times the same marker is surfaced before we give up. The
# orchestrator either acts on a prompt or doesn't; persistent reminders
# become noise. Empirically: 3 nudges = enough to catch the next prompt
# turn, not enough to overwhelm long-form work.
MAX_SURFACES = 3

# Cache dir mirror — keep in sync with claude_auto_compact_dispatcher.
_MARKER_PATH = Path.home() / ".claude" / "cache" / "auto_compact_pending.json"


def _disabled() -> bool:
    # Default OFF (2026-06-03): native auto-compact (settings.json env
    # CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=79 x window 222000 => ~175k) now succeeds with
    # zero keystrokes, so the "automatic delivery failed -> type /compact" notice this
    # hook surfaces is obsolete and actively misleading. Re-enable with
    # WIZARD_AUTO_COMPACT_MARKER=on only in session types where automatic /compact
    # delivery genuinely fails.
    val = (os.environ.get("WIZARD_AUTO_COMPACT_MARKER") or "off").strip().lower()
    return val in ("0", "false", "no", "off", "disabled")


def _read_marker() -> dict | None:
    try:
        text = _MARKER_PATH.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _clear_marker() -> None:
    try:
        _MARKER_PATH.unlink()
    except OSError:
        pass


def _marker_actionable(payload: dict, now: float) -> bool:
    """A marker is actionable if it's recent, undelivered (or channel
    failed), and hasn't been already-acted-on by a previous session."""
    ts = payload.get("ts")
    if not isinstance(ts, (int, float)) or ts <= 0:
        return False
    if now - float(ts) > MAX_MARKER_AGE_SECONDS:
        return False
    # delivered=True means a pwsh/pipe channel actually typed /compact — no
    # need to nudge the orch about it (compact already happened or queued).
    if payload.get("delivered") is True:
        return False
    # channel=None corresponds to "tried both, both failed" — exactly the
    # case this surfacer was built for.
    return True


def _resolve_session(event: dict) -> tuple[str, str]:
    cwd = (event.get("cwd")
           or os.environ.get("CLAUDE_PROJECT_DIR")
           or os.getcwd())
    session_id = (event.get("session_id") or event.get("sessionId") or "")
    return cwd, session_id


def _build_notice(payload: dict, surface_count: int) -> str:
    """Compact (~180 chars) notice — every char persists for the rest of
    the session via cache_read, so terseness matters here. The
    structural fact is "compact is pending"; the orchestrator can look
    up reason / iso / channel detail from the marker file itself if it
    needs them.
    """
    reason = str(payload.get("reason") or "milestone")
    iso = str(payload.get("iso") or "")
    # Format: one line summary, one line action prompt. ~180 chars total.
    return (
        f"<auto-compact-pending reason={reason} fired={iso} "
        f"seen={surface_count}/{MAX_SURFACES}>"
        f"Type `/compact` to reclaim ~30K cache_read/turn — a /compact "
        f"opportunity fired but automatic delivery failed in this session "
        f"type. Marker auto-clears after {MAX_SURFACES} surfaces."
        f"</auto-compact-pending>"
    )


def main() -> int:
    if _disabled():
        return 0
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    event_name = (event.get("hook_event_name")
                  or event.get("hookEventName") or "")
    # Trigger on both SessionStart and UserPromptSubmit. Don't trigger on
    # tool events — those have their own hooks, and adding a per-tool surface
    # would re-fire dozens of times per turn.
    if event_name not in ("SessionStart", "UserPromptSubmit"):
        return 0

    payload = _read_marker()
    if not payload:
        return 0

    now = time.time()
    if not _marker_actionable(payload, now):
        # Marker exists but is stale or already-delivered — clear it so
        # the file doesn't sit around forever.
        if payload.get("delivered") is True:
            _clear_marker()
        elif (now - float(payload.get("ts") or 0)) > MAX_MARKER_AGE_SECONDS:
            _clear_marker()
        return 0

    cwd, session_id = _resolve_session(event)

    # Cross-project leak suppression: the marker file is global on disk
    # (~/.claude/cache/auto_compact_pending.json) but a /compact in
    # project A doesn't reduce project B's cache_read curve — they're
    # separate Claude sessions with separate conversation histories.
    # Surface only when the marker's origin cwd matches the current
    # session's cwd. Markers without a cwd field (older format) still
    # surface everywhere — backward compat. Compare case-insensitively
    # on Windows where path casing varies.
    marker_cwd = str(payload.get("cwd") or "").strip()
    if marker_cwd:
        try:
            cur_norm = os.path.normcase(os.path.normpath(cwd or "")).rstrip(os.sep)
            mkr_norm = os.path.normcase(os.path.normpath(marker_cwd)).rstrip(os.sep)
        except Exception:
            cur_norm, mkr_norm = (cwd or "").lower(), marker_cwd.lower()
        if cur_norm and mkr_norm and cur_norm != mkr_norm:
            # Different project — don't surface someone else's compact.
            return 0

    # Per-session surface counter — keyed in session_state so multiple
    # prompts in the same session collaborate.
    try:
        from hook_utils import load_session_state, save_session_state  # type: ignore
        state = load_session_state(cwd, session_id) or {}
    except Exception:
        state = {}

    marker_ts = float(payload.get("ts") or 0)
    seen = state.get("auto_compact_marker_seen") or {}
    if not isinstance(seen, dict):
        seen = {}
    key = f"{int(marker_ts)}"
    surface_count = int(seen.get(key, 0) or 0)

    # Same-turn coalesce: SessionStart and UserPromptSubmit both fire on
    # the first prompt of a session — emitting the same notice twice in
    # the same turn is pure cache_read waste (~500 chars × remaining
    # turns). Skip the UserPromptSubmit emit when we already surfaced on
    # SessionStart for THIS marker within the last 60s.
    last_surface_ts = state.get("auto_compact_marker_last_surface_ts") or {}
    if not isinstance(last_surface_ts, dict):
        last_surface_ts = {}
    last_ts = float(last_surface_ts.get(key, 0) or 0)
    if event_name == "UserPromptSubmit" and last_ts > 0 and (now - last_ts) < 60:
        return 0

    if surface_count >= MAX_SURFACES:
        # We've nudged enough. Clear so future sessions don't see the same
        # stale marker; orchestrator either acted or chose not to.
        _clear_marker()
        return 0

    notice = _build_notice(payload, surface_count + 1)

    # Persist surface count BEFORE emitting so even a downstream failure
    # doesn't cause double-counting on retry. Also record last-surface
    # timestamp so the same-turn coalesce (SessionStart + UserPromptSubmit
    # within 60s) can suppress the second emit.
    seen[key] = surface_count + 1
    state["auto_compact_marker_seen"] = seen
    last_surface_ts[key] = now
    state["auto_compact_marker_last_surface_ts"] = last_surface_ts
    try:
        save_session_state(state, cwd, session_id)
    except Exception:
        pass

    out = {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "additionalContext": notice,
        }
    }
    try:
        print(json.dumps(out, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
