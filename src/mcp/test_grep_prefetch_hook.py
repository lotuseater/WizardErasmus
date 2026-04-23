"""Unit tests for grep_prefetch_hook."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parent / "grep_prefetch_hook.py"
MCP_DIR = HOOK.parent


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
    if r.stdout.strip():
        try:
            parsed = json.loads(r.stdout)
        except Exception:
            parsed = None
    return {"stdout": r.stdout, "stderr": r.stderr, "parsed": parsed}


class GrepPrefetchTests(unittest.TestCase):

    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="grep_prefetch_")
        self.cache_dir = Path(self.td) / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.env = {"WIZARD_TOOL_CACHE_DIR": str(self.cache_dir)}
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

    def test_prefetch_reuses_fresh_cached_snippet(self):
        event = {
            "tool_name": "Grep",
            "tool_input": {
                "pattern": "marker_token",
                "output_mode": "files_with_matches",
                "path": self.td,
            },
            "tool_response": {"stdout": f"{self.f1}\n{self.f2}"},
        }

        first = _run_hook(event, self.env)
        second = _run_hook(event, self.env)

        self.assertIsNotNone(first["parsed"], first)
        self.assertIsNotNone(second["parsed"], second)
        self.assertIn("reused cached unchanged snippets", second["parsed"]["additionalContext"])

        sys.path.insert(0, str(MCP_DIR))
        old_cache_dir = os.environ.get("WIZARD_TOOL_CACHE_DIR")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = str(self.cache_dir)
        try:
            import importlib
            if "tool_cache" in sys.modules:
                tc = importlib.reload(sys.modules["tool_cache"])
            else:
                import tool_cache as tc  # type: ignore
            key = tc.canonical_key(
                "wizard__grep_prefetch_snippet",
                {
                    "file_path": str(self.f1),
                    "pattern": "marker_token",
                    "max_lines": 200,
                    "max_bytes": 200000,
                },
            )
            row = tc._conn().execute(
                "SELECT hit_count FROM tool_cache WHERE key = ?",
                (key,),
            ).fetchone()
        finally:
            if old_cache_dir is None:
                os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
            else:
                os.environ["WIZARD_TOOL_CACHE_DIR"] = old_cache_dir

        self.assertIsNotNone(row)
        self.assertGreaterEqual(row[0], 1)

    def test_prefetch_refreshes_after_file_change(self):
        event = {
            "tool_name": "Grep",
            "tool_input": {
                "pattern": "marker_token",
                "output_mode": "files_with_matches",
                "path": self.td,
            },
            "tool_response": {"stdout": f"{self.f1}"},
        }

        first = _run_hook(event, self.env)
        self.assertIn("marker_token here", first["parsed"]["additionalContext"])

        time.sleep(1.1)
        self.f1.write_text("def hello():\n    return 42\n\n# marker_token changed_now\n")

        second = _run_hook(event, self.env)
        ctx = second["parsed"]["additionalContext"]
        self.assertIn("changed_now", ctx)
        self.assertNotIn("marker_token here", ctx)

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
