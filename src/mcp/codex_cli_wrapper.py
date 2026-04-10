#!/usr/bin/env python3
"""
Codex CLI wrapper.

For normal CLI usage it forwards directly to the real Codex binary.
For `app-server` it proxies JSON-RPC over stdio and injects the Wizard
preflight block into `turn/start` and `turn/steer` text input.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


THREAD_CONTEXT_METHODS = {
    "thread/start",
    "thread/resume",
    "thread/fork",
}
TURN_METHODS = {
    "turn/start",
    "turn/steer",
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _extension_root() -> Path:
    return Path.home() / ".vscode" / "extensions"


def _log(message: str):
    print(f"[wizard-codex] {message}", file=sys.stderr, flush=True)


def resolve_real_codex_executable() -> Path:
    override = os.environ.get("WIZARD_CODEX_REAL_EXE")
    if override:
        return Path(override)

    ext_dir = _extension_root()
    if ext_dir.is_dir():
        candidates = sorted(
            ext_dir.glob("openai.chatgpt-*-win32-x64"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for candidate in candidates:
            exe = candidate / "bin" / "windows-x86_64" / "codex.exe"
            if exe.exists():
                return exe

    raise FileNotFoundError(
        f"codex.exe was not found under {ext_dir}. Reinstall or update the Codex VS Code extension."
    )


def _default_preflight_runner(
    *,
    prompt: str,
    cwd: str,
    session_id: str,
    file_hints: list[str],
) -> dict[str, Any]:
    import codex_preflight

    return codex_preflight.codex_preflight(
        prompt=prompt,
        cwd=cwd,
        session_id=session_id,
        file_hints=file_hints,
    )


def _extract_prompt_text(input_items: list[dict[str, Any]]) -> str:
    text_parts = []
    for item in input_items:
        if item.get("type") == "text":
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                text_parts.append(text.strip())
    return "\n\n".join(text_parts).strip()


def _is_absolute_path_hint(candidate: str) -> bool:
    if os.path.isabs(candidate):
        return True
    if len(candidate) >= 3 and candidate[1] == ":" and candidate[2] in {"\\", "/"}:
        return True
    return candidate.startswith("\\\\")


def _extract_file_hints(input_items: list[dict[str, Any]], cwd: str = "") -> list[str]:
    hints: list[str] = []
    for item in input_items:
        item_type = item.get("type")
        path = item.get("path")
        if item_type in {"localImage", "mention", "skill"} and isinstance(path, str) and path.strip():
            candidate = path.strip()
            if _is_absolute_path_hint(candidate):
                hints.append(candidate)
            elif cwd:
                joined = os.path.normpath(os.path.join(cwd, candidate))
                if _is_absolute_path_hint(joined):
                    hints.append(joined)
    deduped: list[str] = []
    seen = set()
    for hint in hints:
        if hint not in seen:
            seen.add(hint)
            deduped.append(hint)
    return deduped


def _shift_text_elements(text_elements: list[dict[str, Any]], byte_delta: int) -> list[dict[str, Any]]:
    shifted = copy.deepcopy(text_elements)
    for element in shifted:
        byte_range = element.get("byteRange")
        if not isinstance(byte_range, dict):
            continue
        start = byte_range.get("start")
        end = byte_range.get("end")
        if isinstance(start, int):
            byte_range["start"] = start + byte_delta
        if isinstance(end, int):
            byte_range["end"] = end + byte_delta
    return shifted


def inject_preflight_block(input_items: list[dict[str, Any]], block: str) -> list[dict[str, Any]]:
    if not block.strip():
        return input_items

    updated = copy.deepcopy(input_items)
    for item in updated:
        if item.get("type") != "text":
            continue
        original_text = item.get("text")
        if not isinstance(original_text, str):
            continue
        if "<codex-preflight>" in original_text:
            return input_items
        prefix = f"{block}\n\n" if original_text else block
        item["text"] = prefix + original_text
        if isinstance(item.get("text_elements"), list):
            byte_delta = len(prefix.encode("utf-8"))
            item["text_elements"] = _shift_text_elements(item["text_elements"], byte_delta)
        return updated
    return input_items


def should_run_preflight(prompt: str) -> bool:
    stripped = (prompt or "").strip()
    if not stripped:
        return False
    if stripped.startswith("/"):
        return False
    if "<codex-preflight>" in stripped:
        return False
    if os.environ.get("WIZARD_CODEX_DISABLE_PREFLIGHT") == "1":
        return False
    return True


@dataclass
class ProxyState:
    lock: threading.Lock = field(default_factory=threading.Lock)
    thread_cwds: dict[str, str] = field(default_factory=dict)
    pending_thread_requests: dict[str, dict[str, Any]] = field(default_factory=dict)

    def remember_pending_thread_request(self, request_id: Any, method: str, cwd: str):
        with self.lock:
            self.pending_thread_requests[str(request_id)] = {
                "method": method,
                "cwd": cwd,
                "created_at": time.time(),
            }

    def resolve_thread_cwd(self, thread_id: str) -> str:
        with self.lock:
            return self.thread_cwds.get(thread_id, "")

    def set_thread_cwd(self, thread_id: str, cwd: str):
        if not thread_id or not cwd:
            return
        with self.lock:
            self.thread_cwds[thread_id] = cwd

    def complete_pending_request(self, request_id: Any) -> dict[str, Any] | None:
        with self.lock:
            return self.pending_thread_requests.pop(str(request_id), None)


def _record_thread_context(state: ProxyState, thread_id: str | None, cwd: str | None):
    if thread_id and cwd:
        state.set_thread_cwd(thread_id, cwd)


def _update_state_from_server_message(message: dict[str, Any], state: ProxyState):
    if "result" in message and "id" in message and isinstance(message["result"], dict):
        result = message["result"]
        thread = result.get("thread")
        pending = state.complete_pending_request(message["id"])
        if isinstance(thread, dict):
            thread_id = thread.get("id")
            cwd = result.get("cwd") or thread.get("cwd")
            if not cwd and pending:
                cwd = pending.get("cwd", "")
            _record_thread_context(state, thread_id, cwd)
        return

    method = message.get("method")
    if method == "thread/started":
        params = message.get("params", {})
        if isinstance(params, dict) and isinstance(params.get("thread"), dict):
            thread = params["thread"]
            _record_thread_context(state, thread.get("id"), thread.get("cwd"))


def maybe_rewrite_client_request(
    message: dict[str, Any],
    state: ProxyState,
    preflight_runner: Callable[..., dict[str, Any]] = _default_preflight_runner,
) -> dict[str, Any]:
    method = message.get("method")
    params = message.get("params")
    if not isinstance(params, dict):
        return message

    if method in THREAD_CONTEXT_METHODS and "id" in message:
        requested_cwd = params.get("cwd")
        state.remember_pending_thread_request(
            message["id"],
            method,
            requested_cwd if isinstance(requested_cwd, str) else "",
        )
        return message

    if method not in TURN_METHODS:
        return message

    input_items = params.get("input")
    if not isinstance(input_items, list):
        return message

    thread_id = str(params.get("threadId") or "").strip()
    requested_cwd = params.get("cwd")
    cwd = requested_cwd if isinstance(requested_cwd, str) and requested_cwd.strip() else ""
    if not cwd and thread_id:
        cwd = state.resolve_thread_cwd(thread_id)

    prompt = _extract_prompt_text(input_items)
    if not should_run_preflight(prompt):
        if thread_id and cwd:
            state.set_thread_cwd(thread_id, cwd)
        return message

    try:
        result = preflight_runner(
            prompt=prompt,
            cwd=cwd,
            session_id=thread_id,
            file_hints=_extract_file_hints(input_items, cwd),
        )
    except Exception as exc:
        _log(f"preflight failed for {method}: {exc}")
        if thread_id and cwd:
            state.set_thread_cwd(thread_id, cwd)
        return message

    block = result.get("preflight_block", "")
    rewritten_input = inject_preflight_block(input_items, block)
    if rewritten_input == input_items:
        if thread_id and cwd:
            state.set_thread_cwd(thread_id, cwd)
        return message

    rewritten = copy.deepcopy(message)
    rewritten["params"]["input"] = rewritten_input
    if thread_id and cwd:
        state.set_thread_cwd(thread_id, cwd)
    return rewritten


def _forward_stream(stream_in, stream_out, prefix: str = ""):
    for line in stream_in:
        if prefix:
            stream_out.write(f"{prefix}{line}")
        else:
            stream_out.write(line)
        stream_out.flush()


def proxy_app_server(real_executable: Path, passthrough_args: list[str]) -> int:
    state = ProxyState()
    proc = subprocess.Popen(
        [str(real_executable), *passthrough_args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    assert proc.stdin is not None
    assert proc.stdout is not None
    assert proc.stderr is not None

    stderr_thread = threading.Thread(
        target=_forward_stream,
        args=(proc.stderr, sys.stderr),
        daemon=True,
    )
    stderr_thread.start()

    def server_to_client():
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            if not line:
                sys.stdout.write(raw_line)
                sys.stdout.flush()
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                sys.stdout.write(raw_line)
                sys.stdout.flush()
                continue
            if isinstance(message, dict):
                _update_state_from_server_message(message, state)
            sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    server_thread = threading.Thread(target=server_to_client, daemon=True)
    server_thread.start()

    try:
        for raw_line in sys.stdin:
            line = raw_line.rstrip("\r\n")
            if not line:
                proc.stdin.write(raw_line)
                proc.stdin.flush()
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                proc.stdin.write(raw_line)
                proc.stdin.flush()
                continue
            if isinstance(message, dict):
                message = maybe_rewrite_client_request(message, state)
            proc.stdin.write(json.dumps(message, separators=(",", ":")) + "\n")
            proc.stdin.flush()
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass

    return proc.wait()


def forward_cli(real_executable: Path, args: list[str]) -> int:
    completed = subprocess.run([str(real_executable), *args], check=False)
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    argv = list(argv if argv is not None else sys.argv[1:])
    real_executable = resolve_real_codex_executable()

    if argv and argv[0] == "app-server":
        return proxy_app_server(real_executable, argv)

    return forward_cli(real_executable, argv)


if __name__ == "__main__":
    raise SystemExit(main())
