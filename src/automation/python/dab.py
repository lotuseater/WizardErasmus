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
    prepare_window <hwnd> [x y w h focus] — Restore/move window on-screen for visual inspection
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

Background Text:
    post_text <hwnd> <text>         — Type text in background via WM_CHAR (no focus steal)

Tooltip:
    get_tooltip                     — Read currently visible tooltip text

OCR (requires winrt-Windows.Media.Ocr):
    ocr <hwnd> [x y w h]           — OCR text from window (optional region)
    ocr_click <hwnd> <text>        — Find text via OCR and click it

Image Matching (requires Pillow):
    find_image <hwnd> <template>   — Find template image in window screenshot
    click_image <hwnd> <template>  — Find template image and click its center

Element Waiting:
    wait_element <hwnd> <name> [timeout] — Wait for UI element to appear

CDP (Chrome DevTools Protocol — for Electron/Chromium):
    cdp_list [port]                 — List CDP debug targets
    cdp_eval <port> <expr>          — Evaluate JavaScript in browser tab
    cdp_click <port> <selector>     — Click DOM element by CSS selector
    cdp_text <port> <selector>      — Get text of DOM element
    cdp_elements <port> [selector]  — Discover page elements with text and geometry
    cdp_page_text <port> [selector] — Read visible page text or a subtree's text
    cdp_html <port> [selector]      — Get page HTML or a subtree's HTML/code

Window Inspection:
    window_at <x> <y>              — Identify window at screen coords (debug clicks)
    verify_target <hwnd> [x y]     — Check foreground/point ownership before typing or clicking
    wait_idle <hwnd> [timeout_s]    — Wait until window stops processing
    get_pixel <hwnd> <x> <y>       — Get pixel color at position (from screenshot)

Screen Capture & Mapping:
    screen_map <hwnd> [output_dir] — Capture screenshot + OCR hotspot map + window metadata
    capture_burst <hwnd> <output_dir> [fps] [duration_s]
                                   — Save a low-FPS frame sequence for debugging
    locate_visual <hwnd|png> [kind] [max] [roi] — Locate checkbox/button/input/dropdown/generic_box/captcha rects
    element_map <hwnd|png> [kind] [max] [roi]   — Combined visual/UIA/OCR control map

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
import tempfile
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

# DPI awareness context constants (handle values)
DPI_AWARENESS_CONTEXT_UNAWARE = ctypes.c_void_p(-1)
DPI_AWARENESS_CONTEXT_SYSTEM_AWARE = ctypes.c_void_p(-2)
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE = ctypes.c_void_p(-3)
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

# Make process per-monitor DPI aware V2 for correct coordinates on multi-monitor
_HAS_THREAD_DPI_CONTEXT = False
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    _HAS_THREAD_DPI_CONTEXT = True
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()  # Fallback
        except Exception:
            pass

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
ATTACH_PARENT_PROCESS = 0xFFFFFFFF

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


class _KEY_EVENT_UNION(ctypes.Union):
    _fields_ = [
        ("UnicodeChar", ctypes.wintypes.WCHAR),
        ("AsciiChar", ctypes.c_char),
    ]


class KEY_EVENT_RECORD(ctypes.Structure):
    _fields_ = [
        ("bKeyDown", ctypes.wintypes.BOOL),
        ("wRepeatCount", ctypes.wintypes.WORD),
        ("wVirtualKeyCode", ctypes.wintypes.WORD),
        ("wVirtualScanCode", ctypes.wintypes.WORD),
        ("uChar", _KEY_EVENT_UNION),
        ("dwControlKeyState", ctypes.wintypes.DWORD),
    ]


class _INPUT_RECORD_EVENT(ctypes.Union):
    _fields_ = [
        ("KeyEvent", KEY_EVENT_RECORD),
    ]


class INPUT_RECORD(ctypes.Structure):
    _fields_ = [
        ("EventType", ctypes.wintypes.WORD),
        ("Event", _INPUT_RECORD_EVENT),
    ]


class COORD(ctypes.Structure):
    _fields_ = [
        ("X", ctypes.c_short),
        ("Y", ctypes.c_short),
    ]


class SMALL_RECT(ctypes.Structure):
    _fields_ = [
        ("Left", ctypes.c_short),
        ("Top", ctypes.c_short),
        ("Right", ctypes.c_short),
        ("Bottom", ctypes.c_short),
    ]


class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", COORD),
        ("dwCursorPosition", COORD),
        ("wAttributes", ctypes.wintypes.WORD),
        ("srWindow", SMALL_RECT),
        ("dwMaximumWindowSize", COORD),
    ]


KEY_EVENT = 0x0001
LEFT_CTRL_PRESSED = 0x0008
RIGHT_CTRL_PRESSED = 0x0004
SHIFT_PRESSED = 0x0010
LEFT_ALT_PRESSED = 0x0002
RIGHT_ALT_PRESSED = 0x0001


kernel32.AttachConsole.argtypes = [ctypes.wintypes.DWORD]
kernel32.AttachConsole.restype = ctypes.wintypes.BOOL
kernel32.FreeConsole.argtypes = []
kernel32.FreeConsole.restype = ctypes.wintypes.BOOL
kernel32.CreateFileW.argtypes = [
    ctypes.wintypes.LPCWSTR,
    ctypes.wintypes.DWORD,
    ctypes.wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.wintypes.DWORD,
    ctypes.wintypes.DWORD,
    ctypes.wintypes.HANDLE,
]
kernel32.CreateFileW.restype = ctypes.wintypes.HANDLE
kernel32.WriteConsoleInputW.argtypes = [
    ctypes.wintypes.HANDLE,
    ctypes.POINTER(INPUT_RECORD),
    ctypes.wintypes.DWORD,
    ctypes.POINTER(ctypes.wintypes.DWORD),
]
kernel32.WriteConsoleInputW.restype = ctypes.wintypes.BOOL
kernel32.GetConsoleScreenBufferInfo.argtypes = [
    ctypes.wintypes.HANDLE,
    ctypes.POINTER(CONSOLE_SCREEN_BUFFER_INFO),
]
kernel32.GetConsoleScreenBufferInfo.restype = ctypes.wintypes.BOOL
kernel32.ReadConsoleOutputCharacterW.argtypes = [
    ctypes.wintypes.HANDLE,
    ctypes.wintypes.LPWSTR,
    ctypes.wintypes.DWORD,
    COORD,
    ctypes.POINTER(ctypes.wintypes.DWORD),
]
kernel32.ReadConsoleOutputCharacterW.restype = ctypes.wintypes.BOOL
kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
user32.VkKeyScanW.argtypes = [ctypes.wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
user32.MapVirtualKeyW.argtypes = [ctypes.wintypes.UINT, ctypes.wintypes.UINT]
user32.MapVirtualKeyW.restype = ctypes.wintypes.UINT
user32.IsIconic.argtypes = [ctypes.wintypes.HWND]
user32.IsIconic.restype = ctypes.wintypes.BOOL
user32.MoveWindow.argtypes = [
    ctypes.wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.wintypes.BOOL,
]
user32.MoveWindow.restype = ctypes.wintypes.BOOL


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


def _ensure_dpi_context():
    """Ensure current thread has per-monitor DPI V2 awareness context.
    Returns the old context to restore, or None if not needed.
    This fixes multi-monitor DPI issues where GetWindowRect and SetCursorPos
    must use the same DPI context to produce correct coordinates.
    """
    if not _HAS_THREAD_DPI_CONTEXT:
        return None
    try:
        old = user32.SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        return old
    except Exception:
        return None


def _restore_dpi_context(old):
    """Restore a previously saved thread DPI awareness context."""
    if old is not None:
        try:
            user32.SetThreadDpiAwarenessContext(old)
        except Exception:
            pass


def _get_cursor_pos():
    """Get current cursor position as (x, y) tuple."""
    pt = ctypes.wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _move_cursor_absolute_sendinput(screen_x, screen_y):
    """Move cursor using SendInput with MOUSEEVENTF_ABSOLUTE (virtual screen normalized).
    This is the most reliable method — bypasses DPI virtualisation issues with SetCursorPos.
    """
    vx, vy, vw, vh = _virtual_screen()
    # Normalize to 0..65535 across virtual screen
    norm_x = int((screen_x - vx) * 65535 / max(vw - 1, 1))
    norm_y = int((screen_y - vy) * 65535 / max(vh - 1, 1))
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi.dx = norm_x
    inp.union.mi.dy = norm_y
    inp.union.mi.mouseData = 0
    inp.union.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE
    inp.union.mi.time = 0
    inp.union.mi.dwExtraInfo = None
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


# Maximum acceptable cursor drift in pixels before triggering fallback
_CURSOR_DRIFT_TOLERANCE = 3


def _move_cursor(screen_x, screen_y):
    """Move cursor to screen coordinates with verification and fallback.

    Strategy:
    1. Try SetCursorPos (fast, works correctly when DPI context matches)
    2. Verify actual cursor position via GetCursorPos
    3. If cursor drifted (DPI mismatch), fall back to SendInput ABSOLUTE which
       uses virtual screen normalised coords and bypasses DPI virtualisation
    """
    sx, sy = int(screen_x), int(screen_y)
    old_ctx = _ensure_dpi_context()
    try:
        user32.SetCursorPos(sx, sy)
    finally:
        _restore_dpi_context(old_ctx)

    # Verify the cursor actually landed where we wanted
    ax, ay = _get_cursor_pos()
    drift = abs(ax - sx) + abs(ay - sy)
    if drift > _CURSOR_DRIFT_TOLERANCE:
        # SetCursorPos was virtualised — use SendInput ABSOLUTE as fallback
        _move_cursor_absolute_sendinput(sx, sy)
        # Second verification
        ax2, ay2 = _get_cursor_pos()
        drift2 = abs(ax2 - sx) + abs(ay2 - sy)
        if drift2 > _CURSOR_DRIFT_TOLERANCE:
            # Last resort: try SetCursorPos without DPI context (some edge cases)
            user32.SetCursorPos(sx, sy)


def _left_click(screen_x, screen_y):
    """Left click at screen coordinates with verified cursor positioning."""
    _move_cursor(screen_x, screen_y)
    time.sleep(0.04)
    _send_mouse_button(MOUSEEVENTF_LEFTDOWN)
    time.sleep(0.04)
    _send_mouse_button(MOUSEEVENTF_LEFTUP)


def _right_click_at(screen_x, screen_y):
    """Right click at screen coordinates."""
    _move_cursor(screen_x, screen_y)
    time.sleep(0.04)
    _send_mouse_button(MOUSEEVENTF_RIGHTDOWN)
    time.sleep(0.04)
    _send_mouse_button(MOUSEEVENTF_RIGHTUP)


def _double_click_at(screen_x, screen_y):
    """Double click at screen coordinates."""
    _left_click(screen_x, screen_y)
    time.sleep(0.06)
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

try:
    import numpy as _np
    HAS_NUMPY = True
except ImportError:
    _np = None
    HAS_NUMPY = False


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


def _rect_with_size(rect):
    """Return a copy of a rect with width and height fields."""
    if not rect:
        return None
    result = dict(rect)
    result["width"] = int(result["right"]) - int(result["left"])
    result["height"] = int(result["bottom"]) - int(result["top"])
    return result


def _virtual_screen_rect():
    x, y, w, h = _virtual_screen()
    return {"left": x, "top": y, "right": x + w, "bottom": y + h, "width": w, "height": h}


def _rect_intersects(a, b):
    if not a or not b:
        return False
    return not (
        int(a["right"]) <= int(b["left"]) or
        int(a["left"]) >= int(b["right"]) or
        int(a["bottom"]) <= int(b["top"]) or
        int(a["top"]) >= int(b["bottom"])
    )


def _rect_is_offscreen(rect):
    rect = _rect_with_size(rect)
    if not rect or rect["width"] <= 0 or rect["height"] <= 0:
        return True
    return not _rect_intersects(rect, _virtual_screen_rect())


def _get_window_text(hwnd):
    """Read a window title safely."""
    hwnd = int(hwnd)
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _get_window_class(hwnd):
    """Read a window class name safely."""
    hwnd = int(hwnd)
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _get_window_pid(hwnd):
    """Resolve the process id that owns a window."""
    hwnd = int(hwnd)
    pid = ctypes.wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _get_root_hwnd(hwnd):
    """Get the root ancestor for a window handle."""
    hwnd = int(hwnd)
    if hwnd <= 0:
        return 0
    root = user32.GetAncestor(hwnd, GA_ROOT)
    return int(root or hwnd)


def _describe_window(hwnd):
    """Build a compact description of a window handle."""
    hwnd = int(hwnd or 0)
    if hwnd <= 0:
        return None
    if not user32.IsWindow(hwnd):
        return None
    rect = _rect_with_size(_get_window_rect_raw(hwnd))
    return {
        "hwnd": hwnd,
        "root_hwnd": _get_root_hwnd(hwnd),
        "title": _get_window_text(hwnd),
        "class": _get_window_class(hwnd),
        "pid": _get_window_pid(hwnd),
        "visible": bool(user32.IsWindowVisible(hwnd)),
        "is_minimized": bool(user32.IsIconic(hwnd)),
        "is_offscreen": _rect_is_offscreen(rect),
        "is_foreground": int(user32.GetForegroundWindow() or 0) == hwnd,
        "rect": rect,
        "virtual_screen": _virtual_screen_rect(),
    }


def _point_window_info(screen_x, screen_y):
    """Describe the direct and root windows at a screen coordinate."""
    x, y = int(screen_x), int(screen_y)
    pt = ctypes.wintypes.POINT(x, y)
    hwnd = int(user32.WindowFromPoint(pt) or 0)
    if hwnd <= 0:
        return None
    root = _get_root_hwnd(hwnd)
    return {
        "screen": [x, y],
        "direct": _describe_window(hwnd),
        "root": _describe_window(root),
    }


def _target_match(expected_hwnd, observed_hwnd):
    """Check whether two hwnd values belong to the same root window."""
    expected = int(expected_hwnd or 0)
    observed = int(observed_hwnd or 0)
    if expected <= 0 or observed <= 0:
        return False
    return _get_root_hwnd(expected) == _get_root_hwnd(observed)


def _capture_root_dir(explicit_dir=None):
    """Resolve the directory used for captured screenshots/evidence."""
    base = (explicit_dir or os.environ.get("WIZARD_DAB_CAPTURE_DIR") or "").strip()
    if not base:
        return None
    os.makedirs(base, exist_ok=True)
    return base


def _timestamp_slug():
    """Generate a filesystem-friendly timestamp for captures."""
    return time.strftime("%Y%m%d-%H%M%S") + f"-{int((time.time() % 1) * 1000):03d}"


def _write_json_file(path, payload):
    """Write JSON metadata sidecars for captures."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False, default=str)


def _save_png_from_pixels(width, height, pixels, path):
    """Persist BGRA pixel data to a PNG file."""
    if not HAS_PIL:
        raise RuntimeError("Pillow required for PNG capture. Install: pip install Pillow")
    from PIL import Image

    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    image = Image.frombuffer("RGBA", (int(width), int(height)), pixels, "raw", "BGRA", 0, 1)
    image.save(path)
    return path


def _capture_png(hwnd, path, region=None):
    """Capture a window (or region) directly to a PNG."""
    width, height, pixels = _capture_window_pixels(hwnd, region)
    if not pixels:
        raise RuntimeError("Failed to capture window")
    _save_png_from_pixels(width, height, pixels, path)
    return {"path": path, "size": [int(width), int(height)]}


def _maybe_capture_action(hwnd, action_name, stage, metadata=None):
    """Capture a before/after evidence frame when DAB capture dir is configured."""
    root = _capture_root_dir()
    if not root:
        return None
    filename = f"{_timestamp_slug()}-{action_name}-{stage}-hwnd{int(hwnd)}.png"
    png_path = os.path.join(root, filename)
    meta_path = os.path.splitext(png_path)[0] + ".json"
    try:
        capture = _capture_png(hwnd, png_path)
        payload = {
            "action": action_name,
            "stage": stage,
            "captured_at": time.time(),
            "window": _describe_window(hwnd),
            "capture": capture,
            "metadata": metadata or {},
        }
        _write_json_file(meta_path, payload)
        return {"path": png_path, "metadata_path": meta_path, "size": capture["size"]}
    except Exception as exc:
        return {"status": "error", "msg": str(exc), "path": png_path, "metadata_path": meta_path}


def _verify_foreground_target(hwnd):
    """Check whether the foreground window still belongs to the expected root."""
    expected = _describe_window(hwnd)
    foreground = _describe_window(user32.GetForegroundWindow())
    ok = bool(expected and foreground and _target_match(expected["hwnd"], foreground["hwnd"]))
    return {
        "ok": ok,
        "expected": expected,
        "foreground": foreground,
    }


def _verify_click_target(hwnd, screen_x, screen_y):
    """Check that a click point is owned by the expected target window."""
    expected = _describe_window(hwnd)
    point = _point_window_info(screen_x, screen_y)
    point_direct = (point or {}).get("direct") or {}
    point_root = (point or {}).get("root") or {}
    point_hwnd = int(point_direct.get("hwnd") or point_root.get("hwnd") or 0)
    foreground_check = _verify_foreground_target(hwnd)
    return {
        "ok": bool(expected and point and _target_match(expected["hwnd"], point_hwnd) and foreground_check["ok"]),
        "expected": expected,
        "point": point,
        "foreground": foreground_check.get("foreground"),
        "foreground_ok": foreground_check.get("ok", False),
    }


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

    Strategy: Force the thread into per-monitor DPI V2 context so that
    GetWindowRect and SetCursorPos share the same coordinate system (physical
    pixels). This avoids all the DPI-awareness-level guesswork.

    Fallback: if SetThreadDpiAwarenessContext is unavailable (pre-Win10 1703),
    use the legacy approach based on detected process DPI awareness.
    """
    hwnd_int = int(hwnd)
    x, y = int(x), int(y)

    # Preferred: use per-monitor V2 context for both GetWindowRect and SetCursorPos
    old_ctx = _ensure_dpi_context()
    try:
        rect = _get_window_rect_raw(hwnd_int)
        if not rect:
            raise ValueError(f"Window {hwnd} not found")

        if old_ctx is not None or _PROCESS_DPI_AWARENESS == 2:
            # In per-monitor context: GetWindowRect returns physical pixels,
            # screenshot coords are physical pixels, simple addition works.
            return rect["left"] + x, rect["top"] + y
    finally:
        _restore_dpi_context(old_ctx)

    # Legacy fallback: GetWindowRect may return virtualised coordinates.
    # Scale the screenshot pixel offset to match the coordinate space.
    rect = _get_window_rect_raw(hwnd_int)
    if not rect:
        raise ValueError(f"Window {hwnd} not found")

    window_dpi = _get_dpi_for_window(hwnd_int)

    if _PROCESS_DPI_AWARENESS == 1:
        coord_space_dpi = _get_system_dpi()
    elif _PROCESS_DPI_AWARENESS == 0:
        coord_space_dpi = 96
    else:
        coord_space_dpi = window_dpi

    if window_dpi > 0 and window_dpi != coord_space_dpi:
        scale = coord_space_dpi / window_dpi
        x = round(x * scale)
        y = round(y * scale)

    return rect["left"] + x, rect["top"] + y


def _focus_window(hwnd):
    """Bring window to foreground using Win32 API with AttachThreadInput trick.
    Restores if minimized. Uses thread attachment to bypass foreground lock.
    Waits for window rect to stabilise (handles restore/maximize animation).
    """
    hwnd = int(hwnd)
    was_minimized = bool(user32.IsIconic(hwnd))
    if was_minimized:
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.3)  # longer wait for restore animation

    # Already foreground? Skip the expensive AttachThreadInput dance
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        time.sleep(0.02)
        return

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

    # Wait for window rect to stabilise (animation settling)
    # Check twice with a short gap — if rect unchanged, window is stable
    rect1 = _get_window_rect_raw(hwnd)
    time.sleep(0.06)
    rect2 = _get_window_rect_raw(hwnd)
    if rect1 != rect2:
        # Still animating — give it more time
        time.sleep(0.1)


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
    j({"status": "ok", "windows": windows})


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
    j({"status": "ok", "matches": matches})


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
    rect = _rect_with_size(_get_window_rect_raw(hwnd))
    if rect:
        scale = _get_dpi_scale(hwnd)
        j({"status": "ok", "rect": rect, "dpi_scale": scale,
           "is_minimized": bool(user32.IsIconic(int(hwnd))),
           "is_offscreen": _rect_is_offscreen(rect),
           "virtual_screen": _virtual_screen_rect(),
           "window_dpi": _get_dpi_for_window(hwnd),
           "system_dpi": _get_system_dpi(),
           "process_dpi_awareness": _PROCESS_DPI_AWARENESS})
    else:
        j({"status": "error", "msg": f"Window {hwnd} not found"})


