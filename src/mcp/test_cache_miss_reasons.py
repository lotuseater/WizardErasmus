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
from unittest.mock import patch


class MissReasonTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cache_miss_test_")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = self.tmp
        # reset module-level connection/thread-local state
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        # Save whatever tool_cache is currently loaded so we can restore it in
        # tearDown. Without this, the reloaded module stays in sys.modules with
        # a closed connection, and any later lazy `import tool_cache` (e.g. via
        # fake_codex_exec -> codex_cache_bridge) binds the bridge to the broken
        # module and every downstream cache op silently no-ops.
        self._saved_tool_cache = sys.modules.pop("tool_cache", None)
        import tool_cache  # noqa: F401
        self.tc = tool_cache

    def tearDown(self):
        try:
            self.tc._LOCAL.conn.close()
        except Exception:
            pass
        os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
        import sys
        if self._saved_tool_cache is not None:
            sys.modules["tool_cache"] = self._saved_tool_cache
        else:
            sys.modules.pop("tool_cache", None)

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

    def test_get_without_hint_attributes_to_unknown(self):
        """B2 regression guard: get() without tool_name_hint records
        a miss under 'unknown'. This is the bucket telemetry row 3
        (unknown no_entry 181/10.7%) was feeding — B2 removes the
        last caller that left the hint off, so 'unknown' should now
        only come from code paths that genuinely lack a tool name.
        """
        self.assertIsNone(self.tc.get("absent-no-hint"))
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertIn("unknown", report["per_tool"])
        self.assertIn("no_entry", report["per_tool"]["unknown"])

    def test_get_with_hint_attributes_to_named_tool(self):
        """Dual of the above: a hinted get() miss must NOT fall into
        'unknown' — it lands under the named tool, which is how the
        Codex bridge now behaves after B2."""
        self.assertIsNone(self.tc.get("absent-with-hint", tool_name_hint="Grep"))
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertIn("Grep", report["per_tool"])
        self.assertIn("no_entry", report["per_tool"]["Grep"])
        # And the hinted call must not have leaked into 'unknown'.
        unknown = report["per_tool"].get("unknown", {}).get("no_entry", 0)
        named = report["per_tool"]["Grep"]["no_entry"]
        self.assertGreaterEqual(named, 1)
        self.assertEqual(unknown, 0)

    def test_get_miss_records_structured_tag(self):
        self.assertIsNone(
            self.tc.get(
                "absent-grep-shape",
                tool_name_hint="Grep",
                miss_tag="grep:path:glob:head-limit:mode-content",
            )
        )
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertEqual(
            report["by_reason_tag"]["no_entry"]["grep:path:glob:head-limit:mode-content"],
            1,
        )
        self.assertEqual(report["by_tag"]["grep:path:glob:head-limit:mode-content"], 1)

    def test_repeated_misses_report_salted_key_fingerprint(self):
        for _ in range(2):
            self.assertIsNone(
                self.tc.get(
                    "raw-secret-cache-key",
                    tool_name_hint="Grep",
                    miss_tag="grep:path:mode-content",
                )
            )
        report = self.tc.miss_reason_stats(since_days=1)
        repeats = report["repeat_fingerprints"]
        self.assertEqual(len(repeats), 1)
        self.assertEqual(repeats[0]["tool_name"], "Grep")
        self.assertEqual(repeats[0]["reason"], "no_entry")
        self.assertEqual(repeats[0]["tag"], "grep:path:mode-content")
        self.assertEqual(repeats[0]["count"], 2)
        self.assertNotIn("raw-secret-cache-key", str(repeats))

    def test_store_outcomes_are_valid_telemetry_reasons(self):
        self.tc.record_miss_reason("Grep", "stored", tag="grep:path:mode-content", key="k-store")
        self.tc.record_miss_reason("Grep", "skip_tiny", tag="grep:path:mode-content", key="k-tiny")
        self.tc.record_miss_reason("Grep", "skip_empty", tag="grep:path:mode-content", key="k-empty")
        self.tc.record_miss_reason("Grep", "skip_error", tag="grep:path:mode-content", key="k-error")
        self.tc.record_miss_reason("Grep", "skip_size_gate", tag="size_gate", key="k-size")
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertEqual(report["by_reason"]["stored"], 1)
        self.assertEqual(report["by_reason"]["skip_tiny"], 1)
        self.assertEqual(report["by_reason"]["skip_empty"], 1)
        self.assertEqual(report["by_reason"]["skip_error"], 1)
        self.assertEqual(report["by_reason"]["skip_size_gate"], 1)

    def test_record_miss_reason_normalizes_tag(self):
        self.tc.record_miss_reason(
            "Bash",
            "disabled_for_tool",
            tag=" Bash:CMake Build:Blocked Exec! ",
        )
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertEqual(
            report["by_reason_tag"]["disabled_for_tool"]["bash:cmake-build:blocked-exec"],
            1,
        )

    def test_probe_missing_does_not_record_no_entry(self):
        """Read-slice whole-file warming probes the full-file key before
        reading from disk. That check must stay silent on miss so telemetry
        only reflects real lookup failures, not write-path warmups."""
        self.assertIsNone(self.tc.probe("absent-probe", tool_name_hint="Read"))
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertEqual(report["by_reason"]["no_entry"], 0)
        self.assertEqual(report["per_tool"], {})

    def test_mcp_cache_miss_reasons_wrapper_formats_top_rows(self):
        """The MCP wrapper should expose miss telemetry as sorted top rows."""
        import wizard_mcp_server as mcp  # noqa: F401

        self.tc.record_miss_reason("Bash", "disabled_for_tool")
        self.tc.record_miss_reason("Bash", "disabled_for_tool")
        self.tc.record_miss_reason("Read", "no_entry")

        with patch.object(mcp, "_tool_cache", return_value=self.tc):
            result = mcp.tool_cache_miss_reasons({"since_days": 1, "limit": 2})

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["total"], 3)
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(result["rows"][0]["tool_name"], "Bash")
        self.assertEqual(result["rows"][0]["reason"], "disabled_for_tool")
        self.assertEqual(result["rows"][0]["count"], 2)
        self.assertEqual(result["rows"][0]["pct"], 66.7)
        self.assertEqual(result["rows"][1]["tool_name"], "Read")
        self.assertEqual(result["rows"][1]["reason"], "no_entry")


class SessionScopeTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cache_sess_test_")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = self.tmp
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        # Save the currently loaded tool_cache so we can restore it in tearDown.
        # Otherwise the reloaded module lingers in sys.modules with a closed
        # connection and poisons any later lazy import of codex_cache_bridge /
        # fake_codex_exec in downstream test files.
        self._saved_tool_cache = sys.modules.pop("tool_cache", None)
        import tool_cache  # noqa: F401
        self.tc = tool_cache

    def tearDown(self):
        try:
            self.tc._LOCAL.conn.close()
        except Exception:
            pass
        os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
        os.environ.pop("CLAUDE_SESSION_ID", None)
        import sys
        if self._saved_tool_cache is not None:
            sys.modules["tool_cache"] = self._saved_tool_cache
        else:
            sys.modules.pop("tool_cache", None)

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
