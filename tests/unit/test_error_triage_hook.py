"""Unit tests for src/mcp/error_triage_hook.py.

Drives the hook by piping a synthetic PostToolUse event JSON to its stdin
and inspecting stdout. Verifies (a) gate-off is silent, (b) gate-on emits
a structured additionalContext summary on failures, (c) successful tool
runs produce no output even when the gate is on.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK = REPO_ROOT / "src" / "mcp" / "error_triage_hook.py"


def _drive(event: dict, env_overrides: dict | None = None) -> tuple[int, str]:
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    result = subprocess.run(
        ["py", "-3.14", str(HOOK)],
        input=json.dumps(event),
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return result.returncode, result.stdout


def test_silent_when_flag_off():
    event = {
        "tool_name": "Bash",
        "tool_response": {"stderr": "error: undefined reference to `foo`", "exit_code": 1},
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_ERROR_TRIAGE": ""})
    assert rc == 0
    assert out.strip() == ""


def test_silent_on_success():
    event = {
        "tool_name": "Bash",
        "tool_response": {"stdout": "Build succeeded", "exit_code": 0},
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_ERROR_TRIAGE": "1"})
    assert rc == 0
    assert out.strip() == ""


def test_msvc_error_emits_structured_summary():
    event = {
        "tool_name": "Bash",
        "tool_response": {
            "stderr": (
                "C:\\proj\\src\\foo.cpp(42): error C2065: 'undefined_var': undeclared identifier\n"
                "C:\\proj\\src\\foo.cpp(43): warning C4101: 'unused': unreferenced local variable"
            ),
            "exit_code": 2,
        },
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_ERROR_TRIAGE": "1"})
    assert rc == 0
    payload = json.loads(out)
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "<wizard-error-triage>" in ctx
    assert "errors=1" in ctx
    assert "warnings=1" in ctx
    assert "C2065" in ctx
    assert "foo.cpp:42" in ctx


def test_pytest_failure_emits_summary():
    event = {
        "tool_name": "Bash",
        "tool_response": {
            "stdout": "FAILED tests/test_a.py::test_x - AssertionError: nope\nFAILED tests/test_b.py::test_y - some error",
            "exit_code": 1,
        },
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_ERROR_TRIAGE": "1"})
    payload = json.loads(out)
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "test_x" in ctx
    assert "tests/test_a.py" in ctx


def test_python_traceback_emits_summary():
    event = {
        "tool_name": "Bash",
        "tool_response": {
            "stderr": (
                "Traceback (most recent call last):\n"
                '  File "/proj/foo.py", line 10, in <module>\n'
                "    raise ValueError(\"nope\")\n"
                "ValueError: nope"
            ),
            "exit_code": 1,
        },
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_ERROR_TRIAGE": "1"})
    payload = json.loads(out)
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "/proj/foo.py:10" in ctx


def test_no_structured_errors_still_emits_card_when_failure_signal_present():
    # Failure signal: nonzero exit code, but no regex match. Should still
    # emit a card so Claude knows to look at raw output.
    event = {
        "tool_name": "Bash",
        "tool_response": {"stderr": "something cryptic happened", "exit_code": 137},
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_ERROR_TRIAGE": "1"})
    payload = json.loads(out)
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "errors=0" in ctx
    assert "no structured errors matched" in ctx


def test_dedupes_repeated_errors():
    # Same error mentioned 3 times shouldn't blow the summary up.
    event = {
        "tool_name": "Bash",
        "tool_response": {
            "stderr": "\n".join(["foo.cpp(1): error C2065: 'x': undeclared"] * 3),
            "exit_code": 2,
        },
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_ERROR_TRIAGE": "1"})
    payload = json.loads(out)
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "errors=1" in ctx  # dedup'd to 1
