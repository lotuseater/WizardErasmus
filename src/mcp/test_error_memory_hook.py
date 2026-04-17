"""Unit tests for error_memory_hook — surprise-gated episodic writer."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parent / "error_memory_hook.py"


def _run(event: dict, env_overrides: dict | None = None) -> dict:
    env = os.environ.copy()
    env["WIZARD_HOOK"] = "1"
    if env_overrides:
        env.update(env_overrides)
    r = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=15,
        env=env,
    )
    return {"stdout": r.stdout, "stderr": r.stderr, "rc": r.returncode}


class ErrorMemoryHookTests(unittest.TestCase):
    """The hook self-executes wizard_db.save_memory; we sandbox the DB path
    with WIZARD_DB_PATH so each test gets a clean store."""

    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="error_memory_hook_"))
        self.db_path = self.td / "wizard_state.db"
        # wizard_db honors WIZARD_DB_PATH if set; otherwise falls back to the
        # project-default DB. We also pin the cache dir to keep the test
        # environment hermetic.
        self.env = {
            "WIZARD_DB": str(self.db_path),
            "CLAUDE_PROJECT_DIR": str(self.td),
            "CLAUDE_SESSION_ID": "test-session-abc",
        }

    def tearDown(self):
        import shutil
        shutil.rmtree(self.td, ignore_errors=True)

    def _count_episodic(self) -> int:
        import sqlite3
        if not self.db_path.exists():
            return 0
        c = sqlite3.connect(str(self.db_path))
        try:
            cur = c.execute(
                "SELECT COUNT(*) FROM structured_memory WHERE memory_type='episodic'"
            )
            return int(cur.fetchone()[0])
        except sqlite3.OperationalError:
            return 0
        finally:
            c.close()

    def test_success_output_is_skipped(self):
        event = {
            "tool_name": "mcp__wizard__smart_test",
            "tool_input": {},
            "tool_response": {"stdout": "All 42 tests passed."},
        }
        r = _run(event, self.env)
        self.assertEqual(r["rc"], 0)
        self.assertEqual(self._count_episodic(), 0)

    def test_novel_error_writes_episodic(self):
        event = {
            "tool_name": "mcp__wizard__smart_test",
            "tool_input": {},
            "tool_response": {
                "stdout": (
                    "FAILED tests/test_widget.py::test_frobnicate\n"
                    "E   AssertionError: expected frobnicator to emit \"xyzzy\" "
                    "but got None\n"
                    "assert None == 'xyzzy'\n"
                )
            },
        }
        r = _run(event, self.env)
        self.assertEqual(r["rc"], 0, r)
        self.assertEqual(self._count_episodic(), 1)

    def test_duplicate_error_is_skipped(self):
        """Second identical error should not write a second memory because the
        Jaccard overlap against the first write exceeds the surprise threshold."""
        event = {
            "tool_name": "mcp__wizard__smart_test",
            "tool_input": {},
            "tool_response": {
                "stdout": (
                    "E   AssertionError: "
                    "frobnicator_widget_quux returned rejected_status_kaboom "
                    "instead of accepted_token_mango\n"
                )
            },
        }
        _run(event, self.env)
        self.assertEqual(self._count_episodic(), 1)
        _run(event, self.env)
        self.assertEqual(self._count_episodic(), 1)

    def test_relations_and_signature_in_content(self):
        event = {
            "tool_name": "mcp__wizard__smart_build",
            "tool_input": {},
            "tool_response": {
                "stdout": (
                    "CMake Error at CMakeLists.txt:142 (target_link_libraries):\n"
                    "  Cannot specify link libraries for target "
                    "\"magichat_bridge_trove\" which is not built by this "
                    "project.\n"
                    "build failed\n"
                )
            },
        }
        r = _run(event, self.env)
        self.assertEqual(r["rc"], 0, r)
        import sqlite3
        c = sqlite3.connect(str(self.db_path))
        try:
            row = c.execute(
                "SELECT title, content, source FROM structured_memory "
                "WHERE memory_type='episodic' LIMIT 1"
            ).fetchone()
        finally:
            c.close()
        self.assertIsNotNone(row, "expected episodic row")
        title, content, source = row
        self.assertTrue(title.startswith("Error:"), title)
        self.assertIn("when:", content)
        self.assertIn("where:", content)
        self.assertIn("why:", content)
        self.assertIn("mcp__wizard__smart_build", content)
        self.assertEqual(source, "error_memory_hook")


if __name__ == "__main__":
    unittest.main()
