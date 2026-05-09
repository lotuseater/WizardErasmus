#!/usr/bin/env python3
"""Unit tests for smart_tool_autorun_hook."""

from __future__ import annotations

import io
import json
import os
import sys
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import smart_tool_autorun_hook as hook  # noqa: E402


class _FakeMove:
    def __init__(self, kind, payload, confidence, reason):
        self.kind = kind
        self.payload = payload
        self.confidence = confidence
        self.reason = reason


class _FakeBundle:
    def __init__(self, moves):
        self.moves = moves


def _run(event: dict, env: dict | None = None,
         predictions=None, memories=None,
         autorun_recent: bool = False,
         predict_raises: bool = False,
         recall_raises: bool = False,
         loop_active: bool = False) -> tuple[int, dict | None, dict]:
    """Run main() with stubs for move_predictor / wizard_db / hook_utils."""
    raw = json.dumps(event)
    state_capture: dict = {}

    def fake_predict(cwd, prompt, **_kw):
        if predict_raises:
            raise RuntimeError("predict boom")
        return _FakeBundle(predictions or [])

    def fake_recall(query=None, max_results=10, **_kw):
        if recall_raises:
            raise RuntimeError("recall boom")
        return memories or []

    def fake_load(cwd="", session_id=""):
        if autorun_recent:
            return {"smart_tool_autorun_last": time.time() - 30}
        return {}

    def fake_save(state, cwd="", session_id=""):
        state_capture["state"] = dict(state)
        state_capture["cwd"] = cwd
        state_capture["session_id"] = session_id

    fake_move_predictor = mock.MagicMock()
    fake_move_predictor.predict = fake_predict
    fake_wizard_db = mock.MagicMock()
    fake_wizard_db.recall_memories = fake_recall
    fake_hook_utils = mock.MagicMock()
    fake_hook_utils.load_session_state = fake_load
    fake_hook_utils.save_session_state = fake_save

    # Stub out loop_mode so tests don't trip on a real marker file the
    # developer might have on disk during local testing.
    fake_loop_mode = mock.MagicMock()
    fake_loop_mode.is_loop_mode = mock.MagicMock(return_value=loop_active)

    patches = {
        "move_predictor": fake_move_predictor,
        "wizard_db": fake_wizard_db,
        "hook_utils": fake_hook_utils,
        "loop_mode": fake_loop_mode,
    }
    with mock.patch.dict(os.environ, env or {}, clear=False):
        with mock.patch.object(hook, "move_predictor", fake_move_predictor):
            with mock.patch.object(hook, "wizard_db", fake_wizard_db):
                with mock.patch.dict(sys.modules, patches):
                    with mock.patch("sys.stdin", io.StringIO(raw)):
                        buf = io.StringIO()
                        with redirect_stdout(buf):
                            rc = hook.main()
                        out = buf.getvalue().strip()
    parsed = json.loads(out) if out else None
    return rc, parsed, state_capture


CWD = r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus"


def _evt(prompt: str = "look through the team workflow controller and report main entry points", session_id: str = "test_session"):
    return {"prompt": prompt, "cwd": CWD, "session_id": session_id}


class SmartToolAutorunHookTests(unittest.TestCase):
    def test_off_mode_silent(self):
        rc, out, _ = _run(_evt(), env={"WIZARD_SMART_AUTORUN_MODE": "off"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_trivial_prompt_skipped(self):
        rc, out, _ = _run(_evt(prompt="ok"), env={"WIZARD_SMART_AUTORUN_MODE": "inject"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_slash_command_skipped(self):
        rc, out, _ = _run(_evt(prompt="/loop survey the codebase"),
                           env={"WIZARD_SMART_AUTORUN_MODE": "inject"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_predictions_emitted_in_block(self):
        preds = [
            _FakeMove("read", {"file_path": "CLAUDE.md"}, 0.95, "project baseline"),
            _FakeMove("read", {"file_path": "src/main.cpp"}, 0.86, "current entry point"),
        ]
        rc, out, state = _run(_evt(), predictions=preds)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        ctx = out["additionalContext"]
        self.assertIn("orchestrator-preflight", ctx)
        self.assertIn("CLAUDE.md", ctx)
        self.assertIn("src/main.cpp", ctx)
        # State should record prerequisites.
        self.assertIn("first_moves_predict", state["state"])
        self.assertIn("recall_memories", state["state"])
        self.assertIn("smart_tool_autorun_last", state["state"])

    def test_memories_emitted_in_block(self):
        mems = [
            {"title": "Anti-pattern: Cargo-cult fix", "content": "Copy without understanding leads to recurrence."},
            {"title": "Tool: error_diagnosis", "content": "analyzes error text with memory search"},
        ]
        rc, out, _ = _run(_evt(), memories=mems)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        ctx = out["additionalContext"]
        self.assertIn("Anti-pattern: Cargo-cult fix", ctx)
        self.assertIn("error_diagnosis", ctx)

    def test_dedup_skips_when_recent(self):
        rc, out, _ = _run(_evt(), predictions=[_FakeMove("read", {"file_path": "x"}, 0.9, "")],
                           autorun_recent=True)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_fail_open_on_predict_exception(self):
        rc, out, _ = _run(_evt(),
                           predict_raises=True,
                           memories=[{"title": "x", "content": "y"}])
        self.assertEqual(rc, 0)
        # Memory still surfaces; predictions list is empty but block still emitted
        # because we have at least one signal.
        self.assertIsNotNone(out)
        ctx = out["additionalContext"]
        self.assertIn("no predictions", ctx)
        self.assertIn("title", ctx) if "title" in ctx else self.assertIn("x", ctx)

    def test_fail_open_on_recall_exception(self):
        rc, out, _ = _run(_evt(),
                           predictions=[_FakeMove("read", {"file_path": "x"}, 0.9, "")],
                           recall_raises=True)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        ctx = out["additionalContext"]
        self.assertIn("no memories matched", ctx)

    def test_no_signals_records_dedup(self):
        rc, out, state = _run(_evt(),
                               predictions=[],
                               memories=[])
        self.assertEqual(rc, 0)
        self.assertIsNone(out)
        # State should still be written so we dedup next turn.
        self.assertIn("smart_tool_autorun_last", state.get("state", {}))

    def test_garbage_stdin_fails_open(self):
        with mock.patch("sys.stdin", io.StringIO("not-json")):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = hook.main()
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "")

    def test_loop_mode_emits_banner_even_with_no_signals(self):
        rc, out, state = _run(_evt(), predictions=[], memories=[],
                              loop_active=True)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertIn("LOOP-MODE ACTIVE", out["additionalContext"])
        self.assertIn("ben", out["additionalContext"].lower())

    def test_loop_mode_banner_in_normal_emission(self):
        preds = [_FakeMove("read", {"file_path": "CLAUDE.md"}, 0.9, "")]
        rc, out, _ = _run(_evt(), predictions=preds, loop_active=True)
        self.assertEqual(rc, 0)
        self.assertIn("LOOP-MODE ACTIVE", out["additionalContext"])
        self.assertIn("CLAUDE.md", out["additionalContext"])

    def test_no_loop_no_banner(self):
        preds = [_FakeMove("read", {"file_path": "CLAUDE.md"}, 0.9, "")]
        rc, out, _ = _run(_evt(), predictions=preds, loop_active=False)
        self.assertEqual(rc, 0)
        self.assertNotIn("LOOP-MODE ACTIVE", out["additionalContext"])


if __name__ == "__main__":
    unittest.main()
