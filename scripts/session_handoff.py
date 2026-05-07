#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
CODEX_READY_STATES = {"codex_ready", "plan_mode", "permissions_prompt", "trust_prompt"}
CLAUDE_READY_STATES = {"claude_ready", "approval_prompt", "trust_prompt"}

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _has_exited_terminal_ctrl_d_hint(text: str) -> bool:
    folded = text.casefold()
    return "process exited" in folded and "ctrl+d" in folded


def _click_selected_terminal_tab_close(hwnd: int) -> dict[str, Any]:
    try:
        from pywinauto import Desktop
    except Exception as exc:
        return {"status": "error", "msg": f"pywinauto unavailable: {exc}"}
    try:
        window = Desktop(backend="uia").window(handle=int(hwnd))
        tab_items = window.descendants(control_type="TabItem")
        selected_tab = None
        for tab in tab_items:
            selected = False
            try:
                selected = bool(tab.iface_selection_item.CurrentIsSelected)
            except Exception:
                try:
                    selected = bool(tab.is_selected())
                except Exception:
                    selected = False
            if selected:
                selected_tab = tab
                break
        if selected_tab is None and len(tab_items) == 1:
            selected_tab = tab_items[0]
        if selected_tab is None:
            return {"status": "error", "msg": "selected terminal tab was not found"}
        for child in selected_tab.children():
            name = child.window_text() or ""
            if re.search(r"(close tab|закрити вкладку)", name, re.IGNORECASE):
                child.click_input()
                return {
                    "status": "ok",
                    "method": "uia_selected_tab_close",
                    "tab": selected_tab.window_text() or "",
                    "button": name,
                }
        return {"status": "error", "msg": "selected terminal tab close button was not found"}
    except Exception as exc:
        return {"status": "error", "msg": str(exc)}


@dataclass
class SessionCandidate:
    provider: str
    score: int
    reason: list[str] = field(default_factory=list)
    session_id: str = ""
    managed_session_id: str = ""
    cwd: str = ""
    title: str = ""
    hwnd: int | None = None
    process_pid: int | None = None
    source: str = ""
    path: str = ""
    updated_at: str = ""
    command_name: str = ""
    state: str = ""
    semantic_state: str = ""
    text_preview: str = ""
    interactive: bool = True

    def identity(self) -> str:
        for value in (self.managed_session_id, self.session_id, self.path, f"hwnd:{self.hwnd}" if self.hwnd else ""):
            if value:
                return value
        return f"{self.provider}:{self.cwd}:{self.title}:{self.process_pid or ''}"


def _home() -> Path:
    return Path(os.environ.get("USERPROFILE") or str(Path.home())).expanduser()


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (_home() / ".codex")).expanduser()


def _claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_HOME") or (_home() / ".claude")).expanduser()


def _managed_root() -> Path:
    explicit = os.environ.get("WIZARD_MANAGED_TERMINAL_HOME")
    if explicit:
        return Path(explicit).expanduser() / "wizard_sidecars" / "managed_terminals"
    return _codex_home() / "wizard_sidecars" / "managed_terminals"


def _json_line(line: str) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except Exception:
        return None
    return value if isinstance(value, dict) else None


def _payload_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("input_text") or item.get("output_text") or ""))
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    return ""


def _shorten(text: str, limit: int = 500) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[-limit:]


