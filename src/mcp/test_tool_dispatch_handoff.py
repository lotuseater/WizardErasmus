from tool_dispatch_test_support import *

class TestTerminalSessionHandoff:
    """Test shared session handoff MCP wrappers."""

    def test_tools_registered(self):
        names = {tool["name"] for tool in mcp.TOOLS}
        assert "terminal_session_discover" in names
        assert "terminal_session_handoff" in names
        assert "terminal_session_monitor" in names
        assert "terminal_session_close_original" in names
        assert "terminal_session_inventory" in names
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
    def test_inventory_invokes_shared_script(self, mock_run):
        mock_run.return_value = mock_text_json_result({"status": "ok", "windows": []})

        result = mcp.terminal_session_inventory({"include_text": True})

        assert result["status"] == "ok"
        command = mock_run.call_args.args[0]
        assert command[2:] == ["inventory", "--include-text", "--json"]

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
