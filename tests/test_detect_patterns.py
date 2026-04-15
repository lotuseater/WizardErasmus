"""Tests for scripts/detect_patterns.py.

Covers: JSONL loading with date filtering, session grouping,
subsequence extraction, frequency filtering, and candidate output format.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import detect_patterns as dp  # noqa: E402

# Redirect both input and output dirs to temp locations.
_TMP_TRACES = tempfile.mkdtemp(prefix="wizard_dp_traces_")
_TMP_OUTPUT = tempfile.mkdtemp(prefix="wizard_dp_output_")
dp._TRACE_DIR = Path(_TMP_TRACES)
dp._OUTPUT_DIR = Path(_TMP_OUTPUT)


def _write_trace_file(date_str: str, records: list[dict]) -> None:
    path = Path(_TMP_TRACES) / f"{date_str}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")


def _make_record(
    session_id: str,
    tool_name: str,
    timestamp: str,
    result_success: bool = True,
    token_cost_estimate: int = 100,
) -> dict:
    return {
        "session_id": session_id,
        "tool_name": tool_name,
        "timestamp": timestamp,
        "result_success": result_success,
        "token_cost_estimate": token_cost_estimate,
        "args_hash": "abc123",
        "args_summary": tool_name,
        "result_summary": "",
        "sequence_position": 1,
        "preceding_tool": "",
    }


class LoadTracesTests(unittest.TestCase):
    def setUp(self):
        for f in Path(_TMP_TRACES).glob("*.jsonl"):
            f.unlink()

    def test_loads_today(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        ts = datetime.now(timezone.utc).isoformat()
        _write_trace_file(today, [_make_record("s1", "Read", ts)])
        records = dp._load_traces(days=1)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["tool_name"], "Read")

    def test_filters_old_dates(self):
        old = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
        ts = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        _write_trace_file(old, [_make_record("s1", "Read", ts)])
        records = dp._load_traces(days=7)
        self.assertEqual(len(records), 0)

    def test_filters_individual_records_by_timestamp(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        old_ts = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        new_ts = datetime.now(timezone.utc).isoformat()
        _write_trace_file(today, [
            _make_record("s1", "Old", old_ts),
            _make_record("s1", "New", new_ts),
        ])
        records = dp._load_traces(days=1)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["tool_name"], "New")

    def test_empty_dir_returns_empty(self):
        records = dp._load_traces(days=7)
        self.assertEqual(records, [])

    def test_skips_malformed_lines(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        ts = datetime.now(timezone.utc).isoformat()
        path = Path(_TMP_TRACES) / f"{today}.jsonl"
        with open(path, "w") as f:
            f.write("not json\n")
            f.write(json.dumps(_make_record("s1", "Read", ts)) + "\n")
            f.write("\n")  # blank line
        records = dp._load_traces(days=1)
        self.assertEqual(len(records), 1)


class GroupBySessionTests(unittest.TestCase):
    def test_groups_correctly(self):
        records = [
            _make_record("s1", "Read", "2026-04-15T01:00:00+00:00"),
            _make_record("s2", "Bash", "2026-04-15T01:00:01+00:00"),
            _make_record("s1", "Edit", "2026-04-15T01:00:02+00:00"),
        ]
        groups = dp._group_by_session(records)
        self.assertEqual(len(groups), 2)
        self.assertEqual(len(groups["s1"]), 2)
        self.assertEqual(len(groups["s2"]), 1)

    def test_sorts_by_timestamp(self):
        records = [
            _make_record("s1", "Edit", "2026-04-15T02:00:00+00:00"),
            _make_record("s1", "Read", "2026-04-15T01:00:00+00:00"),
        ]
        groups = dp._group_by_session(records)
        tools = [r["tool_name"] for r in groups["s1"]]
        self.assertEqual(tools, ["Read", "Edit"])

    def test_unknown_session_id(self):
        records = [{"tool_name": "X", "timestamp": "2026-04-15T01:00:00+00:00"}]
        groups = dp._group_by_session(records)
        self.assertIn("unknown", groups)


class ExtractSubsequencesTests(unittest.TestCase):
    def test_basic_extraction(self):
        tools = ["Read", "Edit", "Bash", "Read"]
        successes = [True, True, True, True]
        costs = [100, 200, 300, 100]
        results = dp._extract_subsequences(tools, successes, costs, min_len=3, max_len=4)
        seqs = [r[0] for r in results]
        self.assertIn(("Read", "Edit", "Bash"), seqs)
        self.assertIn(("Edit", "Bash", "Read"), seqs)
        self.assertIn(("Read", "Edit", "Bash", "Read"), seqs)

    def test_success_rate_calculation(self):
        tools = ["A", "B", "C"]
        successes = [True, False, True]
        costs = [100, 100, 100]
        results = dp._extract_subsequences(tools, successes, costs, min_len=3, max_len=3)
        self.assertEqual(len(results), 1)
        seq, success_rate, avg_cost = results[0]
        self.assertAlmostEqual(success_rate, 2 / 3)
        self.assertAlmostEqual(avg_cost, 100.0)

    def test_min_len_respected(self):
        tools = ["A", "B"]
        results = dp._extract_subsequences(tools, [True, True], [1, 1], min_len=3)
        self.assertEqual(len(results), 0)

    def test_max_len_respected(self):
        tools = ["A", "B", "C", "D", "E"]
        results = dp._extract_subsequences(
            tools, [True] * 5, [1] * 5, min_len=3, max_len=4
        )
        lengths = {len(r[0]) for r in results}
        self.assertTrue(all(3 <= l <= 4 for l in lengths))

    def test_empty_input(self):
        results = dp._extract_subsequences([], [], [], min_len=3)
        self.assertEqual(results, [])


class DetectPatternsIntegrationTests(unittest.TestCase):
    def setUp(self):
        for f in Path(_TMP_TRACES).glob("*.jsonl"):
            f.unlink()
        for f in Path(_TMP_OUTPUT).glob("*"):
            f.unlink()

    def test_finds_repeated_pattern(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        now = datetime.now(timezone.utc)
        records = []
        # Create 4 sessions each with Read→Edit→Bash pattern
        for i in range(4):
            base = now - timedelta(hours=i)
            for j, tool in enumerate(["Read", "Edit", "Bash"]):
                records.append(_make_record(
                    f"sess-{i}", tool,
                    (base + timedelta(seconds=j)).isoformat(),
                    token_cost_estimate=100 + j * 50,
                ))
        _write_trace_file(today, records)

        candidates = dp.detect_patterns(days=1, min_freq=3)
        self.assertGreater(len(candidates), 0)

        patterns = [tuple(c["pattern"]) for c in candidates]
        self.assertIn(("Read", "Edit", "Bash"), patterns)

    def test_filters_below_min_freq(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        now = datetime.now(timezone.utc)
        records = []
        # Only 2 occurrences — below min_freq=3
        for i in range(2):
            base = now - timedelta(hours=i)
            for j, tool in enumerate(["Read", "Edit", "Bash"]):
                records.append(_make_record(
                    f"sess-{i}", tool,
                    (base + timedelta(seconds=j)).isoformat(),
                ))
        _write_trace_file(today, records)

        candidates = dp.detect_patterns(days=1, min_freq=3)
        self.assertEqual(len(candidates), 0)

    def test_empty_traces_returns_empty(self):
        candidates = dp.detect_patterns(days=1, min_freq=3)
        self.assertEqual(candidates, [])

    def test_candidate_output_format(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        now = datetime.now(timezone.utc)
        records = []
        for i in range(5):
            base = now - timedelta(hours=i)
            for j, tool in enumerate(["Grep", "Read", "Edit"]):
                records.append(_make_record(
                    f"sess-{i}", tool,
                    (base + timedelta(seconds=j)).isoformat(),
                    token_cost_estimate=200,
                ))
        _write_trace_file(today, records)

        candidates = dp.detect_patterns(days=1, min_freq=3)
        for c in candidates:
            self.assertIn("pattern", c)
            self.assertIn("frequency", c)
            self.assertIn("avg_success_rate", c)
            self.assertIn("avg_token_cost", c)
            self.assertIn("score", c)
            self.assertIn("length", c)
            self.assertIsInstance(c["pattern"], list)
            self.assertIsInstance(c["frequency"], int)
            self.assertGreaterEqual(c["frequency"], 3)

    def test_score_ranking(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        now = datetime.now(timezone.utc)
        records = []
        for i in range(10):
            base = now - timedelta(hours=i)
            for j, tool in enumerate(["Bash", "Bash", "Bash"]):
                records.append(_make_record(
                    f"sess-{i}", tool,
                    (base + timedelta(seconds=j)).isoformat(),
                    token_cost_estimate=500,
                ))
        _write_trace_file(today, records)

        candidates = dp.detect_patterns(days=1, min_freq=3)
        if len(candidates) >= 2:
            scores = [c["score"] for c in candidates]
            self.assertEqual(scores, sorted(scores, reverse=True))


if __name__ == "__main__":
    unittest.main()
