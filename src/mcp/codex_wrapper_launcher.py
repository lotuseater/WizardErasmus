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
AGENT_BRIDGE_PATH = REPO_ROOT / "src" / "mcp" / "codex_agent_bridge.py"


def _path_env_key(env: dict[str, str]) -> str:
    for key in env:
        if key.upper() == "PATH":
            return key
    return "PATH"


def _normalized_path_entry(entry: str) -> str:
    return entry.strip().rstrip("\\/").casefold()


def prefer_short_pwsh_on_windows(env: dict[str, str]) -> None:
    if os.name != "nt":
        return

    userprofile = env.get("USERPROFILE")
    if not userprofile:
        return

    user_bin = Path(userprofile) / "bin"
    # Only prefer the user-bin pwsh when it is a directly-spawnable .exe.
    # A bare .cmd shim here is FATAL: Codex's process spawner (Rust
    # std::process::Command, CVE-2024-24576 mitigation) refuses to launch a
    # .cmd/.bat as the shell *program* -> Io(InvalidInput, "batch file
    # arguments are invalid"). Because this function prepends ~/bin to PATH,
    # Codex's shell detection (`which pwsh`) would then resolve `pwsh` to
    # ~/bin/pwsh.cmd, breaking EVERY shell command and all session/worker
    # spawning. If only a .cmd exists (no real pwsh.exe), leave PATH untouched
    # so the genuine pwsh.exe (e.g. C:\Program Files\PowerShell\7\pwsh.exe) is
    # detected and spawnable. A real ~/bin/pwsh.exe, if present, wins the
    # PATHEXT race over the .cmd, so prepending stays safe in that case.
    if not (user_bin / "pwsh.exe").exists():
        return

    key = _path_env_key(env)
    entries = [entry for entry in env.get(key, "").split(os.pathsep) if entry]
    user_bin_norm = _normalized_path_entry(str(user_bin))
    remaining = [
        entry
        for entry in entries
        if _normalized_path_entry(entry) != user_bin_norm
    ]

    # Codex records the resolved shell path in session logs. Keep the local pwsh
    # shim ahead of long PowerShell build/publish directories inherited from
    # stale terminals so new sessions stay readable.
    env[key] = os.pathsep.join([str(user_bin), *remaining])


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


def build_exec_command(python_executable: str, forwarded_args: list[str], *, agent_bridge: bool = False) -> list[str]:
    target = AGENT_BRIDGE_PATH if agent_bridge else WRAPPER_PATH
    return [python_executable, str(target), *forwarded_args]


def _is_loop_invocation(forwarded_args: list[str]) -> bool:
    return "loop" in [str(arg).casefold() for arg in forwarded_args]


def sanitize_loop_controller_env(env: dict[str, str], forwarded_args: list[str]) -> dict[str, str]:
    """Drop managed-target identity when launching a wrapper-level loop.

    A loop controller can be started from inside an existing managed terminal.
    In that case the inherited WIZARD_MANAGED_TERMINAL_* and control-pipe
    values describe the old target, not the new controller. Keeping them makes
    the fresh loop log/wake through a stale pipe and hides controller output.
    """
    if not _is_loop_invocation(forwarded_args):
        return env
    if not env.get("WIZARD_MANAGED_TERMINAL_SESSION_ID"):
        return env
    cleaned = dict(env)
    for key in (
        "WIZARD_MANAGED_TERMINAL_SESSION_ID",
        "WIZARD_MANAGED_TERMINAL_PROVIDER",
        "WIZARD_PWSH_CONTROL_PIPE",
    ):
        cleaned.pop(key, None)
    return cleaned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch Codex via the Wizard wrapper")
    parser.add_argument("--env-json", required=True, help="Path to baseline/candidate/rollback wrapper env JSON")
    parser.add_argument("--python", default="python", help="Python interpreter used for the wrapper")
    parser.add_argument("--agent-bridge", action="store_true", help="Launch the Team App-compatible Codex agent bridge instead of the plain wrapper")
    parser.add_argument("args", nargs=argparse.REMAINDER, help="Arguments forwarded to the Codex wrapper")
    parsed = parser.parse_args(argv)

    forwarded_args = list(parsed.args)
    if forwarded_args and forwarded_args[0] == "--":
        forwarded_args = forwarded_args[1:]

    env = os.environ.copy()
    env.update(load_wrapper_env(Path(parsed.env_json)))
    env = sanitize_loop_controller_env(env, forwarded_args)
    prefer_short_pwsh_on_windows(env)
    command = build_exec_command(parsed.python, forwarded_args, agent_bridge=parsed.agent_bridge)
    if os.name == "nt":
        completed = subprocess.run(command, env=env, check=False)
        return int(completed.returncode)
    os.execvpe(command[0], command, env)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
