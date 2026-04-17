"""Unit tests for T3.3 — memory_audit corpus probe (Cognos P7 port).

Covers each issue bucket: empty/trivial, duplicate titles, disproven
without defeater, orphan memories, unvalidated-old, stale file refs.
Path-based checks use a fresh tempdir so we can reliably construct a
"this path exists" vs "this path was deleted" scenario.
"""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path


class MemoryAuditTests(unittest.TestCase):

    def setUp(self):
        src_mcp = Path(__file__).resolve().parent
        if str(src_mcp) not in sys.path:
            sys.path.insert(0, str(src_mcp))
        if "wizard_db" in sys.modules:
            self.db_mod = importlib.reload(sys.modules["wizard_db"])
        else:
            import wizard_db  # type: ignore
            self.db_mod = wizard_db

        self.tmp_db = tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite3")
        self.tmp_db.close()
        self.db_path = self.tmp_db.name
        self.db_mod.init_db(self.db_path)

        # Fixture tempdir for stale-path testing
        self.fixture_dir = Path(tempfile.mkdtemp(prefix="memory_audit_fix_"))
        self.existing_path = self.fixture_dir / "exists.txt"
        self.existing_path.write_text("hi", encoding="utf-8")
        self.missing_path = self.fixture_dir / "does_not_exist_deadbeef.txt"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.fixture_dir, ignore_errors=True)
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def _save(self, title: str, content: str, **kwargs) -> int:
        return self.db_mod.save_memory(
            memory_type=kwargs.get("memory_type", "episodic"),
            title=title,
            content=content,
            category=kwargs.get("category", "test"),
            keywords=kwargs.get("keywords", ""),
            confidence=kwargs.get("confidence", 0.8),
            project_scope=kwargs.get("project_scope", "test_project"),
            db_path=self.db_path,
        )

    def test_empty_or_trivial_detected(self):
        self._save("empty one", "x")  # 1 char → trivial
        self._save("proper one", "this is a proper-length memory for testing")
        report = self.db_mod.memory_audit(db_path=self.db_path)
        self.assertEqual(report["issues"]["empty_or_trivial"]["count"], 1)

    def test_duplicate_titles_detected(self):
        self._save("shared title", "content A is reasonably long to avoid trivial flag")
        self._save("shared title", "content B is also reasonably long to avoid trivial flag")
        self._save("unique title", "content C is also reasonably long to avoid trivial flag")
        report = self.db_mod.memory_audit(db_path=self.db_path)
        dup = report["issues"]["duplicate_titles"]
        self.assertEqual(dup["count"], 1)
        self.assertEqual(dup["samples"][0]["title"], "shared title")
        self.assertEqual(dup["samples"][0]["count"], 2)

    def test_orphan_memory_detected_when_no_edges(self):
        self._save("lonely", "a memory with no KG edges at all at all at all")
        report = self.db_mod.memory_audit(db_path=self.db_path)
        self.assertGreaterEqual(report["issues"]["orphan_memories"]["count"], 1)

    def test_disproven_without_defeater_detected(self):
        bad_id = self._save("bad belief", "this belief has been disproven in a test")
        with self.db_mod.get_db(self.db_path) as conn:
            conn.execute(
                "UPDATE structured_memory SET epistemic_status = 'disproven' WHERE id = ?",
                (bad_id,),
            )
        report = self.db_mod.memory_audit(db_path=self.db_path)
        ids = report["issues"]["disproven_without_defeater"]["samples"]
        self.assertIn(bad_id, ids)

    def test_unvalidated_old_detected(self):
        old_id = self._save("ancient", "a very old memory never validated at all at all")
        very_old_ms = int(time.time() * 1000) - 90 * 86400 * 1000
        with self.db_mod.get_db(self.db_path) as conn:
            conn.execute(
                "UPDATE structured_memory SET created_at = ?, last_validated = NULL WHERE id = ?",
                (very_old_ms, old_id),
            )
        report = self.db_mod.memory_audit(db_path=self.db_path)
        self.assertGreaterEqual(report["issues"]["unvalidated_old"]["count"], 1)
        self.assertIn(old_id, report["issues"]["unvalidated_old"]["samples"])

    def test_stale_file_reference_detected(self):
        # Cite a path that does NOT exist
        bad = self._save(
            "stale ref",
            f"this memory references {self.missing_path} which was deleted",
        )
        # Another citing a path that DOES exist — must not be flagged
        self._save(
            "good ref",
            f"this memory references {self.existing_path} which is real",
        )
        report = self.db_mod.memory_audit(db_path=self.db_path, check_paths=True)
        stale = report["issues"]["stale_file_references"]
        self.assertGreaterEqual(stale["count"], 1)
        flagged_ids = {s["id"] for s in stale["samples"]}
        self.assertIn(bad, flagged_ids)

    def test_check_paths_false_skips_stale_ref_scan(self):
        self._save("stale", f"references {self.missing_path}")
        report = self.db_mod.memory_audit(db_path=self.db_path, check_paths=False)
        self.assertFalse(report["issues"]["stale_file_references"]["checked"])
        self.assertEqual(report["issues"]["stale_file_references"]["count"], 0)

    def test_disproven_with_defeater_not_flagged(self):
        target = self._save("t", "target belief, disproven but explained properly")
        defeater = self._save("d", "the defeater memory explaining why t is wrong")
        with self.db_mod.get_db(self.db_path) as conn:
            conn.execute(
                "UPDATE structured_memory SET epistemic_status = 'disproven' WHERE id = ?",
                (target,),
            )
            now = int(time.time() * 1000)
            conn.execute(
                "INSERT INTO memory_edges (source_id, target_id, relationship, weight, created_at) "
                "VALUES (?, ?, 'rebutting_defeater', 1.0, ?)",
                (defeater, target, now),
            )
        report = self.db_mod.memory_audit(db_path=self.db_path)
        ids = report["issues"]["disproven_without_defeater"]["samples"]
        self.assertNotIn(target, ids)


if __name__ == "__main__":
    unittest.main()
