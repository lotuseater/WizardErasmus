#!/usr/bin/env python3
"""Unit tests for ``claude_auto_compact_dispatcher``.

Covers cooldown logic, active-refactor guard, env kill-switch, dispatch
channel fallback, and state mutation. Mocks the delivery channels so tests
don't try to actually open named pipes or invoke pwsh injection."""

from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import claude_auto_compact_dispatcher as dispatcher  # noqa: E402


class CooldownTests(unittest.TestCase):
    def setUp(self) -> None:
        # Make sure env kill-switches aren't leaking from other tests / shells.
        for key in ("WIZARD_AUTO_COMPACT_DISABLE", "WIZARD_AUTO_COMPACT_FORCE"):
            os.environ.pop(key, None)

    def test_cooldown_satisfied_on_empty_state(self) -> None:
        self.assertTrue(dispatcher._cooldown_satisfied({}, current_turn=5,
                                                       now=1000.0))

    def test_cooldown_blocked_within_turn_window(self) -> None:
        state = {"auto_compact_last_ts": 0,
                 "auto_compact_last_turn": 7}
        self.assertFalse(dispatcher._cooldown_satisfied(state,
                                                       current_turn=10,
                                                       now=1_000_000.0))

    def test_cooldown_blocked_within_seconds_window(self) -> None:
        state = {"auto_compact_last_ts": 999_500.0,
                 "auto_compact_last_turn": 0}
        # Same time window (only 200s elapsed) but turns don't matter
        # because the 5-min seconds rule also applies.
        self.assertFalse(dispatcher._cooldown_satisfied(state,
                                                       current_turn=20,
                                                       now=999_700.0))

    def test_cooldown_satisfied_after_both_windows(self) -> None:
        state = {"auto_compact_last_ts": 100.0,
                 "auto_compact_last_turn": 0}
        self.assertTrue(dispatcher._cooldown_satisfied(state,
                                                      current_turn=15,
                                                      now=2_000.0))

    def test_force_bypass_overrides_cooldown(self) -> None:
        state = {"auto_compact_last_ts": time.time(),
                 "auto_compact_last_turn": 99}
        with mock.patch.dict(os.environ, {"WIZARD_AUTO_COMPACT_FORCE": "1"}):
            self.assertTrue(dispatcher._cooldown_satisfied(state,
                                                          current_turn=99,
                                                          now=time.time()))


class ActiveRefactorGuardTests(unittest.TestCase):
    def test_no_recent_edits_not_a_refactor(self) -> None:
        self.assertFalse(dispatcher._is_active_refactor({}))

    def test_two_edits_same_file_not_yet(self) -> None:
        self.assertFalse(
            dispatcher._is_active_refactor({"recent_edit_paths": ["a.py", "a.py"]})
        )

    def test_three_edits_same_file_is_refactor(self) -> None:
        self.assertTrue(
            dispatcher._is_active_refactor(
                {"recent_edit_paths": ["a.py", "a.py", "a.py"]}
            )
        )

    def test_three_edits_mixed_files_not_refactor(self) -> None:
        self.assertFalse(
            dispatcher._is_active_refactor(
                {"recent_edit_paths": ["a.py", "b.py", "a.py"]}
            )
        )

    def test_only_last_three_count(self) -> None:
        # Older edits diverse, last three same — counts as refactor.
        self.assertTrue(
            dispatcher._is_active_refactor(
                {"recent_edit_paths": ["x.py", "y.py", "z.py",
                                       "a.py", "a.py", "a.py"]}
            )
        )


class RecordDispatchTests(unittest.TestCase):
    def test_first_dispatch_initialises_count(self) -> None:
        state: dict = {}
        dispatcher._record_dispatch(state, current_turn=5, now=1000.0)
        self.assertEqual(state["auto_compact_count"], 1)
        self.assertEqual(state["auto_compact_last_turn"], 5)
        self.assertEqual(state["auto_compact_last_ts"], 1000.0)

    def test_subsequent_dispatch_increments(self) -> None:
        state = {"auto_compact_count": 2}
        dispatcher._record_dispatch(state, current_turn=20, now=2000.0)
        self.assertEqual(state["auto_compact_count"], 3)
        self.assertEqual(state["auto_compact_last_turn"], 20)


