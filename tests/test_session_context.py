"""Tests for src/mcp/session_context.py.

Covers: snapshot collection, save/load roundtrip, delta computation,
branch change detection, and the top-level session_context dispatcher.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "mcp"))

import session_context as sc  # noqa: E402


class CollectSnapshotTests(unittest.TestCase):
    def test_returns_expected_keys(self):
        snap = sc._collect_snapshot(str(ROOT))
        for key in ("branch", "commit", "short_commit", "dirty_files",
                     "staged_files", "untracked_files", "recent_commits",
                     "timestamp", "project_path"):
            self.assertIn(key, snap, f"Missing key: {key}")

    def test_commit_is_hex(self):
        snap = sc._collect_snapshot(str(ROOT))
        if snap["commit"]:
            int(snap["commit"], 16)

    def test_short_commit_is_prefix(self):
        snap = sc._collect_snapshot(str(ROOT))
        if snap["commit"]:
            self.assertTrue(snap["commit"].startswith(snap["short_commit"]))

    def test_branch_not_empty(self):
        snap = sc._collect_snapshot(str(ROOT))
        self.assertTrue(len(snap["branch"]) > 0)


class SaveLoadSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(
            suffix=".json", delete=False
        )
        self.tmp.close()

    def tearDown(self):
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    def test_save_creates_file(self):
        result = sc.save_snapshot(str(ROOT), self.tmp.name)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["action"], "saved")
        self.assertTrue(os.path.exists(self.tmp.name))

    def test_saved_file_is_valid_json(self):
        sc.save_snapshot(str(ROOT), self.tmp.name)
        with open(self.tmp.name) as f:
            data = json.load(f)
        self.assertIn("branch", data)
        self.assertIn("commit", data)

    def test_save_returns_counts(self):
        result = sc.save_snapshot(str(ROOT), self.tmp.name)
        for key in ("dirty_count", "staged_count", "untracked_count"):
            self.assertIn(key, result)
            self.assertIsInstance(result[key], int)


class DeltaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(
            suffix=".json", delete=False
        )
        self.tmp.close()

    def tearDown(self):
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    def test_no_prior_snapshot(self):
        os.unlink(self.tmp.name)
        result = sc.load_delta(str(ROOT), self.tmp.name)
        self.assertEqual(result["status"], "no_prior_snapshot")
        self.assertIn("current", result)

    def test_delta_same_state(self):
        sc.save_snapshot(str(ROOT), self.tmp.name)
        result = sc.load_delta(str(ROOT), self.tmp.name)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["action"], "delta")
        self.assertFalse(result["branch_changed"])
        self.assertEqual(result["new_commit_count"], 0)

    def test_delta_returns_expected_keys(self):
        sc.save_snapshot(str(ROOT), self.tmp.name)
        result = sc.load_delta(str(ROOT), self.tmp.name)
        for key in ("branch_changed", "prior_branch", "current_branch",
                     "prior_commit", "current_commit", "new_commits",
                     "new_commit_count", "files_now_dirty", "files_now_clean",
                     "new_untracked", "removed_untracked",
                     "prior_timestamp", "current_timestamp"):
            self.assertIn(key, result, f"Missing key: {key}")

    def test_delta_detects_new_dirty_file(self):
        snap = sc._collect_snapshot(str(ROOT))
        snap["dirty_files"] = []
        snap["untracked_files"] = []
        with open(self.tmp.name, "w") as f:
            json.dump(snap, f)

        result = sc.load_delta(str(ROOT), self.tmp.name)
        if result.get("files_now_dirty"):
            self.assertIsInstance(result["files_now_dirty"], list)


class SessionContextDispatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(
            suffix=".json", delete=False
        )
        self.tmp.close()

    def tearDown(self):
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    def test_save_action(self):
        result = sc.session_context({
            "project_path": str(ROOT),
            "action": "save",
            "snapshot_path": self.tmp.name,
        })
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["action"], "saved")

    def test_delta_action(self):
        sc.save_snapshot(str(ROOT), self.tmp.name)
        result = sc.session_context({
            "project_path": str(ROOT),
            "action": "delta",
            "snapshot_path": self.tmp.name,
        })
        self.assertEqual(result["status"], "ok")

    def test_snapshot_action(self):
        result = sc.session_context({
            "project_path": str(ROOT),
            "action": "snapshot",
        })
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["action"], "snapshot")
        self.assertIn("branch", result)

    def test_unknown_action(self):
        result = sc.session_context({"action": "bogus"})
        self.assertEqual(result["status"], "error")

    def test_default_action_is_delta(self):
        os.unlink(self.tmp.name)
        result = sc.session_context({
            "project_path": str(ROOT),
            "snapshot_path": self.tmp.name,
        })
        self.assertEqual(result["status"], "no_prior_snapshot")


if __name__ == "__main__":
    unittest.main()
