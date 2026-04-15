"""Tests for src/mcp/manage_promotions.py.

Covers: list, promote, retire, stats commands,
duplicate detection, candidate/shadow loading, and the dispatcher.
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

import manage_promotions as mp  # noqa: E402


class LoadPromotionsTests(unittest.TestCase):
    def test_missing_file_returns_empty(self):
        data = mp._load_promotions(Path("/nonexistent/promotions.json"))
        self.assertEqual(data["promotions"], [])
        self.assertEqual(data["version"], 1)

    def test_loads_valid_file(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as f:
            json.dump({"version": 1, "promotions": [{"name": "x"}]}, f)
            f.flush()
            data = mp._load_promotions(Path(f.name))
        os.unlink(f.name)
        self.assertEqual(len(data["promotions"]), 1)


class CmdListTests(unittest.TestCase):
    def test_empty_list(self):
        result = mp.cmd_list({"promotions": []})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["total"], 0)

    def test_groups_by_status(self):
        data = {"promotions": [
            {"name": "a", "status": "promoted"},
            {"name": "b", "status": "retired"},
            {"name": "c", "status": "promoted"},
        ]}
        result = mp.cmd_list(data)
        self.assertEqual(result["by_status"]["promoted"], 2)
        self.assertEqual(result["by_status"]["retired"], 1)


class CmdPromoteTests(unittest.TestCase):
    def test_promote_new(self):
        data = {"promotions": []}
        result = mp.cmd_promote(data, "read-edit-bash", ["Read", "Edit", "Bash"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["entry"]["name"], "read-edit-bash")
        self.assertEqual(result["entry"]["status"], "promoted")
        self.assertEqual(len(data["promotions"]), 1)

    def test_duplicate_rejected(self):
        data = {"promotions": [{"name": "x", "status": "promoted"}]}
        result = mp.cmd_promote(data, "x", ["A"])
        self.assertEqual(result["status"], "error")
        self.assertIn("already exists", result["message"])

    def test_entry_fields(self):
        data = {"promotions": []}
        result = mp.cmd_promote(data, "test", ["A", "B"], source="auto")
        entry = result["entry"]
        self.assertEqual(entry["pattern"], ["A", "B"])
        self.assertEqual(entry["source"], "auto")
        self.assertIsNotNone(entry["promoted_at"])
        self.assertIsNone(entry["retired_at"])
        self.assertEqual(entry["usage_count"], 0)


class CmdRetireTests(unittest.TestCase):
    def test_retire_existing(self):
        data = {"promotions": [
            {"name": "x", "status": "promoted", "pattern": ["A"]},
        ]}
        result = mp.cmd_retire(data, "x", reason="obsolete")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["entry"]["status"], "retired")
        self.assertIn("retire_reason", result["entry"])
        self.assertIsNotNone(result["entry"]["retired_at"])

    def test_retire_already_retired(self):
        data = {"promotions": [{"name": "x", "status": "retired"}]}
        result = mp.cmd_retire(data, "x")
        self.assertEqual(result["status"], "error")
        self.assertIn("already retired", result["message"])

    def test_retire_not_found(self):
        data = {"promotions": []}
        result = mp.cmd_retire(data, "nope")
        self.assertEqual(result["status"], "error")
        self.assertIn("not found", result["message"])


class CmdStatsTests(unittest.TestCase):
    def test_stats_empty(self):
        tmp_cand = tempfile.mkdtemp()
        tmp_shadow = tempfile.mkdtemp()
        result = mp.cmd_stats(
            {"promotions": []},
            candidates_dir=Path(tmp_cand),
            shadow_dir=Path(tmp_shadow),
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["promotions_total"], 0)
        self.assertEqual(result["candidate_files"], 0)

    def test_stats_counts(self):
        tmp_cand = tempfile.mkdtemp()
        tmp_shadow = tempfile.mkdtemp()
        cand_file = Path(tmp_cand) / "candidates_2026-04-15.json"
        cand_file.write_text(json.dumps({
            "candidate_count": 5, "candidates": []
        }))
        shadow_file = Path(tmp_shadow) / "result_001.json"
        shadow_file.write_text(json.dumps({"result": "ok"}))

        data = {"promotions": [
            {"name": "a", "status": "promoted"},
            {"name": "b", "status": "retired"},
        ]}
        result = mp.cmd_stats(
            data,
            candidates_dir=Path(tmp_cand),
            shadow_dir=Path(tmp_shadow),
        )
        self.assertEqual(result["promotions_total"], 2)
        self.assertEqual(result["promotions_active"], 1)
        self.assertEqual(result["promotions_retired"], 1)
        self.assertEqual(result["candidate_files"], 1)
        self.assertEqual(result["total_candidates"], 5)
        self.assertEqual(result["shadow_result_files"], 1)


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        )
        json.dump({"version": 1, "promotions": []}, self.tmp)
        self.tmp.flush()
        self.tmp.close()

    def tearDown(self):
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def test_list_command(self):
        result = mp.manage_promotions({
            "command": "list",
            "promotions_path": self.tmp.name,
        })
        self.assertEqual(result["command"], "list")

    def test_promote_command(self):
        result = mp.manage_promotions({
            "command": "promote",
            "name": "test-pattern",
            "pattern": ["A", "B"],
            "promotions_path": self.tmp.name,
        })
        self.assertEqual(result["status"], "ok")
        with open(self.tmp.name) as f:
            saved = json.load(f)
        self.assertEqual(len(saved["promotions"]), 1)

    def test_retire_command(self):
        mp.manage_promotions({
            "command": "promote",
            "name": "to-retire",
            "pattern": ["X"],
            "promotions_path": self.tmp.name,
        })
        result = mp.manage_promotions({
            "command": "retire",
            "name": "to-retire",
            "reason": "done",
            "promotions_path": self.tmp.name,
        })
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["entry"]["status"], "retired")

    def test_stats_command(self):
        result = mp.manage_promotions({
            "command": "stats",
            "promotions_path": self.tmp.name,
        })
        self.assertEqual(result["command"], "stats")

    def test_unknown_command(self):
        result = mp.manage_promotions({
            "command": "bogus",
            "promotions_path": self.tmp.name,
        })
        self.assertEqual(result["status"], "error")

    def test_promote_missing_name(self):
        result = mp.manage_promotions({
            "command": "promote",
            "pattern": ["A"],
            "promotions_path": self.tmp.name,
        })
        self.assertEqual(result["status"], "error")

    def test_retire_missing_name(self):
        result = mp.manage_promotions({
            "command": "retire",
            "promotions_path": self.tmp.name,
        })
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
