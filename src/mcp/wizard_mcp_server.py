#!/usr/bin/env python3
"""
Wizard Erasmus MCP Server
==========================
MCP stdio server providing DAB automation, VS Code control,
instance management, and MagicHat communication tools to Claude Code.

Run as:  python wizard_mcp_server.py
Config via env vars:
    WIZARD_DB          - path to shared SQLite database
    DAB_SCRIPT         - path to dab.py
    DAB_VSCODE_SCRIPT  - path to dab_vscode.py
"""

import json
import os
import subprocess
import sys
import time
from typing import Any

# ── Debug logging (writes to file, never stdout/stderr) ─────────────
_DEBUG_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_debug.log")
def _log(msg):
    try:
        with open(_DEBUG_LOG, "a") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass

_log(f"=== MCP server starting === python={sys.executable} cwd={os.getcwd()}")
_log(f"env WIZARD_DB={os.environ.get('WIZARD_DB','(not set)')}")

# ── MCP protocol implementation (stdio JSON-RPC) ────────────────────

def read_message() -> dict:
    """Read a JSON-RPC message from stdin.
    Supports both Content-Length framing and bare JSON lines."""
    first_line = sys.stdin.buffer.readline()
    if not first_line:
        sys.exit(0)
    first_str = first_line.decode("utf-8").strip()
    if not first_str:
        return {}

    # Try bare JSON first (what Claude Code actually sends)
    if first_str.startswith("{"):
        try:
            return json.loads(first_str)
        except json.JSONDecodeError:
            pass

    # Fall back to Content-Length framing
    headers = {}
    if ":" in first_str and not first_str.startswith("{"):
        key, value = first_str.split(":", 1)
        headers[key.strip().lower()] = value.strip()

    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            sys.exit(0)
        line = line.decode("utf-8").strip()
        if not line:
            break
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()

    content_length = int(headers.get("content-length", 0))
    if content_length == 0:
        return {}
    body = sys.stdin.buffer.read(content_length)
    return json.loads(body.decode("utf-8"))


def write_message(msg: dict):
    """Write a JSON-RPC message to stdout as a JSON line."""
    line = json.dumps(msg) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.buffer.flush()


def respond(request_id, result):
    """Send a successful JSON-RPC response."""
    write_message({"jsonrpc": "2.0", "id": request_id, "result": result})


def respond_error(request_id, code, message):
    """Send a JSON-RPC error response."""
    write_message({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


# ── DAB subprocess runner ────────────────────────────────────────────

DAB_SCRIPT = os.environ.get("DAB_SCRIPT", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "automation", "python", "dab.py"
))
DAB_VSCODE_SCRIPT = os.environ.get("DAB_VSCODE_SCRIPT", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "automation", "python", "dab_vscode.py"
))


def run_dab(*args, timeout=30) -> dict:
    """Run a dab.py command and return parsed JSON result."""
    try:
        result = subprocess.run(
            [sys.executable, DAB_SCRIPT, *[str(a) for a in args]],
            capture_output=True, timeout=timeout
        )
        stdout = result.stdout.decode("utf-8", errors="replace").strip()
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        if stdout:
            try:
                return json.loads(stdout)
            except json.JSONDecodeError:
                return {"status": "ok", "raw_output": stdout}
        if stderr:
            return {"status": "error", "msg": stderr}
        return {"status": "ok"}
    except subprocess.TimeoutExpired:
        return {"status": "error", "msg": f"DAB command timed out after {timeout}s"}
    except Exception as e:
        return {"status": "error", "msg": str(e)}


def run_dab_vscode(*args, timeout=30) -> dict:
    """Run a dab_vscode.py command and return parsed JSON result."""
    try:
        result = subprocess.run(
            [sys.executable, DAB_VSCODE_SCRIPT, *[str(a) for a in args]],
            capture_output=True, timeout=timeout
        )
        stdout = result.stdout.decode("utf-8", errors="replace").strip()
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        if stdout:
            try:
                return json.loads(stdout)
            except json.JSONDecodeError:
                return {"status": "ok", "raw_output": stdout}
        if stderr:
            return {"status": "error", "msg": stderr}
        return {"status": "ok"}
    except subprocess.TimeoutExpired:
        return {"status": "error", "msg": f"DAB VS Code command timed out after {timeout}s"}
    except Exception as e:
        return {"status": "error", "msg": str(e)}


# ── Lazy import wizard_db (avoid import error if DB path not ready) ──

_db = None

def db():
    global _db
    if _db is None:
        _log("Importing wizard_db...")
        try:
            import wizard_db as _db_module
            _db = _db_module
            _log(f"wizard_db imported OK, DB={_db_module.DEFAULT_DB_PATH}")
        except Exception as e:
            _log(f"wizard_db import FAILED: {e}")
            raise
    return _db


# ── Tool definitions ─────────────────────────────────────────────────

TOOLS = []


def tool(name: str, description: str, properties: dict, required: list[str] = None):
    """Decorator to register an MCP tool."""
    schema = {
        "type": "object",
        "properties": properties,
    }
    if required:
        schema["required"] = required

    def decorator(func):
        TOOLS.append({
            "name": name,
            "description": description,
            "inputSchema": schema,
            "handler": func,
        })
        return func
    return decorator


# ═══════════════════════════════════════════════════════════════════════
#  DAB AUTOMATION TOOLS
# ═══════════════════════════════════════════════════════════════════════

# ── Window Discovery ─────────────────────────────────────────────────

@tool("dab_list_windows", "List all visible top-level windows on the desktop",
      {})
def dab_list_windows(args):
    return run_dab("list_windows")


@tool("dab_find_window", "Find a window by title (regex pattern match)",
      {"title_regex": {"type": "string", "description": "Regex pattern to match window title"}},
      ["title_regex"])
def dab_find_window(args):
    return run_dab("find_window", args["title_regex"])


@tool("dab_wait_window", "Wait for a window matching title regex to appear",
      {"title_regex": {"type": "string", "description": "Regex pattern"},
       "timeout": {"type": "number", "description": "Timeout in seconds (default 10)"}},
      ["title_regex"])
def dab_wait_window(args):
    cmd = ["wait_window", args["title_regex"]]
    if "timeout" in args:
        cmd.append(str(args["timeout"]))
    return run_dab(*cmd)


# ── Window Management ────────────────────────────────────────────────

