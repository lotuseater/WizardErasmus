#!/usr/bin/env python3
"""Repo-owned Claude PreCompact hook.

Never blocks compaction. Its job is to persist a compact project/session
summary right before compaction so the next session can cheaply recover the
high-value context without replaying the full long transcript.
"""

from __future__ import annotations

import json
import sys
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
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from claude_session_summary import build_and_save_summary  # noqa: E402
from hook_utils import get_event_cwd, get_event_session_id, runtime_artifact_path  # noqa: E402


def _write_last_run(payload: dict) -> None:
    try:
        path = Path(runtime_artifact_path("claude_precompact_last.json"))
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        temp.replace(path)
    except Exception:
        pass


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        event = {}

    cwd = get_event_cwd(event)
    session_id = get_event_session_id(event)

    try:
        summary = build_and_save_summary(session_id=session_id, cwd=cwd)
        payload = {
            "ok": summary is not None,
            "cwd": cwd,
            "session_id": session_id,
        }
        if summary is not None:
            payload["summary"] = {
                "session_id": summary.get("session_id"),
                "updated_at": summary.get("updated_at"),
                "cache_read_ratio": summary.get("cache_read_ratio"),
                "tool_uses": summary.get("tool_uses"),
            }
            payload["sidecars"] = summary.get("sidecars")
        _write_last_run(payload)
    except Exception as exc:
        _write_last_run({
            "ok": False,
            "cwd": cwd,
            "session_id": session_id,
            "error": str(exc),
        })


if __name__ == "__main__":
    main()
