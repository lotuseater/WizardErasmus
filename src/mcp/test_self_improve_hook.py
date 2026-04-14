"""Gemini self-improve hook safety tests.

The hook runs as `AfterAgent` on every Gemini response. It must never
interfere with Wizard Team App's IPC, so the gate + protocol regex
must be correct. The user explicitly flagged this file as a place
where a mistake could break Team App runs silently.

Invariants under test:
  1. Without `WIZARD_GEMINI_SELF_IMPROVE=1` the hook always emits
     `{"decision":"allow"}` without inspecting the response.
  2. With the gate on, a Team App protocol response (tags like
     `((oversight-1`, `<<worker-2>>`, `((fenrus-validation`, ...)
     still passes through allow — the hook must not rewrite IPC.
  3. With the gate on and a free-text response, the hook denies
     once and asks for a refinement. A second call within the
     60s window then allows (the agent's refinement is accepted).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_HOOK = _HERE / "self_improve_hook.py"


def _run(payload: dict, *, gate_on: bool, home: Path) -> dict:
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    if gate_on:
        env["WIZARD_GEMINI_SELF_IMPROVE"] = "1"
    else:
        env.pop("WIZARD_GEMINI_SELF_IMPROVE", None)
    proc = subprocess.run(
        [sys.executable, str(_HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=5,
    )
    assert proc.returncode == 0, f"hook exit={proc.returncode} stderr={proc.stderr}"
    return json.loads(proc.stdout.strip())


class SelfImproveHookSafety(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="gemini_self_improve_")
        self.home = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_off_by_default_always_allows(self):
        out = _run(
            {"session_id": "s1", "prompt_response": "any free text"},
            gate_on=False,
            home=self.home,
        )
        self.assertEqual(out.get("decision"), "allow")

    def test_off_by_default_allows_protocol_too(self):
        out = _run(
            {"session_id": "s2", "prompt_response": "((worker-1 hello"},
            gate_on=False,
            home=self.home,
        )
        self.assertEqual(out.get("decision"), "allow")

    def test_on_gate_passes_team_app_protocol_unchanged(self):
        for marker in (
            "((oversight-1 draft plan",
            "<<worker-2>> result here",
            "((subworker-2-1 did the thing",
            "((erasmus-review-3 ok",
            "((fenrus-review-1 approve",
            "((fenrus-validation-1 looks good",
            "((prompt-response-5 ok",
            "((handoff-2 done",
            "((plan-approved-1 accepted",
        ):
            with self.subTest(marker=marker):
                out = _run(
                    {"session_id": "p-" + marker[:6], "prompt_response": marker},
                    gate_on=True,
                    home=self.home,
                )
                self.assertEqual(
                    out.get("decision"),
                    "allow",
                    f"protocol marker {marker!r} must bypass the hook",
                )

    def test_on_gate_refines_free_text_then_accepts(self):
        session = "free-text-session"
        first = _run(
            {"session_id": session, "prompt_response": "just some answer"},
            gate_on=True,
            home=self.home,
        )
        self.assertEqual(first.get("decision"), "deny")
        self.assertIn("review your previous answer", first.get("reason", ""))

        second = _run(
            {"session_id": session, "prompt_response": "improved answer"},
            gate_on=True,
            home=self.home,
        )
        self.assertEqual(second.get("decision"), "allow")


if __name__ == "__main__":
    unittest.main()