def _truthy_flag(value):
    return str(value).strip().lower() not in ("0", "false", "no", "off")


def cmd_prepare_window(hwnd, x="80", y="80", w="1280", h="900", focus="1"):
    """Restore a window and move it on-screen when it is minimized/off-screen/tiny."""
    hwnd_int = int(hwnd)
    if hwnd_int <= 0 or not user32.IsWindow(hwnd_int):
        j({"status": "error", "msg": f"Window {hwnd} not found"})
        return

    before = _describe_window(hwnd_int)
    restored = False
    moved = False
    focused = False
    move_error = None

    if bool(user32.IsIconic(hwnd_int)):
        user32.ShowWindow(hwnd_int, SW_RESTORE)
        restored = True
        time.sleep(0.25)

    rect = _rect_with_size(_get_window_rect_raw(hwnd_int))
    too_small = not rect or rect["width"] < 200 or rect["height"] < 100
    if _rect_is_offscreen(rect) or too_small:
        target = {
            "left": int(float(x)),
            "top": int(float(y)),
            "width": max(200, int(float(w))),
            "height": max(100, int(float(h))),
        }
        ok = bool(user32.MoveWindow(
            hwnd_int,
            target["left"],
            target["top"],
            target["width"],
            target["height"],
            True,
        ))
        moved = ok
        if not ok:
            move_error = ctypes.get_last_error()
        time.sleep(0.2)
    else:
        target = None

    if _truthy_flag(focus):
        try:
            _focus_window(hwnd_int)
            focused = True
        except Exception as e:
            j({
                "status": "error",
                "msg": f"Window prepared but focus failed: {e}",
                "before": before,
                "after": _describe_window(hwnd_int),
                "restored": restored,
                "moved": moved,
                "move_error": move_error,
                "target_rect": target,
            })
            return

    j({
        "status": "ok",
        "hwnd": hwnd_int,
        "before": before,
        "after": _describe_window(hwnd_int),
        "restored": restored,
        "moved": moved,
        "focused": focused,
        "move_error": move_error,
        "target_rect": target,
    })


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
    try:
        result = _capture_png(int(hwnd), path)
        j({"status": "ok", **result})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def _is_hwnd_source(source):
    try:
        hwnd = int(str(source), 0)
    except Exception:
        return False, 0
    return bool(hwnd > 0 and user32.IsWindow(hwnd)), hwnd


def _load_visual_source(source):
    if not HAS_PIL:
        raise RuntimeError("Pillow required for visual location. Install: pip install Pillow")
    from PIL import Image

    is_hwnd, hwnd = _is_hwnd_source(source)
    if is_hwnd:
        width, height, pixels = _capture_window_pixels(hwnd)
        if not pixels:
            raise RuntimeError(f"Failed to capture window {hwnd}")
        image = Image.frombuffer("RGBA", (width, height), pixels, "raw", "BGRA", 0, 1).convert("RGB")
        return image, {
            "type": "window",
            "hwnd": hwnd,
            "window": _describe_window(hwnd),
            "coordinate_space": "window",
        }

    path = os.path.abspath(source)
    image = Image.open(path).convert("RGB")
    return image, {"type": "image", "path": path, "coordinate_space": "image"}


def _parse_visual_roi(roi):
    if not roi:
        return None
    text = str(roi).strip()
    if not text:
        return None
    try:
        if text.startswith("{"):
            data = json.loads(text)
            if all(k in data for k in ("left", "top", "right", "bottom")):
                return (
                    int(float(data["left"])),
                    int(float(data["top"])),
                    int(float(data["right"])) - int(float(data["left"])),
                    int(float(data["bottom"])) - int(float(data["top"])),
                )
            return (
                int(float(data.get("x", data.get("left", 0)))),
                int(float(data.get("y", data.get("top", 0)))),
                int(float(data.get("w", data.get("width")))),
                int(float(data.get("h", data.get("height")))),
            )
        parts = [int(float(p.strip())) for p in re.split(r"[,x ]+", text) if p.strip()]
        if len(parts) == 4:
            return tuple(parts)
    except Exception:
        return None
    return None


def _rect_payload(left, top, right, bottom):
    left = int(round(left))
    top = int(round(top))
    right = int(round(right))
    bottom = int(round(bottom))
    return {
        "left": left,
        "top": top,
        "right": right,
        "bottom": bottom,
        "width": right - left,
        "height": bottom - top,
    }


def _rect_from_any(rect):
    if not rect:
        return None
    if isinstance(rect, (list, tuple)) and len(rect) >= 4:
        return _rect_payload(rect[0], rect[1], rect[2], rect[3])
    if isinstance(rect, dict):
        if all(k in rect for k in ("left", "top", "right", "bottom")):
            return _rect_payload(rect["left"], rect["top"], rect["right"], rect["bottom"])
        if all(k in rect for k in ("x", "y", "w", "h")):
            return _rect_payload(rect["x"], rect["y"], rect["x"] + rect["w"], rect["y"] + rect["h"])
        if all(k in rect for k in ("x", "y", "width", "height")):
            return _rect_payload(rect["x"], rect["y"], rect["x"] + rect["width"], rect["y"] + rect["height"])
    return None


def _rect_area(rect):
    return max(0, int(rect["width"])) * max(0, int(rect["height"]))


def _rect_intersection_area(a, b):
    if not a or not b:
        return 0
    left = max(int(a["left"]), int(b["left"]))
    top = max(int(a["top"]), int(b["top"]))
    right = min(int(a["right"]), int(b["right"]))
    bottom = min(int(a["bottom"]), int(b["bottom"]))
    return max(0, right - left) * max(0, bottom - top)


def _rect_iou(a, b):
    inter = _rect_intersection_area(a, b)
    if inter <= 0:
        return 0.0
    union = max(1, _rect_area(a) + _rect_area(b) - inter)
    return inter / union


def _rect_center_point(rect):
    return {
        "x": int(round((rect["left"] + rect["right"]) / 2)),
        "y": int(round((rect["top"] + rect["bottom"]) / 2)),
    }


def _rect_overlap_ratio_y(a, b):
    if not a or not b:
        return 0.0
    overlap = max(0, min(a["bottom"], b["bottom"]) - max(a["top"], b["top"]))
    return overlap / max(1, min(a["height"], b["height"]))


def _rect_overlap_ratio_x(a, b):
    if not a or not b:
        return 0.0
    overlap = max(0, min(a["right"], b["right"]) - max(a["left"], b["left"]))
    return overlap / max(1, min(a["width"], b["width"]))


def _rect_contains(outer, inner, padding=0):
    return (
        outer["left"] <= inner["left"] + padding and
        outer["top"] <= inner["top"] + padding and
        outer["right"] >= inner["right"] - padding and
        outer["bottom"] >= inner["bottom"] - padding
    )


def _clip_rect(rect, width, height):
    return _rect_payload(
        max(0, rect["left"]),
        max(0, rect["top"]),
        min(width, rect["right"]),
        min(height, rect["bottom"]),
    )


def _add_screen_fields(candidate, source_meta):
    window = (source_meta or {}).get("window")
    if not window or not window.get("rect"):
        return candidate
    wr = window["rect"]
    rect = candidate["rect"]
    candidate["screen_rect"] = _rect_payload(
        wr["left"] + rect["left"],
        wr["top"] + rect["top"],
        wr["left"] + rect["right"],
        wr["top"] + rect["bottom"],
    )
    click = candidate.get("click_point") or candidate.get("center")
    if click:
        candidate["screen_click_point"] = {
            "x": wr["left"] + click["x"],
            "y": wr["top"] + click["y"],
        }
    center = candidate.get("center")
    if center:
        candidate["screen_center"] = {
            "x": wr["left"] + center["x"],
            "y": wr["top"] + center["y"],
        }
    return candidate


def _candidate_payload(left, top, right, bottom, score, kind, offset=(0, 0), scale=1.0, source_meta=None):
    ox, oy = offset
    inv = 1.0 / max(scale, 0.0001)
    left = ox + left * inv
    top = oy + top * inv
    right = ox + right * inv
    bottom = oy + bottom * inv
    rect = _rect_payload(left, top, right, bottom)
    inset = max(2, min(8, int(min(rect["width"], rect["height"]) * 0.16)))
    inner = _rect_payload(
        rect["left"] + inset,
        rect["top"] + inset,
        rect["right"] - inset,
        rect["bottom"] - inset,
    )
    candidate = {
        "kind": kind,
        "score": round(float(score), 3),
        "rect": rect,
        "outer_rect": rect,
        "inner_rect": inner,
        "center": {
            "x": int((rect["left"] + rect["right"]) / 2),
            "y": int((rect["top"] + rect["bottom"]) / 2),
        },
    }
    candidate["click_point"] = dict(candidate["center"])
    candidate["confidence"] = candidate["score"]
    candidate["source_layers"] = ["visual"]
    candidate["label_source"] = "none"
    return _add_screen_fields(candidate, source_meta)


def _normalize_visual_kind(kind):
    kind = str(kind or "generic_box").strip().lower().replace("-", "_")
    aliases = {
        "combo": "dropdown",
        "combo_box": "dropdown",
        "combobox": "dropdown",
        "dropdown_list": "dropdown",
        "drop_down": "dropdown",
        "select": "dropdown",
        "selectbox": "dropdown",
        "textbox": "input",
        "text_box": "input",
        "edit": "input",
        "field": "input",
        "check_box": "checkbox",
        "control": "all",
        "controls": "all",
        "standard_controls": "all",
    }
    return aliases.get(kind, kind)


def _visual_kind_constraints(kind):
    kind = _normalize_visual_kind(kind)
    if kind == "checkbox":
        return {"min_w": 8, "max_w": 82, "min_h": 8, "max_h": 82, "min_aspect": 0.65, "max_aspect": 1.45}
    if kind == "input":
        return {"min_w": 48, "max_w": 6000, "min_h": 13, "max_h": 96, "min_aspect": 1.75, "max_aspect": 80.0}
    if kind == "dropdown":
        return {"min_w": 48, "max_w": 6000, "min_h": 13, "max_h": 96, "min_aspect": 1.45, "max_aspect": 80.0}
    if kind == "button":
        return {"min_w": 30, "max_w": 6000, "min_h": 14, "max_h": 110, "min_aspect": 0.95, "max_aspect": 80.0}
    return {"min_w": 8, "max_w": 6000, "min_h": 8, "max_h": 6000, "min_aspect": 0.05, "max_aspect": 80.0}


def _visual_dims_match(kind, width, height):
    c = _visual_kind_constraints(kind)
    if width < c["min_w"] or width > c["max_w"] or height < c["min_h"] or height > c["max_h"]:
        return False
    aspect = width / max(1, height)
    return c["min_aspect"] <= aspect <= c["max_aspect"]


