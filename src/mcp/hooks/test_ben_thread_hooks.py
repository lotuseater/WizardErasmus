#!/usr/bin/env python3
"""Tests for ben_thread_record_hook + ben_thread_reuse_guard_hook."""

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
sys.path.insert(0, os.path.dirname(HERE))  # src/mcp/

import ben_thread_record_hook as record_hook  # noqa: E402
import ben_thread_reuse_guard_hook as guard_hook  # noqa: E402


def _run_hook(module, event: dict, env: dict | None = None,
              fake_state: dict | None = None) -> tuple[int, dict | None, dict]:
    """Run the hook's main() with stubbed hook_utils + ben_thread_state."""
    raw = json.dumps(event)
    state_capture: dict = {"state": dict(fake_state or {})}

    def _load(cwd: str = "", session_id: str = "") -> dict:
        return state_capture["state"]

    def _save(state: dict, cwd: str = "", session_id: str = "") -> None:
        state_capture["state"] = dict(state)

    fake_hook_utils = mock.MagicMock()
    fake_hook_utils.load_session_state = _load
    fake_hook_utils.save_session_state = _save

    # Real ben_thread_state but with our stubbed hook_utils so writes go
    # to state_capture instead of disk.
    orig_hook_utils = sys.modules.get("hook_utils")
    sys.modules["hook_utils"] = fake_hook_utils
    try:
        # Force ben_thread_state to re-resolve hook_utils.
        sys.modules.pop("ben_thread_state", None)
        with mock.patch.dict(os.environ, env or {}, clear=False):
            with mock.patch("sys.stdin", io.StringIO(raw)):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = module.main()
                out_text = buf.getvalue().strip()
    finally:
        if orig_hook_utils is not None:
            sys.modules["hook_utils"] = orig_hook_utils
        else:
            sys.modules.pop("hook_utils", None)

    parsed = json.loads(out_text) if out_text else None
    return rc, parsed, state_capture["state"]


# -----------------------------------------------------------------------------
# RecordHook tests
# -----------------------------------------------------------------------------


class RecordHookAgentSpawnTests(unittest.TestCase):
    def test_records_ben_agent_id_from_response_text(self) -> None:
        event = {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "ben", "description": "x"},
            "tool_response": (
                "Some text from the agent...\n"
                "(use SendMessage with id deadbeefcafe to continue this agent)"
            ),
            "cwd": "C:/test",
            "session_id": "test_sess",
        }
        rc, _out, state = _run_hook(record_hook, event)
        self.assertEqual(rc, 0)
        self.assertEqual(state.get("ben_agent_id"), "deadbeefcafe")
        self.assertGreater(state.get("ben_agent_spawned_ts", 0), 0)
        self.assertEqual(state.get("ben_reuse_count"), 0)

    def test_ignores_non_ben_agents(self) -> None:
        event = {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "Explore"},
            "tool_response": "(use SendMessage with id abc123 to continue)",
            "cwd": "C:/test",
            "session_id": "s",
        }
        rc, _out, state = _run_hook(record_hook, event)
        self.assertEqual(rc, 0)
        self.assertNotIn("ben_agent_id", state)

    def test_off_mode_silent(self) -> None:
        event = {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "ben"},
            "tool_response": "(use SendMessage with id abc123 to continue)",
            "cwd": "C:/test",
            "session_id": "s",
        }
        rc, _out, state = _run_hook(record_hook, event,
                                    env={"WIZARD_BEN_THREAD_RECORD_MODE": "off"})
        self.assertEqual(rc, 0)
        self.assertNotIn("ben_agent_id", state)

    def test_response_without_agent_id_is_noop(self) -> None:
        event = {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "ben"},
            "tool_response": "Ben finished his work and produced a report.",
            "cwd": "C:/test",
            "session_id": "s",
        }
        rc, _out, state = _run_hook(record_hook, event)
        self.assertEqual(rc, 0)
        self.assertNotIn("ben_agent_id", state)

    def test_response_as_list_format(self) -> None:
        event = {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "ben"},
            "tool_response": [
                {"type": "text",
                 "text": "result\n(use SendMessage with id ff00aa11 to continue this agent)"}
            ],
            "cwd": "C:/test",
            "session_id": "s",
        }
        rc, _out, state = _run_hook(record_hook, event)
        self.assertEqual(state.get("ben_agent_id"), "ff00aa11")


