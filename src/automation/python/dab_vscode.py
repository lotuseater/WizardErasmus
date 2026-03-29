#!/usr/bin/env python3
"""
DAB VS Code Automation Helpers
================================
Fast, high-level commands for automating Visual Studio Code via DAB.

Usage:
    python dab_vscode.py <command> [args...]

Commands:
    new_window                          — Open a new VS Code window
    open_project <path>                 — Open folder in new VS Code window
    open_file <path>                    — Open file in current VS Code window
    command_palette <hwnd> <command>    — Run a command palette command (Ctrl+Shift+P)
    terminal_run <hwnd> <command>       — Type and run a command in the terminal
    launch_claude <hwnd>                — Launch Claude Code in VS Code terminal
    launch_agent <hwnd> <command>       — Launch any CLI agent command in VS Code terminal
    find_vscode [title_pattern]         — Find VS Code windows
    close_window <hwnd>                 — Close a VS Code window
    new_terminal <hwnd>                 — Open a new terminal in VS Code
    toggle_terminal <hwnd>              — Toggle terminal panel (Ctrl+`)
    toggle_sidebar <hwnd>               — Toggle sidebar (Ctrl+B)
    split_editor <hwnd>                 — Split editor (Ctrl+\\)
    goto_line <hwnd> <line>             — Go to line number (Ctrl+G)
    find_text <hwnd> <text>             — Open find dialog with text (Ctrl+F)
    save <hwnd>                         — Save current file (Ctrl+S)
    save_all <hwnd>                     — Save all files (Ctrl+K S)
    close_tab <hwnd>                    — Close current tab (Ctrl+W)
    next_tab <hwnd>                     — Switch to next tab (Ctrl+Tab)
    prev_tab <hwnd>                     — Switch to previous tab (Ctrl+Shift+Tab)
    quick_open <hwnd> <filename>        — Quick open file by name (Ctrl+P)
    ocr_read <hwnd>                     — OCR the entire VS Code window
    ocr_terminal <hwnd>                 — OCR just the terminal area
    scroll_editor <hwnd> <amount>       — Scroll editor (+up/-down, in notches)
    scroll_at <hwnd> <x> <y> <amount>   — Scroll at specific position (+up/-down)

All output is JSON.
"""

import json
import os
import subprocess
import sys
import time

DAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dab.py")


def dab(*args, timeout=15):
    """Run a DAB command and return parsed JSON."""
    result = subprocess.run(
        [sys.executable, DAB, *args],
        capture_output=True, timeout=timeout
    )
    stdout = result.stdout.decode("utf-8", errors="replace").strip()
    if not stdout:
        return None
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        return {"raw": stdout}


def j(obj):
    """Print JSON output."""
    text = json.dumps(obj, ensure_ascii=False, default=str)
    sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))
    sys.stdout.buffer.write(b"\n")
    sys.stdout.buffer.flush()


def _find_vscode(pattern=None):
    """Find VS Code windows, optionally filtered by title pattern."""
    if pattern:
        out = dab("find_window", f"({pattern}).*Visual Studio Code|Visual Studio Code.*({pattern})")
    else:
        out = dab("find_window", "Visual Studio Code")
    return out.get("matches", []) if out else []


def _send(hwnd, keys):
    """Send keys to VS Code hwnd with --force."""
    return dab("send_keys", str(hwnd), keys, "--force")


def _type(hwnd, text):
    """Type text in VS Code."""
    return dab("type_text", str(hwnd), text)


# ── Commands ────────────────────────────────────────────────────────────────

def cmd_new_window():
    """Open a new empty VS Code window."""
    dab("run", "code --new-window")
    time.sleep(3)
    matches = _find_vscode("Welcome")
    if matches:
        j({"status": "ok", "hwnd": matches[0]["hwnd"], "title": matches[0]["title"]})
    else:
        # May have opened without Welcome tab
        matches = _find_vscode()
        j({"status": "ok", "windows": len(matches),
           "msg": "New window opened (may have merged with existing)"})


def cmd_open_project(path):
    """Open a folder in a new VS Code window."""
    abs_path = os.path.abspath(path)
    if not os.path.isdir(abs_path):
        j({"status": "error", "msg": f"Directory not found: {abs_path}"})
        return

    folder_name = os.path.basename(abs_path)
    dab("run", f'code --new-window "{abs_path}"')
    time.sleep(4)

    # Find the window by folder name
    matches = _find_vscode(folder_name)
    if matches:
        hwnd = matches[0]["hwnd"]
        # Handle workspace trust dialog if it appears
        dab("focus", str(hwnd))
        time.sleep(0.5)
        j({"status": "ok", "hwnd": hwnd, "title": matches[0]["title"], "path": abs_path})
    else:
        j({"status": "ok", "msg": "Window opened but not found by name",
           "path": abs_path})


def cmd_open_file(path):
    """Open a file in the current VS Code window."""
    abs_path = os.path.abspath(path)
    dab("run", f'code "{abs_path}"')
    time.sleep(1)
    j({"status": "ok", "path": abs_path})


