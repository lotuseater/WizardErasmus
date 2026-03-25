#!/usr/bin/env python3
"""
Desktop Automation Bridge (DAB)
===============================
Simulate real user actions on any Windows application.
Uses SendInput (OS-level input injection) — works with native UI, webviews, games.

Usage:
    python dab.py <command> [args...]

Window Discovery:
    list_windows                    — List all visible top-level windows
    find_window <title_regex>       — Find window by title pattern
    wait_window <title_regex> [timeout_s]  — Wait for window to appear

Window Management:
    focus <hwnd>                    — Bring window to foreground
    screenshot <hwnd> <path>        — Capture window to PNG
    get_window_rect <hwnd>          — Get window position and size
    minimize <hwnd>                 — Minimize window
    maximize <hwnd>                 — Maximize window
    restore <hwnd>                  — Restore window from min/max

Mouse Actions (coordinates relative to window top-left):
    click <hwnd> <x> <y>           — Left-click at position
    right_click <hwnd> <x> <y>     — Right-click at position
    double_click <hwnd> <x> <y>    — Double-click at position
    move <hwnd> <x> <y>            — Move cursor to position (no click)
    drag <hwnd> <x1> <y1> <x2> <y2> — Drag from (x1,y1) to (x2,y2)
    scroll <hwnd> <x> <y> <amount> — Scroll wheel at position (+up/-down)
    hscroll <hwnd> <x> <y> <amount> — Horizontal scroll (+right/-left)

Mouse Actions (absolute screen coordinates — for webview/Chromium):
    abs_click <x> <y>              — Left-click at screen coordinates
    abs_right_click <x> <y>        — Right-click at screen coordinates
    abs_move <x> <y>               — Move cursor to screen coordinates

Keyboard:
    send_keys <hwnd> <keys>        — Keystrokes (pywinauto syntax: ^c %{F4} {ENTER})
    type_text <hwnd> <text>        — Type literal text (handles special chars)

Cursor & Clipboard:
    get_cursor                      — Get current cursor position
    clipboard_get                   — Get clipboard text content
    clipboard_set <text>            — Set clipboard text content

UI Element Tree (native controls only):
    tree <hwnd> [depth]             — Dump UI element tree
    find_element <hwnd> <name>      — Find elements by name/text regex
    click_element <hwnd> <name>     — Find and click element by name

Background Actions (NO focus stealing — uses PostMessage):
    bg_click <hwnd> <x> <y>        — Left-click without focus (auto-finds child window)
    bg_right_click <hwnd> <x> <y>  — Right-click without focus
    bg_double_click <hwnd> <x> <y> — Double-click without focus
    post_keys <hwnd> <keys>        — Send keystrokes without focus
                                      e.g. "ctrl+{PGUP}" "{ENTER}" "ctrl+s"
    post_click <hwnd> <x> <y>      — Raw WM_LBUTTONDOWN/UP to specific hwnd

Webview/Chromium Helpers:
    child_windows <hwnd>            — List all child windows
    find_child <hwnd> <class_regex> — Find child by class (e.g. "Chrome_Render")

Window Inspection:
    window_at <x> <y>              — Identify window at screen coords (debug clicks)
    wait_idle <hwnd> [timeout_s]    — Wait until window stops processing
    get_pixel <hwnd> <x> <y>       — Get pixel color at position (from screenshot)

Menu & Process:
    menu <hwnd> <path>              — Navigate menu (e.g. "File->Save")
    run <command>                   — Launch a process

All output is JSON for easy parsing.
"""

import ctypes
import ctypes.wintypes
import json
import os
import re
import struct
import subprocess
import sys
import time

# ── Win32 API constants and structures ───────────────────────────────────────

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_ABSOLUTE = 0x8000
KEYEVENTF_KEYUP = 0x0002

SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
GWL_STYLE = -16
WS_MINIMIZE = 0x20000000
GA_ROOT = 2

# Make process per-monitor DPI aware for correct coordinates on multi-monitor
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()  # Fallback
    except Exception:
        pass

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# Determine actual DPI awareness level the process ended up with.
# SetProcessDpiAwareness can silently fail if already set by runtime/manifest.
_PROCESS_DPI_AWARENESS = -1  # unknown
try:
    _awareness = ctypes.c_int()
    # GetProcessDpiAwareness(NULL, &awareness) — NULL = current process
    ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(_awareness))
    _PROCESS_DPI_AWARENESS = _awareness.value
except Exception:
    pass

def _get_system_dpi():
    """Get the system (primary monitor) DPI."""
    try:
        hdc = user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
        user32.ReleaseDC(0, hdc)
        return dpi if dpi > 0 else 96
    except Exception:
        return 96


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.wintypes.LONG),
        ("dy", ctypes.wintypes.LONG),
        ("mouseData", ctypes.wintypes.DWORD),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.wintypes.WORD),
        ("wScan", ctypes.wintypes.WORD),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.wintypes.DWORD),
        ("union", INPUT_UNION),
    ]


def _virtual_screen():
    """Get virtual screen (all monitors) origin and size."""
    x = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    y = user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
    w = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
    h = user32.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
    return x, y, w, h


def _to_absolute(screen_x, screen_y):
    """Convert screen coords to SendInput absolute coords (0-65535 over virtual screen)."""
    vx, vy, vw, vh = _virtual_screen()
    ax = int((screen_x - vx) * 65535 / (vw - 1))
    ay = int((screen_y - vy) * 65535 / (vh - 1))
    return ax, ay


def _send_mouse_button(flags, data=0):
    """Send mouse button event at current cursor position via SendInput."""
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi.dx = 0
    inp.union.mi.dy = 0
    inp.union.mi.mouseData = data
    inp.union.mi.dwFlags = flags  # No ABSOLUTE — uses current cursor position
    inp.union.mi.time = 0
    inp.union.mi.dwExtraInfo = None
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def _move_cursor(screen_x, screen_y):
    """Move cursor to screen coordinates using SetCursorPos (DPI-aware, multi-monitor safe)."""
    user32.SetCursorPos(int(screen_x), int(screen_y))


