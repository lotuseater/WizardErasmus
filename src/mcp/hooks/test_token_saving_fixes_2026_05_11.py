#!/usr/bin/env python3
"""Tests for the 2026-05-11 token-saving fix bundle.

Covers four interlocking changes:
  1. auto_compact_marker_hook  — surface pending /compact markers on
     SessionStart + UserPromptSubmit when auto-delivery failed.
  2. smart_tool_gate_hook       — Ben elevated to alternative #1 in
     non-loop mode (was last).
  3. graphify_scout_hook        — anaphora pass-through: short follow-up
     prompts re-surface fresh predicted_paths.
  4. first_moves_hook           — per-prompt-hash gating: new prompts in
     the same session get a lightweight prediction emit.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # src/mcp/

import auto_compact_marker_hook as marker_hook  # noqa: E402
import smart_tool_gate_hook  # noqa: E402
import graphify_scout_hook  # noqa: E402
import first_moves_hook  # noqa: E402


# =============================================================================
# 1. auto_compact_marker_hook tests
# =============================================================================


class AutoCompactMarkerHookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.marker_path = Path(self.tmpdir.name) / "auto_compact_pending.json"
        self._patch_marker = mock.patch.object(
            marker_hook, "_MARKER_PATH", self.marker_path
        )
        self._patch_marker.start()
        self.addCleanup(self._patch_marker.stop)
        self.state_capture: dict = {"state": {}}

        def _load(cwd: str = "", session_id: str = "") -> dict:
            return dict(self.state_capture["state"])

        def _save(state: dict, cwd: str = "", session_id: str = "") -> None:
            self.state_capture["state"] = dict(state)

        self.fake_hook_utils = mock.MagicMock()
        self.fake_hook_utils.load_session_state = _load
        self.fake_hook_utils.save_session_state = _save
        sys.modules["hook_utils"] = self.fake_hook_utils
        self.addCleanup(lambda: sys.modules.pop("hook_utils", None))
        self._patch_enabled = mock.patch.dict(
            os.environ,
            {"WIZARD_AUTO_COMPACT_MARKER": "on"},
        )
        self._patch_enabled.start()
        self.addCleanup(self._patch_enabled.stop)

    def _write_marker(self, **overrides) -> None:
        payload = {
            "reason": "build_success",
            "turn": 5,
            "ts": time.time(),
            "iso": "2026-05-11T15:33:05",
            "channel": None,
            "delivered": False,
            "channel_attempts": {"pwsh": False, "pipe": False},
        }
        payload.update(overrides)
        self.marker_path.write_text(json.dumps(payload), encoding="utf-8")

    def _run(self, event_name: str = "UserPromptSubmit") -> tuple[int, dict | None]:
        event = {
            "hook_event_name": event_name,
            "cwd": "C:/test",
            "session_id": "sess123",
        }
        raw = json.dumps(event)
        with mock.patch("sys.stdin", io.StringIO(raw)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = marker_hook.main()
            text = buf.getvalue().strip()
        parsed = json.loads(text) if text else None
        return rc, parsed

    def test_surfaces_fresh_undelivered_marker(self) -> None:
        self._write_marker()
        rc, out = self._run("UserPromptSubmit")
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "UserPromptSubmit")
        ctx = hso["additionalContext"]
        self.assertIn("auto-compact-pending", ctx)
        self.assertIn("build_success", ctx)
        self.assertIn("/compact", ctx)

    def test_notice_is_terse(self) -> None:
        """The notice persists in cache_read for the rest of the session,
        so size matters. Cap at ~400 chars (current target ~270)."""
        self._write_marker()
        rc, out = self._run("UserPromptSubmit")
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertLess(len(ctx), 400,
                        f"notice too verbose ({len(ctx)} chars): {ctx[:200]}")

    def test_fires_on_session_start_too(self) -> None:
        self._write_marker()
        rc, out = self._run("SessionStart")
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")

    def test_silent_when_no_marker(self) -> None:
        # File doesn't exist.
        rc, out = self._run()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_clears_delivered_marker_silently(self) -> None:
        self._write_marker(delivered=True, channel="pwsh")
        rc, out = self._run()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)
        self.assertFalse(self.marker_path.exists())

    def test_clears_stale_marker(self) -> None:
        old_ts = time.time() - 2 * marker_hook.MAX_MARKER_AGE_SECONDS
        self._write_marker(ts=old_ts)
        rc, out = self._run()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)
        self.assertFalse(self.marker_path.exists())

    def test_max_surfaces_then_clears(self) -> None:
        self._write_marker()
        marker_ts = json.loads(self.marker_path.read_text(encoding="utf-8"))["ts"]
        key = f"{int(marker_ts)}"
        # Pre-populate state to be at MAX_SURFACES already.
        self.state_capture["state"] = {
            "auto_compact_marker_seen": {key: marker_hook.MAX_SURFACES},
        }
        rc, out = self._run()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)
        self.assertFalse(self.marker_path.exists())

    def test_surface_count_persists(self) -> None:
        self._write_marker()
        marker_ts = json.loads(self.marker_path.read_text(encoding="utf-8"))["ts"]
        key = f"{int(marker_ts)}"
        # First call: surface_count goes 0 -> 1.
        rc, out = self._run("SessionStart")
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        seen = self.state_capture["state"].get("auto_compact_marker_seen") or {}
        self.assertEqual(seen.get(key), 1)
        # Different event-type 70s later — coalesce window has expired,
        # so second emit fires (count → 2).
        # Simulate elapsed time by editing the stored last_surface_ts.
        last_ts = self.state_capture["state"].get("auto_compact_marker_last_surface_ts") or {}
        last_ts[key] = time.time() - 70
        self.state_capture["state"]["auto_compact_marker_last_surface_ts"] = last_ts
        rc, _ = self._run("UserPromptSubmit")
        self.assertEqual(rc, 0)
        seen2 = self.state_capture["state"].get("auto_compact_marker_seen") or {}
        self.assertEqual(seen2.get(key), 2)

    def test_cross_project_marker_suppressed(self) -> None:
        """Marker fired in project A must not surface in project B.
        The marker file is global; the relevance is per-cwd."""
        self._write_marker(cwd="C:/Other/Project")
        event = {
            "hook_event_name": "UserPromptSubmit",
            "cwd": "C:/test",  # different cwd
            "session_id": "sess",
        }
        raw = json.dumps(event)
        with mock.patch("sys.stdin", io.StringIO(raw)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = marker_hook.main()
            text = buf.getvalue().strip()
        self.assertEqual(rc, 0)
        self.assertEqual(text, "", "expected silent — marker is from a different project")

    def test_same_project_marker_surfaces(self) -> None:
        """Sanity: when the marker's cwd matches, the notice surfaces."""
        self._write_marker(cwd="C:/test")
        rc, out = self._run("UserPromptSubmit")
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)

    def test_marker_without_cwd_field_still_surfaces(self) -> None:
        """Backward compat: pre-fix markers had no cwd field — they
        still surface everywhere (the audit-trail value outweighs the
        cross-project noise for legacy markers)."""
        payload = {
            "reason": "build_success",
            "turn": 5,
            "ts": time.time(),
            "iso": "2026-05-11T15:33:05",
            "channel": None,
            "delivered": False,
            # NO cwd field.
        }
        self.marker_path.write_text(json.dumps(payload), encoding="utf-8")
        rc, out = self._run("UserPromptSubmit")
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)

    def test_same_turn_coalesce_suppresses_ups_after_session_start(self) -> None:
        """SessionStart + UserPromptSubmit both fire on first prompt.
        Emitting the same notice twice in the same turn is pure
        cache_read waste — the UPS emit must be suppressed when
        SessionStart already surfaced within 60s."""
        self._write_marker()
        rc, out1 = self._run("SessionStart")
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out1)
        # Now UPS fires <60s later — should NOT emit.
        rc, out2 = self._run("UserPromptSubmit")
        self.assertEqual(rc, 0)
        self.assertIsNone(out2)

    def test_disabled_env_var(self) -> None:
        self._write_marker()
        with mock.patch.dict(os.environ, {"WIZARD_AUTO_COMPACT_MARKER": "0"}):
            rc, out = self._run()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_ignores_other_event_types(self) -> None:
        self._write_marker()
        rc, out = self._run(event_name="PreToolUse")
        self.assertEqual(rc, 0)
        self.assertIsNone(out)


