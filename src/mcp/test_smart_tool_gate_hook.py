#!/usr/bin/env python3
"""Unit tests for smart_tool_gate_hook."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import smart_tool_gate_hook as hook  # noqa: E402


def _run_hook(event: dict, env: dict | None = None,
              state: dict | None = None) -> tuple[int, dict | None]:
    """Run the hook's main() with a stdin stub of `event`. Optional `state`
    pre-seeds the session state file the hook will load."""
    raw = json.dumps(event)
    extra_env = dict(env or {})

    # Stub out load_session_state so the test doesn't need a real on-disk
    # session_state file. Using monkeypatch on the imported function.
    def _fake_load(cwd: str = "", session_id: str = "") -> dict:
        return state or {}
    def _fake_session_id(*_a, **_k) -> str:
        return "test-session"

    with mock.patch.dict(os.environ, extra_env, clear=False):
        with mock.patch.object(hook, "__name__", "smart_tool_gate_hook"):
            with mock.patch("sys.stdin", io.StringIO(raw)):
                # Patch the hook_utils symbols the gate hook imports lazily
                # inside main().
                fake_module = type(sys)("hook_utils")
                fake_module.load_session_state = _fake_load
                fake_module.get_event_session_id = _fake_session_id
                fake_module.get_event_cwd = lambda e: e.get("cwd", "")
                fake_module.get_session_id = lambda *a, **k: "test-session"
                fake_module.get_instance_id = lambda *a, **k: "test"
                fake_module.log_conversation_turn = lambda *a, **k: None
                fake_module.save_session_state = lambda *a, **k: None
                with mock.patch.dict(sys.modules, {"hook_utils": fake_module}):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = hook.main()
                    out = buf.getvalue().strip()
    parsed = json.loads(out) if out else None
    return rc, parsed


REPO_ROOT = r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus"


class SmartToolGateHookTests(unittest.TestCase):
    def _grep_event(self, **input_overrides):
        return {
            "tool_name": "Grep",
            "tool_input": dict(input_overrides),
            "cwd": REPO_ROOT,
        }

    def _glob_event(self, **input_overrides):
        return {
            "tool_name": "Glob",
            "tool_input": dict(input_overrides),
            "cwd": REPO_ROOT,
        }

    def test_off_mode_silent(self):
        rc, out = _run_hook(self._grep_event(pattern="def main"),
                            env={"WIZARD_SMART_GATE_MODE": "off"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_broad_grep_no_prereq_hint_mode(self):
        rc, out = _run_hook(self._grep_event(pattern="def main"),
                            env={"WIZARD_SMART_GATE_MODE": "hint"})
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("smart-tool-gate", ctx)
        self.assertIn("first_moves_predict", ctx)

    def test_broad_grep_no_prereq_deny_mode(self):
        rc, out = _run_hook(self._grep_event(pattern="def main"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("first_moves_predict", reason)

    def test_short_pattern_passes(self):
        rc, out = _run_hook(self._grep_event(pattern="//"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_pattern_with_path_separator_passes(self):
        rc, out = _run_hook(self._grep_event(pattern="src/team_app/window"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_scoped_path_passes(self):
        scoped = os.path.join(REPO_ROOT, "src", "mcp")
        rc, out = _run_hook(self._grep_event(pattern="def main", path=scoped),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_head_limit_passes(self):
        rc, out = _run_hook(self._grep_event(pattern="def main", head_limit=10),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_glob_filter_narrow_passes(self):
        rc, out = _run_hook(self._grep_event(pattern="def main", glob="*.py"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_glob_filter_multi_extension_does_not_pass(self):
        rc, out = _run_hook(self._grep_event(pattern="def main", glob="*.{py,cpp}"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        # Multi-extension filter is not narrow → should be denied.
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_prerequisite_in_state_passes(self):
        # State has first_moves_predict timestamped 5 minutes ago — within window.
        ts = time.time() - 300
        state = {"first_moves_predict": ts}
        rc, out = _run_hook(self._grep_event(pattern="def main"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"},
                            state=state)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_stale_prerequisite_does_not_pass(self):
        # State has first_moves_predict from > 30 min ago.
        ts = time.time() - 60 * 60
        state = {"first_moves_predict": ts}
        rc, out = _run_hook(self._grep_event(pattern="def main"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"},
                            state=state)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_broad_glob_at_root(self):
        rc, out = _run_hook(self._glob_event(pattern="**/*.py"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_glob_with_scoped_path_passes(self):
        scoped = os.path.join(REPO_ROOT, "src", "mcp")
        rc, out = _run_hook(self._glob_event(pattern="**/*.py", path=scoped),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_glob_specific_file_passes(self):
        rc, out = _run_hook(self._glob_event(pattern="settings.json"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        # No ** and not at root pattern triggers — narrow.
        self.assertIsNone(out)

    def test_other_tool_ignored(self):
        rc, out = _run_hook({"tool_name": "Read", "tool_input": {"file_path": "x.py"}, "cwd": REPO_ROOT},
                            env={"WIZARD_SMART_GATE_MODE": "deny"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_repomix_pack_satisfies_prereq(self):
        ts = time.time() - 60
        state = {"mcp__repomix__pack_codebase": ts}
        rc, out = _run_hook(self._grep_event(pattern="def main"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"},
                            state=state)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_predicted_paths_listed_in_block(self):
        state = {
            "predicted_paths": {
                "ts": time.time() - 30,
                "paths": ["CLAUDE.md", "AGENTS.md", "README.md"],
            }
        }
        rc, out = _run_hook(self._grep_event(pattern="def main"),
                            env={"WIZARD_SMART_GATE_MODE": "deny"},
                            state=state)
        self.assertIsNotNone(out)
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("CLAUDE.md", reason)
        self.assertIn("AGENTS.md", reason)

    def test_fail_open_on_garbage_stdin(self):
        with mock.patch("sys.stdin", io.StringIO("not-json")):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = hook.main()
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "")

    # --- Read-gate (graphify predictions) tests ----------------------------

    def _read_event(self, file_path):
        return {"tool_name": "Read", "tool_input": {"file_path": file_path}, "cwd": REPO_ROOT}

    def test_read_passes_when_no_predictions(self):
        rc, out = _run_hook(
            self._read_event(os.path.join(REPO_ROOT, "src/main.cpp")),
            env={"WIZARD_SMART_GATE_MODE": "deny"},
            state={},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_read_denied_when_predictions_fresh_and_target_not_predicted(self):
        predictions = {
            "ts": time.time() - 30,
            "paths": [
                os.path.join(REPO_ROOT, "CLAUDE.md"),
                os.path.join(REPO_ROOT, "AGENTS.md"),
            ],
        }
        rc, out = _run_hook(
            self._read_event(os.path.join(REPO_ROOT, "src/main.cpp")),
            env={"WIZARD_SMART_GATE_MODE": "deny"},
            state={"predicted_paths": predictions},
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("graphify_scout_hook", reason)
        self.assertIn("CLAUDE.md", reason)

    def test_read_passes_when_target_is_predicted(self):
        target = os.path.join(REPO_ROOT, "CLAUDE.md")
        predictions = {
            "ts": time.time() - 30,
            "paths": [target, os.path.join(REPO_ROOT, "AGENTS.md")],
        }
        rc, out = _run_hook(
            self._read_event(target),
            env={"WIZARD_SMART_GATE_MODE": "deny"},
            state={"predicted_paths": predictions},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_read_passes_when_consumed_flag_is_set(self):
        predictions = {
            "ts": time.time() - 30,
            "paths": [os.path.join(REPO_ROOT, "CLAUDE.md")],
        }
        rc, out = _run_hook(
            self._read_event(os.path.join(REPO_ROOT, "src/main.cpp")),
            env={"WIZARD_SMART_GATE_MODE": "deny"},
            state={
                "predicted_paths": predictions,
                "graphify_path_consumed": time.time() - 60,  # within window
            },
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_read_denied_when_consumed_flag_is_stale(self):
        predictions = {
            "ts": time.time() - 30,
            "paths": [os.path.join(REPO_ROOT, "CLAUDE.md")],
        }
        rc, out = _run_hook(
            self._read_event(os.path.join(REPO_ROOT, "src/main.cpp")),
            env={"WIZARD_SMART_GATE_MODE": "deny"},
            state={
                "predicted_paths": predictions,
                "graphify_path_consumed": time.time() - 60 * 60,  # 1 hour ago
            },
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_read_passes_when_predictions_stale(self):
        predictions = {
            "ts": time.time() - 60 * 60,  # 1 hour ago — stale
            "paths": [os.path.join(REPO_ROOT, "CLAUDE.md")],
        }
        rc, out = _run_hook(
            self._read_event(os.path.join(REPO_ROOT, "src/main.cpp")),
            env={"WIZARD_SMART_GATE_MODE": "deny"},
            state={"predicted_paths": predictions},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_read_allowlist_ben_memory(self):
        from pathlib import Path
        ben_memory_path = str(Path.home() / ".claude" / "ben-memory" / "MEMORY.md")
        predictions = {
            "ts": time.time() - 30,
            "paths": [os.path.join(REPO_ROOT, "CLAUDE.md")],
        }
        rc, out = _run_hook(
            self._read_event(ben_memory_path),
            env={"WIZARD_SMART_GATE_MODE": "deny"},
            state={"predicted_paths": predictions},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_read_allowlist_plans(self):
        from pathlib import Path
        plan_path = str(Path.home() / ".claude" / "plans" / "any-plan.md")
        predictions = {
            "ts": time.time() - 30,
            "paths": [os.path.join(REPO_ROOT, "CLAUDE.md")],
        }
        rc, out = _run_hook(
            self._read_event(plan_path),
            env={"WIZARD_SMART_GATE_MODE": "deny"},
            state={"predicted_paths": predictions},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_read_hint_mode_emits_additionalContext_not_deny(self):
        predictions = {
            "ts": time.time() - 30,
            "paths": [os.path.join(REPO_ROOT, "CLAUDE.md")],
        }
        rc, out = _run_hook(
            self._read_event(os.path.join(REPO_ROOT, "src/main.cpp")),
            env={"WIZARD_SMART_GATE_MODE": "hint"},
            state={"predicted_paths": predictions},
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])
        self.assertIn("additionalContext", out["hookSpecificOutput"])


if __name__ == "__main__":
    unittest.main()
