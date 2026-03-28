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
import sys
import time

STATE_FILE = os.path.join(
    os.environ.get("TEMP", "/tmp"), "claude_cognitive_session.json"
)

# How recently must analyze_git_diff have been called (seconds)
MAX_AGE = 1800  # 30 minutes


def load_state() -> dict:
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {}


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

    # Only gate on actual git commit commands (not strings containing "git commit")
    # Skip if "git commit" appears only inside quotes (echo, python, etc.)
    is_commit = False
    for pattern in ["git commit", "git -c commit", "git push"]:
        if pattern not in cmd_lower:
            continue
        # Check it's the primary command, not inside a string/echo/python
        # Split on pipes and check each segment
        for segment in cmd_lower.split("|"):
            seg = segment.strip()
            # Skip segments that are clearly wrappers (echo, python, printf)
            if seg.startswith(("echo ", "python", "printf", "cat ")):
                continue
            if pattern in seg:
                is_commit = True
                break
        if is_commit:
            break

    if not is_commit:
        sys.exit(0)

    # Check if analyze_git_diff was called recently
    state = load_state()
    last_review = state.get("analyze_git_diff", 0)
    now = time.time()
    age = now - last_review

    if last_review > 0 and age < MAX_AGE:
        # Review was done recently — allow
        sys.exit(0)

    # Also allow if this is an amend/fixup (user already reviewed the original)
    if "--amend" in cmd_lower or "--fixup" in cmd_lower:
        sys.exit(0)

    # Block the commit
    reason = (
        "BLOCKED: Call analyze_git_diff before committing. "
        "No security/quality review found in this session. "
        "Use: mcp__wizard__analyze_git_diff(project_path=<cwd>)"
    )
    output = {"decision": "block", "reason": reason}
    print(json.dumps(output))
    sys.exit(0)


if __name__ == "__main__":
    main()
