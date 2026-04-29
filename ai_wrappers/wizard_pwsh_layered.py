"""Shared wizard PowerShell layering helpers.

Lifted from `ai_wrappers/idle_watch_loop.py` 2026-04-28 so other call sites
(instance tools, MCP server, MagicHat) can reuse the discover/observe/inject
pattern without depending on the loop module. The loop module re-exports
these names for backward compatibility.

Each helper returns ``None`` (or 0) when the wizard pwsh client is not
available (non-Windows host, no pywin32, missing pipe), so callers can layer
``client.write()`` / ``client.read()`` as a primary path with their existing
DAB code as the fallback.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any, Callable, Optional

from ai_wrappers.terminal_semantics import current_prompt_region


def _import_wizard_pwsh_client():
    """Lazy import so non-Windows test hosts don't choke on pywin32."""
    try:
        from ai_wrappers.wizard_pwsh_client import (  # type: ignore
            WizardPwshClient,
            WizardPwshError,
        )
    except Exception:
        return None, None
    return WizardPwshClient, WizardPwshError


def _list_wizard_pwsh_sessions() -> list[dict]:
    """Return live wizard pwsh sessions as plain dicts."""
    try:
        from ai_wrappers.wizard_pwsh_client import list_sessions
    except Exception:
        return []
    out: list[dict] = []
    try:
        for info in list_sessions():
            out.append({
                "pid": int(getattr(info, "pid", 0) or 0),
                "pipe_name": str(getattr(info, "pipe_name", "") or ""),
                "cwd": str(getattr(info, "cwd", "") or ""),
                "executable": str(getattr(info, "executable", "") or ""),
                "started_at": str(getattr(info, "started_at", "") or ""),
                "is_alive": bool(getattr(info, "is_alive", False)),
            })
    except Exception:
        return out
    return out


def _parse_iso_timestamp_to_epoch(iso_text: str) -> Optional[float]:
    text = (iso_text or "").strip()
    if not text:
        return None
    if "." in text:
        head, _, tail = text.partition(".")
        for marker in ("+", "-", "Z"):
            idx = tail.find(marker)
            if idx >= 0 and idx > 0:
                frac, tz = tail[:idx], tail[idx:]
                tail = frac[:6] + tz
                break
        text = f"{head}.{tail}"
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
    return parsed.timestamp()


def discover_target_pwsh_pid(
    *,
    session_id: str = "",
    cwd: str = "",
    started_after: Optional[float] = None,
    sessions_provider: Callable[[], list[dict]] = _list_wizard_pwsh_sessions,
    sidecar_loader: Optional[Callable[[str], Optional[dict]]] = None,
) -> int:
    """Find the wizard pwsh PID hosting a given target.

    Strategy: prefer a sidecar-recorded ``loop_target_pwsh_pid``; otherwise
    pick the newest live wizard pwsh whose `cwd` matches the target cwd.
    The optional ``sidecar_loader`` lets callers supply a managed-terminal
    lookup function without importing it; the default tries the loop's
    managed_terminal module.
    """
    sessions: Optional[list[dict]] = None

    def live_sessions() -> list[dict]:
        nonlocal sessions
        if sessions is None:
            try:
                sessions = list(sessions_provider())
            except Exception:
                sessions = []
        return sessions

    def live_pid(pid: int) -> bool:
        if pid <= 0:
            return False
        rows = live_sessions()
        if rows:
            return any(
                int(info.get("pid") or 0) == pid and bool(info.get("is_alive"))
                for info in rows
            )
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    if session_id:
        sidecar: Optional[dict] = None
        if sidecar_loader is not None:
            try:
                sidecar = sidecar_loader(session_id)
            except Exception:
                sidecar = None
        else:
            try:
                from ai_wrappers import managed_terminal
                sidecar = managed_terminal.load_session(session_id)
            except Exception:
                sidecar = None
        if sidecar:
            recorded = int(sidecar.get("loop_target_pwsh_pid") or 0)
            recorded_pipe = str(sidecar.get("loop_target_pwsh_pipe") or "").strip()
            if started_after is None:
                try:
                    started_after = float(sidecar.get("created_at") or 0.0) or None
                except (TypeError, ValueError):
                    started_after = None
            if recorded_pipe:
                for info in live_sessions():
                    if not info.get("is_alive"):
                        continue
                    if str(info.get("pipe_name") or "") == recorded_pipe:
                        pid = int(info.get("pid") or 0)
                        if pid:
                            return pid
                return 0
            if recorded and live_pid(recorded):
                return recorded
            if not cwd:
                cwd = str(sidecar.get("cwd") or "")
    if not cwd:
        return 0
    target_cwd = os.path.normcase(os.path.abspath(cwd))
    candidates: list[dict] = []
    for info in live_sessions():
        if not info.get("is_alive"):
            continue
        if started_after is not None:
            started_epoch = _parse_iso_timestamp_to_epoch(str(info.get("started_at") or ""))
            if started_epoch is not None and started_epoch + 0.001 < float(started_after):
                continue
        info_cwd = info.get("cwd") or ""
        if not info_cwd:
            continue
        if os.path.normcase(os.path.abspath(info_cwd)) != target_cwd:
            continue
        candidates.append(info)
    if not candidates:
        return 0
    candidates.sort(key=lambda d: str(d.get("started_at") or ""), reverse=True)
    return int(candidates[0].get("pid") or 0)


