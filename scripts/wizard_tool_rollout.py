#!/usr/bin/env python3
"""
Safe Wizard tool rollout helper.

Creates one-step-at-a-time rollout packs, disposable sandbox projects,
and direct bridge/preflight canaries without changing a user's live
global settings automatically.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from datetime import datetime
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_DIR = REPO_ROOT / "src" / "mcp"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))


CODEX_HOME = (Path.home() / ".codex").resolve()
REPO_SKILLS_DIR = REPO_ROOT / "skills"
GLOBAL_SKILLS_DIR = CODEX_HOME / "skills"
SKILL_PACK_STATE_DIR = CODEX_HOME / "skill-pack-state"
SKILL_PACK_STATE_PATH = SKILL_PACK_STATE_DIR / "wizard-skill-pack.json"
SKILL_SETS_PATH = REPO_ROOT / "config" / "tool_rollout" / "skill_sets.json"
AGENT_OPENAI_REQUIRED_KEYS = (
    "display_name",
    "short_description",
    "default_prompt",
)
WIZARD_SERVER_NAMES = {
    "wizard",
    "wizard-codex",
    "wizard-codex-rollout",
}
LADDER_PATH = REPO_ROOT / "config" / "tool_rollout" / "ladder.json"
VISUAL_PILOT_HIGH_SIGNAL_PROMPT = (
    "Please fix the same build error again in launch_profile_utils.cpp "
    "and explain the root cause briefly."
)
FALLBACK_SAFE_FILTERED_DEFAULT_TOOLS = [
    "kb_status",
    "search_symbols",
    "smart_context",
    "recall_lessons",
]
FALLBACK_SAFE_FILTERED_PROMOTION_CANDIDATE_TOOLS = [
    "kb_status",
    "search_symbols",
    "smart_context",
    "recall_lessons",
    "get_project_notes",
    "recall_procedure",
    "cognitive_pulse",
    "prepare_context",
    "error_diagnosis",
    "tool_usage_stats",
    "project_detect",
    "codex_history_report",
    "memory_hygiene_report",
    "cache_hotspots",
    "cache_stats",
]


def resolve_wizard_binary_path() -> Path:
    from wizard_binary import resolve_binary_path

    return resolve_binary_path()


def _codex_preflight_module():
    import codex_preflight

    return codex_preflight


def _portable_tier0_main(argv: list[str]) -> int:
    script_path = Path(__file__).with_name("portable_tier0_pack.py")
    spec = importlib.util.spec_from_file_location("portable_tier0_pack", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"failed to load portable Tier 0 helper: {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return int(module.main(argv))


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _load_skill_sets() -> dict[str, list[str]]:
    payload = _load_json(SKILL_SETS_PATH)
    if not isinstance(payload, dict):
        return {}
    result: dict[str, list[str]] = {}
    for key, value in payload.items():
        if not isinstance(key, str) or not isinstance(value, list):
            continue
        names = [str(item).strip() for item in value if str(item).strip()]
        if names:
            result[key] = names
    return result


def _write_json(path: Path, payload: dict[str, Any] | list[Any]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")


def _write_text(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        handle.write(content)


def _write_executable_text(path: Path, content: str):
    _write_text(path, content)
    path.chmod(path.stat().st_mode | 0o111)


def _workspace_roots(raw_roots: list[str] | None, default_root: Path) -> list[Path]:
    roots = [Path(item).expanduser().resolve() for item in (raw_roots or []) if item.strip()]
    if not roots:
        roots = [default_root.resolve()]

    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        unique.append(root)
    return unique


def _yaml_list_block(key: str, values: list[str]) -> list[str]:
    if not values:
        return [f"{key}: []"]
    lines = [f"{key}:"]
    for value in values:
        lines.append(f"  - {json.dumps(value)}")
    return lines


def _rollout_config_text(workspace_roots: list[Path], audit_path: Path) -> str:
    lines = [
        "# Generated safe rollout config for Wizard Codex bridge/preflight.",
        "# Keep the workspace list tight and machine-local.",
        "",
    ]
    lines.extend(_yaml_list_block("workspaces", [str(root) for root in workspace_roots]))
    lines.extend([
        "audit:",
        f"  path: {json.dumps(str(audit_path))}",
        "dab:",
        '  python: "python"',
        f"  script: {json.dumps(str(REPO_ROOT / 'src' / 'automation' / 'python' / 'dab.py'))}",
        "",
    ])
    return "\n".join(lines)


def _write_rollout_config(path: Path, workspace_roots: list[Path]) -> Path:
    audit_path = path.parent / "wizard-rollout.audit.log"
    _write_text(path, _rollout_config_text(workspace_roots, audit_path))
    return path


def _load_ladder() -> dict[str, Any]:
    return _load_json(LADDER_PATH)


def _tool_list_from_ladder(key: str, fallback: list[str]) -> list[str]:
    ladder = _load_ladder()
    raw = ladder.get(key, [])
    if isinstance(raw, list):
        values = [str(item).strip() for item in raw if str(item).strip()]
        if values:
            return values
    return list(fallback)


def _current_safe_filtered_tools() -> list[str]:
    return _tool_list_from_ladder(
        "safe_filtered_default_tools",
        FALLBACK_SAFE_FILTERED_DEFAULT_TOOLS,
    )


def _promotion_candidate_safe_filtered_tools() -> list[str]:
    return _tool_list_from_ladder(
        "safe_filtered_promotion_candidate_tools",
        FALLBACK_SAFE_FILTERED_PROMOTION_CANDIDATE_TOOLS,
    )


def _steps_by_id() -> dict[str, dict[str, Any]]:
    ladder = _load_ladder()
    return {
        step["id"]: step
        for step in ladder.get("steps", [])
    }


def _all_step_ids() -> list[str]:
    ladder = _load_ladder()
    return [step["id"] for step in ladder.get("steps", [])]


def _visual_stages() -> list[dict[str, Any]]:
    ladder = _load_ladder()
    stages = ladder.get("visual_stages", [])
    if not isinstance(stages, list):
        return []
    result: list[dict[str, Any]] = []
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        stage_id = str(stage.get("id", "")).strip()
        if not stage_id:
            continue
        tools = [str(item).strip() for item in stage.get("tools", []) if str(item).strip()]
        result.append({
            "id": stage_id,
            "tools": tools,
            "policy": str(stage.get("policy", "")).strip(),
            "canary": str(stage.get("canary", "")).strip(),
        })
    return result


def _visual_stages_by_id() -> dict[str, dict[str, Any]]:
    return {stage["id"]: stage for stage in _visual_stages()}


def _all_visual_stage_ids() -> list[str]:
    return [stage["id"] for stage in _visual_stages()]


def _visual_stage_index(stage_id: str) -> int:
    ids = _all_visual_stage_ids()
    if stage_id not in ids:
        raise ValueError(f"Unknown visual stage: {stage_id}")
    return ids.index(stage_id)


def _cumulative_visual_stage_tools(stage_id: str) -> list[str]:
    tools: list[str] = []
    for stage in _visual_stages()[:_visual_stage_index(stage_id) + 1]:
        for tool_name in stage["tools"]:
            if tool_name not in tools:
                tools.append(tool_name)
    return tools


def _baseline_visual_stage_id(stage_id: str) -> str:
    index = _visual_stage_index(stage_id)
    if index == 0:
        return ""
    return _all_visual_stage_ids()[index - 1]


def _validate_visual_stage_progression(stage_id: str, active_stage: str = "", *, force_nonsequential: bool = False):
    ids = _all_visual_stage_ids()
    if stage_id not in ids:
        raise ValueError(f"Unknown visual stage: {stage_id}")
    if not active_stage:
        if force_nonsequential:
            return
        if _visual_stage_index(stage_id) > 0:
            raise ValueError(
                f"{stage_id} requires earlier visual stage {_baseline_visual_stage_id(stage_id)} to be active first"
            )
        return
    if active_stage not in ids:
        raise ValueError(f"Unknown active visual stage: {active_stage}")
    active_index = _visual_stage_index(active_stage)
    target_index = _visual_stage_index(stage_id)
    if target_index == active_index:
        return
    if force_nonsequential:
        return
    if target_index != active_index + 1:
        expected = _baseline_visual_stage_id(stage_id)
        raise ValueError(
            f"{stage_id} expects active visual stage {expected or '(none)'}; found {active_stage}"
        )


def _parse_step_csv(raw: str) -> list[str]:
    if not raw.strip():
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def _validate_progression(enabled_steps: list[str], enable_step: str):
    all_ids = _all_step_ids()
    seen: set[str] = set()
    for step_id in [*enabled_steps, enable_step]:
        if step_id not in all_ids:
            raise ValueError(f"Unknown rollout step: {step_id}")
        if step_id in seen:
            raise ValueError(f"Duplicate rollout step: {step_id}")
        seen.add(step_id)

    target_index = all_ids.index(enable_step)
    missing = [
        step_id for step_id in all_ids[:target_index]
        if step_id not in enabled_steps
    ]
    if missing:
        raise ValueError(
            "Enable steps in order. Missing earlier step(s): "
            + ", ".join(missing)
        )


def _enabled_tool_names(enabled_steps: list[str]) -> list[str]:
    steps = _steps_by_id()
    tools: list[str] = []
    for step_id in enabled_steps:
        step = steps[step_id]
        if step["kind"] == "mcp_tool":
            tools.append(step["tool"])
    return tools


def _preflight_enabled(enabled_steps: list[str]) -> bool:
    return "codex_preflight" in enabled_steps


def _caveat_stop_hook_enabled(enabled_steps: list[str]) -> bool:
    return "codex_caveat_stop_hook" in enabled_steps


def _enabled_stop_hooks(enabled_steps: list[str]) -> list[str]:
    hooks: list[str] = []
    if "codex_caveat_stop_hook" in enabled_steps:
        hooks.append("caveat_hedge")
    if "codex_premature_stop_hook" in enabled_steps:
        hooks.append("premature_stop")
    if "codex_not_green_stop_hook" in enabled_steps:
        hooks.append("not_green")
    return hooks


def _sanitized_base_mcp(base: dict[str, Any]) -> dict[str, Any]:
    cleaned = copy.deepcopy(base) if base else {}
    servers = cleaned.setdefault("mcpServers", {})
    for name in list(servers.keys()):
        if name in WIZARD_SERVER_NAMES:
            servers.pop(name, None)
    return cleaned


def _rollout_server(tool_names: list[str], config_path: Path) -> dict[str, Any]:
    env = {
        "WIZARD_CODEX_ALLOWED_TOOLS": ",".join(tool_names),
        "WIZARD_CODEX_BINARY": str(resolve_wizard_binary_path()),
        "WIZARD_CODEX_CONFIG": str(config_path),
    }
    return {
        "command": "python",
        "args": [str(REPO_ROOT / "src" / "mcp" / "codex_bridge_server.py")],
        "env": env,
    }


def _apply_rollout_server(base: dict[str, Any], tool_names: list[str], config_path: Path) -> dict[str, Any]:
    config = _sanitized_base_mcp(base)
    if tool_names:
        config.setdefault("mcpServers", {})["wizard-codex-rollout"] = _rollout_server(tool_names, config_path)
    return config


def _wrapper_env(preflight_enabled: bool, config_path: Path, stop_hooks: list[str] | None = None) -> dict[str, str]:
    env = {
        "WIZARD_CODEX_BINARY": str(resolve_wizard_binary_path()),
        "WIZARD_CODEX_CONFIG": str(config_path),
        "WIZARD_CODEX_WRAPPER_MODE": "development",
    }
    if not preflight_enabled:
        env["WIZARD_CODEX_DISABLE_PREFLIGHT"] = "1"
    normalized_hooks = [hook for hook in (stop_hooks or []) if hook]
    if normalized_hooks:
        env["WIZARD_CODEX_STOP_HOOKS"] = ",".join(normalized_hooks)
        env["WIZARD_CODEX_HOOK_AUDIT"] = str(config_path.parent / "wizard-stop-hooks.audit.log")
    return env


def _wrapper_shell_launcher(env_file: str, *, agent_bridge: bool = False) -> str:
    launcher = REPO_ROOT / "src" / "mcp" / "codex_wrapper_launcher.py"
    bridge_flag = " --agent-bridge" if agent_bridge else ""
    return textwrap.dedent(
        f"""\
        #!/usr/bin/env bash
        set -euo pipefail
        SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
        exec python {json.dumps(str(launcher))} --env-json "$SCRIPT_DIR/{env_file}"{bridge_flag} -- "$@"
        """
    )


def _wrapper_cmd_launcher(env_file: str, *, agent_bridge: bool = False) -> str:
    launcher = REPO_ROOT / "src" / "mcp" / "codex_wrapper_launcher.py"
    bridge_flag = " --agent-bridge" if agent_bridge else ""
    return (
        "@echo off\r\n"
        "setlocal\r\n"
        "set SCRIPT_DIR=%~dp0\r\n"
        f'python "{launcher}" --env-json "%SCRIPT_DIR%{env_file}"{bridge_flag} -- %*\r\n'
    )


def _wrapper_ps1_launcher(env_file: str, *, agent_bridge: bool = False) -> str:
    launcher = REPO_ROOT / "src" / "mcp" / "codex_wrapper_launcher.py"
    bridge_flag = " --agent-bridge" if agent_bridge else ""
    return textwrap.dedent(
        f"""\
        $scriptDir = Split-Path $MyInvocation.MyCommand.Definition -Parent
        & python {json.dumps(str(launcher))} --env-json (Join-Path $scriptDir {json.dumps(env_file)}){bridge_flag} -- @args
        exit $LASTEXITCODE
        """
    )


def _write_wrapper_launchers(output_dir: Path):
    for stem in ("baseline", "candidate", "rollback"):
        env_file = f"{stem}.codex-wrapper.env.json"
        _write_executable_text(output_dir / f"{stem}-codex-wrapper.sh", _wrapper_shell_launcher(env_file))
        _write_text(output_dir / f"{stem}-codex-wrapper.cmd", _wrapper_cmd_launcher(env_file))


def _platform_wrapper_launcher_name(stem: str) -> str:
    return f"{stem}-codex-wrapper.cmd" if os.name == "nt" else f"{stem}-codex-wrapper.sh"


def _visual_plugin_settings(cli_executable: Path) -> dict[str, str]:
    return {
        "chatgpt.cliExecutable": str(cli_executable),
    }


def _write_visual_plugin_settings(output_dir: Path):
    for stem in ("baseline", "candidate", "rollback"):
        launcher = output_dir / _platform_wrapper_launcher_name(stem)
        _write_json(output_dir / f"{stem}.vscode-user-settings.json", _visual_plugin_settings(launcher))


def _default_vscode_settings_path() -> Path:
    home = Path.home()
    system = platform.system()
    if system == "Darwin":
        return home / "Library" / "Application Support" / "Code" / "User" / "settings.json"
    if system == "Windows":
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        return appdata / "Code" / "User" / "settings.json"
    return home / ".config" / "Code" / "User" / "settings.json"


def _default_vscode_logs_root() -> Path:
    home = Path.home()
    system = platform.system()
    if system == "Darwin":
        return home / "Library" / "Application Support" / "Code" / "logs"
    if system == "Windows":
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        return appdata / "Code" / "logs"
    return home / ".config" / "Code" / "logs"


def _state_file_for_pack(pack_dir: Path) -> Path:
    return pack_dir / "live_visual_pilot_state.json"


def _backup_file_for_pack(pack_dir: Path, stem: str) -> Path:
    return pack_dir / f"live_visual_pilot.backup.{stem}.json"


def _default_visual_stage_pack_dir(stage_id: str) -> Path:
    return (REPO_ROOT / ".wizard_tool_rollout" / "visual" / stage_id).resolve()


def _visual_stage_metadata_path(pack_dir: Path) -> Path:
    return pack_dir / "visual-stage.json"


def _visual_stage_state_path(pack_dir: Path) -> Path:
    return pack_dir / "live_visual_stage_state.json"


def _visual_stage_backup_path(pack_dir: Path, stem: str) -> Path:
    return pack_dir / f"live_visual_stage.backup.{stem}.json"


def _default_system_wrapper_dir() -> Path:
    return (Path.home() / ".codex" / "system-wrapper").resolve()


def _system_wrapper_state_path(wrapper_dir: Path) -> Path:
    return wrapper_dir / "system_wrapper_state.json"


def _default_global_skills_dir() -> Path:
    return GLOBAL_SKILLS_DIR


def _default_skill_pack_state_path() -> Path:
    return SKILL_PACK_STATE_PATH


def _skill_pack_state_path(skill_set: str = "") -> Path:
    if not skill_set:
        return _default_skill_pack_state_path()
    return SKILL_PACK_STATE_DIR / f"wizard-skill-pack-{skill_set}.json"


def _resolve_skill_dirs(root: Path) -> list[Path]:
    if not root.exists():
        return []
    skill_dirs: list[Path] = []
    for path in sorted(root.iterdir(), key=lambda item: item.name.lower()):
        if not path.is_dir():
            continue
        if path.name.startswith("."):
            continue
        if not (path / "SKILL.md").exists():
            continue
        skill_dirs.append(path)
    return skill_dirs


def _skill_file_paths(skill_dir: Path) -> list[Path]:
    paths: list[Path] = []
    for path in sorted(skill_dir.rglob("*"), key=lambda item: item.as_posix().lower()):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts:
            continue
        if path.suffix == ".pyc":
            continue
        paths.append(path)
    return paths


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _hash_text(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _skill_md_hash(skill_dir: Path) -> str:
    return _hash_file(skill_dir / "SKILL.md")


def _skill_tree_hash(skill_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in _skill_file_paths(skill_dir):
        rel = path.relative_to(skill_dir).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _parse_frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"missing YAML frontmatter start in {path}")
    frontmatter: dict[str, str] = {}
    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            return frontmatter
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        frontmatter[key.strip()] = value.strip().strip('"').strip("'")
    raise ValueError(f"missing YAML frontmatter end in {path}")


def _parse_simple_yaml_fields(path: Path) -> dict[str, str]:
    fields: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in raw_line:
            continue
        key, value = raw_line.split(":", 1)
        fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields


def _copy_tree(src: Path, dst: Path):
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def _skill_pack_state_path_from_arg(raw: str, skill_set: str = "") -> Path:
    return Path(raw).expanduser().resolve() if raw else _skill_pack_state_path(skill_set)


def _global_skills_dir_from_arg(raw: str) -> Path:
    return Path(raw).expanduser().resolve() if raw else _default_global_skills_dir()


def _repo_skills_dir_from_arg(raw: str) -> Path:
    return Path(raw).expanduser().resolve() if raw else REPO_SKILLS_DIR.resolve()


def _selected_skill_dirs(repo_skills_dir: Path, skill_set: str = "") -> list[Path]:
    skill_dirs = _resolve_skill_dirs(repo_skills_dir)
    if not skill_set:
        return skill_dirs
    configured = _load_skill_sets()
    selected_names = configured.get(skill_set)
    if not selected_names:
        raise RuntimeError(f"unknown skill set: {skill_set}")
    by_name = {skill_dir.name: skill_dir for skill_dir in skill_dirs}
    missing_names = [name for name in selected_names if name not in by_name]
    if missing_names:
        raise RuntimeError(
            f"skill set {skill_set} references missing repo skills: {', '.join(missing_names)}"
        )
    return [by_name[name] for name in selected_names]


def _compare_skill_pack(repo_skills_dir: Path, global_skills_dir: Path, skill_set: str = "") -> dict[str, Any]:
    repo_skill_dirs = _selected_skill_dirs(repo_skills_dir, skill_set=skill_set)
    repo_names = [path.name for path in repo_skill_dirs]
    global_skill_dirs = _resolve_skill_dirs(global_skills_dir)
    global_names = [path.name for path in global_skill_dirs]
    repo_entries: list[dict[str, Any]] = []
    for skill_dir in repo_skill_dirs:
        repo_hash = _skill_tree_hash(skill_dir)
        installed_dir = global_skills_dir / skill_dir.name
        installed = installed_dir.exists() and (installed_dir / "SKILL.md").exists()
        installed_hash = _skill_tree_hash(installed_dir) if installed else ""
        if not installed:
            status = "missing"
        elif repo_hash == installed_hash:
            status = "match"
        else:
            status = "drift"
        repo_entries.append({
            "name": skill_dir.name,
            "repo_dir": str(skill_dir),
            "repo_hash": repo_hash,
            "installed": installed,
            "installed_hash": installed_hash,
            "status": status,
        })
    extra_global = [name for name in global_names if name not in repo_names]
    return {
        "skill_set": skill_set or "all",
        "repo_skills_dir": str(repo_skills_dir),
        "global_skills_dir": str(global_skills_dir),
        "repo_skill_names": repo_names,
        "global_skill_names": global_names,
        "entries": repo_entries,
        "extra_global": extra_global,
        "match_count": sum(1 for entry in repo_entries if entry["status"] == "match"),
        "missing_count": sum(1 for entry in repo_entries if entry["status"] == "missing"),
        "drift_count": sum(1 for entry in repo_entries if entry["status"] == "drift"),
    }


def _validate_skill_dir(skill_dir: Path) -> list[str]:
    errors: list[str] = []
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return [f"{skill_dir.name}: missing SKILL.md"]
    try:
        frontmatter = _parse_frontmatter(skill_md)
    except ValueError as exc:
        return [f"{skill_dir.name}: {exc}"]
    name = frontmatter.get("name", "")
    description = frontmatter.get("description", "")
    if name != skill_dir.name:
        errors.append(
            f"{skill_dir.name}: frontmatter name must match directory name (got {name!r})"
        )
    if not description:
        errors.append(f"{skill_dir.name}: frontmatter description is required")

    agents_yaml = skill_dir / "agents" / "openai.yaml"
    if agents_yaml.exists():
        text = agents_yaml.read_text(encoding="utf-8")
        hash_match = re.search(r"skill_md_sha256:\s*([0-9a-fA-F]{64})", text)
        if not hash_match:
            errors.append(f"{skill_dir.name}: agents/openai.yaml missing skill_md_sha256 fingerprint")
        elif hash_match.group(1).lower() != _skill_md_hash(skill_dir).lower():
            errors.append(f"{skill_dir.name}: agents/openai.yaml fingerprint is stale")
        fields = _parse_simple_yaml_fields(agents_yaml)
        for key in AGENT_OPENAI_REQUIRED_KEYS:
            if not fields.get(key):
                errors.append(f"{skill_dir.name}: agents/openai.yaml missing {key}")
    return errors


def _print_skill_pack_summary(summary: dict[str, Any]):
    print(f"Repo skills: {summary['repo_skills_dir']}")
    print(f"Global skills: {summary['global_skills_dir']}")
    print(f"Skill set: {summary.get('skill_set', 'all')}")
    print(
        f"- managed repo skills: {len(summary['entries'])} | "
        f"match: {summary['match_count']} | "
        f"missing: {summary['missing_count']} | "
        f"drift: {summary['drift_count']}"
    )
    for entry in summary["entries"]:
        installed_hash = entry["installed_hash"][:12] if entry["installed_hash"] else "-"
        print(
            f"  {entry['name']}: {entry['status']} "
            f"(repo={entry['repo_hash'][:12]} installed={installed_hash})"
        )
    if summary["extra_global"]:
        print(f"- unmanaged global skills: {', '.join(summary['extra_global'])}")


def list_skill_pack(args: argparse.Namespace) -> int:
    repo_skills_dir = _repo_skills_dir_from_arg(getattr(args, "repo_skills_dir", ""))
    global_skills_dir = _global_skills_dir_from_arg(getattr(args, "global_skills_dir", ""))
    skill_set = getattr(args, "skill_set", "")
    summary = _compare_skill_pack(repo_skills_dir, global_skills_dir, skill_set=skill_set)
    _print_skill_pack_summary(summary)
    return 0


def verify_skill_pack(args: argparse.Namespace) -> int:
    repo_skills_dir = _repo_skills_dir_from_arg(getattr(args, "repo_skills_dir", ""))
    global_skills_dir = _global_skills_dir_from_arg(getattr(args, "global_skills_dir", ""))
    skill_set = getattr(args, "skill_set", "")
    summary = _compare_skill_pack(repo_skills_dir, global_skills_dir, skill_set=skill_set)
    _print_skill_pack_summary(summary)
    errors: list[str] = []
    for skill_dir in _selected_skill_dirs(repo_skills_dir, skill_set=skill_set):
        errors.extend(_validate_skill_dir(skill_dir))
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        raise RuntimeError("skill pack verification failed")
    print("Skill pack verification: ok")
    return 0


def install_skill_pack(args: argparse.Namespace) -> int:
    repo_skills_dir = _repo_skills_dir_from_arg(getattr(args, "repo_skills_dir", ""))
    global_skills_dir = _global_skills_dir_from_arg(getattr(args, "global_skills_dir", ""))
    skill_set = getattr(args, "skill_set", "")
    state_path = _skill_pack_state_path_from_arg(getattr(args, "state_path", ""), skill_set=skill_set)
    if state_path.exists():
        raise RuntimeError(f"skill pack already appears active; rollback first: {state_path}")

    skill_dirs = _selected_skill_dirs(repo_skills_dir, skill_set=skill_set)
    if not skill_dirs:
        raise RuntimeError(f"no repo-managed skills found in {repo_skills_dir}")

    global_skills_dir.mkdir(parents=True, exist_ok=True)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    backup_root = state_path.parent / f"wizard-skill-pack-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    backed_up_skills: list[str] = []
    missing_before: list[str] = []
    for skill_dir in skill_dirs:
        target_dir = global_skills_dir / skill_dir.name
        if target_dir.exists():
            _copy_tree(target_dir, backup_root / skill_dir.name)
            backed_up_skills.append(skill_dir.name)
        else:
            missing_before.append(skill_dir.name)

    for skill_dir in skill_dirs:
        _copy_tree(skill_dir, global_skills_dir / skill_dir.name)

    installed_hashes = {
        skill_dir.name: _skill_tree_hash(global_skills_dir / skill_dir.name)
        for skill_dir in skill_dirs
    }
    _write_json(state_path, {
        "installed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "skill_set": skill_set or "all",
        "repo_skills_dir": str(repo_skills_dir),
        "global_skills_dir": str(global_skills_dir),
        "backup_root": str(backup_root),
        "managed_skills": [skill_dir.name for skill_dir in skill_dirs],
        "backed_up_skills": backed_up_skills,
        "missing_before": missing_before,
        "installed_hashes": installed_hashes,
    })

    print(f"Installed skill pack from {repo_skills_dir}")
    print(f"- global skills dir: {global_skills_dir}")
    print(f"- managed skills: {', '.join(skill.name for skill in skill_dirs)}")
    print(f"- state file: {state_path}")
    return 0


def rollback_skill_pack(args: argparse.Namespace) -> int:
    global_skills_dir = _global_skills_dir_from_arg(getattr(args, "global_skills_dir", ""))
    skill_set = getattr(args, "skill_set", "")
    state_path = _skill_pack_state_path_from_arg(getattr(args, "state_path", ""), skill_set=skill_set)
    if not state_path.exists():
        raise RuntimeError(f"skill pack state not found: {state_path}")

    state = _load_json(state_path)
    backup_root = Path(str(state.get("backup_root", ""))).expanduser().resolve()
    managed_skills = [str(item) for item in state.get("managed_skills", [])]
    backed_up_skills = set(str(item) for item in state.get("backed_up_skills", []))
    for skill_name in managed_skills:
        target_dir = global_skills_dir / skill_name
        if target_dir.exists():
            shutil.rmtree(target_dir)
        backup_dir = backup_root / skill_name
        if skill_name in backed_up_skills and backup_dir.exists():
            _copy_tree(backup_dir, target_dir)

    if backup_root.exists():
        shutil.rmtree(backup_root)
    state_path.unlink()

    print(f"Rolled back skill pack in {global_skills_dir}")
    print(f"- restored managed skills: {', '.join(managed_skills)}")
    return 0


def inspect_skill_pack(args: argparse.Namespace) -> int:
    repo_skills_dir = _repo_skills_dir_from_arg(getattr(args, "repo_skills_dir", ""))
    global_skills_dir = _global_skills_dir_from_arg(getattr(args, "global_skills_dir", ""))
    skill_set = getattr(args, "skill_set", "")
    state_path = _skill_pack_state_path_from_arg(getattr(args, "state_path", ""), skill_set=skill_set)
    summary = _compare_skill_pack(repo_skills_dir, global_skills_dir, skill_set=skill_set)
    if state_path.exists():
        state = _load_json(state_path)
        print("Skill pack active: yes")
        print(f"- installed_at: {state.get('installed_at', '(unknown)')}")
        print(f"- state file: {state_path}")
        print(f"- backup root: {state.get('backup_root', '(none)')}")
    else:
        print("Skill pack active: no")
        print(f"- state file: {state_path}")
    _print_skill_pack_summary(summary)
    return 0


def _user_path_entries() -> list[str]:
    raw = os.environ.get("PATH", "")
    return [entry for entry in raw.split(os.pathsep) if entry]


def _read_user_path_from_registry() -> str:
    try:
        import winreg  # type: ignore
    except ImportError:
        return os.environ.get("PATH", "")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return str(value or "")
    except OSError:
        return os.environ.get("PATH", "")


def _read_machine_path_from_registry() -> str:
    try:
        import winreg  # type: ignore
    except ImportError:
        current = os.environ.get("PATH", "")
        return current
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment") as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return str(value or "")
    except OSError:
        return ""


def _write_user_path_to_registry(path_value: str):
    try:
        import winreg  # type: ignore
    except ImportError as exc:
        raise RuntimeError("winreg unavailable; cannot update user PATH") from exc
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, path_value)


def _prepend_user_path_entry(path_value: str, entry: Path) -> str:
    entry_text = str(entry.resolve())
    existing = [part for part in path_value.split(os.pathsep) if part]
    normalized_entry = os.path.normcase(os.path.normpath(entry_text))
    filtered = [part for part in existing if os.path.normcase(os.path.normpath(part)) != normalized_entry]
    return os.pathsep.join([entry_text, *filtered])


def _remove_user_path_entry(path_value: str, entry: Path) -> str:
    normalized_entry = os.path.normcase(os.path.normpath(str(entry.resolve())))
    filtered = [
        part for part in path_value.split(os.pathsep)
        if part and os.path.normcase(os.path.normpath(part)) != normalized_entry
    ]
    return os.pathsep.join(filtered)


def _fresh_shell_path_value() -> str:
    machine_path = _read_machine_path_from_registry()
    user_path = _read_user_path_from_registry()
    parts = [part for part in [machine_path, user_path] if part]
    return os.pathsep.join(parts)


def _fresh_shell_codex_probe(wrapper_dir: Path, prompt: str = "Reply with exactly: alive") -> dict[str, Any]:
    path_value = _fresh_shell_path_value()
    command = f'@echo off && where codex && echo --- && echo {prompt}| codex exec -'
    env = os.environ.copy()
    env["PATH"] = path_value
    proc = subprocess.run(
        ["cmd.exe", "/d", "/c", command],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    stdout_lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    codex_paths: list[str] = []
    divider_index = len(stdout_lines)
    for index, line in enumerate(stdout_lines):
        if line == "---":
            divider_index = index
            break
        codex_paths.append(line)
    command_output = stdout_lines[divider_index + 1 :] if divider_index < len(stdout_lines) else []
    first_path = codex_paths[0] if codex_paths else ""
    first_parent = ""
    if first_path:
        try:
            first_parent = str(Path(first_path).expanduser().resolve().parent)
        except OSError:
            first_parent = str(Path(first_path).parent)
    return {
        "returncode": proc.returncode,
        "wrapper_dir": str(wrapper_dir.resolve()),
        "paths": codex_paths,
        "first_path": first_path,
        "first_parent": first_parent,
        "wrapper_first": (
            os.path.normcase(os.path.normpath(first_parent))
            == os.path.normcase(os.path.normpath(str(wrapper_dir.resolve())))
        ) if first_parent else False,
        "command_output": command_output,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def _load_settings(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"settings JSON must be an object: {path}")
    return payload


def _write_settings(path: Path, payload: dict[str, Any]):
    _write_json(path, payload)


def _read_log_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8", errors="ignore").splitlines()


def _extract_log_timestamp(line: str) -> datetime | None:
    match = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", line)
    if not match:
        return None
    return datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")


def _latest_vscode_log_dir(logs_root: Path) -> Path | None:
    if not logs_root.exists():
        return None
    candidates = sorted(
        (path for path in logs_root.iterdir() if path.is_dir()),
        key=lambda path: path.name,
        reverse=True,
    )
    if not candidates:
        return None
    return candidates[0]


def _latest_vscode_log_dir_with_codex(logs_root: Path) -> Path | None:
    if not logs_root.exists():
        return None
    candidates = sorted(
        (path for path in logs_root.iterdir() if path.is_dir()),
        key=lambda path: path.name,
        reverse=True,
    )
    for candidate in candidates:
        if _latest_codex_log(candidate) is not None:
            return candidate
    return None


def _codex_logs(log_dir: Path) -> list[Path]:
    candidates = sorted(log_dir.glob("window*/exthost/openai.chatgpt/Codex*.log"))
    return sorted(candidates, key=lambda path: (path.stat().st_mtime, path.name))


def _latest_codex_log(log_dir: Path) -> Path | None:
    candidates = _codex_logs(log_dir)
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def _shorten_command(command: str, limit: int = 200) -> str:
    normalized = re.sub(r"\s+", " ", command).strip()
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 3] + "..."


def _active_codex_app_server() -> dict[str, Any] | None:
    try:
        ps_listing = subprocess.run(
            ["ps", "axww", "-o", "pid=", "-o", "command="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None

    active: list[dict[str, Any]] = []
    for line in ps_listing.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^\s*(\d+)\s+(.*)$", line, re.DOTALL)
        if not match:
            continue

        command = match.group(2).strip()
        if "app-server" not in command:
            continue
        if (
            "codex" not in command
            and "codex-wrapper" not in command
            and "codex_wrapper_launcher.py" not in command
        ):
            continue

        active.append({
            "pid": int(match.group(1)),
            "command": command,
            "command_display": _shorten_command(command),
            "uses_wrapper_path": (
                "candidate-codex-wrapper" in command
                or "baseline-codex-wrapper" in command
                or "rollback-codex-wrapper" in command
                or "codex_wrapper_launcher.py" in command
            ),
            "has_wizard_wrapper_env": (
                "WIZARD_CODEX_CONFIG=" in command
                or "WIZARD_CODEX_BINARY=" in command
                or "WIZARD_CODEX_DISABLE_PREFLIGHT=" in command
            ),
            "uses_stock_extension_binary": (
                "openai.chatgpt" in command
                and "/bin/macos-aarch64/codex app-server" in command
            ),
        })

    if not active:
        return None
    return max(active, key=lambda item: item["pid"])


def _active_codex_process_tree() -> dict[str, Any] | None:
    try:
        ps_listing = subprocess.run(
            ["ps", "axww", "-o", "pid=", "-o", "ppid=", "-o", "command="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None

    wrappers: list[dict[str, Any]] = []
    app_servers: list[dict[str, Any]] = []
    for line in ps_listing.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^\s*(\d+)\s+(\d+)\s+(.*)$", line, re.DOTALL)
        if not match:
            continue
        pid = int(match.group(1))
        ppid = int(match.group(2))
        command = match.group(3).strip()
        if "app-server" not in command:
            continue
        command_display = _shorten_command(command)
        if "codex_cli_wrapper.py" in command:
            wrappers.append({
                "pid": pid,
                "ppid": ppid,
                "command": command,
                "command_display": command_display,
            })
        elif "openai.chatgpt" in command and "/bin/macos-aarch64/codex app-server" in command:
            app_servers.append({
                "pid": pid,
                "ppid": ppid,
                "command": command,
                "command_display": command_display,
            })

    if not wrappers and not app_servers:
        return None

    wrappers_by_pid = {item["pid"]: item for item in wrappers}
    wrapped_app_servers = []
    for item in app_servers:
        wrapper = wrappers_by_pid.get(item["ppid"])
        if wrapper is None:
            continue
        wrapped_app_servers.append({
            "wrapper_pid": wrapper["pid"],
            "wrapper_command_display": wrapper["command_display"],
            "app_server_pid": item["pid"],
            "app_server_command_display": item["command_display"],
        })

    return {
        "wrappers": wrappers,
        "app_servers": app_servers,
        "wrapped_app_servers": wrapped_app_servers,
        "wrapper_parent_proof": bool(wrapped_app_servers),
    }


def _summarize_codex_log_lines(lines: list[str], applied_at: datetime | None) -> dict[str, Any]:
    spawn_times: list[datetime] = []
    post_apply_spawn_times: list[datetime] = []
    parse_error_count = 0
    post_apply_parse_error_count = 0
    plugin_warning_count = 0
    post_apply_plugin_warning_count = 0
    failed_fetch_tools: list[str] = []
    post_apply_failed_fetch_tools: list[str] = []
    cli_messages: list[str] = []
    post_apply_cli_messages: list[str] = []

    for line in lines:
        timestamp = _extract_log_timestamp(line)
        after_apply = (
            applied_at is not None and timestamp is not None and timestamp >= applied_at
        )
        if "[CodexMcpConnection] Spawning codex app-server" in line and timestamp is not None:
            spawn_times.append(timestamp)
            if after_apply:
                post_apply_spawn_times.append(timestamp)
        if "serde error data did not match any variant of untagged enum JsonRpcMessage" in line:
            parse_error_count += 1
            if after_apply:
                post_apply_parse_error_count += 1
        if "plugins::manifest: ignoring interface.defaultPrompt" in line:
            plugin_warning_count += 1
            if after_apply:
                post_apply_plugin_warning_count += 1
        if "Failed to fetch tools:" in line:
            failed_fetch_tools.append(line.strip())
            if after_apply:
                post_apply_failed_fetch_tools.append(line.strip())
        if "[CodexMcpConnection] cli: message=" in line:
            cli_messages.append(line.strip())
            if after_apply:
                post_apply_cli_messages.append(line.strip())

    latest_spawn = spawn_times[-1] if spawn_times else None
    latest_post_apply_spawn = post_apply_spawn_times[-1] if post_apply_spawn_times else None
    post_apply_spawn = bool(post_apply_spawn_times)

    return {
        "latest_spawn": latest_spawn.strftime("%Y-%m-%d %H:%M:%S") if latest_spawn else "",
        "latest_post_apply_spawn": (
            latest_post_apply_spawn.strftime("%Y-%m-%d %H:%M:%S")
            if latest_post_apply_spawn else ""
        ),
        "post_apply_spawn": post_apply_spawn,
        "parse_error_count": parse_error_count,
        "post_apply_parse_error_count": post_apply_parse_error_count,
        "plugin_warning_count": plugin_warning_count,
        "post_apply_plugin_warning_count": post_apply_plugin_warning_count,
        "failed_fetch_tools": failed_fetch_tools[-3:],
        "post_apply_failed_fetch_tools": post_apply_failed_fetch_tools[-3:],
        "recent_cli_messages": cli_messages[-5:],
        "post_apply_recent_cli_messages": post_apply_cli_messages[-5:],
    }


def _summarize_codex_log(path: Path, applied_at: datetime | None) -> dict[str, Any]:
    summary = _summarize_codex_log_lines(_read_log_lines(path), applied_at)
    summary["path"] = str(path)
    return summary


def _summarize_codex_logs(paths: list[Path], applied_at: datetime | None) -> dict[str, Any] | None:
    if not paths:
        return None
    combined_lines: list[str] = []
    for path in paths:
        combined_lines.extend(_read_log_lines(path))
    summary = _summarize_codex_log_lines(combined_lines, applied_at)
    summary["path"] = str(max(paths, key=lambda path: path.stat().st_mtime))
    summary["paths"] = [str(path) for path in paths]
    summary["log_count"] = len(paths)
    return summary


def _canaries_for_step(step_id: str) -> str:
    ladder = _load_ladder()
    steps = _steps_by_id()
    step = steps[step_id]

    lines = ["# Canary Suite", ""]
    for item in ladder.get("base_canaries", []):
        lines.append(f"## {item['name']}")
        lines.append(f"Prompt: `{item['prompt']}`")
        lines.append(f"Expected: {item['expected']}")
        lines.append("")

    lines.append("## new_tool_or_hook")
    lines.append(f"Prompt: `{step['new_tool_canary']}`")
    lines.append("Expected: the newly added capability works without a stall or malformed response")
    lines.append("")

    lines.append("## micro_task")
    lines.append(f"Prompt: `{step['micro_task_canary']}`")
    lines.append("Expected: one tiny real task succeeds without edits")
    lines.append("")
    return "\n".join(lines)


def _pack_readme(
    step_id: str,
    baseline_ids: list[str],
    candidate_ids: list[str],
    output_dir: Path,
    config_path: Path,
    workspace_roots: list[Path],
) -> str:
    step = _steps_by_id()[step_id]
    baseline_tools = _enabled_tool_names(baseline_ids)
    candidate_tools = _enabled_tool_names(candidate_ids)
    workspace_summary = ", ".join(str(root) for root in workspace_roots)
    current_safe_filtered = ", ".join(_current_safe_filtered_tools())
    promotion_candidate = ", ".join(_promotion_candidate_safe_filtered_tools())
    return textwrap.dedent(
        f"""\
        # Wizard Rollout Pack: {step_id}

        This pack is generated for a single rollout experiment.

        ## Files
        - `baseline.mcp.json`: stable MCP config before this experiment
        - `candidate.mcp.json`: MCP config with exactly one new addition
        - `rollback.mcp.json`: identical to baseline for fast rollback
        - `baseline.codex-wrapper.env.json`: wrapper env before this experiment
        - `candidate.codex-wrapper.env.json`: wrapper env with this experiment enabled
        - `rollback.codex-wrapper.env.json`: identical to baseline wrapper env
        - `baseline-codex-wrapper.sh/.cmd`: launch Codex through the Wizard wrapper with baseline env
        - `candidate-codex-wrapper.sh/.cmd`: launch Codex through the Wizard wrapper with candidate env
        - `rollback-codex-wrapper.sh/.cmd`: launch Codex through the Wizard wrapper with rollback env
        - `baseline.vscode-user-settings.json`: VS Code/Cursor user-settings snippet for the baseline launcher
        - `candidate.vscode-user-settings.json`: VS Code/Cursor user-settings snippet for the candidate launcher
        - `rollback.vscode-user-settings.json`: VS Code/Cursor user-settings snippet for the rollback launcher
        - `wizard.rollout.config.yaml`: machine-local Wizard config used by this pack
        - `canaries.md`: chat canaries to run in order

        ## Step
        - id: `{step_id}`
        - kind: `{step['kind']}`
        - phase: `{step['phase']}`

        ## Baseline
        - enabled steps: `{", ".join(baseline_ids) if baseline_ids else "(none)"}`
        - enabled MCP tools: `{", ".join(baseline_tools) if baseline_tools else "(none)"}`
        - preflight enabled: `{"yes" if _preflight_enabled(baseline_ids) else "no"}`

        ## Candidate
        - enabled steps: `{", ".join(candidate_ids)}`
        - enabled MCP tools: `{", ".join(candidate_tools) if candidate_tools else "(none)"}`
        - preflight enabled: `{"yes" if _preflight_enabled(candidate_ids) else "no"}`

        ## Shared Safe Filtered Tiers
        - current Team App `SafeFiltered` default: `{current_safe_filtered}`
        - broader read-mostly tier verified earlier in rollout work: `{promotion_candidate}`
        - note: `recall_lessons`, `cognitive_pulse`, and `prepare_context` refresh usage/access metadata, so the shared safe tier is read-mostly rather than strictly read-only

        ## Install Notes
        - Copy the desired `.mcp.json` file into the target project as `.mcp.json`, or merge its `mcpServers` block into the local config.
        - Use `candidate-codex-wrapper.sh` on macOS/Linux or `candidate-codex-wrapper.cmd` on Windows to launch Codex through the wrapper with the generated candidate env.
        - For the VS Code/Cursor visual plugin, merge `candidate.vscode-user-settings.json` into your user settings so `chatgpt.cliExecutable` points at the same wrapper launcher.
        - The bridge and wrapper both point at `{config_path.name}` so the governor sees the correct local workspace roots.
        - Do not promote the candidate until every prompt in `canaries.md` passes.
        - If anything feels wrong, restore `rollback.mcp.json`, `rollback.codex-wrapper.env.json`, and `rollback.vscode-user-settings.json`.

        ## Workspace Roots
        - {workspace_summary}

        ## Generated From
        - repo root: `{REPO_ROOT}`
        - output dir: `{output_dir}`
        """
    )


def _visual_stage_metadata(stage_id: str, pack_dir: Path, config_path: Path, workspace_roots: list[Path]) -> dict[str, Any]:
    stage = _visual_stages_by_id()[stage_id]
    baseline_stage = _baseline_visual_stage_id(stage_id)
    return {
        "stage_id": stage_id,
        "policy": stage.get("policy", ""),
        "baseline_stage_id": baseline_stage,
        "base_tools": _current_safe_filtered_tools(),
        "baseline_visual_tools": _cumulative_visual_stage_tools(baseline_stage) if baseline_stage else [],
        "candidate_visual_tools": _cumulative_visual_stage_tools(stage_id),
        "baseline_allowed_tools": _current_safe_filtered_tools() + (_cumulative_visual_stage_tools(baseline_stage) if baseline_stage else []),
        "candidate_allowed_tools": _current_safe_filtered_tools() + _cumulative_visual_stage_tools(stage_id),
        "workspace_roots": [str(root) for root in workspace_roots],
        "config_path": str(config_path),
        "pack_dir": str(pack_dir),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _canaries_for_visual_stage(stage_id: str) -> str:
    stage = _visual_stages_by_id()[stage_id]
    lines = [
        "# Visual Stage Canary Suite",
        "",
        f"## Stage",
        f"- id: `{stage_id}`",
        f"- policy: `{stage.get('policy', '') or '(unspecified)'}`",
        "",
        "## Base chat canaries",
        "1. `Reply with exactly: alive`",
        "2. `Say one short sentence confirming you are working normally.`",
        "3. `What repo am I in? Answer briefly.`",
        "",
        "## Visual stage canary",
        f"- {stage.get('canary', 'Run the visual stage canary on a benign live target.')}",
        "",
        "## Safety rules",
        "- Validate the window first with `dab_window_check` before navigating or controlling it.",
        "- Use `dab_visual_scan` or `dab_element_map` before any click-by-label flow.",
        "- Do not use destructive controls for smoke tests.",
        "- Prefer app-local harnesses before generic DAB when a project provides one.",
        "",
    ]
    return "\n".join(lines)


def _visual_stage_readme(stage_id: str, metadata: dict[str, Any], output_dir: Path, config_path: Path) -> str:
    stage = _visual_stages_by_id()[stage_id]
    baseline_stage = metadata.get("baseline_stage_id") or "(none)"
    workspace_summary = ", ".join(metadata.get("workspace_roots", []))
    return textwrap.dedent(
        f"""\
        # Wizard Visual Stage Pack: {stage_id}

        This pack promotes the staged DAB tool lane without changing the default
        read-mostly `SafeFiltered` baseline.

        ## Stage
        - id: `{stage_id}`
        - policy: `{stage.get("policy", "") or "(unspecified)"}`
        - baseline stage: `{baseline_stage}`

        ## Tool Surface
        - base read-mostly tools: `{", ".join(metadata["base_tools"]) or "(none)"}`
        - baseline visual tools: `{", ".join(metadata["baseline_visual_tools"]) or "(none)"}`
        - candidate visual tools: `{", ".join(metadata["candidate_visual_tools"]) or "(none)"}`
        - candidate allowed tools: `{", ".join(metadata["candidate_allowed_tools"]) or "(none)"}`

        ## Files
        - `baseline.mcp.json`: MCP config before this visual stage
        - `candidate.mcp.json`: MCP config with this cumulative visual stage enabled
        - `rollback.mcp.json`: identical to baseline for fast rollback
        - `visual-stage.json`: machine-readable stage metadata
        - `canaries.md`: staged live-window prompts and safety rules
        - `wizard.rollout.config.yaml`: machine-local Wizard config used by this pack

        ## Install Notes
        - Use `install-visual-pack --stage {stage_id}` to apply the candidate MCP config.
        - Use `inspect-visual-pack --stage {stage_id}` to confirm the active repo MCP matches the candidate.
        - Use `rollback-visual-pack --stage {stage_id}` to restore the previous repo MCP.
        - Run `verify-visual-stage --stage {stage_id}` before installing. For stages 2 and 3, provide a live window target explicitly.
        - Keep direct-control stages opt-in. Do not fold them into the default global profile.

        ## Workspace Roots
        - {workspace_summary}

        ## Generated From
        - repo root: `{REPO_ROOT}`
        - output dir: `{output_dir}`
        - config: `{config_path}`
        """
    )


def create_pack(args: argparse.Namespace) -> int:
    baseline_ids = _parse_step_csv(args.baseline_enabled)
    enable_step = args.enable_step.strip()
    _validate_progression(baseline_ids, enable_step)

    candidate_ids = [*baseline_ids, enable_step]
    base_mcp_path = Path(args.base_mcp) if args.base_mcp else (REPO_ROOT / ".mcp.json")
    base_mcp = _load_json(base_mcp_path)

    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else (REPO_ROOT / ".wizard_tool_rollout" / enable_step).resolve()
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    workspace_roots = _workspace_roots(args.workspace_root, REPO_ROOT.parent)
    config_path = _write_rollout_config(output_dir / "wizard.rollout.config.yaml", workspace_roots)

    baseline_mcp = _apply_rollout_server(base_mcp, _enabled_tool_names(baseline_ids), config_path)
    candidate_mcp = _apply_rollout_server(base_mcp, _enabled_tool_names(candidate_ids), config_path)

    _write_json(output_dir / "baseline.mcp.json", baseline_mcp)
    _write_json(output_dir / "candidate.mcp.json", candidate_mcp)
    _write_json(output_dir / "rollback.mcp.json", baseline_mcp)

    _write_json(
        output_dir / "baseline.codex-wrapper.env.json",
        _wrapper_env(_preflight_enabled(baseline_ids), config_path, _enabled_stop_hooks(baseline_ids)),
    )
    _write_json(
        output_dir / "candidate.codex-wrapper.env.json",
        _wrapper_env(_preflight_enabled(candidate_ids), config_path, _enabled_stop_hooks(candidate_ids)),
    )
    _write_json(
        output_dir / "rollback.codex-wrapper.env.json",
        _wrapper_env(_preflight_enabled(baseline_ids), config_path, _enabled_stop_hooks(baseline_ids)),
    )
    _write_wrapper_launchers(output_dir)
    _write_visual_plugin_settings(output_dir)

    _write_text(output_dir / "canaries.md", _canaries_for_step(enable_step))
    _write_text(
        output_dir / "README.md",
        _pack_readme(enable_step, baseline_ids, candidate_ids, output_dir, config_path, workspace_roots),
    )

    print(f"Wrote rollout pack to {output_dir}")
    return 0


def list_visual_stages(args: argparse.Namespace) -> int:
    stages = _visual_stages()
    if not stages:
        print("No visual stages configured.")
        return 0
    current_base = ", ".join(_current_safe_filtered_tools())
    print(f"Base read-mostly tools: {current_base}")
    for stage in stages:
        print(f"- {stage['id']}: policy={stage.get('policy', '') or '(unspecified)'} tools={', '.join(stage['tools'])}")
        if stage.get("canary"):
            print(f"  canary: {stage['canary']}")
    return 0


def create_visual_pack(args: argparse.Namespace) -> int:
    stage_id = args.stage.strip()
    stage = _visual_stages_by_id().get(stage_id)
    if stage is None:
        raise RuntimeError(f"unknown visual stage: {stage_id}")

    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else _default_visual_stage_pack_dir(stage_id)
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    workspace_roots = _workspace_roots(args.workspace_root, REPO_ROOT.parent)
    config_path = _write_rollout_config(output_dir / "wizard.rollout.config.yaml", workspace_roots)
    base_mcp_path = Path(args.base_mcp).expanduser().resolve() if args.base_mcp else (REPO_ROOT / ".mcp.json").resolve()
    base_mcp = _load_json(base_mcp_path)

    baseline_stage = _baseline_visual_stage_id(stage_id)
    baseline_tools = _current_safe_filtered_tools() + (_cumulative_visual_stage_tools(baseline_stage) if baseline_stage else [])
    candidate_tools = _current_safe_filtered_tools() + _cumulative_visual_stage_tools(stage_id)

    _write_json(output_dir / "baseline.mcp.json", _apply_rollout_server(base_mcp, baseline_tools, config_path))
    _write_json(output_dir / "candidate.mcp.json", _apply_rollout_server(base_mcp, candidate_tools, config_path))
    _write_json(output_dir / "rollback.mcp.json", _apply_rollout_server(base_mcp, baseline_tools, config_path))

    metadata = _visual_stage_metadata(stage_id, output_dir, config_path, workspace_roots)
    _write_json(_visual_stage_metadata_path(output_dir), metadata)
    _write_text(output_dir / "canaries.md", _canaries_for_visual_stage(stage_id))
    _write_text(output_dir / "README.md", _visual_stage_readme(stage_id, metadata, output_dir, config_path))

    print(f"Wrote visual stage pack to {output_dir}")
    return 0


def _tool_call_result(client: "BridgeClient", tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return client.request("tools/call", {
        "name": tool_name,
        "arguments": arguments,
    })


def _require_tool_success(result: dict[str, Any], context: str) -> dict[str, Any]:
    payload = result.get("result", {})
    if payload.get("isError"):
        raise RuntimeError(f"{context} failed: {payload}")
    return payload


def _resolved_visual_hwnd(client: "BridgeClient", args: argparse.Namespace) -> tuple[int, str]:
    raw_hwnd = getattr(args, "hwnd", 0) or 0
    title_regex = getattr(args, "window_title_regex", "").strip()
    if raw_hwnd:
        check_args: dict[str, Any] = {"hwnd": raw_hwnd}
        if title_regex:
            check_args["recover_title"] = title_regex
        result = _require_tool_success(
            _tool_call_result(client, "dab_window_check", check_args),
            "window validation",
        )
        content = result.get("content") or []
        return int(raw_hwnd), json.dumps(content)
    if not title_regex:
        raise RuntimeError("visual verification needs --hwnd or --window-title-regex")
    result = _require_tool_success(
        _tool_call_result(client, "dab_find_window", {"title_regex": title_regex}),
        "window lookup",
    )
    content = result.get("content") or []
    text = "\n".join(item.get("text", "") for item in content if isinstance(item, dict))
    match = re.search(r'"hwnd"\s*:\s*(\d+)', text)
    if not match:
        raise RuntimeError(f"window lookup returned no hwnd for {title_regex!r}")
    hwnd = int(match.group(1))
    return hwnd, text


def _verify_stage_denials(client: "BridgeClient", forbidden_tools: list[str]):
    for tool_name in forbidden_tools:
        denied = _tool_call_result(client, tool_name, {"path": str(REPO_ROOT)} if tool_name == "git_status" else {})
        if not denied.get("result", {}).get("isError"):
            raise RuntimeError(f"disallowed tool unexpectedly succeeded during visual stage verification: {tool_name}")


def verify_visual_stage(args: argparse.Namespace) -> int:
    stage_id = args.stage.strip()
    stage = _visual_stages_by_id().get(stage_id)
    if stage is None:
        raise RuntimeError(f"unknown visual stage: {stage_id}")

    active_stage = getattr(args, "active_stage", "").strip()
    _validate_visual_stage_progression(stage_id, active_stage, force_nonsequential=bool(getattr(args, "force_nonsequential", False)))

    project_root = (Path(args.project_root) if args.project_root else REPO_ROOT).resolve()
    workspace_roots = _workspace_roots(args.workspace_root, project_root)
    runtime_dir = _default_visual_stage_pack_dir(stage_id)
    config_path = _write_rollout_config(runtime_dir / "wizard.rollout.config.yaml", workspace_roots)

    allowed_tools = _current_safe_filtered_tools() + _cumulative_visual_stage_tools(stage_id)
    expected_set = set(allowed_tools)
    if stage_id == "visual-inspection-stage1":
        forbidden = ["dab_navigate", "dab_click", "dab_send_keys", "git_status"]
    elif stage_id == "visual-inspection-stage2":
        forbidden = ["dab_click", "dab_send_keys", "git_status"]
    else:
        forbidden = ["git_status"]

    print(f"Verifying visual stage {stage_id} against {project_root}")
    with BridgeClient(allowed_tools, REPO_ROOT, config_path) as client:
        init = client.request("initialize")
        if "result" not in init:
            raise RuntimeError("initialize failed")

        listed = client.request("tools/list")
        tools = listed.get("result", {}).get("tools", [])
        names = [tool.get("name", "") for tool in tools]
        if set(names) != expected_set:
            raise RuntimeError(f"Unexpected tool list: {names} vs {allowed_tools}")

        _verify_stage_denials(client, forbidden)

        needs_live_target = stage_id in {"visual-inspection-stage2", "visual-control-stage3"}
        if getattr(args, "hwnd", 0) or getattr(args, "window_title_regex", "").strip():
            hwnd, target_summary = _resolved_visual_hwnd(client, args)
            print(f"- target window resolved: {hwnd}")
            if target_summary:
                print(f"- target summary: {target_summary[:240]}")

            if stage_id == "visual-inspection-stage1":
                _require_tool_success(_tool_call_result(client, "dab_window_check", {"hwnd": hwnd}), "window check")
                _require_tool_success(_tool_call_result(client, "dab_visual_scan", {"hwnd": hwnd}), "visual scan")
                _require_tool_success(_tool_call_result(client, "dab_element_map", {"hwnd": hwnd, "category": "ui_controls"}), "element map")
                print("Stage 1 live inspection canary passed.")
            elif stage_id == "visual-inspection-stage2":
                _require_tool_success(_tool_call_result(client, "dab_window_check", {"hwnd": hwnd}), "window check")
                _require_tool_success(_tool_call_result(client, "dab_navigate", {
                    "hwnd": hwnd,
                    "target": args.navigation_target,
                    "then_type": args.then_type,
                }), "guided navigation")
                print("Stage 2 live navigation canary passed.")
            else:
                _require_tool_success(_tool_call_result(client, "dab_window_check", {"hwnd": hwnd}), "window check")
                _require_tool_success(_tool_call_result(client, "dab_visual_scan", {"hwnd": hwnd}), "pre-click visual scan")
                if args.click_text:
                    _require_tool_success(_tool_call_result(client, "dab_smart_click", {
                        "hwnd": hwnd,
                        "text": args.click_text,
                        "occurrence": args.click_occurrence,
                    }), "smart click")
                elif args.send_keys:
                    _require_tool_success(_tool_call_result(client, "dab_send_keys", {
                        "hwnd": hwnd,
                        "keys": args.send_keys,
                    }), "send keys")
                else:
                    raise RuntimeError("stage 3 live verification requires --click-text or --send-keys")
                print("Stage 3 live control canary passed.")
        elif needs_live_target:
            raise RuntimeError(f"{stage_id} verification requires --hwnd or --window-title-regex")
        else:
            print("Stage 1 structural verification passed. Live canary skipped because no target window was provided.")

    print(_canaries_for_visual_stage(stage_id))
    return 0


def install_visual_pack(args: argparse.Namespace) -> int:
    stage_id = args.stage.strip()
    pack_dir = Path(args.pack_dir).expanduser().resolve() if args.pack_dir else _default_visual_stage_pack_dir(stage_id)
    metadata_path = _visual_stage_metadata_path(pack_dir)
    candidate_mcp = pack_dir / "candidate.mcp.json"
    if not metadata_path.exists() or not candidate_mcp.exists():
        raise RuntimeError(f"visual stage pack is incomplete: {pack_dir}")
    metadata = _load_json(metadata_path)
    if metadata.get("stage_id") != stage_id:
        raise RuntimeError(f"visual stage pack metadata mismatch in {pack_dir}")

    repo_mcp = Path(args.repo_mcp).expanduser().resolve() if args.repo_mcp else (REPO_ROOT / ".mcp.json").resolve()
    state_path = _visual_stage_state_path(pack_dir)
    if state_path.exists():
        raise RuntimeError(f"visual stage already appears active; rollback first: {state_path}")

    if not getattr(args, "force_nonsequential", False):
        previous_stage = _baseline_visual_stage_id(stage_id)
        if previous_stage:
            previous_pack_dir = _default_visual_stage_pack_dir(previous_stage)
            if not _visual_stage_state_path(previous_pack_dir).exists():
                raise RuntimeError(f"{stage_id} requires installed stage {previous_stage} first")

    current_repo_mcp = _load_json(repo_mcp)
    backup_mcp = _visual_stage_backup_path(pack_dir, "mcp")
    _write_json(backup_mcp, current_repo_mcp)
    _write_json(repo_mcp, _load_json(candidate_mcp))
    _write_json(state_path, {
        "stage_id": stage_id,
        "applied_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "repo_mcp": str(repo_mcp),
        "backup_mcp": str(backup_mcp),
        "pack_dir": str(pack_dir),
    })

    print(f"Installed visual stage {stage_id} from {pack_dir}")
    print(f"- repo MCP: {repo_mcp}")
    return 0


def inspect_visual_pack(args: argparse.Namespace) -> int:
    stage_id = args.stage.strip()
    pack_dir = Path(args.pack_dir).expanduser().resolve() if args.pack_dir else _default_visual_stage_pack_dir(stage_id)
    state_path = _visual_stage_state_path(pack_dir)
    if not state_path.exists():
        raise RuntimeError(f"visual stage state not found: {state_path}")

    state = _load_json(state_path)
    repo_mcp = Path(str(state["repo_mcp"])).expanduser().resolve()
    candidate_mcp = _load_json(pack_dir / "candidate.mcp.json")
    current_mcp = _load_json(repo_mcp)
    print(f"Visual stage active: {stage_id}")
    print(f"- repo MCP path: {repo_mcp}")
    print(f"- repo MCP matches candidate: {'yes' if current_mcp == candidate_mcp else 'no'}")
    print(f"- applied_at: {state.get('applied_at', '(unknown)')}")
    return 0


def rollback_visual_pack(args: argparse.Namespace) -> int:
    stage_id = args.stage.strip()
    pack_dir = Path(args.pack_dir).expanduser().resolve() if args.pack_dir else _default_visual_stage_pack_dir(stage_id)
    state_path = _visual_stage_state_path(pack_dir)
    if not state_path.exists():
        raise RuntimeError(f"visual stage state not found: {state_path}")

    state = _load_json(state_path)
    repo_mcp = Path(str(state["repo_mcp"])).expanduser().resolve()
    backup_mcp = Path(str(state["backup_mcp"])).expanduser().resolve()
    if not backup_mcp.exists():
        raise RuntimeError("visual stage backup MCP is missing; refusing partial rollback")
    _write_json(repo_mcp, _load_json(backup_mcp))
    state_path.unlink()

    print(f"Rolled back visual stage {stage_id} from {pack_dir}")
    print(f"- repo MCP restored: {repo_mcp}")
    return 0


def apply_visual_pilot(args: argparse.Namespace) -> int:
    pack_dir = Path(args.pack_dir).expanduser().resolve()
    candidate_mcp = pack_dir / "candidate.mcp.json"
    candidate_settings = pack_dir / "candidate.vscode-user-settings.json"
    if not candidate_mcp.exists():
        raise RuntimeError(f"candidate MCP config is missing: {candidate_mcp}")
    if not candidate_settings.exists():
        raise RuntimeError(f"candidate VS Code settings snippet is missing: {candidate_settings}")

    repo_mcp = Path(args.repo_mcp).expanduser().resolve() if args.repo_mcp else (REPO_ROOT / ".mcp.json").resolve()
    settings_path = Path(args.settings_path).expanduser().resolve() if args.settings_path else _default_vscode_settings_path().resolve()
    state_path = _state_file_for_pack(pack_dir)
    if state_path.exists():
        raise RuntimeError(f"visual pilot appears to be active already; rollback first: {state_path}")

    current_repo_mcp = _load_json(repo_mcp)
    current_settings = _load_settings(settings_path)
    backup_mcp = _backup_file_for_pack(pack_dir, "mcp")
    backup_settings = _backup_file_for_pack(pack_dir, "settings")
    _write_json(backup_mcp, current_repo_mcp)
    _write_json(backup_settings, current_settings)

    candidate_settings_payload = _load_json(candidate_settings)
    if not isinstance(candidate_settings_payload, dict):
        raise RuntimeError(f"candidate settings snippet must be an object: {candidate_settings}")
    merged_settings = dict(current_settings)
    merged_settings.update(candidate_settings_payload)

    _write_json(repo_mcp, _load_json(candidate_mcp))
    _write_settings(settings_path, merged_settings)
    _write_json(state_path, {
        "applied_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "repo_mcp": str(repo_mcp),
        "settings_path": str(settings_path),
        "backup_mcp": str(backup_mcp),
        "backup_settings": str(backup_settings),
    })

    print(f"Applied visual pilot from {pack_dir}")
    print(f"- repo MCP: {repo_mcp}")
    print(f"- VS Code settings: {settings_path}")
    return 0


def rollback_visual_pilot(args: argparse.Namespace) -> int:
    pack_dir = Path(args.pack_dir).expanduser().resolve()
    state_path = _state_file_for_pack(pack_dir)
    if not state_path.exists():
        raise RuntimeError(f"no applied visual pilot state found in {pack_dir}")

    state = _load_json(state_path)
    repo_mcp = Path(str(state["repo_mcp"])).expanduser().resolve()
    settings_path = Path(str(state["settings_path"])).expanduser().resolve()
    backup_mcp = Path(str(state["backup_mcp"])).expanduser().resolve()
    backup_settings = Path(str(state["backup_settings"])).expanduser().resolve()
    if not backup_mcp.exists() or not backup_settings.exists():
        raise RuntimeError("visual pilot backups are missing; refusing partial rollback")

    _write_json(repo_mcp, _load_json(backup_mcp))
    _write_settings(settings_path, _load_settings(backup_settings))
    state_path.unlink()

    print(f"Rolled back visual pilot from {pack_dir}")
    print(f"- repo MCP: {repo_mcp}")
    print(f"- VS Code settings: {settings_path}")
    return 0


def install_system_wrapper(args: argparse.Namespace) -> int:
    pack_dir = Path(args.pack_dir).expanduser().resolve()
    candidate_env = pack_dir / "candidate.codex-wrapper.env.json"
    if not candidate_env.exists():
        raise RuntimeError(f"candidate wrapper env is missing: {candidate_env}")

    wrapper_dir = Path(args.wrapper_dir).expanduser().resolve() if args.wrapper_dir else _default_system_wrapper_dir()
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    state_path = _system_wrapper_state_path(wrapper_dir)
    if state_path.exists():
        raise RuntimeError(f"system wrapper already appears active; rollback first: {state_path}")

    settings_path = Path(args.settings_path).expanduser().resolve() if args.settings_path else _default_vscode_settings_path().resolve()
    current_settings = _load_settings(settings_path)
    prior_chatgpt = current_settings.get("chatgpt.cliExecutable")
    prior_path = _read_user_path_from_registry()

    real_codex = Path(args.real_codex).expanduser().resolve() if args.real_codex else Path(shutil.which("codex") or "")
    if not real_codex.exists():
        raise RuntimeError("real codex executable not found; pass --real-codex explicitly")

    env_payload = _load_json(candidate_env)
    env_payload["WIZARD_CODEX_REAL_EXE"] = str(real_codex)
    env_payload["WIZARD_CODEX_WRAPPER_MODE"] = "system"
    if not getattr(args, "keep_preflight", False):
        env_payload["WIZARD_CODEX_DISABLE_PREFLIGHT"] = "1"
    _write_json(wrapper_dir / "system.codex-wrapper.env.json", env_payload)

    launcher = wrapper_dir / "codex.cmd"
    _write_text(launcher, _wrapper_cmd_launcher("system.codex-wrapper.env.json"))
    _write_text(wrapper_dir / "codex.ps1", _wrapper_ps1_launcher("system.codex-wrapper.env.json"))
    agent_launcher = wrapper_dir / "codex-agent.cmd"
    _write_text(agent_launcher, _wrapper_cmd_launcher("system.codex-wrapper.env.json", agent_bridge=True))
    _write_text(wrapper_dir / "codex-agent.ps1", _wrapper_ps1_launcher("system.codex-wrapper.env.json", agent_bridge=True))

    updated_settings = dict(current_settings)
    updated_settings["chatgpt.cliExecutable"] = str(launcher)
    _write_settings(settings_path, updated_settings)

    updated_user_path = _prepend_user_path_entry(prior_path, wrapper_dir)
    _write_user_path_to_registry(updated_user_path)

    _write_json(state_path, {
        "installed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pack_dir": str(pack_dir),
        "wrapper_dir": str(wrapper_dir),
        "settings_path": str(settings_path),
        "prior_chatgpt_cli_executable": prior_chatgpt,
        "prior_user_path": prior_path,
        "real_codex": str(real_codex),
    })

    print(f"Installed system wrapper from {pack_dir}")
    print(f"- wrapper launcher: {launcher}")
    print(f"- agent launcher: {agent_launcher}")
    print(f"- real codex: {real_codex}")
    print(f"- VS Code settings: {settings_path}")
    print(f"- prepend PATH entry: {wrapper_dir}")
    return 0


def rollback_system_wrapper(args: argparse.Namespace) -> int:
    wrapper_dir = Path(args.wrapper_dir).expanduser().resolve() if args.wrapper_dir else _default_system_wrapper_dir()
    state_path = _system_wrapper_state_path(wrapper_dir)
    if not state_path.exists():
        raise RuntimeError(f"system wrapper state not found: {state_path}")

    state = _load_json(state_path)
    settings_path = Path(str(state["settings_path"])).expanduser().resolve()
    current_settings = _load_settings(settings_path)
    prior_chatgpt = state.get("prior_chatgpt_cli_executable")
    if prior_chatgpt:
        current_settings["chatgpt.cliExecutable"] = prior_chatgpt
    else:
        current_settings.pop("chatgpt.cliExecutable", None)
    _write_settings(settings_path, current_settings)

    prior_path = str(state.get("prior_user_path", ""))
    if prior_path:
        _write_user_path_to_registry(prior_path)
    else:
        current_path = _read_user_path_from_registry()
        _write_user_path_to_registry(_remove_user_path_entry(current_path, wrapper_dir))

    for path in (
        wrapper_dir / "codex.cmd",
        wrapper_dir / "codex.ps1",
        wrapper_dir / "codex-agent.cmd",
        wrapper_dir / "codex-agent.ps1",
        wrapper_dir / "system.codex-wrapper.env.json",
        state_path,
    ):
        if path.exists():
            path.unlink()

    print(f"Rolled back system wrapper from {wrapper_dir}")
    print(f"- VS Code settings restored: {settings_path}")
    print(f"- PATH restored")
    return 0


def inspect_system_wrapper(args: argparse.Namespace) -> int:
    wrapper_dir = Path(args.wrapper_dir).expanduser().resolve() if args.wrapper_dir else _default_system_wrapper_dir()
    state_path = _system_wrapper_state_path(wrapper_dir)
    if not state_path.exists():
        raise RuntimeError(f"system wrapper state not found: {state_path}")

    state = _load_json(state_path)
    settings_path = Path(str(state["settings_path"])).expanduser().resolve()
    settings = _load_settings(settings_path)
    path_value = _read_user_path_from_registry()
    first_entry = next((entry for entry in path_value.split(os.pathsep) if entry), "")

    print(f"System wrapper active: yes")
    print(f"- wrapper dir: {wrapper_dir}")
    print(f"- launcher exists: {'yes' if (wrapper_dir / 'codex.cmd').exists() else 'no'}")
    print(f"- ps1 launcher exists: {'yes' if (wrapper_dir / 'codex.ps1').exists() else 'no'}")
    print(f"- agent launcher exists: {'yes' if (wrapper_dir / 'codex-agent.cmd').exists() else 'no'}")
    print(f"- first PATH entry: {first_entry or '(none)'}")
    print(f"- PATH points to wrapper first: {'yes' if os.path.normcase(os.path.normpath(first_entry)) == os.path.normcase(os.path.normpath(str(wrapper_dir))) else 'no'}")
    print(f"- chatgpt.cliExecutable: {settings.get('chatgpt.cliExecutable', '(unset)')}")
    print(f"- real codex: {state.get('real_codex', '(unknown)')}")
    return 0


def verify_system_wrapper(args: argparse.Namespace) -> int:
    wrapper_dir = Path(args.wrapper_dir).expanduser().resolve() if args.wrapper_dir else _default_system_wrapper_dir()
    state_path = _system_wrapper_state_path(wrapper_dir)
    if not state_path.exists():
        raise RuntimeError(f"system wrapper state not found: {state_path}")

    probe = _fresh_shell_codex_probe(wrapper_dir, prompt=args.prompt)
    print(f"Fresh-shell wrapper probe: {'ok' if probe['returncode'] == 0 else 'failed'}")
    print(f"- wrapper dir: {wrapper_dir}")
    print(f"- wrapper first in fresh shell: {'yes' if probe['wrapper_first'] else 'no'}")
    print(f"- where codex paths: {', '.join(probe['paths']) if probe['paths'] else '(none)'}")
    print(f"- command output: {' | '.join(probe['command_output']) if probe['command_output'] else '(none)'}")
    if probe["stderr"].strip():
        print(f"- stderr: {probe['stderr'].strip()}")
    if probe["returncode"] != 0 or not probe["wrapper_first"]:
        raise RuntimeError("fresh-shell codex verification failed")
    return 0


def _codex_memory_patch_module():
    import codex_memory_patch

    return codex_memory_patch


def prepare_codex_memory_patch(args: argparse.Namespace) -> int:
    result = _codex_memory_patch_module().prepare_memory_write_patch(
        source_binary=getattr(args, "source_binary", "") or None,
        patch_root=getattr(args, "patch_root", "") or None,
        backup_root=getattr(args, "backup_root", "") or None,
        patched_binary=getattr(args, "patched_binary", "") or None,
        apply=bool(getattr(args, "apply", False)),
    )
    print(json.dumps(result, indent=2))
    return 0


def verify_codex_memory_patch(args: argparse.Namespace) -> int:
    result = _codex_memory_patch_module().verify_patched_binary(
        getattr(args, "binary"),
        prompt=getattr(args, "prompt", ""),
    )
    print(json.dumps(result, indent=2))
    return 0


def activate_codex_memory_patch(args: argparse.Namespace) -> int:
    result = _codex_memory_patch_module().activate_memory_write_patch(
        patched_binary=getattr(args, "patched_binary"),
        shim_path=getattr(args, "shim_path", "") or None,
        wrapper_env_path=getattr(args, "wrapper_env_path", "") or None,
        backup_root=getattr(args, "backup_root", "") or None,
        apply=bool(getattr(args, "apply", False)),
    )
    print(json.dumps(result, indent=2))
    return 0


def inspect_codex_memory_patch(args: argparse.Namespace) -> int:
    result = _codex_memory_patch_module().inspect_memory_write_patch(
        patched_binary=getattr(args, "patched_binary", "") or None,
        shim_path=getattr(args, "shim_path", "") or None,
        wrapper_env_path=getattr(args, "wrapper_env_path", "") or None,
    )
    print(json.dumps(result, indent=2))
    return 0


def rollback_codex_memory_patch(args: argparse.Namespace) -> int:
    result = _codex_memory_patch_module().rollback_memory_write_patch(
        getattr(args, "manifest"),
    )
    print(json.dumps(result, indent=2))
    return 0


def inspect_visual_pilot(args: argparse.Namespace) -> int:
    pack_dir = Path(args.pack_dir).expanduser().resolve()
    state_path = _state_file_for_pack(pack_dir)
    if not state_path.exists():
        raise RuntimeError(f"no applied visual pilot state found in {pack_dir}")

    state = _load_json(state_path)
    repo_mcp = Path(str(state["repo_mcp"])).expanduser().resolve()
    settings_path = Path(str(state["settings_path"])).expanduser().resolve()
    candidate_mcp = _load_json(pack_dir / "candidate.mcp.json")
    candidate_settings = _load_json(pack_dir / "candidate.vscode-user-settings.json")
    current_mcp = _load_json(repo_mcp)
    current_settings = _load_settings(settings_path)
    applied_at_raw = str(state.get("applied_at", "")).strip()
    if applied_at_raw:
        applied_at = datetime.strptime(applied_at_raw, "%Y-%m-%d %H:%M:%S")
    else:
        applied_at = datetime.fromtimestamp(state_path.stat().st_mtime)
        applied_at_raw = applied_at.strftime("%Y-%m-%d %H:%M:%S")

    logs_root = Path(args.logs_root).expanduser().resolve() if args.logs_root else _default_vscode_logs_root().resolve()
    latest_log_dir = _latest_vscode_log_dir(logs_root)
    latest_log_dir_with_codex = _latest_vscode_log_dir_with_codex(logs_root)
    codex_summary: dict[str, Any] | None = None
    if latest_log_dir_with_codex is not None:
        latest_codex_logs = _codex_logs(latest_log_dir_with_codex)
        codex_summary = _summarize_codex_logs(latest_codex_logs, applied_at)
    active_codex = _active_codex_app_server()
    process_tree = _active_codex_process_tree()

    settings_match = current_settings.get("chatgpt.cliExecutable") == candidate_settings.get("chatgpt.cliExecutable")
    mcp_match = current_mcp == candidate_mcp
    proof_prereqs_met = (
        settings_match and
        mcp_match and
        codex_summary is not None and
        codex_summary["post_apply_spawn"] and
        codex_summary["post_apply_parse_error_count"] == 0
    )
    wrapper_parent_proof = process_tree is not None and process_tree["wrapper_parent_proof"]

    print(f"Visual pilot state: {pack_dir}")
    print(f"- applied_at: {applied_at_raw or '(unknown)'}")
    print(f"- repo MCP matches candidate: {'yes' if mcp_match else 'no'}")
    print(f"- VS Code cliExecutable matches candidate: {'yes' if settings_match else 'no'}")
    print(f"- repo MCP path: {repo_mcp}")
    print(f"- settings path: {settings_path}")

    if latest_log_dir is None:
        print(f"- latest VS Code log dir: not found under {logs_root}")
        if active_codex is not None:
            print(f"- active codex app-server pid: {active_codex['pid']}")
            print(f"- active codex app-server command: {active_codex['command_display']}")
            print(f"- active codex app-server wrapper env present: {'yes' if active_codex['has_wizard_wrapper_env'] else 'no'}")
            print(f"- active codex app-server uses stock extension binary: {'yes' if active_codex['uses_stock_extension_binary'] else 'no'}")
        if process_tree is not None:
            print(f"- wrapper parent proof: {'yes' if process_tree['wrapper_parent_proof'] else 'no'}")
        return 0

    print(f"- latest VS Code log dir: {latest_log_dir}")
    if latest_log_dir_with_codex is not None and latest_log_dir_with_codex != latest_log_dir:
        print(f"- latest VS Code log dir with Codex log: {latest_log_dir_with_codex}")
    if active_codex is not None:
        print(f"- active codex app-server pid: {active_codex['pid']}")
        print(f"- active codex app-server command: {active_codex['command_display']}")
        print(f"- active codex app-server wrapper env present: {'yes' if active_codex['has_wizard_wrapper_env'] else 'no'}")
        print(f"- active codex app-server uses stock extension binary: {'yes' if active_codex['uses_stock_extension_binary'] else 'no'}")
    if process_tree is not None:
        print(f"- wrapper parent proof: {'yes' if process_tree['wrapper_parent_proof'] else 'no'}")
        if process_tree["wrapped_app_servers"]:
            pair = process_tree["wrapped_app_servers"][-1]
            print(f"- wrapper/app-server pair: wrapper pid {pair['wrapper_pid']} -> app-server pid {pair['app_server_pid']}")
    if codex_summary is None:
        if latest_log_dir_with_codex is None:
            print("- Codex log: not found in any recent VS Code log dir")
        else:
            print("- Codex log: not found in the latest VS Code log dir")
        return 0

    print(f"- Codex log: {codex_summary['path']}")
    if codex_summary.get("log_count", 0) > 1:
        print(f"- Codex logs scanned in that session: {codex_summary['log_count']}")
    print(f"- latest codex app-server spawn: {codex_summary['latest_spawn'] or '(none)'}")
    print(f"- latest post-apply spawn: {codex_summary['latest_post_apply_spawn'] or '(none)'}")
    print(f"- codex app-server spawned after apply: {'yes' if codex_summary['post_apply_spawn'] else 'no'}")
    print(f"- Codex parse errors in log: {codex_summary['parse_error_count']}")
    print(f"- post-apply parse errors in log: {codex_summary['post_apply_parse_error_count']}")
    print(f"- Codex plugin warning lines in log: {codex_summary['plugin_warning_count']}")
    print(f"- post-apply plugin warning lines in log: {codex_summary['post_apply_plugin_warning_count']}")
    for line in codex_summary["failed_fetch_tools"]:
        print(f"- failed_fetch_tools: {line}")
    for line in codex_summary["post_apply_failed_fetch_tools"]:
        print(f"- post_apply_failed_fetch_tools: {line}")
    print(f"- visual proof prerequisites met: {'yes' if proof_prereqs_met else 'no'}")

    if not codex_summary["post_apply_spawn"] and wrapper_parent_proof:
        print("- action: process proof is present, but this VS Code build still lacks a clean post-apply spawn line; run the actual visual canaries before promoting the broader safe tier")
    elif not codex_summary["post_apply_spawn"]:
        print("- action: reload VS Code window or reopen the Codex sidebar to make the new cliExecutable take effect")
    elif codex_summary["post_apply_parse_error_count"]:
        print("- action: the extension log still shows post-apply Codex parse errors; inspect recent cli messages before promoting this pilot")
    else:
        print("- action: log-based proof is clean; run the actual visual-plugin canaries before promoting the broader safe tier")

    return 0


def create_sandbox(args: argparse.Namespace) -> int:
    target = Path(args.path) if args.path else (REPO_ROOT.parent / "Wizard_Tool_Sandbox")
    if target.exists() and any(target.iterdir()) and not args.force:
        raise SystemExit(f"Refusing to overwrite non-empty sandbox at {target}. Use --force to replace it.")

    if target.exists() and args.force:
        shutil.rmtree(target)

    (target / "src").mkdir(parents=True, exist_ok=True)
    (target / "tools").mkdir(parents=True, exist_ok=True)

    _write_text(
        target / "README.md",
        textwrap.dedent(
            """\
            # Wizard Tool Sandbox

            Disposable mixed-language sandbox for one-tool-at-a-time Wizard rollout.

            Use this repo for:
            - simple canary prompts
            - one-tool bridge verification
            - no-edit micro tasks before touching real projects

            Unique search target: `SandboxLaunchProfileDefaults`
            """
        ),
    )
    _write_text(
        target / "CMakeLists.txt",
        textwrap.dedent(
            """\
            cmake_minimum_required(VERSION 3.20)
            project(WizardToolSandbox LANGUAGES CXX)

            set(CMAKE_CXX_STANDARD 23)
            add_executable(wizard_tool_sandbox src/main.cpp)
            """
        ),
    )
    _write_text(
        target / "src" / "main.cpp",
        textwrap.dedent(
            """\
            #include <iostream>
            #include <string>

            std::string SandboxLaunchProfileDefaults() {
                return "sandbox-launch-profile-defaults";
            }

            int main() {
                std::cout << "Wizard Tool Sandbox: " << SandboxLaunchProfileDefaults() << '\\n';
                return 0;
            }
            """
        ),
    )
    _write_text(
        target / "tools" / "helper.py",
        textwrap.dedent(
            """\
            def describe_launch_profile_defaults() -> str:
                return "SandboxLaunchProfileDefaults keeps the rollout symbol easy to find."


            if __name__ == "__main__":
                print(describe_launch_profile_defaults())
            """
        ),
    )
    _write_text(
        target / ".gitignore",
        "__pycache__/\n*.pyc\nbuild/\n",
    )

    print(f"Created sandbox at {target}")
    return 0


class BridgeClient:
    def __init__(self, allowed_tools: list[str], repo_root: Path, config_path: Path):
        self.allowed_tools = allowed_tools
        self.repo_root = repo_root
        self.config_path = config_path
        self.proc: subprocess.Popen[str] | None = None
        self._next_id = 1

    def __enter__(self):
        env = os.environ.copy()
        env["WIZARD_CODEX_ALLOWED_TOOLS"] = ",".join(self.allowed_tools)
        env["WIZARD_CODEX_BINARY"] = str(resolve_wizard_binary_path())
        env["WIZARD_CODEX_CONFIG"] = str(self.config_path)
        self.proc = subprocess.Popen(
            [sys.executable, str(self.repo_root / "src" / "mcp" / "codex_bridge_server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.repo_root),
            env=env,
            bufsize=1,
        )
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.proc is None:
            return
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
            self.proc.wait(timeout=5)

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.proc is None or self.proc.stdin is None or self.proc.stdout is None:
            raise RuntimeError("Bridge client is not running")

        request_id = str(self._next_id)
        self._next_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        }
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

        while True:
            line = self.proc.stdout.readline()
            if not line:
                stderr = ""
                if self.proc.stderr is not None:
                    stderr = self.proc.stderr.read().strip()
                raise RuntimeError(f"Bridge exited unexpectedly. stderr={stderr}")
            message = json.loads(line)
            if str(message.get("id")) == request_id:
                return message


def _run_binary_tool(tool_name: str, arguments: dict[str, Any], cwd: Path, config_path: Path):
    binary = resolve_wizard_binary_path()
    proc = subprocess.run(
        [
            str(binary),
            "--config", str(config_path),
            "--tool", tool_name,
            "--input", json.dumps(arguments),
            "--json-output",
        ],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    payload = json.loads(proc.stdout or "{}")
    if proc.returncode != 0 or not payload.get("success", False):
        message = payload.get("error") or payload.get("content") or proc.stderr.strip()
        raise RuntimeError(message or f"{tool_name} failed")
    return payload


def _step_tool_args(step: dict[str, Any], project_root: Path) -> dict[str, Any]:
    args = copy.deepcopy(step.get("tool_args", {}))
    if args.get("path") == ".":
        args["path"] = str(project_root)
    return args


def _prewarm_if_needed(step: dict[str, Any], project_root: Path, config_path: Path):
    prewarm = step.get("prewarm_tool")
    if not prewarm:
        return
    args = copy.deepcopy(step.get("prewarm_args", {}))
    if args.get("path") == ".":
        args["path"] = str(project_root)
    _run_binary_tool(prewarm, args, REPO_ROOT, config_path)


def _run_build_tree_precheck(project_root: Path, build_dir_arg: str):
    verify_script = REPO_ROOT / "scripts" / "verify_build_tree.py"
    build_dir = Path(build_dir_arg).expanduser()
    if not build_dir.is_absolute():
        build_dir = project_root / build_dir
    build_dir = build_dir.resolve()
    print(f"Running build-tree precheck for {build_dir}")
    proc = subprocess.run(
        [
            sys.executable,
            str(verify_script),
            "--repo",
            str(project_root),
            "--build-dir",
            str(build_dir),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    if proc.returncode != 0:
        raise RuntimeError(
            "Build-tree precheck failed before rollout canaries ran. "
            "Fix the build directory and rerun verify-step."
        )
    print("Build-tree precheck passed.")


def verify_step(args: argparse.Namespace) -> int:
    steps = _steps_by_id()
    step = steps[args.step]
    baseline_ids = _parse_step_csv(args.baseline_enabled)
    _validate_progression(baseline_ids, args.step)
    candidate_ids = [*baseline_ids, args.step]
    project_root = (Path(args.project_root) if args.project_root else REPO_ROOT).resolve()
    _run_build_tree_precheck(project_root, args.build_dir)
    workspace_roots = _workspace_roots(args.workspace_root, project_root)
    runtime_dir = REPO_ROOT / ".wizard_tool_rollout" / "verify" / args.step
    config_path = _write_rollout_config(runtime_dir / "wizard.rollout.config.yaml", workspace_roots)

    print(f"Verifying rollout step {args.step} against {project_root}")

    if step["kind"] == "mcp_tool":
        allowed_tools = _enabled_tool_names(candidate_ids)
        _prewarm_if_needed(step, project_root, config_path)
        with BridgeClient(allowed_tools, REPO_ROOT, config_path) as client:
            init = client.request("initialize")
            if "result" not in init:
                raise RuntimeError("initialize failed")

            listed = client.request("tools/list")
            tools = listed.get("result", {}).get("tools", [])
            names = [tool.get("name", "") for tool in tools]
            if set(names) != set(allowed_tools):
                raise RuntimeError(f"Unexpected tool list: {names} vs {allowed_tools}")

            allowed = client.request("tools/call", {
                "name": step["tool"],
                "arguments": _step_tool_args(step, project_root),
            })
            if allowed.get("result", {}).get("isError"):
                raise RuntimeError(f"Allowed tool canary failed: {allowed}")

            denied = client.request("tools/call", {
                "name": "git_status",
                "arguments": {"path": str(project_root)},
            })
            if not denied.get("result", {}).get("isError"):
                raise RuntimeError("Disallowed tool unexpectedly succeeded")

        print("Bridge canary passed.")
    elif step.get("hook") == "codex_preflight":
        result = _codex_preflight_module().codex_preflight(
            prompt=step["sample_prompt"],
            cwd=str(project_root),
            session_id="wizard-rollout-canary",
            binary_path=str(resolve_wizard_binary_path()),
        )
        if "<codex-preflight>" not in result.get("preflight_block", ""):
            raise RuntimeError("codex_preflight did not emit a preflight block")
        print("Preflight canary passed.")
    elif step.get("hook") == "caveat_hedge":
        caveat_module = importlib.import_module("caveat_hedge_hook")
        hit = caveat_module._find_hedge("Verified build. Next step is straightforward: add one more test.")
        if not hit:
            raise RuntimeError("caveat_hedge stop hook did not catch the known-bad trailer")
        clean = caveat_module._find_hedge("Verified build and added the missing test. All requested work is complete.")
        if clean is not None:
            raise RuntimeError("caveat_hedge stop hook falsely blocked a clean completion")
        print("Caveat stop-hook canary passed.")
    elif step.get("hook") == "premature_stop":
        hook_module = importlib.import_module("premature_stop_hook")
        with tempfile.TemporaryDirectory(prefix="wizard_premature_stop_") as tmp:
            probe = subprocess.run(
                [sys.executable, str(REPO_ROOT / "src" / "mcp" / "premature_stop_hook.py")],
                input=json.dumps({
                    "assistant_text": "I finished the first part. Next step is to wire the remaining phase.",
                    "last_user": "Please do the whole task end-to-end and do not stop after the first phase.",
                    "earlier_user": "Implement all phases and verify them.",
                }),
                capture_output=True,
                text=True,
                check=False,
                cwd=tmp,
            )
        parsed = json.loads((probe.stdout or "{}").strip() or "{}")
        if parsed.get("decision") != "block":
            raise RuntimeError("premature_stop hook did not block a known partial completion")
        if "continue" not in str(parsed.get("reason", "")).lower() and "stop blocked" not in str(parsed.get("reason", "")).lower():
            raise RuntimeError("premature_stop hook returned an unexpected block reason")
        print("Premature stop-hook canary passed.")
    elif step.get("hook") == "not_green":
        with tempfile.TemporaryDirectory(prefix="wizard_not_green_") as tmp:
            probe = subprocess.run(
                [sys.executable, str(REPO_ROOT / "src" / "mcp" / "not_green_stop_hook.py")],
                input=json.dumps({
                    "assistant_text": "The long visual test is still not green: worker-1 terminal stayed empty.",
                    "last_user": "Run tests and keep fixing until green.",
                }),
                capture_output=True,
                text=True,
                check=False,
                cwd=tmp,
            )
        parsed = json.loads((probe.stdout or "{}").strip() or "{}")
        if parsed.get("decision") != "block":
            raise RuntimeError("not_green hook did not block a known failing verification")
        clean = subprocess.run(
            [sys.executable, str(REPO_ROOT / "src" / "mcp" / "not_green_stop_hook.py")],
            input=json.dumps({"assistant_text": "Ran pytest and ctest. All tests passed; verification is green."}),
            capture_output=True,
            text=True,
            check=False,
        )
        if clean.stdout.strip():
            raise RuntimeError("not_green hook falsely blocked a clean verification")
        print("Not-green stop-hook canary passed.")
    else:
        raise RuntimeError(f"Unsupported wrapper hook step: {step.get('hook')}")

    print()
    print(_canaries_for_step(args.step))
    return 0


def print_canaries(args: argparse.Namespace) -> int:
    print(_canaries_for_step(args.step))
    return 0


def _fake_codex_app_server_script() -> str:
    return textwrap.dedent(
        """\
        #!/usr/bin/env python3
        import json
        import sys

        for raw_line in sys.stdin:
            if not raw_line.strip():
                continue
            message = json.loads(raw_line)
            params = message.get("params", {})
            method = message.get("method")
            if method == "thread/start":
                result = {
                    "thread": {
                        "id": params.get("threadId", "thread-test"),
                        "cwd": params.get("cwd", ""),
                    },
                    "cwd": params.get("cwd", ""),
                }
            elif method in {"turn/start", "turn/steer"}:
                result = {
                    "thread": {
                        "id": params.get("threadId", "thread-test"),
                        "cwd": params.get("cwd", ""),
                    },
                    "cwd": params.get("cwd", ""),
                    "echo_input": params.get("input", []),
                }
            else:
                result = {"ok": True}
            print(json.dumps({"jsonrpc": "2.0", "id": message.get("id"), "result": result}), flush=True)
        """
    )


def _send_jsonrpc(proc: subprocess.Popen[str], payload: dict[str, Any]) -> dict[str, Any]:
    if proc.stdin is None or proc.stdout is None:
        raise RuntimeError("visual pilot process is missing stdio pipes")
    proc.stdin.write(json.dumps(payload) + "\n")
    proc.stdin.flush()

    while True:
        line = proc.stdout.readline()
        if not line:
            stderr = ""
            if proc.stderr is not None:
                stderr = proc.stderr.read().strip()
            raise RuntimeError(f"visual pilot exited unexpectedly. stderr={stderr}")
        message = json.loads(line)
        if str(message.get("id")) == str(payload.get("id")):
            return message


def _first_text_input(result: dict[str, Any]) -> str:
    items = result.get("result", {}).get("echo_input", [])
    if not isinstance(items, list):
        raise RuntimeError("visual pilot response did not include echo_input")
    for item in items:
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            return item["text"]
    raise RuntimeError("visual pilot response did not include a text input item")


def verify_visual_pilot(args: argparse.Namespace) -> int:
    launcher = Path(args.launcher).expanduser().resolve()
    if not launcher.exists():
        raise RuntimeError(f"launcher does not exist: {launcher}")

    env_json = Path(args.env_json).expanduser().resolve() if args.env_json else None
    preflight_expected = args.expect_preflight
    if preflight_expected == "auto" and env_json is not None and env_json.exists():
        payload = _load_json(env_json)
        if payload.get("WIZARD_CODEX_DISABLE_PREFLIGHT") == "1":
            preflight_expected = "no"
        else:
            preflight_expected = "yes"

    cwd = Path(args.cwd).expanduser().resolve() if args.cwd else REPO_ROOT

    with tempfile.TemporaryDirectory(prefix="wizard_visual_pilot_") as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        fake_server = temp_dir / "fake_codex_app_server.py"
        _write_executable_text(fake_server, _fake_codex_app_server_script())
        real_executable = fake_server
        if os.name == "nt":
            fake_server_cmd = temp_dir / "fake_codex_app_server.cmd"
            _write_text(
                fake_server_cmd,
                f'@echo off\r\n"{sys.executable}" "{fake_server}" %*\r\n',
            )
            real_executable = fake_server_cmd

        env = os.environ.copy()
        env["WIZARD_CODEX_REAL_EXE"] = str(real_executable)
        proc = subprocess.Popen(
            [str(launcher), "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(REPO_ROOT),
            env=env,
            bufsize=1,
        )
        try:
            quiet = _send_jsonrpc(proc, {
                "jsonrpc": "2.0",
                "id": "1",
                "method": "turn/start",
                "params": {
                    "threadId": "thread-quiet",
                    "cwd": str(cwd),
                    "input": [{"type": "text", "text": "Reply with exactly: alive"}],
                },
            })
            quiet_text = _first_text_input(quiet)
            if quiet_text != "Reply with exactly: alive":
                raise RuntimeError(f"quiet canary injected unexpected context: {quiet_text!r}")

            active = _send_jsonrpc(proc, {
                "jsonrpc": "2.0",
                "id": "2",
                "method": "turn/start",
                "params": {
                    "threadId": "thread-active",
                    "cwd": str(cwd),
                    "input": [
                        {
                            "type": "mention",
                            "path": str(REPO_ROOT / "src" / "team_app" / "launch_profile_utils.cpp"),
                            "name": "launch_profile_utils.cpp",
                        },
                        {
                            "type": "text",
                            "text": VISUAL_PILOT_HIGH_SIGNAL_PROMPT,
                        },
                    ],
                },
            })
            active_text = _first_text_input(active)
            injected = "<codex-preflight>" in active_text
            if preflight_expected == "yes" and not injected:
                raise RuntimeError(
                    "expected preflight injection for the visual pilot candidate; "
                    f"active prompt echoed back as {active_text!r}"
                )
            if preflight_expected == "no" and injected:
                raise RuntimeError(
                    "expected the visual pilot candidate to keep preflight disabled; "
                    f"active prompt echoed back as {active_text!r}"
                )
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
                proc.wait(timeout=5)

    print(f"Visual pilot passed for {launcher}")
    print(f"- quiet canary stayed quiet")
    print(f"- active canary preflight injected: {'yes' if injected else 'no'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Safe one-tool-at-a-time Wizard rollout helper")
    sub = parser.add_subparsers(dest="command", required=True)

    list_skill_parser = sub.add_parser("list-skill-pack", help="List repo-managed skills and compare them with ~/.codex/skills")
    list_skill_parser.add_argument("--repo-skills-dir", default="", help="Source repo skills directory (default: repo ./skills)")
    list_skill_parser.add_argument("--global-skills-dir", default="", help="Target global skills directory (default: ~/.codex/skills)")
    list_skill_parser.add_argument("--skill-set", default="", help="Optional named skill set from config/tool_rollout/skill_sets.json")
    list_skill_parser.set_defaults(func=list_skill_pack)

    verify_skill_parser = sub.add_parser("verify-skill-pack", help="Validate repo-managed skills and compare them with ~/.codex/skills")
    verify_skill_parser.add_argument("--repo-skills-dir", default="", help="Source repo skills directory (default: repo ./skills)")
    verify_skill_parser.add_argument("--global-skills-dir", default="", help="Target global skills directory (default: ~/.codex/skills)")
    verify_skill_parser.add_argument("--skill-set", default="", help="Optional named skill set from config/tool_rollout/skill_sets.json")
    verify_skill_parser.set_defaults(func=verify_skill_pack)

    install_skill_parser = sub.add_parser("install-skill-pack", help="Install repo-managed skills into ~/.codex/skills with rollback metadata")
    install_skill_parser.add_argument("--repo-skills-dir", default="", help="Source repo skills directory (default: repo ./skills)")
    install_skill_parser.add_argument("--global-skills-dir", default="", help="Target global skills directory (default: ~/.codex/skills)")
    install_skill_parser.add_argument("--state-path", default="", help="State manifest path (default: ~/.codex/skill-pack-state/wizard-skill-pack.json)")
    install_skill_parser.add_argument("--skill-set", default="", help="Optional named skill set from config/tool_rollout/skill_sets.json")
    install_skill_parser.set_defaults(func=install_skill_pack)

    rollback_skill_parser = sub.add_parser("rollback-skill-pack", help="Rollback the repo-managed skills previously installed into ~/.codex/skills")
    rollback_skill_parser.add_argument("--global-skills-dir", default="", help="Target global skills directory (default: ~/.codex/skills)")
    rollback_skill_parser.add_argument("--state-path", default="", help="State manifest path (default: ~/.codex/skill-pack-state/wizard-skill-pack.json)")
    rollback_skill_parser.add_argument("--skill-set", default="", help="Optional named skill set from config/tool_rollout/skill_sets.json")
    rollback_skill_parser.set_defaults(func=rollback_skill_pack)

    inspect_skill_parser = sub.add_parser("inspect-skill-pack", help="Inspect the installed repo-managed skill-pack state and drift")
    inspect_skill_parser.add_argument("--repo-skills-dir", default="", help="Source repo skills directory (default: repo ./skills)")
    inspect_skill_parser.add_argument("--global-skills-dir", default="", help="Target global skills directory (default: ~/.codex/skills)")
    inspect_skill_parser.add_argument("--state-path", default="", help="State manifest path (default: ~/.codex/skill-pack-state/wizard-skill-pack.json)")
    inspect_skill_parser.add_argument("--skill-set", default="", help="Optional named skill set from config/tool_rollout/skill_sets.json")
    inspect_skill_parser.set_defaults(func=inspect_skill_pack)

    create_pack_parser = sub.add_parser("create-pack", help="Write baseline/candidate/rollback rollout files")
    create_pack_parser.add_argument("--enable-step", required=True, choices=_all_step_ids())
    create_pack_parser.add_argument("--baseline-enabled", default="", help="Comma-separated previously promoted step IDs")
    create_pack_parser.add_argument("--base-mcp", default="", help="Base .mcp.json to sanitize and extend")
    create_pack_parser.add_argument("--output-dir", default="", help="Output directory for the generated pack")
    create_pack_parser.add_argument(
        "--workspace-root",
        action="append",
        default=[],
        help="Workspace root to allow in the generated Wizard config. Repeat to add more than one.",
    )
    create_pack_parser.set_defaults(func=create_pack)

    sandbox_parser = sub.add_parser("create-sandbox", help="Create the disposable Wizard rollout sandbox")
    sandbox_parser.add_argument("--path", default="", help="Sandbox destination path")
    sandbox_parser.add_argument("--force", action="store_true", help="Replace an existing non-empty sandbox")
    sandbox_parser.set_defaults(func=create_sandbox)

    verify_parser = sub.add_parser("verify-step", help="Run a direct canary for one rollout step")
    verify_parser.add_argument("--step", required=True, choices=_all_step_ids())
    verify_parser.add_argument("--baseline-enabled", default="", help="Comma-separated previously promoted step IDs")
    verify_parser.add_argument("--project-root", default="", help="Project root used for direct tool canaries")
    verify_parser.add_argument(
        "--build-dir",
        default="build",
        help="Build directory to validate before running rollout canaries (default: build).",
    )
    verify_parser.add_argument(
        "--workspace-root",
        action="append",
        default=[],
        help="Workspace root to allow during direct verification. Defaults to --project-root.",
    )
    verify_parser.set_defaults(func=verify_step)

    canary_parser = sub.add_parser("print-canaries", help="Print the chat canaries for one rollout step")
    canary_parser.add_argument("--step", required=True, choices=_all_step_ids())
    canary_parser.set_defaults(func=print_canaries)

    list_visual_parser = sub.add_parser("list-visual-stages", help="List the configured staged DAB visual rollout lanes")
    list_visual_parser.set_defaults(func=list_visual_stages)

    create_visual_parser = sub.add_parser("create-visual-pack", help="Create a staged DAB rollout pack")
    create_visual_parser.add_argument("--stage", required=True, choices=_all_visual_stage_ids())
    create_visual_parser.add_argument("--base-mcp", default="", help="Baseline .mcp.json to sanitize and extend")
    create_visual_parser.add_argument("--output-dir", default="", help="Directory to write the visual stage pack")
    create_visual_parser.add_argument(
        "--workspace-root",
        action="append",
        default=[],
        help="Workspace root to allow in the generated visual rollout config.",
    )
    create_visual_parser.set_defaults(func=create_visual_pack)

    verify_visual_stage_parser = sub.add_parser("verify-visual-stage", help="Run structural and optional live canaries for one staged DAB lane")
    verify_visual_stage_parser.add_argument("--stage", required=True, choices=_all_visual_stage_ids())
    verify_visual_stage_parser.add_argument("--project-root", default="", help="Project root used for DAB stage verification")
    verify_visual_stage_parser.add_argument(
        "--workspace-root",
        action="append",
        default=[],
        help="Workspace root to allow during direct verification. Defaults to --project-root.",
    )
    verify_visual_stage_parser.add_argument("--active-stage", default="", choices=["", *_all_visual_stage_ids()], help="Currently active earlier visual stage")
    verify_visual_stage_parser.add_argument("--force-nonsequential", action="store_true", help="Allow verifying a stage without the expected earlier stage being active")
    verify_visual_stage_parser.add_argument("--hwnd", type=int, default=0, help="Live target window handle for DAB canaries")
    verify_visual_stage_parser.add_argument("--window-title-regex", default="", help="Title regex used to locate or recover the live target window")
    verify_visual_stage_parser.add_argument("--navigation-target", default="terminal", help="Reversible navigation target for stage 2 canaries")
    verify_visual_stage_parser.add_argument("--then-type", default="", help="Optional text to type after the stage 2 navigation shortcut")
    verify_visual_stage_parser.add_argument("--click-text", default="", help="Safe visible label to click for stage 3 canaries")
    verify_visual_stage_parser.add_argument("--click-occurrence", type=int, default=1, help="Occurrence index used with --click-text")
    verify_visual_stage_parser.add_argument("--send-keys", default="", help="Explicit non-destructive key sequence for stage 3 canaries")
    verify_visual_stage_parser.set_defaults(func=verify_visual_stage)

    install_visual_pack_parser = sub.add_parser("install-visual-pack", help="Apply a staged DAB pack to the repo MCP config")
    install_visual_pack_parser.add_argument("--stage", required=True, choices=_all_visual_stage_ids())
    install_visual_pack_parser.add_argument("--pack-dir", default="", help="Visual stage pack directory")
    install_visual_pack_parser.add_argument("--repo-mcp", default="", help="Target .mcp.json path to replace for the staged visual lane")
    install_visual_pack_parser.add_argument("--force-nonsequential", action="store_true", help="Allow installing a later stage without the earlier stage state file")
    install_visual_pack_parser.set_defaults(func=install_visual_pack)

    inspect_visual_pack_parser = sub.add_parser("inspect-visual-pack", help="Inspect the currently applied staged DAB pack")
    inspect_visual_pack_parser.add_argument("--stage", required=True, choices=_all_visual_stage_ids())
    inspect_visual_pack_parser.add_argument("--pack-dir", default="", help="Visual stage pack directory")
    inspect_visual_pack_parser.set_defaults(func=inspect_visual_pack)

    rollback_visual_pack_parser = sub.add_parser("rollback-visual-pack", help="Rollback a staged DAB pack from the repo MCP config")
    rollback_visual_pack_parser.add_argument("--stage", required=True, choices=_all_visual_stage_ids())
    rollback_visual_pack_parser.add_argument("--pack-dir", default="", help="Visual stage pack directory")
    rollback_visual_pack_parser.set_defaults(func=rollback_visual_pack)

    visual_parser = sub.add_parser("verify-visual-pilot", help="Exercise the wrapper app-server path used by the VS Code visual plugin")
    visual_parser.add_argument("--launcher", required=True, help="Path to the candidate wrapper launcher used as chatgpt.cliExecutable")
    visual_parser.add_argument("--env-json", default="", help="Optional wrapper env JSON used to auto-detect whether preflight should be enabled")
    visual_parser.add_argument("--cwd", default="", help="Working directory used for the pilot requests")
    visual_parser.add_argument(
        "--expect-preflight",
        choices=("auto", "yes", "no"),
        default="auto",
        help="Whether the active visual pilot should inject preflight for the high-signal canary",
    )
    visual_parser.set_defaults(func=verify_visual_pilot)

    apply_visual_parser = sub.add_parser("apply-visual-pilot", help="Apply the candidate VS Code setting and repo MCP config for a live visual pilot")
    apply_visual_parser.add_argument("--pack-dir", required=True, help="Rollout pack directory that contains candidate.* pilot files")
    apply_visual_parser.add_argument("--repo-mcp", default="", help="Target .mcp.json path to replace for the pilot")
    apply_visual_parser.add_argument("--settings-path", default="", help="VS Code user settings path to update for the pilot")
    apply_visual_parser.set_defaults(func=apply_visual_pilot)

    rollback_visual_parser = sub.add_parser("rollback-visual-pilot", help="Restore VS Code settings and repo MCP config after a live visual pilot")
    rollback_visual_parser.add_argument("--pack-dir", required=True, help="Rollout pack directory that contains the pilot backup state")
    rollback_visual_parser.set_defaults(func=rollback_visual_pilot)

    inspect_visual_parser = sub.add_parser("inspect-visual-pilot", help="Inspect the latest VS Code Codex log for the currently applied visual pilot")
    inspect_visual_parser.add_argument("--pack-dir", required=True, help="Rollout pack directory that contains the pilot state file")
    inspect_visual_parser.add_argument("--logs-root", default="", help="Optional VS Code logs root to inspect instead of the platform default")
    inspect_visual_parser.set_defaults(func=inspect_visual_pilot)

    install_system_parser = sub.add_parser("install-system-wrapper", help="Promote a candidate wrapper pack to the machine-wide Codex default")
    install_system_parser.add_argument("--pack-dir", required=True, help="Rollout pack directory containing candidate wrapper files")
    install_system_parser.add_argument("--wrapper-dir", default="", help="Stable global wrapper directory (default: ~/.codex/system-wrapper)")
    install_system_parser.add_argument("--settings-path", default="", help="VS Code settings path to update")
    install_system_parser.add_argument("--real-codex", default="", help="Explicit real Codex executable to chain to")
    install_system_parser.add_argument("--keep-preflight", action="store_true", help="Leave preflight enabled in the system wrapper env")
    install_system_parser.set_defaults(func=install_system_wrapper)

    rollback_system_parser = sub.add_parser("rollback-system-wrapper", help="Restore PATH and VS Code settings after install-system-wrapper")
    rollback_system_parser.add_argument("--wrapper-dir", default="", help="Stable global wrapper directory (default: ~/.codex/system-wrapper)")
    rollback_system_parser.set_defaults(func=rollback_system_wrapper)

    inspect_system_parser = sub.add_parser("inspect-system-wrapper", help="Inspect the machine-wide Codex wrapper installation")
    inspect_system_parser.add_argument("--wrapper-dir", default="", help="Stable global wrapper directory (default: ~/.codex/system-wrapper)")
    inspect_system_parser.set_defaults(func=inspect_system_wrapper)

    verify_system_parser = sub.add_parser("verify-system-wrapper", help="Verify that a fresh shell resolves codex to the system wrapper and can execute a canary prompt")
    verify_system_parser.add_argument("--wrapper-dir", default="", help="Stable global wrapper directory (default: ~/.codex/system-wrapper)")
    verify_system_parser.add_argument("--prompt", default="Reply with exactly: alive", help="Canary prompt to run through codex exec in the fresh-shell probe")
    verify_system_parser.set_defaults(func=verify_system_wrapper)

    prepare_memory_patch_parser = sub.add_parser("prepare-codex-memory-patch", help="Copy and patch a Codex binary without activating it")
    prepare_memory_patch_parser.add_argument("--source-binary", default="", help="Optional stock Codex binary to patch")
    prepare_memory_patch_parser.add_argument("--patch-root", default="", help="Optional patched-binary root")
    prepare_memory_patch_parser.add_argument("--backup-root", default="", help="Optional backup root")
    prepare_memory_patch_parser.add_argument("--patched-binary", default="", help="Optional exact patched binary path")
    prepare_memory_patch_parser.add_argument("--apply", action="store_true", help="Actually write the patched copy")
    prepare_memory_patch_parser.set_defaults(func=prepare_codex_memory_patch)

    verify_memory_patch_parser = sub.add_parser("verify-codex-memory-patch", help="Verify a patched binary before activation")
    verify_memory_patch_parser.add_argument("--binary", required=True, help="Patched binary path")
    verify_memory_patch_parser.add_argument("--prompt", default="", help="Optional prompt for codex exec -")
    verify_memory_patch_parser.set_defaults(func=verify_codex_memory_patch)

    activate_memory_patch_parser = sub.add_parser("activate-codex-memory-patch", help="Retarget shim/wrapper to a verified patched binary")
    activate_memory_patch_parser.add_argument("--patched-binary", required=True, help="Verified patched binary path")
    activate_memory_patch_parser.add_argument("--shim-path", default="", help="Optional codex.cmd path to retarget")
    activate_memory_patch_parser.add_argument("--wrapper-env-path", default="", help="Optional wrapper env JSON path to retarget")
    activate_memory_patch_parser.add_argument("--backup-root", default="", help="Optional activation backup root")
    activate_memory_patch_parser.add_argument("--apply", action="store_true", help="Actually retarget shim/wrapper")
    activate_memory_patch_parser.set_defaults(func=activate_codex_memory_patch)

    inspect_memory_patch_parser = sub.add_parser("inspect-codex-memory-patch", help="Inspect current memory-write patch wiring")
    inspect_memory_patch_parser.add_argument("--patched-binary", default="", help="Optional patched binary path")
    inspect_memory_patch_parser.add_argument("--shim-path", default="", help="Optional codex.cmd path")
    inspect_memory_patch_parser.add_argument("--wrapper-env-path", default="", help="Optional wrapper env JSON path")
    inspect_memory_patch_parser.set_defaults(func=inspect_codex_memory_patch)

    rollback_memory_patch_parser = sub.add_parser("rollback-codex-memory-patch", help="Restore shim/wrapper from an activation manifest")
    rollback_memory_patch_parser.add_argument("--manifest", required=True, help="Activation manifest path")
    rollback_memory_patch_parser.set_defaults(func=rollback_codex_memory_patch)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    if raw_argv and raw_argv[0] == "portable-tier0":
        return _portable_tier0_main(raw_argv[1:])

    parser = build_parser()
    args = parser.parse_args(raw_argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
