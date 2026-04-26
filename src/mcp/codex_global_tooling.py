from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_ROOT = REPO_ROOT / "skills"

HOOK_DEFINITIONS: dict[str, dict[str, Any]] = {
    "edit_safety": {
        "event": "PostToolUse",
        "matcher": "Edit|Write|MultiEdit",
        "script": REPO_ROOT / "src" / "mcp" / "codex_edit_safety_hook.py",
        "runner": False,
    },
    "syntax_check": {
        "event": "PostToolUse",
        "matcher": "Edit|Write|MultiEdit",
        "script": REPO_ROOT / "src" / "mcp" / "syntax_check_hook.py",
    },
    "edit_quality": {
        "event": "PostToolUse",
        "matcher": "Edit|Write|MultiEdit",
        "script": REPO_ROOT / "src" / "mcp" / "edit_quality_hook.py",
    },
    "visual_verify": {
        "event": "PostToolUse",
        "matcher": "Bash|exec_command",
        "script": REPO_ROOT / "src" / "mcp" / "visual_verify_hook.py",
    },
    "commit_guard": {
        "event": "PreToolUse",
        "matcher": "Bash|exec_command",
        "script": REPO_ROOT / "src" / "mcp" / "commit_guard_hook.py",
    },
}

HOOK_RUNNER = REPO_ROOT / "src" / "mcp" / "codex_failopen_hook_runner.py"

HOOK_PROFILES: dict[str, list[str]] = {
    "global_safe": ["edit_safety"],
    "quality_only": ["edit_safety"],
    "visual_stage": ["edit_safety", "visual_verify"],
    "commit_stage": ["edit_safety", "commit_guard"],
    "refactor_safe": ["edit_safety"],
    "full_stage": ["edit_safety", "visual_verify", "commit_guard"],
}


def repo_skill_dirs(source_root: Path | None = None) -> list[Path]:
    root = source_root or SKILLS_ROOT
    if not root.exists():
        return []
    out = [
        path for path in root.iterdir()
        if path.is_dir() and (path / "SKILL.md").exists()
    ]
    return sorted(out, key=lambda path: path.name.lower())


def repo_skill_names(source_root: Path | None = None) -> list[str]:
    return [path.name for path in repo_skill_dirs(source_root)]


def install_skills(
    *,
    target_root: Path,
    selected: list[str] | None = None,
    source_root: Path | None = None,
) -> list[Path]:
    root = source_root or SKILLS_ROOT
    available = {path.name: path for path in repo_skill_dirs(root)}
    chosen = selected or sorted(available.keys())
    installed: list[Path] = []
    target_root.mkdir(parents=True, exist_ok=True)
    for name in chosen:
        if name not in available:
            raise ValueError(f"unknown skill: {name}")
        src = available[name]
        dst = target_root / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
        installed.append(dst)
    return installed


def build_hooks_config(
    enabled_hooks: list[str],
    *,
    python_executable: str,
) -> dict[str, Any]:
    grouped: dict[str, dict[str, list[dict[str, str]]]] = {}
    for hook_name in enabled_hooks:
        definition = HOOK_DEFINITIONS.get(hook_name)
        if definition is None:
            raise ValueError(f"unknown native hook: {hook_name}")
        event = definition["event"]
        matcher = definition["matcher"]
        if definition.get("runner", True):
            command = f'"{python_executable}" "{HOOK_RUNNER}" "{definition["script"]}"'
        else:
            command = f'"{python_executable}" "{definition["script"]}"'
        event_bucket = grouped.setdefault(event, {})
        matcher_bucket = event_bucket.setdefault(matcher, [])
        matcher_bucket.append({
            "type": "command",
            "command": command,
        })

    hooks: dict[str, list[dict[str, Any]]] = {}
    for event, matcher_map in grouped.items():
        hooks[event] = [
            {"matcher": matcher, "hooks": entries}
            for matcher, entries in sorted(matcher_map.items())
        ]
    return {"hooks": hooks}


def resolve_enabled_hooks(
    *,
    enabled_hooks: list[str] | None = None,
    profile: str = "",
) -> list[str]:
    selected: list[str] = []
    seen: set[str] = set()
    if profile:
        profile_hooks = HOOK_PROFILES.get(profile)
        if profile_hooks is None:
            raise ValueError(f"unknown native hook profile: {profile}")
        for hook_name in profile_hooks:
            if hook_name not in seen:
                selected.append(hook_name)
                seen.add(hook_name)
    for hook_name in enabled_hooks or []:
        if hook_name not in HOOK_DEFINITIONS:
            raise ValueError(f"unknown native hook: {hook_name}")
        if hook_name not in seen:
            selected.append(hook_name)
            seen.add(hook_name)
    return selected


def install_hooks(
    *,
    hooks_path: Path,
    enabled_hooks: list[str] | None = None,
    profile: str = "",
    python_executable: str,
    backup_dir: Path | None = None,
) -> Path:
    hooks_path.parent.mkdir(parents=True, exist_ok=True)
    if hooks_path.exists():
        backup_target = (backup_dir or hooks_path.parent)
        backup_target.mkdir(parents=True, exist_ok=True)
        backup_path = backup_target / f"{hooks_path.name}.backup"
        shutil.copy2(hooks_path, backup_path)
    resolved = resolve_enabled_hooks(enabled_hooks=enabled_hooks, profile=profile)
    payload = build_hooks_config(resolved, python_executable=python_executable)
    hooks_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return hooks_path


def read_hooks_summary(hooks_path: Path) -> dict[str, Any]:
    if not hooks_path.exists():
        return {"exists": False, "events": {}}
    payload = json.loads(hooks_path.read_text(encoding="utf-8"))
    hooks = payload.get("hooks", {}) if isinstance(payload, dict) else {}
    summary: dict[str, list[str]] = {}
    if isinstance(hooks, dict):
        for event, entries in hooks.items():
            if not isinstance(entries, list):
                continue
            summary[event] = [
                str(item.get("matcher", ""))
                for item in entries
                if isinstance(item, dict)
            ]
    commands: dict[str, list[str]] = {}
    if isinstance(hooks, dict):
        for event, entries in hooks.items():
            if not isinstance(entries, list):
                continue
            commands[event] = []
            for item in entries:
                if not isinstance(item, dict):
                    continue
                for hook_entry in item.get("hooks", []):
                    if isinstance(hook_entry, dict) and isinstance(hook_entry.get("command"), str):
                        commands[event].append(hook_entry["command"])
    return {"exists": True, "events": summary, "commands": commands}
