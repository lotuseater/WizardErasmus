#!/usr/bin/env python3
"""Stop hook — reflective telemetry on smart-tool neglect.

When the session ends, this hook checks whether the orchestrator did
significant work (>=5 edits and >=50 Bash/Read/Grep calls) WITHOUT calling
any of the discovery tools (first_moves_predict / recall_memories /
prepare_context / cross_project_search / search_symbols / repomix). If
so, it appends one JSONL row to ~/.claude/cache/smart_tool_neglect.log so
the user can grep their adoption rate over time.

After the log accumulates ~10 rows, run a one-shot consolidator (manual,
not part of this hook) to surface a single feedback memory: "you've
ignored smart tools N times — fix it." The Wizard memory system already
has a hook that auto-broadcasts feedback once recorded.

Telemetry only — never blocks Stop. Fail-open on every error path.
"""

from __future__ import annotations

import hashlib
import json
import os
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

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

DISCOVERY_KEYS = [
    "first_moves_predict",
    "recall_memories",
    "cross_project_search",
    "prepare_context",
    "search_symbols",
    "memory_hygiene_report",
    "codex_history_report",
    "mcp__repomix__pack_codebase",
    "mcp__repomix__grep_repomix_output",
]

MIN_EDITS_THRESHOLD = 5
MIN_BASH_GREP_READ_THRESHOLD = 50

LOG_DIR = Path.home() / ".claude" / "cache"
LOG_PATH = LOG_DIR / "smart_tool_neglect.log"


def _hash_prompt(prompt: str) -> str:
    if not prompt:
        return ""
    return hashlib.sha1(prompt.encode("utf-8", errors="ignore")).hexdigest()[:8]


def _count_tool(state: dict, *keys: str) -> int:
    """Return the running count for a particular tool family in state.
    session_tracker_hook stores incremented counters under specific names;
    we tolerate either naming."""
    total = 0
    for k in keys:
        v = state.get(k)
        if isinstance(v, int):
            total += v
    return total


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    cwd = (event.get("cwd")
           or os.environ.get("CLAUDE_PROJECT_DIR")
           or os.getcwd())

    try:
        from hook_utils import load_session_state, get_event_session_id  # type: ignore
        session_id = get_event_session_id(event)
        state = load_session_state(cwd, session_id)
    except Exception:
        return 0
    if not isinstance(state, dict):
        return 0

    edits = int(state.get("edits_count") or 0)
    # Approximations — session_tracker doesn't bucket by tool name, so
    # use the persisted counters where available; otherwise rely on
    # file_reads / file_edits length as proxies.
    file_reads = state.get("file_reads")
    read_count = len(file_reads) if isinstance(file_reads, list) else 0
    bash_count = int(state.get("bash_count") or 0)
    grep_count = int(state.get("grep_count") or 0)

    activity = read_count + bash_count + grep_count
    if edits < MIN_EDITS_THRESHOLD or activity < MIN_BASH_GREP_READ_THRESHOLD:
        return 0

    used_discovery = any(
        isinstance(state.get(k), (int, float)) and state.get(k)
        for k in DISCOVERY_KEYS
    )
    if used_discovery:
        return 0

    # Append a JSONL row.
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        row = {
            "ts": time.time(),
            "session_id": session_id,
            "cwd": cwd,
            "edits": edits,
            "reads": read_count,
            "bash": bash_count,
            "grep": grep_count,
            "discovery_calls": 0,
            "prompt_sha8": _hash_prompt(state.get("last_user_prompt") or ""),
        }
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