def _line_runs_from_mask(mask, min_len):
    if not HAS_NUMPY:
        return []
    coords = _np.flatnonzero(mask)
    if coords.size == 0:
        return []
    breaks = _np.flatnonzero(_np.diff(coords) > 1) + 1
    starts = _np.r_[0, breaks]
    ends = _np.r_[breaks - 1, coords.size - 1]
    runs = []
    for start, end in zip(starts, ends):
        left = int(coords[int(start)])
        right = int(coords[int(end)]) + 1
        if right - left >= min_len:
            runs.append((left, right))
    return runs


def _visual_edge_mask_numpy(image):
    if not HAS_NUMPY:
        return None
    try:
        arr = _np.asarray(image.convert("L"), dtype=_np.int16)
        height, width = arr.shape
        if width < 3 or height < 3:
            return _np.zeros((height, width), dtype=_np.bool_)
        center = arr[1:-1, 1:-1]
        mask = _np.zeros((height, width), dtype=_np.bool_)
        mask[1:-1, 1:-1] = (
            (center < 95) |
            (_np.abs(center - arr[1:-1, 2:]) > 45) |
            (_np.abs(center - arr[2:, 1:-1]) > 45)
        )
        return mask
    except Exception:
        return None


def _horizontal_runs_numpy(mask, min_len, max_len):
    try:
        padded = _np.pad(mask, ((0, 0), (1, 1)), mode="constant", constant_values=False)
        starts_y, starts_x = _np.nonzero(padded[:, 1:] & ~padded[:, :-1])
        ends_y, ends_x = _np.nonzero(~padded[:, 1:] & padded[:, :-1])
        if starts_x.size == 0 or starts_x.size != ends_x.size:
            return []
        lengths = ends_x - starts_x
        keep = (lengths >= int(min_len)) & (lengths <= int(max_len))
        if not keep.any():
            return []
        return list(zip(
            starts_y[keep].astype(_np.int64).tolist(),
            starts_x[keep].astype(_np.int64).tolist(),
            ends_x[keep].astype(_np.int64).tolist(),
        ))
    except Exception:
        return []


def _fast_visual_rect_components_numpy(image, kind):
    """Find rectangular controls from horizontal/vertical edge projections.

    This avoids full connected-component walks for standard controls. It is
    intentionally conservative and falls back to the older component path when
    the image does not contain line-like control borders.
    """
    if not HAS_NUMPY:
        return None
    mask = _visual_edge_mask_numpy(image)
    if mask is None:
        return None
    height, width = mask.shape
    if width < 8 or height < 8:
        return []

    c = _visual_kind_constraints(kind)
    kind = _normalize_visual_kind(kind)
    if kind == "checkbox":
        min_run = 8
        max_run = c["max_w"] + 8
    elif kind in ("input", "dropdown"):
        min_run = 40
        max_run = c["max_w"]
    elif kind == "button":
        min_run = 24
        max_run = c["max_w"]
    else:
        min_run = max(8, min(24, int(c["min_w"] * 0.45)))
        max_run = c["max_w"]
    h_runs = _horizontal_runs_numpy(mask, min_run, max_run)
    if not h_runs:
        return []

    buckets = {}
    quantum = 6
    for run in h_runs:
        _, left, right = run
        key = (int(round(left / quantum)), int(round(right / quantum)))
        buckets.setdefault(key, []).append(run)
    max_height = min(height, c["max_h"] + 6)
    min_height = max(6, c["min_h"] - 3)
    components = []

    for runs in buckets.values():
        runs.sort(key=lambda run: (run[0], run[1], run[2]))
        groups = []
        for y, left, right in runs:
            if groups and y <= groups[-1]["bottom"] + 2:
                groups[-1]["bottom"] = y
                groups[-1]["left"] = min(groups[-1]["left"], left)
                groups[-1]["right"] = max(groups[-1]["right"], right)
            else:
                groups.append({"top": y, "bottom": y, "left": left, "right": right})

        for idx, top_group in enumerate(groups[:-1]):
            for bottom_group in groups[idx + 1:idx + 2]:
                top_y = top_group["top"]
                bottom_y = bottom_group["bottom"]
                rect_h = bottom_y - top_y + 1
                if rect_h < min_height:
                    continue
                if rect_h > max_height:
                    break

                top_left, top_right = top_group["left"], top_group["right"]
                bottom_left, bottom_right = bottom_group["left"], bottom_group["right"]
                left_delta = abs(top_left - bottom_left)
                right_delta = abs(top_right - bottom_right)
                left = min(top_left, bottom_left)
                right = max(top_right, bottom_right)
                rect_w = right - left
                if rect_w <= 0 or not _visual_dims_match(kind, rect_w, rect_h):
                    continue
                tolerance = max(5, int(rect_w * 0.08))
                overlap = min(top_right, bottom_right) - max(top_left, bottom_left)
                if overlap < max(c["min_w"] * 0.6, rect_w * 0.55):
                    continue
                if left_delta > tolerance or right_delta > tolerance:
                    continue

                y1 = max(0, top_y)
                y2 = min(height, bottom_y + 1)
                left_band = mask[y1:y2, max(0, left - 2):min(width, left + 3)]
                right_band = mask[y1:y2, max(0, right - 3):min(width, right + 2)]
                if left_band.size == 0 or right_band.size == 0:
                    continue
                left_coverage = int(left_band.any(axis=1).sum())
                right_coverage = int(right_band.any(axis=1).sum())
                min_vertical = max(5, int(rect_h * 0.42))
                if left_coverage < min_vertical or right_coverage < min_vertical:
                    continue

                top_coverage = int(mask[max(0, top_y - 1):min(height, top_y + 2), left:right].any(axis=0).sum())
                bottom_coverage = int(mask[max(0, bottom_y - 1):min(height, bottom_y + 2), left:right].any(axis=0).sum())
                count = max(16, top_coverage + bottom_coverage + left_coverage + right_coverage)
                components.append((left, top_y, right, bottom_y + 1, count))

    return _dedupe_visual_components(components)


def _dedupe_visual_components(components):
    deduped = []
    for left, top, right, bottom, count in sorted(
        components,
        key=lambda item: (-(item[4]), item[1], item[0])
    ):
        rect = _rect_payload(left, top, right, bottom)
        duplicate = False
        for existing in deduped:
            er = _rect_payload(existing[0], existing[1], existing[2], existing[3])
            if _rect_iou(rect, er) >= 0.78:
                duplicate = True
                break
        if not duplicate:
            deduped.append((left, top, right, bottom, count))
    return deduped


