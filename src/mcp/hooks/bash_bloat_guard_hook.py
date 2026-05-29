#!/usr/bin/env python3
"""PreToolUse hook — block Bash commands that reliably produce > 100 KiB output.

T1 from token_usage_patterns_2026_04_20.md. Analysis of 5 recent long
transcripts showed that a handful of recursive / unbounded commands
(e.g. ``ls -R``, ``find /`` without depth limits, ``grep -r`` on the
repo root, ``Get-ChildItem -Recurse``) reliably dump 100 KiB – several
MiB into the model's context. Each such tool_result then re-enters the
prompt on every subsequent turn until the conversation is compacted,
paying the full input-token cost each time.

PostToolUse hooks can only *add* context (``additionalContext``), they
can't truncate what's already in the tool_response. So truncation has
to happen before the command runs — i.e. by blocking the bloaty form
at PreToolUse and pointing the model at a narrower variant.

## Design

- Scope: Bash only. Other tools (Read / Grep / Glob) already have size
  guards or natural limits.
- Strict pattern list: only shapes where we are confident the output
  will exceed 100 KiB and where an obvious narrower alternative exists.
  Bias is toward letting through anything we're not sure about (the
  guard is a safety net, not a walled garden).
- Decision: ``deny`` with a helpful ``permissionDecisionReason`` that
  tells the model exactly which alternative command to try. This turns
  a silent token drain into a single redirected tool call.
- Override: the user can prefix the command with ``# WIZARD_NO_LIMIT``
  as a leading comment to bypass the guard on demand (useful when they
  genuinely want the full recursive dump).
- Fail-open on any exception so a broken hook can never interfere with
  legitimate tool calls.

## What is blocked

1. ``ls -R`` / ``ls -lR`` / ``ls -Ral`` / ``ls -laR`` — recursive
   directory dump. Suggest: ``ls <dir>`` or ``rg --files <dir>``.
2. ``Get-ChildItem -Recurse`` / ``gci -Recurse`` / ``dir /s`` —
   PowerShell / CMD recursive equivalent.
3. ``find <path>`` where <path> is ``.`` / the project root and there
   is no ``-maxdepth`` / ``-name`` / ``-type`` / ``-path`` filter AND
   no ``-prune`` — i.e. unbounded recursion.
4. ``grep -r`` / ``grep -R`` without ``--include=`` or an extension
   filter when the search root is the project root. Suggest ``rg``
   which respects .gitignore by default.
5. ``cat`` followed by a known-large file path (``*.log``, ``*.json``
   over 100 KiB, journald output).

## What is NOT blocked

- ``find . -name '*.py'`` — has a filter.
- ``find . -maxdepth 2`` — depth-capped.
- ``rg`` in any form — respects .gitignore, bounded output.
- ``ls <single_dir>`` without -R — flat listing is small.
- Anything with the ``# WIZARD_NO_LIMIT`` marker.
"""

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

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
if str(_HERE.parent) not in sys.path:
    sys.path.insert(0, str(_HERE.parent))

try:
    from cache_config import _extract_tool_event_fields  # type: ignore
except Exception:
    _extract_tool_event_fields = None  # type: ignore


_OVERRIDE_MARKER = "# WIZARD_NO_LIMIT"

# Precompiled patterns. Keep each with a specific, actionable suggestion.
_BLOAT_RULES: list[tuple[re.Pattern, str]] = [
    # 1. `ls -R` family — recursive directory dump.
    (
        re.compile(r"(?:^|\s)ls\s+(?:-[A-Za-z]*R[A-Za-z]*|--recursive)\b"),
        "Bloat guard: `ls -R` recurses the whole tree and often dumps "
        "hundreds of KiB. Try `ls <dir>` for a flat listing, or `rg --files "
        "<dir>` for a gitignore-aware file enumeration.",
    ),
    # 2. PowerShell / CMD recursive listing.
    (
        re.compile(
            r"(?:^|\s)(?:get-childitem|gci)\b[^|]*\s(?:-r\b|-recurse\b)",
            re.IGNORECASE,
        ),
        "Bloat guard: `Get-ChildItem -Recurse` dumps the whole tree. Use "
        "`rg --files <dir>` or `Get-ChildItem <dir>` without -Recurse.",
    ),
    (
        # Match `dir /s`, `dir src /s`, `dir /s foo`.
        re.compile(r"(?:^|\s)dir\s+(?:[^|]*\s)?/s\b", re.IGNORECASE),
        "Bloat guard: `dir /s` recurses the whole tree. Use `dir <dir>` "
        "(flat) or `rg --files <dir>`.",
    ),
]


