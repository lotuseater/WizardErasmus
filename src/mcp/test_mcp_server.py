#!/usr/bin/env python3
"""Tests for wizard_mcp_server.py - MCP protocol and tool dispatch."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wizard_mcp_server
import wizard_db


class TestStateInference(unittest.TestCase):
    """Test _infer_state OCR text analysis."""

    def test_idle_prompt(self):
        """Detect idle state from Claude Code > prompt."""
        self.assertEqual(wizard_mcp_server._infer_state("Some output\n>"), "idle")
        self.assertEqual(wizard_mcp_server._infer_state("Done.\n> "), "idle")

    def test_working(self):
        """Default state is working when text is present."""
        self.assertEqual(wizard_mcp_server._infer_state("Reading files...\nAnalyzing code"), "working")

    def test_waiting_input(self):
        """Detect permission/approval prompts."""
        self.assertEqual(wizard_mcp_server._infer_state("Allow this edit?\nyes/no"), "waiting_input")
        self.assertEqual(wizard_mcp_server._infer_state("Do you want to proceed?"), "waiting_input")

    def test_error(self):
        """Detect error state."""
        self.assertEqual(wizard_mcp_server._infer_state("Something\nError: connection failed"), "error")
        self.assertEqual(wizard_mcp_server._infer_state("Traceback (most recent call last)"), "error")

    def test_empty(self):
        """Empty text returns unknown."""
        self.assertEqual(wizard_mcp_server._infer_state(""), "unknown")
        self.assertEqual(wizard_mcp_server._infer_state(None), "unknown")


class TestToolRegistry(unittest.TestCase):
    """Test that all tools are properly registered."""

    def test_tools_registered(self):
        """At least 40 tools should be registered (DAB + VSCode + instance + magichat)."""
        self.assertGreaterEqual(len(wizard_mcp_server.TOOLS), 40)

    def test_tool_names_unique(self):
        """All tool names should be unique."""
        names = [t["name"] for t in wizard_mcp_server.TOOLS]
        self.assertEqual(len(names), len(set(names)))

    def test_all_tools_have_schema(self):
        """Every tool has name, description, inputSchema, and handler."""
        for t in wizard_mcp_server.TOOLS:
            self.assertIn("name", t)
            self.assertIn("description", t)
            self.assertIn("inputSchema", t)
            self.assertIn("handler", t)
            self.assertTrue(callable(t["handler"]))

    def test_dab_tools_present(self):
        """Key DAB tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "dab_find_window", "dab_click", "dab_screenshot", "dab_type_text",
            "dab_send_keys", "dab_ocr", "dab_tree", "dab_list_windows",
            "dab_clipboard_get", "dab_clipboard_set", "dab_scroll",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")

    def test_vscode_tools_present(self):
        """Key VS Code tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "vscode_find", "vscode_open_project", "vscode_command_palette",
            "vscode_terminal_run", "vscode_launch_claude", "vscode_ocr_terminal",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")

    def test_instance_tools_present(self):
        """Instance management tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "list_instances", "get_instance", "create_instance",
            "stop_instance", "send_to_instance", "read_instance_output",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")

    def test_magichat_tools_present(self):
        """MagicHat communication tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "check_magichat_messages", "send_magichat_update", "mark_messages_read",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")


class TestMCPProtocol(unittest.TestCase):
    """Test MCP JSON-RPC message handling."""

    def test_handle_tools_list(self):
        """tools/list returns all registered tools."""
        # Capture the response
        responses = []
        original_write = wizard_mcp_server.write_message
        wizard_mcp_server.write_message = lambda msg: responses.append(msg)
        try:
            wizard_mcp_server.handle_tools_list("req-1", {})
            self.assertEqual(len(responses), 1)
            result = responses[0]["result"]
            self.assertIn("tools", result)
            self.assertGreaterEqual(len(result["tools"]), 40)
            # Verify tool structure
            tool = result["tools"][0]
            self.assertIn("name", tool)
            self.assertIn("description", tool)
            self.assertIn("inputSchema", tool)
        finally:
            wizard_mcp_server.write_message = original_write

    def test_handle_initialize(self):
        """initialize returns server info and capabilities."""
        responses = []
        original_write = wizard_mcp_server.write_message
        wizard_mcp_server.write_message = lambda msg: responses.append(msg)
        try:
            wizard_mcp_server.handle_initialize("req-1", {})
            result = responses[0]["result"]
            self.assertEqual(result["serverInfo"]["name"], "wizard-erasmus")
            self.assertIn("tools", result["capabilities"])
        finally:
            wizard_mcp_server.write_message = original_write

    def test_handle_tools_call_unknown(self):
        """Calling unknown tool returns error."""
        responses = []
        original_write = wizard_mcp_server.write_message
        wizard_mcp_server.write_message = lambda msg: responses.append(msg)
        try:
            wizard_mcp_server.handle_tools_call("req-1", {"name": "nonexistent_tool", "arguments": {}})
            result = responses[0]["result"]
            self.assertTrue(result.get("isError", False))
        finally:
            wizard_mcp_server.write_message = original_write


class TestInstanceToolsWithDb(unittest.TestCase):
    """Test instance management tools against a real temp database."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = self.tmp.name
        self.tmp.close()
        wizard_db.init_db(self.db_path)
        # Patch the db() function to use our test database
        self._orig_db_path = wizard_db.DEFAULT_DB_PATH
        wizard_db.DEFAULT_DB_PATH = self.db_path
        # Force reimport of db module in mcp server
        wizard_mcp_server._db = wizard_db

    def tearDown(self):
        wizard_db.DEFAULT_DB_PATH = self._orig_db_path
        wizard_mcp_server._db = None
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def test_list_instances_empty(self):
        """list_instances returns empty list initially."""
        result = wizard_mcp_server.tool_list_instances({})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["instances"], [])

    def test_check_magichat_messages_empty(self):
        """check_magichat_messages returns empty when no messages."""
        result = wizard_mcp_server.tool_check_magichat_messages({})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["count"], 0)

    def test_send_magichat_update(self):
        """send_magichat_update queues a message."""
        result = wizard_mcp_server.tool_send_magichat_update(
            {"message": "Task completed!", "instance_id": "test-123"}
        )
        self.assertEqual(result["status"], "ok")
        self.assertIn("msg_id", result)
        # Verify it's in the outgoing queue
        msgs = wizard_db.get_unread_messages("outgoing", db_path=self.db_path)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["content"], "Task completed!")

    def test_get_instance_not_found(self):
        """get_instance returns error for missing instance."""
        result = wizard_mcp_server.tool_get_instance({"instance_id": "nope"})
        self.assertEqual(result["status"], "error")

    def test_mark_messages_read(self):
        """mark_messages_read works correctly."""
        mid = wizard_db.queue_magichat_message("incoming", "test", sender="user",
                                                db_path=self.db_path)
        result = wizard_mcp_server.tool_mark_messages_read({"message_ids": [mid]})
        self.assertEqual(result["status"], "ok")
        msgs = wizard_db.get_unread_messages("incoming", db_path=self.db_path)
        self.assertEqual(len(msgs), 0)


if __name__ == "__main__":
    unittest.main()