def build_wizard_pwsh_observer(
    pwsh_pid: int,
    *,
    max_lines: int = 200,
    client_factory: Optional[Callable[[int], object]] = None,
) -> Optional[Callable[[], str]]:
    """Return an observer that reads the wizard pwsh's console buffer.

    Returns None when the wizard pwsh client cannot be loaded; caller
    falls back to its existing OCR-based observer.
    """
    if pwsh_pid <= 0:
        return None
    if client_factory is None:
        client_cls, _err = _import_wizard_pwsh_client()
        if client_cls is None:
            return None
        client_factory = lambda pid: client_cls(pid=pid)  # type: ignore[misc]
    try:
        client = client_factory(pwsh_pid)
    except Exception:
        return None

    def _text_from_response(resp: object) -> str:
        if not isinstance(resp, dict):
            return ""
        text = resp.get("text")
        if isinstance(text, str) and text:
            return text
        lines = resp.get("lines")
        if isinstance(lines, list):
            rendered: list[str] = []
            for line in lines:
                if isinstance(line, dict):
                    rendered.append(str(line.get("text") or ""))
                else:
                    rendered.append(str(line))
            return "\n".join(rendered)
        return ""

    def observe() -> str:
        if hasattr(client, "read_structured"):
            try:
                structured = client.read_structured(max_lines=max_lines)
            except Exception:
                structured = None
            text = _text_from_response(structured)
            if text:
                return text
        try:
            resp = client.read(max_lines=max_lines)
        except Exception:
            return ""
        return _text_from_response(resp)

    return observe


def build_wizard_pwsh_injector(
    pwsh_pid: int,
    *,
    client_factory: Optional[Callable[[int], object]] = None,
    post_submit_sleep: Callable[[float], None] = time.sleep,
) -> Optional[Callable[[str], bool]]:
    """Return a callable that writes to a wizard pwsh's console buffer.

    The returned function takes a string and returns True on successful
    delivery, False on failure. Returns None when the wizard pwsh client
    cannot be loaded.
    """
    if pwsh_pid <= 0:
        return None
    if client_factory is None:
        client_cls, _err = _import_wizard_pwsh_client()
        if client_cls is None:
            return None
        client_factory = lambda pid: client_cls(pid=pid)  # type: ignore[misc]
    try:
        client = client_factory(pwsh_pid)
    except Exception:
        return None

    def _read_text() -> str:
        try:
            read_structured = getattr(client, "read_structured", None)
            if callable(read_structured):
                resp = read_structured(max_lines=120)
                if isinstance(resp, dict) and resp.get("status") == "error":
                    resp = client.read(max_lines=120)
            else:
                resp = client.read(max_lines=120)
        except Exception:
            return ""
        if not isinstance(resp, dict):
            return ""
        text = resp.get("text")
        if isinstance(text, str):
            return text
        lines = resp.get("lines")
        if isinstance(lines, list):
            rendered: list[str] = []
            for line in lines:
                if isinstance(line, dict):
                    rendered.append(str(line.get("text") or ""))
                else:
                    rendered.append(str(line))
            return "\n".join(rendered)
        return ""

    def _pending_prompt_still_contains(payload: str) -> bool:
        value = payload.strip()
        if not value:
            return False
        snapshot = _read_text()
        if not snapshot:
            return False
        return _snapshot_prompt_contains(snapshot, payload)

    def _snapshot_prompt_contains(snapshot: str, payload: str) -> bool:
        value = payload.strip()
        if not value:
            return False
        return value in current_prompt_region(snapshot)

    def _prompt_visible(snapshot: str) -> bool:
        region = current_prompt_region(snapshot)
        if re.search(r"(?:^|\n)\s*[•◦]\s+Working\b|esc to interrupt|Running\b", region, re.IGNORECASE):
            return False
        return bool(re.search(r"(?:^|\n)\s*[›>](?:\s+\S|\s*$)", region))

    def _write_ok(resp: object) -> bool:
        return isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")

    def _submit_prompt() -> bool:
        try:
            resp = client.write("", submit=True)
        except Exception:
            return False
        if _write_ok(resp):
            return True
        try:
            return _write_ok(client.write("\r", submit=False))
        except Exception:
            return False

    def _verify_submitted_or_submit_queued(payload: str) -> bool:
        for _ in range(8):
            snapshot = _read_text()
            if not snapshot:
                post_submit_sleep(0.15)
                continue
            if _snapshot_prompt_contains(snapshot, payload):
                if not _submit_prompt():
                    return False
                for _ in range(8):
                    post_submit_sleep(0.15)
                    if not _pending_prompt_still_contains(payload):
                        return True
                return False
            if not _prompt_visible(snapshot):
                return True
            post_submit_sleep(0.15)
        return False

    def deliver(text: str) -> bool:
        if not text:
            return True
        try:
            payload = text.rstrip("\r\n")
            resp = client.write(payload, submit=True)
            ok = isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")
            if ok:
                post_submit_sleep(0.15)
                ok = _verify_submitted_or_submit_queued(payload)
            return bool(ok)
        except Exception:
            return False

    return deliver


def discover_pwsh_pid_for_instance(instance: dict) -> int:
    """Best-effort wizard pwsh PID lookup for an instance record.

    Tries explicit fields first (``loop_target_pwsh_pid`` already set),
    then the instance's working directory under several common key
    spellings (``cwd``, ``working_dir``, ``repo_path``, ``project_path``).
    Returns 0 when no match is found; caller falls back to DAB.
    """
    if not isinstance(instance, dict):
        return 0
    explicit = int(instance.get("loop_target_pwsh_pid") or 0)
    if explicit:
        return explicit
    for key in ("cwd", "working_dir", "repo_path", "project_path", "project_dir"):
        candidate = str(instance.get(key) or "").strip()
        if candidate:
            pid = discover_target_pwsh_pid(cwd=candidate)
            if pid:
                return pid
    return 0


__all__ = [
    "discover_target_pwsh_pid",
    "discover_pwsh_pid_for_instance",
    "build_wizard_pwsh_observer",
    "build_wizard_pwsh_injector",
]
