#!/usr/bin/env python3
"""Gemini CLI wrapper for loop functionality."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ai_wrappers import managed_terminal
from ai_wrappers.idle_watch_loop import (
    run_wrapper_loop as _run_wrapper_loop,
    split_loop_modifier_args,
)
from ai_wrappers.self_loop_attach import (
    is_loop_self_hosted as _is_loop_self_hosted,
)

GEMINI_LAUNCH_COMMAND = "gemini"


def _ensure_gemini_loop_defaults(loop_args: list[str]) -> list[str]:
    """Inject Gemini-flavoured loop defaults when the user did not override them."""
    out = list(loop_args)
    if "--provider" not in out:
        out.extend(["--provider", "gemini"])
    if "--with-bootstrap" in out:
        out.remove("--with-bootstrap")
        return out
    if "--no-bootstrap" not in out:
        out.append("--no-bootstrap")
    return out


def resolve_real_gemini_executable() -> Path:
    override = os.environ.get("WIZARD_GEMINI_REAL_EXE")
    if override:
        return Path(override).expanduser()

    shim_path = os.path.normcase(os.path.realpath(Path.home() / "bin" / "gemini.cmd"))

    for name in ("gemini.exe", "gemini", "gemini.cmd"):
        candidate = shutil.which(name)
        if not candidate:
            continue
        normalized = os.path.normcase(os.path.realpath(candidate))
        if normalized == os.path.normcase(os.path.realpath(__file__)):
            continue
        if normalized == shim_path:
            continue
        return Path(candidate)

    default = Path.home() / "AppData" / "Roaming" / "npm" / "gemini.cmd"
    if default.exists():
        return default
    raise FileNotFoundError("Could not resolve the real gemini executable.")


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    loop_present, loop_args, child_args = split_loop_modifier_args(raw_args)
    if loop_present:
        env_self_hosted = os.environ.get("WIZARD_LOOP_SELF_HOSTED", "").strip() in {"1", "true", "yes", "on"}
        current_session_id = (
            os.environ.get("GEMINI_SESSION_ID")
            or os.environ.get("SESSION_ID")
            or os.environ.get("WIZARD_MANAGED_TERMINAL_SESSION_ID")
            or ""
        )
        marker_self_hosted = bool(current_session_id) and _is_loop_self_hosted(current_session_id)
        if env_self_hosted or marker_self_hosted:
            reason = (
                "WIZARD_LOOP_SELF_HOSTED=1" if env_self_hosted
                else f"marker file for session {current_session_id!r}"
            )
            print(
                f"[gemini_cli_wrapper] refusing 'loop' modifier: {reason}. "
                "Recursive loop attachment would create infinite relaunch. "
                "Run 'python -m ai_wrappers.self_loop_attach --list' to inspect "
                "active self-hosted markers.",
                file=sys.stderr,
            )
            return 2
        loop_args = _ensure_gemini_loop_defaults(loop_args)
        return _run_wrapper_loop(
            loop_args,
            child_args=child_args,
            command_name=GEMINI_LAUNCH_COMMAND,
        )

    real_exe = resolve_real_gemini_executable()
    env = os.environ.copy()
    proc = subprocess.run([str(real_exe), *raw_args], env=env)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
