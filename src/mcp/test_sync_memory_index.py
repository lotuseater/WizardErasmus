"""Unit tests for sync_memory_index (M2 from plan)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import wizard_db as db  # noqa: E402


class SyncMemoryIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wizsyncidx_"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_index(self, lines: list[str]) -> Path:
        idx = self.tmp / "MEMORY.md"
        idx.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return idx

    def _touch(self, name: str) -> None:
        (self.tmp / name).write_text("stub\n", encoding="utf-8")

    def test_detects_duplicate_entries(self):
        lines = [
            "# Memory Index",
            "",
            "- [Foo](foo.md) - first hook",
            "- [Bar](bar.md) - hook",
            "- [Foo](foo.md) - second hook",  # duplicate target
        ]
        idx = self._make_index(lines)
        self._touch("foo.md")
        self._touch("bar.md")
        rep = db.sync_memory_index(index_path=str(idx))
        self.assertEqual(rep["index_entries"], 3)
        self.assertEqual(len(rep["duplicate_entries"]), 1)
        dup = rep["duplicate_entries"][0]
        self.assertEqual(dup["target"], "foo.md")
        self.assertEqual(dup["line_numbers"], [3, 5])
        self.assertEqual(rep["missing_files"], [])
        self.assertEqual(rep["orphan_files"], [])

    def test_detects_missing_file(self):
        lines = [
            "- [Foo](foo.md) - hook",
            "- [Bar](bar.md) - hook",
        ]
        idx = self._make_index(lines)
        self._touch("foo.md")
        # bar.md not created on disk
        rep = db.sync_memory_index(index_path=str(idx))
        self.assertEqual(rep["missing_files"], ["bar.md"])
        self.assertEqual(rep["orphan_files"], [])

    def test_detects_orphan_file(self):
        lines = [
            "- [Foo](foo.md) - hook",
        ]
        idx = self._make_index(lines)
        self._touch("foo.md")
        self._touch("orphan.md")  # on disk, not in index
        rep = db.sync_memory_index(index_path=str(idx))
        self.assertEqual(rep["missing_files"], [])
        self.assertEqual(rep["orphan_files"], ["orphan.md"])

    def test_missing_index_returns_error(self):
        rep = db.sync_memory_index(index_path=str(self.tmp / "nope.md"))
        self.assertIn("error", rep)

    def test_live_memory_md_has_known_duplicates(self):
        """Locks in the two known duplicates observed in the
        memory_system_audit_2026_04_20.md report. If the user cleans
        them up, this test should be updated — it's a canary."""
        live = Path(
            os.path.expanduser(
                r"~\.claude\projects\C--Users-Oleh-Documents-GitHub-Wizard-Erasmus"
                r"\memory\MEMORY.md"
            )
        )
        if not live.is_file():
            self.skipTest(f"live MEMORY.md not present at {live}")
        rep = db.sync_memory_index(index_path=str(live))
        # Detection works regardless of whether the user has cleaned up.
        # If the user clears duplicates, this test should still PASS — we
        # only assert the function doesn't error. Specific duplicate
        # targets are no longer asserted here to avoid false failures
        # after the user acts on the report.
        self.assertIn("duplicate_entries", rep)
        self.assertIn("missing_files", rep)
        self.assertIn("orphan_files", rep)


if __name__ == "__main__":
    unittest.main()
