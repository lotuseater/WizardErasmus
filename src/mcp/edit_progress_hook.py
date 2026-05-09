#!/usr/bin/env python3
"""PreToolUse hook — non-progress edit-loop blocker.

SWE-bench empirical study (arXiv 2509.13941) attributes 49-52% of agent
failures to non-progressive iteration: the same file is edited 3+ times in
quick succession with diffs under five lines each, and the underlying test
never passes. Wizard already has `detect_impasse` + SOAR impasse-learning,
but they only fire when the model calls them. This hook is the structural
companion: after N small edits to the same file within a short window, it
returns `permissionDecision=ask` pointing the model at `detect_impasse`.

Design:
  - Track every Edit/MultiEdit/Write event in a tiny rolling SQLite table.
  - Key by (session_id, normalized_path).
  - Event rows carry a `diff_lines` estimate: max(old_lines, new_lines) for
    Edit, 1 for Write (no diff available), sum for MultiEdit.
  - On each new Edit, count rows in the last EDIT_WINDOW_S seconds for this
    file that are *small* (diff_lines < SMALL_DIFF_LIMIT). If ≥ EDIT_THRESHOLD,
    emit `ask` with a structured reason. Otherwise allow.
  - A *large* diff resets the small-edit chain by writing a sentinel row the
    counting query excludes.
  - Fail-open: any exception → silent allow.

The rolling table lives in the same sqlite file as `tool_cache` but under a
distinct schema so cache invalidation never touches it.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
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

_HERE = Path(__file__).resolve().parent
_HOOKS_DIR = _HERE / "hooks"
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    import tool_cache  # type: ignore
except Exception:
    tool_cache = None

# Tunables — exposed so tests can monkey-patch via env vars.
EDIT_WINDOW_S = int(os.environ.get("WIZARD_EDIT_WINDOW_S", "1200"))  # 20 min
EDIT_THRESHOLD = int(os.environ.get("WIZARD_EDIT_THRESHOLD", "3"))
SMALL_DIFF_LIMIT = int(os.environ.get("WIZARD_EDIT_SMALL_DIFF", "5"))
EVENT_TTL_S = 7 * 86400  # purge events older than a week

_WATCHED_TOOLS = frozenset({"Edit", "MultiEdit", "Write"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS edit_progress_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    path TEXT NOT NULL,
    diff_lines INTEGER NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS edit_progress_session_path
    ON edit_progress_events(session, path, ts);
CREATE INDEX IF NOT EXISTS edit_progress_ts ON edit_progress_events(ts);
"""


def _session_id() -> str:
    for key in ("CLAUDE_SESSION_ID", "CODEX_SESSION_ID", "WIZARD_AGENT_SESSION"):
        v = os.environ.get(key)
        if v:
            return v[:64]
    cwd = os.environ.get("CLAUDE_PROJECT_DIR") or os.environ.get("CODEX_PROJECT_DIR") or os.getcwd()
    return "proj:" + hashlib.sha1(cwd.encode("utf-8", "replace")).hexdigest()[:12]


def _norm_path(p: str) -> str:
    if not p:
        return ""
    try:
        n = os.path.normpath(p).replace("\\", "/")
    except Exception:
        n = p
    if sys.platform == "win32":
        n = n.casefold()
    return n


def _conn() -> sqlite3.Connection:
    """Share the tool_cache DB so we piggyback on its WAL+indexes."""
    if tool_cache is None:
        raise RuntimeError("tool_cache unavailable")
    tool_cache.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(tool_cache.DB_PATH), check_same_thread=False,
                        isolation_level=None, timeout=5.0)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.executescript(_SCHEMA)
    return c


