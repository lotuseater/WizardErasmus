#!/usr/bin/env python3
"""
Load a generated wrapper env JSON file, then exec the Codex wrapper.

This keeps rollout packs directly runnable from macOS/Linux shells and Windows
command prompts without manually translating env JSON into shell syntax.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
WRAPPER_PATH = REPO_ROOT / "src" / "mcp" / "codex_cli_wrapper.py"


def load_wrapper_env(path: Path) -> dict[str, str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"wrapper env JSON must be an object: {path}")
    env: dict[str, str] = {}
    for key, value in payload.items():
        if not isinstance(key, str):
            raise ValueError(f"wrapper env key must be a string: {key!r}")
        if not isinstance(value, str):
            raise ValueError(f"wrapper env value must be a string for {key!r}")
        env[key] = value
    return env


def build_exec_command(python_executable: str, forwarded_args: list[str]) -> list[str]:
    return [python_executable, str(WRAPPER_PATH), *forwarded_args]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch Codex via the Wizard wrapper")
    parser.add_argument("--env-json", required=True, help="Path to baseline/candidate/rollback wrapper env JSON")
    parser.add_argument("--python", default="python", help="Python interpreter used for the wrapper")
    parser.add_argument("args", nargs=argparse.REMAINDER, help="Arguments forwarded to the Codex wrapper")
    parsed = parser.parse_args(argv)

    forwarded_args = list(parsed.args)
    if forwarded_args and forwarded_args[0] == "--":
        forwarded_args = forwarded_args[1:]

    env = os.environ.copy()
    env.update(load_wrapper_env(Path(parsed.env_json)))
    command = build_exec_command(parsed.python, forwarded_args)
    if os.name == "nt":
        completed = subprocess.run(command, env=env, check=False)
        return int(completed.returncode)
    os.execvpe(command[0], command, env)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
