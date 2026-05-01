#!/usr/bin/env python3
"""Sync live Claude settings to the repo-owned Wizard hook pack."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_MCP = REPO_ROOT / "src" / "mcp"


def claude_home() -> Path:
    explicit = os.environ.get("CLAUDE_HOME")
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / ".claude"


def settings_path() -> Path:
    return claude_home() / "settings.json"


def backup_settings(path: Path | None = None) -> Path:
    target = path or settings_path()
    backups_dir = claude_home() / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = backups_dir / f"settings.wizard-backup-{stamp}.json"
    if target.exists():
        shutil.copy2(target, backup)
    else:
        backup.write_text("{}\n", encoding="utf-8")
    return backup


def _load_settings(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _command_entry(command: str, timeout: int, *, shell: str | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": "command", "command": command, "timeout": timeout}
    if shell:
        entry["shell"] = shell
    return entry


def _python_hook_command(script: Path) -> tuple[str, str | None]:
    if os.name == "nt":
        quoted = str(script).replace("'", "''")
        return f"& py -3.14 '{quoted}'", "powershell"
    return f"python {script}", None


def _hook_specs() -> list[tuple[str, str, str, int, str | None]]:
    route_hint_command, route_hint_shell = _python_hook_command(SRC_MCP / "claude_route_hint_hook.py")
    skill_hint_command, skill_hint_shell = _python_hook_command(SRC_MCP / "skill_route_hint_hook.py")
    slicing_hint_command, slicing_hint_shell = _python_hook_command(SRC_MCP / "large_file_slicing_hint_hook.py")
    cognitive_command, cognitive_shell = _python_hook_command(SRC_MCP / "cognitive_pulse_hook.py")
    session_start_command, session_start_shell = _python_hook_command(SRC_MCP / "session_start_hook.py")
    bash_bloat_command, bash_bloat_shell = _python_hook_command(SRC_MCP / "hooks" / "bash_bloat_guard_hook.py")
    pretool_cache_command, pretool_cache_shell = _python_hook_command(SRC_MCP / "hooks" / "pretool_cache_hook.py")
    posttool_cache_command, posttool_cache_shell = _python_hook_command(SRC_MCP / "hooks" / "posttool_cache_hook.py")
    edit_invalidate_command, edit_invalidate_shell = _python_hook_command(SRC_MCP / "hooks" / "edit_invalidate_hook.py")
    bash_chain_command, bash_chain_shell = _python_hook_command(SRC_MCP / "bash_chain_hook.py")
    grep_prefetch_command, grep_prefetch_shell = _python_hook_command(SRC_MCP / "grep_prefetch_hook.py")
    precompact_command, precompact_shell = _python_hook_command(SRC_MCP / "claude_precompact_hook.py")
    return [
        ("UserPromptSubmit", "", route_hint_command, 10, route_hint_shell),
        ("UserPromptSubmit", "", skill_hint_command, 10, skill_hint_shell),
        ("UserPromptSubmit", "", slicing_hint_command, 10, slicing_hint_shell),
        ("UserPromptSubmit", "", cognitive_command, 12, cognitive_shell),
        ("SessionStart", "", session_start_command, 30, session_start_shell),
        (
            "PreToolUse",
            "Bash",
            bash_bloat_command,
            8,
            bash_bloat_shell,
        ),
        (
            "PreToolUse",
            "Read|Grep|Glob|Bash|mcp__wizard__project_detect|mcp__plugin_serena_serena__find_symbol|mcp__plugin_serena_serena__get_symbols_overview",
            pretool_cache_command,
            8,
            pretool_cache_shell,
        ),
        (
            "PostToolUse",
            "Read|Grep|Glob|Bash|mcp__wizard__project_detect|mcp__plugin_serena_serena__find_symbol|mcp__plugin_serena_serena__get_symbols_overview",
            posttool_cache_command,
            8,
            posttool_cache_shell,
        ),
        (
            "PostToolUse",
            "Edit|Write|MultiEdit|NotebookEdit|Bash",
            edit_invalidate_command,
            10,
            edit_invalidate_shell,
        ),
        ("PostToolUse", "Bash", bash_chain_command, 10, bash_chain_shell),
        ("PostToolUse", "Grep", grep_prefetch_command, 8, grep_prefetch_shell),
        ("PreCompact", "", precompact_command, 15, precompact_shell),
    ]


def _script_basename(command: str) -> str:
    text = (command or "").replace("\\", "/").strip()
    if not text:
        return ""
    parts = [part for part in text.split() if part]
    target = parts[-1] if parts else text
    return Path(target.strip("\"'")).name.lower()


def _replaceable_existing_command(event_name: str, desired_name: str, existing_command: str) -> bool:
    current_name = _script_basename(existing_command)
    if current_name == desired_name:
        return True
    if event_name == "PreCompact":
        return "precompact" in (existing_command or "").lower()
    return False


def _ensure_hook_command(
    settings: dict[str, Any],
    event_name: str,
    matcher: str,
    command: str,
    timeout: int,
    shell: str | None = None,
) -> None:
    hooks = settings.setdefault("hooks", {})
    bucket = hooks.setdefault(event_name, [])
    if not isinstance(bucket, list):
        bucket = hooks[event_name] = []

    desired_entry = _command_entry(command, timeout, shell=shell)
    desired_name = _script_basename(command)

    for matcher_entry in bucket:
        if not isinstance(matcher_entry, dict):
            continue
        entry_matcher = matcher_entry.get("matcher", "")
        if str(entry_matcher or "") != matcher:
            continue
        hook_list = matcher_entry.get("hooks")
        if not isinstance(hook_list, list):
            hook_list = matcher_entry["hooks"] = []
        for idx, hook in enumerate(hook_list):
            if not isinstance(hook, dict):
                continue
            if not _replaceable_existing_command(
                event_name, desired_name, str(hook.get("command") or "")
            ):
                continue
            hook_list[idx] = desired_entry
            return
        hook_list.append(desired_entry)
        return

    entry: dict[str, Any] = {"hooks": [desired_entry]}
    if matcher:
        entry["matcher"] = matcher
    bucket.append(entry)


def _ensure_token_saving_hooks(settings: dict[str, Any]) -> None:
    for event_name, matcher, command, timeout, shell in _hook_specs():
        _ensure_hook_command(settings, event_name, matcher, command, timeout, shell=shell)


def _dedupe_hooks(settings: dict[str, Any]) -> None:
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return
    preferred_root = str(SRC_MCP).replace("\\", "/").lower()
    for event_name, bucket in list(hooks.items()):
        if not isinstance(bucket, list):
            continue
        merged: dict[str, list[dict[str, Any]]] = {}
        order: list[str] = []
        for matcher_entry in bucket:
            if not isinstance(matcher_entry, dict):
                continue
            matcher = str(matcher_entry.get("matcher", "") or "")
            hook_list = matcher_entry.get("hooks")
            if not isinstance(hook_list, list):
                hook_list = []
            if matcher not in merged:
                merged[matcher] = []
                order.append(matcher)
            merged[matcher].extend(hook for hook in hook_list if isinstance(hook, dict))
        normalized_bucket: list[dict[str, Any]] = []
        for matcher in order:
            chosen: dict[str, tuple[int, int, dict[str, Any]]] = {}
            first_seen_order: list[str] = []
            for idx, hook in enumerate(merged.get(matcher, [])):
                command = str(hook.get("command") or "")
                key = _script_basename(command) or command
                normalized_command = command.replace("\\", "/").lower()
                score = idx
                if preferred_root and preferred_root in normalized_command:
                    score += 10_000
                if key not in chosen:
                    first_seen_order.append(key)
                best = chosen.get(key)
                if best is None or score >= best[0]:
                    chosen[key] = (score, idx, hook)
            deduped = [chosen[key][2] for key in first_seen_order if key in chosen]
            if not deduped:
                continue
            entry: dict[str, Any] = {"hooks": deduped}
            if matcher:
                entry["matcher"] = matcher
            normalized_bucket.append(entry)
        hooks[event_name] = normalized_bucket


def sync_settings(path: Path | None = None) -> tuple[Path, Path]:
    target = path or settings_path()
    backup = backup_settings(target)
    settings = _load_settings(target)
    _ensure_token_saving_hooks(settings)
    _dedupe_hooks(settings)
    _ensure_token_saving_hooks(settings)
    _dedupe_hooks(settings)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(settings, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
    return target, backup


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync live Claude settings to the repo-owned Wizard hooks.")
    parser.add_argument("--write", action="store_true", help="Apply changes to ~/.claude/settings.json")
    parser.add_argument("--print", dest="print_result", action="store_true", help="Print the resulting settings JSON")
    args = parser.parse_args(argv)

    if args.write:
        target, backup = sync_settings()
        payload = {"settings": str(target), "backup": str(backup), "applied": True}
    else:
        payload = _load_settings(settings_path())
        _ensure_token_saving_hooks(payload)
        if not args.print_result:
            print(json.dumps({"applied": False, "token_saving_hooks_synced": True}, indent=2))
            return 0

    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