def _left_click(screen_x, screen_y):
    """Left click at screen coordinates."""
    _move_cursor(screen_x, screen_y)
    time.sleep(0.03)
    _send_mouse_button(MOUSEEVENTF_LEFTDOWN)
    time.sleep(0.03)
    _send_mouse_button(MOUSEEVENTF_LEFTUP)


def _right_click_at(screen_x, screen_y):
    """Right click at screen coordinates."""
    _move_cursor(screen_x, screen_y)
    time.sleep(0.03)
    _send_mouse_button(MOUSEEVENTF_RIGHTDOWN)
    time.sleep(0.03)
    _send_mouse_button(MOUSEEVENTF_RIGHTUP)


def _double_click_at(screen_x, screen_y):
    """Double click at screen coordinates."""
    _left_click(screen_x, screen_y)
    time.sleep(0.05)
    _left_click(screen_x, screen_y)


def _scroll_at(screen_x, screen_y, amount, horizontal=False):
    """Scroll at screen coordinates. amount: positive=up/right, negative=down/left."""
    _move_cursor(screen_x, screen_y)
    time.sleep(0.03)
    wheel_flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
    delta = int(amount) * 120
    _send_mouse_button(wheel_flag, delta & 0xFFFFFFFF)


# ── pywinauto (for UIA element tree, screenshots, key syntax) ────────────────

try:
    import pywinauto
    from pywinauto import Application, Desktop
    from pywinauto.keyboard import send_keys as pw_send_keys
    HAS_PYWINAUTO = True
except ImportError:
    HAS_PYWINAUTO = False

try:
    from PIL import ImageGrab
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def j(obj):
    """Print JSON output and flush."""
    text = json.dumps(obj, ensure_ascii=False, default=str)
    sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))
    sys.stdout.buffer.write(b"\n")
    sys.stdout.buffer.flush()


def _require_pywinauto():
    if not HAS_PYWINAUTO:
        j({"status": "error", "msg": "pywinauto not installed. Run: pip install pywinauto"})
        sys.exit(1)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _get_window_rect_raw(hwnd):
    """Get window rectangle using Win32 API directly (physical pixels)."""
    hwnd = int(hwnd)
    rect = ctypes.wintypes.RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return {"left": rect.left, "top": rect.top,
                "right": rect.right, "bottom": rect.bottom}
    return None


def _get_dpi_for_window(hwnd):
    """Get the raw DPI value for the monitor a window is on."""
    try:
        dpi = user32.GetDpiForWindow(int(hwnd))
        if dpi > 0:
            return dpi
    except Exception:
        pass
    return 96


def _get_dpi_scale(hwnd):
    """Get DPI scale factor for the monitor a window is on (e.g. 1.25 for 120 DPI)."""
    return _get_dpi_for_window(hwnd) / 96.0


def _to_abs_coords(hwnd, x, y):
    """Convert window-relative coords to absolute screen coords.

    The caller provides (x, y) in the window's physical pixel space (as seen
    in a screenshot captured via PrintWindow). We need to produce screen coords
    suitable for SetCursorPos.

    When the process is truly per-monitor DPI aware (awareness == 2),
    GetWindowRect returns physical pixels and SetCursorPos expects physical
    pixels, so simple addition works.

    However, if SetProcessDpiAwareness(2) silently failed (e.g. Python runtime
    already set a different mode), the process may be system-DPI-aware or
    DPI-unaware. In that case, GetWindowRect returns coordinates virtualised
    to the system DPI, but the screenshot still captures at the window's real
    physical DPI. So we must scale the window-relative offset to match the
    coordinate space of GetWindowRect/SetCursorPos.

    The scaling factor is: system_dpi / window_dpi
      - Per-monitor aware (2): both are physical, factor = 1.0 (no-op)
      - System-DPI aware (1): GetWindowRect is in system-DPI coords;
        screenshot pixels are physical. Factor = system_dpi / window_dpi
      - DPI unaware (0): everything is virtualised to 96, factor = 96 / window_dpi
    """
    hwnd_int = int(hwnd)
    rect = _get_window_rect_raw(hwnd_int)
    if not rect:
        raise ValueError(f"Window {hwnd} not found")

    x, y = int(x), int(y)

    # If process is per-monitor DPI aware, no correction needed
    if _PROCESS_DPI_AWARENESS == 2:
        return rect["left"] + x, rect["top"] + y

    # Determine the DPI of the window's monitor vs the coordinate space DPI
    window_dpi = _get_dpi_for_window(hwnd_int)

    if _PROCESS_DPI_AWARENESS == 1:
        # System-DPI aware: coords are in system DPI space
        coord_space_dpi = _get_system_dpi()
    elif _PROCESS_DPI_AWARENESS == 0:
        # DPI unaware: coords are virtualised to 96
        coord_space_dpi = 96
    else:
        # Unknown — try per-monitor aware behaviour (best guess)
        coord_space_dpi = window_dpi

    if window_dpi > 0 and window_dpi != coord_space_dpi:
        scale = coord_space_dpi / window_dpi
        x = round(x * scale)
        y = round(y * scale)

    return rect["left"] + x, rect["top"] + y


def _focus_window(hwnd):
    """Bring window to foreground using Win32 API with AttachThreadInput trick.
    Restores if minimized. Uses thread attachment to bypass foreground lock.
    """
    hwnd = int(hwnd)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.2)
    # AttachThreadInput trick: attach our thread to the foreground thread
    # so SetForegroundWindow succeeds even from a background process
    fg = user32.GetForegroundWindow()
    our_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None)
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached_fg = False
    attached_tgt = False
    if our_tid != fg_tid:
        attached_fg = bool(user32.AttachThreadInput(our_tid, fg_tid, True))
    if our_tid != target_tid and fg_tid != target_tid:
        attached_tgt = bool(user32.AttachThreadInput(our_tid, target_tid, True))
    try:
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
    finally:
        if attached_fg:
            user32.AttachThreadInput(our_tid, fg_tid, False)
        if attached_tgt:
            user32.AttachThreadInput(our_tid, target_tid, False)
    time.sleep(0.05)


def _get_app(hwnd):
    """Connect to an app by window handle (pywinauto)."""
    _require_pywinauto()
    return Application(backend="uia").connect(handle=int(hwnd))


