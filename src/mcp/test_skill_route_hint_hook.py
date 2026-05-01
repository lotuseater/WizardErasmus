from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


HOOK = Path(__file__).resolve().parent / "skill_route_hint_hook.py"


def _run_hook(event: dict, env_overrides: dict | None = None) -> dict:
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    result = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
    )
    parsed = json.loads(result.stdout) if result.stdout.strip() else None
    return {"returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr, "parsed": parsed}


def test_skill_route_hint_hook_writes_hint(tmp_path):
    result = _run_hook(
        {"prompt": "please inspect cache misses and token savings", "cwd": r"C:\Repo", "session_id": "s1"},
        {"CLAUDE_HOME": str(tmp_path)},
    )
    assert result["returncode"] == 0
    assert result["stdout"].strip() == ""
    hint_path = tmp_path / "wizard_sidecars" / "skill_hints" / "latest.json"
    assert hint_path.is_file()


def test_skill_route_hint_hook_debug_stdout_can_be_enabled(tmp_path):
    result = _run_hook(
        {"prompt": "please inspect cache misses and token savings", "cwd": r"C:\Repo", "session_id": "s1"},
        {"CLAUDE_HOME": str(tmp_path), "WIZARD_HOOK_DEBUG_STDOUT": "1"},
    )
    assert result["returncode"] == 0
    assert result["parsed"] is not None
    assert result["parsed"]["skill_hint_written"] is True


def test_skill_route_hint_hook_ignores_low_confidence(tmp_path):
    result = _run_hook(
        {"prompt": "hello", "cwd": r"C:\Repo", "session_id": "s1"},
        {"CLAUDE_HOME": str(tmp_path)},
    )
    assert result["returncode"] == 0
    assert result["stdout"].strip() == ""


def test_skill_route_hint_hook_fail_opens_when_sidecar_unwritable(tmp_path):
    blocked_home = tmp_path / "claude-home-file"
    blocked_home.write_text("not a directory", encoding="utf-8")

    result = _run_hook(
        {"prompt": "please inspect cache misses and token savings", "cwd": r"C:\Repo", "session_id": "s1"},
        {"CLAUDE_HOME": str(blocked_home)},
    )

    assert result["returncode"] == 0
    assert result["stdout"].strip() == ""
