from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any


DEFAULT_PROTOCOL = 1


def session_root() -> Path:
    explicit = os.environ.get("WIZARD_PWSH_SESSION_ROOT")
    if explicit:
        return Path(explicit).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "WizardPowerShell" / "sessions"
    return Path.home() / "AppData" / "Local" / "WizardPowerShell" / "sessions"


def discover_sessions(root: Path | None = None) -> list[dict[str, Any]]:
    root = root or session_root()
    if not root.exists():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(payload, dict) or payload.get("provider") != "powershell":
            continue
        row = dict(payload)
        row["session_path"] = str(path)
        row["updated_at"] = row.get("updatedAt") or row.get("updated_at") or ""
        rows.append(row)
    rows.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
    return rows


def request(pipe: str, command: str, *, timeout_ms: int = 3000, **payload: Any) -> dict[str, Any]:
    if os.name != "nt":
        return {"status": "error", "error": "unsupported_platform"}
    try:
        import win32file
        import win32pipe
    except Exception as exc:  # pragma: no cover - depends on Windows install
        return {"status": "error", "error": "missing_pywin32", "message": str(exc)}

    pipe_path = rf"\\.\pipe\{pipe}"
    message = {"id": str(uuid.uuid4()), "command": command, **payload}
    try:
        win32pipe.WaitNamedPipe(pipe_path, timeout_ms)
        handle = win32file.CreateFile(
            pipe_path,
            win32file.GENERIC_READ | win32file.GENERIC_WRITE,
            0,
            None,
            win32file.OPEN_EXISTING,
            0,
            None,
        )
    except Exception as exc:
        return {"status": "error", "error": "connect_failed", "message": str(exc), "pipe": pipe}

    try:
        win32file.WriteFile(handle, (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        deadline = time.monotonic() + max(timeout_ms, 1) / 1000.0
        chunks: list[bytes] = []
        while time.monotonic() < deadline:
            _code, data = win32file.ReadFile(handle, 65536)
            chunks.append(data)
            if b"\n" in data:
                break
        raw = b"".join(chunks).split(b"\n", 1)[0].decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"status": "error", "error": "non_object_response"}
    except Exception as exc:
        return {"status": "error", "error": "request_failed", "message": str(exc), "pipe": pipe}
    finally:
        try:
            handle.Close()
        except Exception:
            pass


def status(pipe: str, *, timeout_ms: int = 3000) -> dict[str, Any]:
    return request(pipe, "status", timeout_ms=timeout_ms)


def read(pipe: str, *, max_lines: int = 120, timeout_ms: int = 3000) -> dict[str, Any]:
    return request(pipe, "read", timeout_ms=timeout_ms, maxLines=max_lines)


def write(pipe: str, text: str, *, submit: bool = True, timeout_ms: int = 3000) -> dict[str, Any]:
    return request(pipe, "write", timeout_ms=timeout_ms, text=text, submit=submit)
