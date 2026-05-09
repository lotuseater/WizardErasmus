#!/usr/bin/env python3
"""PostToolUse trace-logging hook — LIVE in project settings.local.json.

STATUS (2026-04-17): Registered in `.claude/settings.local.json` (project-scoped
PostToolUse with empty matcher — fires on every tool call in Wizard_Erasmus).
Writes to `tool_usage_log` in wizard_state.db with `context_type='trace'`.

Note: This duplicates session_tracker_hook's 7-MCP-tool write, but trace_logger
captures ALL tool invocations with richer metadata (estimated_tokens, args_hash,
sequence_num, args_summary, result_summary). Session_tracker only logs 7
specific MCP tools. The ALTER TABLE migration to add these columns runs on
first invocation and is idempotent.

Writes structured trace records into wizard_state.db's tool_usage_log table
with estimated_tokens, args_hash, and sequence_num columns (added via
ALTER TABLE migration on first run). Falls back to JSONL append if the
database is unavailable.

Fail-open: any exception is swallowed and the hook exits silently.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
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

_DB_PATH = os.environ.get("WIZARD_DB") or str(
    Path(__file__).resolve().parents[3] / "wizard_state.db"
)
_JSONL_FALLBACK_DIR = Path(__file__).resolve().parents[3] / "data" / "tool_traces"
_SIDECAR_DIR = Path(tempfile.gettempdir()) / "wizard_trace_seq"
_LOG_ENABLED = os.environ.get("WIZARD_TRACE_LOG", "1") != "0"


def _log(msg: str) -> None:
    if not _LOG_ENABLED:
        return
    try:
        sys.stderr.write(msg.rstrip("\n") + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _args_hash(tool_input: dict) -> str:
    raw = json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _args_summary(tool_name: str, tool_input: dict) -> str:
    if tool_name == "Read":
        return str(tool_input.get("file_path") or "?")
    if tool_name == "Grep":
        pat = str(tool_input.get("pattern") or "?")
        path = str(tool_input.get("path") or "")
        return f"{pat!r}" + (f" in {path}" if path else "")
    if tool_name == "Glob":
        return str(tool_input.get("pattern") or "?")
    if tool_name == "Bash":
        return (str(tool_input.get("command") or ""))[:120]
    if tool_name == "Edit":
        return str(tool_input.get("file_path") or "?")
    if tool_name == "Write":
        return str(tool_input.get("file_path") or "?")
    if tool_name.startswith("mcp__"):
        parts = tool_name.split("__")
        return parts[-1] if len(parts) >= 3 else tool_name
    return tool_name[:60]


def _result_success(event: dict) -> bool:
    r = event.get("tool_response")
    if isinstance(r, dict):
        if r.get("is_error") is True:
            return False
        if r.get("error"):
            return False
    return True


def _result_summary(event: dict) -> str:
    r = event.get("tool_response")
    if isinstance(r, str):
        return r[:200]
    if isinstance(r, dict):
        for key in ("content", "output", "text", "stdout"):
            val = r.get(key)
            if isinstance(val, str):
                return val[:200]
            if isinstance(val, list):
                parts = []
                for item in val:
                    if isinstance(item, dict):
                        t = item.get("text") or item.get("content")
                        if isinstance(t, str):
                            parts.append(t)
                    elif isinstance(item, str):
                        parts.append(item)
                return "\n".join(parts)[:200]
        err = r.get("error") or r.get("is_error")
        if err:
            return f"error: {err}"[:200]
    return ""


def _estimate_token_cost(tool_name: str, tool_input: dict, event: dict) -> int:
    input_chars = len(json.dumps(tool_input, ensure_ascii=False))
    output_chars = 0
    r = event.get("tool_response")
    if isinstance(r, str):
        output_chars = len(r)
    elif isinstance(r, dict):
        try:
            output_chars = len(json.dumps(r, ensure_ascii=False))
        except Exception:
            pass
    return int((input_chars + output_chars) * 1.3)


def _load_sequence_state(session_id: str) -> dict:
    sidecar = _SIDECAR_DIR / f".seq_{session_id}.json"
    try:
        if sidecar.exists():
            return json.loads(sidecar.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"position": 0, "preceding_tool": ""}


def _save_sequence_state(session_id: str, state: dict) -> None:
    try:
        _SIDECAR_DIR.mkdir(parents=True, exist_ok=True)
        sidecar = _SIDECAR_DIR / f".seq_{session_id}.json"
        sidecar.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


_MIGRATION_COLUMNS = [
    ("estimated_tokens", "INTEGER"),
    ("args_hash", "TEXT"),
    ("sequence_num", "INTEGER"),
    ("session_id", "TEXT"),
    ("args_summary", "TEXT"),
    ("result_summary", "TEXT"),
]


def _get_db() -> sqlite3.Connection | None:
    if not os.path.isfile(_DB_PATH):
        return None
    try:
        conn = sqlite3.connect(_DB_PATH, timeout=5, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tool_usage_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tool_name TEXT NOT NULL,
                context_type TEXT DEFAULT 'general',
                success INTEGER DEFAULT 1,
                prev_tool TEXT,
                timestamp INTEGER NOT NULL
            )
        """)
        for col_name, col_type in _MIGRATION_COLUMNS:
            try:
                conn.execute(
                    f"ALTER TABLE tool_usage_log ADD COLUMN {col_name} {col_type}"
                )
            except sqlite3.OperationalError:
                pass
        return conn
    except Exception:
        return None


