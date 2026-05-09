#!/usr/bin/env python3
"""ben_thread_state — track Ben's live agentId across orchestrator delegations.

Plain ``Agent(subagent_type="ben", ...)`` calls always spawn a fresh Ben:
re-loads the agent body, re-runs the memory-protocol Reads, re-reads the
preflight cache. Each fresh spawn costs ~10-15K tokens of init overhead.

When the previous delegation returned an ``agentId`` (visible in the Agent
tool's result text), that same Ben thread can be resumed via
``SendMessage(to=<agentId>, prompt=...)`` for nearly free — Ben already has
the system prompt, memory, and preflight context in his thread.

This module wraps the orchestrator-side state needed to drive that policy
cleanly. The orchestrator-side skill (`ben-handoff/SKILL.md`) calls into
``get_or_spawn(prompt)`` before each Ben delegation to decide spawn-vs-reuse.

Design choices:
* Per-orchestrator-session state (uses hook_utils.session_state).
* Hard cap on reuses (default ``MAX_REUSES=10``) — Ben's own thread context
  grows; warm reuse is good early, fresh is better late.
* Hard cap on age (``MAX_AGENT_AGE_SECONDS=1800`` = 30 min) — older agentIds
  are likely stale (framework expired the thread).
* Triggers a "handoff memory" write on the Nth reuse: orchestrator should
  send Ben a final SendMessage instructing him to dump a 150-word summary
  to ``~/.claude/ben-memory/handoff_<ts>.md`` before discard. Subsequent
  fresh-spawn Ben picks up the handoff via his memory-protocol Reads.

API:
    state = ben_thread_state.get_or_spawn(prompt)
    state["mode"]      # "spawn" | "reuse" | "spawn_after_handoff"
    state["agent_id"]  # str or None — the agentId to SendMessage to (reuse mode)
    state["reuse_count"]  # int — number of reuses on this id
    state["should_handoff"]  # bool — True when orchestrator should request
                              # handoff-memory before the NEXT spawn

    # After Agent / SendMessage returns:
    ben_thread_state.record_result(agent_id, succeeded)

    # When orchestrator decides to discard the thread (e.g. domain shift):
    ben_thread_state.invalidate(reason="<short reason>")
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# Resolve hook_utils relative to this file's directory.
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))


MAX_REUSES = 10                  # then handoff + fresh spawn
MAX_AGENT_AGE_SECONDS = 30 * 60  # 30 min — beyond this, treat as stale


def _load_state(cwd: str = "", session_id: str = "") -> dict:
    try:
        from hook_utils import load_session_state  # type: ignore
        return load_session_state(cwd, session_id) or {}
    except Exception:
        return {}


def _save_state(state: dict, cwd: str = "", session_id: str = "") -> None:
    try:
        from hook_utils import save_session_state  # type: ignore
        save_session_state(state, cwd, session_id)
    except Exception:
        pass


def _now() -> float:
    return time.time()


def _is_thread_alive(state: dict) -> bool:
    """A live ben_agent_id is one that's set, recent, and under the
    reuse cap. Anything else is treated as needing a fresh spawn."""
    agent_id = state.get("ben_agent_id")
    if not agent_id or not isinstance(agent_id, str):
        return False
    spawned_ts = state.get("ben_agent_spawned_ts", 0)
    if not isinstance(spawned_ts, (int, float)) or spawned_ts <= 0:
        return False
    if _now() - spawned_ts > MAX_AGENT_AGE_SECONDS:
        return False
    reuse_count = int(state.get("ben_reuse_count", 0) or 0)
    if reuse_count >= MAX_REUSES:
        return False
    return True


def get_or_spawn(prompt: str = "", *, cwd: str = "", session_id: str = "") -> dict:
    """Decide spawn-vs-reuse for the next Ben delegation.

    Returns a dict with keys:
        mode:           "spawn" | "reuse" | "spawn_after_handoff"
        agent_id:       str | None (when mode=="reuse")
        reuse_count:    int — current count (0 for fresh spawn)
        should_handoff: bool — True if the orchestrator should request a
                        handoff-memory write BEFORE this delegation
                        (i.e., we've crossed the cap). Mode will be
                        "spawn_after_handoff" in that case.

    The orchestrator side is expected to:
      - mode=="reuse": call SendMessage(to=agent_id, prompt=...)
      - mode=="spawn": call Agent(subagent_type="ben", ...) fresh
      - mode=="spawn_after_handoff": send a final SendMessage to the
        existing agent_id requesting handoff memory write, THEN call
        Agent(...) fresh on the next delegation.
    """
    state = _load_state(cwd, session_id)
    reuse_count = int(state.get("ben_reuse_count", 0) or 0)

    # Cap-crossing check — handoff path.
    agent_id = state.get("ben_agent_id")
    spawned_ts = state.get("ben_agent_spawned_ts", 0)
    if (
        agent_id
        and isinstance(spawned_ts, (int, float))
        and spawned_ts > 0
        and _now() - spawned_ts <= MAX_AGENT_AGE_SECONDS
        and reuse_count >= MAX_REUSES
    ):
        return {
            "mode": "spawn_after_handoff",
            "agent_id": agent_id,
            "reuse_count": reuse_count,
            "should_handoff": True,
        }

    if _is_thread_alive(state):
        return {
            "mode": "reuse",
            "agent_id": agent_id,
            "reuse_count": reuse_count,
            "should_handoff": False,
        }

    return {
        "mode": "spawn",
        "agent_id": None,
        "reuse_count": 0,
        "should_handoff": False,
    }


def record_spawn(agent_id: str, *, cwd: str = "", session_id: str = "") -> None:
    """Persist a freshly-spawned Ben's agentId. Resets reuse_count to 0."""
    if not agent_id:
        return
    state = _load_state(cwd, session_id)
    state["ben_agent_id"] = agent_id
    state["ben_agent_spawned_ts"] = _now()
    state["ben_reuse_count"] = 0
    state["ben_last_use_ts"] = _now()
    _save_state(state, cwd, session_id)


def record_reuse(*, cwd: str = "", session_id: str = "") -> None:
    """Increment the reuse counter after a successful SendMessage."""
    state = _load_state(cwd, session_id)
    if not state.get("ben_agent_id"):
        return
    state["ben_reuse_count"] = int(state.get("ben_reuse_count", 0) or 0) + 1
    state["ben_last_use_ts"] = _now()
    _save_state(state, cwd, session_id)


def invalidate(reason: str = "", *, cwd: str = "", session_id: str = "") -> None:
    """Drop the cached agentId — next call will spawn fresh.

    Use when:
    * SendMessage failed (stale id)
    * Domain shifted dramatically (orchestrator decision)
    * After handoff memory was written
    """
    state = _load_state(cwd, session_id)
    if state.get("ben_agent_id"):
        state["ben_agent_id"] = None
        state["ben_agent_spawned_ts"] = 0
        state["ben_reuse_count"] = 0
        state["ben_invalidated_reason"] = reason or ""
        state["ben_invalidated_ts"] = _now()
        _save_state(state, cwd, session_id)


def status(*, cwd: str = "", session_id: str = "") -> dict:
    """Read-only snapshot for telemetry / debugging."""
    state = _load_state(cwd, session_id)
    agent_id = state.get("ben_agent_id")
    spawned_ts = state.get("ben_agent_spawned_ts", 0) or 0
    age = (_now() - spawned_ts) if spawned_ts else None
    return {
        "agent_id": agent_id,
        "spawned_ts": spawned_ts,
        "age_seconds": age,
        "reuse_count": int(state.get("ben_reuse_count", 0) or 0),
        "last_use_ts": state.get("ben_last_use_ts", 0) or 0,
        "live": _is_thread_alive(state),
    }


__all__ = [
    "MAX_REUSES",
    "MAX_AGENT_AGE_SECONDS",
    "get_or_spawn",
    "record_spawn",
    "record_reuse",
    "invalidate",
    "status",
]
