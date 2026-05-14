"""
DAB Inline — In-process DAB command execution for the Wizard MCP server.

Eliminates ~300-700ms subprocess overhead per call by importing dab.py
as a module and calling cmd_* functions directly.

Performance comparison (per call):
    Subprocess: ~300-700ms (Python startup + imports + DPI init + JSON round-trip)
    Inline:     ~0-5ms overhead (direct function call, dict capture, no JSON encode/decode)

Drop-in replacements:
    run_dab_inline(*args, timeout=30)        -> replaces run_dab()
    run_dab_vscode_inline(*args, timeout=30) -> replaces run_dab_vscode()
"""

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time

# ── Paths ──────────────────────────────────────────────────────────────

_AUTOMATION_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "automation", "python"
))
_DAB_PATH = os.path.join(_AUTOMATION_DIR, "dab.py")
_DAB_VSCODE_PATH = os.path.join(_AUTOMATION_DIR, "dab_vscode.py")

# ── Module state (lazy-init, thread-safe) ──────────────────────────────

_dab = None              # Imported dab module
_dab_commands = None      # {name: (func, nargs)}
_dab_vscode = None        # Imported dab_vscode module
_vscode_commands = None   # {name: (func, nargs)}
_init_lock = threading.Lock()
_call_lock = threading.Lock()  # DAB commands share cursor/keyboard — serialize them