def _float_or_zero(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _managed_sidecar_pid(managed_session_id: str) -> int | None:
    match = re.match(r"^[^-]+-(\d+)-", managed_session_id or "")
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _process_matches_managed(row: dict[str, Any] | None, managed_session_id: str) -> bool:
    if not row:
        return False
    command_line = str(row.get("CommandLine") or "")
    if managed_session_id and managed_session_id in command_line:
        return True
    if managed_session_id and managed_session_id.startswith("claude-"):
        return "self_loop_attach" in command_line and "target-provider claude" in command_line
    return False


def _title_is_noise(title: str) -> bool:
    stripped = (title or "").strip()
    if not stripped:
        return True
    return any(
        stripped.startswith(prefix)
        for prefix in (
            "# AGENTS.md",
            "<environment_context>",
            "<INSTRUCTIONS>",
            "<permissions instructions>",
            "## Memory",
        )
    )


def _norm(text: str) -> str:
    return (text or "").casefold()


def _path_matches(cwd: str, project: str) -> bool:
    if not project:
        return True
    cwd_norm = _norm(cwd).replace("/", "\\")
    project_norm = _norm(project).replace("/", "\\")
    return project_norm in cwd_norm or Path(cwd).name.casefold() == project.casefold()


def _read_tail(path: Path, max_bytes: int = 200_000) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _file_contains(path: Path, needle: str) -> bool:
    if not needle:
        return True
    wanted = needle.casefold()
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            carry = ""
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    return False
                haystack = (carry + chunk).casefold()
                if wanted in haystack:
                    return True
                carry = chunk[-len(needle) :]
    except OSError:
        return False


def _file_match_origin(path: Path, needle: str) -> str:
    if not needle:
        return ""
    wanted = needle.casefold()
    best = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if wanted not in line.casefold():
                    continue
                row = _json_line(line)
                payload = row.get("payload") if isinstance(row, dict) and isinstance(row.get("payload"), dict) else {}
                row_type = str(payload.get("type") or row.get("type") if isinstance(row, dict) else "")
                role = str(payload.get("role") or "")
                if row_type in {"agent_message"} or role == "assistant":
                    return "assistant"
                if row_type in {"user_message"} or role == "user" or (isinstance(row, dict) and row.get("type") == "user"):
                    best = best or "user"
                else:
                    best = best or "unknown"
    except OSError:
        return ""
    return best


def _iter_codex_session_files(codex_home: Path | None = None) -> Iterable[Path]:
    root = codex_home or _codex_home()
    for folder in (root / "sessions", root / "archived_sessions"):
        if folder.is_dir():
            yield from folder.rglob("*.jsonl")


def _parse_codex_session(path: Path) -> SessionCandidate | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            first = handle.readline()
    except OSError:
        return None
    meta = _json_line(first)
    if not meta or meta.get("type") != "session_meta":
        return None
    payload = meta.get("payload") if isinstance(meta.get("payload"), dict) else {}
    session_id = str(payload.get("id") or "")
    if not session_id:
        return None
    title = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            next(handle, "")
            for _, line in zip(range(80), handle):
                row = _json_line(line)
                if not row:
                    continue
                row_payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
                if row_payload.get("type") != "message" or row_payload.get("role") != "user":
                    continue
                content = _payload_text(row_payload.get("content"))
                if content and not _title_is_noise(content.splitlines()[0]):
                    title = content.splitlines()[0][:120].strip()
                    break
    except OSError:
        pass
    if not title:
        title = path.stem
    return SessionCandidate(
        provider="codex",
        score=0,
        session_id=session_id,
        cwd=str(payload.get("cwd") or ""),
        title=title,
        source=str(payload.get("source") or "codex_history"),
        path=str(path),
        updated_at=str(payload.get("timestamp") or ""),
        interactive=str(payload.get("source") or "").casefold() != "exec",
    )


def _discover_codex_history(codex_home: Path | None = None) -> list[SessionCandidate]:
    candidates: list[SessionCandidate] = []
    for path in _iter_codex_session_files(codex_home):
        parsed = _parse_codex_session(path)
        if parsed:
            candidates.append(parsed)
    return candidates


def _discover_codex_session_id(session_id: str, codex_home: Path | None = None) -> list[SessionCandidate]:
    if not session_id:
        return []
    candidates: list[SessionCandidate] = []
    for path in _iter_codex_session_files(codex_home):
        if session_id not in path.stem:
            continue
        parsed = _parse_codex_session(path)
        if parsed and parsed.session_id == session_id:
            candidates.append(parsed)
    return candidates


def _iter_claude_session_files(claude_home: Path | None = None) -> Iterable[Path]:
    root = claude_home or _claude_home()
    projects = root / "projects"
    if projects.is_dir():
        yield from projects.rglob("*.jsonl")


def _parse_claude_session(path: Path) -> SessionCandidate | None:
    session_id = path.stem
    cwd = ""
    title = ""
    updated_at = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for _, line in zip(range(120), handle):
                row = _json_line(line)
                if not row:
                    continue
                session_id = str(row.get("sessionId") or session_id)
                cwd = str(row.get("cwd") or cwd)
                updated_at = str(row.get("timestamp") or updated_at)
                content = ""
                message = row.get("message")
                if isinstance(message, dict) and message.get("role") == "user":
                    content = _payload_text(message.get("content"))
                elif row.get("type") == "queue-operation":
                    content = str(row.get("content") or "")
                if content and not _title_is_noise(content.splitlines()[0]):
                    title = content.splitlines()[0][:120].strip()
                    if cwd:
                        break
    except OSError:
        return None
    if not session_id:
        return None
    if not title:
        title = path.stem
    return SessionCandidate(
        provider="claude",
        score=0,
        session_id=session_id,
        cwd=cwd,
        title=title,
        source="claude_history",
        path=str(path),
        updated_at=updated_at,
    )


def _discover_claude_history(claude_home: Path | None = None) -> list[SessionCandidate]:
    candidates: list[SessionCandidate] = []
    for path in _iter_claude_session_files(claude_home):
        parsed = _parse_claude_session(path)
        if parsed:
            candidates.append(parsed)
    return candidates


def _discover_claude_session_id(session_id: str, claude_home: Path | None = None) -> list[SessionCandidate]:
    if not session_id:
        return []
    candidates: list[SessionCandidate] = []
    for path in _iter_claude_session_files(claude_home):
        if path.stem != session_id and session_id not in path.stem:
            continue
        parsed = _parse_claude_session(path)
        if parsed and parsed.session_id == session_id:
            candidates.append(parsed)
    return candidates


def _resume_target_from_child_args(child_args: Any) -> str:
    if not isinstance(child_args, list):
        return ""
    args = [str(item) for item in child_args]
    for index, token in enumerate(args):
        if token != "resume" or index + 1 >= len(args):
            continue
        target = args[index + 1]
        if target == "loop" or target.startswith("--") or target.startswith("codex-"):
            return ""
        return target
    return ""


def _discover_managed(root: Path | None = None) -> list[SessionCandidate]:
    base = root or _managed_root()
    if not base.is_dir():
        return []
    rows: list[SessionCandidate] = []
    for path in base.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        rows.append(
            SessionCandidate(
                provider=str(payload.get("provider") or "terminal"),
                score=0,
                session_id=_resume_target_from_child_args(payload.get("child_args")),
                managed_session_id=str(payload.get("session_id") or ""),
                cwd=str(payload.get("cwd") or ""),
                title=str(payload.get("window_title") or ""),
                hwnd=int(payload["hwnd"]) if payload.get("hwnd") is not None else None,
                process_pid=int(payload["process_pid"]) if payload.get("process_pid") else None,
                source="managed_terminal",
                path=str(path),
                updated_at=str(payload.get("updated_at") or ""),
                command_name=str(payload.get("command_name") or ""),
                state=str(payload.get("state") or ""),
                semantic_state=str(payload.get("semantic_state") or ""),
                text_preview=str(payload.get("last_text_preview") or ""),
            )
        )
    return rows


def _run_json_command(args: Sequence[str], *, timeout: float = 10.0) -> Any:
    try:
        proc = subprocess.run(
            list(args),
            cwd=str(REPO_ROOT),
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:
        return {"status": "error", "msg": str(exc)}
    try:
        data = json.loads(proc.stdout or "{}")
    except Exception:
        data = {"status": "error", "stdout": proc.stdout, "stderr": proc.stderr}
    if isinstance(data, dict):
        data.setdefault("returncode", proc.returncode)
    return data


def _window_text(hwnd: int, *, timeout: float = 10.0) -> str:
    dab = REPO_ROOT / "src" / "automation" / "python" / "dab.py"
    result = _run_json_command([sys.executable, str(dab), "tree", str(hwnd)], timeout=timeout)
    if result.get("status") == "error":
        return ""

    parts: list[str] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        name = str(node.get("name") or "")
        if name:
            parts.append(name)
        for child in node.get("children") or []:
            walk(child)

    walk(result.get("tree"))
    return "\n".join(parts)


def _window_exists(hwnd: int) -> bool:
    dab = REPO_ROOT / "src" / "automation" / "python" / "dab.py"
    result = _run_json_command([sys.executable, str(dab), "get_window_rect", str(hwnd)], timeout=5)
    return result.get("status") == "ok"


def _managed_by_hwnd() -> dict[int, dict[str, Any]]:
    rows: dict[int, SessionCandidate] = {}
    for item in _discover_managed():
        if item.hwnd is not None:
            current = rows.get(int(item.hwnd))
            if current is None or _float_or_zero(item.updated_at) >= _float_or_zero(current.updated_at):
                rows[int(item.hwnd)] = item
    return {hwnd: asdict(item) for hwnd, item in rows.items()}


def terminal_snapshot(*, hwnds: Sequence[int] = (), include_text: bool = False) -> dict[str, Any]:
    result = _run_json_command([sys.executable, str(REPO_ROOT / "src" / "automation" / "python" / "dab.py"), "list_windows"], timeout=10)
    managed = _managed_by_hwnd()
    rows: list[dict[str, Any]] = []
    wanted = {int(hwnd) for hwnd in hwnds}
    for window in result.get("windows") or []:
        if not isinstance(window, dict) or not window.get("hwnd"):
            continue
        hwnd = int(window["hwnd"])
        if wanted and hwnd not in wanted:
            continue
        title = str(window.get("title") or "")
        if not wanted and not re.search(r"(codex|claude|wizard|slavatask|serial_to_google_doc|powershell)", title, re.I):
            continue
        row = {
            "hwnd": hwnd,
            "title": title,
            "rect": window.get("rect"),
            "managed_session": managed.get(hwnd),
            "is_managed_loop": hwnd in managed,
        }
        if include_text:
            text = _window_text(hwnd)
            row["text_preview"] = _shorten(text, 2000)
        rows.append(row)
    return {"status": "ok", "windows": rows}


def _process_index() -> dict[int, dict[str, Any]]:
    if os.name != "nt":
        return {}
    result = _run_json_command(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            (
                "Get-CimInstance Win32_Process | "
                "Where-Object { $_.Name -match '^(WindowsTerminal|wt|powershell|pwsh|cmd|conhost|python|py|claude|codex|codex-real)\\.exe$' "
                "-or $_.CommandLine -match 'WIZARD_MANAGED_TERMINAL|self_loop_attach|codex_wrapper|claude_cli_wrapper|codex-real' } | "
                "Select-Object ProcessId,ParentProcessId,Name,CommandLine,CreationDate | ConvertTo-Json -Depth 3"
            ),
        ],
        timeout=8,
    )
    payload = result if isinstance(result, list) else result.get("items") or result.get("value") or result
    if isinstance(payload, dict) and payload.get("ProcessId"):
        payload = [payload]
    rows: dict[int, dict[str, Any]] = {}
    if isinstance(payload, list):
        for item in payload:
            if not isinstance(item, dict) or not item.get("ProcessId"):
                continue
            try:
                rows[int(item["ProcessId"])] = item
            except (TypeError, ValueError):
                continue
    return rows


def _descendant_pids(root_pid: int, process_index: dict[int, dict[str, Any]]) -> list[int]:
    pending = [root_pid]
    descendants: list[int] = []
    seen = {root_pid}
    while pending:
        parent = pending.pop(0)
        for pid, row in process_index.items():
            try:
                parent_pid = int(row.get("ParentProcessId"))
            except (TypeError, ValueError):
                continue
            if parent_pid != parent or pid in seen:
                continue
            seen.add(pid)
            descendants.append(pid)
            pending.append(pid)
    return descendants


def _native_for_process_tree(
    root_pid: int | None,
    process_index: dict[int, dict[str, Any]],
    native_by_pid: dict[int, dict[str, Any]],
) -> dict[str, Any] | None:
    if not root_pid:
        return None
    for pid in [root_pid, *_descendant_pids(root_pid, process_index)]:
        native = native_by_pid.get(pid)
        if native:
            return native
    return None


def _discover_native_powershell() -> list[dict[str, Any]]:
    """Wraps `wizard_pwsh_client.list_sessions()` (audit §4.1).

    Migrated 2026-04-28 from the legacy `pwsh_control` adapter; returns
    the same plain-dict shape so downstream code keeps working.
    """
    try:
        from ai_wrappers.wizard_pwsh_client import list_sessions
    except Exception:
        return []
    rows: list[dict[str, Any]] = []
    try:
        session_root = os.environ.get("WIZARD_PWSH_SESSION_ROOT", "").strip()
        kwargs: dict[str, Any] = {}
        if session_root:
            kwargs["session_root"] = Path(session_root)
            kwargs["include_stale"] = True
        for info in list_sessions(**kwargs):
            rows.append({
                "pid": int(getattr(info, "pid", 0) or 0),
                "pipe": str(getattr(info, "pipe_name", "") or ""),
                "cwd": str(getattr(info, "cwd", "") or ""),
                "executable": str(getattr(info, "executable", "") or ""),
                "started_at": str(getattr(info, "started_at", "") or ""),
                "updated_at": str(getattr(info, "updated_at", "") or ""),
                "session_path": str(getattr(info, "session_path", "") or ""),
                "is_alive": bool(getattr(info, "is_alive", False)),
                "protocol": int(getattr(info, "protocol", 0) or 0),
            })
    except Exception:
        return rows
    return rows


def terminal_inventory(*, include_text: bool = False) -> dict[str, Any]:
    """Fast terminal overview for agents.

    This intentionally avoids slow OCR/console reads by default. It joins one
    DAB top-level-window pass, managed sidecar JSON, and one process snapshot.
    """
    started = time.time()
    process_index = _process_index()
    windows = terminal_snapshot(include_text=include_text).get("windows") or []
    # session_handoff intentionally does not import ai_wrappers.managed_terminal
    # at module import time; use the existing discovery parser for stable JSON.
    managed_rows = _discover_managed()
    native_powershell = _discover_native_powershell()
    stale_managed_count = 0
    live_windows: list[dict[str, Any]] = []
    relevant_pids: set[int] = set()
    native_by_pid: dict[int, dict[str, Any]] = {}
    for native in native_powershell:
        try:
            native_by_pid[int(native.get("pid"))] = native
        except (TypeError, ValueError):
            continue
    for row in windows:
        managed = row.get("managed_session") or {}
        pid = managed.get("process_pid")
        proc = process_index.get(int(pid)) if pid else None
        native = _native_for_process_tree(int(pid), process_index, native_by_pid) if pid else None
        if pid:
            relevant_pids.add(int(pid))
        live_windows.append(
            {
                "hwnd": row.get("hwnd"),
                "title": row.get("title"),
                "rect": row.get("rect"),
                "managed_session_id": managed.get("managed_session_id") or managed.get("session_id") or "",
                "provider": managed.get("provider") or "",
                "cwd": managed.get("cwd") or "",
                "process_pid": pid,
                "process_live": bool(proc),
                "native_control": bool(native),
                "native_pipe": native.get("pipe") if native else "",
                "native_protocol": native.get("protocol") if native else None,
                "state": managed.get("state") or "",
                "updated_at": managed.get("updated_at") or "",
                "text_preview": row.get("text_preview", "") if include_text else "",
            }
        )
    sessions: list[dict[str, Any]] = []
    for item in managed_rows[:200]:
        pid = item.process_pid
        target_proc = process_index.get(int(pid)) if pid else None
        sidecar_pid = _managed_sidecar_pid(item.managed_session_id)
        sidecar_proc = process_index.get(sidecar_pid) if sidecar_pid else None
        if not _process_matches_managed(sidecar_proc, item.managed_session_id):
            sidecar_proc = None
        represented_by_window = any(
            row.get("managed_session_id") == item.managed_session_id
            for row in live_windows
        )
        if sidecar_pid:
            session_is_live = bool(sidecar_proc or represented_by_window)
        else:
            session_is_live = bool(target_proc or represented_by_window)
        if not session_is_live:
            stale_managed_count += 1
            continue
        if sidecar_pid:
            relevant_pids.add(sidecar_pid)
        if pid:
            relevant_pids.add(int(pid))
        sessions.append(
            {
                "managed_session_id": item.managed_session_id,
                "provider": item.provider,
                "session_id": item.session_id,
                "cwd": item.cwd,
                "title": item.title,
                "hwnd": item.hwnd,
                "process_pid": pid,
                "target_process_live": bool(target_proc),
                "sidecar_pid": sidecar_pid,
                "sidecar_process_live": bool(sidecar_proc),
                "process_live": session_is_live,
                "state": item.state,
                "updated_at": item.updated_at,
                "source": item.source,
            }
        )
    sessions.sort(key=lambda item: _float_or_zero(item.get("updated_at")), reverse=True)
    native_sessions: list[dict[str, Any]] = []
    for native in native_powershell:
        try:
            pid = int(native.get("pid"))
        except (TypeError, ValueError):
            pid = 0
        if pid:
            relevant_pids.add(pid)
        native_sessions.append(
            {
                "provider": "powershell",
                "process_pid": pid or None,
                "pipe": native.get("pipe") or "",
                "protocol": native.get("protocol"),
                "cwd": native.get("cwd") or "",
                "executable": native.get("executable") or "",
                "updated_at": native.get("updated_at") or "",
                "started_at": native.get("started_at") or "",
                "process_live": bool(process_index.get(pid)) if pid else False,
                "session_path": native.get("session_path") or "",
            }
        )
    terminal_processes = [
        {
            "process_pid": pid,
            "parent_pid": row.get("ParentProcessId"),
            "name": row.get("Name"),
            "command_line": _shorten(str(row.get("CommandLine") or ""), 500),
            "creation_date": str(row.get("CreationDate") or ""),
        }
        for pid, row in sorted(process_index.items())
        if pid in relevant_pids
    ]
    return {
        "status": "ok",
        "elapsed_ms": int((time.time() - started) * 1000),
        "windows": live_windows,
        "managed_sessions": sessions,
        "native_powershell_sessions": native_sessions,
        "stale_managed_count": stale_managed_count,
        "processes": terminal_processes,
        "note": "Fast inventory avoids OCR/console reads unless include_text is requested; native PowerShell pipes are listed when available.",
    }


def guarded_close_tab(
    *,
    hwnd: int,
    require_text: Sequence[str],
    forbid_text: Sequence[str] = (),
    dry_run: bool = False,
    confirm: bool = False,
    allow_managed_loop: bool = False,
) -> dict[str, Any]:
    if not confirm:
        return {"status": "refused", "msg": "pass --confirm-close-tab after reviewing the preview"}
    managed = _managed_by_hwnd()
    text = _window_text(hwnd)
    missing = [item for item in require_text if item and item.casefold() not in text.casefold()]
    forbidden = [item for item in forbid_text if item and item.casefold() in text.casefold()]
    payload = {
        "status": "dry_run" if dry_run else "ok",
        "hwnd": hwnd,
        "is_managed_loop": hwnd in managed,
        "managed_session": managed.get(hwnd),
        "text_preview": _shorten(text, 2000),
        "missing_required_text": missing,
        "matched_forbidden_text": forbidden,
    }
    if hwnd in managed and not allow_managed_loop:
        payload["status"] = "refused"
        payload["msg"] = "refusing to close a managed loop replacement"
        return payload
    if missing:
        payload["status"] = "refused"
        payload["msg"] = "required text was not found in target tab"
        return payload
    if forbidden:
        payload["status"] = "refused"
        payload["msg"] = "forbidden text was found in target tab"
        return payload
    if dry_run:
        return payload

    dab = REPO_ROOT / "src" / "automation" / "python" / "dab.py"
    before_text = text
    focus = _run_json_command([sys.executable, str(dab), "focus", str(hwnd)], timeout=10)
    if focus.get("status") != "ok":
        payload["status"] = "error"
        payload["msg"] = "focus failed"
        payload["focus"] = focus
        return payload
    closed = _run_json_command([sys.executable, str(dab), "send_keys", str(hwnd), "^+w"], timeout=10)
    time.sleep(1.0)
    after_text = _window_text(hwnd) if _window_exists(hwnd) else ""
    required_still_visible = [item for item in require_text if item and item.casefold() in after_text.casefold()]
    payload["close_result"] = closed
    payload["exists_after"] = _window_exists(hwnd)
    payload["required_text_still_visible"] = required_still_visible
    payload["text_changed"] = before_text != after_text
    if closed.get("status") == "ok" and required_still_visible and _has_exited_terminal_ctrl_d_hint(after_text):
        ctrl_d_closed = _run_json_command([sys.executable, str(dab), "send_keys", str(hwnd), "^d"], timeout=10)
        time.sleep(1.0)
        after_text = _window_text(hwnd) if _window_exists(hwnd) else ""
        required_still_visible = [item for item in require_text if item and item.casefold() in after_text.casefold()]
        payload["ctrl_d_close_result"] = ctrl_d_closed
        payload["exists_after"] = _window_exists(hwnd)
        payload["required_text_still_visible"] = required_still_visible
        payload["text_changed"] = before_text != after_text
        if ctrl_d_closed.get("status") != "ok":
            payload["status"] = "error"
            payload["msg"] = "exited-terminal Ctrl+D close shortcut failed; do not fall back to terminal window close or coordinate clicks"
            return payload
        if required_still_visible and _has_exited_terminal_ctrl_d_hint(after_text):
            uia_closed = _click_selected_terminal_tab_close(hwnd)
            time.sleep(1.0)
            after_text = _window_text(hwnd) if _window_exists(hwnd) else ""
            required_still_visible = [item for item in require_text if item and item.casefold() in after_text.casefold()]
            payload["uia_close_result"] = uia_closed
            payload["exists_after"] = _window_exists(hwnd)
            payload["required_text_still_visible"] = required_still_visible
            payload["text_changed"] = before_text != after_text
            if uia_closed.get("status") != "ok":
                payload["status"] = "error"
                payload["msg"] = "selected-tab UI close failed; do not fall back to terminal window close or unguarded coordinate clicks"
                return payload
    if closed.get("status") != "ok":
        payload["status"] = "error"
        payload["msg"] = "tab close shortcut failed; do not fall back to terminal window close or coordinate clicks"
    elif required_still_visible:
        payload["status"] = "error"
        payload["msg"] = "target text is still visible after tab close; do not fall back to terminal window close or coordinate clicks"
    else:
        payload["status"] = "ok"
    return payload


def powershell_control(
    *,
    pipe: str | None = None,
    pid: int | None = None,
    op: str = "status",
    text: str = "",
    max_lines: int = 120,
) -> dict[str, Any]:
    try:
        from ai_wrappers.wizard_pwsh_client import (
            WizardPwshClient,
            WizardPwshError,
            list_sessions,
        )
    except Exception as exc:
        return {"status": "error", "error": "import_failed", "message": str(exc)}
    if not pipe and pid:
        try:
            for info in list_sessions():
                if int(getattr(info, "pid", 0) or 0) == int(pid):
                    pipe = str(getattr(info, "pipe_name", "") or "")
                    break
        except (TypeError, ValueError):
            pass
    if not pipe:
        return {"status": "error", "error": "missing_pipe", "message": "pass --pipe or --pid for a native PowerShell session"}
    try:
        client = WizardPwshClient(pipe_name=pipe, connect_timeout_ms=3000)
        if op == "status":
            return client.status()
        if op == "read":
            return client.read(max_lines=max_lines)
        if op == "write":
            key_payload = _wizard_pwsh_key_payload(text, explicit_only=True)
            if key_payload is not None:
                return _wizard_pwsh_send_keys(client, text)
            return client.write(text, submit=True)
        if op == "keys":
            return _wizard_pwsh_send_keys(client, text)
    except WizardPwshError as exc:
        return {"status": "error", "error": "transport", "message": str(exc)}
    except Exception as exc:
        return {"status": "error", "error": "client_failure", "message": str(exc)}
    return {"status": "error", "error": "unknown_op", "op": op}


def _wizard_pwsh_key_payload(keys: str, *, explicit_only: bool = False) -> tuple[str, bool] | None:
    """Map common loop/DAB key tokens to wizard-pwsh write payloads.

    The control pipe's ``write`` verb writes literal characters plus optional
    submit. Passing ``"{ENTER}"`` as text therefore types those seven
    characters into TUIs. Keep the CLI helper aligned with the loop key sender
    so manual resume/selection checks exercise the same path.
    """
    normalized = (keys or "").strip().lower()
    if normalized == "{enter}" or (not explicit_only and normalized == "enter"):
        return "", True
    if normalized == "{ctrl+u}" or (not explicit_only and normalized in {"ctrl+u", "^u"}):
        return "\x15", False
    if normalized == "{ctrl+c}" or (not explicit_only and normalized in {"ctrl+c", "^c"}):
        return "\x03", False
    if normalized == "{down}" or (not explicit_only and normalized == "down"):
        return "\x1b[B", False
    if normalized == "{up}" or (not explicit_only and normalized == "up"):
        return "\x1b[A", False
    if normalized in {"shift+{tab}", "+{tab}"} or (not explicit_only and normalized == "shift+tab"):
        return "\x1b[Z", False
    return None


def _wizard_pwsh_send_keys(client: Any, keys: str) -> dict[str, Any]:
    mapped = _wizard_pwsh_key_payload(keys)
    if mapped is None:
        return {"status": "error", "error": "unsupported_keys", "keys": keys}
    send_keys = getattr(client, "send_keys", None)
    if callable(send_keys):
        resp = send_keys(keys)
        if isinstance(resp, dict) and resp.get("status") in (None, "ok", "success"):
            return resp
    payload, submit = mapped
    return client.write(payload, submit=submit)


def _discover_windows() -> list[SessionCandidate]:
    dab = REPO_ROOT / "src" / "automation" / "python" / "dab.py"
    result = _run_json_command([sys.executable, str(dab), "list_windows"], timeout=10)
    rows: list[SessionCandidate] = []
    for window in result.get("windows") or []:
        if not isinstance(window, dict):
            continue
        title = str(window.get("title") or "")
        if not re.search(r"(codex|claude|wizard|slavatask|serial_to_google_doc)", title, re.I):
            continue
        rows.append(
            SessionCandidate(
                provider="terminal",
                score=0,
                title=title,
                hwnd=int(window["hwnd"]) if window.get("hwnd") else None,
                source="window",
            )
        )
    return rows


def discover_all(*, include_windows: bool = True) -> list[SessionCandidate]:
    rows = [*_discover_codex_history(), *_discover_claude_history(), *_discover_managed()]
    if include_windows:
        rows.extend(_discover_windows())
    return rows


def discover_for_selectors(args: argparse.Namespace) -> list[SessionCandidate]:
    """Choose the cheapest discovery strategy that can satisfy the selectors."""
    if (
        args.session_id
        and not args.managed_session_id
        and not args.match_text
        and args.hwnd is None
        and args.process_pid is None
    ):
        provider = _norm(args.provider)
        rows: list[SessionCandidate] = []
        if provider in {"", "codex", "terminal"}:
            rows.extend(_discover_codex_session_id(args.session_id))
        if provider in {"", "claude"}:
            rows.extend(_discover_claude_session_id(args.session_id))
        if rows:
            return rows
    return discover_all(include_windows=not args.no_windows)


def score_candidates(
    candidates: Iterable[SessionCandidate],
    *,
    provider: str = "",
    session_id: str = "",
    managed_session_id: str = "",
    project: str = "",
    title: str = "",
    match_text: str = "",
    hwnd: int | None = None,
    process_pid: int | None = None,
    include_non_interactive: bool = False,
    exclude_session_ids: set[str] | None = None,
) -> list[SessionCandidate]:
    provider_norm = _norm(provider)
    excluded = exclude_session_ids or set()
    scored: dict[str, SessionCandidate] = {}
    for original in candidates:
        row = SessionCandidate(**asdict(original))
        if row.session_id and row.session_id in excluded:
            continue
        if not include_non_interactive and not row.interactive:
            continue
        if provider_norm and _norm(row.provider) not in {provider_norm, "terminal"}:
            continue
        if session_id and row.session_id != session_id:
            continue
        if managed_session_id and row.managed_session_id != managed_session_id:
            continue
        if hwnd is not None and row.hwnd != hwnd:
            continue
        if process_pid is not None and row.process_pid != process_pid:
            continue
        if project and not _path_matches(row.cwd, project) and project.casefold() not in row.title.casefold():
            continue
        if title and title.casefold() not in row.title.casefold():
            continue
        searchable = "\n".join([row.title, row.cwd, row.text_preview, row.session_id, row.managed_session_id])
        matched_file_text = False
        match_origin = ""
        if match_text and match_text.casefold() not in searchable.casefold() and row.path:
            path = Path(row.path)
            if _file_contains(path, match_text):
                matched_file_text = True
                match_origin = _file_match_origin(path, match_text)
                row.text_preview = _shorten(_read_tail(path))
                searchable = "\n".join([searchable, row.text_preview])
        if match_text and not matched_file_text and match_text.casefold() not in searchable.casefold():
            continue
        if row.session_id and session_id:
            row.score += 1000
            row.reason.append("exact session id")
        if row.managed_session_id and managed_session_id:
            row.score += 1000
            row.reason.append("exact managed session id")
        if match_text:
            row.score += 500
            row.reason.append("text match")
            if match_origin == "assistant":
                row.score += 120
                row.reason.append("assistant text match")
            elif match_origin == "user":
                row.score -= 40
                row.reason.append("user text match")
        if project:
            row.score += 250
            row.reason.append("project match")
        if title:
            row.score += 180
            row.reason.append("title match")
        if hwnd is not None:
            row.score += 160
            row.reason.append("hwnd match")
        if process_pid is not None:
            row.score += 160
            row.reason.append("process match")
        if row.source == "managed_terminal":
            row.score += 30
            row.reason.append("managed sidecar")
        if row.session_id:
            row.score += 80
            row.reason.append("resumable session id")
        key = row.identity()
        existing = scored.get(key)
        if existing is None or row.score > existing.score:
            scored[key] = row
    out = list(scored.values())
    out.sort(key=lambda item: (item.score, item.updated_at), reverse=True)
    return out


def _format_number(value: float) -> str:
    return str(int(value) if float(value).is_integer() else value)


def build_resume_command(
    candidate: SessionCandidate,
    *,
    loop: bool,
    period: float | None = None,
    max_seconds: float = 0.0,
) -> list[str]:
    provider = candidate.provider.casefold()
    if provider not in {"codex", "terminal", ""}:
        if provider == "claude":
            command = ["claude", "resume"]
            if candidate.session_id:
                command.append(candidate.session_id)
            if loop:
                command.append("loop")
                if period is not None:
                    command.extend(["--period", _format_number(period)])
                if max_seconds:
                    command.extend(["--max-seconds", _format_number(max_seconds)])
            return command
        raise ValueError(f"Unsupported provider for resume: {candidate.provider}")
    target = candidate.session_id
    if not target:
        raise ValueError("Candidate has no Codex/Claude resume session id; a managed sidecar id is not resumable")
    command = ["codex", "resume", target]
    if loop:
        command.append("loop")
        if period is not None:
            command.extend(["--period", _format_number(period)])
        if max_seconds:
            command.extend(["--max-seconds", _format_number(max_seconds)])
    return command


DEFAULT_VISIBLE_TERMINAL_WINDOW = "WizardLoopSessions"


def _default_wizard_pwsh_exe() -> str:
    explicit = os.environ.get("WIZARD_PWSH_EXE", "").strip()
    if explicit:
        return explicit
    legacy_launcher = os.environ.get("WIZARD_PWSH_LAUNCHER", "").strip()
    if legacy_launcher:
        launcher_path = Path(legacy_launcher)
        if launcher_path.suffix.casefold() == ".exe":
            return legacy_launcher
        sibling_pwsh = launcher_path.with_name("pwsh.exe")
        if launcher_path.name.casefold() == "wizard-pwsh.cmd" and sibling_pwsh.is_file():
            return str(sibling_pwsh)
    userprofile = os.environ.get("USERPROFILE", "")
    if userprofile:
        candidate = (
            Path(userprofile)
            / "Documents"
            / "GitHub"
            / "PowerShell"
            / "src"
            / "powershell-win-core"
            / "bin"
            / "Release"
            / "net11.0"
            / "win7-x64"
            / "publish"
            / "pwsh.exe"
        )
        if candidate.is_file():
            return str(candidate)
        candidate = Path(userprofile) / "bin" / "pwsh.exe"
        if candidate.is_file():
            return str(candidate)
    return "pwsh"


def _wizard_pwsh_child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["WIZARD_PWSH_CONTROL"] = "1"
    return env


def _windows_terminal_command(
    command: Sequence[str],
    cwd: str,
    *,
    window_name: str = DEFAULT_VISIBLE_TERMINAL_WINDOW,
    keep_open: bool = True,
) -> list[str]:
    command_text = subprocess.list2cmdline(list(command))
    if not keep_open:
        command_text = f"& {command_text}; exit 0"
    shell_args = [_default_wizard_pwsh_exe()]
    if keep_open:
        shell_args.append("-NoExit")
    shell_args.extend(["-Command", command_text])
    return ["wt.exe", "-w", window_name, "new-tab", "-d", cwd, *shell_args]


def _windows_new_console_command(command: Sequence[str]) -> list[str]:
    command_text = subprocess.list2cmdline(list(command))
    return [_default_wizard_pwsh_exe(), "-NoExit", "-Command", command_text]


def launch_resume(
    candidate: SessionCandidate,
    *,
    loop: bool,
    period: float | None,
    max_seconds: float,
    dry_run: bool,
    visible_terminal: bool = False,
    terminal_window: str = DEFAULT_VISIBLE_TERMINAL_WINDOW,
) -> dict[str, Any]:
    try:
        command = build_resume_command(
            candidate,
            loop=loop,
            period=period,
            max_seconds=max_seconds,
        )
    except ValueError as exc:
        return {"status": "error", "msg": str(exc), "candidate": asdict(candidate)}
    cwd = candidate.cwd or os.getcwd()
    launch_command = (
        _windows_terminal_command(command, cwd, window_name=terminal_window, keep_open=not loop)
        if visible_terminal and os.name == "nt"
        else _windows_new_console_command(command)
        if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_CONSOLE")
        else command
    )
    result = {
        "status": "dry_run" if dry_run else "launched",
        "command": command,
        "launch_command": launch_command,
        "cwd": cwd,
        "visible_terminal": visible_terminal,
        "terminal_window": terminal_window if visible_terminal else "",
    }
    if dry_run:
        return result
    kwargs: dict[str, Any] = {"cwd": cwd or None}
    if os.name == "nt":
        kwargs["env"] = _wizard_pwsh_child_env()
    if visible_terminal and os.name == "nt":
        proc = subprocess.Popen(launch_command, **kwargs)
        result["pid"] = proc.pid
        return result
    if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_CONSOLE"):
        kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    proc = subprocess.Popen(launch_command, **kwargs)
    result["pid"] = proc.pid
    return result


def build_attach_loop_command(
    *,
    session_id: str,
    hwnd: int,
    target_pid: int,
    provider: str = "claude",
    period: float | None = None,
    max_seconds: float = 0.0,
) -> list[str]:
    if not session_id:
        raise ValueError("attach-loop requires --session-id as the self-host marker id")
    if not hwnd:
        raise ValueError("attach-loop requires --hwnd")
    if not target_pid:
        raise ValueError("attach-loop requires --process-pid for no-focus console input")
    command = [
        sys.executable,
        "-m",
        "ai_wrappers.self_loop_attach",
        "--session-id",
        session_id,
        "--hwnd",
        str(int(hwnd)),
        "--target-pid",
        str(int(target_pid)),
        "--target-provider",
        provider or "claude",
        "--blind-console",
    ]
    loop_args: list[str] = []
    if period is not None:
        loop_args.extend(["--period", _format_number(period)])
    if max_seconds:
        loop_args.extend(["--max-seconds", _format_number(max_seconds)])
    if loop_args:
        command.append("--")
        command.extend(loop_args)
    return command


def launch_attach_loop(
    *,
    session_id: str,
    hwnd: int,
    target_pid: int,
    provider: str,
    period: float | None,
    max_seconds: float,
    dry_run: bool,
) -> dict[str, Any]:
    try:
        command = build_attach_loop_command(
            session_id=session_id,
            hwnd=hwnd,
            target_pid=target_pid,
            provider=provider or "claude",
            period=period,
            max_seconds=max_seconds,
        )
    except ValueError as exc:
        return {"status": "error", "msg": str(exc)}
    payload: dict[str, Any] = {
        "status": "dry_run" if dry_run else "launched",
        "command": command,
        "session_id": session_id,
        "hwnd": int(hwnd),
        "target_pid": int(target_pid),
        "provider": provider or "claude",
    }
    if dry_run:
        return payload
    kwargs: dict[str, Any] = {"cwd": str(REPO_ROOT)}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(command, **kwargs)
    payload["pid"] = proc.pid
    return payload


def _import_dab_bridge():
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from ai_wrappers import _dab_bridge  # type: ignore

    return _dab_bridge


def inspect_candidate(candidate: SessionCandidate) -> dict[str, Any]:
    if candidate.managed_session_id:
        bridge = _import_dab_bridge()
        return bridge.terminal_status(session_id=candidate.managed_session_id)
    return {"status": "ok", "session": asdict(candidate)}


def close_original(candidate: SessionCandidate, *, confirm: bool, force_kill: bool = False, allow_focus_fallback: bool = False) -> dict[str, Any]:
    if not confirm:
        return {"status": "refused", "msg": "pass --confirm-close-original to close a live original session"}
    if candidate.managed_session_id:
        bridge = _import_dab_bridge()
        if allow_focus_fallback:
            return bridge.terminal_send_keys("^w", session_id=candidate.managed_session_id)
        if candidate.process_pid:
            return {
                "status": "refused",
                "msg": "managed close without focus is not guaranteed for terminal tabs; pass --allow-focus-fallback",
                "session": asdict(candidate),
            }
    if candidate.hwnd and allow_focus_fallback:
        dab = REPO_ROOT / "src" / "automation" / "python" / "dab.py"
        return _run_json_command([sys.executable, str(dab), "send_keys", str(candidate.hwnd), "^w"], timeout=10)
    if force_kill and candidate.process_pid:
        subprocess.run(["taskkill", "/PID", str(candidate.process_pid), "/T"], check=False)
        return {"status": "kill_requested", "pid": candidate.process_pid}
    return {"status": "refused", "msg": "no safe no-focus close path found; pass --allow-focus-fallback or --force-kill-original"}


def monitor(candidate: SessionCandidate, *, seconds: float, interval: float) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.0, seconds)
    samples: list[dict[str, Any]] = []
    ready_states = CLAUDE_READY_STATES if candidate.provider.casefold() == "claude" else CODEX_READY_STATES
    while True:
        status = inspect_candidate(candidate)
        sample = {"at": time.time(), "status": status.get("status")}
        session = status.get("session") if isinstance(status.get("session"), dict) else {}
        semantic = str(session.get("semantic_state") or "")
        sample["semantic_state"] = semantic
        sample["ok"] = status.get("status") == "ok" and (not semantic or semantic in ready_states)
        samples.append(sample)
        if not sample["ok"]:
            return {"status": "error", "samples": samples, "msg": f"unhealthy state: {semantic or status.get('status')}"}
        if time.monotonic() >= deadline:
            return {"status": "ok", "samples": samples}
        time.sleep(max(1.0, interval))


