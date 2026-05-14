from tool_dispatch_test_support import *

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


class TestDabSemanticControlMap:

    @patch("wizard_mcp_server.run_dab")
    def test_element_map_uses_low_level_semantic_controls(self, mock_run):
        mock_run.return_value = {
            "status": "ok",
            "controls": [
                {
                    "kind": "checkbox",
                    "name": "Enable logs",
                    "text": "Enable logs",
                    "click_point": {"x": 40, "y": 50},
                    "outer_rect": {"left": 28, "top": 38, "right": 52, "bottom": 62},
                    "source_layers": ["visual", "ocr"],
                },
                {
                    "kind": "dropdown",
                    "name": "Mode",
                    "value": "Automatic",
                    "click_point": {"x": 160, "y": 90},
                    "outer_rect": {"left": 100, "top": 75, "right": 220, "bottom": 105},
                    "source_layers": ["visual"],
                },
            ],
            "timing_ms": {"algorithm": 9.5},
            "text_element_count": 2,
        }

        result = mcp.tool_dab_element_map({"hwnd": 100, "filter": "logs"})

        assert result["status"] == "ok"
        assert result["total_elements"] == 1
        assert result["elements"][0]["kind"] == "checkbox"
        assert "Enable logs" in result["compact_map"][0]
        mock_run.assert_called_once_with("element_map", "100", "all", "120")

    @patch("wizard_mcp_server.safe_dab")
    @patch("wizard_mcp_server.run_dab")
    def test_smart_click_uses_inferred_non_text_control_label(self, mock_run, mock_safe_dab):
        mock_run.return_value = {
            "status": "ok",
            "controls": [
                {
                    "kind": "checkbox",
                    "name": "Enable logs",
                    "text": "Enable logs",
                    "click_point": {"x": 40, "y": 50},
                    "outer_rect": {"left": 28, "top": 38, "right": 52, "bottom": 62},
                    "source_layers": ["visual", "ocr"],
                }
            ],
        }
        mock_safe_dab.return_value = {"status": "ok"}

        result = mcp.tool_dab_smart_click({"hwnd": 100, "text": "Enable logs"})

        assert result["status"] == "ok"
        assert result["clicked"] == "Enable logs"
        assert result["kind"] == "checkbox"
        mock_safe_dab.assert_called_once_with(100, "click", 40, 50)

    @patch("wizard_mcp_server.safe_dab")
    @patch("wizard_mcp_server.run_dab")
    def test_select_dropdown_uses_semantic_dropdown_and_keyboard_value(self, mock_run, mock_safe_dab):
        mock_run.return_value = {
            "status": "ok",
            "controls": [
                {
                    "kind": "dropdown",
                    "name": "Mode",
                    "value": "Automatic",
                    "click_point": {"x": 160, "y": 90},
                    "outer_rect": {"left": 100, "top": 75, "right": 220, "bottom": 105},
                    "source_layers": ["visual", "ocr"],
                }
            ],
        }
        mock_safe_dab.return_value = {"status": "ok"}

        result = mcp.tool_dab_select_dropdown({"hwnd": 100, "label": "Mode", "value": "Manual"})

        assert result["status"] == "ok"
        assert result["dropdown"] == "Mode"
        assert result["selected"] == "Manual"
        assert mock_safe_dab.call_args_list[0].args == (100, "click", 160, 90)
        assert mock_safe_dab.call_args_list[1].args == (100, "send_keys", "{HOME}m{ENTER}")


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