def _diff_lines(tool_name: str, tool_input: dict) -> int:
    if tool_name == "Edit":
        old_s = tool_input.get("old_string") or ""
        new_s = tool_input.get("new_string") or ""
        old_n = len(old_s.splitlines()) if old_s else 0
        new_n = len(new_s.splitlines()) if new_s else 0
        return max(old_n, new_n, 1)
    if tool_name == "MultiEdit":
        edits = tool_input.get("edits") or []
        total = 0
        for e in edits if isinstance(edits, list) else []:
            if not isinstance(e, dict):
                continue
            old_s = e.get("old_string") or ""
            new_s = e.get("new_string") or ""
            total += max(len(old_s.splitlines()), len(new_s.splitlines()), 1)
        return max(total, 1)
    if tool_name == "Write":
        return 1  # No diff available; treat as a single small unit.
    return 0


def _path_for(tool_name: str, tool_input: dict) -> str:
    # All three tools put the target file at `file_path`.
    if isinstance(tool_input, dict):
        return _norm_path(tool_input.get("file_path") or "")
    return ""


def _count_small_edits(conn: sqlite3.Connection, session: str, path: str, now: float) -> int:
    """Count small edits on this file within the rolling window, counting
    only the run ending at `now` (a large diff or a different-file interstitial
    does NOT reset within-file counting — a large diff on SAME file does reset).
    """
    cutoff = now - EDIT_WINDOW_S
    rows = conn.execute(
        "SELECT diff_lines, ts FROM edit_progress_events "
        "WHERE session = ? AND path = ? AND ts >= ? "
        "ORDER BY ts DESC",
        (session, path, cutoff),
    ).fetchall()
    small = 0
    for diff_lines, _ts in rows:
        if diff_lines >= SMALL_DIFF_LIMIT:
            # A large diff on the same file resets the chain.
            break
        small += 1
    return small


def _emit_allow() -> None:
    # Silent allow — matches pretool_cache_hook's behavior.
    return


def _emit_ask(reason: str) -> None:
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }
    print(json.dumps(payload))


def _purge_old(conn: sqlite3.Connection, now: float) -> None:
    try:
        conn.execute(
            "DELETE FROM edit_progress_events WHERE ts < ?",
            (now - EVENT_TTL_S,),
        )
    except Exception:
        pass


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        _emit_allow()
        return

    tool_name = event.get("tool_name") or event.get("toolName") or ""
    if tool_name not in _WATCHED_TOOLS:
        _emit_allow()
        return

    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = event.get("toolInput") if isinstance(event.get("toolInput"), dict) else {}

    path = _path_for(tool_name, tool_input)
    if not path:
        _emit_allow()
        return

    if tool_cache is None:
        _emit_allow()
        return

    try:
        conn = _conn()
    except Exception:
        _emit_allow()
        return

    now = time.time()
    session = _session_id()
    diff_lines = _diff_lines(tool_name, tool_input)

    try:
        prior_small = _count_small_edits(conn, session, path, now)
        is_small = diff_lines < SMALL_DIFF_LIMIT

        # Record this event AFTER computing prior count, so this event is not
        # double-counted in the trigger check below.
        conn.execute(
            "INSERT INTO edit_progress_events(session, path, diff_lines, ts) "
            "VALUES(?, ?, ?, ?)",
            (session, path, int(diff_lines), now),
        )
        _purge_old(conn, now)

        # Trigger if this event would make the small-edit count meet the
        # threshold. The check is (prior_small + 1) >= EDIT_THRESHOLD so the
        # 3rd small edit in a row is the one that trips.
        if is_small and (prior_small + 1) >= EDIT_THRESHOLD:
            reason = (
                f"Non-progress detected: {prior_small + 1} small edits "
                f"(<{SMALL_DIFF_LIMIT} lines each) to {Path(path).name} in the "
                f"last {EDIT_WINDOW_S // 60} min. SWE-bench data attributes "
                f"~50% of agent failures to this pattern. Before the next "
                f"edit, call mcp__wizard__detect_impasse(original_goal=..., "
                f"stuck_on=..., attempts={prior_small + 1}) so the problem is "
                f"decomposed into a subgoal instead of iterated on. If this "
                f"edit is part of a legitimate refactor, approve and proceed."
            )
            _emit_ask(reason)
            return

        _emit_allow()
    except Exception:
        _emit_allow()


if __name__ == "__main__":
    main()
