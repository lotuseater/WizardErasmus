#!/usr/bin/env python3
"""
Visual Verification Hook for Claude Code
==========================================
PostToolUse hook that automatically captures visual state after:
- Bash commands (build, test, run, deploy)
- DAB interaction tools (click, type_text, send_keys)
- smart_build / smart_test completions

Injects structured visual context so Claude sees what actually happened
on screen, not just command output text.

Based on analysis of 112 missed DAB opportunities across 3 projects:
- 50 after-Bash with no visual check
- 11 GUI interactions with no verification
- 10 error investigations with no visual evidence

Install: Add to ~/.claude/settings.json under hooks.PostToolUse
"""

import json
import os
import sys
import subprocess
import time

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
DAB_SCRIPT = os.path.join(WIZARD_DIR, "..", "automation", "python", "dab.py")

# Keywords that trigger visual verification after Bash
BASH_VERIFY_KEYWORDS = [
    "build", "cmake", "make", "ninja", "compile", "msbuild",
    "test", "pytest", "ctest", "jest", "cargo test",
    "run", "execute", "launch", "start",
    "deploy", "install",
    "_rebuild", "verify",
]

# Keywords that indicate errors (always capture visual state)
ERROR_KEYWORDS = [
    "error", "fail", "exception", "crash", "segfault", "abort",
    "traceback", "undefined", "fatal", "denied", "refused",
]

# Cache last scan per session to enable diffing
_last_scan_text = {}


def run_dab_command(*args, timeout=10):
    """Run a dab.py command and return result."""
    try:
        result = subprocess.run(
            [sys.executable, DAB_SCRIPT, *[str(a) for a in args]],
            capture_output=True, timeout=timeout
        )
        stdout = result.stdout.decode("utf-8", errors="replace").strip()
        if stdout:
            try:
                return json.loads(stdout)
            except json.JSONDecodeError:
                return {"text": stdout}
        return {}
    except Exception:
        return {}


def find_active_terminal_window():
    """Find the VS Code or terminal window that's likely showing the command output."""
    try:
        raw = run_dab_command("list_windows")
        result = raw.get("windows", raw) if isinstance(raw, dict) else raw
        if not isinstance(result, list):
            return None

        # Prefer VS Code windows, then terminals
        for w in result:
            title = w.get("title", "").lower()
            if "visual studio code" in title:
                return w.get("hwnd")

        return None
    except Exception:
        return None


def scan_window(hwnd):
    """OCR scan a window and return structured text."""
    try:
        ocr = run_dab_command("ocr", str(hwnd))
        if isinstance(ocr, dict):
            return ocr.get("text", ""), ocr.get("lines", [])
        return "", []
    except Exception:
        return "", []


def extract_visual_context(ocr_text, ocr_lines, tool_name, tool_output=""):
    """Build compact visual context from OCR results."""
    if not ocr_text:
        return None

    lines = ocr_text.strip().split("\n") if isinstance(ocr_text, str) else []

    # Detect patterns in visual output
    patterns = []
    text_lower = ocr_text.lower()

    if any(kw in text_lower for kw in ERROR_KEYWORDS):
        patterns.append("ERRORS_VISIBLE")
    if "passed" in text_lower or "success" in text_lower:
        patterns.append("SUCCESS_VISIBLE")
    if "warning" in text_lower:
        patterns.append("WARNINGS_VISIBLE")
    if "bypass" in text_lower:
        patterns.append("CLAUDE_RUNNING")
    if ">" in ocr_text and ("ps " in text_lower or "$ " in text_lower):
        patterns.append("PROMPT_READY")

    # Extract the most relevant terminal lines (last 10 non-empty)
    terminal_lines = [l.strip() for l in lines if l.strip() and len(l.strip()) > 3]
    recent_lines = terminal_lines[-10:]

    # Diff with previous scan
    session_key = f"visual_{tool_name}"
    prev_text = _last_scan_text.get(session_key, "")
    _last_scan_text[session_key] = ocr_text

    new_content = ""
    if prev_text:
        prev_set = set(prev_text.split("\n"))
        curr_set = set(ocr_text.split("\n"))
        new_lines = [l for l in ocr_text.split("\n") if l not in prev_set and l.strip()]
        if new_lines:
            new_content = f"NEW since last scan: {'; '.join(new_lines[-5:])}"

    context_parts = []
    context_parts.append(f"<visual-verify tool=\"{tool_name}\">")

    if patterns:
        context_parts.append(f"Visual patterns: {', '.join(patterns)}")

    if recent_lines:
        context_parts.append(f"Terminal state (last {len(recent_lines)} lines):")
        for line in recent_lines:
            context_parts.append(f"  {line}")

    if new_content:
        context_parts.append(new_content)

    # Flag discrepancies between tool output and visual state
    if tool_output:
        tool_lower = tool_output.lower()
        if "success" in tool_lower and "ERRORS_VISIBLE" in patterns:
            context_parts.append("WARNING: Tool reports success but errors visible on screen!")
        if "error" in tool_lower and "SUCCESS_VISIBLE" in patterns:
            context_parts.append("NOTE: Tool reports error but success also visible — check which is current.")

    context_parts.append("</visual-verify>")
    return "\n".join(context_parts)


def main():
    """PostToolUse hook entry point."""
    try:
        input_data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = input_data.get("tool_name", "")
    tool_input = input_data.get("tool_input", {})
    tool_output = str(input_data.get("tool_output", ""))[:500]

    # Decide if visual verification is needed
    should_verify = False
    reason = ""

    if tool_name == "Bash":
        command = ""
        if isinstance(tool_input, dict):
            command = tool_input.get("command", "")
        elif isinstance(tool_input, str):
            command = tool_input
        cmd_lower = command.lower()

        # After build/test/run commands
        if any(kw in cmd_lower for kw in BASH_VERIFY_KEYWORDS):
            should_verify = True
            reason = f"bash:{command[:40]}"

        # After any command that produced errors
        if any(kw in tool_output.lower() for kw in ERROR_KEYWORDS):
            should_verify = True
            reason = f"error_in_output:{tool_name}"

    elif tool_name in ("mcp__wizard__dab_click", "mcp__wizard__dab_type_text",
                       "mcp__wizard__dab_send_keys", "mcp__wizard__dab_ocr_click",
                       "mcp__wizard__dab_click_image"):
        should_verify = True
        reason = f"gui_interaction:{tool_name}"

    elif tool_name in ("mcp__wizard__smart_build", "mcp__wizard__smart_test"):
        should_verify = True
        reason = f"coding_workflow:{tool_name}"

    elif tool_name in ("mcp__wizard__vscode_terminal_run",):
        should_verify = True
        reason = f"terminal_command:{tool_name}"

    if not should_verify:
        sys.exit(0)

    # Find the window to scan
    hwnd = None

    # If the tool itself had an hwnd, use that
    if isinstance(tool_input, dict):
        hwnd = tool_input.get("hwnd")

    if not hwnd:
        hwnd = find_active_terminal_window()

    if not hwnd:
        sys.exit(0)

    # Small delay for screen to update after the action
    time.sleep(0.5)

    # Scan the window
    ocr_text, ocr_lines = scan_window(hwnd)

    if not ocr_text:
        sys.exit(0)

    # Build visual context
    context = extract_visual_context(ocr_text, ocr_lines, tool_name, tool_output)

    if context:
        output = {"additionalContext": context}
        print(json.dumps(output))

    sys.exit(0)


if __name__ == "__main__":
    main()
