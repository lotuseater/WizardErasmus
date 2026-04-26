from tool_dispatch_test_support import *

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
