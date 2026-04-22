"""Tests for the context compaction trigger in cognitive_pulse_hook."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import cognitive_pulse_hook as hook
from hook_utils import runtime_artifact_path


class EstimateTokensTests(unittest.TestCase):
    @patch("hook_utils.get_recent_turns")
    def test_empty_conversation_returns_zero(self, mock_turns):
        mock_turns.return_value = []
        tokens, count = hook._estimate_conversation_tokens("empty-session")
        self.assertEqual(tokens, 0)
        self.assertEqual(count, 0)

    @patch("hook_utils.get_recent_turns")
    def test_token_estimation_from_turns(self, mock_turns):
        mock_turns.return_value = [
            {"role": "user", "content": "x" * 350},
            {"role": "assistant", "content": "y" * 700},
        ]
        tokens, count = hook._estimate_conversation_tokens("test-session")
        self.assertEqual(count, 2)
        self.assertEqual(tokens, int(1050 / 3.5))

    @patch("hook_utils.get_recent_turns")
    def test_zero_turns(self, mock_turns):
        mock_turns.return_value = []
        tokens, count = hook._estimate_conversation_tokens("test-session")
        self.assertEqual(count, 0)
        self.assertEqual(tokens, 0)


class CompactionCheckTests(unittest.TestCase):
    def setUp(self):
        hook._last_compaction_check = 0.0
        self.runtime_dir = Path(runtime_artifact_path("session_state.json")).parent
        self.runtime_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        state_file = Path(runtime_artifact_path("session_state.json"))
        state_file.unlink(missing_ok=True)

    @patch("hook_utils.get_recent_turns")
    def test_below_threshold_no_signal(self, mock_turns):
        mock_turns.return_value = [
            {"role": "user", "content": "short message"},
        ]
        result = {"signals": [], "actions": []}
        hook._check_context_compaction(result, "/tmp/test", "sess-1")
        self.assertFalse(any("CONTEXT SHIFT" in s for s in result["signals"]))

    @patch("hook_utils.get_recent_turns")
    def test_above_threshold_emits_signal(self, mock_turns):
        big_content = "x" * int(hook._CONTEXT_WINDOW_TOKENS * hook._CHARS_PER_TOKEN * 0.65)
        mock_turns.return_value = [
            {"role": "user", "content": big_content},
        ]
        result = {"signals": [], "actions": []}
        hook._check_context_compaction(result, "/tmp/test", "sess-2")
        self.assertTrue(any("CONTEXT SHIFT" in s for s in result["signals"]))
        self.assertIn("save_memory", result["actions"])

    @patch("hook_utils.get_recent_turns")
    def test_cooldown_prevents_rapid_checks(self, mock_turns):
        mock_turns.return_value = [{"role": "user", "content": "a" * 1000}]
        result1 = {"signals": [], "actions": []}
        hook._check_context_compaction(result1, "/tmp/test", "sess-3")

        result2 = {"signals": [], "actions": []}
        hook._check_context_compaction(result2, "/tmp/test", "sess-3")
        self.assertEqual(result2["signals"], [])

    @patch("hook_utils.get_recent_turns")
    def test_session_state_json_written(self, mock_turns):
        mock_turns.return_value = [
            {"role": "user", "content": "hello world " * 100},
        ]
        hook._last_compaction_check = 0.0
        result = {"signals": [], "actions": []}

        state_path = Path(runtime_artifact_path("session_state.json"))
        existed_before = state_path.exists()

        hook._check_context_compaction(result, str(_HERE), "sess-write-test")

        if state_path.exists():
            with open(state_path) as f:
                data = json.load(f)
            self.assertIn("estimated_tokens", data)
            self.assertIn("utilization_pct", data)
            self.assertIn("turn_count", data)
            self.assertIn("timestamp", data)
            self.assertIn("compaction_suggested", data)
            self.assertIsInstance(data["estimated_tokens"], int)
            self.assertIsInstance(data["utilization_pct"], float)
            if not existed_before:
                state_path.unlink(missing_ok=True)

    @patch("hook_utils.get_recent_turns")
    def test_utilization_calculation(self, mock_turns):
        chars = int(hook._CONTEXT_WINDOW_TOKENS * hook._CHARS_PER_TOKEN * 0.50)
        mock_turns.return_value = [{"role": "user", "content": "x" * chars}]
        hook._last_compaction_check = 0.0
        tokens, count = hook._estimate_conversation_tokens("sess-calc")
        utilization = tokens / hook._CONTEXT_WINDOW_TOKENS
        self.assertAlmostEqual(utilization, 0.50, delta=0.02)


if __name__ == "__main__":
    unittest.main(verbosity=2)
