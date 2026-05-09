#!/usr/bin/env python3
"""
Flaky-Dismissal Guard — Stop hook
==================================
BLOCKS Claude from stopping after labelling a failing test as a "known
pre-existing flake" (or equivalent) without having actually attempted
a fix in the current session.

Rationale: Claude often dismisses a red test as "not a regression" and
moves on. The user asked for this to stop — every failing test must be
investigated and fixed, or declared genuinely un-fixable only after a
real attempt.

Decision logic:
  1. Scan the tail of the last assistant message for dismissive phrasing
     tied to a failing test.
  2. If dismissive phrasing is present, check whether the current session
     contains concrete fix activity (Edit/Write on the test file or
     surrounding source, a rebuild attempt, or a re-run of that specific
     test).
  3. If dismissive without any fix activity, emit decision=block with a
     pointed instruction to either (a) actually try to fix it, or
     (b) give concrete evidence the failure is non-deterministic AND
     unrelated.

Install: registered in ~/.claude/settings.json under hooks.Stop with matcher "".
"""

from __future__ import annotations

import json
import os
import re
import sys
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


DISMISSAL_PATTERNS = [
    "known pre-existing flake",
    "known pre existing flake",
    "known flake",
    "pre-existing flake",
    "pre existing flake",
    "preexisting flake",
    "not a regression",
    "flake, not a regression",
    "flaky test, not my",
    "same flake",
    "existing flake",
    "unrelated flake",
    "this is a flake",
    "it's a flake",
    "its a flake",
    "the one failure is",
    "ignore this failure",
    "ignore the failure",
    "ignoring the failure",
    "i've now confirmed",
    "ive now confirmed",
    "confirmed three times",
    "confirmed multiple times",
]

FIX_ACTIVITY_TOOLS = {
    "Edit",
    "MultiEdit",
    "Write",
    "NotebookEdit",
    "mcp__serena__replace_content",
    "mcp__serena__replace_symbol_body",
    "mcp__serena__insert_after_symbol",
    "mcp__serena__insert_before_symbol",
    "mcp__serena__create_text_file",
}

FIX_ACTIVITY_BASH_FRAGMENTS: tuple[str, ...] = ()


def _read_transcript(path: str) -> list[dict]:
    if not path or not os.path.exists(path):
        return []
    entries: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return entries


def _flatten_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return ""


def _last_assistant_text(entries: list[dict]) -> str:
    for entry in reversed(entries):
        msg = entry.get("message") or {}
        if msg.get("role") == "assistant":
            return _flatten_text(msg.get("content"))
    return ""


def _session_fix_activity(entries: list[dict]) -> tuple[bool, set[str]]:
    """Return (had_fix_activity, tools_observed_in_session)."""
    tools_seen: set[str] = set()
    had_fix = False
    for entry in entries:
        msg = entry.get("message") or {}
        if msg.get("role") != "assistant":
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") != "tool_use":
                continue
            name = block.get("name") or ""
            tools_seen.add(name)
            if name in FIX_ACTIVITY_TOOLS:
                had_fix = True
                continue
            if name == "Bash":
                cmd = ((block.get("input") or {}).get("command") or "").lower()
                if any(frag in cmd for frag in FIX_ACTIVITY_BASH_FRAGMENTS):
                    had_fix = True
    return had_fix, tools_seen


def _find_dismissal(text: str) -> str:
    lowered = text.lower()
    for p in DISMISSAL_PATTERNS:
        if p in lowered:
            return p
    return ""


def _mentions_failing_test(text: str) -> bool:
    lowered = text.lower()
    if "failed" in lowered or "failing" in lowered:
        return True
    if re.search(r"\btest_[a-z0-9_]+\b", lowered):
        return True
    if "timeouterror" in lowered or "assertionerror" in lowered:
        return True
    if re.search(r"\bFAIL(ED|URE)?\b", text):
        return True
    return False


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        sys.exit(0)

    transcript_path = payload.get("transcript_path") or ""
    entries = _read_transcript(transcript_path)
    if not entries:
        sys.exit(0)

    last = _last_assistant_text(entries)
    if not last:
        sys.exit(0)

    dismissal = _find_dismissal(last)
    if not dismissal:
        sys.exit(0)

    if not _mentions_failing_test(last):
        sys.exit(0)

    had_fix, _ = _session_fix_activity(entries)
    if had_fix:
        sys.exit(0)

    reason = (
        "STOP BLOCKED: You dismissed a failing test as a flake "
        f"(matched: \"{dismissal}\") without attempting any fix in this session. "
        "The user has asked you to never do this. Required actions before stopping: "
        "(1) identify the exact test, (2) reproduce it in isolation with verbose output, "
        "(3) read the source code paths involved, (4) implement a real fix OR produce "
        "concrete evidence (stack trace, repeated non-deterministic signal, infra-level cause) "
        "that the failure cannot be resolved by any code change here. "
        "Do NOT stop until one of those has been done."
    )
    print(json.dumps({"decision": "block", "reason": reason}))
    sys.exit(0)


if __name__ == "__main__":
    main()
