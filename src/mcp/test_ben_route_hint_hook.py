#!/usr/bin/env python3
"""Unit tests for ben_route_hint_hook."""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ben_route_hint_hook as hook  # noqa: E402


def _run(prompt: str, env: dict | None = None) -> tuple[int, dict | None]:
    """Run the hook's main() with a stdin stub of {prompt: prompt}."""
    payload = {"prompt": prompt}
    raw = json.dumps(payload)
    # Disable hook_output_dedup in tests — production dedup suppresses
    # identical consecutive emits from the same trigger class, which is
    # correct production behaviour but breaks tests that fire the same
    # prompt-shape multiple times in one process.
    merged_env = {"WIZARD_HOOK_DEDUP_DISABLE": "1"}
    if env:
        merged_env.update(env)
    with mock.patch.dict(os.environ, merged_env, clear=False):
        with mock.patch("sys.stdin", io.StringIO(raw)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = hook.main()
            out = buf.getvalue().strip()
    parsed = json.loads(out) if out else None
    return rc, parsed


class BenRouteHintHookTests(unittest.TestCase):
    def test_off_mode_silent(self) -> None:
        rc, out = _run("look through app_window.cpp", {"WIZARD_BEN_ROUTE_MODE": "off"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_short_prompt_skipped(self) -> None:
        rc, out = _run("go on", {"WIZARD_BEN_ROUTE_MODE": "hint"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_slash_command_skipped(self) -> None:
        rc, out = _run("/loop survey the codebase", {"WIZARD_BEN_ROUTE_MODE": "hint"})
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_survey_class_matches(self) -> None:
        rc, out = _run("look through team_workflow_controller.cpp", {"WIZARD_BEN_ROUTE_MODE": "hint"})
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        ctx = out["additionalContext"]
        self.assertIn("BEN-ELIGIBLE", ctx)
        self.assertIn("survey_inventory", ctx)
        self.assertIn("Agent(subagent_type=\"ben\"", ctx)

    def test_test_failure_triage_class_uses_sonnet(self) -> None:
        rc, out = _run(
            "Why did the test suite fail on the team_app run?",
            {"WIZARD_BEN_ROUTE_MODE": "hint"},
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        ctx = out["additionalContext"]
        self.assertIn("test_failure_triage", ctx)
        self.assertIn("sonnet", ctx)

    def test_coupling_class_uses_sonnet(self) -> None:
        rc, out = _run(
            "Who calls routePromptToAgent in the team app?",
            {"WIZARD_BEN_ROUTE_MODE": "hint"},
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        ctx = out["additionalContext"]
        self.assertIn("coupling_analysis", ctx)
        self.assertIn("sonnet", ctx)

    def test_required_mode_emits_stronger_block(self) -> None:
        rc, out = _run(
            "Look through the team app codebase and group methods by cohesion.",
            {"WIZARD_BEN_ROUTE_MODE": "required"},
        )
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        ctx = out["additionalContext"]
        self.assertIn("REQUIRED MCP TOOLS", ctx)
        self.assertIn("structurally-binding", ctx)

    def test_no_match_emits_nothing(self) -> None:
        rc, out = _run(
            "Please write a new C++ function that adds two numbers and returns the result.",
            {"WIZARD_BEN_ROUTE_MODE": "hint"},
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_history_search_class(self) -> None:
        rc, out = _run("when did appendUiTraceTiming change?", {"WIZARD_BEN_ROUTE_MODE": "hint"})
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertIn("git_history_search", out["additionalContext"])

    def test_dependency_summary_class(self) -> None:
        rc, out = _run("what's in the package.json for the android side?", {"WIZARD_BEN_ROUTE_MODE": "hint"})
        self.assertEqual(rc, 0)
        self.assertIsNotNone(out)
        self.assertIn("dependency_summary", out["additionalContext"])

    def test_fail_open_on_garbage_stdin(self) -> None:
        with mock.patch("sys.stdin", io.StringIO("not-json")):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = hook.main()
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "")


if __name__ == "__main__":
    unittest.main()
