"""Stage-B dev copy of the Codex CLI wrapper.

This is the iteration target for the ``loop`` modifier. The copy accepts
both bare ``codex loop`` and mixed forms such as ``codex resume loop`` by
normalizing wrapper-level loop args, then either:

- running the direct idle-watch CLI for explicit attach/help flows, or
- launching a fresh PowerShell Codex session and auto-attaching the loop.

For any non-loop argv we delegate to the production wrapper at
``src/mcp/codex_cli_wrapper.py`` via subprocess, so the dev copy still lets
users run regular Codex sessions through it.

Usage::

    python -m ai_wrappers.codex_cli_wrapper_copy loop --mode dab --window "Codex"

Once this has been exercised against real Codex sessions with the 2/5/10/30 s
manual matrix, the plan-prompt auto-answer, and the generic-menu fallback,
the same ``loop`` dispatch lands in ``src/mcp/codex_cli_wrapper.py`` (Stage C).
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Callable, List, Optional

from ai_wrappers.idle_watch_loop import (
    run_wrapper_loop as _run_wrapper_loop,
    split_loop_modifier_args,
)
from ai_wrappers.self_loop_attach import (
    is_loop_self_hosted as _is_loop_self_hosted,
    list_active_self_hosted_sessions as _list_active_self_hosted_sessions,
)


_PRODUCTION_WRAPPER = os.path.normpath(
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "src",
        "mcp",
        "codex_cli_wrapper.py",
    )
)


def _delegate_to_original(argv: List[str]) -> int:
    """Forward non-``loop`` argv to the production wrapper via subprocess.

    We do not import the original module directly: it has heavy side-effects
    (argparse at import time, environment scanning) that we do not want to
    trigger just to dispatch ``loop``.
    """
    cmd = [sys.executable, _PRODUCTION_WRAPPER, *argv]
    completed = subprocess.run(cmd)
    return completed.returncode


def main(argv: Optional[List[str]] = None) -> int:
    raw = list(argv if argv is not None else sys.argv[1:])
    loop_present, loop_args, child_args = split_loop_modifier_args(raw)
    if loop_present:
        env_self_hosted = os.environ.get("WIZARD_LOOP_SELF_HOSTED", "").strip() in {"1", "true", "yes", "on"}
        current_session_id = (
            os.environ.get("CODEX_SESSION_ID")
            or os.environ.get("SESSION_ID")
            or os.environ.get("WIZARD_MANAGED_TERMINAL_SESSION_ID")
            or ""
        )
        marker_self_hosted = bool(current_session_id) and _is_loop_self_hosted(current_session_id)
        global_marker_active = not marker_self_hosted and bool(_list_active_self_hosted_sessions())
        if env_self_hosted or marker_self_hosted or global_marker_active:
            reason = (
                "WIZARD_LOOP_SELF_HOSTED=1" if env_self_hosted
                else (f"marker file for session {current_session_id!r}" if marker_self_hosted
                      else "global self-hosted marker is active")
            )
            print(
                f"[codex_cli_wrapper_copy] refusing 'loop' modifier: {reason}. "
                "Recursive loop attachment would create infinite relaunch. "
                "Run 'python -m ai_wrappers.self_loop_attach --list' to inspect "
                "active self-hosted markers.",
                file=sys.stderr,
            )
            return 2
        return _run_wrapper_loop(loop_args, child_args=child_args)
    return _delegate_to_original(raw)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
