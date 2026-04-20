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
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from itertools import count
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
CONTINUATION_PROMPT_PATTERNS = (
    re.compile(r"^(?:please\s+)?go\s+on\b", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?continue\b", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?carry\s+on\b", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?resume\b", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?keep\s+going\b", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?go\s+ahead\b", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?finish\s+it\b", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?fix\s+it\b", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?do\s+it\b", re.IGNORECASE),
)
CONTINUATION_BLOCK = """<codex-continuation>
Continuation hook fired: the user's prompt is a continuation cue.
- Continue the most relevant unfinished work from the immediately preceding turn and current repo state.
- Inspect repo state and any partially completed work first, then continue from the verified state.
- Do not stop at summaries, next-step suggestions, or restating the plan when an obvious implementation or verification step remains.
- Only stop when there is no clear repo-controlled next step left or a real external blocker requires user input.
</codex-continuation>"""
AUTO_CONTINUE_BLOCK = """<codex-auto-continue>
End-of-turn completion hook fired.
- Before ending the turn, decide whether the requested work is actually complete.
- If the task is still unfinished and the next repo-controlled implementation or verification step is clear, do that work now in the same turn.
- Do not end with phrases like "next obvious slice", "next steps", "I can also", or similar handoffs when you can still execute directly.
- Stop only when the user's requested outcome is complete, no clear repo-controlled next step remains, or a real external blocker requires user input, credentials, approval, or off-repo action.
</codex-auto-continue>"""
STOP_HOOK_MARKER = "<codex-stop-hook>"
STOP_HOOK_CONTINUATION_TEMPLATE = """<codex-stop-hook>
Stop hook blocked your previous draft because it ended with hedge/punt language instead of a concrete completed result.
- Matched phrase: {phrase}
- Reason: {reason}
- Continue the same task now. Do not summarize, hand off, or ask the user to perform the next verification step if you can do it yourself.
- Re-check the repo/runtime state, execute the next concrete implementation or verification step, and only stop when you have a real completed outcome or a real external blocker.
</codex-stop-hook>"""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _extension_roots() -> list[Path]:
    home = Path.home()
    return [
        home / ".vscode" / "extensions",
        home / ".cursor" / "extensions",
        home / ".vscode-insiders" / "extensions",
    ]


def _log(message: str):
    print(f"[wizard-codex] {message}", file=sys.stderr, flush=True)


def _normalize_path_text(path_text: str) -> str:
    try:
        expanded = os.path.expanduser(path_text)
        resolved = os.path.realpath(expanded)
    except OSError:
        return ""
    return os.path.normcase(os.path.normpath(resolved))


def _self_paths() -> set[str]:
    current = _normalize_path_text(__file__)
    paths = {current} if current else set()
    argv0 = (sys.argv[0] or "").strip()
    if argv0:
        normalized = _normalize_path_text(argv0)
        if normalized:
            paths.add(normalized)
    return paths


def _is_wrapper_path(candidate: Path) -> bool:
    resolved = _normalize_path_text(str(candidate))
    if not resolved:
        return False
    return resolved in _self_paths()


def _candidate_binary_names() -> tuple[str, ...]:
    if os.name == "nt":
        return ("codex.exe", "codex.cmd", "codex")
    return ("codex",)


def _search_path_for_codex() -> Path | None:
    for name in _candidate_binary_names():
        resolved = shutil.which(name)
        if not resolved:
            continue
        candidate = Path(resolved)
        if _is_wrapper_path(candidate):
            continue
        return candidate
    return None


def _search_editor_extension_binary() -> Path | None:
    best_candidate: Path | None = None
    best_mtime = float("-inf")
    for root in _extension_roots():
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            if not entry.is_dir() or not entry.name.startswith("openai.chatgpt-"):
                continue
            for relative_root in ("bin", os.path.join("resources", "native-binary")):
                scan_root = entry / relative_root
                if not scan_root.is_dir():
                    continue
                for candidate in scan_root.rglob("*"):
                    if not candidate.is_file():
                        continue
                    if candidate.name not in _candidate_binary_names():
                        continue
                    if _is_wrapper_path(candidate):
                        continue
                    try:
                        modified = candidate.stat().st_mtime
                    except OSError:
                        modified = float("-inf")
                    if best_candidate is None or modified > best_mtime:
                        best_candidate = candidate
                        best_mtime = modified
    return best_candidate


