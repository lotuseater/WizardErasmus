"""Unit tests for edit_progress_hook — the non-progress blocker."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path


HOOK = Path(__file__).resolve().parent / "edit_progress_hook.py"


def _run_hook(event: dict, env_overrides: dict | None = None) -> dict:
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    r = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
    )
    parsed = None
    stdout = r.stdout.strip()
    if stdout:
        try:
            parsed = json.loads(stdout)
        except Exception:
            parsed = None
    return {"stdout": r.stdout, "stderr": r.stderr, "parsed": parsed, "rc": r.returncode}


class EditProgressTests(unittest.TestCase):

    def setUp(self):
        # Pin the cache DB to an isolated tempfile so repeated test runs don't
        # accumulate state in the user's real cache.
        self.td = Path(tempfile.mkdtemp(prefix="edit_progress_"))
        self.cache_dir = self.td / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.session = f"test-session-{uuid.uuid4().hex[:8]}"
        self.file = self.td / "target.py"
        self.file.write_text("print('hi')\n")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.td, ignore_errors=True)

    def _env(self):
        return {
            "WIZARD_TOOL_CACHE_DIR": str(self.cache_dir),
            "CLAUDE_SESSION_ID": self.session,
        }

    def _edit_event(self, old_lines: int, new_lines: int):
        old = "\n".join(f"old{i}" for i in range(old_lines)) if old_lines else ""
        new = "\n".join(f"new{i}" for i in range(new_lines)) if new_lines else ""
        return {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(self.file),
                "old_string": old,
                "new_string": new,
            },
        }

    def test_first_edit_allows(self):
        result = _run_hook(self._edit_event(2, 2), self._env())
        self.assertEqual(result["stdout"].strip(), "", result)

    def test_third_small_edit_blocks_with_ask(self):
        env = self._env()
        for _ in range(2):
            r = _run_hook(self._edit_event(1, 2), env)
            self.assertEqual(r["stdout"].strip(), "", r)
        r = _run_hook(self._edit_event(1, 2), env)
        self.assertIsNotNone(r["parsed"], r)
        hso = r["parsed"].get("hookSpecificOutput", {})
        self.assertEqual(hso.get("permissionDecision"), "ask")
        reason = hso.get("permissionDecisionReason", "")
        self.assertIn("Non-progress", reason)
        self.assertIn("detect_impasse", reason)

    def test_large_diff_resets_counter(self):
        env = self._env()
        # Two small edits
        for _ in range(2):
            _run_hook(self._edit_event(1, 2), env)
        # A large diff (>= SMALL_DIFF_LIMIT default 5) resets the chain.
        _run_hook(self._edit_event(1, 20), env)
        # Next small edit should NOT trip the blocker because chain was reset.
        r = _run_hook(self._edit_event(1, 2), env)
        self.assertEqual(r["stdout"].strip(), "", r)

    def test_different_file_does_not_trip(self):
        env = self._env()
        other = self.td / "other.py"
        other.write_text("x=1\n")
        # Two small edits to target.py
        for _ in range(2):
            _run_hook(self._edit_event(1, 2), env)
        # Small edit to DIFFERENT file — should allow regardless.
        r = _run_hook({
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(other),
                "old_string": "x=1",
                "new_string": "x=2",
            },
        }, env)
        self.assertEqual(r["stdout"].strip(), "", r)


if __name__ == "__main__":
    unittest.main()
