#!/usr/bin/env python3
"""PostToolUse cache-invalidation hook for mutating file operations.

Fires after Edit / Write / MultiEdit / NotebookEdit complete. Purges:

  1. Every cache entry whose file_deps includes the edited path
     (via the cache_deps reverse index — O(log n + k)).
  2. Every Grep / Glob / Bash entry in the edited path's project_dir.
     Those tools reflect broader tree state that the mtime+size check
     cannot see, so on any mutation we drop them and let them
     re-populate on demand.

Fail-open: any exception is swallowed and the hook exits silently —
a broken cache invalidator must never block user work.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
try:
    import tool_cache  # type: ignore
except Exception:
    tool_cache = None


def _target_paths(tool_name: str, tool_input: dict) -> list[str]:
    """Extract filesystem paths this tool mutated.

    Handles the four cache-invalidating tools:
      - Write / Edit / NotebookEdit → single file_path.
      - MultiEdit → file_path plus each entry in edits (Claude Code reuses
        the same file_path across edits, so single path is enough).
    """
    paths: list[str] = []
    fp = tool_input.get("file_path") or tool_input.get("notebook_path")
    if fp:
        paths.append(fp)
    # MultiEdit may list per-edit paths in some variants; tolerate unknown fields.
    for edit in tool_input.get("edits") or []:
        if isinstance(edit, dict):
            p = edit.get("file_path")
            if p and p not in paths:
                paths.append(p)
    return paths


def _project_dir_for(path: str) -> str:
    """Best-effort project-dir attribution.

    Preference order:
      1. Walk up from the edited path looking for .git.
      2. Fall back to $CLAUDE_PROJECT_DIR.
      3. Fall back to cwd.
    """
    try:
        p = Path(path).resolve()
        for ancestor in [p] + list(p.parents):
            if (ancestor / ".git").exists():
                return str(ancestor)
    except Exception:
        pass
    return os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        return
    if tool_cache is None:
        return
    try:
        tool_name = event.get("tool_name", "")
        if tool_name not in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            return
        tool_input = event.get("tool_input", {}) or {}
        paths = _target_paths(tool_name, tool_input)
        if not paths:
            return
        total_direct = 0
        total_project = 0
        projects_done: set[str] = set()
        for p in paths:
            total_direct += tool_cache.invalidate_by_path(p)
            proj = _project_dir_for(p)
            if proj and proj not in projects_done:
                projects_done.add(proj)
                total_project += tool_cache.invalidate_by_project(proj)
        # Nothing to emit — PostToolUse hooks that don't need to inject
        # anything can just exit 0. If you want the model to know, print
        # a short additionalContext via hookSpecificOutput; currently we
        # keep the cache invisible and let hits speak for themselves.
    except Exception:
        pass


if __name__ == "__main__":
    main()