def _get_window(hwnd):
    """Get the top window wrapper for a handle (pywinauto)."""
    app = _get_app(hwnd)
    return app.window(handle=int(hwnd))


# ── Window discovery ─────────────────────────────────────────────────────────

def cmd_list_windows():
    """List all visible top-level windows."""
    windows = []

    def enum_callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if not title:
            return True
        # Get class name
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        rect = ctypes.wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        windows.append({
            "hwnd": hwnd,
            "title": title,
            "class": cls_buf.value,
            "rect": {"left": rect.left, "top": rect.top,
                      "right": rect.right, "bottom": rect.bottom},
        })
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumWindows(WNDENUMPROC(enum_callback), 0)
    j({"windows": windows})


def cmd_find_window(title_regex):
    """Find windows matching a title regex."""
    pattern = re.compile(title_regex, re.IGNORECASE)
    matches = []

    def enum_callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if title and pattern.search(title):
            rect = ctypes.wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            matches.append({
                "hwnd": hwnd,
                "title": title,
                "rect": {"left": rect.left, "top": rect.top,
                          "right": rect.right, "bottom": rect.bottom},
            })
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumWindows(WNDENUMPROC(enum_callback), 0)
    j({"matches": matches})


def cmd_wait_window(title_regex, timeout_s=30):
    """Wait for a window matching title_regex to appear."""
    pattern = re.compile(title_regex, re.IGNORECASE)
    deadline = time.time() + float(timeout_s)
    while time.time() < deadline:
        matches = []

        def enum_callback(hwnd, _):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
            if title and pattern.search(title):
                rect = ctypes.wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                matches.append({
                    "hwnd": hwnd,
                    "title": title,
                    "rect": {"left": rect.left, "top": rect.top,
                              "right": rect.right, "bottom": rect.bottom},
                })
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
        user32.EnumWindows(WNDENUMPROC(enum_callback), 0)
        if matches:
            j({"found": True, **matches[0]})
            return
        time.sleep(0.5)
    j({"found": False, "error": f"Timeout after {timeout_s}s"})


# ── Window management ───────────────────────────────────────────────────────

def cmd_focus(hwnd):
    """Bring window to foreground."""
    try:
        _focus_window(hwnd)
        j({"status": "ok", "hwnd": int(hwnd)})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_get_window_rect(hwnd):
    """Get window position and size, plus DPI scale."""
    rect = _get_window_rect_raw(hwnd)
    if rect:
        rect["width"] = rect["right"] - rect["left"]
        rect["height"] = rect["bottom"] - rect["top"]
        scale = _get_dpi_scale(hwnd)
        j({"status": "ok", "rect": rect, "dpi_scale": scale,
           "window_dpi": _get_dpi_for_window(hwnd),
           "system_dpi": _get_system_dpi(),
           "process_dpi_awareness": _PROCESS_DPI_AWARENESS})
    else:
        j({"status": "error", "msg": f"Window {hwnd} not found"})


def cmd_minimize(hwnd):
    """Minimize window."""
    user32.ShowWindow(int(hwnd), SW_MINIMIZE)
    j({"status": "ok"})


def cmd_maximize(hwnd):
    """Maximize window."""
    user32.ShowWindow(int(hwnd), SW_MAXIMIZE)
    j({"status": "ok"})


def cmd_restore(hwnd):
    """Restore window from minimized/maximized."""
    user32.ShowWindow(int(hwnd), SW_RESTORE)
    j({"status": "ok"})


def _get_physical_window_size(hwnd):
    """Get the physical pixel dimensions of a window.

    When the process is per-monitor DPI aware, GetWindowRect already returns
    physical pixels. Otherwise, we must scale from the virtualised coordinate
    space back to physical pixels using the window's actual DPI.
    """
    hwnd = int(hwnd)
    rect = _get_window_rect_raw(hwnd)
    if not rect:
        return None, None, None
    w = rect["right"] - rect["left"]
    h = rect["bottom"] - rect["top"]

    if _PROCESS_DPI_AWARENESS == 2:
        # Already physical pixels
        return rect, w, h

    window_dpi = _get_dpi_for_window(hwnd)
    if _PROCESS_DPI_AWARENESS == 1:
        coord_dpi = _get_system_dpi()
    elif _PROCESS_DPI_AWARENESS == 0:
        coord_dpi = 96
    else:
        coord_dpi = window_dpi

    if window_dpi > 0 and window_dpi != coord_dpi:
        scale = window_dpi / coord_dpi
        w = round(w * scale)
        h = round(h * scale)

    return rect, w, h


