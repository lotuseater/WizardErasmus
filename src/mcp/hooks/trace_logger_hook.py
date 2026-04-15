#!/usr/bin/env python3
"""PostToolUse trace-logging hook.

Appends a structured JSONL record for every tool invocation, enabling
pattern detection and optimization analysis.

Fail-open: any exception is swallowed and the hook exits silently.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "tool_traces"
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
    sidecar = _DATA_DIR / f".seq_{session_id}.json"
    try:
        if sidecar.exists():
            return json.loads(sidecar.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"position": 0, "preceding_tool": ""}


def _save_sequence_state(session_id: str, state: dict) -> None:
    sidecar = _DATA_DIR / f".seq_{session_id}.json"
    try:
        sidecar.write_text(json.dumps(state), encoding="utf-8")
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

        _DATA_DIR.mkdir(parents=True, exist_ok=True)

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

        trace_file = _DATA_DIR / f"{now.strftime('%Y-%m-%d')}.jsonl"
        with open(trace_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        _save_sequence_state(session_id, {
            "position": position,
            "preceding_tool": tool_name,
        })

        _log(f"[trace] #{position} {tool_name} {_args_summary(tool_name, tool_input)[:60]}")
    except Exception:
        pass


if __name__ == "__main__":
    main()
