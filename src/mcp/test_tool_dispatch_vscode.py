from tool_dispatch_test_support import *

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
