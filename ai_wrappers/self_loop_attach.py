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

from ai_wrappers import managed_terminal as _managed_terminal
from ai_wrappers.idle_watch_loop import (
    DEFAULT_RATE_LIMIT_RETRY_MARGIN,
    DEFAULT_RATE_LIMIT_FALLBACK_PERIOD,
    IdleWatchLoop,
    classify_terminal_state,
    describe_loop_target,
    default_menu_detector,
    emit_loop_status,
    maybe_send_initial_nudge,
    resolve_period,
    run_cli as _run_loop_cli,
)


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
    target_pid: int | None = None,
    target_provider: str = "claude",
    extra_loop_args: Iterable[str] | None = None,
    blind_console: bool = False,
) -> int:
    """Attach a loop to an existing AI CLI session and run it in this process.

    The marker is written before the loop starts and removed when the loop
    exits (try/finally + SIGINT handler). The loop runs in the foreground
    of *this* process so cancelling the wrapper cancels the loop.

    When ``target_pid`` is supplied, a managed-terminal record is created
    so the loop's injector finds ``process_pid`` and uses the
    AttachConsole + WriteConsoleInput path (delivery_mode = ``console_success``).
    Without ``target_pid`` the injector falls back to PostMessage which
    Windows Terminal silently drops — so for any WT-hosted target,
    ``--target-pid`` is required for actual text delivery.
    """
    if target_hwnd is None and not target_window_regex:
        raise ValueError("either target_hwnd or target_window_regex must be supplied")

    # If target_pid given, create a managed-terminal record so build_dab_injector
    # finds console_pid via managed_terminal.load_session(loop_session_id).
    loop_session_id: str = session_id
    managed_session_id: str | None = None
    if target_pid is not None and int(target_pid) > 0:
        record = _managed_terminal.create_session(
            provider=str(target_provider or "claude"),
            command_name=str(target_provider or "claude"),
            child_args=[],
            cwd=os.getcwd(),
            window_title=f"self-loop-attach-{session_id}",
            transport="self-loop-attach",
            capabilities=["read_text", "write_input"],
            semantic_adapter=str(target_provider or "claude"),
        )
        managed_session_id = str(record.get("session_id"))
        _managed_terminal.update_session(
            managed_session_id,
            hwnd=int(target_hwnd or 0) or None,
            process_pid=int(target_pid),
            state="self_loop_attached",
        )
        loop_session_id = managed_session_id  # the loop CLI uses this id to find the record

    write_marker(session_id, target_hwnd=int(target_hwnd or 0))
    cleanup_done = {"done": False}

    def _cleanup() -> None:
        if cleanup_done["done"]:
            return
        cleanup_done["done"] = True
        if managed_session_id:
            _managed_terminal.update_session(managed_session_id, state="self_loop_detached")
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

    if blind_console:
        if target_pid is None or int(target_pid) <= 0:
            raise ValueError("blind_console attach requires target_pid")
        from ai_wrappers._dab_bridge import (
            build_dab_injector,
            build_dab_press_keys,
            terminal_read_text,
        )

        ready_text = "Claude ready\nType your message" if str(target_provider).casefold() == "claude" else "Codex ready\nType your message"

        def observer() -> str:
            result = terminal_read_text(session_id=loop_session_id)
            if result.get("status") == "ok":
                text = str(result.get("text") or "").strip()
                if text:
                    return text
            return ready_text

        injector = build_dab_injector(
            int(target_hwnd or 0),
            observer=observer,
            session_id=loop_session_id,
        )
        press_keys = build_dab_press_keys(
            int(target_hwnd or 0),
            observer=observer,
            session_id=loop_session_id,
        )
        extra = list(extra_loop_args or [])
        period = 300.0
        max_ticks = None
        max_seconds = None
        text = "go on"
        plan_mode_enter_keys = ""
        plan_mode_exit_keys = "shift+{TAB}"
        prompt_clear_keys = ""
        rate_limit_retry_margin = DEFAULT_RATE_LIMIT_RETRY_MARGIN
        rate_limit_fallback_period = DEFAULT_RATE_LIMIT_FALLBACK_PERIOD
        for index, item in enumerate(extra):
            if item == "--period" and index + 1 < len(extra):
                period = float(extra[index + 1])
            elif item == "--max-ticks" and index + 1 < len(extra):
                max_ticks = int(extra[index + 1])
            elif item == "--max-seconds" and index + 1 < len(extra):
                max_seconds = float(extra[index + 1])
            elif item == "--text" and index + 1 < len(extra):
                text = str(extra[index + 1])
            elif item == "--plan-mode-enter-keys" and index + 1 < len(extra):
                plan_mode_enter_keys = str(extra[index + 1])
            elif item == "--plan-mode-exit-keys" and index + 1 < len(extra):
                plan_mode_exit_keys = str(extra[index + 1])
            elif item == "--prompt-clear-keys" and index + 1 < len(extra):
                prompt_clear_keys = str(extra[index + 1])
            elif item == "--rate-limit-retry-margin" and index + 1 < len(extra):
                rate_limit_retry_margin = float(extra[index + 1])
            elif item == "--rate-limit-fallback-period" and index + 1 < len(extra):
                rate_limit_fallback_period = float(extra[index + 1])
        period = resolve_period(period, provider=target_provider)
        emit_loop_status(
            "Managing attached "
            + describe_loop_target(
                provider=target_provider,
                session_id=loop_session_id,
                hwnd=target_hwnd,
                period=period,
            )
        )
        maybe_send_initial_nudge(
            observer,
            injector,
            press_keys=press_keys,
            nudge=text,
            plan_mode_prefix="",
            plan_mode_enter_keys=plan_mode_enter_keys,
            provider=target_provider,
            menu_detector=default_menu_detector,
            sleep_fn=time.sleep,
            status_fn=emit_loop_status,
        )
        loop = IdleWatchLoop(
            observer=observer,
            injector=injector,
            press_keys=press_keys,
            nudge=text,
            period=period,
            menu_detector=default_menu_detector,
            plan_mode_prefix="",
            plan_mode_enter_keys=plan_mode_enter_keys,
            prompt_clear_keys=prompt_clear_keys,
            plan_mode_exit_keys=plan_mode_exit_keys,
            rate_limit_retry_margin=rate_limit_retry_margin,
            rate_limit_fallback_period=rate_limit_fallback_period,
            provider=target_provider,
            sleep_fn=time.sleep,
            status_fn=emit_loop_status,
        )
        try:
            return_code = 0
            loop.run(max_ticks=max_ticks, max_seconds=max_seconds)
            return return_code
        finally:
            _cleanup()

    loop_argv: list[str] = ["--mode", "dab", "--initial-nudge"]
    if target_hwnd is not None:
        loop_argv.extend(["--hwnd", str(int(target_hwnd))])
    if target_window_regex:
        loop_argv.extend(["--window", str(target_window_regex)])
    loop_argv.extend(["--session-id", loop_session_id])
    # Tell the loop's classifier which provider to expect — without this it
    # defaults to codex-shaped patterns and skips nudging on Claude prompts.
    if target_provider and "--provider" not in (extra_loop_args or []):
        loop_argv.extend(["--provider", str(target_provider)])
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
    p.add_argument("--session-id", default=None,
                   help="Stable identifier for the target session "
                        "(use the agent's session id when known, otherwise "
                        "any unique string — it scopes the marker file). "
                        "Required for attach; ignored by --list and --release.")
    p.add_argument("--hwnd", type=int, default=None,
                   help="Target window handle. Either --hwnd or --window required.")
    p.add_argument("--window", type=str, default=None,
                   help="Target window title regex (used if --hwnd is not given).")
    p.add_argument("--target-pid", type=int, default=None,
                   help="PID of the target shell process (e.g. the pwsh.exe "
                        "hosting the Codex/Claude session). When supplied, a "
                        "managed-terminal record is created so the loop "
                        "uses the AttachConsole+WriteConsoleInput delivery "
                        "path (delivery_mode=console_success). Without it, "
                        "the loop falls back to PostMessage which Windows "
                        "Terminal silently drops. STRONGLY RECOMMENDED for "
                        "any WT-hosted target.")
    p.add_argument("--target-provider", type=str, default="claude",
                   help="Provider tag for the managed-terminal record "
                        "('claude'|'codex'|other). Default: claude.")
    p.add_argument("--blind-console", action="store_true",
                   help="Do not read the target window. Use only target-pid "
                        "console input and a synthetic ready observer. This is "
                        "the safe mode for inactive Windows Terminal tabs.")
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
        active = list_active_self_hosted_sessions()
        if not active:
            print("(no active self-hosted markers)")
            return 0
        for entry in active:
            print(json.dumps(entry, ensure_ascii=False))
        return 0
    if args.release:
        removed = remove_marker(args.release)
        print(f"{'removed' if removed else 'not found'}: {args.release}")
        return 0 if removed else 1
    if not args.session_id:
        parser.error("--session-id is required for attach")
    if args.hwnd is None and not args.window:
        parser.error("either --hwnd or --window is required")
    extras = list(args.loop_extras or [])
    if extras and extras[0] == "--":
        extras = extras[1:]
    return attach(
        session_id=args.session_id,
        target_hwnd=args.hwnd,
        target_window_regex=args.window,
        target_pid=args.target_pid,
        target_provider=args.target_provider,
        extra_loop_args=extras,
        blind_console=args.blind_console,
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
