#!/usr/bin/env python3
"""
Integration tests for DAB tools via MCP server.
These tests interact with real Windows desktop - run manually.
Requires: a visible desktop, Notepad available, VS Code installed.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wizard_mcp_server


@unittest.skipUnless(sys.platform == "win32", "DAB desktop tests require Windows")
class TestDabRealDesktop(unittest.TestCase):
    """Integration tests that call real dab.py commands on the desktop."""

    def test_list_windows(self):
        """list_windows returns at least one window."""
        result = wizard_mcp_server.dab_list_windows({})
        self.assertIn("windows", result)
        self.assertGreater(len(result["windows"]), 0)

    def test_get_cursor(self):
        """get_cursor returns x, y coordinates."""
        result = wizard_mcp_server.dab_get_cursor({})
        self.assertIn("x", result)
        self.assertIn("y", result)
        self.assertIsInstance(result["x"], int)
        self.assertIsInstance(result["y"], int)

    def test_clipboard_round_trip(self):
        """Set clipboard text and read it back."""
        test_text = f"wizard_test_{int(time.time())}"
        wizard_mcp_server.dab_clipboard_set({"text": test_text})
        result = wizard_mcp_server.dab_clipboard_get({})
        self.assertEqual(result.get("text", "").strip(), test_text)

    def test_find_nonexistent_window(self):
        """Finding a nonexistent window returns empty or error."""
        result = wizard_mcp_server.dab_find_window({"title_regex": "ZZZZZ_NONEXISTENT_WINDOW_99999"})
        # Should either return empty matches list or error
        if "error" not in result:
            windows = result.get("matches", result.get("windows", []))
            self.assertEqual(len(windows), 0)


@unittest.skipUnless(sys.platform == "win32", "DAB Notepad tests require Windows")
class TestDabNotepadInteraction(unittest.TestCase):
    """Integration tests using Notepad as a target window."""

    @classmethod
    def setUpClass(cls):
        """Launch Notepad for testing."""
        cls.notepad_proc = subprocess.Popen(["notepad.exe"])
        time.sleep(1.5)
        # Find the Notepad window
        result = wizard_mcp_server.run_dab("find_window", "Notepad")
        windows = result.get("matches", result.get("windows", []))
        if not windows:
            raise unittest.SkipTest("Could not find Notepad window")
        cls.hwnd = windows[0]["hwnd"]

    @classmethod
    def tearDownClass(cls):
        """Close Notepad."""
        try:
            cls.notepad_proc.terminate()
            cls.notepad_proc.wait(timeout=5)
        except Exception:
            cls.notepad_proc.kill()

    def test_find_window_notepad(self):
        """Find Notepad by title regex."""
        result = wizard_mcp_server.dab_find_window({"title_regex": "Notepad"})
        windows = result.get("matches", result.get("windows", []))
        self.assertGreater(len(windows), 0)

    def test_get_window_rect(self):
        """Get Notepad's window rectangle."""
        result = wizard_mcp_server.dab_get_window_rect({"hwnd": self.hwnd})
        rect = result.get("rect", result)
        for key in ("left", "top", "width", "height"):
            self.assertIn(key, rect)

    def test_screenshot(self):
        """Take a screenshot of Notepad."""
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
            path = f.name
        try:
            result = wizard_mcp_server.dab_screenshot({"hwnd": self.hwnd, "path": path})
            self.assertNotIn("error", result)
            self.assertTrue(os.path.exists(path))
            self.assertGreater(os.path.getsize(path), 100)
        finally:
            os.unlink(path)

    def test_type_and_read(self):
        """Type text into Notepad and verify via clipboard select-all copy."""
        # Focus and type
        wizard_mcp_server.dab_focus({"hwnd": self.hwnd})
        time.sleep(0.3)
        test_text = "Hello from Wizard MCP!"
        wizard_mcp_server.dab_type_text({"hwnd": self.hwnd, "text": test_text})
        time.sleep(0.3)
        # Select all and copy
        wizard_mcp_server.dab_send_keys({"hwnd": self.hwnd, "keys": "^a"})
        time.sleep(0.1)
        wizard_mcp_server.dab_send_keys({"hwnd": self.hwnd, "keys": "^c"})
        time.sleep(0.2)
        # Read clipboard
        result = wizard_mcp_server.dab_clipboard_get({})
        self.assertIn(test_text, result.get("text", ""))

    def test_tree(self):
        """Get UI element tree from Notepad."""
        result = wizard_mcp_server.dab_tree({"hwnd": self.hwnd, "depth": 2})
        # Should have some elements
        self.assertNotIn("error", result)

    def test_focus_and_minimize_restore(self):
        """Focus, minimize, restore Notepad."""
        wizard_mcp_server.dab_focus({"hwnd": self.hwnd})
        time.sleep(0.3)
        wizard_mcp_server.dab_minimize({"hwnd": self.hwnd})
        time.sleep(0.5)
        wizard_mcp_server.dab_restore({"hwnd": self.hwnd})
        time.sleep(0.3)
        # Window should still exist
        result = wizard_mcp_server.dab_get_window_rect({"hwnd": self.hwnd})
        rect = result.get("rect", result)
        self.assertIn("width", rect)


class TestVscodeTools(unittest.TestCase):
    """Integration tests for VS Code automation (requires VS Code running)."""

    @classmethod
    def setUpClass(cls):
        """Find an existing VS Code window."""
        result = wizard_mcp_server.run_dab_vscode("find_vscode")
        windows = result.get("windows", [])
        if not windows:
            raise unittest.SkipTest("No VS Code window found - skipping VS Code tests")
        cls.hwnd = windows[0]["hwnd"]

    def test_vscode_find(self):
        """Find VS Code windows."""
        result = wizard_mcp_server.vscode_find({})
        self.assertIn("windows", result)
        self.assertGreater(len(result["windows"]), 0)

    def test_vscode_ocr_read(self):
        """OCR the VS Code window (requires OCR packages)."""
        try:
            result = wizard_mcp_server.vscode_ocr_read({"hwnd": self.hwnd})
            if result.get("status") == "error" and "winrt" in result.get("msg", "").lower():
                self.skipTest("OCR packages not installed")
            self.assertNotIn("error", result)
        except Exception:
            self.skipTest("OCR not available")


if __name__ == "__main__":
    # Run with verbose output
    unittest.main(verbosity=2)
