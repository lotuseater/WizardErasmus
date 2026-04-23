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
import shlex
import shutil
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


def _window_hwnds(matches):
    return {
        int(match.get("hwnd", 0))
        for match in matches
        if int(match.get("hwnd", 0) or 0) > 0
    }


def _code_executable():
    return shutil.which("code.cmd") or shutil.which("code") or "code"


def _code_extra_args():
    args = []
    mapped_args = (
        ("WIZARD_VSCODE_USER_DATA_DIR", "--user-data-dir"),
        ("WIZARD_VSCODE_EXTENSIONS_DIR", "--extensions-dir"),
        ("WIZARD_VSCODE_EXTENSION_DEVELOPMENT_PATH", "--extensionDevelopmentPath"),
    )
    for env_name, flag in mapped_args:
        value = os.environ.get(env_name, "").strip()
        if value:
            args.extend([flag, value])

    extra = os.environ.get("WIZARD_VSCODE_EXTRA_ARGS", "").strip()
    if extra:
        args.extend(shlex.split(extra, posix=False))
    return args


def _launch_code(*args):
    command = [_code_executable(), *_code_extra_args(), *args]
    subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=os.getcwd(),
    )


def _send(hwnd, keys):
    """Send keys to VS Code hwnd with --force."""
    return dab("send_keys", str(hwnd), keys, "--force")


def _type(hwnd, text):
    """Type text in VS Code."""
    return dab("type_text", str(hwnd), text, "--force")


def _ocr_region(hwnd, x, y, w, h, *, timeout=30):
    """OCR a region inside the VS Code window."""
    return dab("ocr", str(hwnd), str(x), str(y), str(w), str(h), timeout=timeout) or {}


def _looks_like_command_palette(text):
    """Heuristics for detecting the VS Code command palette."""
    haystack = (text or "").lower()
    if not haystack:
        return False
    direct_markers = (
        "show and run commands",
        "type the name of a command",
        "command palette",
        "run commands",
    )
    if any(marker in haystack for marker in direct_markers):
        return True

    list_markers = (
        "accounts: manage accounts",
        "accounts: manage extension account preferences",
        "accounts: manage trusted extensions for account",
        "accounts: manage trusted mcp servers for account",
        "add data breakpoint at address",
        "add function breakpoint",
        "browser: clear storage",
        "browser: open integrated browser",
        "developer: reload window",
        "terminal: create new terminal",
        "view: toggle terminal",
        "view: toggle maximized panel",
    )
    marker_hits = sum(1 for marker in list_markers if marker in haystack)
    if marker_hits >= 2:
        return True

    command_like_lines = [
        line.strip()
        for line in haystack.splitlines()
        if ":" in line and len(line.strip()) >= 12
    ]
    if "recently used" in haystack and len(command_like_lines) >= 2:
        return True
    return len(command_like_lines) >= 3 and marker_hits >= 1


def _open_command_palette(hwnd):
    """Open the command palette and verify it appeared before typing into it."""
    hwnd = int(hwnd)
    dab("focus", str(hwnd))
    time.sleep(0.2)
    last_scan = _ocr_region(hwnd, 0, 0, 1000, 260)
    last_text = (last_scan.get("text") or "").lower()
    if _looks_like_command_palette(last_text):
        return {"status": "ok", "hwnd": hwnd, "ocr_text": last_text, "keys": "already-open"}
    attempts = ("^+p", "{F1}", "^+p", "{F1}")
    for keys in attempts:
        _send(hwnd, "{ESC}")
        time.sleep(0.2)
        _send(hwnd, keys)
        time.sleep(0.7)
        last_scan = _ocr_region(hwnd, 0, 0, 1000, 260)
        last_text = (last_scan.get("text") or "").lower()
        if _looks_like_command_palette(last_text):
            return {"status": "ok", "hwnd": hwnd, "ocr_text": last_text, "keys": keys}
    return {
        "status": "error",
        "msg": "Command palette did not become visible. Refusing to type blindly.",
        "hwnd": hwnd,
        "ocr_text": last_text,
        "ocr_result": last_scan,
    }


def _run_palette_command(hwnd, command):
    """Execute a VS Code command via the command palette with visibility checks."""
    palette = _open_command_palette(hwnd)
    if palette.get("status") != "ok":
        return palette
    type_result = _type(hwnd, command)
    if type_result.get("status") != "ok":
        return {
            "status": "error",
            "msg": "Failed to type the command into the command palette.",
            "hwnd": int(hwnd),
            "command": command,
            "palette": palette,
            "type_result": type_result,
        }
    time.sleep(0.3)
    _send(hwnd, "{ENTER}")
    return {
        "status": "ok",
        "hwnd": int(hwnd),
        "command": command,
        "palette": palette,
        "type_result": type_result,
    }


def _terminal_ocr(hwnd):
    """OCR the bottom terminal area of the VS Code window."""
    rect = dab("get_window_rect", str(hwnd))
    if not rect or rect.get("status") != "ok":
        return {"status": "error", "msg": "Cannot get window rect"}
    metrics = rect.get("rect", rect)
    height = int(metrics.get("height") or 0)
    width = int(metrics.get("width") or 1200)
    if height <= 0:
        return {"status": "error", "msg": "Window height unavailable"}
    scan_width = max(600, min(width - 40, 1400))
    scan_height = max(200, min(320, height))
    top = max(0, height - scan_height - 20)
    return _ocr_region(hwnd, 0, top, scan_width, scan_height)


