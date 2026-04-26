"""
Tool Dispatch and Integration Tests
=====================================
Tests for DAB tools, VS Code tools, instance management, and MagicHat
communication through the MCP server layer with mocked subprocess calls.

Run: python -m pytest test_tool_dispatch.py -v
"""

import json
import os
import sys
import tempfile
import pytest
from unittest.mock import patch, MagicMock

# Use a temp DB for tests
TEST_DB = os.path.join(tempfile.gettempdir(), "wizard_test_dispatch.db")
os.environ["WIZARD_DB"] = TEST_DB
os.environ["WIZARD_DISABLE_DAB_INLINE"] = "1"

if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

import wizard_db as db
import wizard_mcp_server as mcp

# Pin both modules to the temp DB even when this file is imported after other
# test modules that already initialized wizard_db.
db.DEFAULT_DB_PATH = TEST_DB
mcp._db = db

# Force subprocess path even if dab_inline was loaded by a prior test module
mcp._HAS_DAB_INLINE = False


@pytest.fixture(autouse=True)
def clean_db():
    """Reset DB between tests."""
    os.environ["WIZARD_DB"] = TEST_DB
    db.DEFAULT_DB_PATH = TEST_DB
    mcp._db = db
    db.init_db()
    with db.get_db() as conn:
        conn.execute("DELETE FROM structured_memory")
        conn.execute("DELETE FROM instances")
        conn.execute("DELETE FROM magichat_messages")
        conn.execute("DELETE FROM instance_tasks")
        conn.execute("DELETE FROM progress_snapshots")
    yield


# ═══════════════════════════════════════════════════════════════════════
#  HELPER: Mock DAB subprocess responses
# ═══════════════════════════════════════════════════════════════════════

def mock_dab_result(result_dict):
    """Create a mock subprocess.run result that returns JSON."""
    mock = MagicMock()
    mock.stdout = json.dumps(result_dict).encode("utf-8")
    mock.stderr = b""
    mock.returncode = 0
    return mock


def mock_dab_error(msg):
    """Create a mock subprocess.run result that returns an error."""
    mock = MagicMock()
    mock.stdout = b""
    mock.stderr = msg.encode("utf-8")
    mock.returncode = 1
    return mock


def mock_text_json_result(result_dict, returncode=0):
    """Create a text-mode subprocess result for non-DAB helpers."""
    mock = MagicMock()
    mock.stdout = json.dumps(result_dict)
    mock.stderr = ""
    mock.returncode = returncode
    return mock


# ═══════════════════════════════════════════════════════════════════════
#  TERMINAL SESSION HANDOFF TOOLS
# ═══════════════════════════════════════════════════════════════════════

class TestTerminalSessionHandoff:
    """Test shared session handoff MCP wrappers."""

    def test_tools_registered(self):
        names = {tool["name"] for tool in mcp.TOOLS}
        assert "terminal_session_discover" in names
        assert "terminal_session_handoff" in names
        assert "terminal_session_monitor" in names
        assert "terminal_session_close_original" in names
        assert "terminal_session_snapshot" in names
        assert "terminal_session_close_tab" in names

    @patch("wizard_mcp_server.subprocess.run")
    def test_discover_invokes_shared_script(self, mock_run):
        mock_run.return_value = mock_text_json_result({"status": "ok", "candidates": []})

        result = mcp.terminal_session_discover({
            "provider": "codex",
            "project": "Wizard_Erasmus",
            "no_windows": True,
            "limit": 3,
        })

        assert result["status"] == "ok"
        command = mock_run.call_args.args[0]
        assert "session_handoff.py" in command[1]
        assert command[2] == "discover"
        assert "--provider" in command
        assert "codex" in command
        assert "--project" in command
        assert "Wizard_Erasmus" in command
        assert "--no-windows" in command
        assert "--json" in command

    @patch("wizard_mcp_server.subprocess.run")
    def test_handoff_dry_run_defaults_to_first(self, mock_run):
        mock_run.return_value = mock_text_json_result({"status": "ok", "steps": []})

        result = mcp.terminal_session_handoff({
            "provider": "codex",
            "session_id": "019d-test",
            "loop": True,
            "dry_run": True,
            "period": 60,
        })

        assert result["status"] == "ok"
        command = mock_run.call_args.args[0]
        assert command[2] == "handoff"
        assert "--session-id" in command
        assert "019d-test" in command
        assert "--dry-run" in command
        assert "--first" in command

    @patch("wizard_mcp_server.subprocess.run")
    def test_snapshot_invokes_shared_script(self, mock_run):
        mock_run.return_value = mock_text_json_result({"status": "ok", "windows": []})

        result = mcp.terminal_session_snapshot({"hwnd": [123], "include_text": True})

        assert result["status"] == "ok"
        command = mock_run.call_args.args[0]
        assert command[2:] == ["snapshot", "--hwnd", "123", "--include-text", "--json"]

    @patch("wizard_mcp_server.subprocess.run")
    def test_close_tab_requires_explicit_confirmation(self, mock_run):
        mock_run.return_value = mock_text_json_result({"status": "dry_run"})

        result = mcp.terminal_session_close_tab({
            "hwnd": 123,
            "require_text": ["old transcript"],
            "dry_run": True,
        })

        assert result["status"] == "dry_run"
        command = mock_run.call_args.args[0]
        assert "--require-text" in command
        assert "old transcript" in command
        assert "--confirm-close-tab" not in command