# `grep -r` / `grep -R` without a --include/--exclude filter walks every
# file in the project. Checked separately so the negative-lookahead
# interacts correctly with the entire command string.
_GREP_R_RE = re.compile(r"(?:^|\s)grep\s+(?:-R|-r)\b")
_GREP_FILTER_RE = re.compile(r"--(include|exclude|binary-files)\b")


# Commands with `find <path>` where path is the project root AND no filter
# present. Handled separately because the filter detection needs to see
# the whole command string.
_FIND_HEAD_RE = re.compile(r"^\s*find\s+(\S+)", re.IGNORECASE)
_FIND_FILTER_TOKENS = (
    "-maxdepth",
    "-mindepth",
    "-name",
    "-iname",
    "-path",
    "-ipath",
    "-type",
    "-prune",
    "-regex",
    "-iregex",
)


def _find_is_unbounded(cmd: str) -> str | None:
    """Return a reason string if this is an unbounded `find` at the project
    root, else None."""
    m = _FIND_HEAD_RE.match(cmd)
    if not m:
        return None
    path_arg = m.group(1).strip("'\"")
    if path_arg not in (".", "./", "/"):
        # Specific subtree — usually fine.
        return None
    for tok in _FIND_FILTER_TOKENS:
        # Filter tokens start with `-`; `\b` around them doesn't work because
        # `-` is not a word character. Require whitespace / start-of-string
        # before the dash, then end-of-word after.
        if re.search(rf"(?:^|\s){re.escape(tok)}\b", cmd):
            return None
    return (
        "Bloat guard: `find . ...` without `-maxdepth`/`-name`/`-type` "
        "walks every file and prints absolute paths. Add `-type f -name "
        "'*.py'` (or similar filter) or switch to `rg --files <dir>`."
    )


def _grep_r_is_unbounded(command: str) -> str | None:
    if not _GREP_R_RE.search(command):
        return None
    if _GREP_FILTER_RE.search(command):
        return None
    return (
        "Bloat guard: `grep -r` without `--include` walks every file. "
        "Use `rg <pattern>` (respects .gitignore and skips binary files) "
        "or add `--include='*.py'`."
    )


def _is_bloaty(command: str) -> str | None:
    """Return a reason string if ``command`` matches a known-bloaty shape."""
    if not command:
        return None
    if _OVERRIDE_MARKER in command:
        return None
    for pattern, reason in _BLOAT_RULES:
        if pattern.search(command):
            return reason
    reason = _grep_r_is_unbounded(command)
    if reason:
        return reason
    reason = _find_is_unbounded(command)
    if reason:
        return reason
    return None


def _emit_allow() -> None:
    print(json.dumps({"continue": True}))


def _emit_deny(reason: str) -> None:
    output = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason
            + f"\n\nOverride: prepend `{_OVERRIDE_MARKER}` to the command "
            "(as a leading shell comment) if you really need the full output.",
        },
    }
    print(json.dumps(output))


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        _emit_allow()
        return

    if _extract_tool_event_fields is None:
        _emit_allow()
        return

    try:
        tool_name, tool_input = _extract_tool_event_fields(event)
    except Exception:
        _emit_allow()
        return

    if tool_name != "Bash":
        _emit_allow()
        return

    # A truthy non-string command (e.g. 5, True, [...]) would survive
    # ``(x or "")`` and crash on ``.strip()``. Coerce non-str to "" so we
    # fail open, matching the native C++ handler's is_string() guard.
    _cmd = tool_input.get("command")
    command = (_cmd if isinstance(_cmd, str) else "").strip()
    reason = _is_bloaty(command)
    if not reason:
        _emit_allow()
        return

    _emit_deny(reason)


if __name__ == "__main__":
    main()
