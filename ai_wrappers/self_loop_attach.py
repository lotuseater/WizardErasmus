"""Attach an idle-watch loop to a *currently running* AI CLI session.

Use case: an interactive Claude or Codex session is already running in a
Windows Terminal tab. The user wants to have the loop nudge that tab with
"go on" / auto-answer menus while they step away. Unlike `claude loop`
or `codex loop`, this entry point does NOT spawn a new session — it
attaches to an existing hwnd / window-regex.

Anti-infinite-relaunch guard:

The env-var approach used by ``claude_cli_wrapper_copy``
(``WIZARD_LOOP_SELF_HOSTED=1``) does not work for a session that is
already running, because we cannot mutate the env of an existing
process. Instead this module uses a **marker file** under
``~/.wizard/loop_self_hosted/<session_id>.json`` which the wrapper
copies probe before honouring a ``loop`` modifier. The marker stores
the loop's PID; stale markers (PID no longer alive) are auto-evicted.

Background-only by default — the underlying ``idle_watch_loop`` defaults
to no focus stealing after the 2026-04-26 regression fix.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable

from ai_wrappers.idle_watch_loop import run_cli as _run_loop_cli


_MARKER_DIR_ENV = "WIZARD_LOOP_SELF_HOSTED_HOME"


def _marker_dir() -> Path:
    explicit = os.environ.get(_MARKER_DIR_ENV)
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / ".wizard" / "loop_self_hosted"


def _marker_path(session_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in session_id)
    return _marker_dir() / f"{safe}.json"


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5,
            )
        except (subprocess.SubprocessError, OSError):
            return False
        return str(pid) in result.stdout
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False
    except OSError:
        return False


def write_marker(session_id: str, *, target_hwnd: int, loop_pid: int | None = None) -> Path:
    """Write the self-hosted marker. Returns the marker path."""
    marker_dir = _marker_dir()
    marker_dir.mkdir(parents=True, exist_ok=True)
    path = _marker_path(session_id)
    payload = {
        "session_id": session_id,
        "target_hwnd": int(target_hwnd),
        "loop_pid": int(loop_pid if loop_pid is not None else os.getpid()),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z") or time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def remove_marker(session_id: str) -> bool:
    path = _marker_path(session_id)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def is_loop_self_hosted(session_id: str) -> bool:
    """True iff a fresh marker exists for this session_id.

    Stale markers (PID no longer alive) are silently removed and treated
    as absent — this is what protects against orphaned markers from
    crashed loops blocking future legitimate ``loop`` dispatches.
    """
    if not session_id:
        return False
    path = _marker_path(session_id)
    if not path.is_file():
        return False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        try:
            path.unlink()
        except OSError:
            pass
        return False
    pid = int(payload.get("loop_pid", 0) or 0)
    if not _pid_is_alive(pid):
        try:
            path.unlink()
        except OSError:
            pass
        return False
    return True


def list_active_self_hosted_sessions() -> list[dict]:
    """Return all currently-active self-hosted markers, evicting stale ones."""
    marker_dir = _marker_dir()
    if not marker_dir.is_dir():
        return []
    active: list[dict] = []
    for path in marker_dir.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            try:
                path.unlink()
            except OSError:
                pass
            continue
        pid = int(payload.get("loop_pid", 0) or 0)
        if _pid_is_alive(pid):
            payload["_marker_path"] = str(path)
            active.append(payload)
        else:
            try:
                path.unlink()
            except OSError:
                pass
    return active


def attach(
    *,
    session_id: str,
    target_hwnd: int | None = None,
    target_window_regex: str | None = None,
    extra_loop_args: Iterable[str] | None = None,
) -> int:
    """Attach a loop to an existing AI CLI session and run it in this process.

    The marker is written before the loop starts and removed when the loop
    exits (try/finally + SIGINT handler). The loop runs in the foreground
    of *this* process so cancelling the wrapper cancels the loop.
    """
    if target_hwnd is None and not target_window_regex:
        raise ValueError("either target_hwnd or target_window_regex must be supplied")
    write_marker(session_id, target_hwnd=int(target_hwnd or 0))
    cleanup_done = {"done": False}

    def _cleanup() -> None:
        if cleanup_done["done"]:
            return
        cleanup_done["done"] = True
        remove_marker(session_id)

    if hasattr(signal, "SIGINT"):
        prior = signal.getsignal(signal.SIGINT)

        def _handle_sigint(signum, frame):  # pragma: no cover — interactive only
            _cleanup()
            if callable(prior):
                prior(signum, frame)
            else:
                raise KeyboardInterrupt

        signal.signal(signal.SIGINT, _handle_sigint)

    loop_argv: list[str] = ["--mode", "dab", "--initial-nudge"]
    if target_hwnd is not None:
        loop_argv.extend(["--hwnd", str(int(target_hwnd))])
    if target_window_regex:
        loop_argv.extend(["--window", str(target_window_regex)])
    loop_argv.extend(["--session-id", session_id])
    if extra_loop_args:
        loop_argv.extend(list(extra_loop_args))
    try:
        return _run_loop_cli(loop_argv)
    finally:
        _cleanup()


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="self_loop_attach",
        description=(
            "Attach an idle-watch loop to an existing Claude/Codex session "
            "running in another Windows Terminal tab. Background-only by "
            "default. Writes a marker file so wrapper copies refuse to "
            "spawn a second loop on top of this one."
        ),
    )
    p.add_argument("--session-id", required=True,
                   help="Stable identifier for the target session "
                        "(use the agent's session id when known, otherwise "
                        "any unique string — it scopes the marker file).")
    p.add_argument("--hwnd", type=int, default=None,
                   help="Target window handle. Either --hwnd or --window required.")
    p.add_argument("--window", type=str, default=None,
                   help="Target window title regex (used if --hwnd is not given).")
    p.add_argument("--list", action="store_true",
                   help="List currently-active self-hosted markers and exit.")
    p.add_argument("--release", type=str, default=None, metavar="SESSION_ID",
                   help="Remove the marker for this session id and exit.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    parser.add_argument("loop_extras", nargs=argparse.REMAINDER,
                        help="Extra args forwarded to idle_watch_loop CLI.")
    args = parser.parse_args(argv)
    if args.list:
        for entry in list_active_self_hosted_sessions():
            print(json.dumps(entry, ensure_ascii=False))
        return 0
    if args.release:
        removed = remove_marker(args.release)
        print(f"{'removed' if removed else 'not found'}: {args.release}")
        return 0 if removed else 1
    if args.hwnd is None and not args.window:
        parser.error("either --hwnd or --window is required")
    extras = list(args.loop_extras or [])
    if extras and extras[0] == "--":
        extras = extras[1:]
    return attach(
        session_id=args.session_id,
        target_hwnd=args.hwnd,
        target_window_regex=args.window,
        extra_loop_args=extras,
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