# ═══════════════════════════════════════════════════════════════════════
#  DAB WINDOW DISCOVERY TOOLS
# ═══════════════════════════════════════════════════════════════════════

class TestDabWindowDiscovery:
    """Test DAB window discovery tools with mocked subprocess."""

    @patch("wizard_mcp_server.subprocess.run")
    def test_list_windows(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "windows": [
                {"hwnd": 12345, "title": "VS Code", "class": "Chrome_WidgetWin_1"},
                {"hwnd": 67890, "title": "Explorer", "class": "CabinetWClass"},
            ]
        })
        result = mcp.dab_list_windows({})
        assert result["status"] == "ok"
        assert len(result["windows"]) == 2
        assert result["windows"][0]["title"] == "VS Code"

    @patch("wizard_mcp_server.subprocess.run")
    def test_find_window(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "windows": [{"hwnd": 12345, "title": "Wizard_Erasmus - VS Code"}]
        })
        result = mcp.dab_find_window({"title_regex": "Wizard.*VS Code"})
        assert result["status"] == "ok"
        assert result["windows"][0]["hwnd"] == 12345

    @patch("wizard_mcp_server.subprocess.run")
    def test_wait_window_with_timeout(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok", "windows": [{"hwnd": 99}]
        })
        result = mcp.dab_wait_window({"title_regex": "Notepad", "timeout": 5})
        assert result["status"] == "ok"
        # Verify timeout was passed as argument
        call_args = mock_run.call_args[0][0]
        assert "5" in call_args


# ═══════════════════════════════════════════════════════════════════════
#  DAB WINDOW MANAGEMENT TOOLS
# ═══════════════════════════════════════════════════════════════════════

