#!/usr/bin/env python3
"""Manage the local Codex skill pack and native tool hooks."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_DIR = REPO_ROOT / "src" / "mcp"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import codex_global_tooling as tooling


def _default_skill_target() -> Path:
    return Path.home() / ".codex" / "skills"


def _default_hooks_path() -> Path:
    return Path.home() / ".codex" / "hooks.json"


def cmd_list_skills(_: argparse.Namespace) -> int:
    for name in tooling.repo_skill_names():
        print(name)
    return 0


def cmd_install_skills(args: argparse.Namespace) -> int:
    selected = [item.strip() for item in args.skills.split(",") if item.strip()] if args.skills else None
    installed = tooling.install_skills(
        target_root=Path(args.target_root).expanduser(),
        selected=selected,
    )
    for path in installed:
        print(path)
    return 0


def cmd_build_hooks(args: argparse.Namespace) -> int:
    enabled = [item.strip() for item in args.hooks.split(",") if item.strip()]
    resolved = tooling.resolve_enabled_hooks(enabled_hooks=enabled, profile=args.profile)
    payload = tooling.build_hooks_config(resolved, python_executable=sys.executable)
    output = Path(args.output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(output)
    return 0


def cmd_install_hooks(args: argparse.Namespace) -> int:
    enabled = [item.strip() for item in args.hooks.split(",") if item.strip()]
    target = Path(args.hooks_path).expanduser()
    backup_dir = Path(args.backup_dir).expanduser() if args.backup_dir else None
    tooling.install_hooks(
        hooks_path=target,
        enabled_hooks=enabled,
        profile=args.profile,
        python_executable=sys.executable,
        backup_dir=backup_dir,
    )
    print(target)
    return 0


def cmd_inspect_hooks(args: argparse.Namespace) -> int:
    summary = tooling.read_hooks_summary(Path(args.hooks_path).expanduser())
    print(json.dumps(summary, indent=2))
    return 0


def cmd_list_hook_profiles(_: argparse.Namespace) -> int:
    print(json.dumps(tooling.HOOK_PROFILES, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage Codex skills and native tool hooks")
    sub = parser.add_subparsers(dest="command", required=True)

    list_skills = sub.add_parser("list-skills", help="List the repo-managed Codex skills")
    list_skills.set_defaults(func=cmd_list_skills)

    install_skills = sub.add_parser("install-skills", help="Install repo-managed skills into ~/.codex/skills")
    install_skills.add_argument("--skills", default="", help="Comma-separated skill names; default installs all repo skills")
    install_skills.add_argument("--target-root", default=str(_default_skill_target()))
    install_skills.set_defaults(func=cmd_install_skills)

    build_hooks = sub.add_parser("build-hooks", help="Write a hooks.json payload without installing it")
    build_hooks.add_argument("--hooks", default="syntax_check", help="Comma-separated native hook names")
    build_hooks.add_argument("--profile", default="", help="Named native hook profile")
    build_hooks.add_argument("--output", required=True)
    build_hooks.set_defaults(func=cmd_build_hooks)

    install_hooks = sub.add_parser("install-hooks", help="Install native Codex hooks into ~/.codex/hooks.json")
    install_hooks.add_argument("--hooks", default="syntax_check", help="Comma-separated native hook names")
    install_hooks.add_argument("--profile", default="", help="Named native hook profile")
    install_hooks.add_argument("--hooks-path", default=str(_default_hooks_path()))
    install_hooks.add_argument("--backup-dir", default="")
    install_hooks.set_defaults(func=cmd_install_hooks)

    inspect_hooks = sub.add_parser("inspect-hooks", help="Summarize the installed ~/.codex/hooks.json")
    inspect_hooks.add_argument("--hooks-path", default=str(_default_hooks_path()))
    inspect_hooks.set_defaults(func=cmd_inspect_hooks)

    list_profiles = sub.add_parser("list-hook-profiles", help="List managed native hook profiles")
    list_profiles.set_defaults(func=cmd_list_hook_profiles)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
