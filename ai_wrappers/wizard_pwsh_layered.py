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
from typing import Any, Callable, Optional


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
            if recorded:
                return recorded
            if not cwd:
                cwd = str(sidecar.get("cwd") or "")
    if not cwd:
        return 0
    target_cwd = os.path.normcase(os.path.abspath(cwd))
    candidates: list[dict] = []
    for info in sessions_provider():
        if not info.get("is_alive"):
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

    def observe() -> str:
        try:
            resp = client.read(max_lines=max_lines)
        except Exception:
            return ""
        if not isinstance(resp, dict):
            return ""
        text = resp.get("text")
        if isinstance(text, str) and text:
            return text
        lines = resp.get("lines")
        if isinstance(lines, list):
            return "\n".join(str(line) for line in lines)
        return ""

    return observe


def build_wizard_pwsh_injector(
    pwsh_pid: int,
    *,
    client_factory: Optional[Callable[[int], object]] = None,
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

    def deliver(text: str) -> bool:
        if not text:
            return True
        try:
            payload = text if text.endswith("\n") else text + "\n"
            resp = client.write(payload, submit=True)
            ok = isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")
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
