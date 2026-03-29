#!/usr/bin/env python3
"""
Commit Guard Hook — PreToolUse
================================
BLOCKS git commit if analyze_git_diff was not called in the current session.

This converts the advisory "security-scan.local.md" rule into hard enforcement.
Claude CANNOT commit without reviewing the diff first.

The hook tracks session state via a temp file. The session_tracker_hook.py
(PostToolUse) records when prerequisite tools are called.

Install: Add to ~/.claude/settings.json under hooks.PreToolUse
Matcher: "Bash"
"""

import json
import os
import re
import sys
import time

# How recently must analyze_git_diff have been called (seconds)
MAX_AGE = 1800  # 30 minutes


WRAPPER_PREFIXES = ("echo ", "python", "py ", "printf", "cat ", "type ")


def _command_segments(command: str) -> list[str]:
    return [seg.strip() for seg in re.split(r"\|\||&&|[|;]", command.lower()) if seg.strip()]


def _is_commit_command(command: str) -> bool:
    """Match real git commit/push invocations, not echoed strings."""
    for segment in _command_segments(command):
        if segment.startswith(WRAPPER_PREFIXES):
            continue
        if segment.startswith(("git commit", "git -c commit", "git push")):
            return True
    return False


def _has_recent_review(state: dict, now: float) -> bool:
    last_review = max(state.get("analyze_git_diff", 0), state.get("git_review", 0))
    return last_review > 0 and (now - last_review) < MAX_AGE


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})

    # Only intercept Bash calls
    if tool_name != "Bash":
        sys.exit(0)

    command = ""
    if isinstance(tool_input, dict):
        command = tool_input.get("command", "")
    elif isinstance(tool_input, str):
        command = tool_input

    cmd_lower = command.lower().strip()
    if not _is_commit_command(command):
        sys.exit(0)

    WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
    if WIZARD_DIR not in sys.path:
        sys.path.insert(0, WIZARD_DIR)
    from hook_utils import get_event_cwd, get_event_session_id, load_session_state

    cwd = get_event_cwd(event)
    session_id = get_event_session_id(event)
    state = load_session_state(cwd, session_id)
    now = time.time()

    if _has_recent_review(state, now):
        sys.exit(0)

    # Also allow if this is an amend/fixup (user already reviewed the original)
    if "--amend" in cmd_lower or "--fixup" in cmd_lower:
        sys.exit(0)

    # Block the commit
    reason = (
        "BLOCKED: Review changes before committing or pushing. "
        "No recent analyze_git_diff call or manual git review was found in this session. "
        "Use mcp__wizard__analyze_git_diff(project_path=<cwd>) or run git diff/status/show."
    )
    output = {"decision": "block", "reason": reason}
    print(json.dumps(output))
    sys.exit(0)


if __name__ == "__main__":
    main()