def _candidate_dicts(candidates: Sequence[SessionCandidate], *, limit: int = 20) -> list[dict[str, Any]]:
    if limit > 0:
        candidates = candidates[:limit]
    return [asdict(item) for item in candidates]


def _select_one(args: argparse.Namespace) -> SessionCandidate:
    candidates = score_candidates(
        discover_for_selectors(args),
        provider=args.provider,
        session_id=args.session_id,
        managed_session_id=args.managed_session_id,
        project=args.project,
        title=args.title,
        match_text=args.match_text,
        hwnd=args.hwnd,
        process_pid=args.process_pid,
        include_non_interactive=args.include_non_interactive,
        exclude_session_ids=_excluded_current_session(args),
    )
    if not candidates:
        raise SystemExit("No matching session candidates found")
    if len(candidates) > 1 and not args.first:
        raise SystemExit("Multiple candidates found; pass --first or add a narrower selector")
    return candidates[0]


def _print(payload: dict[str, Any], *, json_mode: bool) -> None:
    if json_mode:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    status = payload.get("status", "ok")
    print(f"status: {status}")
    for item in payload.get("candidates") or []:
        print(f"- score={item.get('score')} provider={item.get('provider')} id={item.get('session_id') or item.get('managed_session_id')} cwd={item.get('cwd')} title={item.get('title')}")
    if "command" in payload:
        print("command:", " ".join(str(part) for part in payload["command"]))
    if "launch_command" in payload:
        print("launch:", " ".join(str(part) for part in payload["launch_command"]))