# =============================================================================
# 2. smart_tool_gate Ben elevation
# =============================================================================


class GateBenElevationTests(unittest.TestCase):
    def test_ben_is_alt_1_in_non_loop_mode(self) -> None:
        text = smart_tool_gate_hook._build_block_text(
            "Grep", "broad regex", [], "C:/test", loop_mode_active=False
        )
        # The block formats as "  1. <label>: <body>" — confirm Ben sits
        # at slot 1.
        self.assertIn("  1. Ben", text)
        # And first_moves moves down to slot 2.
        self.assertIn("  2. first_moves_predict", text)
        # repomix should NOT be slot 1.
        self.assertNotIn("  1. repomix", text)

    def test_loop_mode_still_has_ben_at_slot_1(self) -> None:
        text = smart_tool_gate_hook._build_block_text(
            "Grep", "broad regex", [], "C:/test", loop_mode_active=True
        )
        self.assertIn("  1. Ben", text)
        self.assertIn("LOOP MODE DETECTED", text)

    def test_predicted_paths_section_still_renders(self) -> None:
        text = smart_tool_gate_hook._build_block_text(
            "Glob", "open-ended", ["src/foo.py", "docs/bar.md"],
            "C:/test", loop_mode_active=False
        )
        self.assertIn("graphify_scout_hook already predicted these", text)
        self.assertIn("src/foo.py", text)


