#!/usr/bin/env python3
"""Detect whether the current session is in a Claude Code /loop iteration.

In loop mode we want Ben to be used more aggressively (lower spawn
threshold, priority redirect from gate denials) because loop sessions
accumulate ``cache_read`` fast and Ben's warm-thread reuse provides
outsized savings — yet historically Ben was *never* spawned in loop work
(forensic from session 9be0d686 / topdown 2026-05-09).

Three independent signals — any one returns True:

1. **Env**: ``WIZARD_LOOP_MODE`` or ``CLAUDE_LOOP_ACTIVE`` set truthy.
2. **Marker file**: ``~/.claude/cache/loop_active.json`` with ``ts``
   newer than ``LOOP_TTL_SECONDS`` (default 30 min). The /loop skill
   refreshes this on each iteration.
3. **Recent-prompt heuristic**: ``state["recent_prompts"]`` (last 3
   prompts written by session_tracker_hook) — if 2+ of the last 3 match
   continuation patterns (``go on`` / ``continue`` / ``/loop``), treat
   as loop. This catches loop sessions even when the env / marker
   wasn't set.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

_TRUTHY = {"1", "true", "yes", "on"}
LOOP_TTL_SECONDS = 30 * 60
_CONTINUATION_RE = re.compile(
    r"^\s*(go on|continue|proceed|carry on|keep going|next iteration|/loop\b)",
    re.IGNORECASE,
)


def _env_loop_mode() -> bool:
    for key in ("WIZARD_LOOP_MODE", "CLAUDE_LOOP_ACTIVE"):
        val = (os.environ.get(key) or "").strip().lower()
        if val in _TRUTHY:
            return True
    return False


def _marker_loop_mode() -> bool:
    path = Path.home() / ".claude" / "cache" / "loop_active.json"
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return False
    ts = data.get("ts")
    if not isinstance(ts, (int, float)):
        return False
    return (time.time() - float(ts)) <= LOOP_TTL_SECONDS


def _heuristic_loop_mode(state: dict | None) -> bool:
    """2 of last 3 prompts look like loop continuations → treat as loop."""
    if not isinstance(state, dict):
        return False
    recent = state.get("recent_prompts") or []
    if not isinstance(recent, list):
        return False
    last_n = [str(p) for p in recent[-3:] if isinstance(p, str) and p.strip()]
    if len(last_n) < 2:
        return False
    matches = sum(1 for p in last_n if _CONTINUATION_RE.match(p.strip()))
    return matches >= 2


def is_loop_mode(state: dict | None = None) -> bool:
    """True if any loop-mode signal fires. ``state`` is best-effort.

    Order:
      env (cheapest, explicit) → marker (file stat) → heuristic.
    """
    if _env_loop_mode():
        return True
    if _marker_loop_mode():
        return True
    if state is not None and _heuristic_loop_mode(state):
        return True
    return False


def mark_loop_active(now: float | None = None) -> None:
    """Refresh the marker file. Called by /loop skill at start of iteration.

    Idempotent / best-effort — never raises.
    """
    try:
        path = Path.home() / ".claude" / "cache" / "loop_active.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        ts = float(now if now is not None else time.time())
        path.write_text(
            json.dumps({"ts": ts, "iso": time.strftime(
                "%Y-%m-%dT%H:%M:%S", time.gmtime(ts))}),
            encoding="utf-8",
        )
    except Exception:
        pass


__all__ = ["is_loop_mode", "mark_loop_active", "LOOP_TTL_SECONDS"]
