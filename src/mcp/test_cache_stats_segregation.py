"""Unit tests for T1.4 — stats segregation (prod vs test rows).

Claude_Cache_Audit_2026_04_17 observed that a single synthetic `project_b`
fixture with 33 hits dominates visible hit-rate numbers. Once that row is
excluded, the real hit rate falls to ~1/21. This test pack locks in the
fix: a ``source_trust`` column tags each write as ``prod`` or ``test``,
and ``stats()`` excludes ``test`` rows by default.
"""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path


class CacheStatsSegregationTests(unittest.TestCase):

    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="cache_stats_seg_"))
        os.environ["WIZARD_TOOL_CACHE_DIR"] = str(self.td)
        os.environ.pop("WIZARD_TOOL_CACHE_TRUST", None)
        src_mcp = Path(__file__).resolve().parent
        if str(src_mcp) not in sys.path:
            sys.path.insert(0, str(src_mcp))
        if "tool_cache" in sys.modules:
            self.tc = importlib.reload(sys.modules["tool_cache"])
        else:
            import tool_cache as tc  # type: ignore
            self.tc = tc

    def tearDown(self):
        import shutil
        shutil.rmtree(self.td, ignore_errors=True)
        os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
        os.environ.pop("WIZARD_TOOL_CACHE_TRUST", None)

    def _put(self, key_suffix: str, trust: str | None):
        self.tc.put(
            key=f"key-{key_suffix}",
            tool_name="Read",
            canonical_input=f'{{"file_path":"/tmp/{key_suffix}"}}',
            output_text="x" * 256,
            project_dir=str(self.td),
            ttl=0,
            source_agent="claude",
            source_trust=trust,
        )

    def test_test_rows_excluded_by_default(self):
        self._put("prod1", "prod")
        self._put("prod2", "prod")
        self._put("test1", "test")
        self._put("test2", "test")
        data = self.tc.stats()
        # per_agent counts entries in the tool_cache table; test rows should be filtered out.
        total_entries = sum(a["entries"] for a in data["per_agent"])
        self.assertEqual(total_entries, 2, data)
        self.assertFalse(data["include_test"])

    def test_include_test_true_shows_everything(self):
        self._put("prod1", "prod")
        self._put("test1", "test")
        self._put("test2", "test")
        data = self.tc.stats(include_test=True)
        total_entries = sum(a["entries"] for a in data["per_agent"])
        self.assertEqual(total_entries, 3, data)
        self.assertTrue(data["include_test"])

    def test_migration_is_idempotent_and_defaults_prod(self):
        """Writes with no explicit trust default to 'prod' and survive a
        reopen of the DB (migration re-runs cleanly)."""
        self._put("p1", None)  # explicit None → env fallback → default 'prod'
        # Force-reimport the module to simulate a fresh process hitting an
        # existing DB. The ALTER TABLE migration in _conn() must be idempotent.
        importlib.reload(self.tc)
        data = self.tc.stats()
        total_entries = sum(a["entries"] for a in data["per_agent"])
        self.assertEqual(total_entries, 1, data)

    def test_env_fallback_tags_writes_as_test(self):
        os.environ["WIZARD_TOOL_CACHE_TRUST"] = "test"
        self._put("env1", None)  # env should win over 'prod' default
        os.environ.pop("WIZARD_TOOL_CACHE_TRUST", None)
        # With default include_test=False, the env-tagged row is hidden.
        data = self.tc.stats()
        total_entries = sum(a["entries"] for a in data["per_agent"])
        self.assertEqual(total_entries, 0, data)
        data_all = self.tc.stats(include_test=True)
        total_all = sum(a["entries"] for a in data_all["per_agent"])
        self.assertEqual(total_all, 1, data_all)


if __name__ == "__main__":
    unittest.main()