class DispatchEntryPointTests(unittest.TestCase):
    """End-to-end tests for ``maybe_dispatch_compact`` with channels mocked."""

    def setUp(self) -> None:
        for key in ("WIZARD_AUTO_COMPACT_DISABLE", "WIZARD_AUTO_COMPACT_FORCE"):
            os.environ.pop(key, None)
        # Default: both delivery channels return False (no managed terminal).
        self._pwsh_patch = mock.patch.object(
            dispatcher, "_try_pwsh_injector", return_value=False,
        )
        self._pipe_patch = mock.patch.object(
            dispatcher, "_try_control_pipe", return_value=False,
        )
        self._marker_patch = mock.patch.object(
            dispatcher, "_write_marker_file", return_value=None,
        )
        # Stub out hook_utils so tests don't touch real session_state files.
        self._state_load_patch = mock.patch.object(
            dispatcher, "__dict__",
            wraps=dispatcher.__dict__,
        )
        self._pwsh_mock = self._pwsh_patch.start()
        self._pipe_mock = self._pipe_patch.start()
        self._marker_mock = self._marker_patch.start()

        # Replace hook_utils import inside maybe_dispatch_compact via a
        # fake module installed in sys.modules.
        self._fake_state: dict = {}

        def _load(cwd: str = "", session_id: str = "") -> dict:
            return self._fake_state

        def _save(state: dict, cwd: str = "", session_id: str = "") -> None:
            self._fake_state = dict(state)

        fake_hook_utils = mock.MagicMock()
        fake_hook_utils.load_session_state = _load
        fake_hook_utils.save_session_state = _save
        # Stash any previously-imported real hook_utils so tearDown can
        # restore it; without this, sibling test files that imported
        # hook_utils earlier in the same pytest process see our stub for
        # the rest of the run (order-dependent failures).
        self._orig_hook_utils = sys.modules.get("hook_utils")
        sys.modules["hook_utils"] = fake_hook_utils

    def tearDown(self) -> None:
        self._pwsh_patch.stop()
        self._pipe_patch.stop()
        self._marker_patch.stop()
        if self._orig_hook_utils is not None:
            sys.modules["hook_utils"] = self._orig_hook_utils
        else:
            sys.modules.pop("hook_utils", None)

    def test_disabled_env_short_circuits(self) -> None:
        with mock.patch.dict(os.environ, {"WIZARD_AUTO_COMPACT_DISABLE": "1"}):
            result = dispatcher.maybe_dispatch_compact(
                "git_commit", current_turn=10, now=1000.0,
            )
        self.assertEqual(result["status"], "disabled")
        self._pwsh_mock.assert_not_called()
        self._pipe_mock.assert_not_called()

    def test_no_terminal_reachable_skips(self) -> None:
        # Both channels return False (default).
        result = dispatcher.maybe_dispatch_compact(
            "git_commit", current_turn=15, now=2000.0,
        )
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "no_terminal")
        self.assertIsNone(result["channel"])
        # Marker file STILL written for telemetry.
        self._marker_mock.assert_called_once()

    def test_pwsh_channel_succeeds(self) -> None:
        self._pwsh_mock.return_value = True
        result = dispatcher.maybe_dispatch_compact(
            "git_commit", current_turn=15, now=2000.0,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["channel"], "pwsh")
        self.assertEqual(result["reason"], "git_commit")
        # State should now record the dispatch.
        self.assertEqual(self._fake_state["auto_compact_count"], 1)
        self.assertEqual(self._fake_state["auto_compact_last_turn"], 15)

    def test_pipe_channel_used_when_pwsh_fails(self) -> None:
        self._pwsh_mock.return_value = False
        self._pipe_mock.return_value = True
        result = dispatcher.maybe_dispatch_compact(
            "test_pass", current_turn=22, now=3000.0,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["channel"], "pipe")

    def test_cooldown_blocks_repeated_dispatch(self) -> None:
        self._pwsh_mock.return_value = True
        # First dispatch succeeds.
        dispatcher.maybe_dispatch_compact("commit_a",
                                          current_turn=15, now=2000.0)
        # Second dispatch within cooldown window should skip.
        result = dispatcher.maybe_dispatch_compact(
            "commit_b", current_turn=18, now=2050.0,
        )
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "cooldown")

    def test_active_refactor_blocks_dispatch(self) -> None:
        self._pwsh_mock.return_value = True
        self._fake_state = {
            "recent_edit_paths": ["foo.py", "foo.py", "foo.py"],
        }
        result = dispatcher.maybe_dispatch_compact(
            "git_commit", current_turn=15, now=2000.0,
        )
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "active_refactor")
        self._pwsh_mock.assert_not_called()

    def test_force_bypasses_cooldown(self) -> None:
        self._pwsh_mock.return_value = True
        # Set state mid-cooldown.
        self._fake_state = {
            "auto_compact_last_ts": time.time(),
            "auto_compact_last_turn": 99,
            "auto_compact_count": 2,
        }
        with mock.patch.dict(os.environ, {"WIZARD_AUTO_COMPACT_FORCE": "1"}):
            result = dispatcher.maybe_dispatch_compact(
                "manual", current_turn=99, now=time.time(),
            )
        self.assertEqual(result["status"], "ok")

    def test_marker_written_even_on_skip(self) -> None:
        # No terminal reachable → still writes marker for telemetry.
        result = dispatcher.maybe_dispatch_compact(
            "git_commit", current_turn=15, now=2000.0,
        )
        self.assertEqual(result["status"], "skipped")
        self._marker_mock.assert_called_once()

    def test_count_increments_across_dispatches(self) -> None:
        self._pwsh_mock.return_value = True
        # First dispatch.
        r1 = dispatcher.maybe_dispatch_compact(
            "commit_a", current_turn=15, now=1000.0,
        )
        # Wait past cooldown.
        r2 = dispatcher.maybe_dispatch_compact(
            "commit_b", current_turn=30, now=2000.0,
        )
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r2["status"], "ok")
        self.assertEqual(r2["count"], 2)

    def test_marker_records_channel_attempts(self) -> None:
        """The enhanced marker file should include per-channel attempt info."""
        # Pwsh fails, pipe succeeds → marker should record both.
        self._pwsh_mock.return_value = False
        self._pipe_mock.return_value = True
        dispatcher.maybe_dispatch_compact(
            "test_pass", current_turn=15, now=2000.0,
        )
        self._marker_mock.assert_called_once()
        # Inspect the kwargs passed to _write_marker_file.
        _args, kwargs = self._marker_mock.call_args
        self.assertEqual(kwargs.get("channel"), "pipe")
        attempts = kwargs.get("channel_attempts") or {}
        self.assertEqual(attempts.get("pwsh"), False)
        self.assertEqual(attempts.get("pipe"), True)

    def test_marker_records_no_channel_when_both_fail(self) -> None:
        # Both channels return False → channel_attempts has both attempted.
        self._pwsh_mock.return_value = False
        self._pipe_mock.return_value = False
        dispatcher.maybe_dispatch_compact(
            "test_pass", current_turn=15, now=2000.0,
        )
        _args, kwargs = self._marker_mock.call_args
        self.assertIsNone(kwargs.get("channel"))
        attempts = kwargs.get("channel_attempts") or {}
        self.assertEqual(attempts.get("pwsh"), False)
        self.assertEqual(attempts.get("pipe"), False)


if __name__ == "__main__":
    unittest.main()