def _write_to_db(conn: sqlite3.Connection, record: dict) -> bool:
    try:
        conn.execute(
            "INSERT INTO tool_usage_log "
            "(tool_name, context_type, success, prev_tool, timestamp, "
            " estimated_tokens, args_hash, sequence_num, session_id, "
            " args_summary, result_summary) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record["tool_name"],
                "trace",
                1 if record["result_success"] else 0,
                record["preceding_tool"] or None,
                int(time.time() * 1000),
                record["token_cost_estimate"],
                record["args_hash"],
                record["sequence_position"],
                record["session_id"],
                record.get("args_summary", "")[:500],
                record.get("result_summary", "")[:500],
            ),
        )
        return True
    except Exception:
        return False


def _write_to_jsonl(record: dict) -> None:
    try:
        _JSONL_FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        trace_file = _JSONL_FALLBACK_DIR / f"{now.strftime('%Y-%m-%d')}.jsonl"
        with open(trace_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        return

    try:
        tool_name = event.get("tool_name", "")
        tool_input = event.get("tool_input", {}) or {}
        session_id = (
            event.get("session_id")
            or os.environ.get("CLAUDE_SESSION_ID")
            or "unknown"
        )

        seq = _load_sequence_state(session_id)
        position = seq["position"] + 1
        preceding = seq["preceding_tool"]

        now = datetime.now(timezone.utc)
        record = {
            "session_id": session_id,
            "timestamp": now.isoformat(),
            "tool_name": tool_name,
            "args_hash": _args_hash(tool_input),
            "args_summary": _args_summary(tool_name, tool_input),
            "result_success": _result_success(event),
            "result_summary": _result_summary(event),
            "token_cost_estimate": _estimate_token_cost(tool_name, tool_input, event),
            "sequence_position": position,
            "preceding_tool": preceding,
        }

        conn = _get_db()
        if conn is not None:
            try:
                _write_to_db(conn, record)
            finally:
                conn.close()
        else:
            _write_to_jsonl(record)

        _save_sequence_state(session_id, {
            "position": position,
            "preceding_tool": tool_name,
        })

        _log(f"[trace] #{position} {tool_name} {_args_summary(tool_name, tool_input)[:60]}")
    except Exception:
        pass


if __name__ == "__main__":
    main()