@tool("dab_focus", "Bring a window to the foreground",
      {"hwnd": {"type": "number", "description": "Window handle"}},
      ["hwnd"])
def dab_focus(args):
    return run_dab("focus", args["hwnd"])


@tool("dab_get_window_rect", "Get window position, size, and DPI info",
      {"hwnd": {"type": "number", "description": "Window handle"}},
      ["hwnd"])
def dab_get_window_rect(args):
    return run_dab("get_window_rect", args["hwnd"])


@tool("dab_minimize", "Minimize a window",
      {"hwnd": {"type": "number", "description": "Window handle"}}, ["hwnd"])
def dab_minimize(args):
    return run_dab("minimize", args["hwnd"])


@tool("dab_maximize", "Maximize a window",
      {"hwnd": {"type": "number", "description": "Window handle"}}, ["hwnd"])
def dab_maximize(args):
    return run_dab("maximize", args["hwnd"])


@tool("dab_restore", "Restore a minimized/maximized window",
      {"hwnd": {"type": "number", "description": "Window handle"}}, ["hwnd"])
def dab_restore(args):
    return run_dab("restore", args["hwnd"])


@tool("dab_screenshot", "Capture a window screenshot to a PNG file",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "path": {"type": "string", "description": "Output PNG file path"}},
      ["hwnd", "path"])
def dab_screenshot(args):
    return run_dab("screenshot", args["hwnd"], args["path"])


# ── Mouse (window-relative) ─────────────────────────────────────────

