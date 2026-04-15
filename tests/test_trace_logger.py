"""Tests for src/mcp/hooks/trace_logger_hook.py.

Covers: JSONL append, session grouping via sidecar, cost estimation,
args hashing, result success detection, and the full main() hook pipeline.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

_TMP = tempfile.mkdtemp(prefix="wizard_trace_test_")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "mcp" / "hooks"))

import trace_logger_hook as tlh  # noqa: E402

# Redirect all trace output to our temp dir; force JSONL fallback by default.
tlh._JSONL_FALLBACK_DIR = Path(_TMP)
tlh._SIDECAR_DIR = Path(_TMP)
tlh._DB_PATH = os.path.join(_TMP, "nonexistent.db")


class ArgsHashTests(unittest.TestCase):
    def test_deterministic(self):
        inp = {"file_path": "/a.py", "offset": 10}
        self.assertEqual(tlh._args_hash(inp), tlh._args_hash(inp))

    def test_order_independent(self):
        h1 = tlh._args_hash({"a": 1, "b": 2})
        h2 = tlh._args_hash({"b": 2, "a": 1})
        self.assertEqual(h1, h2)

    def test_returns_12_char_hex(self):
        h = tlh._args_hash({"x": "y"})
        self.assertEqual(len(h), 12)
        int(h, 16)  # must be valid hex

    def test_different_inputs_different_hashes(self):
        self.assertNotEqual(
            tlh._args_hash({"cmd": "ls"}),
            tlh._args_hash({"cmd": "pwd"}),
        )


class ArgsSummaryTests(unittest.TestCase):
    def test_read_returns_file_path(self):
        s = tlh._args_summary("Read", {"file_path": "/foo/bar.py"})
        self.assertEqual(s, "/foo/bar.py")

    def test_grep_returns_pattern(self):
        s = tlh._args_summary("Grep", {"pattern": "TODO", "path": "/src"})
        self.assertIn("TODO", s)
        self.assertIn("/src", s)

    def test_grep_no_path(self):
        s = tlh._args_summary("Grep", {"pattern": "TODO"})
        self.assertIn("TODO", s)

    def test_glob_returns_pattern(self):
        self.assertEqual(tlh._args_summary("Glob", {"pattern": "*.py"}), "*.py")

    def test_bash_truncates_at_120(self):
        long_cmd = "x" * 200
        s = tlh._args_summary("Bash", {"command": long_cmd})
        self.assertLessEqual(len(s), 120)

    def test_edit_returns_file_path(self):
        s = tlh._args_summary("Edit", {"file_path": "/a.txt"})
        self.assertEqual(s, "/a.txt")

    def test_write_returns_file_path(self):
        s = tlh._args_summary("Write", {"file_path": "/b.txt"})
        self.assertEqual(s, "/b.txt")

    def test_mcp_tool_returns_last_part(self):
        s = tlh._args_summary("mcp__wizard__smart_build", {})
        self.assertEqual(s, "smart_build")

    def test_unknown_tool_returns_truncated_name(self):
        s = tlh._args_summary("SomeCustomTool", {})
        self.assertEqual(s, "SomeCustomTool")


class ResultSuccessTests(unittest.TestCase):
    def test_success_when_no_error(self):
        self.assertTrue(tlh._result_success({"tool_response": {"content": "ok"}}))

    def test_failure_on_is_error_true(self):
        self.assertFalse(tlh._result_success({"tool_response": {"is_error": True}}))

    def test_failure_on_error_key(self):
        self.assertFalse(tlh._result_success({"tool_response": {"error": "boom"}}))

    def test_success_on_string_response(self):
        self.assertTrue(tlh._result_success({"tool_response": "plain text"}))

    def test_success_on_missing_response(self):
        self.assertTrue(tlh._result_success({}))


class ResultSummaryTests(unittest.TestCase):
    def test_string_response(self):
        s = tlh._result_summary({"tool_response": "hello world"})
        self.assertEqual(s, "hello world")

    def test_dict_content_key(self):
        s = tlh._result_summary({"tool_response": {"content": "some output"}})
        self.assertEqual(s, "some output")

    def test_dict_list_content(self):
        resp = {"tool_response": {"content": [{"text": "line1"}, {"text": "line2"}]}}
        s = tlh._result_summary(resp)
        self.assertIn("line1", s)
        self.assertIn("line2", s)

    def test_truncates_at_200(self):
        resp = {"tool_response": "x" * 500}
        s = tlh._result_summary(resp)
        self.assertLessEqual(len(s), 200)

    def test_error_in_response(self):
        s = tlh._result_summary({"tool_response": {"error": "not found"}})
        self.assertIn("not found", s)

    def test_empty_on_missing(self):
        self.assertEqual(tlh._result_summary({}), "")


class TokenCostEstimateTests(unittest.TestCase):
    def test_returns_int(self):
        cost = tlh._estimate_token_cost("Read", {"file_path": "/a"}, {"tool_response": "abc"})
        self.assertIsInstance(cost, int)

    def test_scales_with_content_size(self):
        small = tlh._estimate_token_cost("Read", {"file_path": "/a"}, {"tool_response": "x"})
        big = tlh._estimate_token_cost("Read", {"file_path": "/a"}, {"tool_response": "x" * 10000})
        self.assertGreater(big, small)

    def test_empty_response(self):
        cost = tlh._estimate_token_cost("Read", {}, {})
        self.assertGreaterEqual(cost, 0)

    def test_dict_response(self):
        cost = tlh._estimate_token_cost(
            "Bash", {"command": "ls"},
            {"tool_response": {"output": "file1\nfile2"}},
        )
        self.assertGreater(cost, 0)


class SequenceStateTests(unittest.TestCase):
    def setUp(self):
        self.sid = "test-session-001"
        sidecar = Path(_TMP) / f".seq_{self.sid}.json"
        if sidecar.exists():
            sidecar.unlink()

    def test_load_returns_defaults_when_missing(self):
        state = tlh._load_sequence_state(self.sid)
        self.assertEqual(state["position"], 0)
        self.assertEqual(state["preceding_tool"], "")

    def test_save_then_load_roundtrip(self):
        tlh._save_sequence_state(self.sid, {"position": 5, "preceding_tool": "Read"})
        state = tlh._load_sequence_state(self.sid)
        self.assertEqual(state["position"], 5)
        self.assertEqual(state["preceding_tool"], "Read")

    def test_increments_across_saves(self):
        for i in range(1, 4):
            tlh._save_sequence_state(self.sid, {"position": i, "preceding_tool": f"T{i}"})
        state = tlh._load_sequence_state(self.sid)
        self.assertEqual(state["position"], 3)
        self.assertEqual(state["preceding_tool"], "T3")


class MainHookTests(unittest.TestCase):
    """Test the full main() pipeline: stdin -> JSONL append + sidecar update."""

    def _run_hook(self, event: dict) -> None:
        event_json = json.dumps(event)
        with patch("sys.stdin", __class__=type(sys.stdin)):
            with patch("json.load", return_value=event):
                tlh.main()

    def setUp(self):
        self.sid = "hook-test-session"
        sidecar = Path(_TMP) / f".seq_{self.sid}.json"
        if sidecar.exists():
            sidecar.unlink()
        for f in Path(_TMP).glob("*.jsonl"):
            f.unlink()

    def test_appends_jsonl_record(self):
        event = {
            "tool_name": "Read",
            "tool_input": {"file_path": "/test.py"},
            "session_id": self.sid,
            "tool_response": {"content": "file content here"},
        }
        self._run_hook(event)

        jsonl_files = list(Path(_TMP).glob("*.jsonl"))
        self.assertEqual(len(jsonl_files), 1)

        with open(jsonl_files[0]) as f:
            lines = [l.strip() for l in f if l.strip()]
        self.assertEqual(len(lines), 1)

        record = json.loads(lines[0])
        self.assertEqual(record["tool_name"], "Read")
        self.assertEqual(record["session_id"], self.sid)
        self.assertEqual(record["sequence_position"], 1)
        self.assertEqual(record["preceding_tool"], "")
        self.assertTrue(record["result_success"])
        self.assertIn("timestamp", record)
        self.assertIn("args_hash", record)
        self.assertIn("token_cost_estimate", record)

    def test_sequence_position_increments(self):
        for i in range(3):
            event = {
                "tool_name": f"Tool{i}",
                "tool_input": {},
                "session_id": self.sid,
                "tool_response": "ok",
            }
            self._run_hook(event)

        jsonl_files = list(Path(_TMP).glob("*.jsonl"))
        with open(jsonl_files[0]) as f:
            records = [json.loads(l) for l in f if l.strip()]

        positions = [r["sequence_position"] for r in records]
        self.assertEqual(positions, [1, 2, 3])

        preceding = [r["preceding_tool"] for r in records]
        self.assertEqual(preceding, ["", "Tool0", "Tool1"])

    def test_separate_sessions_independent_sequences(self):
        for sid in ["session-A", "session-B"]:
            for i in range(2):
                event = {
                    "tool_name": "Read",
                    "tool_input": {},
                    "session_id": sid,
                    "tool_response": "ok",
                }
                self._run_hook(event)

        state_a = tlh._load_sequence_state("session-A")
        state_b = tlh._load_sequence_state("session-B")
        self.assertEqual(state_a["position"], 2)
        self.assertEqual(state_b["position"], 2)

    def test_jsonl_filename_is_date(self):
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
            "session_id": self.sid,
            "tool_response": "ok",
        }
        self._run_hook(event)

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        expected = Path(_TMP) / f"{today}.jsonl"
        self.assertTrue(expected.exists(), f"Expected {expected} to exist")

    def test_error_response_recorded(self):
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "false"},
            "session_id": self.sid,
            "tool_response": {"is_error": True, "error": "command failed"},
        }
        self._run_hook(event)

        jsonl_files = list(Path(_TMP).glob("*.jsonl"))
        with open(jsonl_files[0]) as f:
            record = json.loads(f.readline())

        self.assertFalse(record["result_success"])
        self.assertIn("command failed", record["result_summary"])


class DBWriteTests(unittest.TestCase):
    """Test the DB write path when wizard_state.db exists."""

    def setUp(self):
        self.db_path = os.path.join(_TMP, "test_wizard_state.db")
        self._orig_db = tlh._DB_PATH
        tlh._DB_PATH = self.db_path
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.close()
        self.sid = "db-test-session"
        sidecar = Path(_TMP) / f".seq_{self.sid}.json"
        if sidecar.exists():
            sidecar.unlink()

    def tearDown(self):
        tlh._DB_PATH = self._orig_db
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def _run_hook(self, event: dict) -> None:
        with patch("json.load", return_value=event):
            tlh.main()

    def test_writes_to_db(self):
        event = {
            "tool_name": "Read",
            "tool_input": {"file_path": "/test.py"},
            "session_id": self.sid,
            "tool_response": {"content": "hello"},
        }
        self._run_hook(event)

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM tool_usage_log WHERE session_id = ?", (self.sid,)
        ).fetchone()
        conn.close()

        self.assertIsNotNone(row)
        self.assertEqual(row["tool_name"], "Read")
        self.assertEqual(row["session_id"], self.sid)
        self.assertEqual(row["sequence_num"], 1)
        self.assertIsNotNone(row["args_hash"])
        self.assertIsNotNone(row["estimated_tokens"])
        self.assertEqual(row["context_type"], "trace")

    def test_db_migration_adds_columns(self):
        conn = tlh._get_db()
        self.assertIsNotNone(conn)
        cursor = conn.execute("PRAGMA table_info(tool_usage_log)")
        columns = {row[1] for row in cursor.fetchall()}
        conn.close()
        for col, _ in tlh._MIGRATION_COLUMNS:
            self.assertIn(col, columns, f"Missing column: {col}")

    def test_no_jsonl_when_db_available(self):
        for f in Path(_TMP).glob("*.jsonl"):
            f.unlink()

        event = {
            "tool_name": "Grep",
            "tool_input": {"pattern": "test"},
            "session_id": self.sid,
            "tool_response": "results",
        }
        self._run_hook(event)

        jsonl_files = list(Path(_TMP).glob("*.jsonl"))
        self.assertEqual(len(jsonl_files), 0,
                         "JSONL should not be written when DB is available")


if __name__ == "__main__":
    unittest.main()