class RecordHookSendMessageReuseTests(unittest.TestCase):
    def test_sendmessage_to_ben_increments_reuse_count(self) -> None:
        event = {
            "tool_name": "SendMessage",
            "tool_input": {"to": "deadbeefcafe", "prompt": "follow-up"},
            "tool_response": "ok",
            "cwd": "C:/test",
            "session_id": "s",
        }
        prior_state = {
            "ben_agent_id": "deadbeefcafe",
            "ben_agent_spawned_ts": time.time(),
            "ben_reuse_count": 2,
        }
        _rc, _out, state = _run_hook(record_hook, event,
                                     fake_state=prior_state)
        self.assertEqual(state["ben_reuse_count"], 3)

    def test_sendmessage_to_other_agent_no_op(self) -> None:
        event = {
            "tool_name": "SendMessage",
            "tool_input": {"to": "different_id", "prompt": "x"},
            "tool_response": "ok",
            "cwd": "C:/test",
            "session_id": "s",
        }
        prior_state = {
            "ben_agent_id": "deadbeefcafe",
            "ben_agent_spawned_ts": time.time(),
            "ben_reuse_count": 2,
        }
        _rc, _out, state = _run_hook(record_hook, event,
                                     fake_state=prior_state)
        self.assertEqual(state["ben_reuse_count"], 2)


# -----------------------------------------------------------------------------
# GuardHook tests
# -----------------------------------------------------------------------------


class GuardHookTests(unittest.TestCase):
    def _ben_event(self) -> dict:
        return {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "ben",
                           "description": "survey x",
                           "prompt": "look at file"},
            "cwd": "C:/test",
            "session_id": "s",
        }

    def test_no_warm_thread_passes_through(self) -> None:
        rc, out, _state = _run_hook(guard_hook, self._ben_event(),
                                    fake_state={})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_warm_thread_denies_fresh_spawn(self) -> None:
        # Explicit deny mode (default changed to hint on 2026-05-12 because
        # SendMessage is not exposed in current Claude Code builds —
        # denying without an available alternative deadlocks the orch).
        prior = {
            "ben_agent_id": "warmid123",
            "ben_agent_spawned_ts": time.time(),
            "ben_reuse_count": 3,
        }
        rc, out, _state = _run_hook(guard_hook, self._ben_event(),
                                    env={"WIZARD_BEN_REUSE_GUARD_MODE": "deny"},
                                    fake_state=prior)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        decision = out["hookSpecificOutput"]["permissionDecision"]
        self.assertEqual(decision, "deny")
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("warmid123", reason)
        self.assertIn("SendMessage", reason)

    def test_default_mode_is_hint_not_deny(self) -> None:
        """Regression lock: default must be hint until SendMessage is
        confirmed available in the Claude Code build."""
        prior = {
            "ben_agent_id": "warmid",
            "ben_agent_spawned_ts": time.time(),
            "ben_reuse_count": 1,
        }
        rc, out, _state = _run_hook(guard_hook, self._ben_event(),
                                    fake_state=prior)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertIn("additionalContext", out["hookSpecificOutput"])
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])

    def test_stale_thread_passes_through(self) -> None:
        prior = {
            "ben_agent_id": "oldid",
            "ben_agent_spawned_ts": time.time() - 60 * 60,  # 1 hour old
            "ben_reuse_count": 0,
        }
        rc, out, _state = _run_hook(guard_hook, self._ben_event(),
                                    fake_state=prior)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_cap_reached_passes_through(self) -> None:
        # 10 reuses → handoff path should run, not a deny.
        prior = {
            "ben_agent_id": "id",
            "ben_agent_spawned_ts": time.time(),
            "ben_reuse_count": 10,
        }
        rc, out, _state = _run_hook(guard_hook, self._ben_event(),
                                    fake_state=prior)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_off_mode_silent(self) -> None:
        prior = {
            "ben_agent_id": "id",
            "ben_agent_spawned_ts": time.time(),
            "ben_reuse_count": 1,
        }
        rc, out, _state = _run_hook(guard_hook, self._ben_event(),
                                    env={"WIZARD_BEN_REUSE_GUARD_MODE": "off"},
                                    fake_state=prior)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_hint_mode_emits_additional_context(self) -> None:
        prior = {
            "ben_agent_id": "id",
            "ben_agent_spawned_ts": time.time(),
            "ben_reuse_count": 1,
        }
        rc, out, _state = _run_hook(guard_hook, self._ben_event(),
                                    env={"WIZARD_BEN_REUSE_GUARD_MODE": "hint"},
                                    fake_state=prior)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertIn("additionalContext", out["hookSpecificOutput"])
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])

    def test_non_ben_agent_passes_through(self) -> None:
        evt = {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "general-purpose"},
            "cwd": "C:/test",
            "session_id": "s",
        }
        prior = {
            "ben_agent_id": "id",
            "ben_agent_spawned_ts": time.time(),
            "ben_reuse_count": 1,
        }
        rc, out, _state = _run_hook(guard_hook, evt, fake_state=prior)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)


if __name__ == "__main__":
    unittest.main()
