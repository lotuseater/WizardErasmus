"""Thin bridge to DAB (desktop-automation bridge) for the idle watch loop.

Keeping this separate from ``idle_watch_loop`` means pytest does not need
DAB installed to run the unit suite — ``_build_dab_pair`` only imports this
module when ``--mode dab`` is selected.

DAB lives at ``src/automation/python/dab.py`` and is invoked as a CLI that
emits one JSON object per call (see ``src/mcp/wizard_mcp_server.py:run_dab``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, Optional

from ai_wrappers import managed_terminal
from ai_wrappers.terminal_semantics import classify_managed_terminal_state, current_prompt_region

_DEFAULT_DAB_SCRIPT = os.path.normpath(
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "src",
        "automation",
        "python",
        "dab.py",
    )
)


def _text_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _text_tracking_updates(session: dict, text: str, source: str, **extra: object) -> dict[str, object]:
    now = time.time()
    preview = text[-400:]
    fingerprint = _text_fingerprint(text)
    previous_hash = str(session.get("last_text_hash") or "")
    previous_preview = str(session.get("last_text_preview") or "")
    if previous_hash:
        changed = previous_hash != fingerprint
    elif previous_preview:
        changed = previous_preview != preview
    else:
        changed = True
    changed_at = (
        now
        if changed
        else float(session.get("last_text_changed_at") or session.get("updated_at") or session.get("created_at") or now)
    )
    return {
        "last_text_source": source,
        "last_text_hash": fingerprint,
        "last_text_preview": preview,
        "last_text_changed_at": changed_at,
        **extra,
    }


def _dab_script() -> str:
    return os.environ.get("DAB_SCRIPT", _DEFAULT_DAB_SCRIPT)


def run_dab(*args, timeout: float = 30.0) -> Dict:
    """Invoke DAB and return the parsed JSON result.

    Mirrors the behaviour of ``src/mcp/wizard_mcp_server.py:run_dab`` but
    without pulling that module's side effects (tool registry, MCP server
    startup, etc.).
    """
    cmd = [sys.executable, _dab_script(), *[str(a) for a in args]]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"status": "error", "msg": f"DAB command timed out after {timeout}s"}
    except Exception as exc:  # pragma: no cover - environment specific
        return {"status": "error", "msg": str(exc)}

    stdout = result.stdout.decode("utf-8", errors="replace").strip()
    stderr = result.stderr.decode("utf-8", errors="replace").strip()
    if stdout:
        try:
            return json.loads(stdout)
        except json.JSONDecodeError:
            return {"status": "ok", "raw_output": stdout}
    if stderr:
        return {"status": "error", "msg": stderr}
    return {"status": "ok"}


def dab_find_window(title_regex: str) -> Dict:
    return run_dab("find_window", title_regex)


def dab_ocr(hwnd: int) -> Dict:
    return run_dab("ocr", hwnd, timeout=60)


def dab_tree(hwnd: int, max_depth: int = 3) -> Dict:
    return run_dab("tree", hwnd, max_depth, timeout=60)


def dab_post_text(hwnd: int, text: str) -> Dict:
    return run_dab("post_text", hwnd, text)


def dab_post_keys(hwnd: int, keys: str) -> Dict:
    return run_dab("post_keys", hwnd, keys)


def dab_console_text(pid: int, text: str) -> Dict:
    return run_dab("console_text", pid, text, timeout=3)


def dab_console_keys(pid: int, keys: str) -> Dict:
    return run_dab("console_keys", pid, keys, timeout=3)


def dab_console_read(pid: int, max_lines: int = 120) -> Dict:
    return run_dab("console_read", pid, max_lines, timeout=5)


def dab_focus(hwnd: int) -> Dict:
    return run_dab("focus", hwnd)


def dab_type_text(hwnd: int, text: str) -> Dict:
    return run_dab("type_text", hwnd, text)


def dab_send_keys(hwnd: int, keys: str) -> Dict:
    return run_dab("send_keys", hwnd, keys)


# Audit doc `docs/wizard/AUDIT_DAB_LOOP_TEAMAPP_2026-04-28.md` §1.3:
# "Symbolic shortcut by name — Raw vkey codes (`{F7} = 0x76`) — no
# 'clear_line' / 'reverse_search' / 'history_menu' abstractions."
# Map provides a stable name → DAB send_keys string mapping. Skill
# authors call `dab_send_keyboard_shortcut(hwnd, "clear_line")` instead
# of memorising the raw key sequence.
KEYBOARD_SHORTCUT_BY_NAME: dict[str, str] = {
    # Edit-line basics
    "clear_line": "^u",                 # Ctrl+U — kill line backward (POSIX/PSReadLine)
    "clear_line_forward": "^k",         # Ctrl+K — kill line forward
    "delete_word_back": "^{BS}",        # Ctrl+Backspace
    "delete_word_forward": "^{DEL}",    # Ctrl+Delete
    "select_all": "^a",                 # Ctrl+A
    "copy": "^c",                       # Ctrl+C — note: also SIGINT in REPLs
    "paste": "^v",                      # Ctrl+V
    "cut": "^x",                        # Ctrl+X
    "undo": "^z",                       # Ctrl+Z
    "redo": "^y",                       # Ctrl+Y
    # History / search
    "reverse_search": "^r",             # Ctrl+R — incremental reverse search
    "forward_search": "^s",             # Ctrl+S
    "history_menu": "{F7}",             # F7 — Windows console history popup
    "history_prev": "{UP}",
    "history_next": "{DOWN}",
    # Navigation
    "line_start": "{HOME}",
    "line_end": "{END}",
    "page_up": "{PGUP}",
    "page_down": "{PGDN}",
    "tab_complete": "{TAB}",
    "exit_plan_mode": "+{TAB}",         # Shift+Tab — Claude Code plan-mode exit
    # Cancel / interrupt
    "cancel": "{ESC}",
    "interrupt": "^c",                  # Ctrl+C — REPL interrupt
    "eof": "^d",                        # Ctrl+D — POSIX EOF
    # Submit
    "submit": "{ENTER}",
    "newline": "+{ENTER}",              # Shift+Enter — newline-without-submit in many REPLs
}


def dab_send_keyboard_shortcut(hwnd: int, name: str) -> Dict:
    """Send a named keyboard shortcut to a window via DAB.

    Resolves the symbolic name through `KEYBOARD_SHORTCUT_BY_NAME` and
    delegates to `dab_send_keys`. Returns a structured error when the
    name is unknown so the caller's tool wrapper can surface it instead
    of typing garbage into the target.
    """
    keys = KEYBOARD_SHORTCUT_BY_NAME.get((name or "").strip().lower())
    if not keys:
        return {
            "status": "error",
            "error": "unknown_shortcut",
            "message": f"unknown shortcut name: {name!r}",
            "known": sorted(KEYBOARD_SHORTCUT_BY_NAME.keys()),
        }
    return dab_send_keys(hwnd, keys)


def dab_screenshot(hwnd: int, path: str) -> Dict:
    return run_dab("screenshot", hwnd, path, timeout=60)


def _extract_longest_uia_text(node: object) -> str:
    if not isinstance(node, dict):
        return ""
    best = ""
    name = node.get("name")
    if isinstance(name, str) and len(name.strip()) > len(best.strip()):
        best = name
    children = node.get("children")
    if isinstance(children, list):
        for child in children:
            child_best = _extract_longest_uia_text(child)
            if len(child_best.strip()) > len(best.strip()):
                best = child_best
    return best


def dab_read_window_text(hwnd: int) -> Optional[str]:
    """Prefer a UIA-exposed text surface, fall back to OCR elsewhere.

    Windows Terminal often exposes the visible buffer as one large ``Static``
    text node, which is faster and more reliable than OCR. When that surface
    is absent, callers should fall back to OCR.
    """
    result = dab_tree(hwnd)
    tree = result.get("tree")
    text = _extract_longest_uia_text(tree)
    text = text.strip()
    return text or None


def _is_generic_terminal_chrome_text(text: str) -> bool:
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return True
    lower = "\n".join(lines).lower()
    terminal_markers = (
        "codex",
        "claude",
        "gpt-",
        "›",
        ">",
        "working",
        "implement this plan",
        "plan mode",
        "permission",
    )
    if any(marker in lower for marker in terminal_markers):
        return False
    generic = {
        "text area",
        "система",
        "згорнути",
        "розгорнути",
        "закрити",
        "перемістити вгору",
        "перемістити вниз",
        "move up",
        "move down",
    }
    generic_count = sum(1 for line in lines if line.lower() in generic)
    return generic_count > 0 and generic_count >= max(1, len(lines) // 2)


def build_dab_observer(hwnd: int) -> Callable[[], str]:
    """Read the target window text; prefer UIA, fall back to OCR."""

    def observer() -> str:
        text = dab_read_window_text(hwnd)
        if text and not _is_generic_terminal_chrome_text(text):
            return text
        result = dab_ocr(hwnd)
        if result.get("status") != "ok":
            # Treat transient OCR failures as "no change" so the loop does not
            # mistake them for activity and reset the ladder.
            return f"__OCR_ERROR__:{result.get('msg', 'unknown')}"
        text = result.get("text")
        if text is None:
            text = json.dumps(result.get("lines") or [], ensure_ascii=False)
        return str(text)

    return observer


def _inject_text_with_fallback(
    hwnd: int,
    text: str,
    *,
    observer: Optional[Callable[[], str]] = None,
    console_pid: int | None = None,
    allow_focus_fallback: bool = False,
    allow_window_message_fallback: bool = True,
) -> str:
    for pid in _candidate_console_pids(console_pid):
        pipe = _native_pwsh_pipe_for_pid(pid)
        if not pipe:
            continue
        if _native_pwsh_write_submit(pipe, text):
            return "native_pwsh_success"
    for pid in _candidate_console_pids(console_pid):
        text_result = dab_console_text(pid, text)
        if not _console_write_ok(text_result):
            continue
        time.sleep(0.1)
        carriage_result = dab_console_text(pid, "\r")
        if not _console_write_ok(carriage_result):
            continue
        time.sleep(0.05)
        enter_result = dab_console_keys(pid, "{ENTER}")
        if _console_write_ok(enter_result):
            return "console_success"
    if not allow_window_message_fallback:
        return "background_failed_no_focus"
    before = observer() if observer is not None else None
    dab_post_text(hwnd, text)
    time.sleep(0.1)
    dab_post_keys(hwnd, "{ENTER}")
    if _background_change_verified(observer, before) and not _observer_prompt_contains(observer, text):
        return "background_success"
    return "background_failed_no_focus"


def _press_keys_with_fallback(
    hwnd: int,
    keys: str,
    *,
    observer: Optional[Callable[[], str]] = None,
    console_pid: int | None = None,
    allow_focus_fallback: bool = False,
    allow_window_message_fallback: bool = True,
) -> str:
    for pid in _candidate_console_pids(console_pid):
        before = observer() if observer is not None else None
        key_result = dab_console_keys(pid, keys)
        if _console_write_ok(key_result) and (
            observer is None or _background_change_verified(observer, before)
        ):
            return "console_success"
    if not allow_window_message_fallback:
        return "background_failed_no_focus"
    before = observer() if observer is not None else None
    dab_post_keys(hwnd, keys)
    if _background_change_verified(observer, before):
        return "background_success"
    return ""


def _background_change_verified(
    observer: Optional[Callable[[], str]],
    before: Optional[str],
    *,
    attempts: int = 3,
    delay: float = 0.2,
) -> bool:
    if observer is None or before is None:
        return False
    for _ in range(max(1, attempts)):
        time.sleep(delay)
        after = observer()
        if after != before:
            return True
    return False


def _console_write_ok(result: Dict) -> bool:
    if result.get("status") != "ok":
        return False
    written = result.get("written")
    if written is None:
        return True
    try:
        return int(written) > 0
    except (TypeError, ValueError):
        return True


_CONSOLE_PROMPT_ROW = re.compile(r"^\s*(?:[│|]\s*)?[›>❯]\s*(?P<content>.*?)(?:\s*[│|])?\s*$")
_CONSOLE_SUBMITTED_AFTER_PROMPT_MARKER = re.compile(
    r"(?:^|\n)\s*(?:[•◦·]\s+(?:Working|Running|Architecting|Thinking)\b|(?:Working|Running|Architecting|Thinking)(?:[.…]+)?|esc\s+to\s+interrupt)\s*(?=\n|$)",
    re.IGNORECASE,
)


def _visible_prompt_text_contains(visible_text: str, queued_text: str) -> bool:
    value = (queued_text or "").strip()
    if not value:
        return False
    visible = (visible_text or "").strip()
    if value in visible:
        return True
    normalized_visible = re.sub(r"\s+", " ", visible).strip()
    normalized_value = re.sub(r"\s+", " ", value).strip()
    if normalized_value and normalized_value in normalized_visible:
        return True
    compact_visible = re.sub(r"\s+", "", visible)
    compact_value = re.sub(r"\s+", "", value)
    return bool(compact_value and compact_value in compact_visible)


def _active_prompt_region_contains_text(region: str, text: str) -> bool:
    value = (text or "").strip()
    if not value:
        return False
    lines = (region or "").splitlines()
    for index in range(len(lines) - 1, -1, -1):
        match = _CONSOLE_PROMPT_ROW.match(lines[index].strip())
        if not match:
            continue
        content = match.group("content").strip()
        after = "\n".join(lines[index + 1 :])
        if _CONSOLE_SUBMITTED_AFTER_PROMPT_MARKER.search(after):
            return False
        visible_prompt = "\n".join([content, *lines[index + 1 :]]).strip()
        return _visible_prompt_text_contains(visible_prompt, value)
    return False


def _observer_prompt_contains(observer: Optional[Callable[[], str]], text: str) -> bool:
    if observer is None:
        return True
    try:
        snapshot = observer()
    except Exception:
        return True
    return _native_pwsh_snapshot_prompt_contains(str(snapshot or ""), text)


def _console_read_text(console_pid: int | None) -> tuple[str, int] | None:
    for pid in _candidate_console_pids(console_pid):
        result = dab_console_read(pid)
        if result.get("status") != "ok":
            continue
        text = str(result.get("text") or "").strip()
        if text:
            return text, pid
    return None


def _direct_child_processes(pid: int) -> list[dict]:
    if not pid or os.name != "nt":
        return []
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                (
                    "Get-CimInstance Win32_Process "
                    f"-Filter \"ParentProcessId={int(pid)}\" | "
                    "Select-Object ProcessId,ParentProcessId,Name,CommandLine | "
                    "ConvertTo-Json -Depth 3"
                ),
            ],
            capture_output=True,
            timeout=3,
            text=True,
        )
    except Exception:
        return []
    if result.returncode != 0 or not result.stdout.strip():
        return []
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return []
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        return []
    return [dict(row) for row in payload if isinstance(row, dict) and row.get("ProcessId")]


def _candidate_console_pids(root_pid: int | None) -> list[int]:
    if not root_pid:
        return []
    root = int(root_pid)
    candidates: list[int] = [root]
    seen = {root}
    queue = [root]
    while queue:
        parent = queue.pop(0)
        for child in _direct_child_processes(parent):
            try:
                child_pid = int(child.get("ProcessId") or 0)
            except (TypeError, ValueError):
                continue
            if not child_pid or child_pid in seen:
                continue
            seen.add(child_pid)
            queue.append(child_pid)
            name = str(child.get("Name") or "").lower()
            command_line = str(child.get("CommandLine") or "").lower()
            if name in {"cmd.exe", "pwsh.exe", "powershell.exe"} and (
                "codex" in command_line
                or "claude" in command_line
                or "wizard_managed_terminal_session_id" in command_line
            ):
                candidates.append(child_pid)
    return candidates


def _native_pwsh_pipe_for_pid(pid: int | None) -> str:
    """Resolve a wizard pwsh pipe name from PID via the canonical client.

    Migrated 2026-04-28 from the legacy `pwsh_control` adapter (audit
    §4.1 recommendation A) to `wizard_pwsh_client.list_sessions()`.
    """
    if not pid:
        return ""
    try:
        from ai_wrappers.wizard_pwsh_client import list_sessions
    except Exception:
        return ""
    try:
        for session in list_sessions():
            if int(getattr(session, "pid", 0) or 0) == int(pid):
                return str(getattr(session, "pipe_name", "") or "")
    except (TypeError, ValueError):
        return ""
    return ""


def _native_pwsh_pipe_for_session(session: dict) -> str:
    explicit = str(session.get("loop_target_pwsh_pipe") or "").strip()
    if explicit:
        return explicit
    for key in ("loop_target_pwsh_pid", "last_console_read_pid", "process_pid"):
        try:
            pid = int(session.get(key) or 0)
        except (TypeError, ValueError):
            pid = 0
        pipe = _native_pwsh_pipe_for_pid(pid)
        if pipe:
            return pipe
    return ""


def _native_pwsh_text_from_response(result: Dict) -> str:
    text = result.get("text")
    if isinstance(text, str):
        return text
    lines = result.get("lines")
    if isinstance(lines, list):
        rendered: list[str] = []
        for line in lines:
            if isinstance(line, dict):
                rendered.append(str(line.get("text") or ""))
            else:
                rendered.append(str(line))
        return "\n".join(rendered)
    return ""


def _native_pwsh_write(pipe: str, text: str, *, submit: bool) -> Dict:
    try:
        from ai_wrappers.wizard_pwsh_client import WizardPwshClient, WizardPwshError
    except Exception as exc:
        return {"status": "error", "error": "import_failed", "message": str(exc)}
    try:
        client = WizardPwshClient(pipe_name=pipe, connect_timeout_ms=3000)
        resp = client.write(text, submit=submit)
    except WizardPwshError as exc:
        return {"status": "error", "error": "transport", "message": str(exc)}
    except Exception as exc:
        return {"status": "error", "error": "client_failure", "message": str(exc)}
    return resp if isinstance(resp, dict) else {"status": "ok", "result": resp}


def _native_pwsh_write_submit(pipe: str, text: str) -> bool:
    result = _native_pwsh_write(pipe, text, submit=True)
    if not _console_write_ok(result):
        return False
    time.sleep(0.15)
    return _native_pwsh_verify_submitted_or_submit_queued(pipe, text)


def _native_pwsh_submit_prompt(pipe: str) -> Dict:
    result = _native_pwsh_write(pipe, "", submit=True)
    if _console_write_ok(result):
        return result
    return _native_pwsh_write(pipe, "\r", submit=False)


def _native_pwsh_prompt_still_contains(pipe: str, text: str) -> bool:
    value = (text or "").strip()
    if not value:
        return False
    result = _native_pwsh_read(pipe)
    if not _console_write_ok(result):
        return False
    snapshot = result.get("text")
    if not isinstance(snapshot, str):
        snapshot = _native_pwsh_text_from_response(result)
    return _native_pwsh_snapshot_prompt_contains(snapshot or "", value)


def _native_pwsh_snapshot_prompt_contains(snapshot: str, text: str) -> bool:
    value = (text or "").strip()
    if not value:
        return False
    return _active_prompt_region_contains_text(current_prompt_region(snapshot), value)


def _native_pwsh_prompt_visible(pipe: str) -> bool:
    result = _native_pwsh_read(pipe)
    if not _console_write_ok(result):
        return False
    snapshot = result.get("text")
    if not isinstance(snapshot, str):
        snapshot = _native_pwsh_text_from_response(result)
    region = current_prompt_region(snapshot or "")
    if _CONSOLE_SUBMITTED_AFTER_PROMPT_MARKER.search(region):
        return False
    return bool(re.search(r"(?:^|\n)\s*[›>](?:\s+\S|\s*$)", region))


def _native_pwsh_verify_submitted_or_submit_queued(pipe: str, text: str) -> bool:
    for _ in range(8):
        result = _native_pwsh_read(pipe)
        if not _console_write_ok(result):
            time.sleep(0.15)
            continue
        snapshot = result.get("text")
        if not isinstance(snapshot, str):
            snapshot = _native_pwsh_text_from_response(result)
        if _native_pwsh_snapshot_prompt_contains(snapshot or "", text):
            enter_result = _native_pwsh_submit_prompt(pipe)
            if not _console_write_ok(enter_result):
                return False
            for _ in range(8):
                time.sleep(0.15)
                if not _native_pwsh_prompt_still_contains(pipe, text):
                    return True
            return False
        region = current_prompt_region(snapshot or "")
        working = _CONSOLE_SUBMITTED_AFTER_PROMPT_MARKER.search(region)
        prompt_visible = bool(re.search(r"(?:^|\n)\s*[›>](?:\s+\S|\s*$)", region)) and not working
        if not prompt_visible:
            return True
        time.sleep(0.15)
    return False


def _native_pwsh_read(pipe: str) -> Dict:
    try:
        from ai_wrappers.wizard_pwsh_client import WizardPwshClient, WizardPwshError
    except Exception as exc:
        return {"status": "error", "error": "import_failed", "message": str(exc)}
    try:
        client = WizardPwshClient(pipe_name=pipe, connect_timeout_ms=3000)
        if hasattr(client, "read_structured"):
            try:
                resp = client.read_structured(max_lines=120)
                if isinstance(resp, dict) and resp.get("status") == "error":
                    resp = client.read(max_lines=120)
            except Exception:
                resp = client.read(max_lines=120)
        else:
            resp = client.read(max_lines=120)
    except WizardPwshError as exc:
        return {"status": "error", "error": "transport", "message": str(exc)}
    except Exception as exc:
        return {"status": "error", "error": "client_failure", "message": str(exc)}
    return resp if isinstance(resp, dict) else {"status": "ok", "result": resp}


def _native_pwsh_active_prompt(pipe: str) -> str:
    result = _native_pwsh_read(pipe)
    if not _console_write_ok(result):
        return ""
    snapshot = result.get("text")
    if not isinstance(snapshot, str):
        snapshot = _native_pwsh_text_from_response(result)
    return current_prompt_region(snapshot or "")


def build_dab_injector(
    hwnd: int,
    *,
    observer: Optional[Callable[[], str]] = None,
    allow_focus_fallback: bool = False,
    session_id: str = "",
) -> Callable[[str], None]:
    """Try no-focus injection only.

    Focus-stealing fallback is deliberately disabled for managed loop
    sessions: Windows Terminal focus is a window-level operation and cannot be
    trusted to target the intended tab.
    """

    def injector(text: str) -> None:
        session = managed_terminal.load_session(session_id) if session_id else None
        if session:
            pipe = _native_pwsh_pipe_for_session(session)
            if pipe:
                if _native_pwsh_write_submit(pipe, text):
                    managed_terminal.update_session(
                        session_id,
                        last_delivery_mode="native_pwsh_success",
                        last_no_focus_failure="",
                    )
                    return
        console_pid = 0
        if session:
            console_pid = int(
                session.get("last_console_read_pid")
                or session.get("process_pid")
                or 0
            )
        delivery_mode = _inject_text_with_fallback(
            hwnd,
            text,
            observer=observer,
            console_pid=console_pid or None,
            allow_focus_fallback=allow_focus_fallback,
            allow_window_message_fallback=not bool(session_id),
        )
        if session_id:
            managed_terminal.update_session(
                session_id,
                last_delivery_mode=delivery_mode,
                last_no_focus_failure=delivery_mode if delivery_mode == "background_failed_no_focus" else "",
            )

    return injector


def build_dab_press_keys(
    hwnd: int,
    *,
    observer: Optional[Callable[[], str]] = None,
    allow_focus_fallback: bool = False,
    session_id: str = "",
) -> Callable[[str], None]:
    """Try no-focus keys only."""

    def press(keys: str) -> None:
        session = managed_terminal.load_session(session_id) if session_id else None
        if session:
            pipe = _native_pwsh_pipe_for_session(session)
            if pipe:
                normalized = (keys or "").strip().lower()
                payload = ""
                if normalized in {"{enter}", "enter"}:
                    payload = ""
                elif normalized in {"ctrl+u", "^u"}:
                    payload = "\x15"
                elif normalized in {"^c", "ctrl+c"}:
                    payload = "\x03"
                elif normalized in {"{down}", "down"}:
                    payload = "\x1b[B"
                elif normalized in {"{up}", "up"}:
                    payload = "\x1b[A"
                if payload:
                    verify_prompt_change = normalized in {"{enter}", "enter", "ctrl+u", "^u"}
                    before_prompt = _native_pwsh_active_prompt(pipe) if verify_prompt_change else ""
                    result = (
                        _native_pwsh_submit_prompt(pipe)
                        if normalized in {"{enter}", "enter"}
                        else _native_pwsh_write(pipe, payload, submit=False)
                    )
                    ok = _console_write_ok(result)
                    if ok and verify_prompt_change:
                        ok = False
                        for _ in range(8):
                            time.sleep(0.15)
                            if _native_pwsh_active_prompt(pipe).strip() != before_prompt.strip():
                                ok = True
                                break
                    if ok:
                        managed_terminal.update_session(
                            session_id,
                            last_delivery_mode="native_pwsh_success",
                            last_no_focus_failure="",
                        )
                        return
        console_pid = 0
        if session:
            console_pid = int(
                session.get("last_console_read_pid")
                or session.get("process_pid")
                or 0
            )
        delivery_mode = _press_keys_with_fallback(
            hwnd,
            keys,
            observer=observer,
            console_pid=console_pid or None,
            allow_focus_fallback=allow_focus_fallback,
            allow_window_message_fallback=True,
        )
        if session_id:
            managed_terminal.update_session(
                session_id,
                last_delivery_mode=delivery_mode,
                last_no_focus_failure=delivery_mode if delivery_mode == "background_failed_no_focus" else "",
            )

    return press


def terminal_list_managed(provider: str = "") -> dict:
    return {
        "status": "ok",
        "sessions": managed_terminal.list_sessions(provider),
    }


def terminal_resolve(
    *,
    session_id: str = "",
    hwnd: int | None = None,
    title_regex: str = "",
    provider: str = "",
) -> dict:
    session = managed_terminal.resolve_session(
        session_id=session_id,
        hwnd=hwnd,
        title_regex=title_regex,
        provider=provider,
    )
    if session is None:
        return {"status": "error", "msg": "managed terminal session not found"}
    return {"status": "ok", "session": session}


def terminal_read_text(
    *,
    session_id: str = "",
    hwnd: int | None = None,
    title_regex: str = "",
    provider: str = "",
) -> dict:
    resolved = terminal_resolve(
        session_id=session_id,
        hwnd=hwnd,
        title_regex=title_regex,
        provider=provider,
    )
    if resolved.get("status") != "ok":
        return resolved
    session = dict(resolved["session"])
    target_hwnd = session.get("hwnd")
    if target_hwnd is None:
        return {"status": "error", "msg": "managed terminal session has no hwnd", "session": session}
    pipe = _native_pwsh_pipe_for_session(session)
    if pipe:
        native_result = _native_pwsh_read(pipe)
        if _console_write_ok(native_result):
            text = _native_pwsh_text_from_response(native_result).strip()
            if text:
                managed_terminal.update_session(
                    str(session["session_id"]),
                    **_text_tracking_updates(session, text, "wizard_pwsh"),
                )
                return {
                    "status": "ok",
                    "session": managed_terminal.load_session(str(session["session_id"])) or session,
                    "text": text,
                    "source": "wizard_pwsh",
                }
    console_text = _console_read_text(int(session.get("process_pid") or 0))
    if console_text is not None:
        text, console_pid = console_text
        managed_terminal.update_session(
            str(session["session_id"]),
            **_text_tracking_updates(
                session,
                text,
                "console",
                last_console_read_pid=console_pid,
            ),
        )
        return {
            "status": "ok",
            "session": managed_terminal.load_session(str(session["session_id"])) or session,
            "text": text,
            "source": "console",
        }
    text = dab_read_window_text(int(target_hwnd))
    source = "uia"
    if not text or _is_generic_terminal_chrome_text(text):
        source = "ocr"
        result = dab_ocr(int(target_hwnd))
        if result.get("status") != "ok":
            return {"status": "error", "msg": result.get("msg", "ocr failed"), "session": session}
        text = str(result.get("text") or json.dumps(result.get("lines") or [], ensure_ascii=False))
    managed_terminal.update_session(
        str(session["session_id"]),
        **_text_tracking_updates(session, text, source),
    )
    return {"status": "ok", "session": managed_terminal.load_session(str(session["session_id"])) or session, "text": text, "source": source}


def terminal_write_input(
    text: str,
    *,
    session_id: str = "",
    hwnd: int | None = None,
    title_regex: str = "",
    provider: str = "",
) -> dict:
    resolved = terminal_resolve(
        session_id=session_id,
        hwnd=hwnd,
        title_regex=title_regex,
        provider=provider,
    )
    if resolved.get("status") != "ok":
        return resolved
    session = dict(resolved["session"])
    target_hwnd = session.get("hwnd")
    if target_hwnd is None:
        return {"status": "error", "msg": "managed terminal session has no hwnd", "session": session}
    pipe = _native_pwsh_pipe_for_session(session)
    if pipe:
        if _native_pwsh_write_submit(pipe, text):
            managed_terminal.update_session(
                str(session["session_id"]),
                last_delivery_mode="native_pwsh_success",
                last_no_focus_failure="",
            )
            return {
                "status": "ok",
                "delivery_mode": "native_pwsh_success",
                "session": managed_terminal.load_session(str(session["session_id"])) or session,
            }
    observer = build_dab_observer(int(target_hwnd))
    delivery_mode = _inject_text_with_fallback(
        int(target_hwnd),
        text,
        observer=observer,
        console_pid=int(session.get("process_pid") or 0) or None,
        allow_window_message_fallback=False,
    )
    managed_terminal.update_session(
        str(session["session_id"]),
        last_delivery_mode=delivery_mode,
        last_no_focus_failure=delivery_mode if delivery_mode == "background_failed_no_focus" else "",
    )
    return {"status": "ok", "delivery_mode": delivery_mode, "session": managed_terminal.load_session(str(session["session_id"])) or session}


def terminal_send_keys(
    keys: str,
    *,
    session_id: str = "",
    hwnd: int | None = None,
    title_regex: str = "",
    provider: str = "",
) -> dict:
    resolved = terminal_resolve(
        session_id=session_id,
        hwnd=hwnd,
        title_regex=title_regex,
        provider=provider,
    )
    if resolved.get("status") != "ok":
        return resolved
    session = dict(resolved["session"])
    target_hwnd = session.get("hwnd")
    if target_hwnd is None:
        return {"status": "error", "msg": "managed terminal session has no hwnd", "session": session}
    pipe = _native_pwsh_pipe_for_session(session)
    if pipe:
        normalized = (keys or "").strip().lower()
        payload = ""
        if normalized in {"{enter}", "enter"}:
            payload = ""
        elif normalized in {"ctrl+u", "^u"}:
            payload = "\x15"
        elif normalized in {"^c", "ctrl+c"}:
            payload = "\x03"
        elif normalized in {"{down}", "down"}:
            payload = "\x1b[B"
        elif normalized in {"{up}", "up"}:
            payload = "\x1b[A"
        if payload or normalized in {"{enter}", "enter"}:
            result = (
                _native_pwsh_submit_prompt(pipe)
                if normalized in {"{enter}", "enter"}
                else _native_pwsh_write(pipe, payload, submit=False)
            )
            if _console_write_ok(result):
                managed_terminal.update_session(
                    str(session["session_id"]),
                    last_delivery_mode="native_pwsh_success",
                    last_no_focus_failure="",
                )
                return {
                    "status": "ok",
                    "delivery_mode": "native_pwsh_success",
                    "session": managed_terminal.load_session(str(session["session_id"])) or session,
                }
    observer = build_dab_observer(int(target_hwnd))
    delivery_mode = _press_keys_with_fallback(
        int(target_hwnd),
        keys,
        observer=observer,
        console_pid=int(session.get("process_pid") or 0) or None,
        allow_window_message_fallback=True,
    )
    managed_terminal.update_session(
        str(session["session_id"]),
        last_delivery_mode=delivery_mode,
        last_no_focus_failure=delivery_mode if delivery_mode == "background_failed_no_focus" else "",
    )
    return {"status": "ok", "delivery_mode": delivery_mode, "session": managed_terminal.load_session(str(session["session_id"])) or session}


def terminal_status(
    *,
    session_id: str = "",
    hwnd: int | None = None,
    title_regex: str = "",
    provider: str = "",
) -> dict:
    resolved = terminal_resolve(
        session_id=session_id,
        hwnd=hwnd,
        title_regex=title_regex,
        provider=provider,
    )
    if resolved.get("status") != "ok":
        return resolved
    session = dict(resolved["session"])
    text_result = terminal_read_text(session_id=str(session["session_id"]))
    if text_result.get("status") == "ok":
        session = dict(text_result["session"])
        text = str(text_result.get("text") or "")
        semantic_state = classify_managed_terminal_state(
            str(session.get("provider") or ""),
            text,
        )
        managed_terminal.update_session(
            str(session["session_id"]),
            semantic_state=semantic_state,
        )
        session = managed_terminal.load_session(str(session["session_id"])) or session
        session["last_text_preview"] = text[-400:]
        session["semantic_state"] = semantic_state
    return {"status": "ok", "session": session}


def terminal_capture_checkpoint(
    label: str,
    *,
    artifact_dir: str,
    session_id: str = "",
    hwnd: int | None = None,
    title_regex: str = "",
    provider: str = "",
) -> dict:
    resolved = terminal_resolve(
        session_id=session_id,
        hwnd=hwnd,
        title_regex=title_regex,
        provider=provider,
    )
    if resolved.get("status") != "ok":
        return resolved
    session = dict(resolved["session"])
    target_hwnd = session.get("hwnd")
    if target_hwnd is None:
        return {"status": "error", "msg": "managed terminal session has no hwnd", "session": session}

    status = terminal_status(session_id=str(session["session_id"]))
    session = dict(status.get("session") or session)
    checkpoint_root = Path(artifact_dir)
    checkpoint_root.mkdir(parents=True, exist_ok=True)
    safe_label = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in (label or "checkpoint"))[:80] or "checkpoint"
    stem = f"{int(time.time() * 1000)}_{safe_label}"
    text_path = checkpoint_root / f"{stem}.txt"
    screenshot_path = checkpoint_root / f"{stem}.png"
    metadata_path = checkpoint_root / f"{stem}.json"

    preview = str(session.get("last_text_preview") or "")
    text_path.write_text(preview, encoding="utf-8")
    screenshot = dab_screenshot(int(target_hwnd), str(screenshot_path))
    metadata = {
        "label": label,
        "session_id": session.get("session_id"),
        "provider": session.get("provider"),
        "hwnd": int(target_hwnd),
        "semantic_state": session.get("semantic_state") or "",
        "last_delivery_mode": session.get("last_delivery_mode") or "",
        "last_no_focus_failure": session.get("last_no_focus_failure") or "",
        "last_text_source": session.get("last_text_source") or "",
        "text_path": str(text_path),
        "screenshot_path": str(screenshot_path) if screenshot.get("status") == "ok" else "",
        "screenshot_status": screenshot,
    }
    metadata_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    managed_terminal.update_session(
        str(session["session_id"]),
        last_checkpoint_label=label,
        last_checkpoint_path=str(metadata_path),
        last_text_snapshot_path=str(text_path),
        last_screenshot_path=str(screenshot_path) if screenshot.get("status") == "ok" else "",
    )
    latest = managed_terminal.load_session(str(session["session_id"])) or session
    latest["last_text_preview"] = preview
    return {
        "status": "ok",
        "session": latest,
        "checkpoint_path": str(metadata_path),
        "text_path": str(text_path),
        "screenshot_path": str(screenshot_path) if screenshot.get("status") == "ok" else "",
        "screenshot_status": screenshot,
    }
