#!/usr/bin/env python3
"""UserPromptSubmit hook that recommends the slicing planner for large-file refactors."""

from __future__ import annotations

import json
import os
import re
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


TRIGGER_RE = re.compile(
    r"\b(refactor|split|slice|extract|move|modulari[sz]e|large file|big file|planner)\b",
    re.IGNORECASE,
)
FILE_RE = re.compile(r"[\w./\\:-]+\.(?:py|cpp|cc|cxx|h|hpp)\b", re.IGNORECASE)


def _line_count(path: Path) -> int:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return sum(1 for _ in handle)
    except OSError:
        return 0


def _resolve(cwd: str, raw: str) -> Path:
    path = Path(raw.strip("\"'`"))
    if not path.is_absolute() and cwd:
        path = Path(cwd) / path
    return path


def _event_text(event: dict, *keys: str) -> str:
    for key in keys:
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def main() -> int:
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            return 0
        prompt = _event_text(event, "prompt", "userPrompt", "message")
        if not prompt or prompt.startswith("/") or not TRIGGER_RE.search(prompt):
            return 0
        cwd = _event_text(event, "cwd", "workingDirectory", "workspace")
        if not cwd:
            cwd = os.getcwd()
        candidates = []
        for raw in FILE_RE.findall(prompt):
            path = _resolve(cwd, raw)
            lines = _line_count(path)
            if lines >= 1500:
                rel = raw.replace("\\", "/")
                candidates.append((rel, lines))
        if not candidates:
            lowered = prompt.lower()
            if not any(term in lowered for term in ("large file", "big file", "3000", "5000", "10000")):
                return 0
        file_hint = "\n".join(f"- `{path}` ({lines} lines)" for path, lines in candidates[:6])
        if not file_hint:
            file_hint = "- no explicit large source path found; run `rg --files` and choose the target before slicing"
        context = (
            "<large-file-slicing>\n"
            "Use the `large-file-slicing` skill before this refactor. In reasonable cases, run:\n"
            "`python tools/slicing_planner.py <large .py/.cpp file> --markdown-out docs/_generated_<name>_slicing.md`\n"
            "Then extract a ranked cohesive family or promote C++ helpers atomically before slicing.\n"
            f"Candidate paths:\n{file_hint}\n"
            "</large-file-slicing>"
        )
        # Dedup: same candidate files → same context block. When the
        # user repeatedly works on the same large file, the hook fires
        # the same content each turn; suppressing repeats saves
        # cache_read across the rest of the refactor session.
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent / "hooks"))
            from hook_output_dedup import should_emit  # type: ignore
            if not should_emit("large_file_slicing_hint", context):
                return 0
        except Exception:
            pass
        print(json.dumps({"additionalContext": context}))
        return 0
    except Exception:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
