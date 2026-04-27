from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional


def _wizard_home() -> Path:
    explicit = os.environ.get("WIZARD_MANAGED_TERMINAL_HOME")
    if explicit:
        return Path(explicit).expanduser()
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        return Path(codex_home).expanduser()
    claude_home = os.environ.get("CLAUDE_HOME")
    if claude_home:
        return Path(claude_home).expanduser()
    return (Path.home() / ".codex").expanduser()


def _session_root() -> Path:
    root = _wizard_home() / "wizard_sidecars" / "managed_terminals"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in value)[:120]


def new_session_id(provider: str) -> str:
    stamp = int(time.time() * 1000)
    return f"{_sanitize(provider or 'terminal')}-{os.getpid()}-{stamp}"


def session_path(session_id: str) -> Path:
    return _session_root() / f"{_sanitize(session_id)}.json"


def save_session(payload: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    now = time.time()
    normalized["updated_at"] = now
    if not normalized.get("created_at"):
        normalized["created_at"] = now
    path = session_path(str(normalized["session_id"]))
    path.write_text(json.dumps(normalized, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return normalized


def load_session(session_id: str) -> Optional[dict[str, Any]]:
    path = session_path(session_id)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if isinstance(payload, dict):
        payload["_path"] = str(path)
        return payload
    return None


def update_session(session_id: str, **updates: Any) -> Optional[dict[str, Any]]:
    current = load_session(session_id)
    if current is None:
        return None
    current.update(updates)
    current.pop("_path", None)
    return save_session(current)


def create_session(
    *,
    provider: str,
    command_name: str,
    child_args: list[str],
    cwd: str,
    window_title: str,
    transport: str,
    capabilities: list[str],
    semantic_adapter: str = "",
) -> dict[str, Any]:
    payload = {
        "session_id": new_session_id(provider),
        "provider": provider,
        "command_name": command_name,
        "child_args": list(child_args),
        "cwd": cwd,
        "window_title": window_title,
        "transport": transport,
        "capabilities": list(capabilities),
        "managed": True,
        "hwnd": None,
        "process_pid": None,
        "state": "launched",
        "semantic_adapter": semantic_adapter or provider,
        "last_delivery_mode": "",
        "last_text_source": "",
        "last_text_hash": "",
        "last_text_changed_at": None,
        "last_text_preview": "",
        "last_no_focus_failure": "",
        "last_checkpoint_label": "",
        "last_checkpoint_path": "",
        "last_text_snapshot_path": "",
        "last_screenshot_path": "",
    }
    return save_session(payload)


def list_sessions(provider: str = "") -> list[dict[str, Any]]:
    wanted = (provider or "").strip().lower()
    rows: list[dict[str, Any]] = []
    for path in sorted(_session_root().glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        if wanted and str(payload.get("provider") or "").lower() != wanted:
            continue
        payload["_path"] = str(path)
        rows.append(payload)
    rows.sort(key=lambda item: float(item.get("updated_at") or 0.0), reverse=True)
    return rows


def resolve_session(
    *,
    session_id: str = "",
    hwnd: int | None = None,
    title_regex: str = "",
    provider: str = "",
) -> Optional[dict[str, Any]]:
    if session_id:
        return load_session(session_id)
    compiled = re.compile(title_regex, re.IGNORECASE) if title_regex else None
    for payload in list_sessions(provider):
        payload_hwnd = payload.get("hwnd")
        if hwnd is not None and payload_hwnd is not None and int(payload_hwnd) == int(hwnd):
            return payload
        title = str(payload.get("window_title") or "")
        if compiled and compiled.search(title):
            return payload
    return None
