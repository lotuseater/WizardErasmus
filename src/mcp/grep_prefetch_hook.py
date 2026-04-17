#!/usr/bin/env python3
"""PostToolUse hook — Grep→Read prefetch.

Transcript analysis found Grep→Read as the #3 chain pair (451 occurrences).
When Claude runs Grep with output_mode=files_with_matches and sees ≤ 5 files,
the next step is almost always Read on one or two of them.

This hook pre-reads up to the top 3 matching files (bounded to ~200 lines
each) and attaches them as additionalContext. Claude can still call Read for
the full file if needed; this covers the common "tell me about the top match"
follow-up without the round trip.

Safety:
  - Only activates when the primary Grep succeeded AND output_mode is
    "files_with_matches" (the mode that triggers the prefetch pattern).
  - Never reads more than 3 files or 200 lines per file.
  - Skips binary-looking paths and files over 200 KB.

Fail-open: any exception exits 0 with no output.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


MAX_FILES = 3
MAX_LINES_PER_FILE = 200
MAX_BYTES_PER_FILE = 200_000
BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".pdf", ".zip", ".gz",
    ".tar", ".rar", ".7z", ".exe", ".dll", ".so", ".dylib", ".o", ".obj",
    ".pyc", ".class", ".jar", ".war", ".bin", ".db", ".sqlite", ".mp3",
    ".mp4", ".avi", ".mov", ".wav",
}


def _parse_match_paths(tool_output: str, cwd: str | None) -> list[str]:
    """Extract file paths from Grep output. output_mode=files_with_matches
    emits one path per line; just be robust to absolute vs relative."""
    if not tool_output:
        return []
    paths: list[str] = []
    seen: set[str] = set()
    for raw in tool_output.splitlines():
        line = raw.strip()
        if not line or line.startswith("Found "):
            continue
        # Some variants prefix with ./
        if line.startswith("./"):
            line = line[2:]
        # Absolute path (Unix or Windows drive letter)
        if os.path.isabs(line):
            p = line
        else:
            p = os.path.join(cwd or os.getcwd(), line)
        if p in seen:
            continue
        seen.add(p)
        if os.path.isfile(p):
            paths.append(p)
        if len(paths) >= MAX_FILES * 2:
            break
    return paths


def _normalize_tool_output(tool_response) -> str:
    if tool_response is None:
        return ""
    if isinstance(tool_response, str):
        return tool_response
    if isinstance(tool_response, dict):
        for key in ("stdout", "output", "content", "text"):
            v = tool_response.get(key)
            if isinstance(v, str) and v:
                return v
        try:
            return json.dumps(tool_response)[:16000]
        except Exception:
            return ""
    return str(tool_response)[:16000]


def _read_snippet(path: str, pattern: str | None) -> str | None:
    try:
        if os.path.getsize(path) > MAX_BYTES_PER_FILE:
            return None
    except Exception:
        return None
    ext = os.path.splitext(path)[1].lower()
    if ext in BINARY_EXT:
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except Exception:
        return None
    if not lines:
        return None
    # If we know the pattern, center the snippet on first match (with context).
    if pattern:
        try:
            rx = re.compile(pattern)
        except re.error:
            rx = None
        if rx is not None:
            for i, ln in enumerate(lines):
                if rx.search(ln):
                    start = max(0, i - 10)
                    end = min(len(lines), i + MAX_LINES_PER_FILE - 10)
                    excerpt = "".join(lines[start:end])
                    return f"[lines {start+1}-{end}]\n{excerpt}"
    # Fallback: head of file
    head = "".join(lines[:MAX_LINES_PER_FILE])
    if len(lines) > MAX_LINES_PER_FILE:
        head += f"\n[... {len(lines) - MAX_LINES_PER_FILE} more lines ...]"
    return head


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    if event.get("tool_name") != "Grep":
        sys.exit(0)

    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        sys.exit(0)

    mode = str(tool_input.get("output_mode") or "files_with_matches").lower()
    if mode != "files_with_matches":
        # content mode already gives Claude the snippet — no need to prefetch.
        sys.exit(0)

    pattern = tool_input.get("pattern") or ""
    tool_response = event.get("tool_response") or event.get("tool_output")
    tool_output = _normalize_tool_output(tool_response)
    if not tool_output.strip():
        sys.exit(0)

    cwd = tool_input.get("path") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    if cwd and not os.path.isdir(cwd):
        # path may point to a file; use its parent
        cwd = os.path.dirname(cwd) if os.path.isfile(cwd) else os.getcwd()

    paths = _parse_match_paths(tool_output, cwd)
    if not paths or len(paths) > 5:
        # zero files = nothing to prefetch; >5 files = user has too many options,
        # prefetch would waste tokens guessing wrong.
        sys.exit(0)

    blocks: list[str] = []
    for path in paths[:MAX_FILES]:
        snippet = _read_snippet(path, pattern if isinstance(pattern, str) else None)
        if not snippet:
            continue
        rel = path
        try:
            rel = os.path.relpath(path, cwd) if cwd else path
        except Exception:
            pass
        blocks.append(f"<grep-prefetch file=\"{rel}\">\n{snippet}\n</grep-prefetch>")

    if not blocks:
        sys.exit(0)

    header = (
        f"Auto-prefetched {len(blocks)} of {len(paths)} matching file(s) "
        f"(local, no round trip). If you need the full content, call Read; "
        f"otherwise use the excerpts below."
    )
    context = header + "\n\n" + "\n\n".join(blocks)
    try:
        print(json.dumps({"additionalContext": context}))
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