def cmd_command_palette(hwnd, command):
    """Open command palette and type a command."""
    hwnd = int(hwnd)
    dab("focus", str(hwnd))
    time.sleep(0.2)
    _send(hwnd, "^+p")  # Ctrl+Shift+P
    time.sleep(0.5)
    _type(hwnd, command)
    time.sleep(0.3)
    _send(hwnd, "{ENTER}")
    j({"status": "ok", "hwnd": hwnd, "command": command})


def _terminal_run(hwnd, command):
    """Find the terminal in VS Code and run a command.
    Uses OCR to find the terminal prompt position.
    """
    hwnd = int(hwnd)
    dab("focus", str(hwnd))
    time.sleep(0.3)

    # Get window size
    rect = dab("get_window_rect", str(hwnd))
    if not rect or rect.get("status") != "ok":
        j({"status": "error", "msg": "Cannot get window rect"})
        return
    h = rect["rect"]["height"]

    # OCR the bottom portion to find terminal prompt
    ocr = dab("ocr", str(hwnd), "0", str(h - 300), "700", "280", timeout=30)
    if not ocr or ocr.get("status") != "ok":
        # Fallback: click near bottom
        dab("click", str(hwnd), "300", str(h - 50))
        time.sleep(0.2)
    else:
        # Find "PS " or ">" or "$" prompt
        prompt_y = None
        for line in ocr.get("lines", []):
            text = line["text"]
            if "PS " in text or "> " in text or "$ " in text:
                words = line.get("words", [])
                if words:
                    prompt_y = words[0]["rect"]["top"] + (h - 300)
                    break
        if prompt_y:
            dab("click", str(hwnd), "300", str(prompt_y + 5))
        else:
            # Fallback: click at bottom
            dab("click", str(hwnd), "300", str(h - 50))
        time.sleep(0.2)

    _type(hwnd, command)
    time.sleep(0.1)
    _send(hwnd, "{ENTER}")
    return {"status": "ok", "hwnd": hwnd, "command": command}


def cmd_terminal_run(hwnd, command):
    result = _terminal_run(hwnd, command)
    j(result)


def _new_terminal(hwnd):
    """Open a new terminal via command palette (backtick is unreliable via SendInput)."""
    hwnd = int(hwnd)
    dab("focus", str(hwnd))
    time.sleep(0.2)
    _send(hwnd, "^+p")  # Ctrl+Shift+P
    time.sleep(0.5)
    _type(hwnd, "Terminal: Create New")
    time.sleep(0.5)
    _send(hwnd, "{ENTER}")
    time.sleep(0.5)
    return {"status": "ok", "hwnd": hwnd}


def cmd_new_terminal(hwnd):
    result = _new_terminal(hwnd)
    j(result)


def _launch_agent(hwnd, command):
    hwnd = int(hwnd)
    result = _new_terminal(hwnd)
    if result.get("status") != "ok":
        return result

    time.sleep(1)
    result = _terminal_run(hwnd, command)
    if result.get("status") != "ok":
        return result

    time.sleep(3)
    return {"status": "ok", "hwnd": hwnd, "command": command}


def cmd_launch_claude(hwnd):
    """Launch Claude Code in VS Code terminal."""
    result = _launch_agent(hwnd, "claude")
    if result.get("status") == "ok":
        result["msg"] = "Claude Code launched in terminal"
    j(result)


def cmd_launch_agent(hwnd, command):
    """Launch an arbitrary CLI command in VS Code terminal."""
    result = _launch_agent(hwnd, command)
    if result.get("status") == "ok":
        result["msg"] = f"Agent launched: {command}"
    j(result)


def cmd_find_vscode(pattern=None):
    """Find VS Code windows."""
    matches = _find_vscode(pattern)
    j({"status": "ok", "matches": matches, "count": len(matches)})


def cmd_close_window(hwnd):
    """Close a VS Code window."""
    _send(int(hwnd), "%{F4}")
    j({"status": "ok"})


def cmd_toggle_terminal(hwnd):
    """Toggle terminal panel via command palette."""
    hwnd = int(hwnd)
    dab("focus", str(hwnd))
    time.sleep(0.2)
    _send(hwnd, "^+p")
    time.sleep(0.5)
    _type(hwnd, "View: Toggle Terminal")
    time.sleep(0.3)
    _send(hwnd, "{ENTER}")
    time.sleep(0.3)
    j({"status": "ok"})


def cmd_toggle_sidebar(hwnd):
    """Toggle sidebar."""
    _send(int(hwnd), "^b")
    j({"status": "ok"})


def cmd_split_editor(hwnd):
    """Split editor right."""
    _send(int(hwnd), "^\\")
    j({"status": "ok"})


def cmd_goto_line(hwnd, line):
    """Go to a specific line number."""
    _send(int(hwnd), "^g")
    time.sleep(0.3)
    _type(int(hwnd), str(line))
    time.sleep(0.1)
    _send(int(hwnd), "{ENTER}")
    j({"status": "ok", "line": int(line)})


def cmd_find_text(hwnd, text):
    """Open find dialog with text."""
    _send(int(hwnd), "^f")
    time.sleep(0.3)
    _type(int(hwnd), text)
    j({"status": "ok", "text": text})


