#!/usr/bin/env python3
"""PostToolUse hook — credit prefetch hits.

Runs after every Read tool call. If the path was prefetched by
first_moves_hook in this repo within HIT_WINDOW_SECONDS, increment
hit_count in `<repo>/.first_moves.db.path_freq`. This is the feedback
loop for the predictor: paths that the model actually re-reads after
we prefetched them rise in `recent_path_frequencies`, while
prefetched-but-never-touched paths stagnate and lose weight.

Fail-open: any exception exits 0 with no output. Hooks must never
block the tool result from reaching the model.

Gated by WIZARD_FIRST_MOVES != "0" (same kill switch as the prefetch
hook). When that's set, this hook short-circuits silently.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))      # src/mcp
sys.path.insert(0, str(_HERE))              # src/mcp/hooks

try:
    import first_moves_db  # type: ignore
except ImportError:
    first_moves_db = None


def _enabled() -> bool:
    val = os.environ.get("WIZARD_FIRST_MOVES")
    if val is None:
        return True
    return val.strip() not in ("0", "false", "no", "off", "")


def _project_dir(event: dict) -> str:
    return (
        event.get("cwd")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )


def _read_succeeded(event: dict) -> bool:
    r = event.get("tool_response") or event.get("toolResponse") or {}
    if isinstance(r, dict):
        if r.get("is_error") is True:
            return False
        if r.get("error"):
            return False
    return True


def main() -> None:
    if not _enabled() or first_moves_db is None:
        sys.exit(0)
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    if (event.get("tool_name") or "") != "Read":
        sys.exit(0)
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        sys.exit(0)
    path = tool_input.get("file_path")
    if not path:
        sys.exit(0)
    if not _read_succeeded(event):
        sys.exit(0)

    project = _project_dir(event)
    try:
        if first_moves_db.was_prefetched_recently(project, path):
            first_moves_db.record_hit(project, path)
    except Exception:
        pass
    # Always silent: PostToolUse should not interfere with Read output.
    sys.exit(0)


if __name__ == "__main__":
    main()
