#!/usr/bin/env python3
"""Unit tests for ben_thread_state — orchestrator-side spawn/reuse policy."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ben_thread_state as bts  # noqa: E402


class _IsolatedSession:
    """Context manager that points hook_utils.session_state at a temp file
    so each test gets a clean slate without touching the user's real state."""

    def __init__(self):
        self.tmpdir = tempfile.mkdtemp(prefix="bts_test_")
        self.session_id = f"bts_test_{int(time.time()*1000)}"
        # Patch TEMP env so hook_utils.session_state_path lands here.
        self._old_temp = os.environ.get("TEMP")
        os.environ["TEMP"] = self.tmpdir

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self._old_temp is None:
            os.environ.pop("TEMP", None)
        else:
            os.environ["TEMP"] = self._old_temp


class BenThreadStateTests(unittest.TestCase):

    def test_first_call_returns_spawn_mode(self):
        with _IsolatedSession() as s:
            r = bts.get_or_spawn("survey something", session_id=s.session_id)
            self.assertEqual(r["mode"], "spawn")
            self.assertIsNone(r["agent_id"])
            self.assertEqual(r["reuse_count"], 0)
            self.assertFalse(r["should_handoff"])

    def test_after_record_spawn_returns_reuse_mode(self):
        with _IsolatedSession() as s:
            bts.record_spawn("agent_abc123", session_id=s.session_id)
            r = bts.get_or_spawn("follow-up task", session_id=s.session_id)
            self.assertEqual(r["mode"], "reuse")
            self.assertEqual(r["agent_id"], "agent_abc123")
            self.assertEqual(r["reuse_count"], 0)

    def test_record_reuse_increments_count(self):
        with _IsolatedSession() as s:
            bts.record_spawn("agent_xyz", session_id=s.session_id)
            for i in range(3):
                bts.record_reuse(session_id=s.session_id)
            r = bts.get_or_spawn("more work", session_id=s.session_id)
            self.assertEqual(r["mode"], "reuse")
            self.assertEqual(r["reuse_count"], 3)

    def test_at_max_reuses_returns_spawn_after_handoff(self):
        with _IsolatedSession() as s:
            bts.record_spawn("agent_capped", session_id=s.session_id)
            for _ in range(bts.MAX_REUSES):
                bts.record_reuse(session_id=s.session_id)
            r = bts.get_or_spawn("triggers handoff", session_id=s.session_id)
            self.assertEqual(r["mode"], "spawn_after_handoff")
            self.assertEqual(r["agent_id"], "agent_capped")
            self.assertTrue(r["should_handoff"])
            self.assertEqual(r["reuse_count"], bts.MAX_REUSES)

    def test_invalidate_drops_agent_id(self):
        with _IsolatedSession() as s:
            bts.record_spawn("agent_to_drop", session_id=s.session_id)
            bts.invalidate(reason="domain shift", session_id=s.session_id)
            r = bts.get_or_spawn("new domain", session_id=s.session_id)
            self.assertEqual(r["mode"], "spawn")
            self.assertIsNone(r["agent_id"])

    def test_stale_agent_id_treated_as_spawn(self):
        with _IsolatedSession() as s:
            # Manually plant a stale agent_id with old spawned_ts.
            from hook_utils import load_session_state, save_session_state
            st = load_session_state("", s.session_id) or {}
            st["ben_agent_id"] = "agent_ancient"
            st["ben_agent_spawned_ts"] = time.time() - bts.MAX_AGENT_AGE_SECONDS - 60
            st["ben_reuse_count"] = 2
            save_session_state(st, "", s.session_id)
            r = bts.get_or_spawn("now", session_id=s.session_id)
            self.assertEqual(r["mode"], "spawn")
            self.assertIsNone(r["agent_id"])

    def test_status_reports_live_state(self):
        with _IsolatedSession() as s:
            bts.record_spawn("agent_status_test", session_id=s.session_id)
            bts.record_reuse(session_id=s.session_id)
            st = bts.status(session_id=s.session_id)
            self.assertEqual(st["agent_id"], "agent_status_test")
            self.assertEqual(st["reuse_count"], 1)
            self.assertTrue(st["live"])
            self.assertIsNotNone(st["age_seconds"])
            self.assertLess(st["age_seconds"], 5)

    def test_record_spawn_resets_reuse_count(self):
        with _IsolatedSession() as s:
            bts.record_spawn("agent_first", session_id=s.session_id)
            for _ in range(5):
                bts.record_reuse(session_id=s.session_id)
            # Now spawn fresh; counter should reset.
            bts.record_spawn("agent_second", session_id=s.session_id)
            r = bts.get_or_spawn("after fresh spawn", session_id=s.session_id)
            self.assertEqual(r["mode"], "reuse")
            self.assertEqual(r["agent_id"], "agent_second")
            self.assertEqual(r["reuse_count"], 0)

    def test_empty_agent_id_is_noop(self):
        with _IsolatedSession() as s:
            bts.record_spawn("", session_id=s.session_id)  # no-op
            r = bts.get_or_spawn("anything", session_id=s.session_id)
            self.assertEqual(r["mode"], "spawn")

    def test_record_reuse_without_prior_spawn_is_noop(self):
        with _IsolatedSession() as s:
            bts.record_reuse(session_id=s.session_id)  # should not crash
            r = bts.get_or_spawn("next", session_id=s.session_id)
            self.assertEqual(r["mode"], "spawn")
            self.assertEqual(r["reuse_count"], 0)


if __name__ == "__main__":
    unittest.main()
