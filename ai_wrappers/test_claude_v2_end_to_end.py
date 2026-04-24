"""End-to-end integration test for the v2 wrapper.

Exercises the full path: shell invocation → wrapper → mock claude.exe,
verifying that the wrapper appends the correct --model / --effort flags for
each Fast-Lane family under WIZARD_CLAUDE_ROUTE_V2=1, and that it passes
args through unchanged when the gate is off.

The mock claude.exe is a .cmd file that writes the full argv vector to a
capture JSON file and exits 0. We set WIZARD_CLAUDE_REAL_EXE so the
wrapper's resolver picks it up, bypassing the real binary entirely.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
V2_WRAPPER = REPO_ROOT / "ai_wrappers" / "claude_cli_wrapper_v2.py"


def _write_mock_claude_exe(tmp_path: Path, capture_path: Path) -> Path:
    """Create a .cmd mock that dumps its argv to ``capture_path`` as JSON."""
    # Use a helper Python script for argv capture (reliable argv parsing),
    # wrapped in a .cmd that invokes it with the full forwarded args.
    helper_py = tmp_path / "_capture_argv.py"
    helper_py.write_text(
        f"""import json, sys
from pathlib import Path
Path(r\"{capture_path}\").write_text(json.dumps(sys.argv[1:]), encoding='utf-8')
""",
        encoding="utf-8",
    )
    mock_cmd = tmp_path / "mock_claude.cmd"
    mock_cmd.write_text(
        f"@echo off\r\npy -3.14 \"{helper_py}\" %*\r\nexit /b 0\r\n",
        encoding="utf-8",
    )
    return mock_cmd


def _run_wrapper(args: list[str], env_overrides: dict[str, str]) -> tuple[int, list[str]]:
    env = os.environ.copy()
    env.update(env_overrides)
    result = subprocess.run(
        ["py", "-3.14", str(V2_WRAPPER), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.returncode, result.stderr.splitlines()


@pytest.fixture
def capture_env(tmp_path):
    """Provide a tmp mock + capture file and return (mock_path, capture_path)."""
    capture = tmp_path / "argv.json"
    mock = _write_mock_claude_exe(tmp_path, capture)
    return mock, capture


def _extract_flag_value(argv: list[str], flag: str) -> str | None:
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            return argv[i + 1]
    return None


def test_continuation_prompt_gets_haiku_and_low_effort_when_v2_on(capture_env):
    mock, capture = capture_env
    env = {
        "WIZARD_CLAUDE_REAL_EXE": str(mock),
        "WIZARD_CLAUDE_ROUTE_V2": "1",
        # Keep env clean of upstream toggles.
        "WIZARD_CLAUDE_PROFILE": "",
    }
    rc, _ = _run_wrapper(["-p", "please continue"], env)
    assert rc == 0, "wrapper should exit 0"
    assert capture.exists(), "mock claude.exe should have been called"
    argv = json.loads(capture.read_text(encoding="utf-8"))
    assert _extract_flag_value(argv, "--model") == "haiku"
    assert _extract_flag_value(argv, "--effort") == "low"


def test_continuation_keeps_effort_only_when_v2_off(capture_env):
    mock, capture = capture_env
    env = {
        "WIZARD_CLAUDE_REAL_EXE": str(mock),
        # No WIZARD_CLAUDE_ROUTE_V2 set
        "WIZARD_CLAUDE_PROFILE": "",
    }
    # Explicitly unset the gate in case it's in the parent env.
    env.setdefault("WIZARD_CLAUDE_ROUTE_V2", "")
    rc, _ = _run_wrapper(["-p", "please continue"], env)
    assert rc == 0
    argv = json.loads(capture.read_text(encoding="utf-8"))
    # Production behavior: effort=low but no model override.
    assert _extract_flag_value(argv, "--effort") == "low"
    assert _extract_flag_value(argv, "--model") is None


def test_orchestration_prompt_routes_to_sonnet_when_v2_on(capture_env):
    mock, capture = capture_env
    env = {
        "WIZARD_CLAUDE_REAL_EXE": str(mock),
        "WIZARD_CLAUDE_ROUTE_V2": "1",
        "WIZARD_CLAUDE_PROFILE": "",
    }
    prompt = "You are Wizard Erasmus, leading a small software team in Team App. Provide a concrete plan."
    rc, _ = _run_wrapper(["-p", prompt], env)
    assert rc == 0
    argv = json.loads(capture.read_text(encoding="utf-8"))
    assert _extract_flag_value(argv, "--model") == "sonnet"


def test_orchestration_untouched_when_v2_off(capture_env):
    mock, capture = capture_env
    env = {
        "WIZARD_CLAUDE_REAL_EXE": str(mock),
        "WIZARD_CLAUDE_ROUTE_V2": "",
        "WIZARD_CLAUDE_PROFILE": "",
    }
    prompt = "You are Wizard Erasmus, provide a plan."
    rc, _ = _run_wrapper(["-p", prompt], env)
    assert rc == 0
    argv = json.loads(capture.read_text(encoding="utf-8"))
    # No orchestration routing when gate is off → no --model added.
    assert _extract_flag_value(argv, "--model") is None


def test_commit_message_prompt_routes_to_haiku_low_effort(capture_env):
    # commit_message prompts already route via SAFE_CHEAP_PATTERNS in
    # production; this just confirms the v2 wrapper preserves that behavior.
    mock, capture = capture_env
    env = {
        "WIZARD_CLAUDE_REAL_EXE": str(mock),
        "WIZARD_CLAUDE_PROFILE": "",
    }
    rc, _ = _run_wrapper(["-p", "please write a commit message"], env)
    assert rc == 0
    argv = json.loads(capture.read_text(encoding="utf-8"))
    assert _extract_flag_value(argv, "--model") == "haiku"
    assert _extract_flag_value(argv, "--effort") == "low"


def test_deep_prompt_left_alone(capture_env):
    mock, capture = capture_env
    env = {
        "WIZARD_CLAUDE_REAL_EXE": str(mock),
        "WIZARD_CLAUDE_ROUTE_V2": "1",  # V2 on — deep must still win
        "WIZARD_CLAUDE_PROFILE": "",
    }
    rc, _ = _run_wrapper(["-p", "please debug the scheduler race"], env)
    assert rc == 0
    argv = json.loads(capture.read_text(encoding="utf-8"))
    # Deep class → no model/effort override injected.
    assert _extract_flag_value(argv, "--model") is None
    assert _extract_flag_value(argv, "--effort") is None
