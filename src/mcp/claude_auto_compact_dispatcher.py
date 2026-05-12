#!/usr/bin/env python3
"""claude_auto_compact_dispatcher — programmatically send `/compact` to a
managed Claude Code session at strategic moments.

Background
----------
Per-turn ``cache_read`` grows linearly with conversation length because every
model turn re-reads the cumulative context. ``/compact`` collapses prior
turns into a summary, dramatically dropping per-turn cache_read for the rest
of the session. Aggregate savings ≈ (per-turn delta × remaining turns), which
**compounds**.

The orchestrator can type ``/compact`` itself, but it rarely remembers to.
Hooks fire at strategic moments (after git commit, after test pass) — those
are clean "discrete unit done" signals where prior context is now redundant.
This dispatcher takes such a signal and writes ``/compact\\r\\n`` directly
into the managed Claude terminal.

Mechanism
---------
Three progressive fallbacks (best-effort; missing infrastructure → no-op):

1. **wizard pwsh injector** — focus-free WriteConsoleInput via
   ``ai_wrappers.wizard_pwsh_layered.build_wizard_pwsh_injector(pid)``.
   Same channel ``send_to_instance`` uses. Cleanest path.
2. **WIZARD_PWSH_CONTROL_PIPE** — when the dispatcher can't resolve a pwsh
   PID but the env var is set (it's set inside any wizard-managed
   terminal), write ``/compact\\r\\n`` to the named pipe.
3. **Marker file** — write ``~/.claude/cache/auto_compact_pending.json``
   so an external poller (or the next session_start hook) can pick it up.
   This is the lowest-fidelity fallback; useful for telemetry / debugging.

Cooldown
--------
Tracked in the existing per-session ``hook_utils`` session_state:

* ``auto_compact_last_ts`` — when we last dispatched
* ``auto_compact_last_turn`` — turn number at last dispatch
* ``auto_compact_count`` — total dispatches in this session

Default cooldown: 10 turns OR 5 minutes since last dispatch (whichever is
greater). Prevents double-fire on rapid commits.

Anti-pattern guard
------------------
Don't dispatch if the last 3 tracked tool_uses were Edits to the same file —
that's an active multi-step refactor where past tool_results inform future
edits. Detected via ``state["recent_edit_paths"]`` (populated by
session_tracker_hook).

Bypass
------
``WIZARD_AUTO_COMPACT_DISABLE=1`` — never dispatch.
``WIZARD_AUTO_COMPACT_FORCE=1`` — bypass cooldown (test/debug only).
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_COOLDOWN_TURNS = 10
DEFAULT_COOLDOWN_SECONDS = 5 * 60
COMPACT_TEXT = "/compact\r\n"

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))


# ----------------------------------------------------------------------------
# Configuration / kill-switches
# ----------------------------------------------------------------------------


def _disabled() -> bool:
    return (os.environ.get("WIZARD_AUTO_COMPACT_DISABLE") or "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _force_bypass_cooldown() -> bool:
    return (os.environ.get("WIZARD_AUTO_COMPACT_FORCE") or "").strip().lower() in {
        "1", "true", "yes", "on",
    }


# ----------------------------------------------------------------------------
# Cooldown / state policy
# ----------------------------------------------------------------------------


def _cooldown_satisfied(state: dict[str, Any], current_turn: int,
                       now: float) -> bool:
    """True if we may dispatch /compact now (cooldown elapsed).

    On a fresh session (no prior dispatch) the state has no
    ``auto_compact_last_ts`` / ``auto_compact_last_turn`` keys — cooldown
    trivially satisfied. Only when a prior dispatch is recorded do the
    seconds + turns gates apply.
    """
    if _force_bypass_cooldown():
        return True
    last_ts = state.get("auto_compact_last_ts")
    last_turn = state.get("auto_compact_last_turn")
    if last_ts is None and last_turn is None:
        # No prior dispatch — cooldown doesn't apply.
        return True
    try:
        last_ts = float(last_ts or 0)
    except Exception:
        last_ts = 0.0
    try:
        last_turn = int(last_turn or 0)
    except Exception:
        last_turn = 0
    if last_ts <= 0 and last_turn <= 0:
        # Defensive: state present but zeroed — same semantic as missing.
        return True
    if now - last_ts < DEFAULT_COOLDOWN_SECONDS:
        return False
    if current_turn - last_turn < DEFAULT_COOLDOWN_TURNS:
        return False
    return True


def _is_active_refactor(state: dict[str, Any]) -> bool:
    """True if the last 3 tracked Edits hit the same file path — orchestrator
    is in a multi-step refactor where compaction would lose needed context."""
    recent = state.get("recent_edit_paths") or []
    if not isinstance(recent, list):
        return False
    if len(recent) < 3:
        return False
    last_three = recent[-3:]
    return len(set(last_three)) == 1


def _record_dispatch(state: dict[str, Any], current_turn: int,
                     now: float) -> None:
    """Mutate state in-place to record a successful dispatch."""
    state["auto_compact_last_ts"] = now
    state["auto_compact_last_turn"] = int(current_turn)
    state["auto_compact_count"] = int(state.get("auto_compact_count") or 0) + 1


# ----------------------------------------------------------------------------
# Delivery channels (best-effort, progressive fallback)
# ----------------------------------------------------------------------------


def _try_pwsh_injector(text: str) -> bool:
    """Channel 1: wizard pwsh layered injector (focus-free WriteConsoleInput).

    Resolves the controlling pwsh PID for the current session via the
    existing ``discover_pwsh_pid_for_instance`` infrastructure. Returns True
    on success."""
    try:
        from ai_wrappers.wizard_pwsh_layered import (  # type: ignore
            build_wizard_pwsh_injector,
            discover_pwsh_pid_for_instance,
        )
    except Exception:
        return False

    instance_stub: dict[str, Any] = {}
    pwsh_pid = 0
    try:
        pwsh_pid = int(discover_pwsh_pid_for_instance(instance_stub) or 0)
    except Exception:
        pwsh_pid = 0
    if not pwsh_pid:
        return False
    try:
        inject = build_wizard_pwsh_injector(pwsh_pid)
    except Exception:
        return False
    if inject is None:
        return False
    try:
        return bool(inject(text))
    except Exception:
        return False


def _try_control_pipe(text: str) -> bool:
    """Channel 2: write to the WIZARD_PWSH_CONTROL_PIPE named pipe.

    The pipe is set up by the wizard pwsh wrapper at session launch; any
    process inside the managed terminal can write to it. Best-effort.
    """
    pipe_name = (os.environ.get("WIZARD_PWSH_CONTROL_PIPE") or "").strip()
    if not pipe_name:
        return False
    pipe_path = rf"\\.\pipe\{pipe_name}"
    try:
        with open(pipe_path, "wb", buffering=0) as fh:
            fh.write(text.encode("utf-8", "ignore"))
        return True
    except Exception:
        return False


def _write_marker_file(reason: str, current_turn: int, now: float,
                       channel: str | None = None,
                       channel_attempts: dict[str, bool] | None = None,
                       cwd: str = "") -> None:
    """Channel 3: write a marker file for offline poller / telemetry.

    Always best-effort. Doesn't block, doesn't raise. Useful even when
    direct delivery succeeds — provides an audit trail.

    ``channel`` is the channel that delivered (None = nothing reached).
    ``channel_attempts`` is a per-channel success map for diagnostics —
    e.g. ``{"pwsh": False, "pipe": True}`` lets you see which channel
    was tried and how it fared.

    ``cwd`` is the working directory the dispatch fired from. The
    auto_compact_marker_hook reads this and suppresses the notice when
    the current session's cwd differs — markers are global on disk but
    semantically per-project (a /compact in project A doesn't help
    project B's cache_read curve).
    """
    try:
        cache_dir = Path.home() / ".claude" / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / "auto_compact_pending.json"
        payload: dict[str, Any] = {
            "reason": reason,
            "turn": int(current_turn),
            "ts": float(now),
            "iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)),
            "channel": channel,
            "delivered": channel is not None,
            "cwd": str(cwd or ""),
        }
        if channel_attempts is not None:
            payload["channel_attempts"] = channel_attempts
        path.write_text(json.dumps(payload, ensure_ascii=False),
                        encoding="utf-8")
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Public entry point
# ----------------------------------------------------------------------------


def maybe_dispatch_compact(
    reason: str,
    *,
    cwd: str = "",
    session_id: str = "",
    current_turn: int | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Best-effort attempt to send ``/compact`` to a managed Claude session.

    Returns a status dict::

        {"status": "ok"|"skipped"|"disabled", "channel": "pwsh"|"pipe"|None,
         "reason": "<why>", "turn": <n>, "count": <total dispatches>}

    Never raises. If no managed terminal is reachable, status is "skipped"
    with reason "no_terminal" — the caller can fall back to advisory output.
    """
    if _disabled():
        return {"status": "disabled", "channel": None, "reason": "env_disabled"}

    now_val = float(now) if now is not None else time.time()

    # Load session state via the existing hook_utils primitive.
    try:
        from hook_utils import (  # type: ignore
            load_session_state,
            save_session_state,
        )
        state = load_session_state(cwd, session_id) or {}
    except Exception:
        state = {}

    turn_val = int(current_turn) if current_turn is not None else int(
        state.get("turn_count") or state.get("edits_count") or 0
    )

    if _is_active_refactor(state):
        return {"status": "skipped", "channel": None,
                "reason": "active_refactor", "turn": turn_val,
                "count": int(state.get("auto_compact_count") or 0)}

    if not _cooldown_satisfied(state, turn_val, now_val):
        return {"status": "skipped", "channel": None,
                "reason": "cooldown", "turn": turn_val,
                "count": int(state.get("auto_compact_count") or 0)}

    # Try delivery channels in priority order. Track per-channel result
    # so the marker file records what was attempted vs what succeeded.
    channel: str | None = None
    attempts: dict[str, bool] = {}
    pwsh_ok = _try_pwsh_injector(COMPACT_TEXT)
    attempts["pwsh"] = pwsh_ok
    if pwsh_ok:
        channel = "pwsh"
    else:
        pipe_ok = _try_control_pipe(COMPACT_TEXT)
        attempts["pipe"] = pipe_ok
        if pipe_ok:
            channel = "pipe"

    _write_marker_file(reason, turn_val, now_val,
                       channel=channel, channel_attempts=attempts,
                       cwd=cwd)

    if channel is None:
        # No managed terminal reachable. Don't update cooldown — let the
        # caller emit an advisory nudge instead.
        return {"status": "skipped", "channel": None,
                "reason": "no_terminal", "turn": turn_val,
                "count": int(state.get("auto_compact_count") or 0)}

    _record_dispatch(state, turn_val, now_val)
    try:
        save_session_state(state, cwd, session_id)
    except Exception:
        pass

    return {"status": "ok", "channel": channel, "reason": reason,
            "turn": turn_val,
            "count": int(state.get("auto_compact_count") or 0)}


__all__ = [
    "maybe_dispatch_compact",
    "DEFAULT_COOLDOWN_TURNS",
    "DEFAULT_COOLDOWN_SECONDS",
]