def _looks_like_terminal_surface(text):
    """Heuristics for detecting a visible terminal area."""
    haystack = (text or "").lower()
    if not haystack:
        return False
    strong_markers = ("terminal", "powershell", "pwsh", "bash", "cmd", "zsh")
    prompt_markers = ("\n>", "\n$", "ps ", "> ", "$ ")
    return any(marker in haystack for marker in strong_markers + prompt_markers)


# ── Commands ────────────────────────────────────────────────────────────────

def cmd_new_window():
    """Open a new empty VS Code window."""
    _launch_code("--new-window")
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
    existing_hwnds = _window_hwnds(_find_vscode())
    _launch_code("--new-window", abs_path)
    time.sleep(1.5)

    selected = None
    matches = []
    for _ in range(8):
        matches = _find_vscode()
        new_matches = [match for match in matches if int(match.get("hwnd", 0) or 0) not in existing_hwnds]
        if new_matches:
            titled = [match for match in new_matches if folder_name.lower() in (match.get("title", "").lower())]
            selected = titled[0] if titled else new_matches[0]
            break
        time.sleep(0.75)

    if not selected:
        titled_matches = [match for match in matches if folder_name.lower() in (match.get("title", "").lower())]
        if titled_matches:
            selected = titled_matches[0]

    if selected:
        hwnd = int(selected.get("hwnd", 0) or 0)
        if hwnd > 0:
            dab("focus", str(hwnd))
            time.sleep(0.5)
            j({"status": "ok", "hwnd": hwnd, "title": selected.get("title"), "path": abs_path})
            return

    j({"status": "ok", "msg": "Window opened but not found by name", "path": abs_path})


def cmd_open_file(path):
    """Open a file in the current VS Code window."""
    abs_path = os.path.abspath(path)
    dab("run", f'code "{abs_path}"')
    time.sleep(1)
    j({"status": "ok", "path": abs_path})


def cmd_command_palette(hwnd, command):
    """Open command palette and type a command."""
    j(_run_palette_command(hwnd, command))


def _terminal_run(hwnd, command):
    """Find the terminal in VS Code and run a command.
    Uses OCR to find the terminal prompt position.
    """
    hwnd = int(hwnd)
    dab("focus", str(hwnd))
    time.sleep(0.3)
    focus_terminal = _run_palette_command(hwnd, "Terminal: Focus Terminal")
    if focus_terminal.get("status") != "ok":
        created = _run_palette_command(hwnd, "Terminal: Create New")
        if created.get("status") != "ok":
            return created
        time.sleep(0.8)
        focus_terminal = _run_palette_command(hwnd, "Terminal: Focus Terminal")
        if focus_terminal.get("status") != "ok":
            return focus_terminal
        time.sleep(0.6)

    terminal_scan = _terminal_ocr(hwnd)
    terminal_text = (terminal_scan.get("text") or "").lower()
    if terminal_scan.get("status") != "ok" or not _looks_like_terminal_surface(terminal_text):
        return {
            "status": "error",
            "msg": "Terminal surface could not be verified. Refusing to type blindly.",
            "hwnd": hwnd,
            "focus_terminal": focus_terminal,
            "terminal_scan": terminal_scan,
        }
    type_result = _type(hwnd, command)
    if type_result.get("status") != "ok":
        return {
            "status": "error",
            "msg": "Failed to type the terminal command.",
            "hwnd": hwnd,
            "command": command,
            "focus_terminal": focus_terminal,
            "terminal_scan": terminal_scan,
            "type_result": type_result,
        }
    time.sleep(0.1)
    _send(hwnd, "{ENTER}")
    return {
        "status": "ok",
        "hwnd": hwnd,
        "command": command,
        "focus_terminal": focus_terminal,
        "terminal_scan": terminal_scan,
        "type_result": type_result,
    }


def cmd_terminal_run(hwnd, command):
    result = _terminal_run(hwnd, command)
    j(result)


def _new_terminal(hwnd):
    """Open a new terminal via command palette (backtick is unreliable via SendInput)."""
    result = _run_palette_command(hwnd, "Terminal: Create New")
    if result.get("status") != "ok":
        return result
    time.sleep(0.8)
    terminal_scan = _terminal_ocr(hwnd)
    if terminal_scan.get("status") != "ok":
        return terminal_scan
    result["terminal_scan"] = terminal_scan
    result["terminal_visible"] = _looks_like_terminal_surface((terminal_scan.get("text") or "").lower())
    return result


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


def cmd_launch_gemini(hwnd):
    """Launch Gemini in VS Code terminal."""
    result = _launch_agent(hwnd, "gemini")
    if result.get("status") == "ok":
        result["msg"] = "Gemini launched in terminal"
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
    result = _run_palette_command(hwnd, "View: Toggle Terminal")
    time.sleep(0.4)
    if result.get("status") == "ok":
        result["terminal_scan"] = _terminal_ocr(hwnd)
    j(result)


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