def _rect_has_dropdown_arrow(image, rect):
    if not HAS_NUMPY or not rect:
        return False
    try:
        left = max(rect["left"] + 4, rect["right"] - max(18, min(34, rect["width"] // 3)))
        right = max(left + 1, rect["right"] - 4)
        top = rect["top"] + max(3, rect["height"] // 5)
        bottom = rect["bottom"] - max(3, rect["height"] // 5)
        if right <= left or bottom <= top:
            return False
        crop = image.crop((left, top, right, bottom)).convert("L")
        arr = _np.asarray(crop, dtype=_np.int16)
        dark = arr < 120
        dark_count = int(dark.sum())
        if dark_count < 3:
            return False
        ys, xs = _np.nonzero(dark)
        if xs.size == 0 or ys.size == 0:
            return False
        w = int(xs.max() - xs.min() + 1)
        h = int(ys.max() - ys.min() + 1)
        return 3 <= w <= 18 and 2 <= h <= 18 and dark_count <= max(60, arr.size * 0.30)
    except Exception:
        return False


def _dark_mask_numpy(image):
    if not HAS_NUMPY:
        return None
    try:
        return _np.asarray(image.convert("L"), dtype=_np.int16) < 120
    except Exception:
        return None


def _rect_has_dropdown_arrow_in_dark_mask(dark_mask, rect):
    if dark_mask is None or not rect:
        return False
    try:
        height, width = dark_mask.shape
        left = max(rect["left"] + 4, rect["right"] - max(18, min(34, rect["width"] // 3)))
        right = max(left + 1, rect["right"] - 4)
        top = rect["top"] + max(3, rect["height"] // 5)
        bottom = rect["bottom"] - max(3, rect["height"] // 5)
        left = max(0, min(width, int(left)))
        right = max(0, min(width, int(right)))
        top = max(0, min(height, int(top)))
        bottom = max(0, min(height, int(bottom)))
        if right <= left or bottom <= top:
            return False
        dark = dark_mask[top:bottom, left:right]
        dark_count = int(dark.sum())
        if dark_count < 3:
            return False
        ys, xs = _np.nonzero(dark)
        if xs.size == 0 or ys.size == 0:
            return False
        w = int(xs.max() - xs.min() + 1)
        h = int(ys.max() - ys.min() + 1)
        return 3 <= w <= 18 and 2 <= h <= 18 and dark_count <= max(60, dark.size * 0.30)
    except Exception:
        return False


def _visual_edge_components(image):
    if HAS_NUMPY:
        components = _visual_edge_components_numpy(image)
        if components is not None:
            return components
    gray = image.convert("L")
    width, height = gray.size
    pix = gray.load()
    mask = bytearray(width * height)

    for y in range(1, height - 1):
        row = y * width
        for x in range(1, width - 1):
            g = pix[x, y]
            if (
                g < 95 or
                abs(g - pix[x + 1, y]) > 45 or
                abs(g - pix[x, y + 1]) > 45
            ):
                mask[row + x] = 1

    seen = bytearray(width * height)
    components = []
    for y in range(height):
        for x in range(width):
            start = y * width + x
            if not mask[start] or seen[start]:
                continue
            stack = [(x, y)]
            seen[start] = 1
            min_x = max_x = x
            min_y = max_y = y
            count = 0
            while stack:
                cx, cy = stack.pop()
                count += 1
                if cx < min_x:
                    min_x = cx
                if cx > max_x:
                    max_x = cx
                if cy < min_y:
                    min_y = cy
                if cy > max_y:
                    max_y = cy
                for ny in (cy - 1, cy, cy + 1):
                    if ny < 0 or ny >= height:
                        continue
                    base = ny * width
                    for nx in (cx - 1, cx, cx + 1):
                        if nx < 0 or nx >= width:
                            continue
                        idx = base + nx
                        if mask[idx] and not seen[idx]:
                            seen[idx] = 1
                            stack.append((nx, ny))
            if count >= 16:
                components.append((min_x, min_y, max_x + 1, max_y + 1, count))
    return components


def _visual_edge_components_numpy(image):
    try:
        arr = _np.asarray(image.convert("L"), dtype=_np.int16)
        height, width = arr.shape
        if width < 3 or height < 3:
            return []
        center = arr[1:-1, 1:-1]
        mask = _np.zeros((height, width), dtype=_np.bool_)
        mask[1:-1, 1:-1] = (
            (center < 95) |
            (_np.abs(center - arr[1:-1, 2:]) > 45) |
            (_np.abs(center - arr[2:, 1:-1]) > 45)
        )
        ys, xs = _np.nonzero(mask)
        remaining = set((ys.astype(_np.int64) * width + xs.astype(_np.int64)).tolist())
        components = []
        offsets = (-width - 1, -width, -width + 1, -1, 1, width - 1, width, width + 1)
        while remaining:
            start = remaining.pop()
            stack = [start]
            min_x = max_x = start % width
            min_y = max_y = start // width
            count = 0
            while stack:
                idx = stack.pop()
                count += 1
                y = idx // width
                x = idx - (y * width)
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
                for offset in offsets:
                    nidx = idx + offset
                    if nidx not in remaining:
                        continue
                    ny = nidx // width
                    nx = nidx - (ny * width)
                    if abs(nx - x) > 1 or abs(ny - y) > 1:
                        continue
                    remaining.remove(nidx)
                    stack.append(nidx)
            if count >= 16:
                components.append((min_x, min_y, max_x + 1, max_y + 1, count))
        return components
    except Exception:
        return None


def _score_visual_component(kind, width, height, edge_count):
    kind = _normalize_visual_kind(kind)
    if width < 8 or height < 8:
        return None
    aspect = width / max(1, height)
    perimeter = max(1, 2 * (width + height))
    edge_density = min(1.0, edge_count / perimeter)

    if kind == "checkbox":
        if 10 <= width <= 80 and 10 <= height <= 80 and 0.70 <= aspect <= 1.35:
            return 0.65 + 0.25 * (1.0 - min(abs(width - height) / max(width, height), 1.0)) + 0.10 * edge_density
        return None
    if kind == "input":
        if width >= 60 and 14 <= height <= 80 and aspect >= 2.0:
            return min(1.0, 0.50 + aspect / 10.0 + 0.10 * edge_density)
        return None
    if kind == "dropdown":
        if width >= 54 and 14 <= height <= 88 and aspect >= 1.45:
            return min(1.0, 0.54 + aspect / 11.0 + 0.10 * edge_density)
        return None
    if kind == "button":
        if width >= 40 and 16 <= height <= 90 and aspect >= 1.2:
            return min(1.0, 0.45 + aspect / 8.0 + 0.10 * edge_density)
        return None
    if kind == "generic_box":
        if width >= 8 and height >= 8:
            return min(1.0, 0.35 + min(width * height, 50000) / 100000.0 + 0.15 * edge_density)
        return None
    return None


def _is_challenge_kind(kind):
    return kind in ("captcha", "capture", "challenge", "turnstile")


def _challenge_candidate_payload(outer, checkbox, score, kind, source_meta=None):
    click = dict(checkbox.get("center") or {
        "x": int(round((checkbox["rect"]["left"] + checkbox["rect"]["right"]) / 2)),
        "y": int(round((checkbox["rect"]["top"] + checkbox["rect"]["bottom"]) / 2)),
    })
    candidate = {
        "kind": kind,
        "score": round(float(score), 3),
        "rect": outer,
        "outer_rect": outer,
        "inner_rect": checkbox["rect"],
        "checkbox_rect": checkbox["rect"],
        "checkbox_inner_rect": checkbox.get("inner_rect"),
        "center": {
            "x": int(round((outer["left"] + outer["right"]) / 2)),
            "y": int(round((outer["top"] + outer["bottom"]) / 2)),
        },
        "click_point": click,
    }
    return _add_screen_fields(candidate, source_meta)


def _locate_visual_challenge_candidates(image, kind="captcha", max_candidates=5, roi=None, source_meta=None):
    work, offset, scale = _visual_work_for_roi(image, roi)
    checkboxes = []
    boxes = []
    for left, top, right, bottom, count in _visual_edge_components(work):
        width = right - left
        height = bottom - top
        checkbox_score = _score_visual_component("checkbox", width, height, count)
        if checkbox_score is not None:
            checkboxes.append(_candidate_payload(left, top, right, bottom, checkbox_score, "checkbox", offset, scale, source_meta))
        box_score = _score_visual_component("generic_box", width, height, count)
        if box_score is not None:
            boxes.append(_candidate_payload(left, top, right, bottom, box_score, "generic_box", offset, scale, source_meta))
    checkboxes.sort(key=lambda item: item["score"], reverse=True)
    boxes.sort(key=lambda item: item["score"], reverse=True)
    checkboxes = checkboxes[:25]
    boxes = boxes[:80]
    candidates = []
    for checkbox in checkboxes:
        cb = checkbox["rect"]
        cb_area = max(1, _rect_area(cb))
        containers = [
            box["rect"] for box in boxes
            if _rect_area(box["rect"]) >= cb_area * 3 and _rect_contains(box["rect"], cb, padding=2)
        ]
        if containers:
            outer = sorted(containers, key=_rect_area)[0]
        else:
            outer = _clip_rect(
                _rect_payload(cb["left"] - 16, cb["top"] - 16, cb["right"] + 260, cb["bottom"] + 34),
                image.width,
                image.height,
            )
        area_bonus = min(0.12, _rect_area(outer) / max(1, image.width * image.height) * 0.30)
        score = min(1.0, checkbox["score"] + area_bonus)
        candidates.append(_challenge_candidate_payload(outer, checkbox, score, kind, source_meta))

    candidates.sort(key=lambda item: item["score"], reverse=True)
    return candidates[:max(1, int(max_candidates))]


def _visual_work_for_roi(image, roi=None):
    offset = (0, 0)
    work = image
    if roi:
        rx, ry, rw, rh = roi
        rx = max(0, int(rx))
        ry = max(0, int(ry))
        rw = max(1, int(rw))
        rh = max(1, int(rh))
        work = image.crop((rx, ry, min(image.width, rx + rw), min(image.height, ry + rh)))
        offset = (rx, ry)

    scale = 1.0
    max_dim = max(work.size)
    if max_dim > 1600:
        scale = 1600.0 / max_dim
        work = work.resize((max(1, int(work.width * scale)), max(1, int(work.height * scale))))
    return work, offset, scale


def _locate_visual_candidates(image, kind="generic_box", max_candidates=5, roi=None, source_meta=None):
    kind = _normalize_visual_kind(kind)
    if kind in ("all", "*"):
        candidates = []
        per_kind_max = max(5, int(max_candidates))
        for visual_kind in ("checkbox", "dropdown", "input", "button"):
            candidates.extend(_locate_visual_candidates(image, visual_kind, per_kind_max, roi, source_meta))
        # Visual-only classification is intentionally raw here: without text or
        # UIA, the same rectangle can plausibly be an input, dropdown, or button.
        # element_map performs semantic dedupe after label/UIA fusion.
        candidates.sort(key=lambda item: item.get("score", 0.0), reverse=True)
        return candidates[:max(1, int(max_candidates))]
    if _is_challenge_kind(kind):
        return _locate_visual_challenge_candidates(image, kind, max_candidates, roi, source_meta)
    if kind not in ("checkbox", "button", "input", "dropdown", "generic_box"):
        raise ValueError("kind must be all, checkbox, button, input, dropdown, combobox, generic_box, captcha, capture, challenge, or turnstile")

    work, offset, scale = _visual_work_for_roi(image, roi)
    candidates = []
    components = _fast_visual_rect_components_numpy(work, kind)
    if components is None or not components:
        components = _visual_edge_components(work)
    for left, top, right, bottom, count in components:
        width = right - left
        height = bottom - top
        score = _score_visual_component(kind, width, height, count)
        if score is None:
            continue
        candidate = _candidate_payload(left, top, right, bottom, score, kind, offset, scale, source_meta)
        if kind in ("dropdown", "input"):
            has_arrow = _rect_has_dropdown_arrow(image, candidate["rect"])
            candidate["has_dropdown_arrow"] = has_arrow
            if kind == "dropdown":
                candidate["score"] = round(min(1.0, candidate["score"] + (0.08 if has_arrow else -0.04)), 3)
                candidate["confidence"] = candidate["score"]
            elif has_arrow:
                candidate["score"] = round(max(0.0, candidate["score"] - 0.10), 3)
                candidate["confidence"] = candidate["score"]
        candidates.append(candidate)

    candidates.sort(key=lambda item: item["score"], reverse=True)
    return candidates[:max(1, int(max_candidates))]


def cmd_locate_visual(source, kind="generic_box", max_candidates="5", roi=""):
    """Locate simple visual element rectangles from a window capture or image file."""
    try:
        image, source_meta = _load_visual_source(source)
        parsed_roi = _parse_visual_roi(roi)
        max_count = max(1, min(50, int(float(max_candidates))))
        algorithm_started = time.perf_counter()
        candidates = _locate_visual_candidates(image, kind, max_count, parsed_roi, source_meta)
        algorithm_ms = (time.perf_counter() - algorithm_started) * 1000
        j({
            "status": "ok",
            "kind": _normalize_visual_kind(kind),
            "source": source_meta,
            "coordinate_space": source_meta["coordinate_space"],
            "size": {"width": image.width, "height": image.height},
            "roi": parsed_roi,
            "timing_ms": {"algorithm": round(algorithm_ms, 3)},
            "candidates": candidates,
        })
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def _ocr_text_elements(ocr_result):
    if not isinstance(ocr_result, dict) or ocr_result.get("status") != "ok":
        return []
    offset = ocr_result.get("offset") or [0, 0]
    try:
        ox, oy = int(offset[0]), int(offset[1])
    except Exception:
        ox, oy = 0, 0
    elements = []
    for line in ocr_result.get("lines", []):
        words = [w for w in line.get("words", []) if w.get("rect") and w.get("text", "").strip()]
        if not words:
            continue
        left = min(w["rect"]["left"] for w in words) + ox
        top = min(w["rect"]["top"] for w in words) + oy
        right = max(w["rect"]["right"] for w in words) + ox
        bottom = max(w["rect"]["bottom"] for w in words) + oy
        text = (line.get("text") or " ".join(w.get("text", "") for w in words)).strip()
        if text:
            elements.append({
                "text": text,
                "rect": _rect_payload(left, top, right, bottom),
                "source": "ocr_line",
            })
        for word in words:
            text = word.get("text", "").strip()
            if not text:
                continue
            r = word["rect"]
            elements.append({
                "text": text,
                "rect": _rect_payload(r["left"] + ox, r["top"] + oy, r["right"] + ox, r["bottom"] + oy),
                "source": "ocr_word",
            })
    return elements


def _normalize_text_elements(text_elements):
    normalized = []
    for item in text_elements or []:
        text = str(item.get("text", "")).strip() if isinstance(item, dict) else ""
        rect = _rect_from_any(item.get("rect") if isinstance(item, dict) else None)
        if not text or not rect:
            continue
        normalized.append({
            "text": text,
            "rect": rect,
            "source": item.get("source", "text") if isinstance(item, dict) else "text",
        })
    return normalized


def _text_inside_rect(text_elements, rect):
    matches = []
    for text in text_elements:
        tr = text["rect"]
        if _rect_intersection_area(rect, tr) <= 0:
            continue
        if _rect_contains(rect, tr, padding=3) or _rect_iou(rect, tr) > 0.05:
            matches.append(text)
    matches.sort(key=lambda item: (item["rect"]["top"], item["rect"]["left"]))
    return matches


def _best_checkbox_label(rect, text_elements):
    best = None
    best_score = None
    center_y = (rect["top"] + rect["bottom"]) / 2
    for text in text_elements:
        tr = text["rect"]
        if tr["left"] < rect["right"] - 3:
            continue
        dx = tr["left"] - rect["right"]
        if dx > 320:
            continue
        dy = abs(((tr["top"] + tr["bottom"]) / 2) - center_y)
        if _rect_overlap_ratio_y(rect, tr) < 0.12 and dy > max(rect["height"], tr["height"], 12):
            continue
        score = dx + dy * 2
        if best_score is None or score < best_score:
            best = text
            best_score = score
    return best


def _best_field_label(rect, text_elements):
    best = None
    best_score = None
    center_y = (rect["top"] + rect["bottom"]) / 2
    for text in text_elements:
        tr = text["rect"]
        # Conventional label directly to the left of a field.
        if tr["right"] <= rect["left"] + 5:
            dx = rect["left"] - tr["right"]
            dy = abs(((tr["top"] + tr["bottom"]) / 2) - center_y)
            if dx <= 240 and (_rect_overlap_ratio_y(rect, tr) >= 0.12 or dy <= max(rect["height"], tr["height"])):
                score = dx + dy * 2
                if best_score is None or score < best_score:
                    best = text
                    best_score = score
                continue
        # Label above a wider field.
        if tr["bottom"] <= rect["top"] + 6:
            dy = rect["top"] - tr["bottom"]
            if dy <= 80 and _rect_overlap_ratio_x(rect, tr) >= 0.12:
                dx = abs(((tr["left"] + tr["right"]) / 2) - ((rect["left"] + rect["right"]) / 2))
                score = dy + dx * 0.35
                if best_score is None or score < best_score:
                    best = text
                    best_score = score
    return best


def _apply_visual_label(control, text_elements):
    rect = control["outer_rect"]
    inside = _text_inside_rect(text_elements, rect)
    kind = control["kind"]
    if kind == "button" and inside:
        label = " ".join(item["text"] for item in inside if item["source"] == "ocr_line") or inside[0]["text"]
        control["name"] = label
        control["text"] = label
        control["label"] = label
        control["label_rect"] = inside[0]["rect"]
        control["label_source"] = inside[0]["source"]
    elif kind == "checkbox":
        label = _best_checkbox_label(rect, text_elements)
        if label:
            control["name"] = label["text"]
            control["text"] = label["text"]
            control["label"] = label["text"]
            control["label_rect"] = label["rect"]
            control["label_source"] = label["source"]
    elif kind in ("input", "dropdown"):
        value = inside[0] if inside else None
        label = _best_field_label(rect, text_elements)
        if label:
            control["name"] = label["text"]
            control["text"] = label["text"]
            control["label"] = label["text"]
            control["label_rect"] = label["rect"]
            control["label_source"] = label["source"]
        elif value:
            control["name"] = value["text"]
            control["text"] = value["text"]
            control["label"] = value["text"]
            control["label_rect"] = value["rect"]
            control["label_source"] = value["source"]
        if value and kind == "dropdown":
            control["value"] = value["text"]
            control["value_rect"] = value["rect"]
    return control


def _semantic_control_from_visual(candidate, image=None):
    rect = candidate["outer_rect"]
    control = {
        "kind": candidate["kind"],
        "name": "",
        "text": "",
        "confidence": candidate.get("confidence", candidate.get("score", 0.0)),
        "score": candidate.get("score", 0.0),
        "source_layers": list(candidate.get("source_layers", ["visual"])),
        "label_source": candidate.get("label_source", "none"),
        "rect": rect,
        "outer_rect": rect,
        "inner_rect": candidate.get("inner_rect"),
        "click_point": candidate.get("click_point") or candidate.get("center"),
        "center": candidate.get("center"),
    }
    if control["click_point"]:
        control["click"] = [control["click_point"]["x"], control["click_point"]["y"]]
    if "screen_rect" in candidate:
        control["screen_rect"] = candidate["screen_rect"]
    if "screen_click_point" in candidate:
        control["screen_click_point"] = candidate["screen_click_point"]
    if "screen_center" in candidate:
        control["screen_center"] = candidate["screen_center"]
    if "has_dropdown_arrow" in candidate:
        control["has_dropdown_arrow"] = bool(candidate.get("has_dropdown_arrow"))
    elif image is not None and candidate["kind"] in ("dropdown", "input"):
        control["has_dropdown_arrow"] = _rect_has_dropdown_arrow(image, rect)
    return control


def _uia_kind(type_name):
    text = str(type_name or "").lower()
    if "check" in text:
        return "checkbox"
    if "combo" in text or "listbox" in text:
        return "dropdown"
    if "edit" in text or "text" in text:
        return "input"
    if "button" in text:
        return "button"
    return None


def _collect_uia_controls(hwnd, source_meta=None, max_depth=8):
    controls = []
    try:
        _require_pywinauto()
        window = _get_window(int(hwnd))
        wr = ((source_meta or {}).get("window") or {}).get("rect") or _rect_with_size(_get_window_rect_raw(int(hwnd)))

        def walk(el, depth=0):
            if depth > max_depth:
                return
            try:
                type_name = el.friendly_class_name()
            except Exception:
                type_name = ""
            kind = _uia_kind(type_name)
            if kind:
                try:
                    raw = el.rectangle()
                    rect = _rect_payload(raw.left - wr["left"], raw.top - wr["top"], raw.right - wr["left"], raw.bottom - wr["top"])
                except Exception:
                    rect = None
                if rect and rect["width"] > 0 and rect["height"] > 0:
                    name = ""
                    try:
                        name = el.window_text() or ""
                    except Exception:
                        pass
                    center = _rect_center_point(rect)
                    control = {
                        "kind": kind,
                        "name": name,
                        "text": name,
                        "confidence": 0.92,
                        "score": 0.92,
                        "source_layers": ["uia"],
                        "label_source": "uia" if name else "none",
                        "rect": rect,
                        "outer_rect": rect,
                        "inner_rect": rect,
                        "center": center,
                        "click_point": center,
                        "click": [center["x"], center["y"]],
                        "uia_type": type_name,
                    }
                    controls.append(_add_screen_fields(control, source_meta))
            try:
                for child in el.children():
                    walk(child, depth + 1)
            except Exception:
                pass

        walk(window)
    except Exception:
        return []
    return controls


def _merge_control_layers(visual_controls, uia_controls):
    merged = list(visual_controls)
    for uia in uia_controls:
        match = None
        for control in merged:
            same_kind = control.get("kind") == uia.get("kind")
            iou = _rect_iou(control.get("outer_rect"), uia.get("outer_rect"))
            center_dist = 999999
            if control.get("center") and uia.get("center"):
                center_dist = abs(control["center"]["x"] - uia["center"]["x"]) + abs(control["center"]["y"] - uia["center"]["y"])
            if iou >= 0.35 or (same_kind and center_dist <= max(control["outer_rect"]["width"], control["outer_rect"]["height"], 20)):
                match = control
                break
        if not match:
            merged.append(uia)
            continue
        layers = set(match.get("source_layers", []))
        layers.update(uia.get("source_layers", []))
        match["source_layers"] = sorted(layers)
        match["confidence"] = max(match.get("confidence", 0.0), uia.get("confidence", 0.0))
        match["score"] = max(match.get("score", 0.0), uia.get("score", 0.0))
        if uia.get("name") and not match.get("name"):
            match["name"] = uia["name"]
            match["text"] = uia["name"]
            match["label_source"] = "uia"
        if uia.get("uia_type"):
            match["uia_type"] = uia["uia_type"]
    return merged


def _dedupe_controls(controls):
    result = []
    kind_priority = {"dropdown": 4, "checkbox": 3, "button": 2, "input": 1, "generic_box": 0}
    for control in sorted(
        controls,
        key=lambda item: (
            item.get("confidence", item.get("score", 0.0)),
            kind_priority.get(item.get("kind"), 0),
            1 if item.get("has_dropdown_arrow") else 0,
        ),
        reverse=True,
    ):
        duplicate = None
        for existing in result:
            if _rect_iou(control.get("outer_rect"), existing.get("outer_rect")) >= 0.80:
                duplicate = existing
                break
        if duplicate:
            layers = set(duplicate.get("source_layers", []))
            layers.update(control.get("source_layers", []))
            duplicate["source_layers"] = sorted(layers)
            if control.get("kind") == "dropdown" and control.get("has_dropdown_arrow"):
                duplicate["kind"] = "dropdown"
            if control.get("name") and not duplicate.get("name"):
                duplicate["name"] = control["name"]
                duplicate["text"] = control["text"]
            continue
        result.append(control)
    result.sort(key=lambda item: (item["outer_rect"]["top"], item["outer_rect"]["left"]))
    return result


def _build_semantic_control_map(
    image,
    kind="all",
    max_candidates=80,
    roi=None,
    source_meta=None,
    text_elements=None,
    uia_controls=None,
):
    started = time.perf_counter()
    requested = _normalize_visual_kind(kind)
    if requested in ("all", "*", "controls", "control"):
        kinds = ["checkbox", "dropdown", "input", "button"]
    else:
        kinds = [requested]
    visual_controls = []
    per_kind_max = max(10, min(80, int(max_candidates)))
    normalized_text = _normalize_text_elements(text_elements)

    # Native apps can expose many precise UIA controls. On large dense windows
    # (Explorer, terminals), exhaustive visual pairing can spend time on text
    # grid lines that UIA already describes better, so use UIA as the fast map.
    if (
        requested in ("all", "*", "controls", "control") and
        uia_controls and
        len(uia_controls) >= min(12, max(4, int(max_candidates) // 4)) and
        image.width * image.height >= 900000
    ):
        controls = _dedupe_controls(uia_controls or [])
        controls = controls[:max(1, int(max_candidates))]
        elapsed = (time.perf_counter() - started) * 1000
        return {
            "controls": controls,
            "text_elements": normalized_text,
            "timing_ms": {"algorithm": round(elapsed, 3), "visual": 0.0, "fusion": round(elapsed, 3)},
        }

    if requested in ("all", "*", "controls", "control"):
        work, offset, scale = _visual_work_for_roi(image, roi)
        components = _fast_visual_rect_components_numpy(work, "generic_box")
        dark_mask = _dark_mask_numpy(image)
        if components:
            for left, top, right, bottom, count in components:
                width = right - left
                height = bottom - top
                kind_score = _score_visual_component("checkbox", width, height, count)
                visual_kind = None
                has_arrow = False
                if kind_score is not None:
                    visual_kind = "checkbox"
                else:
                    candidate_rect = _candidate_payload(left, top, right, bottom, 0.5, "generic_box", offset, scale, source_meta)["rect"]
                    has_arrow = _rect_has_dropdown_arrow_in_dark_mask(dark_mask, candidate_rect)
                    inside = _text_inside_rect(normalized_text, candidate_rect)
                    field_label = _best_field_label(candidate_rect, normalized_text)
                    dropdown_score = _score_visual_component("dropdown", width, height, count)
                    input_score = _score_visual_component("input", width, height, count)
                    button_score = _score_visual_component("button", width, height, count)
                    if has_arrow and dropdown_score is not None:
                        visual_kind = "dropdown"
                        kind_score = min(1.0, dropdown_score + 0.08)
                    elif inside and button_score is not None and (candidate_rect["width"] <= 180 or not field_label):
                        visual_kind = "button"
                        kind_score = button_score
                    elif field_label and input_score is not None:
                        visual_kind = "input"
                        kind_score = input_score
                    elif input_score is not None:
                        visual_kind = "input"
                        kind_score = input_score
                    elif button_score is not None:
                        visual_kind = "button"
                        kind_score = button_score
                if visual_kind is None or kind_score is None:
                    continue
                candidate = _candidate_payload(left, top, right, bottom, kind_score, visual_kind, offset, scale, source_meta)
                if visual_kind in ("dropdown", "input"):
                    candidate["has_dropdown_arrow"] = has_arrow
                visual_controls.append(_semantic_control_from_visual(candidate, image))
        else:
            for visual_kind in kinds:
                for candidate in _locate_visual_candidates(image, visual_kind, per_kind_max, roi, source_meta):
                    if visual_kind == "input" and candidate.get("has_dropdown_arrow"):
                        continue
                    visual_controls.append(_semantic_control_from_visual(candidate, image))
    else:
        for visual_kind in kinds:
            if visual_kind not in ("checkbox", "dropdown", "input", "button", "generic_box"):
                continue
            for candidate in _locate_visual_candidates(image, visual_kind, per_kind_max, roi, source_meta):
                if visual_kind == "input" and candidate.get("has_dropdown_arrow"):
                    continue
                visual_controls.append(_semantic_control_from_visual(candidate, image))

    if normalized_text:
        for control in visual_controls:
            _apply_visual_label(control, normalized_text)

    controls = _merge_control_layers(visual_controls, uia_controls or [])
    controls = _dedupe_controls(controls)
    controls = controls[:max(1, int(max_candidates))]
    elapsed = (time.perf_counter() - started) * 1000
    return {
        "controls": controls,
        "text_elements": normalized_text,
        "timing_ms": {"algorithm": round(elapsed, 3)},
    }


def cmd_element_map(source, kind="all", max_candidates="80", roi=""):
    """Return a combined semantic map of visible controls."""
    try:
        total_started = time.perf_counter()
        image, source_meta = _load_visual_source(source)
        parsed_roi = _parse_visual_roi(roi)
        max_count = max(1, min(200, int(float(max_candidates))))

        ocr_result = None
        text_elements = []
        ocr_ms = None
        uia_controls = []
        uia_ms = None
        is_hwnd, hwnd = _is_hwnd_source(source)
        if is_hwnd:
            ocr_started = time.perf_counter()
            ocr_result = _ocr_window_capture(hwnd)
            ocr_ms = (time.perf_counter() - ocr_started) * 1000
            text_elements = _ocr_text_elements(ocr_result)
            uia_started = time.perf_counter()
            uia_controls = _collect_uia_controls(hwnd, source_meta)
            uia_ms = (time.perf_counter() - uia_started) * 1000

        semantic = _build_semantic_control_map(
            image,
            kind=kind,
            max_candidates=max_count,
            roi=parsed_roi,
            source_meta=source_meta,
            text_elements=text_elements,
            uia_controls=uia_controls,
        )
        timings = dict(semantic.get("timing_ms", {}))
        if ocr_ms is not None:
            timings["ocr"] = round(ocr_ms, 3)
        if uia_ms is not None:
            timings["uia"] = round(uia_ms, 3)
        timings["total"] = round((time.perf_counter() - total_started) * 1000, 3)
        j({
            "status": "ok",
            "kind": _normalize_visual_kind(kind),
            "source": source_meta,
            "coordinate_space": source_meta["coordinate_space"],
            "size": {"width": image.width, "height": image.height},
            "roi": parsed_roi,
            "timing_ms": timings,
            "ocr_status": (ocr_result or {}).get("status") if ocr_result is not None else "not_run",
            "text_element_count": len(semantic.get("text_elements", [])),
            "controls": semantic["controls"],
            "elements": semantic["controls"],
        })
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Mouse actions (window-relative coords) ──────────────────────────────────

def _click_with_diagnostics(hwnd, x, y, click_fn):
    """Unified click handler with focus stability, DPI diagnostics, and cursor verification.

    1. Focus the window and wait for it to settle
    2. Get window rect AFTER focus (avoids animation-shifted rects)
    3. Convert coordinates in a single DPI context
    4. Click with verified cursor position
    5. Report diagnostics for debugging misclicks
    """
    hwnd_int = int(hwnd)
    xi, yi = int(x), int(y)

    _focus_window(hwnd_int)

    # Get rect AFTER focus to avoid animation shift
    old_ctx = _ensure_dpi_context()
    try:
        rect = _get_window_rect_raw(hwnd_int)
        if not rect:
            raise ValueError(f"Window {hwnd} not found after focus")

        # In per-monitor V2 context, simple addition works (physical pixels)
        if old_ctx is not None or _PROCESS_DPI_AWARENESS == 2:
            abs_x = rect["left"] + xi
            abs_y = rect["top"] + yi
        else:
            # Legacy fallback
            window_dpi = _get_dpi_for_window(hwnd_int)
            if _PROCESS_DPI_AWARENESS == 1:
                coord_space_dpi = _get_system_dpi()
            elif _PROCESS_DPI_AWARENESS == 0:
                coord_space_dpi = 96
            else:
                coord_space_dpi = window_dpi
            if window_dpi > 0 and window_dpi != coord_space_dpi:
                scale = coord_space_dpi / window_dpi
                xi = round(xi * scale)
                yi = round(yi * scale)
            abs_x = rect["left"] + xi
            abs_y = rect["top"] + yi
    finally:
        _restore_dpi_context(old_ctx)

    preflight = _verify_click_target(hwnd_int, abs_x, abs_y)
    before_capture = _maybe_capture_action(
        hwnd_int,
        click_fn.__name__,
        "before",
        {
            "window_coords": [int(x), int(y)],
            "screen_coords": [abs_x, abs_y],
            "preflight": preflight,
        },
    )
    if not preflight.get("ok"):
        return {
            "status": "error",
            "msg": "Target point is not owned by the expected foreground window. Refusing click.",
            "window_coords": [int(x), int(y)],
            "screen_coords": [abs_x, abs_y],
            "preflight": preflight,
            "before_capture": before_capture,
        }

    time.sleep(0.05)
    click_fn(abs_x, abs_y)

    # Report where we actually clicked
    actual_x, actual_y = _get_cursor_pos()
    drift = abs(actual_x - abs_x) + abs(actual_y - abs_y)
    after_point = _point_window_info(actual_x, actual_y)
    after_capture = _maybe_capture_action(
        hwnd_int,
        click_fn.__name__,
        "after",
        {
            "window_coords": [int(x), int(y)],
            "screen_coords": [abs_x, abs_y],
            "cursor_after": [actual_x, actual_y],
            "point_after": after_point,
        },
    )

    result = {
        "status": "ok",
        "abs_x": abs_x, "abs_y": abs_y,
        "actual_x": actual_x, "actual_y": actual_y,
        "drift": drift,
        "window_dpi": _get_dpi_for_window(hwnd_int),
        "process_dpi_awareness": _PROCESS_DPI_AWARENESS,
        "preflight": preflight,
        "point_after": after_point,
        "before_capture": before_capture,
        "after_capture": after_capture,
    }
    if drift > _CURSOR_DRIFT_TOLERANCE:
        result["warning"] = f"Cursor drifted {drift}px from target"
    return result


def cmd_click(hwnd, x, y):
    """Left-click at window-relative coordinates. Uses real SendInput."""
    try:
        result = _click_with_diagnostics(hwnd, x, y, _left_click)
        j(result)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_right_click(hwnd, x, y):
    """Right-click at window-relative coordinates."""
    try:
        result = _click_with_diagnostics(hwnd, x, y, _right_click_at)
        j(result)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_double_click(hwnd, x, y):
    """Double-click at window-relative coordinates."""
    try:
        result = _click_with_diagnostics(hwnd, x, y, _double_click_at)
        j(result)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_move(hwnd, x, y):
    """Move cursor to window-relative coordinates (no click)."""
    try:
        abs_x, abs_y = _to_abs_coords(hwnd, x, y)
        _move_cursor(abs_x, abs_y)
        actual_x, actual_y = _get_cursor_pos()
        drift = abs(actual_x - abs_x) + abs(actual_y - abs_y)
        result = {"status": "ok", "abs_x": abs_x, "abs_y": abs_y,
                  "actual_x": actual_x, "actual_y": actual_y, "drift": drift}
        if drift > _CURSOR_DRIFT_TOLERANCE:
            result["warning"] = f"Cursor drifted {drift}px from target"
        j(result)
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
        sx, sy = int(x), int(y)
        _left_click(sx, sy)
        ax, ay = _get_cursor_pos()
        drift = abs(ax - sx) + abs(ay - sy)
        result = {"status": "ok", "x": sx, "y": sy, "actual_x": ax, "actual_y": ay, "drift": drift}
        if drift > _CURSOR_DRIFT_TOLERANCE:
            result["warning"] = f"Cursor drifted {drift}px from target"
        j(result)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_abs_right_click(x, y):
    """Right-click at absolute screen coordinates."""
    try:
        sx, sy = int(x), int(y)
        _right_click_at(sx, sy)
        ax, ay = _get_cursor_pos()
        drift = abs(ax - sx) + abs(ay - sy)
        result = {"status": "ok", "x": sx, "y": sy, "actual_x": ax, "actual_y": ay, "drift": drift}
        if drift > _CURSOR_DRIFT_TOLERANCE:
            result["warning"] = f"Cursor drifted {drift}px from target"
        j(result)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_abs_move(x, y):
    """Move cursor to absolute screen coordinates."""
    try:
        sx, sy = int(x), int(y)
        _move_cursor(sx, sy)
        ax, ay = _get_cursor_pos()
        drift = abs(ax - sx) + abs(ay - sy)
        result = {"status": "ok", "x": sx, "y": sy, "actual_x": ax, "actual_y": ay, "drift": drift}
        if drift > _CURSOR_DRIFT_TOLERANCE:
            result["warning"] = f"Cursor drifted {drift}px from target"
        j(result)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Keyboard ─────────────────────────────────────────────────────────────────

def _get_own_console_hwnd():
    """Get the hwnd of the console/terminal window running this process, if any."""
    try:
        # Walk up the process tree to find a window belonging to our parent
        our_pid = os.getpid()
        # Check if our parent's window is the target
        import ctypes.wintypes
        ppid = ctypes.wintypes.DWORD()
        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        if snapshot == -1:
            return None

        class PROCESSENTRY32(ctypes.Structure):
            _fields_ = [
                ("dwSize", ctypes.wintypes.DWORD),
                ("cntUsage", ctypes.wintypes.DWORD),
                ("th32ProcessID", ctypes.wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", ctypes.wintypes.DWORD),
                ("cntThreads", ctypes.wintypes.DWORD),
                ("th32ParentProcessID", ctypes.wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.wintypes.DWORD),
                ("szExeFile", ctypes.c_char * 260),
            ]

        pe = PROCESSENTRY32()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32)
        if kernel32.Process32First(snapshot, ctypes.byref(pe)):
            while True:
                if pe.th32ProcessID == our_pid:
                    parent_pid = pe.th32ParentProcessID
                    kernel32.CloseHandle(snapshot)
                    return parent_pid
                if not kernel32.Process32Next(snapshot, ctypes.byref(pe)):
                    break
        kernel32.CloseHandle(snapshot)
    except Exception:
        pass
    return None


def _is_own_window(hwnd):
    """Check if hwnd belongs to our process or our parent process (e.g. VS Code terminal)."""
    hwnd = int(hwnd)
    try:
        target_pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(target_pid))
        our_pid = os.getpid()
        if target_pid.value == our_pid:
            return True
        parent_pid = _get_own_console_hwnd()
        if parent_pid and target_pid.value == parent_pid:
            return True
    except Exception:
        pass
    return False


def cmd_send_keys(hwnd, keys, *flags):
    """Send keystrokes to a window. Uses pywinauto key syntax.
    Examples: '{ENTER}', '^c' (Ctrl+C), '%{F4}' (Alt+F4), 'hello'

    WARNING: Sending keys (especially {ESC}) to the window running this process
    (e.g. VS Code terminal) can interrupt execution. Use --force to override.
    """
    _require_pywinauto()
    try:
        # Safety check: warn if targeting own process window
        force = "--force" in sys.argv or "--force" in flags
        if _is_own_window(hwnd) and not force:
            j({"status": "warning",
               "msg": "Target window belongs to this process or its parent (e.g. VS Code). "
                      "Sending keys here may interrupt execution. "
                      "Add --force after the keys argument to proceed anyway.",
               "hwnd": int(hwnd)})
            return
        _focus_window(hwnd)
        preflight = _verify_foreground_target(hwnd)
        before_capture = _maybe_capture_action(
            hwnd,
            "send_keys",
            "before",
            {"keys": str(keys), "preflight": preflight},
        )
        if not preflight.get("ok"):
            j({
                "status": "error",
                "msg": "Foreground window does not match the expected target. Refusing to send keys.",
                "preflight": preflight,
                "before_capture": before_capture,
            })
            return
        time.sleep(0.1)
        pw_send_keys(keys)
        after_capture = _maybe_capture_action(
            hwnd,
            "send_keys",
            "after",
            {"keys": str(keys), "foreground": _verify_foreground_target(hwnd)},
        )
        j({"status": "ok", "preflight": preflight, "before_capture": before_capture,
           "after_capture": after_capture})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_type_text(hwnd, text, *flags):
    """Type literal text character by character. Handles special chars safely."""
    _require_pywinauto()
    try:
        force = "--force" in sys.argv or "--force" in flags
        if _is_own_window(hwnd) and not force:
            j({"status": "warning",
               "msg": "Target window belongs to this process or its parent (e.g. VS Code). "
                      "Typing here may interrupt execution. "
                      "Add --force after the text argument to proceed anyway.",
               "hwnd": int(hwnd)})
            return
        _focus_window(hwnd)
        preview = text if len(text) <= 120 else text[:117] + "..."
        preflight = _verify_foreground_target(hwnd)
        before_capture = _maybe_capture_action(
            hwnd,
            "type_text",
            "before",
            {"text_preview": preview, "text_length": len(text), "preflight": preflight},
        )
        if not preflight.get("ok"):
            j({
                "status": "error",
                "msg": "Foreground window does not match the expected target. Refusing to type text.",
                "preflight": preflight,
                "before_capture": before_capture,
            })
            return
        time.sleep(0.1)
        typing_method = "clipboard_paste"
        try:
            _clipboard_set(text)
            time.sleep(0.05)
            pw_send_keys("^v")  # Ctrl+V
        except Exception:
            typing_method = "send_keys"
            pw_send_keys(text, with_spaces=True, pause=0.01)
        time.sleep(0.05)
        after_capture = _maybe_capture_action(
            hwnd,
            "type_text",
            "after",
            {"text_preview": preview, "text_length": len(text),
             "foreground": _verify_foreground_target(hwnd), "typing_method": typing_method},
        )
        j({"status": "ok", "preflight": preflight, "before_capture": before_capture,
           "after_capture": after_capture, "typing_method": typing_method})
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
    """Set clipboard text without leaking a BOM into the stored content."""
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "Set-Clipboard -Value ([Console]::In.ReadToEnd())",
        ],
        input=text,
        text=True,
        capture_output=True,
        timeout=5,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Set-Clipboard failed")


def _clipboard_get():
    """Get clipboard text using PowerShell."""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "Get-Clipboard"],
        capture_output=True, text=True, timeout=5
    )
    return result.stdout.rstrip("\r\n").lstrip("\ufeff")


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


def _is_chromium_window(hwnd):
    """Check if a window is Chromium/Electron-based by looking for Chrome child classes."""
    hwnd = int(hwnd)
    found = [False]
    def enum_callback(child_hwnd, _):
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(child_hwnd, cls_buf, 256)
        if "Chrome_RenderWidgetHostHWND" in cls_buf.value:
            found[0] = True
            return False  # stop enumeration
        return True
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumChildWindows(hwnd, WNDENUMPROC(enum_callback), 0)
    return found[0]


def cmd_tree(hwnd, max_depth=3):
    """Dump the UI element tree of a window."""
    _require_pywinauto()
    try:
        w = _get_window(hwnd)
        tree = _element_info(w, 0, int(max_depth))
        result = {"tree": tree}
        # Warn if Chromium-based — UI tree will be empty/shallow
        if _is_chromium_window(hwnd):
            result["warning"] = (
                "This is a Chromium/Electron window (Chrome_RenderWidgetHostHWND detected). "
                "The Win32 UI accessibility tree will be empty or very shallow. "
                "Use screenshot + visual inspection, or child_windows/bg_click for interaction."
            )
        j(result)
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
        control_char = None
        if len(ch) == 1 and 0x11 in modifiers and "A" <= ch <= "Z":
            control_char = chr(ord(ch) - ord("A") + 1)
        return modifiers, vk, control_char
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


def _modifier_state_for_vk(vk):
    if vk == 0x11:
        return LEFT_CTRL_PRESSED
    if vk == 0x10:
        return SHIFT_PRESSED
    if vk == 0x12:
        return LEFT_ALT_PRESSED
    return 0


def _make_console_key_event(*, key_down, vk=0, char="", control_state=0):
    record = INPUT_RECORD()
    record.EventType = KEY_EVENT
    record.Event.KeyEvent.bKeyDown = 1 if key_down else 0
    record.Event.KeyEvent.wRepeatCount = 1
    record.Event.KeyEvent.wVirtualKeyCode = int(vk)
    record.Event.KeyEvent.wVirtualScanCode = int(user32.MapVirtualKeyW(int(vk), 0)) if vk else 0
    record.Event.KeyEvent.uChar.UnicodeChar = char or "\x00"
    record.Event.KeyEvent.dwControlKeyState = int(control_state)
    return record


def _console_records_for_keys(keys):
    records = []
    parts = keys.split()
    for part in parts:
        modifiers, vk, chars = _parse_key_combo(part)
        control_state = 0
        for modifier in modifiers:
            control_state |= _modifier_state_for_vk(modifier)
            records.append(_make_console_key_event(key_down=True, vk=modifier, control_state=control_state))
        if vk is not None:
            records.append(_make_console_key_event(key_down=True, vk=vk, char=chars, control_state=control_state))
            records.append(_make_console_key_event(key_down=False, vk=vk, char=chars, control_state=control_state))
        elif chars:
            for ch in chars:
                records.append(_make_console_key_event(key_down=True, char=ch, control_state=control_state))
                records.append(_make_console_key_event(key_down=False, char=ch, control_state=control_state))
        for modifier in reversed(modifiers):
            control_state &= ~_modifier_state_for_vk(modifier)
            records.append(_make_console_key_event(key_down=False, vk=modifier, control_state=control_state))
    return records


def _console_records_for_text(text):
    records = []
    for ch in str(text):
        vk_scan = int(user32.VkKeyScanW(ch))
        if vk_scan == -1:
            records.append(_make_console_key_event(key_down=True, char=ch))
            records.append(_make_console_key_event(key_down=False, char=ch))
            continue
        vk = vk_scan & 0xFF
        shift_flags = (vk_scan >> 8) & 0xFF
        control_state = 0
        modifiers = []
        if shift_flags & 0x01:
            modifiers.append(0x10)
        if shift_flags & 0x02:
            modifiers.append(0x11)
        if shift_flags & 0x04:
            modifiers.append(0x12)
        for modifier in modifiers:
            control_state |= _modifier_state_for_vk(modifier)
            records.append(_make_console_key_event(key_down=True, vk=modifier, control_state=control_state))
        records.append(_make_console_key_event(key_down=True, vk=vk, char=ch, control_state=control_state))
        records.append(_make_console_key_event(key_down=False, vk=vk, char=ch, control_state=control_state))
        for modifier in reversed(modifiers):
            control_state &= ~_modifier_state_for_vk(modifier)
            records.append(_make_console_key_event(key_down=False, vk=modifier, control_state=control_state))
    return records


def _with_attached_console_handle(pid, device, access, callback):
    pid = int(pid)
    kernel32.FreeConsole()
    if not kernel32.AttachConsole(pid):
        raise RuntimeError(f"AttachConsole({pid}) failed: {ctypes.GetLastError()}")
    handle = kernel32.CreateFileW(
        device,
        access,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if handle in (0, INVALID_HANDLE_VALUE):
        kernel32.FreeConsole()
        raise RuntimeError(f"CreateFileW({device}) failed: {ctypes.GetLastError()}")
    try:
        return callback(handle)
    finally:
        kernel32.CloseHandle(handle)
        kernel32.FreeConsole()


def _with_attached_console(pid, callback):
    return _with_attached_console_handle(
        pid,
        "CONIN$",
        GENERIC_READ | GENERIC_WRITE,
        callback,
    )


def _write_console_input(pid, records):
    if not records:
        return {"status": "ok", "written": 0}

    def writer(handle):
        array_type = INPUT_RECORD * len(records)
        payload = array_type(*records)
        written = ctypes.wintypes.DWORD()
        ok = kernel32.WriteConsoleInputW(handle, payload, len(records), ctypes.byref(written))
        if not ok:
            raise RuntimeError(f"WriteConsoleInputW failed: {ctypes.GetLastError()}")
        return {"status": "ok", "written": int(written.value)}

    return _with_attached_console(pid, writer)


def _read_console_output(pid, max_lines=120):
    max_lines = max(1, min(int(max_lines), 500))

    def reader(handle):
        info = CONSOLE_SCREEN_BUFFER_INFO()
        if not kernel32.GetConsoleScreenBufferInfo(handle, ctypes.byref(info)):
            raise RuntimeError(f"GetConsoleScreenBufferInfo failed: {ctypes.GetLastError()}")
        width = max(1, int(info.dwSize.X))
        height = max(1, int(info.dwSize.Y))
        bottom = int(info.srWindow.Bottom)
        if bottom < 0 or bottom >= height:
            bottom = min(height - 1, max(0, int(info.dwCursorPosition.Y)))
        top = max(0, bottom - max_lines + 1)
        lines = []
        for row in range(top, bottom + 1):
            buffer = ctypes.create_unicode_buffer(width)
            read = ctypes.wintypes.DWORD()
            ok = kernel32.ReadConsoleOutputCharacterW(
                handle,
                buffer,
                width,
                COORD(0, row),
                ctypes.byref(read),
            )
            if not ok:
                raise RuntimeError(f"ReadConsoleOutputCharacterW failed: {ctypes.GetLastError()}")
            lines.append("".join(buffer[: int(read.value)]).rstrip())
        while lines and not lines[0].strip():
            lines.pop(0)
        text = "\n".join(lines)
        return {
            "status": "ok",
            "text": text,
            "lines": lines,
            "size": [width, height],
            "window": [
                int(info.srWindow.Left),
                int(info.srWindow.Top),
                int(info.srWindow.Right),
                int(info.srWindow.Bottom),
            ],
        }

    return _with_attached_console_handle(pid, "CONOUT$", GENERIC_READ, reader)


def cmd_console_text(pid, text):
    """Inject literal text into a console input buffer without focusing its window."""
    try:
        records = _console_records_for_text(text)
        result = _write_console_input(pid, records)
        j({"status": "ok", "method": "writeconsoleinput", "pid": int(pid), **result})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_console_keys(pid, keys):
    """Inject console key events without focusing the console window."""
    try:
        records = _console_records_for_keys(str(keys))
        result = _write_console_input(pid, records)
        j({"status": "ok", "method": "writeconsoleinput", "pid": int(pid), **result})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_console_read(pid, max_lines=120):
    """Read a console screen buffer without focusing its window."""
    try:
        result = _read_console_output(pid, max_lines)
        j({"status": "ok", "method": "readconsoleoutput", "pid": int(pid), **result})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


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


def cmd_verify_target(hwnd, *coords):
    """Verify the current foreground window and optional click point belong to the target."""
    hwnd = int(hwnd)
    target = _describe_window(hwnd)
    if not target:
        j({"status": "error", "msg": f"Window {hwnd} not found"})
        return

    foreground_check = _verify_foreground_target(hwnd)
    point = None
    point_ok = None
    if len(coords) == 2:
        screen_x, screen_y = _to_abs_coords(hwnd, coords[0], coords[1])
        point_check = _verify_click_target(hwnd, screen_x, screen_y)
        point = point_check.get("point")
        point_ok = point_check.get("ok")
    elif coords:
        j({"status": "error", "msg": "verify_target accepts either 0 or 2 coordinate arguments"})
        return

    result = {
        "status": "ok",
        "target": target,
        "foreground": foreground_check.get("foreground"),
        "foreground_ok": foreground_check.get("ok", False),
        "point": point,
        "point_ok": point_ok,
        "safe_to_type": bool(foreground_check.get("ok", False)),
        "safe_to_click": bool(
            foreground_check.get("ok", False) and
            (point_ok if point_ok is not None else True)
        ),
    }
    if point is not None:
        result["screen_coords"] = [screen_x, screen_y]
        result["window_coords"] = [int(coords[0]), int(coords[1])]
    j(result)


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


# ── Tooltip ──────────────────────────────────────────────────────────────────

def cmd_get_tooltip():
    """Find and read any currently visible tooltip window text.
    Call this after moving the cursor over a UI element (via 'move' command)
    and waiting briefly for the tooltip to appear.
    Searches all top-level and child windows for tooltips_class32.
    """
    tooltips = []

    def enum_callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        cls_name = cls_buf.value
        # Check for standard tooltip class and common tooltip-like classes
        if cls_name in ("tooltips_class32", "tooltips_class", "#32774"):
            length = user32.GetWindowTextLengthW(hwnd)
            text = ""
            if length > 0:
                text_buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, text_buf, length + 1)
                text = text_buf.value
            rect = ctypes.wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            if text or (rect.right - rect.left > 0 and rect.bottom - rect.top > 0):
                tooltips.append({
                    "hwnd": hwnd,
                    "class": cls_name,
                    "text": text,
                    "rect": {"left": rect.left, "top": rect.top,
                             "right": rect.right, "bottom": rect.bottom},
                })
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumWindows(WNDENUMPROC(enum_callback), 0)

    # Also try UIA approach if pywinauto is available — catches modern tooltips
    if HAS_PYWINAUTO and not tooltips:
        try:
            from pywinauto import Desktop
            desktop = Desktop(backend="uia")
            for win in desktop.windows():
                try:
                    if "ToolTip" in win.friendly_class_name():
                        text = win.window_text()
                        if text:
                            r = win.rectangle()
                            tooltips.append({
                                "hwnd": win.handle,
                                "class": win.friendly_class_name(),
                                "text": text,
                                "rect": {"left": r.left, "top": r.top,
                                         "right": r.right, "bottom": r.bottom},
                                "source": "uia",
                            })
                except Exception:
                    pass
        except Exception:
            pass

    if tooltips:
        j({"status": "ok", "tooltips": tooltips})
    else:
        j({"status": "ok", "tooltips": [],
           "msg": "No visible tooltip found. Ensure cursor is hovering over an element with a tooltip."})


# ── Background text input ────────────────────────────────────────────────────

def cmd_post_text(hwnd, text):
    """Type text in background via WM_CHAR PostMessage — no focus stealing.
    More reliable than post_keys for plain text entry.
    Auto-finds the deepest child window at the center of the target.
    """
    hwnd = int(hwnd)
    try:
        # Find deepest child at window center (likely the text input area)
        rect = _get_window_rect_raw(hwnd)
        if rect:
            cx = (rect["right"] - rect["left"]) // 2
            cy = (rect["bottom"] - rect["top"]) // 2
            child, _, _ = _find_child_at(hwnd, cx, cy)
        else:
            child = hwnd

        for ch in text:
            user32.PostMessageW(child, WM_CHAR, ord(ch), 0)
            time.sleep(0.005)

        j({"status": "ok", "hwnd": hwnd, "child_hwnd": child, "chars": len(text)})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Element waiting ─────────────────────────────────────────────────────────

def cmd_wait_element(hwnd, name_regex, timeout_s=10):
    """Wait for a UI element matching name_regex to appear in the window.
    Polls every 0.5s until found or timeout. Returns matched element info.
    """
    _require_pywinauto()
    try:
        pattern = re.compile(name_regex, re.IGNORECASE)
        deadline = time.time() + float(timeout_s)

        while time.time() < deadline:
            try:
                w = _get_window(hwnd)

                def search(el, depth=0):
                    if depth > 10:
                        return None
                    try:
                        text = el.window_text() or ""
                        if pattern.search(text):
                            r = el.rectangle()
                            return {
                                "name": text,
                                "type": el.friendly_class_name(),
                                "rect": {"left": r.left, "top": r.top,
                                          "right": r.right, "bottom": r.bottom},
                            }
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

                match = search(w)
                if match:
                    j({"status": "ok", "found": True, **match})
                    return
            except Exception:
                pass
            time.sleep(0.5)

        j({"status": "ok", "found": False,
           "error": f"Element '{name_regex}' not found after {timeout_s}s"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── OCR (Windows built-in via WinRT) ────────────────────────────────────────

HAS_WINRT_OCR = False
try:
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    HAS_WINRT_OCR = True
except ImportError:
    pass


def _capture_window_pixels(hwnd, region=None):
    """Capture window pixels as (width, height, BGRA_bytes). Optional region=(x,y,w,h)."""
    hwnd = int(hwnd)
    rect, w, h = _get_physical_window_size(hwnd)
    if not rect:
        return None, None, None

    gdi32 = ctypes.windll.gdi32
    hdc_win = user32.GetDC(hwnd)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    hbm = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    gdi32.SelectObject(hdc_mem, hbm)
    user32.PrintWindow(hwnd, hdc_mem, 2)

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

    if region:
        rx, ry, rw, rh = int(region[0]), int(region[1]), int(region[2]), int(region[3])
        # Crop the buffer
        if HAS_PIL:
            from PIL import Image
            img = Image.frombuffer('RGBA', (w, h), buf.raw, 'raw', 'BGRA', 0, 1)
            img = img.crop((rx, ry, rx + rw, ry + rh))
            # Convert back to BGRA bytes
            import io
            pixels = img.tobytes('raw', 'BGRA')
            return rw, rh, pixels
        return w, h, buf.raw  # fallback: return full image

    return w, h, buf.raw


async def _ocr_from_bgra(width, height, bgra_bytes):
    """Run OCR on BGRA pixel data using WinRT OcrEngine."""
    # WinRT OCR expects BGRA8 SoftwareBitmap
    bitmap = SoftwareBitmap(BitmapPixelFormat.BGRA8, width, height, BitmapAlphaMode.PREMULTIPLIED)

    # Copy pixel data into the bitmap
    from winrt.windows.storage.streams import Buffer
    buf = Buffer(len(bgra_bytes))
    # Use copy_to_buffer / copy_from_buffer
    bitmap.copy_from_buffer(buf)
    # Actually, we need to fill the buffer with our data first
    # Alternative approach: write to buffer via DataWriter
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(bgra_bytes)
    await writer.store_async()
    stream.seek(0)

    from winrt.windows.graphics.imaging import BitmapDecoder
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()

    # Create OCR engine
    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        from winrt.windows.globalization import Language
        engine = OcrEngine.try_create_from_language(Language("en-US"))
    if not engine:
        return None

    result = await engine.recognize_async(bitmap)
    return result


def _ocr_window_capture(hwnd, region=None, pixels=None, width=None, height=None):
    """OCR a captured window or region and return structured lines/words."""
    if not HAS_WINRT_OCR:
        return {
            "status": "error",
            "msg": "WinRT OCR not available. Install: pip install winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-runtime",
        }
    if not HAS_PIL:
        return {"status": "error", "msg": "Pillow required for OCR. Install: pip install Pillow"}

    try:
        import asyncio
        from PIL import Image
        import io

        if pixels is None or width is None or height is None:
            width, height, pixels = _capture_window_pixels(hwnd, region)
        if not pixels:
            return {"status": "error", "msg": "Failed to capture window"}

        # Convert BGRA to PNG for WinRT (it needs an image stream)
        img = Image.frombuffer('RGBA', (width, height), pixels, 'raw', 'BGRA', 0, 1)
        png_buf = io.BytesIO()
        img.save(png_buf, format='PNG')
        png_bytes = png_buf.getvalue()

        async def do_ocr():
            stream = InMemoryRandomAccessStream()
            writer = DataWriter(stream)
            writer.write_bytes(png_bytes)
            await writer.store_async()
            stream.seek(0)

            from winrt.windows.graphics.imaging import BitmapDecoder
            decoder = await BitmapDecoder.create_async(stream)
            bitmap = await decoder.get_software_bitmap_async()

            engine = OcrEngine.try_create_from_user_profile_languages()
            if not engine:
                try:
                    from winrt.windows.globalization import Language
                    engine = OcrEngine.try_create_from_language(Language("en-US"))
                except Exception:
                    pass
            if not engine:
                return None
            return await engine.recognize_async(bitmap)

        result = asyncio.run(do_ocr())
        if result is None:
            return {"status": "error", "msg": "OCR engine unavailable. Install language pack."}

        lines = []
        for line in result.lines:
            words = []
            for word in line.words:
                r = word.bounding_rect
                words.append({
                    "text": word.text,
                    "rect": {"left": int(r.x), "top": int(r.y),
                             "right": int(r.x + r.width), "bottom": int(r.y + r.height)},
                })
            line_text = " ".join(w["text"] for w in words)
            lines.append({"text": line_text, "words": words})

        full_text = result.text if hasattr(result, 'text') else "\n".join(l["text"] for l in lines)
        offset_x = int(region[0]) if region else 0
        offset_y = int(region[1]) if region else 0
        return {"status": "ok", "text": full_text, "lines": lines,
                "size": [int(width), int(height)], "offset": [offset_x, offset_y]}
    except Exception as e:
        return {"status": "error", "msg": str(e)}


def _ocr_hotspots(ocr_result, max_items=160):
    """Convert OCR lines/words into click-ready hotspot metadata."""
    hotspots = []
    lines = ocr_result.get("lines", []) if isinstance(ocr_result, dict) else []
    for line in lines:
        words = line.get("words", [])
        if not words:
            continue
        left = min(word["rect"]["left"] for word in words)
        top = min(word["rect"]["top"] for word in words)
        right = max(word["rect"]["right"] for word in words)
        bottom = max(word["rect"]["bottom"] for word in words)
        hotspots.append({
            "kind": "line",
            "text": line.get("text", ""),
            "rect": {"left": left, "top": top, "right": right, "bottom": bottom},
            "click": [int((left + right) / 2), int((top + bottom) / 2)],
        })
        if len(hotspots) >= max_items:
            break
        for word in words:
            hotspots.append({
                "kind": "word",
                "text": word.get("text", ""),
                "rect": word.get("rect"),
                "click": [
                    int((word["rect"]["left"] + word["rect"]["right"]) / 2),
                    int((word["rect"]["top"] + word["rect"]["bottom"]) / 2),
                ],
            })
            if len(hotspots) >= max_items:
                break
        if len(hotspots) >= max_items:
            break
    return hotspots


def cmd_ocr(hwnd, *region_args):
    """OCR text from a window screenshot using Windows built-in OCR.
    Optional region: ocr <hwnd> <x> <y> <w> <h>
    Requires: pip install winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams
    """
    region = None
    if len(region_args) == 4:
        region = [int(a) for a in region_args]
    elif region_args:
        j({"status": "error", "msg": "ocr accepts either 0 or 4 region arguments"})
        return
    j(_ocr_window_capture(hwnd, region))


def cmd_ocr_click(hwnd, text_pattern):
    """Find text via OCR and click its center.
    Uses regex matching on OCR results.
    """
    try:
        ocr_result = _ocr_window_capture(hwnd)
        if ocr_result.get("status") != "ok":
            j(ocr_result)
            return

        pattern = re.compile(text_pattern, re.IGNORECASE)
        for line in ocr_result.get("lines", []):
            words = line.get("words", [])
            for word in words:
                if pattern.search(word.get("text", "")):
                    rect = word["rect"]
                    cx = int((rect["left"] + rect["right"]) / 2)
                    cy = int((rect["top"] + rect["bottom"]) / 2)
                    result = _click_with_diagnostics(hwnd, cx, cy, _left_click)
                    if result.get("status") == "ok":
                        result["clicked_text"] = word.get("text", "")
                    j(result)
                    return

            # Also check full line text
            line_text = " ".join(word.get("text", "") for word in words)
            if pattern.search(line_text):
                # Click center of the line's first matching word span
                if not words:
                    continue
                first = words[0]["rect"]
                last = words[-1]["rect"]
                cx = int((first["left"] + last["right"]) / 2)
                cy = int((first["top"] + first["bottom"]) / 2)
                result = _click_with_diagnostics(hwnd, cx, cy, _left_click)
                if result.get("status") == "ok":
                    result["clicked_text"] = line_text
                j(result)
                return

        j({"status": "error", "msg": f"Text '{text_pattern}' not found via OCR"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_screen_map(hwnd, output_dir=None):
    """Capture a compact screen map: screenshot, OCR hotspots, window identity, and point ownership."""
    hwnd = int(hwnd)
    target = _describe_window(hwnd)
    if not target:
        j({"status": "error", "msg": f"Window {hwnd} not found"})
        return

    capture_dir = _capture_root_dir(output_dir)
    if not capture_dir:
        capture_dir = tempfile.mkdtemp(prefix="dab-screen-map-")

    image_path = os.path.join(capture_dir, f"{_timestamp_slug()}-screen-map-hwnd{hwnd}.png")
    width, height, pixels = _capture_window_pixels(hwnd)
    if not pixels:
        j({"status": "error", "msg": "Failed to capture window"})
        return
    _save_png_from_pixels(width, height, pixels, image_path)

    ocr_result = _ocr_window_capture(hwnd, pixels=pixels, width=width, height=height)
    center_x = int(width / 2)
    center_y = int(height / 2)
    center_abs_x, center_abs_y = _to_abs_coords(hwnd, center_x, center_y)
    center_point = _point_window_info(center_abs_x, center_abs_y)
    cursor_x, cursor_y = _get_cursor_pos()
    cursor_point = _point_window_info(cursor_x, cursor_y)
    child_scan = []
    try:
        children_result = []

        def enum_callback(child_hwnd, _):
            children_result.append(_describe_window(child_hwnd))
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
        user32.EnumChildWindows(hwnd, WNDENUMPROC(enum_callback), 0)
        child_scan = [child for child in children_result if child][:60]
    except Exception:
        child_scan = []

    hotspots = _ocr_hotspots(ocr_result) if ocr_result.get("status") == "ok" else []
    payload = {
        "status": "ok",
        "window": target,
        "foreground": _describe_window(user32.GetForegroundWindow()),
        "screenshot_path": image_path,
        "size": [int(width), int(height)],
        "center_point": center_point,
        "cursor_point": cursor_point,
        "children": child_scan,
        "ocr": {
            "status": ocr_result.get("status"),
            "text_preview": (ocr_result.get("text") or "")[:2000],
            "text_length": len(ocr_result.get("text") or ""),
            "line_count": len(ocr_result.get("lines", [])),
            "hotspots": hotspots,
        },
    }
    if ocr_result.get("status") != "ok":
        payload["ocr"]["error"] = ocr_result.get("msg")

    map_path = os.path.join(capture_dir, f"{_timestamp_slug()}-screen-map-hwnd{hwnd}.json")
    _write_json_file(map_path, payload)
    payload["map_path"] = map_path
    j(payload)


def cmd_capture_burst(hwnd, output_dir, fps="2", duration_s="3"):
    """Capture a low-FPS sequence of screenshots and metadata for debugging."""
    hwnd = int(hwnd)
    try:
        fps_value = max(0.2, min(float(fps), 8.0))
        duration_value = max(0.5, min(float(duration_s), 20.0))
    except Exception:
        j({"status": "error", "msg": "fps and duration_s must be numeric"})
        return
    frame_interval = 1.0 / fps_value
    capture_dir = _capture_root_dir(output_dir)
    if not capture_dir:
        j({"status": "error", "msg": "output_dir is required for capture_burst"})
        return

    started = time.time()
    deadline = started + duration_value
    frames = []
    index = 0
    while True:
        now = time.time()
        if index > 0 and now >= deadline:
            break
        frame_name = f"{_timestamp_slug()}-frame-{index:03d}-hwnd{hwnd}.png"
        frame_path = os.path.join(capture_dir, frame_name)
        try:
            capture = _capture_png(hwnd, frame_path)
            frame = {
                "index": index,
                "timestamp": now,
                "path": frame_path,
                "size": capture["size"],
                "window": _describe_window(hwnd),
                "foreground": _describe_window(user32.GetForegroundWindow()),
            }
            frames.append(frame)
            _write_json_file(os.path.splitext(frame_path)[0] + ".json", frame)
        except Exception as exc:
            frames.append({
                "index": index,
                "timestamp": now,
                "error": str(exc),
                "window": _describe_window(hwnd),
            })
        index += 1
        sleep_for = frame_interval - (time.time() - now)
        if sleep_for > 0:
            time.sleep(sleep_for)

    manifest = {
        "status": "ok",
        "hwnd": hwnd,
        "fps": fps_value,
        "duration_s": round(time.time() - started, 3),
        "frame_count": len(frames),
        "directory": capture_dir,
        "frames": frames,
    }
    manifest_path = os.path.join(capture_dir, f"{_timestamp_slug()}-burst-hwnd{hwnd}.json")
    _write_json_file(manifest_path, manifest)
    j({**manifest, "manifest_path": manifest_path})


# ── Image template matching ─────────────────────────────────────────────────

def cmd_find_image(hwnd, template_path, threshold="0.9"):
    """Find a template image within a window screenshot.
    Returns the position of the best match. Uses PIL for pixel comparison.
    threshold: 0.0-1.0, higher = stricter match (default 0.9).
    """
    if not HAS_PIL:
        j({"status": "error", "msg": "Pillow required. Install: pip install Pillow"})
        return

    try:
        from PIL import Image
        import math

        threshold = float(threshold)
        w, h, pixels = _capture_window_pixels(hwnd)
        if not pixels:
            j({"status": "error", "msg": "Failed to capture window"})
            return

        screenshot = Image.frombuffer('RGBA', (w, h), pixels, 'raw', 'BGRA', 0, 1).convert('RGB')
        template = Image.open(template_path).convert('RGB')
        tw, th = template.size

        if tw > w or th > h:
            j({"status": "error", "msg": f"Template ({tw}x{th}) larger than window ({w}x{h})"})
            return

        # Convert to pixel arrays for fast comparison
        ss_pixels = screenshot.load()
        tpl_pixels = template.load()
        total_pixels = tw * th

        best_score = 0.0
        best_x, best_y = 0, 0

        # Sliding window search with early termination
        # Step size for coarse search (speeds up large images)
        step = max(1, min(tw, th) // 4) if w * h > 500000 else 1

        for sy in range(0, h - th + 1, step):
            for sx in range(0, w - tw + 1, step):
                # Quick check: compare a few sample pixels first
                matches = 0
                samples = min(20, total_pixels)
                for i in range(samples):
                    tx = (i * 7) % tw  # pseudo-random sampling
                    ty = (i * 13) % th
                    sr, sg, sb = ss_pixels[sx + tx, sy + ty]
                    tr, tg, tb = tpl_pixels[tx, ty]
                    if abs(sr - tr) < 30 and abs(sg - tg) < 30 and abs(sb - tb) < 30:
                        matches += 1

                if matches / samples < threshold * 0.8:
                    continue

                # Full comparison
                match_count = 0
                for ty in range(th):
                    for tx in range(tw):
                        sr, sg, sb = ss_pixels[sx + tx, sy + ty]
                        tr, tg, tb = tpl_pixels[tx, ty]
                        if abs(sr - tr) < 30 and abs(sg - tg) < 30 and abs(sb - tb) < 30:
                            match_count += 1

                score = match_count / total_pixels
                if score > best_score:
                    best_score = score
                    best_x, best_y = sx, sy

        # If coarse search found something promising, refine around it
        if step > 1 and best_score >= threshold * 0.9:
            for sy in range(max(0, best_y - step), min(h - th + 1, best_y + step + 1)):
                for sx in range(max(0, best_x - step), min(w - tw + 1, best_x + step + 1)):
                    match_count = 0
                    for ty in range(th):
                        for tx in range(tw):
                            sr, sg, sb = ss_pixels[sx + tx, sy + ty]
                            tr, tg, tb = tpl_pixels[tx, ty]
                            if abs(sr - tr) < 30 and abs(sg - tg) < 30 and abs(sb - tb) < 30:
                                match_count += 1
                    score = match_count / total_pixels
                    if score > best_score:
                        best_score = score
                        best_x, best_y = sx, sy

        if best_score >= threshold:
            cx = best_x + tw // 2
            cy = best_y + th // 2
            j({"status": "ok", "found": True, "score": round(best_score, 4),
               "x": best_x, "y": best_y, "center": [cx, cy],
               "template_size": [tw, th]})
        else:
            j({"status": "ok", "found": False, "best_score": round(best_score, 4),
               "msg": f"Best match {best_score:.2%} below threshold {threshold:.0%}"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_click_image(hwnd, template_path, threshold="0.9"):
    """Find a template image and click its center."""
    if not HAS_PIL:
        j({"status": "error", "msg": "Pillow required. Install: pip install Pillow"})
        return

    try:
        from PIL import Image

        threshold = float(threshold)
        w, h, pixels = _capture_window_pixels(hwnd)
        if not pixels:
            j({"status": "error", "msg": "Failed to capture window"})
            return

        screenshot = Image.frombuffer('RGBA', (w, h), pixels, 'raw', 'BGRA', 0, 1).convert('RGB')
        template = Image.open(template_path).convert('RGB')
        tw, th = template.size

        ss_pixels = screenshot.load()
        tpl_pixels = template.load()
        total_pixels = tw * th

        best_score = 0.0
        best_x, best_y = 0, 0

        for sy in range(0, h - th + 1):
            for sx in range(0, w - tw + 1):
                # Quick sample check
                matches = 0
                samples = min(20, total_pixels)
                for i in range(samples):
                    tx = (i * 7) % tw
                    ty = (i * 13) % th
                    sr, sg, sb = ss_pixels[sx + tx, sy + ty]
                    tr, tg, tb = tpl_pixels[tx, ty]
                    if abs(sr - tr) < 30 and abs(sg - tg) < 30 and abs(sb - tb) < 30:
                        matches += 1
                if matches / samples < threshold * 0.8:
                    continue

                match_count = 0
                for ty in range(th):
                    for tx in range(tw):
                        sr, sg, sb = ss_pixels[sx + tx, sy + ty]
                        tr, tg, tb = tpl_pixels[tx, ty]
                        if abs(sr - tr) < 30 and abs(sg - tg) < 30 and abs(sb - tb) < 30:
                            match_count += 1
                score = match_count / total_pixels
                if score > best_score:
                    best_score = score
                    best_x, best_y = sx, sy

        if best_score >= threshold:
            cx = best_x + tw // 2
            cy = best_y + th // 2
            _focus_window(hwnd)
            abs_x, abs_y = _to_abs_coords(hwnd, cx, cy)
            time.sleep(0.05)
            _left_click(abs_x, abs_y)
            j({"status": "ok", "clicked": True, "score": round(best_score, 4),
               "window_coords": [cx, cy], "abs_coords": [abs_x, abs_y]})
        else:
            j({"status": "ok", "clicked": False, "best_score": round(best_score, 4),
               "msg": f"Template not found (best {best_score:.2%} < {threshold:.0%})"})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


# ── Chrome DevTools Protocol ────────────────────────────────────────────────

def _cdp_get_targets(port=9222):
    """Get list of CDP debug targets from http://localhost:{port}/json."""
    import urllib.request
    try:
        url = f"http://localhost:{port}/json"
        with urllib.request.urlopen(url, timeout=3) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return None


def _cdp_send(ws_url, method, params=None, timeout=5):
    """Send a CDP command via WebSocket and return the result.
    Uses a simple raw-socket WebSocket implementation (no external deps).
    """
    import socket
    import hashlib
    import base64
    from urllib.parse import urlparse

    parsed = urlparse(ws_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 80
    path = parsed.path or "/"

    sock = socket.create_connection((host, port), timeout=timeout)
    # WebSocket handshake
    key = base64.b64encode(os.urandom(16)).decode()
    handshake = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"\r\n"
    )
    sock.sendall(handshake.encode())

    # Read handshake response
    response = b""
    while b"\r\n\r\n" not in response:
        response += sock.recv(4096)

    # Send CDP command as WebSocket text frame
    msg = json.dumps({"id": 1, "method": method, "params": params or {}})
    msg_bytes = msg.encode()
    mask_key = os.urandom(4)

    # Build WebSocket frame
    frame = bytearray()
    frame.append(0x81)  # FIN + text opcode
    length = len(msg_bytes)
    if length < 126:
        frame.append(0x80 | length)  # MASK bit + length
    elif length < 65536:
        frame.append(0x80 | 126)
        frame.extend(struct.pack(">H", length))
    else:
        frame.append(0x80 | 127)
        frame.extend(struct.pack(">Q", length))
    frame.extend(mask_key)
    frame.extend(bytes(b ^ mask_key[i % 4] for i, b in enumerate(msg_bytes)))
    sock.sendall(frame)

    # Read response frame
    sock.settimeout(timeout)
    data = b""
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
        # Try to parse WebSocket frame
        if len(data) >= 2:
            payload_len = data[1] & 0x7F
            offset = 2
            if payload_len == 126:
                if len(data) < 4:
                    continue
                payload_len = struct.unpack(">H", data[2:4])[0]
                offset = 4
            elif payload_len == 127:
                if len(data) < 10:
                    continue
                payload_len = struct.unpack(">Q", data[2:10])[0]
                offset = 10
            if len(data) >= offset + payload_len:
                payload = data[offset:offset + payload_len]
                sock.close()
                return json.loads(payload.decode())
    sock.close()
    return None


def _cdp_pick_ws_url(port):
    targets = _cdp_get_targets(int(port))
    if not targets:
        return None, None, {"status": "error", "msg": f"No CDP targets at localhost:{port}"}
    def _score_target(target):
        if not isinstance(target, dict):
            return -100
        if target.get("type") != "page" or not target.get("webSocketDebuggerUrl"):
            return -100
        url = str(target.get("url", "") or "").lower()
        title = str(target.get("title", "") or "").lower()
        score = 0
        if url.startswith("file://") or url.startswith("http://") or url.startswith("https://"):
            score += 100
        if url.startswith("devtools://") or url.startswith("edge://") or url.startswith("chrome://"):
            score -= 100
        if url.startswith("chrome-extension://"):
            score -= 80
        if title.startswith("devtools"):
            score -= 60
        return score

    ranked_targets = sorted(targets, key=_score_target, reverse=True)
    for target in ranked_targets:
        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
            return target["webSocketDebuggerUrl"], target, None
    first = targets[0] if targets else {}
    ws_url = first.get("webSocketDebuggerUrl")
    if not ws_url:
        return None, first, {"status": "error", "msg": "No WebSocket URL found in targets"}
    return ws_url, first, None


def _cdp_target_meta(target):
    return {
        "target_title": target.get("title", "") if isinstance(target, dict) else "",
        "target_url": target.get("url", "") if isinstance(target, dict) else "",
        "target_type": target.get("type", "") if isinstance(target, dict) else "",
        "target_id": target.get("id", "") if isinstance(target, dict) else "",
    }


def _cdp_runtime_value(result):
    if not result or "result" not in result:
        return None
    return result["result"].get("result", {})


def _cdp_runtime_error(result, fallback):
    if result and "error" in result:
        message = result["error"].get("message") or fallback
        return {"status": "error", "msg": message, "raw": result}
    return {"status": "error", "msg": fallback, "raw": result}


def _cdp_eval_value(ws_url, expression, *, by_value=True):
    return _cdp_send(ws_url, "Runtime.evaluate", {
        "expression": expression,
        "returnByValue": by_value,
    })


def cmd_cdp_list(port="9222"):
    """List Chrome DevTools Protocol debug targets.
    Requires the app to be launched with --remote-debugging-port=<port>.
    """
    try:
        targets = _cdp_get_targets(int(port))
        if targets is None:
            j({"status": "error",
               "msg": f"Cannot connect to CDP at localhost:{port}. "
                      f"Launch the app with --remote-debugging-port={port}"})
            return
        pages = [{"title": t.get("title", ""), "url": t.get("url", ""),
                  "type": t.get("type", ""), "id": t.get("id", ""),
                  "ws_url": t.get("webSocketDebuggerUrl", "")}
                 for t in targets]
        j({"status": "ok", "targets": pages, "count": len(pages)})
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_cdp_eval(port, expr):
    """Evaluate a JavaScript expression in the first browser page via CDP.
    Returns the result value.
    """
    try:
        ws_url, target, error = _cdp_pick_ws_url(port)
        if error:
            j(error)
            return

        result = _cdp_eval_value(ws_url, expr)
        if result and "result" in result:
            val = _cdp_runtime_value(result) or {}
            payload = {"status": "ok", "value": val.get("value"),
                       "type": val.get("type"), "description": val.get("description")}
            payload.update(_cdp_target_meta(target))
            j(payload)
        else:
            payload = _cdp_runtime_error(result, "No result from CDP")
            payload.update(_cdp_target_meta(target))
            j(payload)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_cdp_click(port, selector):
    """Click a DOM element by CSS selector via CDP.
    Finds the element's bounding box and dispatches mouse events.
    """
    try:
        ws_url, target, error = _cdp_pick_ws_url(port)
        if error:
            j(error)
            return

        # Get element box model
        js = f"""
        (function() {{
            var el = document.querySelector({json.dumps(selector)});
            if (!el) return null;
            var r = el.getBoundingClientRect();
            return {{x: r.x + r.width/2, y: r.y + r.height/2, w: r.width, h: r.height}};
        }})()
        """
        result = _cdp_eval_value(ws_url, js)
        if not result or "result" not in result:
            payload = _cdp_runtime_error(result, "CDP eval failed")
            payload.update(_cdp_target_meta(target))
            j(payload)
            return

        val = result["result"].get("result", {}).get("value")
        if not val:
            payload = {"status": "error", "msg": f"Element '{selector}' not found in DOM"}
            payload.update(_cdp_target_meta(target))
            j(payload)
            return

        cx, cy = val["x"], val["y"]
        # Dispatch click events
        for event_type in ["mousePressed", "mouseReleased"]:
            _cdp_send(ws_url, "Input.dispatchMouseEvent", {
                "type": event_type,
                "x": cx, "y": cy,
                "button": "left",
                "clickCount": 1,
            })
            time.sleep(0.02)

        payload = {"status": "ok", "selector": selector,
                   "coords": [round(cx), round(cy)]}
        payload.update(_cdp_target_meta(target))
        j(payload)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_cdp_text(port, selector):
    """Get text content of a DOM element via CDP."""
    try:
        ws_url, target, error = _cdp_pick_ws_url(port)
        if error:
            j(error)
            return

        js = f"document.querySelector({json.dumps(selector)})?.innerText || ''"
        result = _cdp_eval_value(ws_url, js)
        if result and "result" in result:
            text = result["result"].get("result", {}).get("value", "")
            payload = {"status": "ok", "selector": selector, "text": text}
            payload.update(_cdp_target_meta(target))
            j(payload)
        else:
            payload = _cdp_runtime_error(result, "CDP eval failed")
            payload.update(_cdp_target_meta(target))
            j(payload)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_cdp_elements(port, selector="button, a, input, textarea, select, [role], [data-testid], h1, h2, h3"):
    """Discover DOM elements with text, attributes, and viewport geometry."""
    try:
        ws_url, target, error = _cdp_pick_ws_url(port)
        if error:
            j(error)
            return

        js = f"""
        (() => {{
            const selector = {json.dumps(selector)};
            const nodes = Array.from(document.querySelectorAll(selector)).slice(0, 80);
            return nodes.map((el, index) => {{
                const rect = el.getBoundingClientRect();
                const text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                const role = el.getAttribute('role') || '';
                const id = el.id || '';
                const href = el.getAttribute('href') || '';
                const name = el.getAttribute('name') || '';
                const type = el.getAttribute('type') || '';
                const aria = el.getAttribute('aria-label') || '';
                return {{
                    index,
                    tag: (el.tagName || '').toLowerCase(),
                    id,
                    classes: Array.from(el.classList || []).slice(0, 8),
                    role,
                    name,
                    type,
                    href,
                    aria_label: aria,
                    text,
                    visible: !!(rect.width > 0 && rect.height > 0),
                    rect: {{
                        x: Math.round(rect.x),
                        y: Math.round(rect.y),
                        width: Math.round(rect.width),
                        height: Math.round(rect.height)
                    }}
                }};
            }});
        }})()
        """
        result = _cdp_eval_value(ws_url, js)
        if result and "result" in result:
            elements = result["result"].get("result", {}).get("value", []) or []
            payload = {"status": "ok", "selector": selector, "elements": elements, "count": len(elements)}
            payload.update(_cdp_target_meta(target))
            j(payload)
        else:
            payload = _cdp_runtime_error(result, "CDP elements discovery failed")
            payload.update(_cdp_target_meta(target))
            j(payload)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_cdp_page_text(port, selector="body"):
    """Read visible text from the page or from a subtree selected by CSS."""
    try:
        ws_url, target, error = _cdp_pick_ws_url(port)
        if error:
            j(error)
            return

        js = f"""
        (() => {{
            const el = document.querySelector({json.dumps(selector)});
            if (!el) return null;
            return (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
        }})()
        """
        result = _cdp_eval_value(ws_url, js)
        if result and "result" in result:
            text = result["result"].get("result", {}).get("value")
            if text is None:
                payload = {"status": "error", "selector": selector, "msg": f"Element '{selector}' not found in DOM"}
            else:
                payload = {"status": "ok", "selector": selector, "text": text, "length": len(text)}
            payload.update(_cdp_target_meta(target))
            j(payload)
        else:
            payload = _cdp_runtime_error(result, "CDP page text read failed")
            payload.update(_cdp_target_meta(target))
            j(payload)
    except Exception as e:
        j({"status": "error", "msg": str(e)})


def cmd_cdp_html(port, selector="html"):
    """Get outerHTML from the page or a selected subtree."""
    try:
        ws_url, target, error = _cdp_pick_ws_url(port)
        if error:
            j(error)
            return

        js = f"""
        (() => {{
            const el = document.querySelector({json.dumps(selector)});
            if (!el) return null;
            return el.outerHTML || '';
        }})()
        """
        result = _cdp_eval_value(ws_url, js)
        if result and "result" in result:
            html = result["result"].get("result", {}).get("value")
            if html is None:
                payload = {"status": "error", "selector": selector, "msg": f"Element '{selector}' not found in DOM"}
            else:
                payload = {
                    "status": "ok",
                    "selector": selector,
                    "html": html,
                    "length": len(html),
                    "snippet": html[:400],
                }
            payload.update(_cdp_target_meta(target))
            j(payload)
        else:
            payload = _cdp_runtime_error(result, "CDP HTML read failed")
            payload.update(_cdp_target_meta(target))
            j(payload)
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
        "prepare_window":  (cmd_prepare_window, [1, 6]),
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
        "send_keys":       (cmd_send_keys, [2, 3]),
        "type_text":       (cmd_type_text, [2, 3]),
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
        # Tooltip
        "get_tooltip":     (cmd_get_tooltip, 0),
        # Window inspection
        "window_at":       (cmd_window_at, 2),
        "verify_target":   (cmd_verify_target, [1, 3]),
        "wait_idle":       (cmd_wait_idle, [1, 2]),
        "get_pixel":       (cmd_get_pixel, 3),
        # Background text
        "post_text":       (cmd_post_text, 2),
        "console_text":    (cmd_console_text, 2),
        "console_keys":    (cmd_console_keys, 2),
        "console_read":    (cmd_console_read, [1, 2]),
        # Element waiting
        "wait_element":    (cmd_wait_element, [2, 3]),
        # OCR
        "ocr":             (cmd_ocr, [1, 5]),
        "ocr_click":       (cmd_ocr_click, 2),
        "screen_map":      (cmd_screen_map, [1, 2]),
        "capture_burst":   (cmd_capture_burst, [2, 4]),
        # Image matching
        "find_image":      (cmd_find_image, [2, 3]),
        "click_image":     (cmd_click_image, [2, 3]),
        "locate_visual":   (cmd_locate_visual, [1, 4]),
        "element_map":     (cmd_element_map, [1, 4]),
        # Chrome DevTools Protocol
        "cdp_list":        (cmd_cdp_list, [0, 1]),
        "cdp_eval":        (cmd_cdp_eval, 2),
        "cdp_click":       (cmd_cdp_click, 2),
        "cdp_text":        (cmd_cdp_text, 2),
        "cdp_elements":    (cmd_cdp_elements, [1, 2]),
        "cdp_page_text":   (cmd_cdp_page_text, [1, 2]),
        "cdp_html":        (cmd_cdp_html, [1, 2]),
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
