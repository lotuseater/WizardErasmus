#!/usr/bin/env python3
"""Tests for the ``loop_mode.is_loop_mode`` helper."""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import loop_mode  # noqa: E402


class EnvSignalTests(unittest.TestCase):
    def setUp(self) -> None:
        for key in ("WIZARD_LOOP_MODE", "CLAUDE_LOOP_ACTIVE"):
            os.environ.pop(key, None)

    def test_no_env_no_loop(self) -> None:
        self.assertFalse(loop_mode._env_loop_mode())

    def test_wizard_env_truthy(self) -> None:
        with mock.patch.dict(os.environ, {"WIZARD_LOOP_MODE": "1"}):
            self.assertTrue(loop_mode._env_loop_mode())

    def test_claude_env_truthy(self) -> None:
        with mock.patch.dict(os.environ, {"CLAUDE_LOOP_ACTIVE": "yes"}):
            self.assertTrue(loop_mode._env_loop_mode())

    def test_falsy_value_doesnt_trigger(self) -> None:
        with mock.patch.dict(os.environ, {"WIZARD_LOOP_MODE": "0"}):
            self.assertFalse(loop_mode._env_loop_mode())


class MarkerFileTests(unittest.TestCase):
    def setUp(self) -> None:
        # Use a tmpdir for marker; patch Path.home to point there.
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="loop_mode_test_")
        # We can't easily redirect Path.home; instead patch the helper's
        # constant search location. Easier: patch Path.home to our tmp.
        self._home_patch = mock.patch.object(
            loop_mode, "Path",
            new=type("P", (), {
                "home": staticmethod(lambda: Path(self.tmp)),
            })
        )
        # Easier: mock Path.home() at the module level via mock.patch.
        self._home_real = Path.home
        Path.home = staticmethod(lambda: Path(self.tmp))  # type: ignore

    def tearDown(self) -> None:
        Path.home = self._home_real  # type: ignore
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_no_marker_no_loop(self) -> None:
        self.assertFalse(loop_mode._marker_loop_mode())

    def test_fresh_marker_is_loop(self) -> None:
        cache = Path(self.tmp) / ".claude" / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "loop_active.json").write_text(
            json.dumps({"ts": time.time()}), encoding="utf-8"
        )
        self.assertTrue(loop_mode._marker_loop_mode())

    def test_stale_marker_is_not_loop(self) -> None:
        cache = Path(self.tmp) / ".claude" / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "loop_active.json").write_text(
            json.dumps({"ts": time.time() - 60 * 60}), encoding="utf-8"
        )
        self.assertFalse(loop_mode._marker_loop_mode())

    def test_malformed_marker_not_loop(self) -> None:
        cache = Path(self.tmp) / ".claude" / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "loop_active.json").write_text("not-json", encoding="utf-8")
        self.assertFalse(loop_mode._marker_loop_mode())

    def test_mark_loop_active_writes_file(self) -> None:
        loop_mode.mark_loop_active(now=12345.6)
        path = Path(self.tmp) / ".claude" / "cache" / "loop_active.json"
        self.assertTrue(path.exists())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["ts"], 12345.6)


class HeuristicTests(unittest.TestCase):
    def test_no_state_no_loop(self) -> None:
        self.assertFalse(loop_mode._heuristic_loop_mode(None))
        self.assertFalse(loop_mode._heuristic_loop_mode({}))

    def test_single_continuation_not_loop(self) -> None:
        # 1 continuation out of 3 — not enough.
        state = {"recent_prompts": ["fix the bug", "go on", "what about X?"]}
        self.assertFalse(loop_mode._heuristic_loop_mode(state))

    def test_two_continuations_is_loop(self) -> None:
        state = {"recent_prompts": ["fix the bug", "go on", "continue"]}
        self.assertTrue(loop_mode._heuristic_loop_mode(state))

    def test_three_continuations_is_loop(self) -> None:
        state = {"recent_prompts": ["go on", "continue", "proceed"]}
        self.assertTrue(loop_mode._heuristic_loop_mode(state))

    def test_slash_loop_counts(self) -> None:
        state = {"recent_prompts": ["/loop something", "go on"]}
        self.assertTrue(loop_mode._heuristic_loop_mode(state))

    def test_only_recent_three_count(self) -> None:
        # Older prompts are continuations but last 3 aren't.
        state = {"recent_prompts": [
            "go on", "continue", "proceed",
            "fix the bug", "implement Y", "test Z",
        ]}
        self.assertFalse(loop_mode._heuristic_loop_mode(state))


class IsLoopModeTests(unittest.TestCase):
    """Top-level ``is_loop_mode`` integration."""

    def setUp(self) -> None:
        for key in ("WIZARD_LOOP_MODE", "CLAUDE_LOOP_ACTIVE"):
            os.environ.pop(key, None)
        # Don't accidentally pick up a real marker file.
        self._marker_patch = mock.patch.object(
            loop_mode, "_marker_loop_mode", return_value=False
        )
        self._marker_patch.start()

    def tearDown(self) -> None:
        self._marker_patch.stop()

    def test_default_no_loop(self) -> None:
        self.assertFalse(loop_mode.is_loop_mode())

    def test_env_triggers(self) -> None:
        with mock.patch.dict(os.environ, {"WIZARD_LOOP_MODE": "1"}):
            self.assertTrue(loop_mode.is_loop_mode())

    def test_state_heuristic_triggers(self) -> None:
        state = {"recent_prompts": ["go on", "continue"]}
        self.assertTrue(loop_mode.is_loop_mode(state))

    def test_state_no_match_no_loop(self) -> None:
        state = {"recent_prompts": ["fix bug", "implement feature"]}
        self.assertFalse(loop_mode.is_loop_mode(state))


if __name__ == "__main__":
    unittest.main()