def _load_module(name, path):
    """Import a Python file as a named module without polluting sys.modules."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _init_dab():
    """Import dab.py and build command table. Called once, lazily."""
    global _dab, _dab_commands

    if _dab is not None:
        return True

    with _init_lock:
        if _dab is not None:
            return True
        try:
            # Ensure automation dir is importable (for pywinauto etc.)
            if _AUTOMATION_DIR not in sys.path:
                sys.path.insert(0, _AUTOMATION_DIR)

            _dab = _load_module("_wizard_dab", _DAB_PATH)

            _dab_commands = {
                # Window discovery
                "list_windows":     (_dab.cmd_list_windows, 0),
                "find_window":      (_dab.cmd_find_window, 1),
                "wait_window":      (_dab.cmd_wait_window, [1, 2]),
                # Window management
                "focus":            (_dab.cmd_focus, 1),
                "get_window_rect":  (_dab.cmd_get_window_rect, 1),
                "prepare_window":   (_dab.cmd_prepare_window, [1, 6]),
                "minimize":         (_dab.cmd_minimize, 1),
                "maximize":         (_dab.cmd_maximize, 1),
                "restore":          (_dab.cmd_restore, 1),
                "screenshot":       (_dab.cmd_screenshot, 2),
                # Mouse (window-relative)
                "click":            (_dab.cmd_click, 3),
                "right_click":      (_dab.cmd_right_click, 3),
                "double_click":     (_dab.cmd_double_click, 3),
                "move":             (_dab.cmd_move, 3),
                "drag":             (_dab.cmd_drag, 5),
                "scroll":           (_dab.cmd_scroll, 4),
                "hscroll":          (_dab.cmd_hscroll, 4),
                # Mouse (absolute screen coords)
                "abs_click":        (_dab.cmd_abs_click, 2),
                "abs_right_click":  (_dab.cmd_abs_right_click, 2),
                "abs_move":         (_dab.cmd_abs_move, 2),
                # Keyboard
                "send_keys":        (_dab.cmd_send_keys, [2, 3]),
                "type_text":        (_dab.cmd_type_text, [2, 3]),
                # Cursor & clipboard
                "get_cursor":       (_dab.cmd_get_cursor, 0),
                "clipboard_get":    (_dab.cmd_clipboard_get, 0),
                "clipboard_set":    (_dab.cmd_clipboard_set, 1),
                # UI element tree
                "tree":             (_dab.cmd_tree, [1, 2]),
                "find_element":     (_dab.cmd_find_element, 2),
                "click_element":    (_dab.cmd_click_element, 2),
                # Background actions (no focus stealing)
                "bg_click":         (_dab.cmd_bg_click, 3),
                "bg_right_click":   (_dab.cmd_bg_right_click, 3),
                "bg_double_click":  (_dab.cmd_bg_double_click, 3),
                "post_keys":        (_dab.cmd_post_keys, 2),
                "post_click":       (_dab.cmd_post_click, 3),
                "post_right_click": (_dab.cmd_post_right_click, 3),
                # Webview/Chromium helpers
                "child_windows":    (_dab.cmd_child_windows, 1),
                "find_child":       (_dab.cmd_find_child, 2),
                # Tooltip
                "get_tooltip":      (_dab.cmd_get_tooltip, 0),
                # Window inspection
                "window_at":        (_dab.cmd_window_at, 2),
                "verify_target":    (_dab.cmd_verify_target, [1, 3]),
                "wait_idle":        (_dab.cmd_wait_idle, [1, 2]),
                "get_pixel":        (_dab.cmd_get_pixel, 3),
                # Background text
                "post_text":        (_dab.cmd_post_text, 2),
                # Element waiting
                "wait_element":     (_dab.cmd_wait_element, [2, 3]),
                # OCR
                "ocr":              (_dab.cmd_ocr, [1, 5]),
                "ocr_click":        (_dab.cmd_ocr_click, 2),
                "screen_map":       (_dab.cmd_screen_map, [1, 2]),
                "capture_burst":    (_dab.cmd_capture_burst, [2, 4]),
                # Image matching
                "find_image":       (_dab.cmd_find_image, [2, 3]),
                "click_image":      (_dab.cmd_click_image, [2, 3]),
                "locate_visual":    (_dab.cmd_locate_visual, [1, 4]),
                "element_map":      (_dab.cmd_element_map, [1, 4]),
                # Chrome DevTools Protocol
                "cdp_list":         (_dab.cmd_cdp_list, [0, 1]),
                "cdp_eval":         (_dab.cmd_cdp_eval, 2),
                "cdp_click":        (_dab.cmd_cdp_click, 2),
                "cdp_text":         (_dab.cmd_cdp_text, 2),
                "cdp_elements":     (_dab.cmd_cdp_elements, [1, 2]),
                "cdp_page_text":    (_dab.cmd_cdp_page_text, [1, 2]),
                "cdp_html":         (_dab.cmd_cdp_html, [1, 2]),
                # Menu & process
                "menu":             (_dab.cmd_menu, 2),
                "run":              (_dab.cmd_run, 1),
            }
            return True
        except Exception as e:
            _dab_commands = None
            _dab = None
            # Log but don't crash — caller falls back to subprocess
            sys.stderr.write(f"[dab_inline] init failed: {e}\n")
            return False


def _init_dab_vscode():
    """Import dab_vscode.py and build command table. Called once, lazily."""
    global _dab_vscode, _vscode_commands

    if _dab_vscode is not None:
        return True

    # dab_vscode depends on dab being initialized (for its internal dab() calls)
    if not _init_dab():
        return False

    with _init_lock:
        if _dab_vscode is not None:
            return True
        try:
            _dab_vscode = _load_module("_wizard_dab_vscode", _DAB_VSCODE_PATH)

            # Patch dab_vscode's internal dab() to use inline calls instead of
            # spawning yet another subprocess. This is the big win for vscode
            # commands — e.g. terminal_run calls dab() 5-6 times internally.
            _dab_vscode.dab = _inline_dab_for_vscode

            _vscode_commands = {
                "new_window":       (_dab_vscode.cmd_new_window, 0),
                "open_project":     (_dab_vscode.cmd_open_project, 1),
                "open_file":        (_dab_vscode.cmd_open_file, 1),
                "command_palette":  (_dab_vscode.cmd_command_palette, 2),
                "terminal_run":     (_dab_vscode.cmd_terminal_run, 2),
                "launch_claude":    (_dab_vscode.cmd_launch_claude, 1),
                "launch_agent":     (_dab_vscode.cmd_launch_agent, 2),
                "find_vscode":      (_dab_vscode.cmd_find_vscode, [0, 1]),
                "close_window":     (_dab_vscode.cmd_close_window, 1),
                "new_terminal":     (_dab_vscode.cmd_new_terminal, 1),
                "toggle_terminal":  (_dab_vscode.cmd_toggle_terminal, 1),
                "toggle_sidebar":   (_dab_vscode.cmd_toggle_sidebar, 1),
                "split_editor":     (_dab_vscode.cmd_split_editor, 1),
                "goto_line":        (_dab_vscode.cmd_goto_line, 2),
                "find_text":        (_dab_vscode.cmd_find_text, 2),
                "save":             (_dab_vscode.cmd_save, 1),
                "save_all":         (_dab_vscode.cmd_save_all, 1),
                "close_tab":        (_dab_vscode.cmd_close_tab, 1),
                "next_tab":         (_dab_vscode.cmd_next_tab, 1),
                "prev_tab":         (_dab_vscode.cmd_prev_tab, 1),
                "quick_open":       (_dab_vscode.cmd_quick_open, 2),
                "ocr_read":         (_dab_vscode.cmd_ocr_read, 1),
                "ocr_terminal":     (_dab_vscode.cmd_ocr_terminal, 1),
                "scroll_editor":    (_dab_vscode.cmd_scroll_editor, 2),
                "scroll_at":        (_dab_vscode.cmd_scroll_at, 4),
            }
            return True
        except Exception as e:
            _vscode_commands = None
            _dab_vscode = None
            sys.stderr.write(f"[dab_inline] vscode init failed: {e}\n")
            return False


def _inline_dab_for_vscode(*args, timeout=15):
    """Replacement for dab_vscode.dab() — calls dab.py inline instead of subprocess.

    dab_vscode's internal dab() returns parsed JSON dict (or None).
    We replicate that interface using the already-loaded dab module.
    """
    if not args or _dab is None:
        return None

    cmd = str(args[0])
    cmd_args = [str(a) for a in args[1:]]

    if cmd not in _dab_commands:
        return {"error": f"Unknown command: {cmd}"}

    func, nargs = _dab_commands[cmd]

    # Validate and trim args
    if isinstance(nargs, list):
        if len(cmd_args) < nargs[0]:
            return None
        call_args = cmd_args[:nargs[-1]]
    else:
        if len(cmd_args) < nargs:
            return None
        call_args = cmd_args[:nargs]

    # Call with j() capture (no lock — vscode commands already hold the outer lock)
    return _capture_j_call(_dab, func, call_args)


# ── Core execution: j() capture ───────────────────────────────────────

def _capture_j_call(module, func, call_args):
    """Call a cmd_* function, capturing its j() output as a dict.

    dab.py's cmd_* functions emit results via j(obj) which normally
    writes JSON to stdout. We temporarily replace j() with a list
    append to get the dict directly — no JSON serialization overhead.
    """
    results = []
    original_j = module.j

    module.j = results.append
    try:
        func(*call_args)
    except SystemExit:
        # Some error paths (e.g. _require_pywinauto) call sys.exit(1)
        # after calling j() with an error dict — result is already captured
        pass
    except Exception as e:
        module.j = original_j
        return {"status": "error", "msg": str(e)}
    finally:
        module.j = original_j

    return results[-1] if results else {"status": "ok"}


def _validate_args(cmd, cmd_args, nargs):
    """Validate argument count. Returns (trimmed_args, error_dict_or_None)."""
    if isinstance(nargs, list):
        if len(cmd_args) < nargs[0]:
            return None, {"status": "error",
                          "msg": f"{cmd} requires {nargs[0]}-{nargs[-1]} args, got {len(cmd_args)}"}
        return cmd_args[:nargs[-1]], None
    else:
        if len(cmd_args) < nargs:
            return None, {"status": "error",
                          "msg": f"{cmd} requires {nargs} args, got {len(cmd_args)}"}
        return cmd_args[:nargs], None


# ── Public API ─────────────────────────────────────────────────────────

def run_dab_inline(*args, timeout=30) -> dict:
    """Run a DAB command in-process. Drop-in replacement for run_dab().

    Returns dict with JSON result, same format as subprocess version.
    Falls back to subprocess automatically if inline init fails.
    """
    if not args:
        return {"status": "error", "msg": "No command specified"}

    if not _init_dab():
        return _run_subprocess(_DAB_PATH, *args, timeout=timeout)

    cmd = str(args[0])
    cmd_args = [str(a) for a in args[1:]]

    if cmd not in _dab_commands:
        return {"status": "error", "msg": f"Unknown command: {cmd}",
                "available": sorted(_dab_commands.keys())}

    func, nargs = _dab_commands[cmd]
    call_args, err = _validate_args(cmd, cmd_args, nargs)
    if err:
        return err

    with _call_lock:
        try:
            return _capture_j_call(_dab, func, call_args)
        except Exception as e:
            return {"status": "error", "msg": str(e)}


def run_dab_vscode_inline(*args, timeout=30) -> dict:
    """Run a DAB VS Code command in-process. Drop-in replacement for run_dab_vscode().

    Eliminates TWO layers of subprocess overhead:
    1. MCP server -> dab_vscode.py subprocess
    2. dab_vscode.py -> dab.py subprocess (each vscode cmd makes 1-6 dab calls)
    """
    if not args:
        return {"status": "error", "msg": "No command specified"}

    if not _init_dab_vscode():
        return _run_subprocess(_DAB_VSCODE_PATH, *args, timeout=timeout)

    cmd = str(args[0])
    cmd_args = [str(a) for a in args[1:]]

    if cmd not in _vscode_commands:
        return {"status": "error", "msg": f"Unknown command: {cmd}",
                "available": sorted(_vscode_commands.keys())}

    func, nargs = _vscode_commands[cmd]
    call_args, err = _validate_args(cmd, cmd_args, nargs)
    if err:
        return err

    with _call_lock:
        try:
            return _capture_j_call(_dab_vscode, func, call_args)
        except Exception as e:
            return {"status": "error", "msg": str(e)}


# ── Subprocess fallback ────────────────────────────────────────────────

def _run_subprocess(script_path, *args, timeout=30) -> dict:
    """Fallback: run DAB as subprocess (original behavior)."""
    try:
        result = subprocess.run(
            [sys.executable, script_path, *[str(a) for a in args]],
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