def cmd_screenshot(hwnd, path):
    """Capture window to image file using PrintWindow (handles same-process windows)."""
    hwnd = int(hwnd)
    try:
        rect, w, h = _get_physical_window_size(hwnd)
        if not rect:
            j({"status": "error", "msg": "Window not found"})
            return

        gdi32 = ctypes.windll.gdi32
        hdc_win = user32.GetDC(hwnd)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
        hbm = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
        gdi32.SelectObject(hdc_mem, hbm)

        # PW_RENDERFULLCONTENT=2 for DWM/Chromium windows
        user32.PrintWindow(hwnd, hdc_mem, 2)

        # Extract pixel data
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ('biSize', ctypes.c_uint32), ('biWidth', ctypes.c_int32),
                ('biHeight', ctypes.c_int32), ('biPlanes', ctypes.c_uint16),
                ('biBitCount', ctypes.c_uint16), ('biCompression', ctypes.c_uint32),
                ('biSizeImage', ctypes.c_uint32), ('biXPelsPerMeter', ctypes.c_int32),
                ('biYPelsPerMeter', ctypes.c_int32), ('biClrUsed', ctypes.c_uint32),
                ('biClrImportant', ctypes.c_uint32),
            ]
        bih = BITMAPINFOHEADER()
        bih.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bih.biWidth = w
        bih.biHeight = -h  # top-down
        bih.biPlanes = 1
        bih.biBitCount = 32
        bih.biCompression = 0
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(hdc_mem, hbm, 0, h, buf, ctypes.byref(bih), 0)

        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_win)

        if HAS_PIL:
            from PIL import Image
            img = Image.frombuffer('RGBA', (w, h), buf.raw, 'raw', 'BGRA', 0, 1)
            img.save(path)
            j({"status": "ok", "path": path, "size": [w, h]})
        else:
            # Save as raw BMP if no PIL
            j({"status": "error", "msg": "Pillow required for PNG. pip install Pillow"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Mouse actions (window-relative coords) ──────────────────────────────────

def cmd_click(hwnd, x, y):
    """Left-click at window-relative coordinates. Uses real SendInput."""
    try:
        _focus_window(hwnd)
        abs_x, abs_y = _to_abs_coords(hwnd, x, y)
        time.sleep(0.05)
        _left_click(abs_x, abs_y)
        j({"status": "ok", "abs_x": abs_x, "abs_y": abs_y})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_right_click(hwnd, x, y):
    """Right-click at window-relative coordinates."""
    try:
        _focus_window(hwnd)
        abs_x, abs_y = _to_abs_coords(hwnd, x, y)
        time.sleep(0.05)
        _right_click_at(abs_x, abs_y)
        j({"status": "ok", "abs_x": abs_x, "abs_y": abs_y})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_double_click(hwnd, x, y):
    """Double-click at window-relative coordinates."""
    try:
        _focus_window(hwnd)
        abs_x, abs_y = _to_abs_coords(hwnd, x, y)
        time.sleep(0.05)
        _double_click_at(abs_x, abs_y)
        j({"status": "ok", "abs_x": abs_x, "abs_y": abs_y})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_move(hwnd, x, y):
    """Move cursor to window-relative coordinates (no click)."""
    try:
        abs_x, abs_y = _to_abs_coords(hwnd, x, y)
        _move_cursor(abs_x, abs_y)
        j({"status": "ok", "abs_x": abs_x, "abs_y": abs_y})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_drag(hwnd, x1, y1, x2, y2):
    """Drag from (x1,y1) to (x2,y2) in window-relative coordinates."""
    try:
        _focus_window(hwnd)
        ax1, ay1 = _to_abs_coords(hwnd, x1, y1)
        ax2, ay2 = _to_abs_coords(hwnd, x2, y2)
        # Move to start
        _move_cursor(ax1, ay1)
        time.sleep(0.05)
        # Press
        _send_mouse_button(MOUSEEVENTF_LEFTDOWN)
        time.sleep(0.05)
        # Move to end in steps for smooth drag
        steps = max(5, int(((ax2 - ax1)**2 + (ay2 - ay1)**2)**0.5 / 20))
        for i in range(1, steps + 1):
            ix = ax1 + (ax2 - ax1) * i // steps
            iy = ay1 + (ay2 - ay1) * i // steps
            _move_cursor(ix, iy)
            time.sleep(0.01)
        # Release
        time.sleep(0.02)
        _send_mouse_button(MOUSEEVENTF_LEFTUP)
        j({"status": "ok", "from": [ax1, ay1], "to": [ax2, ay2]})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_scroll(hwnd, x, y, amount):
    """Scroll at window-relative position. Positive=up, negative=down."""
    try:
        _focus_window(hwnd)
        abs_x, abs_y = _to_abs_coords(hwnd, x, y)
        time.sleep(0.05)
        _scroll_at(abs_x, abs_y, int(amount))
        j({"status": "ok"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_hscroll(hwnd, x, y, amount):
    """Horizontal scroll. Positive=right, negative=left."""
    try:
        _focus_window(hwnd)
        abs_x, abs_y = _to_abs_coords(hwnd, x, y)
        time.sleep(0.05)
        _scroll_at(abs_x, abs_y, int(amount), horizontal=True)
        j({"status": "ok"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Mouse actions (absolute screen coords — for webview/Chromium) ────────────

def cmd_abs_click(x, y):
    """Left-click at absolute screen coordinates."""
    try:
        _left_click(int(x), int(y))
        j({"status": "ok", "x": int(x), "y": int(y)})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_abs_right_click(x, y):
    """Right-click at absolute screen coordinates."""
    try:
        _right_click_at(int(x), int(y))
        j({"status": "ok", "x": int(x), "y": int(y)})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_abs_move(x, y):
    """Move cursor to absolute screen coordinates."""
    try:
        _move_cursor(int(x), int(y))
        j({"status": "ok", "x": int(x), "y": int(y)})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Keyboard ─────────────────────────────────────────────────────────────────

def cmd_send_keys(hwnd, keys):
    """Send keystrokes to a window. Uses pywinauto key syntax.
    Examples: '{ENTER}', '^c' (Ctrl+C), '%{F4}' (Alt+F4), 'hello'
    """
    _require_pywinauto()
    try:
        _focus_window(hwnd)
        time.sleep(0.1)
        pw_send_keys(keys)
        j({"status": "ok"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_type_text(hwnd, text):
    """Type literal text character by character. Handles special chars safely."""
    _require_pywinauto()
    try:
        _focus_window(hwnd)
        time.sleep(0.1)
        # Use clipboard for reliable text input with special chars
        _clipboard_set(text)
        time.sleep(0.05)
        pw_send_keys("^v")  # Ctrl+V
        time.sleep(0.05)
        j({"status": "ok"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Cursor & Clipboard ──────────────────────────────────────────────────────

def cmd_get_cursor():
    """Get current cursor position."""
    pt = ctypes.wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    # Also identify which window is under cursor
    hwnd = user32.WindowFromPoint(ctypes.wintypes.POINT(pt.x, pt.y))
    title = ""
    if hwnd:
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
    j({"x": pt.x, "y": pt.y, "hwnd_under_cursor": hwnd, "title": title})


def _clipboard_set(text):
    """Set clipboard text. Uses clip.exe for reliability."""
    proc = subprocess.Popen(["clip.exe"], stdin=subprocess.PIPE)
    # clip.exe expects UTF-16LE with BOM on Windows
    proc.communicate(input=text.encode("utf-16-le"))
    proc.wait()


def _clipboard_get():
    """Get clipboard text using PowerShell."""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "Get-Clipboard"],
        capture_output=True, text=True, timeout=5
    )
    return result.stdout.rstrip("\r\n")


def cmd_clipboard_get():
    """Get clipboard text content."""
    try:
        text = _clipboard_get()
        j({"status": "ok", "text": text})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_clipboard_set(text):
    """Set clipboard text content."""
    try:
        _clipboard_set(text)
        j({"status": "ok"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Menu navigation ─────────────────────────────────────────────────────────

def cmd_menu(hwnd, menu_path):
    """Navigate a menu bar. Path format: 'File->New Window'"""
    _require_pywinauto()
    try:
        w = _get_window(hwnd)
        w.set_focus()
        time.sleep(0.1)
        w.menu_select(menu_path)
        j({"status": "ok"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── UI element tree (requires pywinauto) ─────────────────────────────────────

def _element_info(el, depth=0, max_depth=3):
    """Recursively extract UI element tree."""
    if depth > max_depth:
        return None
    try:
        info = {
            "name": el.window_text() or "",
            "type": el.friendly_class_name(),
            "rect": None,
            "enabled": el.is_enabled(),
        }
        try:
            r = el.rectangle()
            info["rect"] = {"left": r.left, "top": r.top,
                            "right": r.right, "bottom": r.bottom}
        except Exception:
            pass
        children = []
        try:
            for child in el.children():
                ci = _element_info(child, depth + 1, max_depth)
                if ci:
                    children.append(ci)
        except Exception:
            pass
        if children:
            info["children"] = children
        return info
    except Exception:
        return None


def cmd_tree(hwnd, max_depth=3):
    """Dump the UI element tree of a window."""
    _require_pywinauto()
    try:
        w = _get_window(hwnd)
        tree = _element_info(w, 0, int(max_depth))
        j({"tree": tree})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_find_element(hwnd, name):
    """Find UI elements by name/text (recursive search)."""
    _require_pywinauto()
    try:
        w = _get_window(hwnd)
        pattern = re.compile(name, re.IGNORECASE)
        matches = []

        def search(el, depth=0):
            if depth > 10:
                return
            try:
                text = el.window_text() or ""
                if pattern.search(text):
                    r = el.rectangle()
                    matches.append({
                        "name": text,
                        "type": el.friendly_class_name(),
                        "rect": {"left": r.left, "top": r.top,
                                  "right": r.right, "bottom": r.bottom},
                    })
            except Exception:
                pass
            try:
                for child in el.children():
                    search(child, depth + 1)
            except Exception:
                pass
        search(w)
        j({"matches": matches})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_click_element(hwnd, name):
    """Find a UI element by name and click it with real SendInput."""
    _require_pywinauto()
    try:
        w = _get_window(hwnd)
        pattern = re.compile(name, re.IGNORECASE)

        def search(el, depth=0):
            if depth > 10:
                return None
            try:
                text = el.window_text() or ""
                if pattern.search(text):
                    return el
            except Exception:
                pass
            try:
                for child in el.children():
                    found = search(child, depth + 1)
                    if found:
                        return found
            except Exception:
                pass
            return None

        el = search(w)
        if el:
            # Use real SendInput click at element center
            r = el.rectangle()
            cx = (r.left + r.right) // 2
            cy = (r.top + r.bottom) // 2
            _focus_window(hwnd)
            time.sleep(0.05)
            _left_click(cx, cy)
            j({"status": "ok", "clicked": el.window_text(),
               "at": [cx, cy]})
        else:
            j({"status": "error", "msg": f"Element '{name}' not found"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Webview/Chromium support ──────────────────────────────────────────────────

WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_MOUSEMOVE = 0x0200
MK_LBUTTON = 0x0001

# Virtual key codes for post_keys
VK_MAP = {
    "ENTER": 0x0D, "RETURN": 0x0D, "TAB": 0x09, "ESC": 0x1B, "ESCAPE": 0x1B,
    "BACK": 0x08, "BACKSPACE": 0x08, "DELETE": 0x2E, "DEL": 0x2E,
    "UP": 0x26, "DOWN": 0x28, "LEFT": 0x25, "RIGHT": 0x27,
    "HOME": 0x24, "END": 0x23, "PGUP": 0x21, "PGDN": 0x22,
    "SPACE": 0x20, "INSERT": 0x2D,
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73, "F5": 0x74,
    "F6": 0x75, "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79,
    "F11": 0x7A, "F12": 0x7B,
    "CTRL": 0x11, "CONTROL": 0x11, "ALT": 0x12, "MENU": 0x12,
    "SHIFT": 0x10, "WIN": 0x5B, "LWIN": 0x5B,
}


def _make_lparam(x, y):
    """Pack (x, y) into LPARAM for mouse messages (client coords)."""
    return (int(y) << 16) | (int(x) & 0xFFFF)


def _make_key_lparam(vk, is_up=False):
    """Build lParam for WM_KEYDOWN/WM_KEYUP messages."""
    scan = user32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC
    lp = (1  # repeat count
          | (scan << 16)  # scan code
          | (0 << 24))    # extended key bit (0 for most)
    if vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E):
        lp |= (1 << 24)  # extended key for nav keys
    if is_up:
        lp |= (1 << 30) | (1 << 31)  # previous state + transition
    return lp


def _screen_to_client(hwnd, screen_x, screen_y):
    """Convert screen coordinates to client coordinates of a window."""
    pt = ctypes.wintypes.POINT(int(screen_x), int(screen_y))
    user32.ScreenToClient(int(hwnd), ctypes.byref(pt))
    return pt.x, pt.y


def _find_child_at(hwnd, client_x, client_y):
    """Find the deepest child window at given client coordinates.
    Returns (child_hwnd, child_client_x, child_client_y).
    Falls back to parent hwnd if no child found.
    """
    hwnd = int(hwnd)
    # Convert client coords to screen coords
    pt = ctypes.wintypes.POINT(int(client_x), int(client_y))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    screen_x, screen_y = pt.x, pt.y

    # Walk down the child window hierarchy
    current = hwnd
    while True:
        child = user32.ChildWindowFromPoint(current, ctypes.wintypes.POINT(
            *_screen_to_client(current, screen_x, screen_y)))
        if not child or child == current:
            break
        current = child

    # Convert screen coords to the deepest child's client coords
    cx, cy = _screen_to_client(current, screen_x, screen_y)
    return current, cx, cy


def cmd_post_click(hwnd, x, y):
    """Send WM_LBUTTONDOWN/UP via PostMessage — works in Chromium/webview content.
    Coordinates are relative to the target window's client area.
    For webviews, first use child_windows to find Chrome_RenderWidgetHostHWND,
    then post_click to that child hwnd with client-relative coords.
    """
    hwnd = int(hwnd)
    try:
        lp = _make_lparam(x, y)
        user32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp)
        time.sleep(0.03)
        user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lp)
        j({"status": "ok", "hwnd": hwnd, "x": int(x), "y": int(y)})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_post_right_click(hwnd, x, y):
    """Send WM_RBUTTONDOWN/UP via PostMessage — for right-clicking in webviews."""
    hwnd = int(hwnd)
    try:
        lp = _make_lparam(x, y)
        user32.PostMessageW(hwnd, WM_RBUTTONDOWN, 0, lp)
        time.sleep(0.03)
        user32.PostMessageW(hwnd, WM_RBUTTONUP, 0, lp)
        j({"status": "ok", "hwnd": hwnd, "x": int(x), "y": int(y)})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_child_windows(hwnd):
    """Enumerate all child windows — useful for finding Chrome_RenderWidgetHostHWND
    or other sub-windows that need direct PostMessage for clicks.
    """
    hwnd = int(hwnd)
    children = []

    def enum_callback(child_hwnd, _):
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(child_hwnd, cls_buf, 256)
        title_len = user32.GetWindowTextLengthW(child_hwnd)
        title = ""
        if title_len:
            title_buf = ctypes.create_unicode_buffer(title_len + 1)
            user32.GetWindowTextW(child_hwnd, title_buf, title_len + 1)
            title = title_buf.value
        rect = ctypes.wintypes.RECT()
        user32.GetWindowRect(child_hwnd, ctypes.byref(rect))
        visible = bool(user32.IsWindowVisible(child_hwnd))
        children.append({
            "hwnd": child_hwnd,
            "class": cls_buf.value,
            "title": title,
            "visible": visible,
            "rect": {"left": rect.left, "top": rect.top,
                     "right": rect.right, "bottom": rect.bottom},
        })
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumChildWindows(hwnd, WNDENUMPROC(enum_callback), 0)
    j({"hwnd": hwnd, "children": children, "count": len(children)})


def cmd_bg_click(hwnd, x, y):
    """Background left-click — no focus stealing.
    Automatically finds the deepest child window at (x,y) and sends
    WM_LBUTTONDOWN/UP via PostMessage with correct client-relative coords.
    Coordinates are relative to the parent window's client area.
    """
    hwnd = int(hwnd)
    try:
        child, cx, cy = _find_child_at(hwnd, int(x), int(y))
        lp = _make_lparam(cx, cy)
        # Send mouse move first so the target knows where the cursor is
        user32.PostMessageW(child, WM_MOUSEMOVE, 0, lp)
        time.sleep(0.02)
        user32.PostMessageW(child, WM_LBUTTONDOWN, MK_LBUTTON, lp)
        time.sleep(0.03)
        user32.PostMessageW(child, WM_LBUTTONUP, 0, lp)
        j({"status": "ok", "hwnd": hwnd, "child_hwnd": child,
           "parent_coords": [int(x), int(y)], "child_coords": [cx, cy]})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_bg_double_click(hwnd, x, y):
    """Background double-click — no focus stealing.
    Like bg_click but sends WM_LBUTTONDBLCLK for double-click.
    """
    hwnd = int(hwnd)
    try:
        child, cx, cy = _find_child_at(hwnd, int(x), int(y))
        lp = _make_lparam(cx, cy)
        user32.PostMessageW(child, WM_MOUSEMOVE, 0, lp)
        time.sleep(0.02)
        user32.PostMessageW(child, WM_LBUTTONDOWN, MK_LBUTTON, lp)
        time.sleep(0.03)
        user32.PostMessageW(child, WM_LBUTTONUP, 0, lp)
        time.sleep(0.03)
        user32.PostMessageW(child, WM_LBUTTONDBLCLK, MK_LBUTTON, lp)
        time.sleep(0.03)
        user32.PostMessageW(child, WM_LBUTTONUP, 0, lp)
        j({"status": "ok", "hwnd": hwnd, "child_hwnd": child,
           "parent_coords": [int(x), int(y)], "child_coords": [cx, cy]})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_bg_right_click(hwnd, x, y):
    """Background right-click — no focus stealing."""
    hwnd = int(hwnd)
    try:
        child, cx, cy = _find_child_at(hwnd, int(x), int(y))
        lp = _make_lparam(cx, cy)
        user32.PostMessageW(child, WM_MOUSEMOVE, 0, lp)
        time.sleep(0.02)
        user32.PostMessageW(child, WM_RBUTTONDOWN, 0, lp)
        time.sleep(0.03)
        user32.PostMessageW(child, WM_RBUTTONUP, 0, lp)
        j({"status": "ok", "hwnd": hwnd, "child_hwnd": child,
           "parent_coords": [int(x), int(y)], "child_coords": [cx, cy]})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def _parse_key_combo(combo_str):
    """Parse a key combo string like 'ctrl+{PGUP}' into (modifiers, vk, char).
    Returns (modifier_vks: list, vk: int|None, char: str|None).
    """
    tokens = combo_str.split("+")
    modifiers = []
    key_token = tokens[-1]
    for t in tokens[:-1]:
        tl = t.lower()
        if tl in ("ctrl", "control"):
            modifiers.append(0x11)
        elif tl in ("alt", "menu"):
            modifiers.append(0x12)
        elif tl in ("shift",):
            modifiers.append(0x10)

    if key_token.startswith("{") and key_token.endswith("}"):
        name = key_token[1:-1].upper()
        vk = VK_MAP.get(name)
        return modifiers, vk, None
    elif modifiers:
        ch = key_token.upper()
        vk = ord(ch) if len(ch) == 1 else VK_MAP.get(ch, 0)
        return modifiers, vk, None
    else:
        return [], None, key_token


def cmd_post_keys(hwnd, keys):
    """Send keystrokes WITHOUT focus stealing.
    For native Win32 apps: uses PostMessage (true background input).
    For Chromium/Electron apps: briefly focuses, sends via SendInput, restores
    previous foreground window — total focus steal ~50ms.

    Syntax: modifier+key combinations separated by spaces.
    Examples:
        "ctrl+{PGUP}"        — Ctrl+PageUp (switch tab)
        "ctrl+shift+{TAB}"   — Ctrl+Shift+Tab
        "{ENTER}"            — Enter key
        "ctrl+s"             — Ctrl+S (save)
        "hello"              — Types 'hello'
    """
    hwnd = int(hwnd)
    try:
        # Detect if target is a Chromium/Electron window
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        is_chromium = "Chrome" in cls_buf.value

        # Also check if parent is Chromium
        if not is_chromium:
            parent = user32.GetAncestor(hwnd, GA_ROOT)
            if parent:
                user32.GetClassNameW(parent, cls_buf, 256)
                is_chromium = "Chrome" in cls_buf.value

        if is_chromium:
            # Chromium ignores PostMessage keyboard — must use SendInput
            # Brief focus steal: save current fg, focus target, send, restore
            prev_fg = user32.GetForegroundWindow()
            _focus_window(hwnd)
            time.sleep(0.03)
            if HAS_PYWINAUTO:
                # Convert our syntax to pywinauto syntax
                pw_keys_str = _to_pywinauto_syntax(keys)
                pw_send_keys(pw_keys_str)
            else:
                # Fallback: use SendInput for each key combo
                _sendinput_keys(keys)
            time.sleep(0.03)
            # Restore previous foreground window
            if prev_fg and prev_fg != hwnd:
                user32.SetForegroundWindow(prev_fg)
            j({"status": "ok", "method": "sendinput_brief_focus"})
        else:
            # Native app: use PostMessage (true zero-focus)
            parts = keys.split()
            for part in parts:
                modifiers, vk, chars = _parse_key_combo(part)
                if vk is not None:
                    for m in modifiers:
                        user32.PostMessageW(hwnd, WM_KEYDOWN, m, _make_key_lparam(m))
                    user32.PostMessageW(hwnd, WM_KEYDOWN, vk, _make_key_lparam(vk))
                    time.sleep(0.02)
                    user32.PostMessageW(hwnd, WM_KEYUP, vk, _make_key_lparam(vk, True))
                    for m in reversed(modifiers):
                        user32.PostMessageW(hwnd, WM_KEYUP, m, _make_key_lparam(m, True))
                elif chars:
                    for ch in chars:
                        user32.PostMessageW(hwnd, WM_CHAR, ord(ch), 0)
                        time.sleep(0.01)
                time.sleep(0.02)
            j({"status": "ok", "method": "postmessage"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def _to_pywinauto_syntax(keys):
    """Convert our key syntax to pywinauto syntax.
    'ctrl+{PGUP}' → '^{PGUP}', 'ctrl+shift+{TAB}' → '^+{TAB}', 'ctrl+s' → '^s'
    """
    parts = keys.split()
    result = []
    for part in parts:
        tokens = part.split("+")
        prefix = ""
        key_token = tokens[-1]
        for t in tokens[:-1]:
            tl = t.lower()
            if tl in ("ctrl", "control"):
                prefix += "^"
            elif tl in ("alt", "menu"):
                prefix += "%"
            elif tl in ("shift",):
                prefix += "+"
        result.append(prefix + key_token)
    return " ".join(result)


def _sendinput_keys(keys):
    """Send key combos via SendInput (fallback when pywinauto unavailable)."""
    parts = keys.split()
    for part in parts:
        modifiers, vk, chars = _parse_key_combo(part)
        if vk is not None:
            # Press modifiers
            for m in modifiers:
                inp = INPUT()
                inp.type = INPUT_KEYBOARD
                inp.union.ki.wVk = m
                inp.union.ki.dwFlags = 0
                user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
            # Press key
            inp = INPUT()
            inp.type = INPUT_KEYBOARD
            inp.union.ki.wVk = vk
            inp.union.ki.dwFlags = 0
            user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
            time.sleep(0.02)
            # Release key
            inp.union.ki.dwFlags = KEYEVENTF_KEYUP
            user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
            # Release modifiers
            for m in reversed(modifiers):
                inp = INPUT()
                inp.type = INPUT_KEYBOARD
                inp.union.ki.wVk = m
                inp.union.ki.dwFlags = KEYEVENTF_KEYUP
                user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
        elif chars:
            for ch in chars:
                inp = INPUT()
                inp.type = INPUT_KEYBOARD
                inp.union.ki.wVk = 0
                inp.union.ki.wScan = ord(ch)
                inp.union.ki.dwFlags = 0x0004  # KEYEVENTF_UNICODE
                user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
                time.sleep(0.01)
                inp.union.ki.dwFlags = 0x0004 | KEYEVENTF_KEYUP
                user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
        time.sleep(0.02)


def cmd_find_child(hwnd, class_pattern):
    """Find child windows matching a class name pattern (regex).
    Returns the first match — useful for quickly finding Chrome_RenderWidgetHostHWND.
    """
    hwnd = int(hwnd)
    pattern = re.compile(class_pattern, re.IGNORECASE)
    matches = []

    def enum_callback(child_hwnd, _):
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(child_hwnd, cls_buf, 256)
        if pattern.search(cls_buf.value):
            rect = ctypes.wintypes.RECT()
            user32.GetWindowRect(child_hwnd, ctypes.byref(rect))
            matches.append({
                "hwnd": child_hwnd,
                "class": cls_buf.value,
                "visible": bool(user32.IsWindowVisible(child_hwnd)),
                "rect": {"left": rect.left, "top": rect.top,
                         "right": rect.right, "bottom": rect.bottom},
            })
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumChildWindows(hwnd, WNDENUMPROC(enum_callback), 0)
    j({"matches": matches, "count": len(matches)})


def cmd_window_at(x, y):
    """Find the window at screen coordinates. Returns hwnd, title, class.
    Useful for figuring out what you're clicking on.
    """
    x, y = int(x), int(y)
    pt = ctypes.wintypes.POINT(x, y)
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        j({"status": "error", "msg": "No window at that point"})
        return
    # Get root owner
    root = user32.GetAncestor(hwnd, GA_ROOT)
    # Get info for both
    def _info(h):
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(h, cls_buf, 256)
        length = user32.GetWindowTextLengthW(h)
        title = ""
        if length:
            title_buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(h, title_buf, length + 1)
            title = title_buf.value
        rect = ctypes.wintypes.RECT()
        user32.GetWindowRect(h, ctypes.byref(rect))
        client_pt = ctypes.wintypes.POINT(x, y)
        user32.ScreenToClient(h, ctypes.byref(client_pt))
        return {
            "hwnd": h, "class": cls_buf.value, "title": title,
            "rect": {"left": rect.left, "top": rect.top,
                     "right": rect.right, "bottom": rect.bottom},
            "client_coords": [client_pt.x, client_pt.y],
        }
    result = {"direct": _info(hwnd)}
    if root and root != hwnd:
        result["root"] = _info(root)
    j(result)


def cmd_wait_idle(hwnd, timeout_s=10):
    """Wait until window's thread finishes processing input (WaitForInputIdle equivalent).
    Uses GetWindowThreadProcessId + MsgWaitForMultipleObjects approach.
    """
    hwnd = int(hwnd)
    try:
        # Get process handle
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        PROCESS_SYNCHRONIZE = 0x00100000
        SYNCHRONIZE = 0x00100000
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid.value)
        if handle:
            WAIT_TIMEOUT = 258
            timeout_ms = int(float(timeout_s) * 1000)
            result = kernel32.WaitForInputIdle(handle, timeout_ms)
            kernel32.CloseHandle(handle)
            if result == 0:
                j({"status": "ok", "idle": True})
            elif result == WAIT_TIMEOUT:
                j({"status": "ok", "idle": False, "reason": "timeout"})
            else:
                j({"status": "ok", "idle": False, "reason": f"code={result}"})
        else:
            j({"status": "error", "msg": "Could not open process"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_get_pixel(hwnd, x, y):
    """Get pixel color at window-relative position (uses PrintWindow capture).
    Returns RGB values. Coordinates are in physical pixel space (matching screenshots).
    """
    hwnd = int(hwnd)
    x, y = int(x), int(y)
    try:
        rect, w, h = _get_physical_window_size(hwnd)
        if not rect:
            j({"status": "error", "msg": "Window not found"})
            return
        if x < 0 or x >= w or y < 0 or y >= h:
            j({"status": "error", "msg": f"Coords ({x},{y}) out of bounds ({w}x{h})"})
            return

        gdi32 = ctypes.windll.gdi32
        hdc_win = user32.GetDC(hwnd)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
        hbm = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
        gdi32.SelectObject(hdc_mem, hbm)
        user32.PrintWindow(hwnd, hdc_mem, 2)

        # Read single pixel via GetPixel on the memory DC
        color = gdi32.GetPixel(hdc_mem, x, y)
        r = color & 0xFF
        g = (color >> 8) & 0xFF
        b = (color >> 16) & 0xFF

        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_win)

        j({"status": "ok", "x": x, "y": y, "r": r, "g": g, "b": b,
           "hex": f"#{r:02x}{g:02x}{b:02x}"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Process launch ───────────────────────────────────────────────────────────

def cmd_run(command):
    """Launch a process and return immediately."""
    try:
        proc = subprocess.Popen(command, shell=True,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        j({"status": "ok", "pid": proc.pid})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Main dispatch ────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    cmd = sys.argv[1]
    args = sys.argv[2:]

    # Command table: (function, nargs) where nargs is int or [min, max]
    commands = {
        # Window discovery
        "list_windows":    (cmd_list_windows, 0),
        "find_window":     (cmd_find_window, 1),
        "wait_window":     (cmd_wait_window, [1, 2]),
        # Window management
        "focus":           (cmd_focus, 1),
        "get_window_rect": (cmd_get_window_rect, 1),
        "minimize":        (cmd_minimize, 1),
        "maximize":        (cmd_maximize, 1),
        "restore":         (cmd_restore, 1),
        "screenshot":      (cmd_screenshot, 2),
        # Mouse (window-relative)
        "click":           (cmd_click, 3),
        "right_click":     (cmd_right_click, 3),
        "double_click":    (cmd_double_click, 3),
        "move":            (cmd_move, 3),
        "drag":            (cmd_drag, 5),
        "scroll":          (cmd_scroll, 4),
        "hscroll":         (cmd_hscroll, 4),
        # Mouse (absolute screen coords)
        "abs_click":       (cmd_abs_click, 2),
        "abs_right_click": (cmd_abs_right_click, 2),
        "abs_move":        (cmd_abs_move, 2),
        # Keyboard
        "send_keys":       (cmd_send_keys, 2),
        "type_text":       (cmd_type_text, 2),
        # Cursor & clipboard
        "get_cursor":      (cmd_get_cursor, 0),
        "clipboard_get":   (cmd_clipboard_get, 0),
        "clipboard_set":   (cmd_clipboard_set, 1),
        # UI element tree
        "tree":            (cmd_tree, [1, 2]),
        "find_element":    (cmd_find_element, 2),
        "click_element":   (cmd_click_element, 2),
        # Background actions (no focus stealing)
        "bg_click":        (cmd_bg_click, 3),
        "bg_right_click":  (cmd_bg_right_click, 3),
        "bg_double_click": (cmd_bg_double_click, 3),
        "post_keys":       (cmd_post_keys, 2),
        "post_click":      (cmd_post_click, 3),
        "post_right_click":(cmd_post_right_click, 3),
        # Webview/Chromium helpers
        "child_windows":   (cmd_child_windows, 1),
        "find_child":      (cmd_find_child, 2),
        # Window inspection
        "window_at":       (cmd_window_at, 2),
        "wait_idle":       (cmd_wait_idle, [1, 2]),
        "get_pixel":       (cmd_get_pixel, 3),
        # Menu & process
        "menu":            (cmd_menu, 2),
        "run":             (cmd_run, 1),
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
