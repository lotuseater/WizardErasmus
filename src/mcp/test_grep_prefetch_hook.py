"""Unit tests for grep_prefetch_hook."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parent / "grep_prefetch_hook.py"


def _run_hook(event: dict) -> dict:
    r = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=10,
    )
    parsed = None
    if r.stdout.strip():
        try:
            parsed = json.loads(r.stdout)
        except Exception:
            parsed = None
    return {"stdout": r.stdout, "stderr": r.stderr, "parsed": parsed}


class GrepPrefetchTests(unittest.TestCase):

    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="grep_prefetch_")
        self.f1 = Path(self.td) / "a.py"
        self.f1.write_text("def hello():\n    return 42\n\n# marker_token here\n")
        self.f2 = Path(self.td) / "b.py"
        self.f2.write_text("# top\n\ndef world():\n    marker_token()\n    return\n")

    def tearDown(self):
        for p in Path(self.td).iterdir():
            try:
                p.unlink()
            except Exception:
                pass
        try:
            Path(self.td).rmdir()
        except Exception:
            pass

    def test_non_grep_tool_is_ignored(self):
        result = _run_hook({"tool_name": "Read", "tool_input": {}})
        self.assertEqual(result["stdout"].strip(), "")

    def test_content_mode_does_not_prefetch(self):
        """When output_mode=content the model already sees the lines."""
        event = {
            "tool_name": "Grep",
            "tool_input": {
                "pattern": "marker_token",
                "output_mode": "content",
                "path": self.td,
            },
            "tool_response": {"stdout": "a.py:4:# marker_token here"},
        }
        result = _run_hook(event)
        self.assertEqual(result["stdout"].strip(), "")

    def test_prefetch_centers_on_match(self):
        event = {
            "tool_name": "Grep",
            "tool_input": {
                "pattern": "marker_token",
                "output_mode": "files_with_matches",
                "path": self.td,
            },
            "tool_response": {"stdout": f"{self.f1}\n{self.f2}"},
        }
        result = _run_hook(event)
        self.assertIsNotNone(result["parsed"], result)
        ctx = result["parsed"]["additionalContext"]
        self.assertIn("<grep-prefetch", ctx)
        self.assertIn("marker_token", ctx)
        self.assertIn("Auto-prefetched", ctx)

    def test_too_many_matches_skipped(self):
        """> 5 matches means the model should pick Read itself — no prefetch."""
        paths = [str(Path(self.td) / f"f{i}.py") for i in range(6)]
        for p in paths:
            Path(p).write_text("x\n")
        event = {
            "tool_name": "Grep",
            "tool_input": {
                "pattern": "x",
                "output_mode": "files_with_matches",
                "path": self.td,
            },
            "tool_response": {"stdout": "\n".join(paths)},
        }
        result = _run_hook(event)
        self.assertEqual(result["stdout"].strip(), "")

    def test_empty_output_silent(self):
        event = {
            "tool_name": "Grep",
            "tool_input": {
                "pattern": "nothing",
                "output_mode": "files_with_matches",
                "path": self.td,
            },
            "tool_response": {"stdout": ""},
        }
        result = _run_hook(event)
        self.assertEqual(result["stdout"].strip(), "")


if __name__ == "__main__":
    unittest.main()
