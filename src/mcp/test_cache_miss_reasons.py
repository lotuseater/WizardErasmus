"""Unit tests for Phase A miss-reason instrumentation.

Covers the new `record_miss_reason` / `miss_reason_stats` surface and verifies
`get()` records the correct reason on each internal miss path (no_entry,
ttl_expired, file_dep_changed).
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path


class MissReasonTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cache_miss_test_")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = self.tmp
        # reset module-level connection/thread-local state
        import importlib, sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        if "tool_cache" in sys.modules:
            del sys.modules["tool_cache"]
        import tool_cache  # noqa: F401
        self.tc = tool_cache

    def tearDown(self):
        try:
            self.tc._LOCAL.conn.close()
        except Exception:
            pass
        os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)

    def test_no_entry_is_recorded(self):
        """get() on an unknown key logs 'no_entry' with the hinted tool name."""
        self.assertIsNone(self.tc.get("does-not-exist", tool_name_hint="Read"))
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertGreaterEqual(report["by_reason"]["no_entry"], 1)
        self.assertIn("Read", report["per_tool"])
        self.assertIn("no_entry", report["per_tool"]["Read"])

    def test_ttl_expired_is_recorded(self):
        """An entry past its TTL must evict and log 'ttl_expired'."""
        self.tc.put("k-ttl", "Grep", "{}", "payload", ttl=1)
        time.sleep(1.2)
        self.assertIsNone(self.tc.get("k-ttl", tool_name_hint="Grep"))
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertGreaterEqual(report["by_reason"]["ttl_expired"], 1)
        self.assertIn("Grep", report["per_tool"])
        self.assertIn("ttl_expired", report["per_tool"]["Grep"])

    def test_file_dep_changed_is_recorded(self):
        """Mutating a tracked dependency invalidates the entry and logs the reason."""
        dep = Path(self.tmp) / "dep.txt"
        dep.write_text("v1")
        key = "k-deps"
        self.tc.put(key, "Read", "{}", "first-read", file_deps=[str(dep)])
        # Hit immediately should succeed
        hit = self.tc.get(key, tool_name_hint="Read")
        self.assertIsNotNone(hit)
        # Mutate the dependency — next get() should miss with file_dep_changed
        time.sleep(0.01)
        dep.write_text("v2-different-size-!!")
        os.utime(str(dep), None)
        self.assertIsNone(self.tc.get(key, tool_name_hint="Read"))
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertGreaterEqual(report["by_reason"]["file_dep_changed"], 1)

    def test_disabled_for_tool_is_recorded(self):
        """External callers (pretool_cache_hook) can log disabled_for_tool."""
        self.tc.record_miss_reason("Bash", "disabled_for_tool")
        self.tc.record_miss_reason("Bash", "disabled_for_tool")
        self.tc.record_miss_reason("Edit", "disabled_for_tool")
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertGreaterEqual(report["by_reason"]["disabled_for_tool"], 3)
        self.assertEqual(report["per_tool"]["Bash"]["disabled_for_tool"], 2)
        self.assertEqual(report["per_tool"]["Edit"]["disabled_for_tool"], 1)

    def test_unknown_reason_silently_dropped(self):
        """Invalid reason strings must not corrupt the stats table."""
        self.tc.record_miss_reason("Read", "not-a-valid-reason")
        self.tc.record_miss_reason("Read", "")
        self.tc.record_miss_reason(None, "no_entry")  # tool_name=None -> 'unknown'
        report = self.tc.miss_reason_stats(since_days=1)
        # Only the 'unknown'/'no_entry' record should be counted
        self.assertGreaterEqual(report["by_reason"]["no_entry"], 1)
        self.assertEqual(report["by_reason"]["ttl_expired"], 0)


class SessionScopeTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cache_sess_test_")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = self.tmp
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        if "tool_cache" in sys.modules:
            del sys.modules["tool_cache"]
        import tool_cache  # noqa: F401
        self.tc = tool_cache

    def tearDown(self):
        try:
            self.tc._LOCAL.conn.close()
        except Exception:
            pass
        os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
        os.environ.pop("CLAUDE_SESSION_ID", None)

    def test_session_scope_tagged_on_put(self):
        os.environ["CLAUDE_SESSION_ID"] = "alpha-session"
        self.tc.put("k-sess", "Read", "{}", "data", source_agent="claude")
        rows = self.tc.session_stats()
        self.assertTrue(any(r["session"] == "alpha-session" for r in rows), rows)

    def test_session_scope_not_part_of_key(self):
        """Two sessions writing the same canonical input must share the entry."""
        key = self.tc.canonical_key("Read", {"file_path": "/nowhere"})
        os.environ["CLAUDE_SESSION_ID"] = "sess-a"
        self.tc.put(key, "Read", "{}", "v1", source_agent="claude")
        os.environ["CLAUDE_SESSION_ID"] = "sess-b"
        self.tc.put(key, "Read", "{}", "v2", source_agent="claude")
        # Only one entry for this key; last writer's session wins via UPSERT
        import sqlite3
        c = self.tc._conn()
        row = c.execute(
            "SELECT session_scope FROM tool_cache WHERE key = ?", (key,)
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "sess-b")


if __name__ == "__main__":
    unittest.main()