def cmd_save(hwnd):
    """Save current file."""
    _send(int(hwnd), "^s")
    j({"status": "ok"})


def cmd_save_all(hwnd):
    """Save all files."""
    _send(int(hwnd), "^k")
    time.sleep(0.1)
    _send(int(hwnd), "s")
    j({"status": "ok"})


def cmd_close_tab(hwnd):
    """Close current tab."""
    _send(int(hwnd), "^w")
    j({"status": "ok"})


def cmd_next_tab(hwnd):
    """Switch to next tab."""
    _send(int(hwnd), "^{TAB}")
    j({"status": "ok"})


def cmd_prev_tab(hwnd):
    """Switch to previous tab."""
    _send(int(hwnd), "^+{TAB}")
    j({"status": "ok"})


def cmd_quick_open(hwnd, filename):
    """Quick open a file by name (Ctrl+P)."""
    _send(int(hwnd), "^p")
    time.sleep(0.5)
    _type(int(hwnd), filename)
    time.sleep(0.5)
    _send(int(hwnd), "{ENTER}")
    j({"status": "ok", "filename": filename})


def cmd_ocr_read(hwnd):
    """OCR the entire VS Code window."""
    out = dab("ocr", str(hwnd), timeout=30)
    if out:
        j(out)
    else:
        j({"status": "error", "msg": "OCR failed"})


def cmd_ocr_terminal(hwnd):
    """OCR just the terminal area (bottom 300px)."""
    rect = dab("get_window_rect", str(hwnd))
    if not rect or rect.get("status") != "ok":
        j({"status": "error", "msg": "Cannot get window rect"})
        return
    h = rect["rect"]["height"]
    w = rect["rect"]["width"]
    out = dab("ocr", str(hwnd), "0", str(h - 300), str(w), "300", timeout=30)
    if out:
        j(out)
    else:
        j({"status": "error", "msg": "OCR failed"})


def cmd_scroll_editor(hwnd, amount):
    """Scroll the editor area. Positive=up, negative=down (in notches)."""
    hwnd = int(hwnd)
    rect = dab("get_window_rect", str(hwnd))
    if not rect or rect.get("status") != "ok":
        j({"status": "error", "msg": "Cannot get window rect"})
        return
    w = rect["rect"]["width"]
    h = rect["rect"]["height"]
    # Scroll in the center of the editor area
    x = w // 2
    y = h // 2
    dab("scroll", str(hwnd), str(x), str(y), str(amount))
    j({"status": "ok", "amount": int(amount)})


def cmd_scroll_at(hwnd, x, y, amount):
    """Scroll at a specific position. Positive=up, negative=down."""
    hwnd = int(hwnd)
    dab("scroll", str(hwnd), str(x), str(y), str(amount))
    j({"status": "ok", "x": int(x), "y": int(y), "amount": int(amount)})


# ── Dispatch ────────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    cmd = sys.argv[1]
    args = sys.argv[2:]

    commands = {
        "new_window":       (cmd_new_window, 0),
        "open_project":     (cmd_open_project, 1),
        "open_file":        (cmd_open_file, 1),
        "command_palette":  (cmd_command_palette, 2),
        "terminal_run":     (cmd_terminal_run, 2),
        "launch_claude":    (cmd_launch_claude, 1),
        "launch_agent":     (cmd_launch_agent, 2),
        "find_vscode":      (cmd_find_vscode, [0, 1]),
        "close_window":     (cmd_close_window, 1),
        "new_terminal":     (cmd_new_terminal, 1),
        "toggle_terminal":  (cmd_toggle_terminal, 1),
        "toggle_sidebar":   (cmd_toggle_sidebar, 1),
        "split_editor":     (cmd_split_editor, 1),
        "goto_line":        (cmd_goto_line, 2),
        "find_text":        (cmd_find_text, 2),
        "save":             (cmd_save, 1),
        "save_all":         (cmd_save_all, 1),
        "close_tab":        (cmd_close_tab, 1),
        "next_tab":         (cmd_next_tab, 1),
        "prev_tab":         (cmd_prev_tab, 1),
        "quick_open":       (cmd_quick_open, 2),
        "ocr_read":         (cmd_ocr_read, 1),
        "ocr_terminal":     (cmd_ocr_terminal, 1),
        "scroll_editor":    (cmd_scroll_editor, 2),
        "scroll_at":        (cmd_scroll_at, 4),
    }

    if cmd not in commands:
        j({"error": f"Unknown command: {cmd}", "available": sorted(commands.keys())})
        sys.exit(1)

    func, nargs = commands[cmd]
    if isinstance(nargs, list):
        if len(args) < nargs[0]:
            j({"error": f"{cmd} requires {nargs[0]}-{nargs[-1]} args, got {len(args)}"})
            sys.exit(1)
        func(*args[:nargs[-1]])
    else:
        if len(args) < nargs:
            j({"error": f"{cmd} requires {nargs} args, got {len(args)}"})
            sys.exit(1)
        func(*args[:nargs])


if __name__ == "__main__":
    main()