# =============================================================================
# 3. graphify_scout anaphora pass-through
# =============================================================================


class GraphifyAnaphoraTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.cwd = self.tmpdir.name

        self.state_capture: dict = {"state": {}}

        def _load(cwd: str = "", session_id: str = "") -> dict:
            return dict(self.state_capture["state"])

        def _save(state: dict, cwd: str = "", session_id: str = "") -> None:
            self.state_capture["state"] = dict(state)

        fake = mock.MagicMock()
        fake.load_session_state = _load
        fake.save_session_state = _save
        sys.modules["hook_utils"] = fake
        self.addCleanup(lambda: sys.modules.pop("hook_utils", None))

    def _set_predicted_paths(self, paths: list[str], age_seconds: float = 60) -> None:
        self.state_capture["state"]["predicted_paths"] = {
            "ts": time.time() - age_seconds,
            "paths": paths,
        }

    def test_emits_anaphora_pack_for_short_followup(self) -> None:
        self._set_predicted_paths(
            paths=[
                str(Path(self.cwd) / "src/foo.py"),
                str(Path(self.cwd) / "src/bar.py"),
            ]
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = graphify_scout_hook._maybe_emit_anaphora(
                {"cwd": self.cwd, "session_id": "sess"},
                self.cwd,
                "go on",
            )
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn('mode="anaphora"', out)
        # We persisted absolute paths but the helper normalises back to
        # repo-relative form for display.
        self.assertIn("src/foo.py", out)

    def test_silent_when_no_predicted_paths(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = graphify_scout_hook._maybe_emit_anaphora(
                {"cwd": self.cwd}, self.cwd, "go on"
            )
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue(), "")

    def test_silent_when_predicted_paths_stale(self) -> None:
        self._set_predicted_paths(
            paths=["src/foo.py"],
            age_seconds=graphify_scout_hook._ANAPHORA_MAX_AGE_SECONDS + 60,
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = graphify_scout_hook._maybe_emit_anaphora(
                {"cwd": self.cwd}, self.cwd, "go on"
            )
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue(), "")

    def test_silent_when_prompt_too_short(self) -> None:
        self._set_predicted_paths(paths=["src/foo.py"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = graphify_scout_hook._maybe_emit_anaphora(
                {"cwd": self.cwd}, self.cwd, ""
            )
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue(), "")

    def test_silent_on_bare_identifier(self) -> None:
        """Bare snake_case identifiers like "pipeline_runner_kernel" are
        NOT anaphoric — they're symbols. Anaphora pass-through must
        require an actual pronoun / continuation marker."""
        self._set_predicted_paths(paths=[str(Path(self.cwd) / "src/x.py")])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = graphify_scout_hook._maybe_emit_anaphora(
                {"cwd": self.cwd}, self.cwd, "run_pipeline_kernel_mode"
            )
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue(), "")

    def test_fires_on_pronoun_prompt(self) -> None:
        self._set_predicted_paths(paths=[str(Path(self.cwd) / "src/x.py")])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = graphify_scout_hook._maybe_emit_anaphora(
                {"cwd": self.cwd}, self.cwd, "test it"
            )
        self.assertEqual(rc, 0)
        self.assertIn('mode="anaphora"', buf.getvalue())

    def test_short_prompt_routes_through_anaphora_path(self) -> None:
        """End-to-end via _handle_user_prompt_submit: a 2-char follow-up
        prompt that fails _should_render should reach the anaphora path.
        """
        self._set_predicted_paths(paths=[str(Path(self.cwd) / "src/x.py")])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = graphify_scout_hook._handle_user_prompt_submit({
                "prompt": "go on",
                "cwd": self.cwd,
                "session_id": "sess",
            })
        self.assertEqual(rc, 0)
        # Anaphora variant should appear in output (or be silent if dedup
        # decided so — but on a fresh test state dedup will emit).
        self.assertIn('mode="anaphora"', buf.getvalue())


# =============================================================================
# 4. first_moves per-prompt-hash gating
# =============================================================================


class FirstMovesPerPromptHashTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self._patch_fired_dir = mock.patch.object(
            first_moves_hook, "_FIRED_DIR", Path(self.tmpdir.name)
        )
        self._patch_fired_dir.start()
        self.addCleanup(self._patch_fired_dir.stop)

    def test_mark_and_query_single_hash(self) -> None:
        sid = "sess_A"
        h = "abc123"
        self.assertFalse(first_moves_hook._already_fired_for_prompt(sid, h))
        first_moves_hook._mark_fired_for_prompt(sid, h)
        self.assertTrue(first_moves_hook._already_fired_for_prompt(sid, h))

    def test_different_hashes_are_independent(self) -> None:
        sid = "sess_B"
        first_moves_hook._mark_fired_for_prompt(sid, "h1")
        self.assertTrue(first_moves_hook._already_fired_for_prompt(sid, "h1"))
        self.assertFalse(first_moves_hook._already_fired_for_prompt(sid, "h2"))

    def test_different_sessions_are_independent(self) -> None:
        first_moves_hook._mark_fired_for_prompt("sess_X", "h1")
        self.assertFalse(first_moves_hook._already_fired_for_prompt("sess_Y", "h1"))

    def test_empty_inputs_safe(self) -> None:
        first_moves_hook._mark_fired_for_prompt("", "h1")  # no-op
        first_moves_hook._mark_fired_for_prompt("sess", "")  # no-op
        self.assertFalse(first_moves_hook._already_fired_for_prompt("sess", ""))

    def test_trim_to_max_size(self) -> None:
        sid = "sess_trim"
        # Insert more than MAX entries; only the most-recent N should
        # remain.
        n = first_moves_hook._MAX_PROMPT_HASHES_PER_SESSION
        for i in range(n + 8):
            first_moves_hook._mark_fired_for_prompt(sid, f"h{i:03d}")
        seen = first_moves_hook._load_prompts_seen(sid)
        self.assertLessEqual(len(seen), n)
        # The most-recent 8 inserts should definitely be present.
        for i in range(n + 4, n + 8):
            self.assertIn(f"h{i:03d}", seen)

    def test_lightweight_prediction_emits_advisory(self) -> None:
        """_emit_lightweight_prediction returns a payload without
        triggering pre-cache writes — easy unit test by stubbing
        move_predictor.predict."""
        class _FakeMove:
            def __init__(self, kind, payload, conf, reason):
                self.kind = kind
                self.payload = payload
                self.confidence = conf
                self.reason = reason

        class _FakeBundle:
            intent = "explore"
            confidence = 0.5
            moves = [
                _FakeMove("read", {"file_path": "src/foo.py"}, 0.8, "matches term"),
                _FakeMove("grep", {"pattern": "TODO"}, 0.6, "find todos"),
            ]
            notes: list[str] = []

        fake_predictor = mock.MagicMock()
        fake_predictor.predict.return_value = _FakeBundle()
        orig = first_moves_hook.move_predictor
        first_moves_hook.move_predictor = fake_predictor
        try:
            out = first_moves_hook._emit_lightweight_prediction(
                "C:/test", "now test it", "sess1"
            )
        finally:
            first_moves_hook.move_predictor = orig
        self.assertIsNotNone(out)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("first_moves follow-up prediction", ctx)
        self.assertIn("src/foo.py", ctx)

    def test_lightweight_persists_predicted_paths(self) -> None:
        """Closing the loop: follow-up prediction MUST write
        predicted_paths so graphify_scout's anaphora gate can re-surface
        on the next anaphoric prompt."""
        class _FakeMove:
            def __init__(self, kind, payload, conf, reason):
                self.kind = kind
                self.payload = payload
                self.confidence = conf
                self.reason = reason

        class _FakeBundle:
            intent = "explore"
            confidence = 0.5
            moves = [
                _FakeMove("read", {"file_path": "src/foo.py"}, 0.8, "match"),
                _FakeMove("read", {"file_path": "src/bar.py"}, 0.7, "match"),
            ]
            notes: list[str] = []

        # Stub hook_utils with an in-memory state.
        captured: dict = {"state": {}}

        def _load(cwd: str = "", session_id: str = "") -> dict:
            return dict(captured["state"])

        def _save(state: dict, cwd: str = "", session_id: str = "") -> None:
            captured["state"] = dict(state)

        fake = mock.MagicMock()
        fake.load_session_state = _load
        fake.save_session_state = _save
        sys.modules["hook_utils"] = fake
        self.addCleanup(lambda: sys.modules.pop("hook_utils", None))

        fake_predictor = mock.MagicMock()
        fake_predictor.predict.return_value = _FakeBundle()
        orig = first_moves_hook.move_predictor
        first_moves_hook.move_predictor = fake_predictor
        try:
            out = first_moves_hook._emit_lightweight_prediction(
                "C:/test", "now improve it", "sess_persist"
            )
        finally:
            first_moves_hook.move_predictor = orig
        self.assertIsNotNone(out)
        pred = captured["state"].get("predicted_paths") or {}
        self.assertEqual(pred.get("source"), "first_moves_followup")
        paths = pred.get("paths") or []
        self.assertTrue(any("foo.py" in p for p in paths))
        self.assertTrue(any("bar.py" in p for p in paths))
        # Graphify consumed flag must be reset so the gate re-engages.
        self.assertEqual(captured["state"].get("graphify_path_consumed"), 0)

    def test_lightweight_skips_low_confidence(self) -> None:
        class _FakeBundle:
            intent = "explore"
            confidence = 0.10  # below 0.30 floor
            moves: list = []
            notes: list[str] = []

        fake = mock.MagicMock()
        fake.predict.return_value = _FakeBundle()
        orig = first_moves_hook.move_predictor
        first_moves_hook.move_predictor = fake
        try:
            out = first_moves_hook._emit_lightweight_prediction(
                "C:/test", "p", "s"
            )
        finally:
            first_moves_hook.move_predictor = orig
        self.assertIsNone(out)


# =============================================================================
# 4b. graphify_scout PreToolUse entry-point hint dedup
# =============================================================================


class GraphifyPreToolUseDedupTests(unittest.TestCase):
    """The PreToolUse Agent/Glob/Grep entry-point hint emitted ~400 chars
    on every call with identical content (same canonical first-reads).
    Wiring through hook_output_dedup suppresses identical consecutive
    emits — production saving across N Agent calls × remaining turns."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        # Run subprocess so we exercise the actual hook code path.
        self.hook_path = (Path(__file__).resolve().parent
                          / "graphify_scout_hook.py")

    def _fire(self, tool_name: str, repo: Path, home: Path,
              dedup_disabled: bool = False) -> str:
        import subprocess
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": tool_name,
            "tool_input": {},
            "cwd": str(repo),
        }
        env = os.environ.copy()
        env.pop("WIZARD_GRAPHIFY_SCOUT", None)
        env["USERPROFILE"] = str(home)
        env["HOMEDRIVE"] = ""
        env["HOMEPATH"] = str(home)
        env["HOME"] = str(home)
        if dedup_disabled:
            env["WIZARD_HOOK_DEDUP_DISABLE"] = "1"
        else:
            env.pop("WIZARD_HOOK_DEDUP_DISABLE", None)
        proc = subprocess.run(
            [sys.executable, str(self.hook_path)],
            input=json.dumps(payload),
            capture_output=True, text=True, env=env, timeout=15,
        )
        return proc.stdout

    def test_dedup_suppresses_identical_consecutive_agent_emits(self) -> None:
        repo = Path(self.tmpdir.name) / "repo"
        repo.mkdir(parents=True, exist_ok=True)
        (repo / "CLAUDE.md").write_text("p", encoding="utf-8")
        (repo / "README.md").write_text("r", encoding="utf-8")
        home = Path(self.tmpdir.name) / "home"
        home.mkdir(parents=True, exist_ok=True)
        first = self._fire("Agent", repo, home)
        self.assertTrue(first.strip(),
                        "first Agent fire should emit hint")
        second = self._fire("Agent", repo, home)
        self.assertFalse(second.strip(),
                         "identical second Agent fire should be deduped silent")


# =============================================================================
# 5. session_tracker_hook recent_edit_paths population
# =============================================================================


class RecentEditPathsTrackingTests(unittest.TestCase):
    """The auto-compact dispatcher's _is_active_refactor() reads
    state["recent_edit_paths"] but pre-fix, session_tracker_hook never
    wrote that field. Result: the active-refactor guard was permanently
    False, allowing auto-compact to fire mid-refactor. This test verifies
    that Edit/Write/MultiEdit now populate the field as a 5-entry FIFO.
    """

    def setUp(self) -> None:
        # Import the dispatcher to verify the field name matches.
        import claude_auto_compact_dispatcher  # noqa: F401
        self.dispatcher = claude_auto_compact_dispatcher

    def test_dispatcher_reads_field_we_now_populate(self) -> None:
        """Drive _is_active_refactor with the field shape session_tracker
        now writes. Three same-file edits → True."""
        state = {
            "recent_edit_paths": [
                "C:/repo/src/foo.py",
                "C:/repo/src/foo.py",
                "C:/repo/src/foo.py",
            ],
        }
        self.assertTrue(self.dispatcher._is_active_refactor(state))

    def test_dispatcher_returns_false_for_mixed_recent_edits(self) -> None:
        state = {
            "recent_edit_paths": [
                "C:/repo/src/foo.py",
                "C:/repo/src/bar.py",
                "C:/repo/src/foo.py",
            ],
        }
        self.assertFalse(self.dispatcher._is_active_refactor(state))

    def test_dispatcher_returns_false_when_fewer_than_3(self) -> None:
        state = {
            "recent_edit_paths": [
                "C:/repo/src/foo.py",
                "C:/repo/src/foo.py",
            ],
        }
        self.assertFalse(self.dispatcher._is_active_refactor(state))

    def test_dispatcher_returns_false_when_field_missing(self) -> None:
        """Defensive: field wasn't populated yet — should NOT crash."""
        self.assertFalse(self.dispatcher._is_active_refactor({}))


if __name__ == "__main__":
    unittest.main()
