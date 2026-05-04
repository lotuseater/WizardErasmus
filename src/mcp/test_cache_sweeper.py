"""Tests for cache_sweeper — dead-prefetch sweeping.

Verifies the sweeper:
  - Only touches rows tagged source_trust='prefetch'
  - Skips prefetch rows that DID get a hit (hit_count > 0)
  - Honors min_age_seconds (rows younger than the floor are kept)
  - Cleans up cache_deps too (foreign-key-like rows that mirror tool_cache)
  - Dry-run reports candidates without deleting
  - No-op safe when the DB is missing
"""

from __future__ import annotations

import os
import sys
import time
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import cache_sweeper as cs  # noqa: E402


def _seed_db(db_path: Path, rows: list[dict]) -> None:
    """Create a minimal tool_cache + cache_deps schema and insert rows."""
    con = sqlite3.connect(db_path)
    con.execute("""
        CREATE TABLE tool_cache (
            key TEXT PRIMARY KEY,
            tool_name TEXT,
            canonical_input TEXT,
            output_text TEXT,
            file_deps TEXT,
            project_dir TEXT,
            created_at REAL,
            last_hit_at REAL,
            hit_count INTEGER DEFAULT 0,
            bytes_out INTEGER DEFAULT 0,
            ttl_seconds INTEGER DEFAULT 0,
            source_agent TEXT,
            session_scope TEXT,
            source_trust TEXT NOT NULL DEFAULT 'prod'
        )
    """)
    con.execute("""
        CREATE TABLE cache_deps (
            key TEXT,
            file_path TEXT,
            mtime REAL
        )
    """)
    for row in rows:
        con.execute(
            """INSERT INTO tool_cache(key, tool_name, canonical_input, output_text,
                  file_deps, project_dir, created_at, last_hit_at, hit_count,
                  bytes_out, ttl_seconds, source_agent, session_scope, source_trust)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                row["key"], "Read", row.get("canonical_input", "{}"), row.get("output_text", "x"),
                row.get("file_deps", ""), row.get("project_dir", ""),
                row.get("created_at", time.time()),
                row.get("last_hit_at", 0),
                row.get("hit_count", 0),
                row.get("bytes_out", 100),
                row.get("ttl_seconds", 0),
                row.get("source_agent", "claude"),
                row.get("session_scope", ""),
                row.get("source_trust", "prod"),
            ),
        )
        # Mirror the cache_deps row.
        con.execute(
            "INSERT INTO cache_deps(key, file_path, mtime) VALUES (?, ?, ?)",
            (row["key"], row.get("file_deps", "stub.txt"), row.get("created_at", time.time())),
        )
    con.commit()
    con.close()


class CacheSweeperTests(unittest.TestCase):

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.db = Path(self._tmp.name) / "tool_cache.sqlite"

    def tearDown(self):
        self._tmp.cleanup()

    def test_no_op_on_missing_db(self):
        result = cs.sweep_dead_prefetches(db_path=str(Path(self._tmp.name) / "missing.sqlite"))
        self.assertEqual(result["status"], "no_op" if False else "no_db")
        self.assertEqual(result["deleted"], 0)

    def test_only_deletes_prefetch_rows_with_zero_hits(self):
        old = time.time() - 86400 * 2
        _seed_db(self.db, [
            # Should be deleted: prefetch + 0 hits + > 1d old
            {"key": "k_dead", "source_trust": "prefetch", "hit_count": 0,
             "created_at": old, "bytes_out": 1000},
            # Kept: prefetch but had a hit
            {"key": "k_used", "source_trust": "prefetch", "hit_count": 5,
             "created_at": old, "bytes_out": 1000},
            # Kept: regular prod row with 0 hits
            {"key": "k_prod_dead", "source_trust": "prod", "hit_count": 0,
             "created_at": old, "bytes_out": 1000},
            # Kept: prefetch but too young (< min_age)
            {"key": "k_young", "source_trust": "prefetch", "hit_count": 0,
             "created_at": time.time() - 60, "bytes_out": 1000},
        ])

        result = cs.sweep_dead_prefetches(db_path=str(self.db))
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(result["bytes_reclaimed"], 1000)

        con = sqlite3.connect(self.db)
        keys = sorted(r[0] for r in con.execute("select key from tool_cache").fetchall())
        con.close()
        self.assertEqual(keys, ["k_prod_dead", "k_used", "k_young"])

    def test_dry_run_reports_but_does_not_delete(self):
        old = time.time() - 86400 * 2
        _seed_db(self.db, [
            {"key": "k_dead", "source_trust": "prefetch", "hit_count": 0,
             "created_at": old, "bytes_out": 500},
        ])

        result = cs.sweep_dead_prefetches(db_path=str(self.db), dry_run=True)
        self.assertEqual(result["deletion_candidates"], 1)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["bytes_reclaimed"], 500)

        con = sqlite3.connect(self.db)
        count = con.execute("select count(*) from tool_cache").fetchone()[0]
        con.close()
        self.assertEqual(count, 1, "dry_run must not delete")

    def test_min_age_zero_targets_recent_rows(self):
        # min_age_seconds=0 means anything before "now" qualifies — useful
        # when a session-scoped purge is wanted. 1 second slack avoids
        # the just-inserted row tying with cutoff_ts on the same second.
        _seed_db(self.db, [
            {"key": "k_now", "source_trust": "prefetch", "hit_count": 0,
             "created_at": time.time() - 5},
        ])

        result = cs.sweep_dead_prefetches(db_path=str(self.db), min_age_seconds=0)
        self.assertEqual(result["deleted"], 1)

    def test_cleans_cache_deps_too(self):
        old = time.time() - 86400 * 2
        _seed_db(self.db, [
            {"key": "k_dead", "source_trust": "prefetch", "hit_count": 0,
             "created_at": old, "file_deps": "C:/x.txt", "bytes_out": 200},
        ])

        cs.sweep_dead_prefetches(db_path=str(self.db))

        con = sqlite3.connect(self.db)
        deps = con.execute("select count(*) from cache_deps where key='k_dead'").fetchone()[0]
        con.close()
        self.assertEqual(deps, 0, "matching cache_deps rows must be cleaned too")

    def test_returns_sample_canonical_inputs(self):
        old = time.time() - 86400 * 2
        rows = []
        for i in range(7):
            rows.append({
                "key": f"k_{i}",
                "source_trust": "prefetch",
                "hit_count": 0,
                "created_at": old + i,  # ascending
                "canonical_input": f'{{"file_path":"X{i}.txt"}}',
            })
        _seed_db(self.db, rows)

        result = cs.sweep_dead_prefetches(db_path=str(self.db), dry_run=True)
        self.assertEqual(result["deletion_candidates"], 7)
        # Cap is 5 by the implementation; oldest first.
        self.assertEqual(len(result["sample_canonical_inputs"]), 5)
        self.assertIn("X0.txt", result["sample_canonical_inputs"][0])


if __name__ == "__main__":
    unittest.main()
