#!/usr/bin/env python3
"""PreToolUse:Bash hook — suggest a deterministic commit message.

Fires only when:
1. The command is `git commit -m "..."` or `git commit -m '...'`
2. The message is empty, whitespace, or a trivial placeholder
   (``wip``, ``tmp``, ``.``, ``x``, ``test``, ``update``)
3. ``WIZARD_TOKEN_G_COMMIT_SCRIPT=1`` is set

When all three hold, runs ``scripts/generate_commit_msg.py`` and emits a
``decision: block`` envelope with the suggested message in the reason —
Claude reads the block reason and re-issues the command with the better
message. If the script returns ``LOW_CONFIDENCE``, the hook stays silent
so Claude can write the commit message itself (this is the safety
fallback).

Default-off — exits silently when the env flag is not ``1``.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path


PLACEHOLDER_MESSAGES = {"", " ", ".", "x", "wip", "tmp", "test", "update", "fix", "todo"}
COMMIT_FLAG_RE = re.compile(r"-m(?:\s+|=)(['\"]?)([^'\"]*)\1", re.IGNORECASE)


def _flag_enabled() -> bool:
    return (os.environ.get("WIZARD_TOKEN_G_COMMIT_SCRIPT") or "").strip() == "1"


def _extract_commit_message(command: str) -> tuple[bool, str]:
    """Return (is_git_commit_dash_m, message_value) — empty msg when unset."""
    cmd_lower = command.lower()
    if "git commit" not in cmd_lower or "-m" not in cmd_lower:
        return False, ""
    m = COMMIT_FLAG_RE.search(command)
    if not m:
        return True, ""
    return True, m.group(2).strip()


def _run_generator(repo_root: Path) -> tuple[str, str]:
    """Return (suggested_message, reason). Empty msg => LOW_CONFIDENCE."""
    script = Path(__file__).resolve().parents[2] / "scripts" / "generate_commit_msg.py"
    if not script.is_file():
        return "", "generate_commit_msg.py not found"
    try:
        result = subprocess.run(
            ["py", "-3.14", str(script), "--cwd", str(repo_root)],
            capture_output=True, text=True, timeout=8,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        return "", f"generator failed: {exc!r}"
    out = result.stdout.strip()
    if result.returncode == 0 and out and not out.startswith("LOW_CONFIDENCE"):
        return out.splitlines()[0], "ok"
    # LOW_CONFIDENCE or non-zero exit — stay silent so Claude writes the message.
    return "", out.splitlines()[-1] if out else f"rc={result.returncode}"


def main() -> int:
    if not _flag_enabled():
        return 0
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if event.get("tool_name") != "Bash":
        return 0
    tool_input = event.get("tool_input") or {}
    command = ""
    if isinstance(tool_input, dict):
        command = str(tool_input.get("command") or "")
    elif isinstance(tool_input, str):
        command = tool_input
    if not command:
        return 0

    is_commit, msg_value = _extract_commit_message(command)
    if not is_commit:
        return 0
    if msg_value.lower() not in PLACEHOLDER_MESSAGES:
        # Real message — leave it alone.
        return 0

    cwd = os.environ.get("CLAUDE_CODE_CWD") or os.getcwd()
    suggestion, reason = _run_generator(Path(cwd))
    if not suggestion:
        # LOW_CONFIDENCE or generator failure — stay silent, let Claude do it.
        return 0

    # Rewrite via a deny+suggest pattern: block the placeholder commit, give
    # Claude the suggested message in the block reason. Claude reads the
    # reason and re-issues the command with the better message.
    payload = {
        "decision": "block",
        "reason": (
            "Placeholder commit message detected. The deterministic Wizard "
            "commit-message generator suggests:\n\n"
            f"    git commit -m \"{suggestion}\"\n\n"
            "Re-issue the command with this message (or a more specific one). "
            f"[generator reason: {reason}]"
        ),
    }
    sys.stdout.write(json.dumps(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
