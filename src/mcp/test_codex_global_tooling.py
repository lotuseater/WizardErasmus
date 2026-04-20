from __future__ import annotations

import json
import sys
from pathlib import Path

import codex_global_tooling as tooling


def test_repo_skill_names_includes_new_skill_pack():
    names = tooling.repo_skill_names()
    assert "repo-triage" in names
    assert "rollout-operator" in names


def test_build_hooks_config_for_syntax_check_contains_expected_matcher():
    payload = tooling.build_hooks_config(["syntax_check"], python_executable=sys.executable)
    entries = payload["hooks"]["PostToolUse"]
    assert entries[0]["matcher"] == "Edit|Write|MultiEdit"
    command = entries[0]["hooks"][0]["command"]
    assert "syntax_check_hook.py" in command


def test_install_skills_copies_selected_skill(tmp_path: Path):
    target = tmp_path / "skills"
    installed = tooling.install_skills(target_root=target, selected=["repo-triage"])
    assert len(installed) == 1
    assert (target / "repo-triage" / "SKILL.md").exists()


def test_install_hooks_writes_backup_when_file_exists(tmp_path: Path):
    hooks_path = tmp_path / "hooks.json"
    hooks_path.write_text("{\"hooks\":{}}\n", encoding="utf-8")
    backup_dir = tmp_path / "backup"

    tooling.install_hooks(
        hooks_path=hooks_path,
        enabled_hooks=["syntax_check"],
        python_executable=sys.executable,
        backup_dir=backup_dir,
    )

    payload = json.loads(hooks_path.read_text(encoding="utf-8"))
    assert "PostToolUse" in payload["hooks"]
    assert (backup_dir / "hooks.json.backup").exists()
