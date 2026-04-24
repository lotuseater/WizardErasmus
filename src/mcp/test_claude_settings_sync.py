from __future__ import annotations

import json
import os
from pathlib import Path

import claude_settings_sync as sync


def _command_targets(hook: dict, suffix: str) -> bool:
    command = str(hook.get("command") or "")
    normalized = command.replace("/", "\\").rstrip("'\"")
    return normalized.endswith(suffix)


def test_sync_settings_replaces_existing_precompact_hook(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreCompact": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "bash C:/old/precompact.sh",
                                    "timeout": 30,
                                }
                            ]
                        }
                    ]
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    target, backup = sync.sync_settings(settings)
    payload = json.loads(target.read_text(encoding="utf-8"))
    hook = payload["hooks"]["PreCompact"][0]["hooks"][0]

    assert backup.is_file()
    assert target == settings
    assert _command_targets(hook, "src\\mcp\\claude_precompact_hook.py")
    assert hook["timeout"] == 15
    if os.name == "nt":
        assert hook["shell"] == "powershell"
    assert "SessionStart" in payload["hooks"]
    assert any(
        _command_targets(h, "src\\mcp\\grep_prefetch_hook.py")
        for entry in payload["hooks"]["PostToolUse"]
        for h in entry.get("hooks", [])
        if isinstance(h, dict)
    )


def test_sync_settings_adds_missing_precompact(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"hooks": {}}, indent=2), encoding="utf-8")

    target, _ = sync.sync_settings(settings)
    payload = json.loads(target.read_text(encoding="utf-8"))

    assert "PreCompact" in payload["hooks"]
    assert payload["hooks"]["PreCompact"]
    assert "PreToolUse" in payload["hooks"]
    assert "UserPromptSubmit" in payload["hooks"]
    assert any(
        _command_targets(h, "src\\mcp\\claude_route_hint_hook.py")
        for entry in payload["hooks"]["UserPromptSubmit"]
        for h in entry.get("hooks", [])
        if isinstance(h, dict)
    )
    assert any(
        _command_targets(h, "src\\mcp\\skill_route_hint_hook.py")
        for entry in payload["hooks"]["UserPromptSubmit"]
        for h in entry.get("hooks", [])
        if isinstance(h, dict)
    )
    assert any(
        _command_targets(h, "src\\mcp\\hooks\\bash_bloat_guard_hook.py")
        for entry in payload["hooks"]["PreToolUse"]
        for h in entry.get("hooks", [])
        if isinstance(h, dict)
    )


def test_sync_settings_updates_existing_grep_prefetch_hook(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Grep",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python C:/old/grep_prefetch_hook.py",
                                    "timeout": 99,
                                }
                            ],
                        }
                    ]
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    target, _ = sync.sync_settings(settings)
    payload = json.loads(target.read_text(encoding="utf-8"))
    grep_hook = payload["hooks"]["PostToolUse"][0]["hooks"][0]

    assert _command_targets(grep_hook, "src\\mcp\\grep_prefetch_hook.py")
    assert grep_hook["timeout"] == 4
    if os.name == "nt":
        assert grep_hook["shell"] == "powershell"


def test_sync_settings_dedupes_same_matcher_hooks(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python C:/old/bash_bloat_guard_hook.py",
                                    "timeout": 99,
                                }
                            ],
                        },
                        {
                            "matcher": "Bash",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python C:/older/bash_bloat_guard_hook.py",
                                    "timeout": 3,
                                }
                            ],
                        },
                    ]
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    target, _ = sync.sync_settings(settings)
    payload = json.loads(target.read_text(encoding="utf-8"))
    bash_entries = [entry for entry in payload["hooks"]["PreToolUse"] if entry.get("matcher") == "Bash"]

    assert len(bash_entries) == 1
    bloat_hooks = [
        hook for hook in bash_entries[0]["hooks"]
        if isinstance(hook, dict) and _command_targets(hook, "src\\mcp\\hooks\\bash_bloat_guard_hook.py")
    ]
    assert len(bloat_hooks) == 1
    assert bloat_hooks[0]["timeout"] == 2
    if os.name == "nt":
        assert bloat_hooks[0]["shell"] == "powershell"