def _add_selectors(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provider", default="", help="codex, claude, or empty for any")
    parser.add_argument("--session-id", default="", help="Codex/Claude resume session id")
    parser.add_argument("--managed-session-id", default="", help="Wizard managed terminal sidecar id")
    parser.add_argument("--project", default="", help="Project path/name fragment")
    parser.add_argument("--title", default="", help="Window/session title fragment")
    parser.add_argument("--match-text", default="", help="Exact text fragment from transcript/terminal")
    parser.add_argument("--hwnd", type=int, default=None, help="Window handle")
    parser.add_argument("--process-pid", type=int, default=None, help="Process id")
    parser.add_argument("--no-windows", action="store_true", help="Skip live DAB window discovery")
    parser.add_argument("--include-non-interactive", action="store_true", help="Include Codex exec/non-interactive history")
    parser.add_argument("--include-current-session", action="store_true", help="Allow selecting the current Codex thread")
    parser.add_argument("--limit", type=int, default=20, help="Maximum candidates to print for discovery")
    parser.add_argument("--first", action="store_true", help="Use highest-ranked candidate when multiple match")


def _excluded_current_session(args: argparse.Namespace) -> set[str]:
    if getattr(args, "include_current_session", False):
        return set()
    current = os.environ.get("CODEX_THREAD_ID", "").strip()
    return {current} if current else set()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Find, resume, loop, monitor, and close Codex/Claude terminal sessions.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("discover", "inspect", "resume", "resume-loop", "attach-loop", "close-original", "monitor", "handoff", "snapshot", "inventory", "close-tab", "pwsh-control"):
        p = sub.add_parser(name)
        if name not in {"snapshot", "inventory", "pwsh-control"}:
            _add_selectors(p)
        p.add_argument("--json", action="store_true")
        if name in {"snapshot", "inventory"}:
            p.add_argument("--hwnd", type=int, action="append", default=[])
            p.add_argument("--include-text", action="store_true")
        if name == "close-tab":
            p.add_argument("--require-text", action="append", default=[])
            p.add_argument("--forbid-text", action="append", default=[])
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--confirm-close-tab", action="store_true")
            p.add_argument("--allow-managed-loop", action="store_true")
        if name in {"resume", "resume-loop", "handoff", "attach-loop"}:
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--period", type=float, default=None, help="Loop period seconds; omit to use the wrapper default")
            p.add_argument("--max-seconds", type=float, default=0.0)
            if name != "attach-loop":
                p.add_argument("--visible-terminal", action="store_true", help="Open the resumed session in a visible Windows Terminal window")
                p.add_argument("--terminal-window", default=DEFAULT_VISIBLE_TERMINAL_WINDOW, help="Windows Terminal window name for visible loop tabs")
        if name in {"close-original", "handoff"}:
            p.add_argument("--close-original", action="store_true")
            p.add_argument("--confirm-close-original", action="store_true")
            p.add_argument("--force-kill-original", action="store_true")
        if name == "close-original":
            p.add_argument("--allow-focus-fallback", action="store_true")
        if name in {"monitor", "handoff"}:
            p.add_argument("--monitor-seconds", type=float, default=0.0)
            p.add_argument("--monitor-interval", type=float, default=60.0)
        if name == "pwsh-control":
            p.add_argument("--pipe", default="")
            p.add_argument("--pid", type=int)
            p.add_argument("--op", choices=("status", "read", "write", "keys"), default="status")
            p.add_argument("--text", default="")
            p.add_argument("--max-lines", type=int, default=120)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "snapshot":
        _print(terminal_snapshot(hwnds=args.hwnd, include_text=args.include_text), json_mode=args.json)
        return 0
    if args.command == "inventory":
        _print(terminal_inventory(include_text=args.include_text), json_mode=args.json)
        return 0
    if args.command == "close-tab":
        if args.hwnd is None:
            raise SystemExit("--hwnd is required for close-tab")
        payload = guarded_close_tab(
            hwnd=args.hwnd,
            require_text=args.require_text,
            forbid_text=args.forbid_text,
            dry_run=args.dry_run,
            confirm=args.confirm_close_tab,
            allow_managed_loop=args.allow_managed_loop,
        )
        _print(payload, json_mode=args.json)
        return 0 if payload.get("status") in {"ok", "dry_run"} else 2
    if args.command == "pwsh-control":
        payload = powershell_control(
            pipe=args.pipe or None,
            pid=args.pid,
            op=args.op,
            text=args.text,
            max_lines=args.max_lines,
        )
        _print(payload, json_mode=args.json)
        return 0 if payload.get("status") == "ok" else 2
    if args.command == "discover":
        candidates = score_candidates(
            discover_for_selectors(args),
            provider=args.provider,
            session_id=args.session_id,
            managed_session_id=args.managed_session_id,
            project=args.project,
            title=args.title,
            match_text=args.match_text,
            hwnd=args.hwnd,
            process_pid=args.process_pid,
            include_non_interactive=args.include_non_interactive,
            exclude_session_ids=_excluded_current_session(args),
        )
        _print(
            {"status": "ok", "candidates": _candidate_dicts(candidates, limit=args.limit), "total": len(candidates)},
            json_mode=args.json,
        )
        return 0

    if args.command == "attach-loop":
        payload = launch_attach_loop(
            session_id=args.session_id,
            hwnd=args.hwnd or 0,
            target_pid=args.process_pid or 0,
            provider=args.provider or "claude",
            period=args.period,
            max_seconds=args.max_seconds,
            dry_run=args.dry_run,
        )
        _print(payload, json_mode=args.json)
        return 0 if payload.get("status") in {"launched", "dry_run"} else 2

    candidate = _select_one(args)
    if args.command == "inspect":
        _print({"status": "ok", "candidate": asdict(candidate), "inspection": inspect_candidate(candidate)}, json_mode=args.json)
        return 0
    if args.command in {"resume", "resume-loop"}:
        payload = launch_resume(
            candidate,
            loop=args.command == "resume-loop",
            period=args.period,
            max_seconds=args.max_seconds,
            dry_run=args.dry_run,
            visible_terminal=args.visible_terminal,
            terminal_window=args.terminal_window,
        )
        payload["candidate"] = asdict(candidate)
        _print(payload, json_mode=args.json)
        return 0
    if args.command == "close-original":
        payload = close_original(
            candidate,
            confirm=args.confirm_close_original or args.close_original,
            force_kill=args.force_kill_original,
            allow_focus_fallback=args.allow_focus_fallback,
        )
        payload["candidate"] = asdict(candidate)
        _print(payload, json_mode=args.json)
        return 0 if payload.get("status") not in {"error", "refused"} else 2
    if args.command == "monitor":
        payload = monitor(candidate, seconds=args.monitor_seconds, interval=args.monitor_interval)
        payload["candidate"] = asdict(candidate)
        _print(payload, json_mode=args.json)
        return 0 if payload.get("status") == "ok" else 2
    if args.command == "handoff":
        payload: dict[str, Any] = {"status": "ok", "candidate": asdict(candidate), "steps": []}
        launch = launch_resume(
            candidate,
            loop=True,
            period=args.period,
            max_seconds=args.max_seconds,
            dry_run=args.dry_run,
            visible_terminal=args.visible_terminal,
            terminal_window=args.terminal_window,
        )
        payload["steps"].append({"resume_loop": launch})
        if args.monitor_seconds:
            payload["steps"].append({"monitor": monitor(candidate, seconds=args.monitor_seconds, interval=args.monitor_interval)})
        if args.close_original:
            close = close_original(
                candidate,
                confirm=args.confirm_close_original,
                force_kill=args.force_kill_original,
                allow_focus_fallback=args.allow_focus_fallback,
            )
            payload["steps"].append({"close_original": close})
            if close.get("status") in {"error", "refused"}:
                payload["status"] = "error"
        _print(payload, json_mode=args.json)
        return 0 if payload.get("status") == "ok" else 2
    raise SystemExit(f"unknown command {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