def resolve_real_codex_executable() -> Path:
    override = os.environ.get("WIZARD_CODEX_REAL_EXE")
    if override:
        return Path(override).expanduser()

    path_candidate = _search_path_for_codex()
    if path_candidate:
        return path_candidate

    extension_candidate = _search_editor_extension_binary()
    if extension_candidate:
        return extension_candidate

    raise FileNotFoundError(
        "Codex executable was not found in PATH or under VS Code/Cursor extension installs. "
        "Set WIZARD_CODEX_REAL_EXE to the real Codex binary if discovery fails."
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


def _hook_script_path(name: str) -> Path:
    normalized = name.strip().lower()
    if normalized in {"caveat", "caveat_hedge", "caveat-hedge", "caveat_hedge_hook"}:
        return _repo_root() / "src" / "mcp" / "caveat_hedge_hook.py"
    if normalized in {"premature_stop", "premature-stop", "premature_stop_hook"}:
        return _repo_root() / "src" / "mcp" / "premature_stop_hook.py"
    raise ValueError(f"Unknown stop hook: {name}")


def enabled_stop_hooks() -> list[str]:
    raw = os.environ.get("WIZARD_CODEX_STOP_HOOKS", "").strip()
    if not raw:
        return []
    hooks: list[str] = []
    seen: set[str] = set()
    for item in raw.split(","):
        name = item.strip()
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        hooks.append(name)
    return hooks


def stop_hook_max_auto_steers() -> int:
    raw = os.environ.get("WIZARD_CODEX_STOP_HOOK_MAX_AUTO_STEERS", "1").strip()
    try:
        value = int(raw)
    except ValueError:
        return 1
    return max(0, value)


def _hook_audit_path() -> Path | None:
    raw = os.environ.get("WIZARD_CODEX_HOOK_AUDIT", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _audit_stop_hook(message: str):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
    path = _hook_audit_path()
    if path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            pass
    _log(message)


def _default_stop_hook_runner(*, hook_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    command = [
        sys.executable or "python",
        str(_hook_script_path(hook_name)),
    ]
    completed = subprocess.run(
        command,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "returncode": completed.returncode,
        "stderr": completed.stderr.strip(),
        "stdout": completed.stdout.strip(),
    }


def _ascii_safe(text: str) -> str:
    try:
        return text.encode("ascii", "ignore").decode("ascii")
    except Exception:
        return re.sub(r"[^\x20-\x7E]", "", text or "")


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
        if item_type in {"localImage", "local_image", "mention", "skill"} and isinstance(path, str) and path.strip():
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
    return inject_instruction_block(
        input_items,
        block=block,
        marker="<codex-preflight>",
    )


def inject_instruction_block(input_items: list[dict[str, Any]], *, block: str, marker: str) -> list[dict[str, Any]]:
    if not block.strip():
        return input_items

    updated = copy.deepcopy(input_items)
    for item in updated:
        if item.get("type") != "text":
            continue
        original_text = item.get("text")
        if not isinstance(original_text, str):
            continue
        if marker in original_text:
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
    if STOP_HOOK_MARKER in stripped:
        return False
    if os.environ.get("WIZARD_CODEX_DISABLE_PREFLIGHT") == "1":
        return False
    return True


def should_inject_continuation(prompt: str) -> bool:
    stripped = (prompt or "").strip()
    if not stripped:
        return False
    if stripped.startswith("/"):
        return False
    if "<codex-continuation>" in stripped:
        return False
    if STOP_HOOK_MARKER in stripped:
        return False
    if os.environ.get("WIZARD_CODEX_DISABLE_CONTINUATION_HOOK") == "1":
        return False
    return any(pattern.search(stripped) for pattern in CONTINUATION_PROMPT_PATTERNS)


def should_inject_auto_continue(prompt: str) -> bool:
    stripped = (prompt or "").strip()
    if not stripped:
        return False
    if stripped.startswith("/"):
        return False
    if "<codex-auto-continue>" in stripped:
        return False
    if STOP_HOOK_MARKER in stripped:
        return False
    if os.environ.get("WIZARD_CODEX_DISABLE_AUTO_CONTINUE_HOOK") == "1":
        return False
    return True


def should_inject_preflight_result(result: dict[str, Any]) -> bool:
    block = result.get("preflight_block", "")
    if not isinstance(block, str) or not block.strip():
        return False

    explicit = result.get("should_inject_preflight")
    if isinstance(explicit, bool):
        return explicit

    pulse = result.get("pulse")
    if result.get("prepare_context_ran"):
        return True
    if isinstance(pulse, dict):
        if pulse.get("needs_prepare_context"):
            return True
        if pulse.get("signals"):
            return True
        if pulse.get("relevant_memories"):
            return True
        if pulse.get("compiled_procedure"):
            return True
    prepare_context = result.get("prepare_context")
    if isinstance(prepare_context, dict):
        briefing = prepare_context.get("briefing", {})
        if isinstance(briefing, dict):
            for key in ("relevant_memories", "procedures", "past_impasse_resolutions"):
                value = briefing.get(key)
                if isinstance(value, list) and value:
                    return True
    for key in ("lessons", "project_notes"):
        value = result.get(key)
        if isinstance(value, list) and value:
            return True
    return True


@dataclass
class ProxyState:
    lock: threading.Lock = field(default_factory=threading.Lock)
    thread_cwds: dict[str, str] = field(default_factory=dict)
    pending_thread_requests: dict[str, dict[str, Any]] = field(default_factory=dict)
    active_thread_id: str = ""
    current_turn_text: str = ""
    stop_hook_auto_steers: dict[str, int] = field(default_factory=dict)
    synthetic_request_counter: Any = field(default_factory=lambda: count(1))
    thread_recent_prompts: dict[str, list[str]] = field(default_factory=dict)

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

    def remember_prompt(self, thread_id: str, prompt: str):
        if not thread_id or not prompt.strip():
            return
        with self.lock:
            recent = list(self.thread_recent_prompts.get(thread_id, []))
            recent.append(prompt.strip())
            self.thread_recent_prompts[thread_id] = recent[-2:]

    def recent_prompts(self, thread_id: str) -> tuple[str, str]:
        with self.lock:
            recent = list(self.thread_recent_prompts.get(thread_id, []))
        if not recent:
            return "", ""
        if len(recent) == 1:
            return recent[-1], ""
        return recent[-1], recent[-2]

    def complete_pending_request(self, request_id: Any) -> dict[str, Any] | None:
        with self.lock:
            return self.pending_thread_requests.pop(str(request_id), None)

    def start_turn(self, thread_id: str):
        with self.lock:
            self.active_thread_id = thread_id
            self.current_turn_text = ""

    def append_turn_text(self, text: str):
        if not text:
            return
        with self.lock:
            if self.current_turn_text:
                self.current_turn_text += "\n"
            self.current_turn_text += text

    def complete_turn(self) -> tuple[str, str]:
        with self.lock:
            thread_id = self.active_thread_id
            text = self.current_turn_text
            self.current_turn_text = ""
            self.active_thread_id = ""
            return thread_id, text

    def next_stop_hook_request_id(self) -> str:
        with self.lock:
            return f"wizard-stop-hook-{next(self.synthetic_request_counter)}"

    def record_stop_hook_auto_steer(self, thread_id: str) -> int:
        with self.lock:
            next_count = self.stop_hook_auto_steers.get(thread_id, 0) + 1
            self.stop_hook_auto_steers[thread_id] = next_count
            return next_count

    def reset_stop_hook_auto_steers(self, thread_id: str):
        if not thread_id:
            return
        with self.lock:
            self.stop_hook_auto_steers.pop(thread_id, None)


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
    if thread_id:
        state.start_turn(thread_id)
    requested_cwd = params.get("cwd")
    cwd = requested_cwd if isinstance(requested_cwd, str) and requested_cwd.strip() else ""
    if not cwd and thread_id:
        cwd = state.resolve_thread_cwd(thread_id)

    prompt = _extract_prompt_text(input_items)
    if thread_id and prompt:
        state.remember_prompt(thread_id, prompt)
    rewritten_input = input_items
    request_rewritten = False

    if should_inject_auto_continue(prompt):
        rewritten_input = inject_instruction_block(
            rewritten_input,
            block=AUTO_CONTINUE_BLOCK,
            marker="<codex-auto-continue>",
        )
        request_rewritten = request_rewritten or rewritten_input != input_items

    if should_inject_continuation(prompt):
        rewritten_input = inject_instruction_block(
            rewritten_input,
            block=CONTINUATION_BLOCK,
            marker="<codex-continuation>",
        )
        request_rewritten = request_rewritten or rewritten_input != input_items

    if not should_run_preflight(prompt):
        if request_rewritten:
            rewritten = copy.deepcopy(message)
            rewritten["params"]["input"] = rewritten_input
            if thread_id and cwd:
                state.set_thread_cwd(thread_id, cwd)
            return rewritten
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
        if request_rewritten:
            rewritten = copy.deepcopy(message)
            rewritten["params"]["input"] = rewritten_input
            if thread_id and cwd:
                state.set_thread_cwd(thread_id, cwd)
            return rewritten
        if thread_id and cwd:
            state.set_thread_cwd(thread_id, cwd)
        return message

    if not should_inject_preflight_result(result):
        if request_rewritten:
            rewritten = copy.deepcopy(message)
            rewritten["params"]["input"] = rewritten_input
            if thread_id and cwd:
                state.set_thread_cwd(thread_id, cwd)
            return rewritten
        if thread_id and cwd:
            state.set_thread_cwd(thread_id, cwd)
        return message

    block = result.get("preflight_block", "")
    rewritten_input = inject_preflight_block(rewritten_input, block)
    request_rewritten = request_rewritten or rewritten_input != input_items
    if not request_rewritten:
        if thread_id and cwd:
            state.set_thread_cwd(thread_id, cwd)
        return message

    rewritten = copy.deepcopy(message)
    rewritten["params"]["input"] = rewritten_input
    if thread_id and cwd:
        state.set_thread_cwd(thread_id, cwd)
    return rewritten


def _extract_agent_message_text(message: dict[str, Any]) -> str:
    if message.get("type") != "item.completed":
        return ""
    item = message.get("item")
    if not isinstance(item, dict) or item.get("type") != "agent_message":
        return ""
    text = item.get("text")
    return text if isinstance(text, str) else ""


def _is_turn_completed(message: dict[str, Any]) -> bool:
    return message.get("type") == "turn.completed"


def _parse_stop_hook_block(stderr_text: str) -> tuple[str, str]:
    lowered = stderr_text.lower()
    reason = stderr_text.strip() or "stop hook blocked completion"
    phrase = "hook match"
    matched = re.search(r'matched:\s*"([^"]+)"', stderr_text, re.IGNORECASE)
    if matched:
        phrase = matched.group(1)
    elif "next highest-value step" in lowered:
        phrase = "next highest-value step"
    elif "next step is" in lowered:
        phrase = "next step is"
    elif "if you want, i'll" in lowered:
        phrase = "if you want, I'll"
    return phrase, reason


def _build_stop_hook_turn_steer(thread_id: str, phrase: str, reason: str, state: ProxyState) -> dict[str, Any]:
    return {
        "id": state.next_stop_hook_request_id(),
        "method": "turn/steer",
        "params": {
            "threadId": thread_id,
            "input": [
                {
                    "type": "text",
                    "text": STOP_HOOK_CONTINUATION_TEMPLATE.format(
                        phrase=_ascii_safe(phrase),
                        reason=_ascii_safe(reason),
                    ),
                }
            ],
        },
    }


def _run_stop_hooks_for_completed_turn(
    *,
    thread_id: str,
    turn_text: str,
    cwd: str,
    last_user: str,
    earlier_user: str,
    stop_hook_runner: Callable[..., dict[str, Any]] = _default_stop_hook_runner,
) -> dict[str, Any] | None:
    if not thread_id or not turn_text.strip():
        return None
    for hook_name in enabled_stop_hooks():
        payload = {
            "assistant_text": turn_text,
            "thread_id": thread_id,
            "cwd": cwd,
            "last_user": last_user,
            "earlier_user": earlier_user,
            "mode": os.environ.get("WIZARD_CODEX_WRAPPER_MODE", "development"),
        }
        try:
            result = stop_hook_runner(hook_name=hook_name, payload=payload)
        except Exception as exc:
            _audit_stop_hook(f"hook error hook={hook_name} thread={thread_id} error={exc}")
            continue
        returncode = int(result.get("returncode", 0) or 0)
        stderr_text = str(result.get("stderr", "") or "").strip()
        stdout_text = str(result.get("stdout", "") or "").strip()
        decision = ""
        decision_reason = ""
        if stdout_text:
            try:
                parsed = json.loads(stdout_text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                decision = str(parsed.get("decision", "") or "").strip().lower()
                decision_reason = str(parsed.get("reason", "") or "").strip()
        if returncode == 0 and decision != "block":
            _audit_stop_hook(f"hook pass hook={hook_name} thread={thread_id}")
            continue
        phrase, reason = _parse_stop_hook_block(decision_reason or stderr_text or stdout_text)
        _audit_stop_hook(
            f"hook block hook={hook_name} thread={thread_id} phrase={phrase!r} reason={reason!r}"
        )
        return {
            "hook_name": hook_name,
            "phrase": phrase,
            "reason": reason,
        }
    return None


def _handle_server_message(
    message: dict[str, Any],
    state: ProxyState,
    send_to_server: Callable[[dict[str, Any]], None],
    stop_hook_runner: Callable[..., dict[str, Any]] = _default_stop_hook_runner,
):
    _update_state_from_server_message(message, state)
    agent_text = _extract_agent_message_text(message)
    if agent_text:
        state.append_turn_text(agent_text)
        return
    if not _is_turn_completed(message):
        return

    thread_id, turn_text = state.complete_turn()
    if not thread_id:
        return
    if not turn_text.strip():
        state.reset_stop_hook_auto_steers(thread_id)
        return
    hook_block = _run_stop_hooks_for_completed_turn(
        thread_id=thread_id,
        turn_text=turn_text,
        cwd=state.resolve_thread_cwd(thread_id),
        last_user=state.recent_prompts(thread_id)[0],
        earlier_user=state.recent_prompts(thread_id)[1],
        stop_hook_runner=stop_hook_runner,
    )
    if not hook_block:
        state.reset_stop_hook_auto_steers(thread_id)
        return
    steer_count = state.record_stop_hook_auto_steer(thread_id)
    if steer_count > stop_hook_max_auto_steers():
        _audit_stop_hook(
            f"hook max-auto-steer reached thread={thread_id} count={steer_count}"
        )
        return
    state.start_turn(thread_id)
    send_to_server(_build_stop_hook_turn_steer(thread_id, hook_block["phrase"], hook_block["reason"], state))


def _forward_stream(stream_in, stream_out, prefix: str = ""):
    for line in stream_in:
        if prefix:
            stream_out.write(f"{prefix}{line}")
        else:
            stream_out.write(line)
        stream_out.flush()


def _needs_cmd_wrapper(executable: Path) -> bool:
    return executable.suffix.lower() in {".cmd", ".bat"}


def _build_windows_command(real_executable: Path, args: list[str]) -> list[str]:
    command = [str(real_executable), *args]
    if os.name != "nt" or not _needs_cmd_wrapper(real_executable):
        return command
    return ["cmd.exe", "/d", "/c", subprocess.list2cmdline(command)]


def _split_exec_output_option(args: list[str]) -> tuple[list[str], str]:
    rewritten: list[str] = []
    output_path = ""
    skip_next = False
    for index, arg in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if arg == "-o" and index + 1 < len(args):
            output_path = args[index + 1]
            skip_next = True
            continue
        if arg.startswith("--output-last-message="):
            output_path = arg.split("=", 1)[1]
            continue
        if arg == "--output-last-message" and index + 1 < len(args):
            output_path = args[index + 1]
            skip_next = True
            continue
        rewritten.append(arg)
    return rewritten, output_path


def _ensure_json_arg(args: list[str]) -> list[str]:
    if "--json" in args:
        return list(args)
    return [*args, "--json"]


def _extract_exec_prompt(args: list[str], stdin_text: str) -> str:
    if len(args) < 2 or args[0] != "exec":
        return ""
    prompt = ""
    for index in range(1, len(args)):
        arg = args[index]
        if arg in {"resume", "review", "help"} and index == 1:
            return ""
    for index, arg in enumerate(args[1:], start=1):
        if arg == "-" and index == len(args) - 1:
            prompt = stdin_text
        elif not arg.startswith("-"):
            prompt = arg
    return prompt.strip()


def _parse_jsonl_events(stdout_text: str) -> tuple[str, str, list[str]]:
    thread_id = ""
    last_message = ""
    lines: list[str] = []
    for raw_line in stdout_text.splitlines():
        if not raw_line.strip():
            continue
        lines.append(raw_line)
        try:
            payload = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        if payload.get("type") == "thread.started":
            thread_id = str(payload.get("thread_id", "") or "")
        if payload.get("type") == "item.completed":
            item = payload.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                if isinstance(text, str):
                    last_message = text
    return thread_id, last_message, lines


def _write_output_last_message(path_text: str, text: str):
    if not path_text:
        return
    path = Path(path_text).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _resume_exec_with_stop_prompt(
    real_executable: Path,
    *,
    thread_id: str,
    prompt: str,
) -> subprocess.CompletedProcess[str]:
    args = ["exec", "resume", thread_id, "-", "--json"]
    return subprocess.run(
        _build_windows_command(real_executable, args),
        input=prompt,
        capture_output=True,
        text=True,
        check=False,
    )


def run_exec_with_stop_hooks(real_executable: Path, args: list[str]) -> int:
    if len(args) < 2 or args[0] != "exec" or args[1] in {"resume", "review", "help"}:
        return forward_cli(real_executable, args)

    original_args, output_path = _split_exec_output_option(args)
    downstream_args = _ensure_json_arg(original_args)
    stdin_text = ""
    try:
        if any(arg == "-" for arg in downstream_args) or not sys.stdin.isatty():
            stdin_text = sys.stdin.read()
    except Exception:
        stdin_text = ""
    prompt_text = _extract_exec_prompt(downstream_args, stdin_text)

    completed = subprocess.run(
        _build_windows_command(real_executable, downstream_args),
        input=stdin_text if stdin_text else None,
        capture_output=True,
        text=True,
        check=False,
    )

    thread_id, last_message, lines = _parse_jsonl_events(completed.stdout or "")
    final_message = last_message
    final_lines = list(lines)
    stderr_text = completed.stderr or ""
    returncode = completed.returncode

    if completed.returncode == 0 and thread_id and final_message and enabled_stop_hooks():
        hook_block = _run_stop_hooks_for_completed_turn(
            thread_id=thread_id,
            turn_text=final_message,
            cwd=os.getcwd(),
            last_user=prompt_text,
            earlier_user="",
        )
        if hook_block and stop_hook_max_auto_steers() > 0:
            resume = _resume_exec_with_stop_prompt(
                real_executable,
                thread_id=thread_id,
                prompt=STOP_HOOK_CONTINUATION_TEMPLATE.format(
                    phrase=_ascii_safe(str(hook_block["phrase"])),
                    reason=_ascii_safe(str(hook_block["reason"])),
                ),
            )
            returncode = resume.returncode
            if resume.stderr:
                stderr_text += resume.stderr
            resumed_thread_id, resumed_message, resumed_lines = _parse_jsonl_events(resume.stdout or "")
            if resumed_thread_id:
                thread_id = resumed_thread_id
            if resumed_message:
                final_message = resumed_message
            if resumed_lines:
                final_lines.extend(resumed_lines)

    if "--json" in args:
        for line in final_lines:
            sys.stdout.write(line + "\n")
        sys.stdout.flush()
    elif final_message:
        sys.stdout.write(final_message)
        if not final_message.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()

    if stderr_text:
        sys.stderr.write(stderr_text)
        sys.stderr.flush()
    _write_output_last_message(output_path, final_message)
    return returncode


def proxy_app_server(real_executable: Path, passthrough_args: list[str]) -> int:
    command = _build_windows_command(real_executable, passthrough_args)
    state = ProxyState()
    proc = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    assert proc.stdin is not None
    assert proc.stdout is not None
    assert proc.stderr is not None
    stdin_lock = threading.Lock()

    def send_to_server(message: dict[str, Any]):
        encoded = json.dumps(message, separators=(",", ":")) + "\n"
        with stdin_lock:
            proc.stdin.write(encoded)
            proc.stdin.flush()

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
                _handle_server_message(message, state, send_to_server)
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
                with stdin_lock:
                    proc.stdin.write(raw_line)
                    proc.stdin.flush()
                continue
            if isinstance(message, dict):
                message = maybe_rewrite_client_request(message, state)
            send_to_server(message)
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass

    return proc.wait()


def forward_cli(real_executable: Path, args: list[str]) -> int:
    completed = subprocess.run(_build_windows_command(real_executable, args), check=False)
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    argv = list(argv if argv is not None else sys.argv[1:])
    real_executable = resolve_real_codex_executable()

    if argv and argv[0] == "app-server":
        return proxy_app_server(real_executable, argv)
    if argv and argv[0] == "exec":
        return run_exec_with_stop_hooks(real_executable, argv)

    return forward_cli(real_executable, argv)


if __name__ == "__main__":
    raise SystemExit(main())
