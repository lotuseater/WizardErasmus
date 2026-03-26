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

# ── MCP protocol implementation (stdio JSON-RPC) ────────────────────

def read_message() -> dict:
    """Read a JSON-RPC message from stdin (Content-Length framing)."""
    headers = {}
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
    """Write a JSON-RPC message to stdout (Content-Length framing)."""
    body = json.dumps(msg).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("utf-8")
    sys.stdout.buffer.write(header + body)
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
        import wizard_db as _db_module
        _db = _db_module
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
    # Ensure DB is initialized
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    db()

    while True:
        try:
            msg = read_message()
            if not msg:
                continue

            method = msg.get("method", "")
            request_id = msg.get("id")
            params = msg.get("params", {})

            if method == "initialize":
                handle_initialize(request_id, params)
            elif method == "notifications/initialized":
                pass  # No response needed for notifications
            elif method == "tools/list":
                handle_tools_list(request_id, params)
            elif method == "tools/call":
                handle_tools_call(request_id, params)
            elif method == "ping":
                respond(request_id, {})
            else:
                if request_id is not None:
                    respond_error(request_id, -32601, f"Method not found: {method}")

        except KeyboardInterrupt:
            break
        except Exception as e:
            sys.stderr.write(f"MCP server error: {e}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()
