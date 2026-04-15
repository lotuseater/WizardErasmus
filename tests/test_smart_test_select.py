"""Tests for src/mcp/smart_test_select.py.

Covers: test map loading, changed-file→test selection,
confidence scoring, unmapped file handling, self-referencing test files.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "mcp"))

import smart_test_select as sts  # noqa: E402


class LoadTestMapTests(unittest.TestCase):
    def test_loads_valid_map(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as f:
            json.dump({"mappings": {"a.py": ["test_a.py"]}}, f)
            f.flush()
            m = sts._load_test_map(f.name)
        os.unlink(f.name)
        self.assertEqual(m, {"a.py": ["test_a.py"]})

    def test_loads_flat_map(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as f:
            json.dump({"a.py": ["test_a.py"]}, f)
            f.flush()
            m = sts._load_test_map(f.name)
        os.unlink(f.name)
        self.assertEqual(m, {"a.py": ["test_a.py"]})

    def test_missing_file_returns_empty(self):
        m = sts._load_test_map("/nonexistent/path.json")
        self.assertEqual(m, {})

    def test_real_test_map_loads(self):
        real = ROOT / "data" / "test_map.json"
        if real.exists():
            m = sts._load_test_map(str(real))
            self.assertIsInstance(m, dict)
            self.assertGreater(len(m), 0)


class SelectTestsTests(unittest.TestCase):
    def setUp(self):
        self.map_file = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        )
        json.dump({
            "mappings": {
                "src/core/engine.cpp": ["tests/unit/engine_test.cpp"],
                "src/mcp/wizard_db.py": ["src/mcp/test_wizard_db.py"],
                "src/mcp/tool_cache.py": ["src/mcp/test_tool_cache.py"],
            }
        }, self.map_file)
        self.map_file.flush()
        self.map_file.close()

    def tearDown(self):
        try:
            os.unlink(self.map_file.name)
        except OSError:
            pass

    def test_mapped_file_selects_test(self):
        result = sts.select_tests(
            project_path=".",
            changed_files=["src/core/engine.cpp"],
            map_path=self.map_file.name,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["test_count"], 1)
        self.assertEqual(result["tests"][0]["test_file"],
                         "tests/unit/engine_test.cpp")

    def test_multiple_files_multiple_tests(self):
        result = sts.select_tests(
            project_path=".",
            changed_files=["src/core/engine.cpp", "src/mcp/wizard_db.py"],
            map_path=self.map_file.name,
        )
        self.assertEqual(result["test_count"], 2)
        self.assertEqual(result["confidence"], 1.0)

    def test_unmapped_file_lowers_confidence(self):
        result = sts.select_tests(
            project_path=".",
            changed_files=["src/core/engine.cpp", "README.md"],
            map_path=self.map_file.name,
        )
        self.assertIn("README.md", result["unmapped_files"])
        self.assertLess(result["confidence"], 1.0)

    def test_all_unmapped_zero_confidence(self):
        result = sts.select_tests(
            project_path=".",
            changed_files=["unknown.txt"],
            map_path=self.map_file.name,
        )
        self.assertEqual(result["confidence"], 0.0)

    def test_no_changes_returns_no_changes(self):
        result = sts.select_tests(
            project_path=".",
            changed_files=[],
            map_path=self.map_file.name,
        )
        self.assertEqual(result["status"], "no_changes")
        self.assertEqual(result["confidence"], 1.0)

    def test_changed_test_file_includes_itself(self):
        result = sts.select_tests(
            project_path=".",
            changed_files=["tests/unit/some_test.cpp"],
            map_path=self.map_file.name,
        )
        tests = [t["test_file"] for t in result["tests"]]
        self.assertIn("tests/unit/some_test.cpp", tests)

    def test_backslash_normalization(self):
        result = sts.select_tests(
            project_path=".",
            changed_files=["src\\core\\engine.cpp"],
            map_path=self.map_file.name,
        )
        self.assertEqual(result["test_count"], 1)

    def test_triggered_by_tracks_source(self):
        result = sts.select_tests(
            project_path=".",
            changed_files=["src/mcp/wizard_db.py"],
            map_path=self.map_file.name,
        )
        entry = result["tests"][0]
        self.assertIn("src/mcp/wizard_db.py", entry["triggered_by"])


class NormalizePathTests(unittest.TestCase):
    def test_backslash_to_forward(self):
        self.assertEqual(sts._normalize_path("src\\mcp\\a.py"), "src/mcp/a.py")

    def test_strips_leading_slash(self):
        self.assertEqual(sts._normalize_path("/src/a.py"), "src/a.py")

    def test_no_change_needed(self):
        self.assertEqual(sts._normalize_path("src/a.py"), "src/a.py")


if __name__ == "__main__":
    unittest.main()
