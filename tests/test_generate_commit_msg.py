"""Unit tests for scripts/generate_commit_msg.py.

Uses synthetic in-memory repos to avoid coupling to the live repo state.
Each test stages a specific file mix and asserts the output meets the
Phase G assertion gates: valid verb, scope-or-summary present, ≤72 chars.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "generate_commit_msg", REPO_ROOT / "scripts" / "generate_commit_msg.py"
)
assert SPEC and SPEC.loader
gcm = importlib.util.module_from_spec(SPEC)
sys.modules["generate_commit_msg"] = gcm
SPEC.loader.exec_module(gcm)


def _init_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    # Empty initial commit so HEAD exists.
    subprocess.run(["git", "commit", "--allow-empty", "-m", "init", "-q"], cwd=path, check=True)


def _stage(path: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)


def test_test_only_diff_uses_test_verb(tmp_path):
    _init_repo(tmp_path)
    _stage(tmp_path, {
        "tests/test_thing.py": "def test_x():\n    assert True\n",
        "tests/test_other.py": "def test_y():\n    assert True\n",
    })
    msg, reasons = gcm.generate(tmp_path)
    assert msg, f"got LOW_CONFIDENCE: {reasons}"
    assert msg.startswith("test"), msg


def test_docs_only_diff_uses_docs_verb(tmp_path):
    _init_repo(tmp_path)
    _stage(tmp_path, {
        "docs/intro.md": "# Hi\n",
        "docs/api.md": "# API\n",
    })
    msg, _ = gcm.generate(tmp_path)
    assert msg.startswith("docs"), msg


def test_python_source_change_defaults_to_feat(tmp_path):
    _init_repo(tmp_path)
    _stage(tmp_path, {
        "src/mcp/widget.py": "def widget():\n    return 1\n",
    })
    msg, _ = gcm.generate(tmp_path)
    assert msg.startswith("feat"), msg


def test_no_staged_files_returns_low_confidence(tmp_path):
    _init_repo(tmp_path)
    msg, reasons = gcm.generate(tmp_path)
    assert msg == ""
    assert "no staged files" in reasons[0]


def test_sprawling_diff_returns_low_confidence(tmp_path):
    _init_repo(tmp_path)
    files: dict[str, str] = {}
    # 26 files across 5 different top-level dirs — sprawling.
    for i in range(6):
        files[f"src/a/f{i}.py"] = "x = 1\n"
    for i in range(6):
        files[f"tests/b/f{i}.py"] = "y = 2\n"
    for i in range(6):
        files[f"docs/c/f{i}.md"] = "z\n"
    for i in range(6):
        files[f"scripts/d/f{i}.py"] = "w = 3\n"
    for i in range(6):
        files[f"ai_wrappers/e/f{i}.py"] = "v = 4\n"
    _stage(tmp_path, files)
    msg, reasons = gcm.generate(tmp_path)
    assert msg == ""
    assert "sprawling" in reasons[0]


def test_message_under_72_chars(tmp_path):
    _init_repo(tmp_path)
    _stage(tmp_path, {
        "src/mcp/very_long_module_name_indeed.py": "x = 1\n",
    })
    msg, _ = gcm.generate(tmp_path)
    assert msg, "expected a message"
    assert len(msg) <= 72, f"message too long: {len(msg)} chars: {msg}"


def test_scope_picked_from_subdir(tmp_path):
    _init_repo(tmp_path)
    _stage(tmp_path, {
        "src/team_app/worker.cpp": "int x = 1;\n",
        "src/team_app/worker.h": "extern int x;\n",
    })
    msg, _ = gcm.generate(tmp_path)
    assert "team_app" in msg, msg


def test_cli_emits_low_confidence_to_stdout(tmp_path):
    _init_repo(tmp_path)
    # No staged files → LOW_CONFIDENCE on stdout, exit code 2.
    result = subprocess.run(
        ["py", "-3.14", str(REPO_ROOT / "scripts" / "generate_commit_msg.py"), "--cwd", str(tmp_path)],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 2
    assert result.stdout.startswith("LOW_CONFIDENCE")


def test_cli_emits_message_on_real_diff(tmp_path):
    _init_repo(tmp_path)
    _stage(tmp_path, {"docs/x.md": "# x\n"})
    result = subprocess.run(
        ["py", "-3.14", str(REPO_ROOT / "scripts" / "generate_commit_msg.py"), "--cwd", str(tmp_path)],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0
    assert result.stdout.strip().startswith("docs")
