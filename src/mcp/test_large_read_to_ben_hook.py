#!/usr/bin/env python3
"""Unit tests for large_read_to_ben_hook."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import large_read_to_ben_hook as hook  # noqa: E402


def _make_file(tmpdir: Path, name: str, lines: int, suffix: str = ".cpp") -> Path:
    p = tmpdir / f"{name}{suffix}"
    p.write_text("\n".join(f"line {i}" for i in range(lines)), encoding="utf-8")
    return p


def _run(event: dict, env: dict | None = None,
         loop_active: bool = False) -> tuple[int, dict | None]:
    raw = json.dumps(event)
    # Stub out loop_mode so a real marker file on disk doesn't change
    # the threshold mid-test (LARGE_READ_LINE_THRESHOLD_LOOP=200 vs 400).
    fake_loop = mock.MagicMock()
    fake_loop.is_loop_mode = mock.MagicMock(return_value=loop_active)
    fake_hook_utils = mock.MagicMock()
    fake_hook_utils.load_session_state = mock.MagicMock(return_value={})
    fake_hook_utils.get_event_session_id = mock.MagicMock(return_value="test")
    with mock.patch.dict(os.environ, env or {}, clear=False):
        with mock.patch.dict(sys.modules, {"loop_mode": fake_loop,
                                           "hook_utils": fake_hook_utils}):
            with mock.patch("sys.stdin", io.StringIO(raw)):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = hook.main()
                out = buf.getvalue().strip()
    parsed = json.loads(out) if out else None
    return rc, parsed


class LargeReadToBenHookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ben_lr_"))

    def tearDown(self) -> None:
        for child in self.tmp.glob("*"):
            try:
                child.unlink()
            except Exception:
                pass
        try:
            self.tmp.rmdir()
        except Exception:
            pass

    def test_off_mode_silent(self) -> None:
        f = _make_file(self.tmp, "huge", 2000)
        rc, out = _run(
            {"tool_name": "Read", "tool_input": {"file_path": str(f)}},
            {"WIZARD_BEN_LARGE_READ_MODE": "off"},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_small_file_passes_through(self) -> None:
        f = _make_file(self.tmp, "small", 200)
        rc, out = _run({"tool_name": "Read", "tool_input": {"file_path": str(f)}})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_large_file_hint_mode(self) -> None:
        f = _make_file(self.tmp, "big", 1500)
        rc, out = _run(
            {"tool_name": "Read", "tool_input": {"file_path": str(f)}},
            {"WIZARD_BEN_LARGE_READ_MODE": "hint"},
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertIn("hookSpecificOutput", out)
        self.assertIn("additionalContext", out["hookSpecificOutput"])
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("ben-large-read", ctx)
        self.assertIn("subagent_type=\"ben\"", ctx)

    def test_loop_mode_lowers_threshold_to_200(self) -> None:
        # 250-line file passes normally (< 400) but trips in loop mode (>= 200).
        f = _make_file(self.tmp, "midsize", 250)
        rc, out_normal = _run(
            {"tool_name": "Read", "tool_input": {"file_path": str(f)}},
            loop_active=False,
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out_normal, "250 lines should pass normal threshold (400)")

        rc, out_loop = _run(
            {"tool_name": "Read", "tool_input": {"file_path": str(f)}},
            loop_active=True,
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out_loop, "250 lines should trip loop threshold (200)")
        # Loop default is deny (when env unset) — verify.
        decision = out_loop["hookSpecificOutput"].get("permissionDecision")
        self.assertEqual(decision, "deny",
                         "Loop mode should default to deny when env unset")

    def test_large_file_deny_mode(self) -> None:
        f = _make_file(self.tmp, "huge", 2500)
        rc, out = _run(
            {"tool_name": "Read", "tool_input": {"file_path": str(f)}},
            {"WIZARD_BEN_LARGE_READ_MODE": "deny"},
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("Ben", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_explicit_small_limit_passes(self) -> None:
        f = _make_file(self.tmp, "big", 1500)
        rc, out = _run(
            {"tool_name": "Read", "tool_input": {"file_path": str(f), "limit": 100}},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_explicit_large_limit_still_triggers(self) -> None:
        f = _make_file(self.tmp, "big", 1500)
        rc, out = _run(
            {"tool_name": "Read", "tool_input": {"file_path": str(f), "limit": 1500}},
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)

    def test_config_file_under_ceiling_passes(self) -> None:
        f = _make_file(self.tmp, "settings", 2000, suffix=".json")
        rc, out = _run({"tool_name": "Read", "tool_input": {"file_path": str(f)}})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_config_file_above_ceiling_triggers(self) -> None:
        f = _make_file(self.tmp, "huge_config", 6000, suffix=".json")
        rc, out = _run({"tool_name": "Read", "tool_input": {"file_path": str(f)}})
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)

    def test_ben_memory_path_allowlisted(self) -> None:
        # Allowlist is keyed on path prefix, not file existence.
        ben_memory_path = str(Path.home() / ".claude" / "ben-memory" / "MEMORY.md")
        rc, out = _run(
            {"tool_name": "Read", "tool_input": {"file_path": ben_memory_path}},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_non_read_tool_ignored(self) -> None:
        f = _make_file(self.tmp, "huge", 2000)
        rc, out = _run({"tool_name": "Write", "tool_input": {"file_path": str(f)}})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_missing_file_passes_through(self) -> None:
        rc, out = _run(
            {"tool_name": "Read", "tool_input": {"file_path": "C:\\does\\not\\exist.cpp"}},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_fail_open_on_garbage_stdin(self) -> None:
        with mock.patch("sys.stdin", io.StringIO("not-json")):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = hook.main()
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "")


if __name__ == "__main__":
    unittest.main()
