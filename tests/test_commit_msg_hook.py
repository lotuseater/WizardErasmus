"""Unit tests for src/mcp/commit_msg_hook.py.

Drives the hook by piping JSON to its stdin and inspecting stdout. No
network, no real git operations beyond the synthetic tmp_path repo.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK = REPO_ROOT / "src" / "mcp" / "commit_msg_hook.py"


def _drive(event: dict, env_overrides: dict | None = None, cwd: Path | None = None) -> tuple[int, str]:
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    if cwd:
        env["CLAUDE_CODE_CWD"] = str(cwd)
    result = subprocess.run(
        ["py", "-3.14", str(HOOK)],
        input=json.dumps(event),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    return result.returncode, result.stdout


def _init_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    subprocess.run(["git", "commit", "--allow-empty", "-m", "init", "-q"], cwd=path, check=True)


def test_hook_silent_when_flag_off(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("# x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    event = {"tool_name": "Bash", "tool_input": {"command": "git commit -m \"\""}}
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_COMMIT_SCRIPT": ""}, cwd=tmp_path)
    assert rc == 0
    assert out.strip() == ""


def test_hook_silent_for_real_commit_message(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("# x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": "git commit -m \"feat(thing): genuine descriptive message\""},
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_COMMIT_SCRIPT": "1"}, cwd=tmp_path)
    assert rc == 0
    assert out.strip() == ""


def test_hook_blocks_and_suggests_on_placeholder(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("# x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": "git commit -m \"wip\""},
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_COMMIT_SCRIPT": "1"}, cwd=tmp_path)
    assert rc == 0
    payload = json.loads(out)
    assert payload["decision"] == "block"
    assert "docs" in payload["reason"]  # suggested message references the changed dir


def test_hook_silent_when_low_confidence(tmp_path):
    # No staged files → generator returns LOW_CONFIDENCE → hook stays silent.
    _init_repo(tmp_path)
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": "git commit -m \"wip\""},
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_COMMIT_SCRIPT": "1"}, cwd=tmp_path)
    assert rc == 0
    assert out.strip() == ""


def test_hook_ignores_non_bash_tool():
    event = {"tool_name": "Read", "tool_input": {"file_path": "x.txt"}}
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_COMMIT_SCRIPT": "1"})
    assert rc == 0
    assert out.strip() == ""


def test_hook_ignores_non_commit_bash():
    event = {"tool_name": "Bash", "tool_input": {"command": "ls -la"}}
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_COMMIT_SCRIPT": "1"})
    assert rc == 0
    assert out.strip() == ""


def test_empty_message_treated_as_placeholder(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": "git commit -m ''"},
    }
    rc, out = _drive(event, env_overrides={"WIZARD_TOKEN_G_COMMIT_SCRIPT": "1"}, cwd=tmp_path)
    assert rc == 0
    payload = json.loads(out)
    assert payload["decision"] == "block"
    assert payload["reason"].startswith("Placeholder")