class TestDabWindowManagement:

    @patch("wizard_mcp_server.subprocess.run")
    def test_focus(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_focus({"hwnd": 12345})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_minimize(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_minimize({"hwnd": 12345})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_maximize(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_maximize({"hwnd": 12345})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_restore(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_restore({"hwnd": 12345})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_get_window_rect(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok", "left": 0, "top": 0, "width": 1920, "height": 1080, "dpi": 96
        })
        result = mcp.dab_get_window_rect({"hwnd": 12345})
        assert result["width"] == 1920

    @patch("wizard_mcp_server.subprocess.run")
    def test_screenshot(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "path": "test.png"})
        result = mcp.dab_screenshot({"hwnd": 12345, "path": "test.png"})
        assert result["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
#  DAB MOUSE TOOLS
# ═══════════════════════════════════════════════════════════════════════

class TestDabMouse:

    @patch("wizard_mcp_server.subprocess.run")
    def test_click(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_click({"hwnd": 100, "x": 50, "y": 75})
        assert result["status"] == "ok"
        call_args = mock_run.call_args[0][0]
        assert "click" in call_args
        assert "100" in call_args
        assert "50" in call_args

    @patch("wizard_mcp_server.subprocess.run")
    def test_right_click(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_right_click({"hwnd": 100, "x": 50, "y": 75})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_double_click(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_double_click({"hwnd": 100, "x": 50, "y": 75})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_move(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_move({"hwnd": 100, "x": 50, "y": 75})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_drag(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_drag({"hwnd": 100, "x1": 10, "y1": 20, "x2": 100, "y2": 200})
        assert result["status"] == "ok"
        call_args = mock_run.call_args[0][0]
        assert "drag" in call_args

    @patch("wizard_mcp_server.subprocess.run")
    def test_scroll(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_scroll({"hwnd": 100, "x": 50, "y": 75, "amount": -3})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_hscroll(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_hscroll({"hwnd": 100, "x": 50, "y": 75, "amount": 2})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_abs_click(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_abs_click({"x": 960, "y": 540})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_abs_right_click(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_abs_right_click({"x": 960, "y": 540})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_abs_move(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_abs_move({"x": 960, "y": 540})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_verify_target_with_point(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "safe_to_click": True})
        result = mcp.dab_verify_target({"hwnd": 100, "x": 50, "y": 75})
        assert result["status"] == "ok"
        call_args = mock_run.call_args[0][0]
        assert "verify_target" in call_args
        assert "100" in call_args
        assert "50" in call_args
        assert "75" in call_args

    @patch("wizard_mcp_server.subprocess.run")
    def test_screen_map(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "map_path": "capture.json"})
        result = mcp.dab_screen_map({"hwnd": 100, "output_dir": "captures"})
        assert result["status"] == "ok"
        call_args = mock_run.call_args[0][0]
        assert "screen_map" in call_args
        assert "captures" in call_args

    @patch("wizard_mcp_server.subprocess.run")
    def test_capture_burst(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "frame_count": 4})
        result = mcp.dab_capture_burst({"hwnd": 100, "output_dir": "captures", "fps": 2, "duration_s": 3})
        assert result["status"] == "ok"
        call_args = mock_run.call_args[0][0]
        assert "capture_burst" in call_args
        assert "captures" in call_args


# ═══════════════════════════════════════════════════════════════════════
#  DAB KEYBOARD & CLIPBOARD
# ═══════════════════════════════════════════════════════════════════════

class TestDabKeyboard:

    @patch("wizard_mcp_server.subprocess.run")
    def test_send_keys(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_send_keys({"hwnd": 100, "keys": "^c"})
        assert result["status"] == "ok"
        call_args = mock_run.call_args[0][0]
        assert "^c" in call_args

    @patch("wizard_mcp_server.subprocess.run")
    def test_type_text(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_type_text({"hwnd": 100, "text": "Hello World"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_get_cursor(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "x": 500, "y": 300})
        result = mcp.dab_get_cursor({})
        assert result["x"] == 500

    @patch("wizard_mcp_server.subprocess.run")
    def test_clipboard_get(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "text": "copied text"})
        result = mcp.dab_clipboard_get({})
        assert result["text"] == "copied text"

    @patch("wizard_mcp_server.subprocess.run")
    def test_clipboard_set(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_clipboard_set({"text": "new clipboard"})
        assert result["status"] == "ok"


class TestSafeDab:

    @patch("wizard_mcp_server.subprocess.run")
    def test_blocks_click_when_verify_target_fails(self, mock_run):
        mock_run.side_effect = [
            mock_dab_result({"status": "ok", "windows": [{"hwnd": 100, "title": "Target"}]}),
            mock_dab_result({"status": "ok"}),
            mock_dab_result({"status": "ok", "safe_to_click": False, "foreground_ok": False}),
        ]

        result = mcp.safe_dab(100, "click", 50, 75)

        assert result["status"] == "error"
        assert "Refusing interactive action" in result["msg"]

    @patch("wizard_mcp_server.subprocess.run")
    def test_blocks_typing_when_foreground_is_wrong(self, mock_run):
        mock_run.side_effect = [
            mock_dab_result({"status": "ok", "windows": [{"hwnd": 100, "title": "Target"}]}),
            mock_dab_result({"status": "ok"}),
            mock_dab_result({"status": "ok", "safe_to_type": False, "foreground_ok": False}),
        ]

        result = mcp.safe_dab(100, "type_text", "hello")

        assert result["status"] == "error"
        assert "foreground" in result["msg"].lower()


# ═══════════════════════════════════════════════════════════════════════
#  DAB UI TREE & ELEMENTS
# ═══════════════════════════════════════════════════════════════════════

class TestDabUiTree:

    @patch("wizard_mcp_server.subprocess.run")
    def test_tree(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "tree": [{"name": "root", "children": [{"name": "button1"}]}]
        })
        result = mcp.dab_tree({"hwnd": 100})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_tree_with_depth(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "tree": []})
        result = mcp.dab_tree({"hwnd": 100, "depth": 5})
        call_args = mock_run.call_args[0][0]
        assert "5" in call_args

    @patch("wizard_mcp_server.subprocess.run")
    def test_find_element(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok", "elements": [{"name": "Save", "rect": {"x": 10, "y": 20}}]
        })
        result = mcp.dab_find_element({"hwnd": 100, "name": "Save"})
        assert result["elements"][0]["name"] == "Save"

    @patch("wizard_mcp_server.subprocess.run")
    def test_click_element(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_click_element({"hwnd": 100, "name": "OK"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_wait_element(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "found": True})
        result = mcp.dab_wait_element({"hwnd": 100, "name": "Done", "timeout": 10})
        assert result["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
#  DAB BACKGROUND ACTIONS
# ═══════════════════════════════════════════════════════════════════════

class TestDabBackground:

    @patch("wizard_mcp_server.subprocess.run")
    def test_bg_click(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_bg_click({"hwnd": 100, "x": 50, "y": 75})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_post_keys(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_post_keys({"hwnd": 100, "keys": "{ENTER}"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_post_text(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_post_text({"hwnd": 100, "text": "hello"})
        assert result["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
#  DAB OCR & IMAGE MATCHING
# ═══════════════════════════════════════════════════════════════════════

class TestDabOcr:

    @patch("wizard_mcp_server.subprocess.run")
    def test_ocr_full_window(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok", "text": "File Edit View Help"
        })
        result = mcp.dab_ocr({"hwnd": 100})
        assert result["text"] == "File Edit View Help"

    @patch("wizard_mcp_server.subprocess.run")
    def test_ocr_with_region(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "text": "OK"})
        result = mcp.dab_ocr({"hwnd": 100, "x": 10, "y": 20, "w": 100, "h": 50})
        assert result["status"] == "ok"
        call_args = mock_run.call_args[0][0]
        assert "10" in call_args and "20" in call_args

    @patch("wizard_mcp_server.subprocess.run")
    def test_ocr_click(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "clicked": True})
        result = mcp.dab_ocr_click({"hwnd": 100, "text": "Submit"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_find_image(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok", "found": True, "x": 100, "y": 200, "confidence": 0.95
        })
        result = mcp.dab_find_image({"hwnd": 100, "template": "button.png", "threshold": 0.9})
        assert result["found"] is True
        assert result["confidence"] == 0.95

    @patch("wizard_mcp_server.subprocess.run")
    def test_click_image(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "clicked": True})
        result = mcp.dab_click_image({"hwnd": 100, "template": "icon.png"})
        assert result["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
#  DAB WINDOW INSPECTION
# ═══════════════════════════════════════════════════════════════════════

class TestDabInspection:

    @patch("wizard_mcp_server.subprocess.run")
    def test_window_at(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok", "hwnd": 12345, "title": "VS Code"
        })
        result = mcp.dab_window_at({"x": 500, "y": 300})
        assert result["hwnd"] == 12345

    @patch("wizard_mcp_server.subprocess.run")
    def test_wait_idle(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_wait_idle({"hwnd": 100, "timeout": 5})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_get_pixel(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok", "r": 255, "g": 0, "b": 0
        })
        result = mcp.dab_get_pixel({"hwnd": 100, "x": 50, "y": 50})
        assert result["r"] == 255

    @patch("wizard_mcp_server.subprocess.run")
    def test_get_tooltip(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "text": "Save file"})
        result = mcp.dab_get_tooltip({})
        assert result["text"] == "Save file"


# ═══════════════════════════════════════════════════════════════════════
#  DAB WEBVIEW/CHROMIUM TOOLS
# ═══════════════════════════════════════════════════════════════════════

class TestDabWebview:

    @patch("wizard_mcp_server.subprocess.run")
    def test_child_windows(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "children": [{"hwnd": 999, "class": "Chrome_RenderWidgetHostHWND"}]
        })
        result = mcp.dab_child_windows({"hwnd": 100})
        assert result["children"][0]["class"] == "Chrome_RenderWidgetHostHWND"

    @patch("wizard_mcp_server.subprocess.run")
    def test_find_child(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "hwnd": 999})
        result = mcp.dab_find_child({"hwnd": 100, "class_regex": "Chrome_Render"})
        assert result["hwnd"] == 999

    @patch("wizard_mcp_server.subprocess.run")
    def test_cdp_list(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok", "targets": [{"title": "Page", "url": "http://localhost"}]
        })
        result = mcp.dab_cdp_list({"port": 9222})
        assert result["targets"][0]["title"] == "Page"

    @patch("wizard_mcp_server.subprocess.run")
    def test_cdp_eval(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "result": 42})
        result = mcp.dab_cdp_eval({"port": 9222, "expression": "1+1"})
        assert result["result"] == 42


# ═══════════════════════════════════════════════════════════════════════
#  DAB MENU & PROCESS
# ═══════════════════════════════════════════════════════════════════════

class TestDabMenuProcess:

    @patch("wizard_mcp_server.subprocess.run")
    def test_menu(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.dab_menu({"hwnd": 100, "path": "File->Save"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_run(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "pid": 1234})
        result = mcp.dab_run({"command": "notepad.exe"})
        assert result["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
#  VS CODE AUTOMATION TOOLS
# ═══════════════════════════════════════════════════════════════════════

class TestVsCodeTools:

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_find(self, mock_run):
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "windows": [{"hwnd": 5555, "title": "Wizard_Erasmus - Visual Studio Code"}]
        })
        result = mcp.vscode_find({"pattern": "Wizard"})
        assert result["windows"][0]["hwnd"] == 5555

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_find_no_pattern(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "windows": []})
        result = mcp.vscode_find({})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_new_window(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_new_window({})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_open_project(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_open_project({"path": "C:/Projects/test"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_open_file(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_open_file({"path": "C:/test.py"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_command_palette(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_command_palette({"hwnd": 5555, "command": "Format Document"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_terminal_run(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_terminal_run({"hwnd": 5555, "command": "npm test"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_launch_claude(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_launch_claude({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_close_window(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_close_window({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_new_terminal(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_new_terminal({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_toggle_terminal(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_toggle_terminal({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_toggle_sidebar(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_toggle_sidebar({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_split_editor(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_split_editor({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_goto_line(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_goto_line({"hwnd": 5555, "line": 42})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_find_text(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_find_text({"hwnd": 5555, "text": "TODO"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_save(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_save({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_save_all(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_save_all({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_close_tab(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_close_tab({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_next_tab(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_next_tab({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_prev_tab(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_prev_tab({"hwnd": 5555})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_quick_open(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok"})
        result = mcp.vscode_quick_open({"hwnd": 5555, "filename": "main.cpp"})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_ocr_read(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "text": "editor content"})
        result = mcp.vscode_ocr_read({"hwnd": 5555})
        assert result["text"] == "editor content"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_ocr_terminal(self, mock_run):
        mock_run.return_value = mock_dab_result({"status": "ok", "text": "$ npm test\nPASSED"})
        result = mcp.vscode_ocr_terminal({"hwnd": 5555})
        assert "PASSED" in result["text"]


# ═══════════════════════════════════════════════════════════════════════
#  INSTANCE MANAGEMENT TOOLS (with real DB)
# ═══════════════════════════════════════════════════════════════════════

class TestInstanceManagement:

    def test_list_instances_empty(self):
        result = mcp.tool_list_instances({})
        assert result["status"] == "ok"
        assert result["count"] == 0

    def test_get_instance_not_found(self):
        result = mcp.tool_get_instance({"instance_id": "nonexistent"})
        assert result["status"] == "error"

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_create_instance_success(self, mock_run, mock_sleep):
        """Test instance creation with mocked DAB calls."""
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "windows": [{"hwnd": 9999, "title": "TestProject - VS Code"}],
            "text": "Claude Code ready"
        })
        result = mcp.tool_create_instance({"project_path": "C:/Projects/TestProject"})
        assert result["status"] == "ok"
        assert "instance_id" in result
        assert result["hwnd"] == 9999

        # Verify instance is tracked in DB
        instances = mcp.tool_list_instances({})
        assert instances["count"] == 1

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_create_instance_with_instruction(self, mock_run, mock_sleep):
        """Instance creation with initial instruction queues a task."""
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "windows": [{"hwnd": 9999, "title": "Test - VS Code"}],
            "text": "Claude Code ready"
        })
        result = mcp.tool_create_instance({
            "project_path": "C:/Projects/Test",
            "initial_instruction": "Fix the build"
        })
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_create_instance_prefers_open_project_hwnd(self, mock_run, mock_sleep):
        """If open_project already identifies the new VS Code hwnd, do not rescan by title."""
        mock_run.side_effect = [
            mock_dab_result({"status": "ok", "hwnd": 3333, "title": "Repo - Visual Studio Code"}),
            mock_dab_result({"status": "ok", "hwnd": 3333, "command": "claude"}),
            mock_dab_result({"status": "ok", "text": "Claude Code ready"}),
        ]

        result = mcp.tool_create_instance({"project_path": "C:/Projects/Repo"})

        assert result["status"] == "ok"
        assert result["hwnd"] == 3333
        assert all("find_vscode" not in call.args[0][2] for call in mock_run.call_args_list)

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_create_instance_with_custom_launch_command(self, mock_run, mock_sleep):
        """Custom launch commands use the generic launcher and support custom display names."""
        mock_run.side_effect = [
            mock_dab_result({"status": "ok"}),
            mock_dab_result({"status": "ok", "matches": [{"hwnd": 9999, "title": "Repo - VS Code"}]}),
            mock_dab_result({"status": "ok", "hwnd": 9999, "command": "codex"}),
            mock_dab_result({"status": "ok", "text": "Codex ready"}),
        ]

        result = mcp.tool_create_instance({
            "project_path": "C:/Projects/Repo",
            "project_name": "Fenrus",
            "launch_command": "codex",
        })

        assert result["status"] == "ok"
        assert result["project_name"] == "Fenrus"
        assert result["launch_command"] == "codex"
        assert any("launch_agent" in call.args[0][2] for call in mock_run.call_args_list)

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_create_instance_vscode_fails(self, mock_run, mock_sleep):
        """Instance creation fails gracefully when VS Code doesn't open."""
        mock_run.return_value = mock_dab_result({"status": "error", "msg": "VS Code not found"})
        result = mcp.tool_create_instance({"project_path": "C:/Bad/Path"})
        assert result["status"] == "error"

    def test_stop_instance_not_found(self):
        result = mcp.tool_stop_instance({"instance_id": "nonexistent"})
        assert result["status"] == "error"

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_stop_instance(self, mock_run, mock_sleep):
        """Create then stop an instance."""
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "windows": [{"hwnd": 8888, "title": "Proj - VS Code"}]
        })
        create_result = mcp.tool_create_instance({"project_path": "C:/Projects/Proj"})
        instance_id = create_result["instance_id"]

        result = mcp.tool_stop_instance({"instance_id": instance_id})
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_send_to_instance_rejects_mismatched_window(self, mock_run, mock_sleep):
        mock_run.side_effect = [
            mock_dab_result({"status": "ok", "hwnd": 7777, "title": "Repo - VS Code"}),
            mock_dab_result({"status": "ok", "hwnd": 7777, "command": "claude"}),
            mock_dab_result({"status": "ok", "text": "Claude Code ready"}),
            mock_dab_result({"status": "ok", "windows": [{"hwnd": 7777, "title": "OtherProject - VS Code"}]}),
        ]

        create_result = mcp.tool_create_instance({"project_path": "C:/Projects/Repo"})
        result = mcp.tool_send_to_instance({
            "instance_id": create_result["instance_id"],
            "instruction": "Investigate the failing test",
        })

        assert result["status"] == "error"
        assert "expected project context" in result["msg"]

    def test_send_to_instance_not_found(self):
        result = mcp.tool_send_to_instance({
            "instance_id": "nonexistent", "instruction": "do something"
        })
        assert result["status"] == "error"

    def test_read_instance_output_not_found(self):
        result = mcp.tool_read_instance_output({"instance_id": "nonexistent"})
        assert result["status"] == "error"

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_read_instance_output_wraps_untrusted(self, mock_run, mock_sleep):
        """Instance output should be wrapped as untrusted content."""
        # Create instance first
        mock_run.return_value = mock_dab_result({
            "status": "ok",
            "windows": [{"hwnd": 7777, "title": "Proj - VS Code"}]
        })
        create_result = mcp.tool_create_instance({"project_path": "C:/Projects/Proj"})
        instance_id = create_result["instance_id"]

        # Read output
        mock_run.return_value = mock_dab_result({
            "status": "ok", "text": "Building project..."
        })
        result = mcp.tool_read_instance_output({"instance_id": instance_id})
        assert result["status"] == "ok"
        assert "untrusted" in result["terminal_text"].lower() or "Building" in result["raw_text"]

    @patch("wizard_mcp_server.time.sleep")
    @patch("wizard_mcp_server.subprocess.run")
    def test_read_instance_output_can_fallback_to_ocr_when_window_lookup_is_weak(self, mock_run, mock_sleep):
        mock_run.side_effect = [
            mock_dab_result({"status": "ok", "hwnd": 6666, "title": "Repo - VS Code"}),
            mock_dab_result({"status": "ok", "hwnd": 6666, "command": "claude"}),
            mock_dab_result({"status": "ok", "text": "Claude Code ready"}),
            mock_dab_result({"status": "ok"}),
            mock_dab_result({"status": "ok"}),
            mock_dab_result({"status": "ok", "text": "ECHO: reminder received"}),
        ]

        create_result = mcp.tool_create_instance({"project_path": "C:/Projects/Repo"})
        result = mcp.tool_read_instance_output({"instance_id": create_result["instance_id"]})

        assert result["status"] == "ok"
        assert "ECHO:" in result["raw_text"]


# ═══════════════════════════════════════════════════════════════════════
#  MAGICHAT COMMUNICATION TOOLS (with real DB)
# ═══════════════════════════════════════════════════════════════════════

class TestMagicHatTools:

    def test_check_messages_empty(self):
        result = mcp.tool_check_magichat_messages({})
        assert result["status"] == "ok"
        assert result["count"] == 0

    def test_send_update(self):
        result = mcp.tool_send_magichat_update({"message": "Build passed!"})
        assert result["status"] == "ok"
        assert "msg_id" in result

    def test_send_update_with_instance(self):
        result = mcp.tool_send_magichat_update({
            "message": "Instance done", "instance_id": "inst-123"
        })
        assert result["status"] == "ok"

    def test_mark_messages_read(self):
        # Queue a message, then mark it read
        mid = db.queue_magichat_message("incoming", "Hello from phone", sender="user")
        unread = db.get_unread_messages("incoming")
        assert len(unread) == 1

        result = mcp.tool_mark_messages_read({"message_ids": [mid]})
        assert result["status"] == "ok"

        unread = db.get_unread_messages("incoming")
        assert len(unread) == 0

    def test_roundtrip_incoming_outgoing(self):
        """Send from phone, check, reply, verify outgoing."""
        # Simulate incoming message
        db.queue_magichat_message("incoming", "How is the build?", sender="user")

        # Check messages
        result = mcp.tool_check_magichat_messages({})
        assert result["count"] == 1
        assert result["messages"][0]["content"] == "How is the build?"

        # Reply
        mcp.tool_send_magichat_update({"message": "Build is green!"})

        # Verify outgoing
        outgoing = db.get_unread_messages("outgoing")
        assert len(outgoing) == 1
        assert outgoing[0]["content"] == "Build is green!"


# ═══════════════════════════════════════════════════════════════════════
#  DAB SUBPROCESS ERROR HANDLING
# ═══════════════════════════════════════════════════════════════════════

class TestDabSubprocessErrors:

    @patch("wizard_mcp_server.subprocess.run")
    def test_timeout_returns_error(self, mock_run):
        import subprocess
        mock_run.side_effect = subprocess.TimeoutExpired("dab", 30)
        result = mcp.run_dab("some_command")
        assert result["status"] == "error"
        assert "timed out" in result["msg"]

    @patch("wizard_mcp_server.subprocess.run")
    def test_exception_returns_error(self, mock_run):
        mock_run.side_effect = OSError("No such file")
        result = mcp.run_dab("some_command")
        assert result["status"] == "error"
        assert "No such file" in result["msg"]

    @patch("wizard_mcp_server.subprocess.run")
    def test_stderr_returns_error(self, mock_run):
        mock_run.return_value = mock_dab_error("Python error occurred")
        result = mcp.run_dab("some_command")
        assert result["status"] == "error"
        assert "Python error" in result["msg"]

    @patch("wizard_mcp_server.subprocess.run")
    def test_non_json_stdout_returns_raw(self, mock_run):
        mock = MagicMock()
        mock.stdout = b"Some non-JSON output"
        mock.stderr = b""
        mock_run.return_value = mock
        result = mcp.run_dab("some_command")
        assert result["status"] == "ok"
        assert result["raw_output"] == "Some non-JSON output"

    @patch("wizard_mcp_server.subprocess.run")
    def test_empty_output(self, mock_run):
        mock = MagicMock()
        mock.stdout = b""
        mock.stderr = b""
        mock_run.return_value = mock
        result = mcp.run_dab("some_command")
        assert result["status"] == "ok"

    @patch("wizard_mcp_server.subprocess.run")
    def test_vscode_timeout(self, mock_run):
        import subprocess
        mock_run.side_effect = subprocess.TimeoutExpired("dab_vscode", 30)
        result = mcp.run_dab_vscode("some_command")
        assert result["status"] == "error"
        assert "timed out" in result["msg"]


# ═══════════════════════════════════════════════════════════════════════
#  STATE INFERENCE (expanded)
# ═══════════════════════════════════════════════════════════════════════

class TestStateInference:

    def test_idle_with_prompt(self):
        assert mcp._infer_state("Output\n>") == "idle"
        assert mcp._infer_state("Done.\n> ") == "idle"

    def test_working(self):
        assert mcp._infer_state("Analyzing code...\nReading files") == "working"

    def test_waiting_input(self):
        assert mcp._infer_state("Allow this?\nyes/no") == "waiting_input"
        assert mcp._infer_state("Do you want to continue?") == "waiting_input"

    def test_error(self):
        assert mcp._infer_state("Error: build failed") == "error"
        assert mcp._infer_state("Traceback (most recent call last)") == "error"

    def test_empty_unknown(self):
        assert mcp._infer_state("") == "unknown"
        assert mcp._infer_state(None) == "unknown"

    def test_permission_prompt(self):
        assert mcp._infer_state("File edit\nApprove or deny") == "waiting_input"


# ═══════════════════════════════════════════════════════════════════════
#  TOOL REGISTRATION INTEGRITY
# ═══════════════════════════════════════════════════════════════════════

class TestToolRegistration:

    def test_all_tools_callable(self):
        """Every registered tool has a callable handler."""
        for t in mcp.TOOLS:
            assert callable(t["handler"]), f"{t['name']} handler not callable"

    def test_tool_count_minimum(self):
        """At least 80 tools should be registered (DAB+VSCode+instance+cognitive)."""
        assert len(mcp.TOOLS) >= 80, f"Only {len(mcp.TOOLS)} tools registered"

    def test_no_duplicate_names(self):
        names = [t["name"] for t in mcp.TOOLS]
        assert len(names) == len(set(names)), "Duplicate tool names found"

    def test_all_schemas_valid(self):
        """Every tool schema has 'type': 'object'."""
        for t in mcp.TOOLS:
            schema = t["inputSchema"]
            assert schema["type"] == "object", f"{t['name']} schema missing type:object"

    def test_required_fields_in_properties(self):
        """Required fields should exist in properties."""
        for t in mcp.TOOLS:
            schema = t["inputSchema"]
            required = schema.get("required", [])
            properties = schema.get("properties", {})
            for req in required:
                assert req in properties, \
                    f"{t['name']}: required field '{req}' not in properties"
