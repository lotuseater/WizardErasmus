#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_DIR = REPO_ROOT / "src" / "mcp"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import codex_memory_patch  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Prepare, activate, inspect, and rollback the Codex memory-write binary patch")
    sub = parser.add_subparsers(dest="command", required=True)

    prepare = sub.add_parser("prepare", help="Copy and patch a Codex binary without activating it")
    prepare.add_argument("--source-binary", default="", help="Optional stock Codex binary to patch")
    prepare.add_argument("--patch-root", default="", help="Optional patched-binary root")
    prepare.add_argument("--backup-root", default="", help="Optional backup root")
    prepare.add_argument("--patched-binary", default="", help="Optional exact patched output path")
    prepare.add_argument("--apply", action="store_true", help="Actually write the patched copy")
    prepare.set_defaults(func=run_prepare)

    verify = sub.add_parser("verify", help="Verify a patched binary with --version and optional exec prompt")
    verify.add_argument("--binary", required=True, help="Patched binary path")
    verify.add_argument("--prompt", default="", help="Optional prompt for `codex exec -`")
    verify.set_defaults(func=run_verify)

    activate = sub.add_parser("activate", help="Retarget shim/wrapper to a patched binary after verification")
    activate.add_argument("--patched-binary", required=True, help="Patched binary path")
    activate.add_argument("--shim-path", default="", help="Optional codex.cmd path to retarget")
    activate.add_argument("--wrapper-env-path", default="", help="Optional wrapper env JSON to retarget")
    activate.add_argument("--backup-root", default="", help="Optional backup root")
    activate.add_argument("--apply", action="store_true", help="Actually retarget shim/wrapper")
    activate.set_defaults(func=run_activate)

    inspect = sub.add_parser("inspect", help="Inspect the current memory-write patch wiring")
    inspect.add_argument("--patched-binary", default="", help="Optional patched binary path to inspect")
    inspect.add_argument("--shim-path", default="", help="Optional codex.cmd path")
    inspect.add_argument("--wrapper-env-path", default="", help="Optional wrapper env JSON path")
    inspect.set_defaults(func=run_inspect)

    rollback = sub.add_parser("rollback", help="Restore shim/wrapper from an activation manifest")
    rollback.add_argument("--manifest", required=True, help="Activation manifest path")
    rollback.set_defaults(func=run_rollback)
    return parser


def _emit(payload: dict) -> int:
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    return 0


def run_prepare(args: argparse.Namespace) -> int:
    return _emit(
        codex_memory_patch.prepare_memory_write_patch(
            source_binary=args.source_binary or None,
            patch_root=args.patch_root or None,
            backup_root=args.backup_root or None,
            patched_binary=args.patched_binary or None,
            apply=args.apply,
        )
    )


def run_verify(args: argparse.Namespace) -> int:
    return _emit(codex_memory_patch.verify_patched_binary(args.binary, prompt=args.prompt))


def run_activate(args: argparse.Namespace) -> int:
    return _emit(
        codex_memory_patch.activate_memory_write_patch(
            patched_binary=args.patched_binary,
            shim_path=args.shim_path or None,
            wrapper_env_path=args.wrapper_env_path or None,
            backup_root=args.backup_root or None,
            apply=args.apply,
        )
    )


def run_inspect(args: argparse.Namespace) -> int:
    return _emit(
        codex_memory_patch.inspect_memory_write_patch(
            patched_binary=args.patched_binary or None,
            shim_path=args.shim_path or None,
            wrapper_env_path=args.wrapper_env_path or None,
        )
    )


def run_rollback(args: argparse.Namespace) -> int:
    return _emit(codex_memory_patch.rollback_memory_write_patch(args.manifest))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