@tool("dab_click", "Left-click at window-relative coordinates",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_click(args):
    return run_dab("click", args["hwnd"], args["x"], args["y"])


@tool("dab_right_click", "Right-click at window-relative coordinates",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_right_click(args):
    return run_dab("right_click", args["hwnd"], args["x"], args["y"])


@tool("dab_double_click", "Double-click at window-relative coordinates",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_double_click(args):
    return run_dab("double_click", args["hwnd"], args["x"], args["y"])


@tool("dab_move", "Move cursor to window-relative coordinates (no click)",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_move(args):
    return run_dab("move", args["hwnd"], args["x"], args["y"])


@tool("dab_drag", "Drag from one point to another within a window",
      {"hwnd": {"type": "number"}, "x1": {"type": "number"}, "y1": {"type": "number"},
       "x2": {"type": "number"}, "y2": {"type": "number"}},
      ["hwnd", "x1", "y1", "x2", "y2"])
def dab_drag(args):
    return run_dab("drag", args["hwnd"], args["x1"], args["y1"], args["x2"], args["y2"])


@tool("dab_scroll", "Scroll vertically at a position in a window. Positive=up, negative=down.",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"},
       "amount": {"type": "number", "description": "Scroll amount (positive=up, negative=down)"}},
      ["hwnd", "x", "y", "amount"])
def dab_scroll(args):
    return run_dab("scroll", args["hwnd"], args["x"], args["y"], args["amount"])


@tool("dab_hscroll", "Scroll horizontally at a position in a window",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"},
       "amount": {"type": "number", "description": "Scroll amount (positive=right, negative=left)"}},
      ["hwnd", "x", "y", "amount"])
def dab_hscroll(args):
    return run_dab("hscroll", args["hwnd"], args["x"], args["y"], args["amount"])


# ── Mouse (absolute screen coords) ──────────────────────────────────

@tool("dab_abs_click", "Left-click at absolute screen coordinates (for webviews)",
      {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"])
def dab_abs_click(args):
    return run_dab("abs_click", args["x"], args["y"])


@tool("dab_abs_right_click", "Right-click at absolute screen coordinates",
      {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"])
def dab_abs_right_click(args):
    return run_dab("abs_right_click", args["x"], args["y"])


@tool("dab_abs_move", "Move cursor to absolute screen coordinates",
      {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"])
def dab_abs_move(args):
    return run_dab("abs_move", args["x"], args["y"])


# ── Keyboard ─────────────────────────────────────────────────────────

@tool("dab_send_keys", "Send keyboard shortcuts/keystrokes to a window (pywinauto syntax: ^c, %{F4}, {ENTER})",
      {"hwnd": {"type": "number"}, "keys": {"type": "string", "description": "Keys in pywinauto format"}},
      ["hwnd", "keys"])
def dab_send_keys(args):
    return run_dab("send_keys", args["hwnd"], args["keys"])


@tool("dab_type_text", "Type literal text into a window (handles special chars, Unicode)",
      {"hwnd": {"type": "number"}, "text": {"type": "string"}},
      ["hwnd", "text"])
def dab_type_text(args):
    return run_dab("type_text", args["hwnd"], args["text"])


# ── Cursor & Clipboard ──────────────────────────────────────────────

@tool("dab_get_cursor", "Get current cursor position on screen", {})
def dab_get_cursor(args):
    return run_dab("get_cursor")


@tool("dab_clipboard_get", "Get current clipboard text content", {})
def dab_clipboard_get(args):
    return run_dab("clipboard_get")


@tool("dab_clipboard_set", "Set clipboard text content",
      {"text": {"type": "string"}}, ["text"])
def dab_clipboard_set(args):
    return run_dab("clipboard_set", args["text"])


# ── UI Element Tree ──────────────────────────────────────────────────

@tool("dab_tree", "Dump UI element hierarchy of a window (accessibility tree)",
      {"hwnd": {"type": "number"}, "depth": {"type": "number", "description": "Max depth (default 3)"}},
      ["hwnd"])
def dab_tree(args):
    cmd = ["tree", str(args["hwnd"])]
    if "depth" in args:
        cmd.append(str(args["depth"]))
    return run_dab(*cmd, timeout=60)


@tool("dab_find_element", "Find a UI element by name/text pattern in a window",
      {"hwnd": {"type": "number"}, "name": {"type": "string", "description": "Element name or text regex"}},
      ["hwnd", "name"])
def dab_find_element(args):
    return run_dab("find_element", args["hwnd"], args["name"])


@tool("dab_click_element", "Find a UI element by name and click it",
      {"hwnd": {"type": "number"}, "name": {"type": "string"}},
      ["hwnd", "name"])
def dab_click_element(args):
    return run_dab("click_element", args["hwnd"], args["name"])


# ── Background Actions (no focus stealing) ───────────────────────────

@tool("dab_bg_click", "Background left-click (no focus stealing)",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_bg_click(args):
    return run_dab("bg_click", args["hwnd"], args["x"], args["y"])


@tool("dab_post_keys", "Send keystrokes in background without stealing focus (PostMessage)",
      {"hwnd": {"type": "number"}, "keys": {"type": "string"}},
      ["hwnd", "keys"])
def dab_post_keys(args):
    return run_dab("post_keys", args["hwnd"], args["keys"])


@tool("dab_post_text", "Type text in background without stealing focus",
      {"hwnd": {"type": "number"}, "text": {"type": "string"}},
      ["hwnd", "text"])
def dab_post_text(args):
    return run_dab("post_text", args["hwnd"], args["text"])


# ── Window Inspection ────────────────────────────────────────────────

@tool("dab_window_at", "Identify which window is at the given screen coordinates",
      {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"])
def dab_window_at(args):
    return run_dab("window_at", args["x"], args["y"])


@tool("dab_wait_idle", "Wait until a window finishes processing messages",
      {"hwnd": {"type": "number"}, "timeout": {"type": "number"}}, ["hwnd"])
def dab_wait_idle(args):
    cmd = ["wait_idle", str(args["hwnd"])]
    if "timeout" in args:
        cmd.append(str(args["timeout"]))
    return run_dab(*cmd)


@tool("dab_get_pixel", "Get the color of a pixel at window-relative coordinates",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_get_pixel(args):
    return run_dab("get_pixel", args["hwnd"], args["x"], args["y"])


@tool("dab_wait_element", "Wait for a UI element to appear in a window",
      {"hwnd": {"type": "number"}, "name": {"type": "string"},
       "timeout": {"type": "number", "description": "Timeout in seconds"}},
      ["hwnd", "name"])
def dab_wait_element(args):
    cmd = ["wait_element", str(args["hwnd"]), args["name"]]
    if "timeout" in args:
        cmd.append(str(args["timeout"]))
    return run_dab(*cmd)


# ── OCR ──────────────────────────────────────────────────────────────

@tool("dab_ocr", "OCR text from a window or region. Requires winrt-Windows.Media.Ocr.",
      {"hwnd": {"type": "number"},
       "x": {"type": "number", "description": "Region left (optional)"},
       "y": {"type": "number", "description": "Region top (optional)"},
       "w": {"type": "number", "description": "Region width (optional)"},
       "h": {"type": "number", "description": "Region height (optional)"}},
      ["hwnd"])
def dab_ocr(args):
    cmd = ["ocr", str(args["hwnd"])]
    if all(k in args for k in ("x", "y", "w", "h")):
        cmd.extend([str(args["x"]), str(args["y"]), str(args["w"]), str(args["h"])])
    return run_dab(*cmd, timeout=60)


@tool("dab_ocr_click", "Find text via OCR in a window and click on it",
      {"hwnd": {"type": "number"}, "text": {"type": "string", "description": "Text to find and click"}},
      ["hwnd", "text"])
def dab_ocr_click(args):
    return run_dab("ocr_click", args["hwnd"], args["text"])


# ── Image Matching ───────────────────────────────────────────────────

@tool("dab_find_image", "Find a template image within a window screenshot",
      {"hwnd": {"type": "number"}, "template": {"type": "string", "description": "Path to template PNG"},
       "threshold": {"type": "number", "description": "Match threshold 0-1 (default 0.8)"}},
      ["hwnd", "template"])
def dab_find_image(args):
    cmd = ["find_image", str(args["hwnd"]), args["template"]]
    if "threshold" in args:
        cmd.append(str(args["threshold"]))
    return run_dab(*cmd, timeout=60)


@tool("dab_click_image", "Find a template image in a window and click its center",
      {"hwnd": {"type": "number"}, "template": {"type": "string"},
       "threshold": {"type": "number"}},
      ["hwnd", "template"])
def dab_click_image(args):
    cmd = ["click_image", str(args["hwnd"]), args["template"]]
    if "threshold" in args:
        cmd.append(str(args["threshold"]))
    return run_dab(*cmd, timeout=60)


# ── Webview/Chromium ─────────────────────────────────────────────────

@tool("dab_child_windows", "List all child windows of a window (for finding Chromium renderers)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def dab_child_windows(args):
    return run_dab("child_windows", args["hwnd"])


@tool("dab_find_child", "Find a child window by class regex (e.g. 'Chrome_Render')",
      {"hwnd": {"type": "number"}, "class_regex": {"type": "string"}},
      ["hwnd", "class_regex"])
def dab_find_child(args):
    return run_dab("find_child", args["hwnd"], args["class_regex"])


@tool("dab_cdp_list", "List Chrome DevTools Protocol debug targets",
      {"port": {"type": "number", "description": "CDP port (default 9222)"}})
def dab_cdp_list(args):
    cmd = ["cdp_list"]
    if "port" in args:
        cmd.append(str(args["port"]))
    return run_dab(*cmd)


@tool("dab_cdp_eval", "Evaluate JavaScript via Chrome DevTools Protocol",
      {"port": {"type": "number"}, "expression": {"type": "string"}},
      ["port", "expression"])
def dab_cdp_eval(args):
    return run_dab("cdp_eval", args["port"], args["expression"])


# ── Menu & Process ───────────────────────────────────────────────────

@tool("dab_menu", "Navigate a window's menu bar (e.g. 'File->Save')",
      {"hwnd": {"type": "number"}, "path": {"type": "string", "description": "Menu path like 'File->Save'"}},
      ["hwnd", "path"])
def dab_menu(args):
    return run_dab("menu", args["hwnd"], args["path"])


@tool("dab_run", "Launch a process/command",
      {"command": {"type": "string"}}, ["command"])
def dab_run(args):
    return run_dab("run", args["command"])


@tool("dab_get_tooltip", "Read the currently visible tooltip text", {})
def dab_get_tooltip(args):
    return run_dab("get_tooltip")


# ═══════════════════════════════════════════════════════════════════════
#  VS CODE AUTOMATION TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("vscode_find", "Find VS Code windows, optionally filtered by title pattern",
      {"pattern": {"type": "string", "description": "Title pattern (optional)"}})
def vscode_find(args):
    cmd = ["find_vscode"]
    if args.get("pattern"):
        cmd.append(args["pattern"])
    return run_dab_vscode(*cmd)


@tool("vscode_new_window", "Open a new empty VS Code window", {})
def vscode_new_window(args):
    return run_dab_vscode("new_window")


@tool("vscode_open_project", "Open a folder/project in a new VS Code window",
      {"path": {"type": "string", "description": "Folder path to open"}},
      ["path"])
def vscode_open_project(args):
    return run_dab_vscode("open_project", args["path"])


@tool("vscode_open_file", "Open a file in the current VS Code window",
      {"path": {"type": "string"}}, ["path"])
def vscode_open_file(args):
    return run_dab_vscode("open_file", args["path"])


@tool("vscode_command_palette", "Execute a VS Code command via the command palette (Ctrl+Shift+P)",
      {"hwnd": {"type": "number"}, "command": {"type": "string", "description": "Command to type and execute"}},
      ["hwnd", "command"])
def vscode_command_palette(args):
    return run_dab_vscode("command_palette", args["hwnd"], args["command"])


@tool("vscode_terminal_run", "Type and execute a command in VS Code's integrated terminal",
      {"hwnd": {"type": "number"}, "command": {"type": "string"}},
      ["hwnd", "command"])
def vscode_terminal_run(args):
    return run_dab_vscode("terminal_run", args["hwnd"], args["command"])


@tool("vscode_launch_claude", "Launch Claude Code in a VS Code terminal",
      {"hwnd": {"type": "number", "description": "VS Code window handle"}},
      ["hwnd"])
def vscode_launch_claude(args):
    return run_dab_vscode("launch_claude", args["hwnd"])


@tool("vscode_close_window", "Close a VS Code window",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_close_window(args):
    return run_dab_vscode("close_window", args["hwnd"])


@tool("vscode_new_terminal", "Open a new terminal in VS Code",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_new_terminal(args):
    return run_dab_vscode("new_terminal", args["hwnd"])


@tool("vscode_toggle_terminal", "Toggle the terminal panel (Ctrl+`)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_toggle_terminal(args):
    return run_dab_vscode("toggle_terminal", args["hwnd"])


@tool("vscode_toggle_sidebar", "Toggle the sidebar (Ctrl+B)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_toggle_sidebar(args):
    return run_dab_vscode("toggle_sidebar", args["hwnd"])


@tool("vscode_split_editor", "Split the editor (Ctrl+\\)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_split_editor(args):
    return run_dab_vscode("split_editor", args["hwnd"])


@tool("vscode_goto_line", "Go to a specific line number (Ctrl+G)",
      {"hwnd": {"type": "number"}, "line": {"type": "number"}},
      ["hwnd", "line"])
def vscode_goto_line(args):
    return run_dab_vscode("goto_line", args["hwnd"], args["line"])


@tool("vscode_find_text", "Open find dialog with text (Ctrl+F)",
      {"hwnd": {"type": "number"}, "text": {"type": "string"}},
      ["hwnd", "text"])
def vscode_find_text(args):
    return run_dab_vscode("find_text", args["hwnd"], args["text"])


@tool("vscode_save", "Save the current file (Ctrl+S)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_save(args):
    return run_dab_vscode("save", args["hwnd"])


@tool("vscode_save_all", "Save all open files (Ctrl+K S)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_save_all(args):
    return run_dab_vscode("save_all", args["hwnd"])


@tool("vscode_close_tab", "Close the current tab (Ctrl+W)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_close_tab(args):
    return run_dab_vscode("close_tab", args["hwnd"])


@tool("vscode_next_tab", "Switch to next tab (Ctrl+Tab)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_next_tab(args):
    return run_dab_vscode("next_tab", args["hwnd"])


@tool("vscode_prev_tab", "Switch to previous tab (Ctrl+Shift+Tab)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_prev_tab(args):
    return run_dab_vscode("prev_tab", args["hwnd"])


@tool("vscode_quick_open", "Quick open a file by name (Ctrl+P)",
      {"hwnd": {"type": "number"}, "filename": {"type": "string"}},
      ["hwnd", "filename"])
def vscode_quick_open(args):
    return run_dab_vscode("quick_open", args["hwnd"], args["filename"])


@tool("vscode_ocr_read", "OCR the entire VS Code window",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_ocr_read(args):
    return run_dab_vscode("ocr_read", args["hwnd"])


@tool("vscode_ocr_terminal", "OCR just the terminal area of VS Code (bottom ~300px)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_ocr_terminal(args):
    return run_dab_vscode("ocr_terminal", args["hwnd"])


# ═══════════════════════════════════════════════════════════════════════
#  INSTANCE MANAGEMENT TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("list_instances", "List all active Claude Code instances being tracked", {})
def tool_list_instances(args):
    instances = db().list_instances()
    return {"status": "ok", "instances": instances, "count": len(instances)}


@tool("get_instance", "Get details of a specific Claude Code instance",
      {"instance_id": {"type": "string"}}, ["instance_id"])
def tool_get_instance(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": f"Instance {args['instance_id']} not found"}
    snapshot = db().get_latest_snapshot(args["instance_id"])
    instance["latest_snapshot"] = snapshot
    return {"status": "ok", "instance": instance}


@tool("create_instance",
      "Create a new Claude Code instance: opens VS Code for the project and launches Claude Code in its terminal. "
      "Optionally sends an initial instruction.",
      {"project_path": {"type": "string", "description": "Full path to the project folder"},
       "initial_instruction": {"type": "string", "description": "Optional first instruction to send"}},
      ["project_path"])
def tool_create_instance(args):
    project_path = args["project_path"]
    # Create DB record
    instance_id = db().create_instance(project_path)

    # Open VS Code window
    result = run_dab_vscode("open_project", project_path)
    if result.get("status") == "error":
        db().update_instance(instance_id, state="error")
        return {"status": "error", "msg": f"Failed to open VS Code: {result.get('msg', '')}",
                "instance_id": instance_id}

    # Wait for window to appear
    import time as _time
    _time.sleep(3)

    # Find the VS Code window
    project_name = os.path.basename(project_path.rstrip("/\\"))
    find_result = run_dab_vscode("find_vscode", project_name)
    windows = find_result.get("windows", [])
    if not windows:
        db().update_instance(instance_id, state="error")
        return {"status": "error", "msg": "VS Code window not found after opening project",
                "instance_id": instance_id}

    hwnd = windows[0].get("hwnd", 0)
    db().update_instance(instance_id, vscode_hwnd=hwnd, state="starting")

    # Launch Claude Code
    launch_result = run_dab_vscode("launch_claude", hwnd)
    if launch_result.get("status") == "error":
        db().update_instance(instance_id, state="error")
        return {"status": "error", "msg": f"Failed to launch Claude: {launch_result.get('msg', '')}",
                "instance_id": instance_id}

    _time.sleep(5)  # Wait for Claude Code to initialize

    # Send initial instruction if provided
    if args.get("initial_instruction"):
        db().queue_task(instance_id, args["initial_instruction"])
        # Type instruction via clipboard paste
        run_dab("focus", hwnd)
        _time.sleep(0.3)
        run_dab("clipboard_set", args["initial_instruction"])
        run_dab("send_keys", hwnd, "^v")
        _time.sleep(0.2)
        run_dab("send_keys", hwnd, "{ENTER}")
        db().update_instance(instance_id, state="working",
                             current_task=args["initial_instruction"])

    else:
        db().update_instance(instance_id, state="idle")

    return {"status": "ok", "instance_id": instance_id, "hwnd": hwnd,
            "project_name": project_name}


@tool("stop_instance", "Stop a Claude Code instance (sends /exit command)",
      {"instance_id": {"type": "string"}}, ["instance_id"])
def tool_stop_instance(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd = instance.get("vscode_hwnd")
    if hwnd:
        # Send /exit to Claude Code
        run_dab("focus", hwnd)
        import time as _time
        _time.sleep(0.3)
        run_dab("clipboard_set", "/exit")
        run_dab("send_keys", hwnd, "^v")
        _time.sleep(0.1)
        run_dab("send_keys", hwnd, "{ENTER}")

    db().update_instance(args["instance_id"], state="stopped")
    return {"status": "ok", "msg": f"Instance {args['instance_id']} stopped"}


@tool("send_to_instance",
      "Send an instruction/message to a specific Claude Code instance (types it into the terminal)",
      {"instance_id": {"type": "string"},
       "instruction": {"type": "string", "description": "The instruction to send"}},
      ["instance_id", "instruction"])
def tool_send_to_instance(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd = instance.get("vscode_hwnd")
    if not hwnd:
        return {"status": "error", "msg": "Instance has no VS Code window handle"}

    # Queue task and send via clipboard paste
    db().queue_task(args["instance_id"], args["instruction"])
    run_dab("focus", hwnd)
    import time as _time
    _time.sleep(0.3)
    run_dab("clipboard_set", args["instruction"])
    run_dab("send_keys", hwnd, "^v")
    _time.sleep(0.2)
    run_dab("send_keys", hwnd, "{ENTER}")

    db().update_instance(args["instance_id"], state="working",
                         current_task=args["instruction"],
                         last_checked=int(time.time() * 1000))

    return {"status": "ok", "msg": f"Instruction sent to instance {args['instance_id']}"}


@tool("read_instance_output",
      "Read the current terminal output of a Claude Code instance via OCR",
      {"instance_id": {"type": "string"}}, ["instance_id"])
def tool_read_instance_output(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd = instance.get("vscode_hwnd")
    if not hwnd:
        return {"status": "error", "msg": "No window handle"}

    ocr_result = run_dab_vscode("ocr_terminal", hwnd)
    text = ocr_result.get("text", ocr_result.get("raw_output", ""))

    # Infer state from OCR
    state = _infer_state(text)
    db().update_instance(args["instance_id"], last_output=text, state=state,
                         last_checked=int(time.time() * 1000))
    db().save_snapshot(args["instance_id"], text, state)

    return {"status": "ok", "terminal_text": text, "inferred_state": state}


def _infer_state(ocr_text: str) -> str:
    """Infer Claude Code instance state from OCR text."""
    if not ocr_text:
        return "unknown"
    text = ocr_text.strip()
    lines = text.split("\n")
    last_lines = "\n".join(lines[-5:]).lower() if lines else ""

    # Check for idle prompt (Claude Code shows > at end when waiting for input)
    if text.rstrip().endswith(">") or "> " in lines[-1] if lines else False:
        return "idle"

    # Check for permission/approval prompts
    approval_patterns = ["allow", "deny", "yes/no", "do you want", "permission", "approve"]
    if any(p in last_lines for p in approval_patterns):
        return "waiting_input"

    # Check for error indicators
    error_patterns = ["error:", "failed", "exception", "traceback"]
    if any(p in last_lines for p in error_patterns):
        return "error"

    # If there's recent text being generated, it's working
    return "working"


# ═══════════════════════════════════════════════════════════════════════
#  MAGICHAT COMMUNICATION TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("check_magichat_messages",
      "Check for unread messages from MagicHat (the user's phone). "
      "Returns messages that the user sent via the MagicHat app.",
      {})
def tool_check_magichat_messages(args):
    messages = db().get_unread_messages("incoming")
    return {"status": "ok", "messages": messages, "count": len(messages)}


@tool("send_magichat_update",
      "Send a message/update to the user's MagicHat phone app",
      {"message": {"type": "string", "description": "Message to send to MagicHat"},
       "instance_id": {"type": "string", "description": "Related instance ID (optional)"}},
      ["message"])
def tool_send_magichat_update(args):
    msg_id = db().queue_magichat_message(
        direction="outgoing",
        content=args["message"],
        sender="wizard",
        target_instance_id=args.get("instance_id")
    )
    return {"status": "ok", "msg_id": msg_id}


@tool("mark_messages_read",
      "Mark MagicHat messages as read/processed",
      {"message_ids": {"type": "array", "items": {"type": "integer"},
                       "description": "List of message IDs to mark as read"}},
      ["message_ids"])
def tool_mark_messages_read(args):
    db().mark_messages_read(args["message_ids"])
    return {"status": "ok"}


# ═══════════════════════════════════════════════════════════════════════
#  PROLOG REASONING ENGINE
# ═══════════════════════════════════════════════════════════════════════

try:
    import pytholog as pl
    _prolog_available = True
except ImportError:
    _prolog_available = False

_prolog_kbs = {}  # name -> KnowledgeBase


@tool("prolog_create_kb",
      "Create a Prolog knowledge base with facts and rules for logical reasoning. "
      "Use for: dependency analysis, security policy validation, task scheduling, "
      "build ordering, or any multi-step logical inference.",
      {"name": {"type": "string", "description": "Knowledge base name (e.g., 'build_deps', 'security_rules')"},
       "rules": {"type": "array", "items": {"type": "string"},
                 "description": "Prolog facts/rules. Examples: 'parent(tom,bob)', 'ancestor(X,Y) :- parent(X,Y)'"}},
      ["name", "rules"])
def tool_prolog_create_kb(args):
    if not _prolog_available:
        return {"error": "pytholog not installed. Run: pip install pytholog"}
    name = args["name"]
    rules = args["rules"]
    kb = pl.KnowledgeBase(name)
    kb(rules)
    _prolog_kbs[name] = kb
    return {"status": "ok", "name": name, "facts_loaded": len(rules)}


@tool("prolog_query",
      "Query a Prolog knowledge base for logical inference. "
      "Returns variable bindings that satisfy the query.",
      {"name": {"type": "string", "description": "Knowledge base name"},
       "query": {"type": "string", "description": "Prolog query, e.g. 'ancestor(tom, X)'"}},
      ["name", "query"])
def tool_prolog_query(args):
    if not _prolog_available:
        return {"error": "pytholog not installed. Run: pip install pytholog"}
    name = args["name"]
    kb = _prolog_kbs.get(name)
    if not kb:
        return {"error": f"Knowledge base '{name}' not found. Create it first with prolog_create_kb."}
    try:
        result = kb.query(pl.Expr(args["query"]))
        # Filter pytholog quirks
        if isinstance(result, list):
            result = [r for r in result if r != 'No']
            if not result:
                result = [{"answer": "No (no matching facts/rules)"}]
        return {"status": "ok", "query": args["query"], "results": result}
    except Exception as e:
        return {"error": f"Query failed: {str(e)}"}


@tool("prolog_add_facts",
      "Add facts or rules to an existing Prolog knowledge base.",
      {"name": {"type": "string", "description": "Knowledge base name"},
       "rules": {"type": "array", "items": {"type": "string"},
                 "description": "Additional facts/rules to add"}},
      ["name", "rules"])
def tool_prolog_add_facts(args):
    if not _prolog_available:
        return {"error": "pytholog not installed. Run: pip install pytholog"}
    name = args["name"]
    kb = _prolog_kbs.get(name)
    if not kb:
        return {"error": f"Knowledge base '{name}' not found."}
    kb(args["rules"])
    return {"status": "ok", "added": len(args["rules"])}


@tool("prolog_list_kbs",
      "List all active Prolog knowledge bases.",
      {})
def tool_prolog_list_kbs(args):
    return {"status": "ok", "knowledge_bases": list(_prolog_kbs.keys()),
            "count": len(_prolog_kbs)}


# ═══════════════════════════════════════════════════════════════════════
#  COGNITIVE TOOLS — Memory, Context, Anti-Patterns, Reflection
# ═══════════════════════════════════════════════════════════════════════

@tool("save_memory",
      "Save a structured memory (episodic/semantic/procedural/associative). "
      "Use after fixing bugs, learning patterns, or discovering important facts.",
      {"memory_type": {"type": "string", "enum": ["episodic", "semantic", "procedural", "associative"],
                       "description": "Type: episodic (what happened), semantic (facts), procedural (how-to), associative (links)"},
       "title": {"type": "string", "description": "Short title for the memory"},
       "content": {"type": "string", "description": "Full content of the memory"},
       "category": {"type": "string", "description": "Domain: build, security, ui, instance, communication, debugging"},
       "keywords": {"type": "string", "description": "Comma-separated keywords for search"},
       "confidence": {"type": "number", "description": "Confidence 0.0-1.0 (default 0.8)"},
       "project_scope": {"type": "string", "description": "Project name or null for global"}},
      ["memory_type", "title", "content"])
def tool_save_memory(args):
    mem_id = db().save_memory(
        memory_type=args["memory_type"],
        title=args["title"],
        content=args["content"],
        category=args.get("category"),
        keywords=args.get("keywords"),
        confidence=args.get("confidence", 0.8),
        project_scope=args.get("project_scope")
    )
    return {"status": "ok", "memory_id": mem_id}


@tool("recall_memories",
      "Search structured memories by query, type, and category. "
      "Returns ranked results with recency weighting.",
      {"query": {"type": "string", "description": "Search query (searches title, content, keywords)"},
       "memory_type": {"type": "string", "enum": ["episodic", "semantic", "procedural", "associative"],
                       "description": "Filter by memory type"},
       "category": {"type": "string", "description": "Filter by category"},
       "max_results": {"type": "number", "description": "Max results (default 10)"}},
      [])
def tool_recall_memories(args):
    memories = db().recall_memories(
        query=args.get("query"),
        memory_type=args.get("memory_type"),
        category=args.get("category"),
        max_results=int(args.get("max_results", 10))
    )
    return {"status": "ok", "memories": memories, "count": len(memories)}


@tool("validate_memory",
      "Mark a memory as still valid (resets decay clock). "
      "Use when you confirm a memory is still accurate.",
      {"memory_id": {"type": "number", "description": "ID of the memory to validate"}},
      ["memory_id"])
def tool_validate_memory(args):
    db().validate_memory(int(args["memory_id"]))
    return {"status": "ok"}


@tool("link_memories",
      "Create an associative link between two memories. "
      "Relationships: caused_by, fixed_with, similar_to, depends_on, applies_to",
      {"id1": {"type": "number", "description": "First memory ID"},
       "id2": {"type": "number", "description": "Second memory ID"},
       "relationship": {"type": "string", "description": "Relationship type"}},
      ["id1", "id2", "relationship"])
def tool_link_memories(args):
    db().link_memories(int(args["id1"]), int(args["id2"]), args["relationship"])
    return {"status": "ok"}


@tool("memory_stats",
      "Get overview of structured memory: counts by type, category, and freshness.",
      {})
def tool_memory_stats(args):
    stats = db().memory_stats()
    return {"status": "ok", **stats}


@tool("prepare_context",
      "Prepare ranked context for a task. Scores memories by relevance to the task description. "
      "Call this at the start of complex tasks to get a focused briefing.",
      {"task_description": {"type": "string", "description": "What you're about to do"},
       "domain": {"type": "string", "description": "Domain: build, security, ui, instance, communication, debugging"}},
      ["task_description"])
def tool_prepare_context(args):
    task = args["task_description"]
    domain = args.get("domain")

    # 1. Recall relevant memories
    memories = db().recall_memories(query=task, max_results=5)
    if domain:
        domain_memories = db().recall_memories(category=domain, max_results=3)
        # Deduplicate
        seen_ids = {m["id"] for m in memories}
        for m in domain_memories:
            if m["id"] not in seen_ids:
                memories.append(m)

    # 2. Recall procedural memories (how-to patterns)
    procedures = db().recall_memories(
        query=task, memory_type="procedural", max_results=3)

    # 3. Recall episodic memories (past similar situations)
    episodes = db().recall_memories(
        query=task, memory_type="episodic", max_results=3)

    # 4. Check for anti-patterns
    antipatterns = db().recall_memories(
        category="antipattern", max_results=5)

    # 5. Build briefing
    briefing = {
        "relevant_memories": [{"title": m["title"], "content": m["content"][:200],
                               "type": m["memory_type"], "confidence": m["confidence"]}
                              for m in memories],
        "procedures": [{"title": m["title"], "content": m["content"][:200]}
                       for m in procedures],
        "past_episodes": [{"title": m["title"], "content": m["content"][:200]}
                          for m in episodes],
        "warnings": [{"title": m["title"], "content": m["content"][:200]}
                     for m in antipatterns],
        "total_memories_searched": len(memories) + len(procedures) + len(episodes),
    }

    return {"status": "ok", "briefing": briefing}


@tool("check_antipatterns",
      "Check a proposed action against known anti-patterns. "
      "Returns warnings if the action matches known-bad patterns.",
      {"proposed_action": {"type": "string", "description": "What you plan to do"},
       "lines_changed": {"type": "number", "description": "Approximate lines being changed"},
       "is_retry": {"type": "boolean", "description": "Is this a retry of a previous attempt?"},
       "modifies_config": {"type": "boolean", "description": "Does this modify build/tool config?"}},
      ["proposed_action"])
def tool_check_antipatterns(args):
    warnings = []
    action = args["proposed_action"].lower()
    lines = args.get("lines_changed", 0)
    is_retry = args.get("is_retry", False)
    modifies_config = args.get("modifies_config", False)

    # Check large rewrite
    if lines and lines > 50:
        warnings.append({
            "pattern": "large_rewrite",
            "severity": "high",
            "message": f"Changing {lines} lines at once. Break into incremental steps and verify each.",
            "suggestion": "Use bridge approach: change <50 lines, test, then proceed."
        })

    # Check retry same fix
    if is_retry:
        warnings.append({
            "pattern": "retry_same_fix",
            "severity": "high",
            "message": "This is a retry of a previous attempt. Try a fundamentally different approach.",
            "suggestion": "List all approaches tried, identify root cause, try something new."
        })

    # Check tool workaround
    if modifies_config and any(word in action for word in
                               ["workaround", "hack", "override", "force", "skip"]):
        warnings.append({
            "pattern": "tool_workaround",
            "severity": "medium",
            "message": "This looks like a tool workaround. Consider upgrading the tool instead.",
            "suggestion": "Try: pip install X --upgrade, or update the tool version directly."
        })

    # Check scope creep keywords
    if any(phrase in action for phrase in
           ["while we're at it", "also refactor", "clean up", "improve",
            "add comments", "add docstrings", "add type hints"]):
        warnings.append({
            "pattern": "scope_creep",
            "severity": "medium",
            "message": "This may be scope creep. Re-read the original request.",
            "suggestion": "Only do what was asked. Save improvements for a separate task."
        })

    # Check for re-research
    if any(word in action for word in ["explore", "search", "investigate", "understand"]):
        # Extract content words (skip stop words and action verbs)
        stop_words = {"the", "a", "an", "is", "to", "and", "or", "in", "for", "of",
                      "investigate", "explore", "search", "understand", "check", "look",
                      "find", "about", "how", "what", "why", "issues", "problems"}
        content_words = [w for w in action.split() if w.lower() not in stop_words]
        search_query = " ".join(content_words) if content_words else args["proposed_action"]
        memories = db().recall_memories(query=search_query, max_results=1)
        if memories:
            warnings.append({
                "pattern": "re_research",
                "severity": "low",
                "message": f"Memory already exists about this: '{memories[0]['title']}'. Read it first.",
                "suggestion": "Check recall_memories before exploring."
            })

    safe = len(warnings) == 0
    return {
        "status": "ok",
        "safe_to_proceed": safe,
        "warnings": warnings,
        "warning_count": len(warnings)
    }


@tool("reflect",
      "Reflect on progress toward a goal. Detects drift, circular reasoning, and stalled progress. "
      "Call this after significant actions to stay on track.",
      {"goal": {"type": "string", "description": "The original user request / goal"},
       "actions_taken": {"type": "string", "description": "Summary of actions taken so far"},
       "current_state": {"type": "string", "description": "Current state / what just happened"},
       "attempts_on_current_step": {"type": "number", "description": "How many times you've tried the current step"}},
      ["goal", "current_state"])
def tool_reflect(args):
    goal = args["goal"]
    current = args["current_state"]
    attempts = args.get("attempts_on_current_step", 1)

    result = {
        "on_track": True,
        "circular_detected": False,
        "recommendations": []
    }

    # Check for circular reasoning
    if attempts >= 3:
        result["circular_detected"] = True
        result["on_track"] = False
        result["recommendations"].append(
            "CIRCULAR REASONING DETECTED: You've tried this step 3+ times. "
            "List all approaches, identify root cause, try fundamentally different approach. "
            "If stuck, ask the user."
        )

    # Check for keywords suggesting problems
    problem_keywords = ["error", "failed", "broken", "crash", "bug", "wrong"]
    if any(kw in current.lower() for kw in problem_keywords):
        result["recommendations"].append(
            "Problems detected in current state. Before retrying, ensure you understand the root cause."
        )

    # Check if current state matches goal
    # (Simple heuristic: if goal words don't appear in current state, might be drifting)
    goal_words = set(goal.lower().split()) - {"the", "a", "an", "is", "to", "and", "or", "in", "for"}
    current_words = set(current.lower().split())
    overlap = goal_words & current_words
    if len(overlap) < len(goal_words) * 0.2 and len(goal_words) > 3:
        result["recommendations"].append(
            f"Possible GOAL DRIFT: Original request mentioned concepts not in current state. "
            f"Re-read the original request and verify you're still working toward it."
        )

    # Save this reflection as episodic memory if there are issues
    if not result["on_track"] or result["circular_detected"]:
        db().save_memory(
            memory_type="episodic",
            title=f"Reflection: issues detected while working on '{goal[:50]}'",
            content=f"Goal: {goal}\nState: {current}\nIssues: {'; '.join(result['recommendations'])}",
            category="debugging",
            keywords="reflection,stuck,circular",
            confidence=0.7,
            source="auto"
        )

    return {"status": "ok", **result}


@tool("confidence_check",
      "Rate confidence before a risky action. Returns confidence level and concerns.",
      {"action": {"type": "string", "description": "The action you're about to take"},
       "have_read_target": {"type": "boolean", "description": "Have you read the file/resource you're modifying?"},
       "similar_failed_before": {"type": "boolean", "description": "Has a similar action failed before?"},
       "dependencies_clear": {"type": "boolean", "description": "Are all dependencies/prerequisites clear?"}},
      ["action"])
def tool_confidence_check(args):
    score = 0.8  # Base confidence
    concerns = []

    if not args.get("have_read_target", True):
        score -= 0.3
        concerns.append("Haven't read the target file — read it first")

    if args.get("similar_failed_before", False):
        score -= 0.25
        concerns.append("Similar action failed before — try different approach")

    if not args.get("dependencies_clear", True):
        score -= 0.2
        concerns.append("Dependencies unclear — verify prerequisites")

    # Check memory for past failures on this topic
    # Extract content words for better matching
    stop_words = {"the", "a", "an", "is", "to", "and", "or", "in", "for", "of",
                  "edit", "modify", "change", "update", "add", "remove", "fix"}
    action_words = [w for w in args["action"].lower().split() if w not in stop_words]
    search_query = " ".join(action_words) if action_words else args["action"]
    memories = db().recall_memories(
        query=search_query, memory_type="episodic", max_results=2)
    for m in memories:
        if any(kw in m.get("content", "").lower()
               for kw in ["failed", "error", "wrong", "broke"]):
            score -= 0.15
            concerns.append(f"Past issue found: {m['title']}")

    score = max(0.0, min(1.0, score))
    level = "HIGH" if score >= 0.8 else "MEDIUM" if score >= 0.5 else "LOW"

    result = {
        "confidence": round(score, 2),
        "level": level,
        "concerns": concerns,
        "recommendation": (
            "Proceed normally" if level == "HIGH"
            else "Proceed with caution, state assumptions" if level == "MEDIUM"
            else "STOP — address concerns before proceeding"
        )
    }

    return {"status": "ok", **result}


# ═══════════════════════════════════════════════════════════════════════
#  KNOWLEDGE GRAPH TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("traverse_knowledge_graph",
      "Traverse the knowledge graph from a memory node, following associative links. "
      "Returns connected nodes and edges up to a given depth. Use to discover related knowledge.",
      {"start_id": {"type": "number", "description": "Starting memory ID"},
       "depth": {"type": "number", "description": "Max traversal depth (default 2)"}},
      ["start_id"])
def tool_traverse_graph(args):
    result = db().traverse_knowledge_graph(
        int(args["start_id"]),
        int(args.get("depth", 2))
    )
    return {"status": "ok", **result}


@tool("cross_project_search",
      "Search memories across ALL projects — both global and project-scoped. "
      "Use when a problem might have been solved in another project.",
      {"query": {"type": "string", "description": "Search query"},
       "max_results": {"type": "number", "description": "Max results (default 10)"}},
      ["query"])
def tool_cross_project_search(args):
    results = db().cross_project_search(
        args["query"],
        int(args.get("max_results", 10))
    )
    return {"status": "ok", "results": results, "count": len(results)}


# ═══════════════════════════════════════════════════════════════════════
#  MCP PROTOCOL HANDLER
# ═══════════════════════════════════════════════════════════════════════

def handle_initialize(request_id, params):
    """Handle MCP initialize request."""
    respond(request_id, {
        "protocolVersion": "2024-11-05",
        "capabilities": {
            "tools": {}
        },
        "serverInfo": {
            "name": "wizard-erasmus",
            "version": "1.0.0"
        }
    })


def handle_tools_list(request_id, params):
    """Handle tools/list request."""
    tool_list = []
    for t in TOOLS:
        tool_list.append({
            "name": t["name"],
            "description": t["description"],
            "inputSchema": t["inputSchema"]
        })
    respond(request_id, {"tools": tool_list})


def handle_tools_call(request_id, params):
    """Handle tools/call request."""
    tool_name = params.get("name", "")
    tool_args = params.get("arguments", {})

    # Find the tool handler
    handler = None
    for t in TOOLS:
        if t["name"] == tool_name:
            handler = t["handler"]
            break

    if not handler:
        respond(request_id, {
            "content": [{"type": "text", "text": json.dumps({"error": f"Unknown tool: {tool_name}"})}],
            "isError": True
        })
        return

    try:
        result = handler(tool_args)
        respond(request_id, {
            "content": [{"type": "text", "text": json.dumps(result, default=str)}]
        })
    except Exception as e:
        respond(request_id, {
            "content": [{"type": "text", "text": json.dumps({"error": str(e)})}],
            "isError": True
        })


def main():
    """Main MCP server loop."""
    _log("main() called")
    # Ensure DB is initialized
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    _log(f"sys.path[0]={sys.path[0]}")
    try:
        db()
        _log(f"DB initialized, {len(TOOLS)} tools registered")
    except Exception as e:
        _log(f"DB init FAILED: {e}")
        raise

    _log("Entering message loop, waiting for stdin...")
    while True:
        try:
            msg = read_message()
            if not msg:
                _log("Empty message, continuing")
                continue

            method = msg.get("method", "")
            request_id = msg.get("id")
            params = msg.get("params", {})
            _log(f"Got method={method} id={request_id}")

            if method == "initialize":
                handle_initialize(request_id, params)
                _log("Sent initialize response")
            elif method == "notifications/initialized":
                _log("Got initialized notification")
            elif method == "tools/list":
                handle_tools_list(request_id, params)
                _log(f"Sent tools/list with {len(TOOLS)} tools")
            elif method == "tools/call":
                handle_tools_call(request_id, params)
            elif method == "ping":
                respond(request_id, {})
                _log("Sent pong")
            else:
                _log(f"Unknown method: {method}")
                if request_id is not None:
                    respond_error(request_id, -32601, f"Method not found: {method}")

        except KeyboardInterrupt:
            _log("KeyboardInterrupt, exiting")
            break
        except Exception as e:
            _log(f"ERROR in loop: {e}")
            sys.stderr.write(f"MCP server error: {e}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()
