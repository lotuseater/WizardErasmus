from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


HOOK = Path(__file__).resolve().parent / "claude_route_hint_hook.py"


def _run_hook(event: dict, env_overrides: dict | None = None) -> dict:
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    r = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
    )
    parsed = None
    if r.stdout.strip():
        parsed = json.loads(r.stdout)
    return {"stdout": r.stdout, "stderr": r.stderr, "parsed": parsed}


def test_safe_cheap_prompt_writes_hint(tmp_path):
    result = _run_hook(
        {"prompt": "draft a commit message from this diff summary", "cwd": r"C:\Repo", "session_id": "sess-1"},
        {"CLAUDE_HOME": str(tmp_path)},
    )
    assert result["stdout"].strip() == ""
    hint_path = tmp_path / "wizard_sidecars" / "route_hints" / "latest.json"
    assert hint_path.is_file()


def test_debug_stdout_can_be_enabled(tmp_path):
    result = _run_hook(
        {"prompt": "draft a commit message from this diff summary", "cwd": r"C:\Repo", "session_id": "sess-1"},
        {"CLAUDE_HOME": str(tmp_path), "WIZARD_HOOK_DEBUG_STDOUT": "1"},
    )
    assert result["parsed"] is not None
    assert result["parsed"]["hint_written"] is True


def test_deep_prompt_stays_silent(tmp_path):
    result = _run_hook(
        {"prompt": "debug the architecture-level root cause across modules", "cwd": r"C:\Repo", "session_id": "sess-1"},
        {"CLAUDE_HOME": str(tmp_path)},
    )
    assert result["stdout"].strip() == ""
