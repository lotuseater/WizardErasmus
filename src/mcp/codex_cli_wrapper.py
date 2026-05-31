#!/usr/bin/env python3
"""
Codex CLI wrapper.

For normal CLI usage it forwards directly to the real Codex binary.
For `app-server` it proxies JSON-RPC over stdio and injects the Wizard
preflight block into `turn/start` and `turn/steer` text input.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import task_family_store
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import Any, Callable

from skill_route_hints import build_skill_hint, load_latest_skill_hint, save_skill_hint, skill_hint_valid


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
COMMIT_PROMPT_PATTERNS = (
    re.compile(r"\bcommit\b", re.IGNORECASE),
    re.compile(r"\bpush\b", re.IGNORECASE),
)
VERIFICATION_PROMPT_PATTERNS = (
    re.compile(r"\btest\b", re.IGNORECASE),
    re.compile(r"\bverify\b", re.IGNORECASE),
    re.compile(r"\bcheck\b", re.IGNORECASE),
    re.compile(r"\bctest\b", re.IGNORECASE),
    re.compile(r"\bpytest\b", re.IGNORECASE),
    re.compile(r"\bbuild\b", re.IGNORECASE),
)
LIVE_RUNTIME_PROMPT_PATTERNS = (
    re.compile(r"\blive app\b", re.IGNORECASE),
    re.compile(r"\blive runtime\b", re.IGNORECASE),
    re.compile(r"\bruntime\b", re.IGNORECASE),
    re.compile(r"\bsession\b", re.IGNORECASE),
    re.compile(r"\bscreenshot\b", re.IGNORECASE),
    re.compile(r"\bvisual\b", re.IGNORECASE),
    re.compile(r"\bwindow\b", re.IGNORECASE),
    re.compile(r"\bgui\b", re.IGNORECASE),
    re.compile(r"\bcrash\b", re.IGNORECASE),
    re.compile(r"\bstuck\b", re.IGNORECASE),
    re.compile(r"\berror\b", re.IGNORECASE),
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
CONTINUATION_SUMMARY_TEMPLATE = """<codex-continuation-summary>
Recent continuation summary for this repo/thread:
{body}
</codex-continuation-summary>"""
VERIFICATION_SUMMARY_TEMPLATE = """<codex-verification-summary>
Recent verification summary for this repo/thread:
{body}
</codex-verification-summary>"""
LIVE_RUNTIME_SUMMARY_TEMPLATE = """<codex-live-runtime-summary>
Recent live-runtime summary for this repo/thread:
{body}
</codex-live-runtime-summary>"""
NOT_GREEN_SUMMARY_TEMPLATE = """<codex-not-green>
Recent failing verification for this repo/thread:
{body}
- Required behavior: inspect the failure, fix the repo-controlled cause, rerun the smallest relevant verification, and do not commit/finalize until green or externally blocked.
</codex-not-green>"""
OUTPUT_DISTILLATION_TEMPLATE = """<codex-output-distillation>
Recent large-output summary for this repo/thread:
{body}
</codex-output-distillation>"""
RESUME_SUMMARY_TEMPLATE = """<codex-resume-summary>
Compact resume summary for this repo/thread:
{body}
</codex-resume-summary>"""
CHAIN_PACKET_TEMPLATE = """<codex-chain-packets>
Recent compact chain packets for this repo/thread:
{body}
</codex-chain-packets>"""
VISUAL_GUIDANCE_BLOCK_TEMPLATE = """<codex-visual-guidance>
Visual escalation guidance fired for this prompt.
- The request appears to require live visual state, GUI interaction, or proving what is visible on screen.
- Prefer the most specific harness first: project-local or app-native automation, Wizard runtime channels second, generic DAB last.
- For prompts about a visible live window or “what is on screen now”, do the first live inspection before broad repo scans.
- If generic DAB is needed, inspect before control:
  1. `dab_find_window`
  2. `dab_window_check`
  3. `dab_screenshot` or `dab_visual_scan` or `dab_ocr`
  4. `dab_element_map` before click-by-label flows
- If the prompt names a visible app or window title, start by resolving that live target.
- Do not spend the first investigation step reading repo files when the answer depends on current pixels or current window state.
- Use direct control only when the target window and visible control are verified.
- Requested visual mode: {mode}
- Trigger reasons: {reasons}
</codex-visual-guidance>"""
STOP_HOOK_MARKER = "<codex-stop-hook>"
STOP_HOOK_CONTINUATION_TEMPLATE = """<codex-stop-hook>
Stop hook blocked your previous draft because it ended with hedge/punt language instead of a concrete completed result.
- Matched phrase: {phrase}
- Reason: {reason}
- Continue the same task now. Do not summarize, hand off, or ask the user to perform the next verification step if you can do it yourself.
- Re-check the repo/runtime state, execute the next concrete implementation or verification step, and only stop when you have a real completed outcome or a real external blocker.
</codex-stop-hook>"""
PROFILE_NAMES = {"full", "compact", "minimal", "long-session"}
PERMISSION_MODES = {"full_permissions", "guarded"}
CONTENT_SCOPES = {"narrow_engineering", "wide"}
ENGINEERING_SCOPE_ROOTS = (
    "src/",
    "tests/",
    "test/",
    "docs/",
    "scripts/",
    "memory/",
    "prompts/",
    "config/",
    ".github/",
    "include/",
    "app/",
    "apps/",
    "server/",
    "client/",
    "lib/",
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
)
ENGINEERING_SCOPE_IGNORES = (
    "_pytest_scratch/",
    ".codex-test-temp/",
    ".codex_pytest_tmp/",
    ".pytest_cache/",
    "__pycache__/",
    "build/",
    ".cache/",
    "node_modules/",
    "artifacts/",
)
CONTENT_SCOPE_BLOCK_TEMPLATE = """<codex-content-scope>
Default content scope: {scope}
- Keep repo grounding inside normal engineering surfaces first: {roots}
- Ignore local scratch, temp, cache, and generated surfaces unless the user explicitly asks for them: {ignores}
- Prefer targeted search and short reads within the allowed surfaces over broad recursive inventory.
- This is a token-efficiency routing rule, not a safety restriction. You still have full execution permissions when the task requires them.
</codex-content-scope>"""
ROUTING_CLASS_ORDER = ("safe-cheap", "cheap-candidate", "standard", "deep")
CODEX_TOP_LEVEL_COMMANDS = {
    "exec",
    "review",
    "login",
    "logout",
    "mcp",
    "marketplace",
    "mcp-server",
    "app-server",
    "completion",
    "sandbox",
    "debug",
    "apply",
    "resume",
    "fork",
    "cloud",
    "exec-server",
    "features",
    "help",
    "sessions",
    "diag",
}
SAFE_CHEAP_PROMPT_PATTERNS = (
    re.compile(r"^\s*(?:please\s+)?go\s+on\b", re.IGNORECASE),
    re.compile(r"^\s*(?:please\s+)?continue\b", re.IGNORECASE),
    re.compile(r"\bcommit(?:\s+message)?\b", re.IGNORECASE),
    re.compile(r"\bcommit,\s*push\b", re.IGNORECASE),
    re.compile(r"\b(?:summari[sz]e|condense|classify|extract|rank|rewrite|draft)\b", re.IGNORECASE),
    re.compile(r"\b(?:diff|status|test output|build output|failure output)\b", re.IGNORECASE),
)
CHEAP_CANDIDATE_PROMPT_PATTERNS = (
    re.compile(r"^\s*implement the plan\.?\s*$", re.IGNORECASE),
    re.compile(r"\bverify\b", re.IGNORECASE),
    re.compile(r"\bcheck\b", re.IGNORECASE),
    re.compile(r"\blist\b", re.IGNORECASE),
    re.compile(r"\bshow\b", re.IGNORECASE),
)
DEEP_PROMPT_PATTERNS = (
    re.compile(r"\barchitecture\b", re.IGNORECASE),
    re.compile(r"\broot cause\b", re.IGNORECASE),
    re.compile(r"\bambiguous\b", re.IGNORECASE),
    re.compile(r"\bdebug\b", re.IGNORECASE),
    re.compile(r"\brefactor\b", re.IGNORECASE),
    re.compile(r"\bdesign\b", re.IGNORECASE),
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _codex_home() -> Path:
    explicit = os.environ.get("CODEX_HOME")
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / ".codex"


def _sidecar_root() -> Path:
    root = _codex_home() / "wizard_sidecars"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _current_profile() -> str:
    raw = (os.environ.get("WIZARD_CODEX_PROFILE") or "full").strip().lower()
    if raw in PROFILE_NAMES:
        return raw
    return "full"


def _current_permission_mode() -> str:
    raw = (os.environ.get("WIZARD_CODEX_PERMISSION_MODE") or "full_permissions").strip().lower()
    if raw in PERMISSION_MODES:
        return raw
    return "full_permissions"


def _current_content_scope() -> str:
    raw = (os.environ.get("WIZARD_CODEX_CONTENT_SCOPE") or "narrow_engineering").strip().lower()
    if raw in CONTENT_SCOPES:
        return raw
    return "narrow_engineering"


def _profile_prefers_compact_resume() -> bool:
    return _current_profile() in {"compact", "minimal", "long-session"}


def _profile_allows_optional_context() -> bool:
    return _current_profile() != "minimal"


def _profile_name_for_payload() -> str:
    return _current_profile()


def _permission_mode_for_payload() -> str:
    return _current_permission_mode()


def _content_scope_for_payload() -> str:
    return _current_content_scope()


def _content_scope_block() -> str:
    if _current_content_scope() != "narrow_engineering":
        return ""
    return CONTENT_SCOPE_BLOCK_TEMPLATE.format(
        scope=_ascii_safe(_current_content_scope()),
        roots=", ".join(ENGINEERING_SCOPE_ROOTS),
        ignores=", ".join(ENGINEERING_SCOPE_IGNORES),
    )


def _resolved_scope_roots(cwd: str = "") -> list[str]:
    if _current_content_scope() != "narrow_engineering":
        return []
    base = Path(cwd or os.getcwd())
    resolved: list[str] = []
    for candidate in ENGINEERING_SCOPE_ROOTS:
        path = base / candidate.rstrip("/\\")
        if path.exists():
            resolved.append(candidate)
    return resolved


def _resolved_scope_ignores(cwd: str = "") -> list[str]:
    if _current_content_scope() != "narrow_engineering":
        return []
    base = Path(cwd or os.getcwd())
    resolved: list[str] = []
    for candidate in ENGINEERING_SCOPE_IGNORES:
        path = base / candidate.rstrip("/\\")
        if path.exists():
            resolved.append(candidate)
    return resolved


def _default_codex_reasoning_effort(route_class: str) -> str:
    if route_class == "safe-cheap":
        return "low"
    if route_class == "cheap-candidate":
        return "medium"
    return ""


def _default_codex_safe_model() -> str:
    return (os.environ.get("WIZARD_CODEX_SAFE_MODEL") or "gpt-5.4-mini").strip()


def _gemini_helper_enabled() -> bool:
    return (os.environ.get("WIZARD_ENABLE_GEMINI_HELPER") or "").strip().lower() in {"1", "true", "yes", "on"}


def _encode_project_cwd(cwd: str) -> str:
    normalized = (cwd or "").replace("\\", "/").rstrip("/")
    if len(normalized) >= 2 and normalized[1] == ":":
        drive = normalized[0].lower()
        rest = normalized[2:].lstrip("/")
        encoded_rest = rest.replace("/", "-").replace("_", "-")
        return f"{drive}--{encoded_rest}" if encoded_rest else f"{drive}--"
    return normalized.lstrip("/").replace("/", "-").replace("_", "-")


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


def _existing_env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    try:
        if candidate.is_file():
            return candidate
    except OSError:
        return None
    return None


def resolve_real_codex_executable() -> Path:
    override = os.environ.get("WIZARD_CODEX_REAL_EXE")
    if override:
        candidate = Path(override).expanduser()
        if os.name == "nt" and _needs_cmd_wrapper(candidate):
            native = _existing_env_path("WIZARD_CODEX_STANDARD_NPM_NATIVE_EXE")
            if native is not None:
                return native
        return candidate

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
    if normalized in {"not_green", "not-green", "not_green_stop_hook"}:
        return _repo_root() / "src" / "mcp" / "not_green_stop_hook.py"
    raise ValueError(f"Unknown stop hook: {name}")


def enabled_stop_hooks() -> list[str]:
    if _current_permission_mode() == "full_permissions":
        return []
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
    if _current_permission_mode() == "full_permissions":
        return 0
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


def _collapse_line(text: str, limit: int = 240) -> str:
    collapsed = re.sub(r"\s+", " ", (text or "").strip())
    return collapsed[:limit]


def _summary_paths(kind: str, *, thread_id: str, cwd: str = "") -> dict[str, Path]:
    root = _sidecar_root() / kind
    paths = {"thread": root / "sessions" / f"{thread_id}.json"}
    if cwd:
        project_key = _encode_project_cwd(cwd) or "unknown-project"
        paths["project"] = root / "projects" / project_key / "latest.json"
    return paths


def _state_db_path() -> Path:
    return _codex_home() / "state_5.sqlite"


def _session_index_path() -> Path:
    return _codex_home() / "session_index.jsonl"


def _normalize_cwd_for_display(cwd: str) -> str:
    normalized = str(cwd or "").strip()
    if normalized.startswith("\\\\?\\"):
        return normalized[4:]
    return normalized


def _load_state_threads(limit: int | None = None) -> list[dict[str, Any]]:
    db_path = _state_db_path()
    if not db_path.is_file():
        return []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        query = (
            "select id, rollout_path, created_at, updated_at, source, model_provider, cwd, title, "
            "approval_mode, tokens_used, archived, archived_at, git_sha, git_branch, git_origin_url, "
            "cli_version, first_user_message, memory_mode, model, reasoning_effort, created_at_ms, updated_at_ms "
            "from threads order by updated_at desc"
        )
        if isinstance(limit, int) and limit > 0:
            query += f" limit {int(limit)}"
        rows = conn.execute(query).fetchall()
    except sqlite3.DatabaseError:
        return []
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _load_session_index(limit: int | None = None) -> dict[str, dict[str, Any]]:
    path = _session_index_path()
    if not path.is_file():
        return {}
    if _session_index_is_stale(path):
        return {}
    rows: dict[str, dict[str, Any]] = {}
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for count_seen, line in enumerate(handle, start=1):
                if isinstance(limit, int) and limit > 0 and count_seen > limit:
                    break
                raw = line.strip()
                if not raw:
                    continue
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                session_id = str(payload.get("id") or "").strip()
                if session_id:
                    rows[session_id] = payload
    except OSError:
        return {}
    return rows


def _codex_session_roots() -> tuple[Path, ...]:
    home = _codex_home()
    return (home / "sessions", home / "archived_sessions")


def _newest_session_jsonl_mtime() -> float | None:
    latest_mtime: float | None = None
    for root in _codex_session_roots():
        if not root.is_dir():
            continue
        try:
            paths = root.rglob("*.jsonl")
            for path in paths:
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                if latest_mtime is None or mtime > latest_mtime:
                    latest_mtime = mtime
        except OSError:
            continue
    return latest_mtime


def _session_index_is_stale(path: Path) -> bool:
    try:
        index_mtime = path.stat().st_mtime
    except OSError:
        return True
    newest_session_mtime = _newest_session_jsonl_mtime()
    return newest_session_mtime is not None and index_mtime < newest_session_mtime


def _latest_existing_path(paths: list[Path]) -> Path | None:
    latest_path: Path | None = None
    latest_mtime = -1.0
    for path in paths:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime > latest_mtime:
            latest_path = path
            latest_mtime = mtime
    return latest_path


def _find_rollout_path(thread_id: str) -> Path | None:
    if not thread_id:
        return None
    candidates: list[Path] = []
    roots = [root for root in _codex_session_roots() if root.is_dir()]
    if not roots:
        return None
    try:
        for root in roots:
            candidates.extend(root.rglob(f"*{thread_id}.jsonl"))
    except OSError:
        return None
    return _latest_existing_path(candidates)


def _load_rollout_session_record(thread_id: str) -> dict[str, Any] | None:
    path = _find_rollout_path(thread_id)
    if not path:
        return None
    record: dict[str, Any] = {
        "id": thread_id,
        "title": "",
        "updated_at": "",
        "cwd": "",
        "rollout_path": str(path),
    }
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line_number, line in enumerate(handle, start=1):
                if line_number > 80:
                    break
                raw = line.strip()
                if not raw:
                    continue
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if event.get("type") != "session_meta":
                    continue
                payload = event.get("payload")
                if not isinstance(payload, dict):
                    continue
                payload_id = str(payload.get("id") or "").strip()
                if payload_id and payload_id != thread_id:
                    return None
                cwd = payload.get("cwd")
                if isinstance(cwd, str):
                    record["cwd"] = cwd
                record["updated_at"] = event.get("timestamp") or payload.get("timestamp") or ""
                record["created_at"] = payload.get("timestamp") or event.get("timestamp") or ""
                record["cli_version"] = payload.get("cli_version") or ""
                break
        if not record["updated_at"]:
            record["updated_at"] = str(path.stat().st_mtime)
    except OSError:
        return None
    return record


def _merge_session_records(primary: dict[str, Any], fallback: dict[str, Any] | None) -> dict[str, Any]:
    if not fallback:
        return primary
    merged = dict(primary)
    for key, value in fallback.items():
        if merged.get(key) in (None, "") and value not in (None, ""):
            merged[key] = value
    return merged


def _load_session_record(thread_id: str) -> dict[str, Any] | None:
    if not thread_id:
        return None
    threads = _load_state_threads()
    for row in threads:
        if str(row.get("id") or "") == thread_id:
            if row.get("cwd") and row.get("rollout_path"):
                return row
            return _merge_session_records(row, _load_rollout_session_record(thread_id))
    index_row = _load_session_index().get(thread_id)
    rollout_row = _load_rollout_session_record(thread_id)
    if not index_row:
        return rollout_row
    return _merge_session_records(
        {
            "id": thread_id,
            "title": index_row.get("thread_name") or "",
            "updated_at": index_row.get("updated_at") or "",
            "cwd": "",
        },
        rollout_row,
    )


def _count_saved_summaries(kind: str) -> int:
    root = _sidecar_root() / kind / "sessions"
    if not root.is_dir():
        return 0
    try:
        return sum(1 for _ in root.glob("*.json"))
    except OSError:
        return 0


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    last_error: OSError | None = None
    for attempt in range(6):
        temp = path.with_name(
            f"{path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.{attempt}.tmp"
        )
        try:
            with temp.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(temp, path)
            return
        except OSError as exc:
            last_error = exc
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            if attempt < 5:
                time.sleep(0.02)
    if last_error is not None:
        raise last_error


def _save_summary(kind: str, payload: dict[str, Any], *, thread_id: str, cwd: str = "") -> dict[str, str]:
    written: dict[str, str] = {}
    for label, path in _summary_paths(kind, thread_id=thread_id, cwd=cwd).items():
        try:
            _write_json(path, payload)
        except OSError as exc:
            _log(f"warning: failed to persist {kind} sidecar at {path}: {exc}")
            continue
        written[label] = str(path)
    return written


def _clear_summary(kind: str, *, thread_id: str = "", cwd: str = "") -> dict[str, str]:
    removed: dict[str, str] = {}
    paths: dict[str, Path] = {}
    if thread_id:
        paths.update(_summary_paths(kind, thread_id=thread_id))
    if cwd:
        paths.update(_summary_paths(kind, thread_id=thread_id or "latest", cwd=cwd))
    for label, path in paths.items():
        try:
            if path.is_file():
                path.unlink()
                removed[label] = str(path)
        except OSError:
            continue
    return removed


def _load_latest_summary(kind: str, *, thread_id: str = "", cwd: str = "") -> dict[str, Any] | None:
    candidates: list[Path] = []
    if thread_id:
        candidates.append(_summary_paths(kind, thread_id=thread_id).get("thread"))
    summary_cwd = cwd
    if not summary_cwd and thread_id:
        session = _load_session_record(thread_id)
        if session:
            summary_cwd = str(session.get("cwd") or "")
    if summary_cwd:
        project_key = _encode_project_cwd(summary_cwd)
        if project_key:
            candidates.append(_sidecar_root() / kind / "projects" / project_key / "latest.json")
    for path in candidates:
        if path is None or not path.is_file():
            continue
        try:
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except Exception:
            continue
    return None


def _latest_summaries(kind: str, *, limit: int = 10) -> list[dict[str, Any]]:
    root = _sidecar_root() / kind / "projects"
    if not root.is_dir():
        return []
    candidates = sorted(
        root.rglob("latest.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )[:limit]
    rows: list[dict[str, Any]] = []
    for path in candidates:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        rows.append(
            {
                "path": str(path),
                "thread_id": payload.get("thread_id"),
                "saved_at": payload.get("saved_at"),
                "last_user_prompt": payload.get("last_user_prompt"),
                "assistant_excerpt": payload.get("assistant_excerpt"),
                "token_usage": payload.get("token_usage"),
            }
        )
    return rows


def _summary_context_lines(summary: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    prompt = _collapse_line(str(summary.get("last_user_prompt") or ""))
    if prompt:
        lines.append(f"- last user goal: {prompt}")
    earlier = _collapse_line(str(summary.get("earlier_user_prompt") or ""))
    if earlier:
        lines.append(f"- previous user cue: {earlier}")
    assistant = _collapse_line(str(summary.get("assistant_excerpt") or ""), limit=320)
    if assistant:
        lines.append(f"- latest assistant result: {assistant}")
    token_usage = summary.get("token_usage")
    if isinstance(token_usage, dict):
        bits: list[str] = []
        for key in ("inputTokens", "cachedInputTokens", "outputTokens"):
            value = token_usage.get(key)
            if isinstance(value, int):
                bits.append(f"{key}={value}")
        if bits:
            lines.append("- token snapshot: " + ", ".join(bits))
    distilled_output = summary.get("distilled_output")
    if isinstance(distilled_output, dict):
        stats: list[str] = []
        line_count = distilled_output.get("line_count")
        char_count = distilled_output.get("char_count")
        if isinstance(line_count, int):
            stats.append(f"{line_count} lines")
        if isinstance(char_count, int):
            stats.append(f"{char_count} chars")
        if stats:
            lines.append("- large output distilled: " + ", ".join(stats))
        signals = distilled_output.get("signals")
        if isinstance(signals, list) and signals:
            lines.append("- output signals: " + "; ".join(_collapse_line(str(item), 120) for item in signals[:3]))
    return lines[:4]


def _resume_context_lines(summary: dict[str, Any], *, session: dict[str, Any] | None = None) -> list[str]:
    lines = _summary_context_lines(summary)
    if isinstance(session, dict):
        title = _collapse_line(str(session.get("title") or session.get("thread_name") or ""), 160)
        if title:
            lines.insert(0, f"- session title: {title}")
        cwd = _collapse_line(_normalize_cwd_for_display(str(session.get("cwd") or "")), 180)
        if cwd:
            lines.append(f"- session cwd: {cwd}")
        tokens_used = session.get("tokens_used")
        if isinstance(tokens_used, int):
            lines.append(f"- accumulated session tokens_used: {tokens_used}")
    return lines[:5]


def _summary_block(summary: dict[str, Any], *, template: str) -> str:
    lines = _summary_context_lines(summary)
    if not lines:
        return ""
    return template.format(body="\n".join(lines))


def _resume_summary_block(summary: dict[str, Any], *, session: dict[str, Any] | None = None) -> str:
    lines = _resume_context_lines(summary, session=session)
    if not lines:
        return ""
    return RESUME_SUMMARY_TEMPLATE.format(body="\n".join(lines))


def _output_distillation_block(summary: dict[str, Any]) -> str:
    distilled_output = summary.get("distilled_output")
    if not isinstance(distilled_output, dict):
        return ""
    lines: list[str] = []
    stats: list[str] = []
    line_count = distilled_output.get("line_count")
    char_count = distilled_output.get("char_count")
    if isinstance(line_count, int):
        stats.append(f"{line_count} lines")
    if isinstance(char_count, int):
        stats.append(f"{char_count} chars")
    if stats:
        lines.append("- large output distilled: " + ", ".join(stats))
    signal_counts = distilled_output.get("signal_counts")
    if isinstance(signal_counts, dict):
        count_bits: list[str] = []
        for key, label in (
            ("errors", "errors"),
            ("failures", "failures"),
            ("warnings", "warnings"),
            ("passes", "passes"),
        ):
            value = signal_counts.get(key)
            if isinstance(value, int) and value > 0:
                count_bits.append(f"{label}={value}")
        if count_bits:
            lines.append("- output counts: " + ", ".join(count_bits))
    signals = distilled_output.get("signals")
    if isinstance(signals, list) and signals:
        lines.append("- output signals: " + "; ".join(_collapse_line(str(item), 120) for item in signals[:3]))
    files = distilled_output.get("files")
    if isinstance(files, list) and files:
        lines.append("- output files: " + ", ".join(_collapse_line(str(item), 100) for item in files[:4]))
    head = _collapse_line(str(distilled_output.get("head") or ""), 180)
    if head:
        lines.append(f"- output head: {head}")
    tail = _collapse_line(str(distilled_output.get("tail") or ""), 180)
    if tail and tail != head:
        lines.append(f"- output tail: {tail}")
    if not lines:
        return ""
    return OUTPUT_DISTILLATION_TEMPLATE.format(body="\n".join(lines[:6]))


def _collect_keyword_lines(text: str, keywords: tuple[str, ...], *, limit: int = 4) -> list[str]:
    stripped = (text or "").strip()
    if not stripped:
        return []
    lines: list[str] = []
    for raw_line in stripped.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lowered = line.lower()
        if not any(keyword in lowered for keyword in keywords):
            continue
        collapsed = _collapse_line(line, 180)
        if not collapsed or collapsed in lines:
            continue
        lines.append(collapsed)
        if len(lines) >= limit:
            break
    return lines


def _extract_file_mentions(text: str, *, limit: int = 4) -> list[str]:
    stripped = (text or "").strip()
    if not stripped:
        return []
    candidates = re.findall(
        r"\b[\w./\\-]+\.(?:py|ts|tsx|js|jsx|json|md|txt|toml|yaml|yml|cpp|c|h|hpp|cs|rs|java|kt|swift)\b",
        stripped,
        flags=re.IGNORECASE,
    )
    seen: list[str] = []
    for candidate in candidates:
        collapsed = _collapse_line(candidate, 120)
        if collapsed and collapsed not in seen:
            seen.append(collapsed)
        if len(seen) >= limit:
            break
    return seen


def _build_chain_packets(
    *,
    last_user: str,
    assistant_text: str,
    distilled_output: dict[str, Any] | None = None,
) -> dict[str, Any]:
    packets: dict[str, Any] = {}
    combined_lower = f"{last_user}\n{assistant_text}".lower()
    distilled_signals: list[str] = []
    if isinstance(distilled_output, dict):
        raw_signals = distilled_output.get("signals")
        if isinstance(raw_signals, list):
            distilled_signals = [_collapse_line(str(item), 180) for item in raw_signals if str(item).strip()]

    test_lines = _collect_keyword_lines(
        assistant_text,
        ("failed", "error", "exception", "warning", "pytest", "ctest", "build", "test #"),
    )
    if (
        _looks_like_verification_prompt(last_user)
        or any(token in combined_lower for token in ("failed", "error", "pytest", "ctest", "build", "test"))
    ) and (test_lines or distilled_signals):
        packets["test_failure_packet"] = {
            "summary": "Recent test/build chain result",
            "signals": (test_lines or distilled_signals)[:4],
            "head": _collapse_line(str((distilled_output or {}).get("head") or ""), 180),
        }

    diff_lines = _collect_keyword_lines(
        assistant_text,
        ("git diff", "git status", "modified", "changed", "renamed", "deleted", "added", "staged", "unstaged"),
    )
    file_mentions = _extract_file_mentions(assistant_text)
    if (
        _looks_like_commit_prompt(last_user)
        or any(token in combined_lower for token in ("git diff", "git status", "modified", "changed", "staged", "unstaged", "commit"))
    ) and (diff_lines or file_mentions):
        packets["diff_status_packet"] = {
            "summary": "Recent diff/status chain result",
            "signals": diff_lines[:4],
            "files": file_mentions[:4],
        }
    return packets


def _chain_packets_block(summary: dict[str, Any]) -> str:
    packets = summary.get("chain_packets")
    if not isinstance(packets, dict):
        return ""
    order = ("test_failure_packet", "diff_status_packet")
    lines: list[str] = []
    for packet_id in order:
        packet = packets.get(packet_id)
        if not isinstance(packet, dict):
            continue
        label = _collapse_line(str(packet.get("summary") or packet_id.replace("_", " ")), 180)
        if label:
            lines.append(f"- {label}")
        signals = packet.get("signals")
        if isinstance(signals, list) and signals:
            signal_text = "; ".join(_collapse_line(str(item), 120) for item in signals[:3] if str(item).strip())
            if signal_text:
                lines.append(f"- signals: {signal_text}")
        files = packet.get("files")
        if isinstance(files, list) and files:
            file_text = ", ".join(_collapse_line(str(item), 100) for item in files[:4] if str(item).strip())
            if file_text:
                lines.append(f"- touched files: {file_text}")
        head = _collapse_line(str(packet.get("head") or ""), 180)
        if head:
            lines.append(f"- leading signal: {head}")
    if not lines:
        return ""
    return CHAIN_PACKET_TEMPLATE.format(body="\n".join(lines[:6]))


def classify_task_route(prompt: str, *, has_summary_context: bool = False) -> dict[str, Any]:
    if task_family_store.has_deep_intent(prompt):
        return {
            "class": "deep",
            "reasons": ["deep-intent-guard"],
            "has_summary_context": has_summary_context,
        }
    family_match = task_family_store.classify_prompt(prompt, provider="codex")
    if family_match.get("family_id"):
        route_class = str(family_match.get("class") or "standard")
        if family_match.get("family_id") == "continue_general" and has_summary_context and route_class == "cheap-candidate":
            route_class = "safe-cheap"
            reasons = list(family_match.get("reasons") or [])
            reasons.append("summary-context")
        else:
            reasons = list(family_match.get("reasons") or [])
        return {
            "class": route_class,
            "reasons": reasons,
            "has_summary_context": has_summary_context,
            "family_id": family_match.get("family_id") or "",
            "confidence": float(family_match.get("confidence") or 0.0),
            "match_kind": family_match.get("match_kind") or "family-db",
            "promotion_source": family_match.get("promotion_source") or "",
        }
    stripped = (prompt or "").strip()
    if not stripped:
        return {
            "class": "standard",
            "reasons": ["no explicit prompt"],
            "has_summary_context": has_summary_context,
        }
    if any(pattern.search(stripped) for pattern in DEEP_PROMPT_PATTERNS):
        return {
            "class": "deep",
            "reasons": ["deep-keyword"],
            "has_summary_context": has_summary_context,
        }
    if any(pattern.search(stripped) for pattern in SAFE_CHEAP_PROMPT_PATTERNS):
        reasons = ["safe-cheap-pattern"]
        if has_summary_context:
            reasons.append("summary-context")
        return {
            "class": "safe-cheap",
            "reasons": reasons,
            "has_summary_context": has_summary_context,
        }
    if any(pattern.search(stripped) for pattern in CHEAP_CANDIDATE_PROMPT_PATTERNS):
        return {
            "class": "cheap-candidate",
            "reasons": ["cheap-candidate-pattern"],
            "has_summary_context": has_summary_context,
        }
    return {
        "class": "standard",
        "reasons": ["default-standard"],
        "has_summary_context": has_summary_context,
    }


def _routing_sidecar_payload(
    *,
    prompt: str,
    route: dict[str, Any],
    model: str,
    reasoning_effort: str,
    gemini: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "prompt": _collapse_line(prompt, 500),
        "class": route.get("class"),
        "reasons": route.get("reasons", []),
        "family_id": route.get("family_id", ""),
        "confidence": route.get("confidence", 0.0),
        "match_kind": route.get("match_kind", ""),
        "promotion_source": route.get("promotion_source", ""),
        "model": model,
        "reasoning_effort": reasoning_effort,
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "profile": _profile_name_for_payload(),
    }
    if gemini:
        payload["gemini"] = gemini
    return payload


def _gemini_cli_health() -> dict[str, Any]:
    exe = shutil.which("gemini")
    home = Path.home() / ".gemini"
    account_path = home / "google_accounts.json"
    state_path = home / "state.json"
    circuit_path = home / "wizard_circuit_breaker.json"
    result: dict[str, Any] = {
        "executable": exe or "",
        "account_file": str(account_path),
        "state_file": str(state_path),
        "available": bool(exe),
        "authenticated": account_path.is_file(),
        "enabled": _gemini_helper_enabled(),
        "circuit_open": False,
    }
    if circuit_path.is_file():
        try:
            payload = json.loads(circuit_path.read_text(encoding="utf-8"))
        except Exception:
            payload = {}
        if isinstance(payload, dict) and payload.get("open"):
            result["circuit_open"] = True
            result["circuit_reason"] = str(payload.get("reason") or "")
    return result


def _choose_codex_route_settings(prompt: str, *, has_summary_context: bool = False) -> dict[str, Any]:
    route = classify_task_route(prompt, has_summary_context=has_summary_context)
    route_class = str(route.get("class") or "standard")
    model = ""
    reasoning_effort = ""
    if route_class in {"safe-cheap", "cheap-candidate"}:
        reasoning_effort = _default_codex_reasoning_effort(route_class)
    if route_class == "safe-cheap":
        model = _default_codex_safe_model()
    return {
        "route": route,
        "model": model,
        "reasoning_effort": reasoning_effort,
        "gemini": _gemini_cli_health(),
    }


def _looks_like_commit_prompt(prompt: str) -> bool:
    stripped = (prompt or "").strip()
    if not stripped or stripped.startswith("/"):
        return False
    return any(pattern.search(stripped) for pattern in COMMIT_PROMPT_PATTERNS)


def _looks_like_verification_prompt(prompt: str) -> bool:
    stripped = (prompt or "").strip()
    if not stripped or stripped.startswith("/"):
        return False
    return any(pattern.search(stripped) for pattern in VERIFICATION_PROMPT_PATTERNS)


def _not_green_signals(text: str) -> list[str]:
    stripped = (text or "").strip()
    if not stripped:
        return []
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    joined = "\n".join(lines)
    lowered = joined.lower()
    signal_patterns = (
        r"\bnot\s+green\b",
        r"\bstill\s+not\s+(?:green|passing|fixed)\b",
        r"\b(?:test|tests|pytest|ctest|build|verification|check|checks)\b[^\n]{0,120}\b(?:failed|failing|failure|error|not passing)\b",
        r"\b(?:failed|failing|failure|error)\b[^\n]{0,120}\b(?:test|tests|pytest|ctest|build|verification|check|checks)\b",
        r"\b\d+\s+failed\b",
        r"\bfailed:\s+\d+\b",
        r"\b(?:pytest|ctest|test|build)[^\n]{0,120}\btraceback \(most recent call last\):",
        r"\bassertionerror\b[^\n]{0,120}\b(?:pytest|ctest|test|build)\b",
    )
    if re.search(r"\b0\s+failed\b", lowered) and not re.search(r"\b[1-9]\d*\s+failed\b", lowered):
        lowered_without_zero_failed = re.sub(r"\b0\s+failed\b", "", lowered)
    else:
        lowered_without_zero_failed = lowered
    if not any(re.search(pattern, lowered_without_zero_failed) for pattern in signal_patterns):
        return []
    signals = _collect_keyword_lines(
        joined,
        ("not green", "failed", "failing", "failure", "error", "traceback", "pytest", "ctest", "build", "assertion"),
        limit=4,
    )
    return signals or ["verification is not green"]


def _looks_green_verification(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered:
        return False
    if _not_green_signals(text):
        return False
    return bool(re.search(
        r"\b(?:all tests passed|tests passed|ctest passed|pytest passed|build passed|checks passed|verification (?:passed|clean|green)|0 failed)\b",
        lowered,
    ))


def _should_capture_verification_summary(prompt: str, assistant_text: str) -> bool:
    if _looks_like_verification_prompt(prompt):
        return True
    lowered = assistant_text.lower()
    return any(token in lowered for token in ("test", "passed", "failed", "build", "ctest", "pytest"))


def _should_capture_not_green_summary(prompt: str, assistant_text: str) -> bool:
    if not _should_capture_verification_summary(prompt, assistant_text):
        return False
    return bool(_not_green_signals(assistant_text))


def _looks_like_live_runtime_prompt(prompt: str) -> bool:
    stripped = (prompt or "").strip()
    if not stripped or stripped.startswith("/"):
        return False
    return any(pattern.search(stripped) for pattern in LIVE_RUNTIME_PROMPT_PATTERNS)


def _should_capture_live_runtime_summary(prompt: str, assistant_text: str) -> bool:
    if _looks_like_live_runtime_prompt(prompt):
        return True
    lowered = assistant_text.lower()
    return any(
        token in lowered
        for token in ("runtime", "session", "window", "gui", "screenshot", "visual", "crash", "stuck", "error")
    )


def _distill_output_text(text: str) -> dict[str, Any] | None:
    stripped = (text or "").strip()
    if not stripped:
        return None
    lines = [line.rstrip() for line in stripped.splitlines() if line.strip()]
    if len(stripped) < 800 and len(lines) < 12:
        return None
    signal_lines: list[str] = []
    signal_counts = {
        "errors": 0,
        "failures": 0,
        "warnings": 0,
        "passes": 0,
        "build_or_test": 0,
    }
    pass_signal_re = re.compile(r"\b(?:passed|success|ok)\b|\bpass\s*:", re.I)

    def remove_zero_status_forms(value: str, category: str) -> str:
        patterns = {
            "errors": (
                r"\b0\s+errors?\b",
                r"\bno\s+errors?\b",
                r"\bwithout\s+errors?\b",
            ),
            "failures": (
                r"\b0\s+(?:failed|failures?)\b",
                r"\bfailed\s*:\s*0\b",
                r"\bno\s+(?:failed|failures?)\b",
                r"\bwithout\s+failures?\b",
            ),
            "warnings": (
                r"\b0\s+warnings?\b",
                r"\bno\s+warnings?\b",
                r"\bwithout\s+warnings?\b",
            ),
        }
        for pattern in patterns[category]:
            value = re.sub(pattern, "", value, flags=re.I)
        return value

    def has_error_signal(line: str) -> bool:
        lowered = line.lower()
        if any(token in lowered for token in ("exception", "traceback", "fatal", "panic", "assertionerror")):
            return True
        if re.search(r"\b[1-9]\d*\s+errors?\b", lowered):
            return True
        return bool(re.search(r"\berrors?\b", remove_zero_status_forms(lowered, "errors")))

    def has_failure_signal(line: str) -> bool:
        lowered = line.lower()
        if "assertion" in lowered:
            return True
        if re.search(r"\b[1-9]\d*\s+(?:failed|failures?)\b", lowered):
            return True
        if re.search(r"\bfailed\s*:\s*[1-9]\d*\b", lowered):
            return True
        return bool(re.search(r"\b(?:fail|failed|failure|failures)\b", remove_zero_status_forms(lowered, "failures")))

    def has_warning_signal(line: str) -> bool:
        lowered = line.lower()
        if re.search(r"\b[1-9]\d*\s+warnings?\b", lowered):
            return True
        return bool(re.search(r"\bwarnings?\b", remove_zero_status_forms(lowered, "warnings")))

    for line in lines:
        lowered = line.lower()
        has_error = has_error_signal(line)
        has_failure = has_failure_signal(line)
        has_warning = has_warning_signal(line)
        has_pass = bool(pass_signal_re.search(line))
        has_build_or_test = any(token in lowered for token in ("build", "test", "pytest", "ctest", "cargo test"))
        if has_error:
            signal_counts["errors"] += 1
        if has_failure:
            signal_counts["failures"] += 1
        if has_warning:
            signal_counts["warnings"] += 1
        if has_pass:
            signal_counts["passes"] += 1
        if has_build_or_test:
            signal_counts["build_or_test"] += 1
        if has_error or has_failure or has_warning or has_pass or has_build_or_test:
            summary = _collapse_line(line, 180)
            if summary and summary not in signal_lines:
                signal_lines.append(summary)
    head = _collapse_line(lines[0], 180) if lines else ""
    tail = _collapse_line(lines[-1], 180) if lines else ""
    return {
        "char_count": len(stripped),
        "line_count": len(lines),
        "sha256": hashlib.sha256(stripped.encode("utf-8", errors="replace")).hexdigest(),
        "head": head,
        "tail": tail,
        "signals": signal_lines[:8],
        "signal_counts": signal_counts,
        "files": _extract_file_mentions(stripped, limit=6),
    }


def _build_turn_summary_payload(
    *,
    thread_id: str,
    cwd: str,
    last_user: str,
    earlier_user: str,
    assistant_text: str,
    token_usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "thread_id": thread_id,
        "cwd": cwd,
        "profile": _profile_name_for_payload(),
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "last_user_prompt": _collapse_line(last_user, 800),
        "earlier_user_prompt": _collapse_line(earlier_user, 800),
        "assistant_excerpt": _collapse_line(assistant_text, 1200),
    }
    distilled = _distill_output_text(assistant_text)
    if distilled:
        payload["distilled_output"] = distilled
    chain_packets = _build_chain_packets(
        last_user=last_user,
        assistant_text=assistant_text,
        distilled_output=distilled,
    )
    if chain_packets:
        payload["chain_packets"] = chain_packets
    not_green_signals = _not_green_signals(assistant_text)
    if not_green_signals:
        payload["not_green_signals"] = not_green_signals
    if token_usage:
        payload["token_usage"] = token_usage
    return payload


def _persist_turn_sidecars(
    *,
    thread_id: str,
    cwd: str,
    last_user: str,
    earlier_user: str,
    assistant_text: str,
    token_usage: dict[str, Any] | None = None,
) -> dict[str, dict[str, str]]:
    if not thread_id or not assistant_text.strip():
        return {}
    payload = _build_turn_summary_payload(
        thread_id=thread_id,
        cwd=cwd,
        last_user=last_user,
        earlier_user=earlier_user,
        assistant_text=assistant_text,
        token_usage=token_usage,
    )
    written = {
        "continuation": _save_summary("continuation", payload, thread_id=thread_id, cwd=cwd),
        "resume_summary": _save_summary("resume_summary", payload, thread_id=thread_id, cwd=cwd),
    }
    if _should_capture_verification_summary(last_user, assistant_text):
        written["verification"] = _save_summary("verification", payload, thread_id=thread_id, cwd=cwd)
    if _should_capture_not_green_summary(last_user, assistant_text):
        written["not_green"] = _save_summary("not_green", payload, thread_id=thread_id, cwd=cwd)
    elif _should_capture_verification_summary(last_user, assistant_text) and _looks_green_verification(assistant_text):
        cleared = _clear_summary("not_green", thread_id=thread_id, cwd=cwd)
        if cleared:
            written["not_green_cleared"] = cleared
    if _should_capture_live_runtime_summary(last_user, assistant_text):
        written["live_runtime"] = _save_summary("live_runtime", payload, thread_id=thread_id, cwd=cwd)
    if payload.get("distilled_output"):
        written["output_distillation"] = _save_summary("output_distillation", payload, thread_id=thread_id, cwd=cwd)
    if payload.get("chain_packets"):
        written["chain_packets"] = _save_summary("chain_packets", payload, thread_id=thread_id, cwd=cwd)
    return written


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


def _rewrite_prompt_with_local_summaries(
    prompt: str,
    *,
    thread_id: str = "",
    cwd: str = "",
    inject_resume_summary: bool = False,
) -> str:
    if not prompt.strip():
        return prompt
    input_items = [{"type": "text", "text": prompt}]
    blocks_to_inject: list[tuple[str, str]] = []
    content_scope_block = _content_scope_block()
    if content_scope_block:
        blocks_to_inject.append(("<codex-content-scope>", content_scope_block))
    if inject_resume_summary and _profile_prefers_compact_resume():
        summary = _load_latest_summary("resume_summary", thread_id=thread_id, cwd=cwd)
        if summary:
            block = _resume_summary_block(summary, session=_load_session_record(thread_id))
            if block.strip():
                blocks_to_inject.append(("<codex-resume-summary>", block))
    if should_inject_continuation(prompt):
        not_green_summary = _load_latest_summary("not_green", thread_id=thread_id, cwd=cwd)
        if not_green_summary:
            block = _summary_block(not_green_summary, template=NOT_GREEN_SUMMARY_TEMPLATE)
            if block.strip():
                blocks_to_inject.append(("<codex-not-green>", block))
        summary = _load_latest_summary("continuation", thread_id=thread_id, cwd=cwd)
        if summary:
            block = _summary_block(summary, template=CONTINUATION_SUMMARY_TEMPLATE)
            if block.strip():
                blocks_to_inject.append(("<codex-continuation-summary>", block))
        if _profile_allows_optional_context():
            output_summary = _load_latest_summary("output_distillation", thread_id=thread_id, cwd=cwd)
            if output_summary:
                block = _output_distillation_block(output_summary)
                if block.strip():
                    blocks_to_inject.append(("<codex-output-distillation>", block))
            chain_summary = _load_latest_summary("chain_packets", thread_id=thread_id, cwd=cwd)
            if chain_summary:
                block = _chain_packets_block(chain_summary)
                if block.strip():
                    blocks_to_inject.append(("<codex-chain-packets>", block))
        blocks_to_inject.append(("<codex-continuation>", CONTINUATION_BLOCK))
    else:
        if _profile_allows_optional_context() and (
            _looks_like_commit_prompt(prompt) or _looks_like_verification_prompt(prompt)
        ):
            not_green_summary = _load_latest_summary("not_green", thread_id=thread_id, cwd=cwd)
            if not_green_summary:
                block = _summary_block(not_green_summary, template=NOT_GREEN_SUMMARY_TEMPLATE)
                if block.strip():
                    blocks_to_inject.append(("<codex-not-green>", block))
        if _profile_allows_optional_context() and _looks_like_commit_prompt(prompt):
            summary = _load_latest_summary("verification", thread_id=thread_id, cwd=cwd)
            if summary:
                block = _summary_block(summary, template=VERIFICATION_SUMMARY_TEMPLATE)
                if block.strip():
                    blocks_to_inject.append(("<codex-verification-summary>", block))
            chain_summary = _load_latest_summary("chain_packets", thread_id=thread_id, cwd=cwd)
            if chain_summary:
                block = _chain_packets_block(chain_summary)
                if block.strip():
                    blocks_to_inject.append(("<codex-chain-packets>", block))
        if _profile_allows_optional_context() and _looks_like_verification_prompt(prompt):
            chain_summary = _load_latest_summary("chain_packets", thread_id=thread_id, cwd=cwd)
            if chain_summary:
                block = _chain_packets_block(chain_summary)
                if block.strip():
                    blocks_to_inject.append(("<codex-chain-packets>", block))
        if _profile_allows_optional_context() and _looks_like_live_runtime_prompt(prompt):
            runtime_summary = _load_latest_summary("live_runtime", thread_id=thread_id, cwd=cwd)
            if runtime_summary:
                block = _summary_block(runtime_summary, template=LIVE_RUNTIME_SUMMARY_TEMPLATE)
                if block.strip():
                    blocks_to_inject.append(("<codex-live-runtime-summary>", block))
        if should_inject_auto_continue(prompt):
            blocks_to_inject.append(("<codex-auto-continue>", AUTO_CONTINUE_BLOCK))
    rewritten = input_items
    for marker, block in reversed(blocks_to_inject):
        rewritten = inject_instruction_block(rewritten, block=block, marker=marker)
    return str(rewritten[0]["text"])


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


def classify_visual_prompt(prompt: str) -> dict[str, Any] | None:
    stripped = (prompt or "").strip()
    if not stripped or stripped.startswith("/"):
        return None

    lowered = stripped.lower()
    app_hits: list[str] = []
    inspect_hits: list[str] = []
    interact_hits: list[str] = []

    app_keywords = {
        "notepad": "notepad",
        "calculator": "calculator",
        "edge": "browser",
        "chrome": "browser",
        "browser": "browser",
        "terminal": "terminal",
        "window": "window",
        "screen": "screen",
        "explorer": "explorer",
        "file explorer": "explorer",
    }
    inspect_keywords = (
        "visible",
        "on screen",
        "screenshot",
        "ocr",
        "describe",
        "inspect",
        "what is on screen",
        "what changed",
    )
    interact_keywords = (
        "click",
        "button",
        "type",
        "enter text",
        "send keys",
        "open ",
        "launch ",
    )

    for pattern, label in app_keywords.items():
        if pattern in lowered and label not in app_hits:
            app_hits.append(label)
    for pattern in inspect_keywords:
        if pattern in lowered:
            inspect_hits.append(pattern)
    for pattern in interact_keywords:
        if pattern in lowered:
            interact_hits.append(pattern)

    if not app_hits and not inspect_hits and not interact_hits:
        return None
    if not app_hits and not any(token in lowered for token in ("window", "screen", "visible")):
        return None

    mode = "inspect"
    if interact_hits:
        mode = "interact"
    return {
        "mode": mode,
        "apps": app_hits,
        "reasons": [*app_hits, *inspect_hits, *interact_hits][:6],
    }


def should_inject_visual_guidance(prompt: str) -> bool:
    if os.environ.get("WIZARD_CODEX_DISABLE_VISUAL_GUIDANCE") == "1":
        return False
    return classify_visual_prompt(prompt) is not None


def visual_guidance_block(prompt: str) -> str:
    classification = classify_visual_prompt(prompt)
    if classification is None:
        return ""
    reasons = ", ".join(classification["reasons"]) or "live visual request"
    return VISUAL_GUIDANCE_BLOCK_TEMPLATE.format(
        mode=_ascii_safe(str(classification["mode"])),
        reasons=_ascii_safe(reasons),
    )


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
    thread_token_usage: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_thread_requests: dict[str, dict[str, Any]] = field(default_factory=dict)
    active_thread_id: str = ""
    current_turn_text: str = ""
    stop_hook_auto_steers: dict[str, int] = field(default_factory=dict)
    synthetic_request_counter: Any = field(default_factory=lambda: count(1))
    thread_recent_prompts: dict[str, list[str]] = field(default_factory=dict)
    resume_summary_pending: set[str] = field(default_factory=set)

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

    def set_thread_token_usage(self, thread_id: str, usage: dict[str, Any]):
        if not thread_id or not isinstance(usage, dict):
            return
        with self.lock:
            self.thread_token_usage[thread_id] = dict(usage)

    def resolve_thread_token_usage(self, thread_id: str) -> dict[str, Any] | None:
        with self.lock:
            usage = self.thread_token_usage.get(thread_id)
            return dict(usage) if usage else None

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

    def mark_resume_summary_pending(self, thread_id: str):
        if not thread_id:
            return
        with self.lock:
            self.resume_summary_pending.add(thread_id)

    def consume_resume_summary_pending(self, thread_id: str) -> bool:
        if not thread_id:
            return False
        with self.lock:
            if thread_id not in self.resume_summary_pending:
                return False
            self.resume_summary_pending.discard(thread_id)
            return True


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
            if pending and pending.get("method") in {"thread/resume", "thread/fork"}:
                state.mark_resume_summary_pending(str(thread_id or ""))
        usage = result.get("tokenUsage")
        if isinstance(usage, dict):
            thread_id = ""
            if isinstance(thread, dict):
                thread_id = str(thread.get("id") or "")
            if thread_id:
                state.set_thread_token_usage(thread_id, usage)
        return

    method = message.get("method")
    if method == "thread/started":
        params = message.get("params", {})
        if isinstance(params, dict) and isinstance(params.get("thread"), dict):
            thread = params["thread"]
            _record_thread_context(state, thread.get("id"), thread.get("cwd"))
        return
    if method == "thread/tokenUsage/updated":
        params = message.get("params", {})
        if not isinstance(params, dict):
            return
        thread_id = str(params.get("threadId") or "").strip()
        if not thread_id and isinstance(params.get("thread"), dict):
            thread_id = str(params["thread"].get("id") or "").strip()
        usage = params.get("tokenUsage")
        if isinstance(usage, dict) and thread_id:
            state.set_thread_token_usage(thread_id, usage)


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
    inject_resume_summary = state.consume_resume_summary_pending(thread_id) if thread_id else False
    blocks_to_inject: list[tuple[str, str]] = []
    run_preflight = should_run_preflight(prompt)
    if run_preflight:
        try:
            result = preflight_runner(
                prompt=prompt,
                cwd=cwd,
                session_id=thread_id,
                file_hints=_extract_file_hints(input_items, cwd),
            )
        except Exception as exc:
            _log(f"preflight failed for {method}: {exc}")
        else:
            if should_inject_preflight_result(result):
                block = result.get("preflight_block", "")
                if isinstance(block, str) and block.strip():
                    blocks_to_inject.append(("<codex-preflight>", block))

    if inject_resume_summary and _profile_prefers_compact_resume():
        summary = _load_latest_summary("resume_summary", thread_id=thread_id, cwd=cwd)
        if summary:
            block = _resume_summary_block(summary, session=_load_session_record(thread_id))
            if block.strip():
                blocks_to_inject.append(("<codex-resume-summary>", block))

    if should_inject_continuation(prompt):
        not_green_summary = _load_latest_summary("not_green", thread_id=thread_id, cwd=cwd)
        if not_green_summary:
            block = _summary_block(not_green_summary, template=NOT_GREEN_SUMMARY_TEMPLATE)
            if block.strip():
                blocks_to_inject.append(("<codex-not-green>", block))
        summary = _load_latest_summary("continuation", thread_id=thread_id, cwd=cwd)
        if summary:
            block = _summary_block(summary, template=CONTINUATION_SUMMARY_TEMPLATE)
            if block.strip():
                blocks_to_inject.append(("<codex-continuation-summary>", block))
        output_summary = _load_latest_summary("output_distillation", thread_id=thread_id, cwd=cwd)
        if output_summary:
            block = _output_distillation_block(output_summary)
            if block.strip():
                blocks_to_inject.append(("<codex-output-distillation>", block))
        chain_summary = _load_latest_summary("chain_packets", thread_id=thread_id, cwd=cwd)
        if chain_summary:
            block = _chain_packets_block(chain_summary)
            if block.strip():
                blocks_to_inject.append(("<codex-chain-packets>", block))
    elif _looks_like_commit_prompt(prompt):
        not_green_summary = _load_latest_summary("not_green", thread_id=thread_id, cwd=cwd)
        if not_green_summary:
            block = _summary_block(not_green_summary, template=NOT_GREEN_SUMMARY_TEMPLATE)
            if block.strip():
                blocks_to_inject.append(("<codex-not-green>", block))
        summary = _load_latest_summary("verification", thread_id=thread_id, cwd=cwd)
        if summary:
            block = _summary_block(summary, template=VERIFICATION_SUMMARY_TEMPLATE)
            if block.strip():
                blocks_to_inject.append(("<codex-verification-summary>", block))
        chain_summary = _load_latest_summary("chain_packets", thread_id=thread_id, cwd=cwd)
        if chain_summary:
            block = _chain_packets_block(chain_summary)
            if block.strip():
                blocks_to_inject.append(("<codex-chain-packets>", block))
    elif _looks_like_verification_prompt(prompt):
        not_green_summary = _load_latest_summary("not_green", thread_id=thread_id, cwd=cwd)
        if not_green_summary:
            block = _summary_block(not_green_summary, template=NOT_GREEN_SUMMARY_TEMPLATE)
            if block.strip():
                blocks_to_inject.append(("<codex-not-green>", block))
        chain_summary = _load_latest_summary("chain_packets", thread_id=thread_id, cwd=cwd)
        if chain_summary:
            block = _chain_packets_block(chain_summary)
            if block.strip():
                blocks_to_inject.append(("<codex-chain-packets>", block))

    if _looks_like_live_runtime_prompt(prompt):
        runtime_summary = _load_latest_summary("live_runtime", thread_id=thread_id, cwd=cwd)
        if runtime_summary:
            block = _summary_block(runtime_summary, template=LIVE_RUNTIME_SUMMARY_TEMPLATE)
            if block.strip():
                blocks_to_inject.append(("<codex-live-runtime-summary>", block))

    if should_inject_visual_guidance(prompt):
        block = visual_guidance_block(prompt)
        if block.strip():
            blocks_to_inject.append(("<codex-visual-guidance>", block))

    if should_inject_continuation(prompt):
        blocks_to_inject.append(("<codex-continuation>", CONTINUATION_BLOCK))
    elif should_inject_auto_continue(prompt):
        blocks_to_inject.append(("<codex-auto-continue>", AUTO_CONTINUE_BLOCK))

    rewritten_input = input_items
    for marker, block in reversed(blocks_to_inject):
        rewritten_input = inject_instruction_block(
            rewritten_input,
            block=block,
            marker=marker,
        )

    request_rewritten = rewritten_input != input_items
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
    last_user, earlier_user = state.recent_prompts(thread_id)
    hook_block = _run_stop_hooks_for_completed_turn(
        thread_id=thread_id,
        turn_text=turn_text,
        cwd=state.resolve_thread_cwd(thread_id),
        last_user=last_user,
        earlier_user=earlier_user,
        stop_hook_runner=stop_hook_runner,
    )
    if not hook_block:
        _persist_turn_sidecars(
            thread_id=thread_id,
            cwd=state.resolve_thread_cwd(thread_id),
            last_user=last_user,
            earlier_user=earlier_user,
            assistant_text=turn_text,
            token_usage=state.resolve_thread_token_usage(thread_id),
        )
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


def _parse_wrapper_args(argv: list[str]) -> tuple[str | None, str | None, str | None, list[str]]:
    profile: str | None = None
    permission_mode: str | None = None
    content_scope: str | None = None
    forwarded: list[str] = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--wizard-profile" and index + 1 < len(argv):
            profile = argv[index + 1].strip().lower()
            index += 2
            continue
        if arg.startswith("--wizard-profile="):
            profile = arg.split("=", 1)[1].strip().lower()
            index += 1
            continue
        if arg == "--wizard-permission-mode" and index + 1 < len(argv):
            permission_mode = argv[index + 1].strip().lower()
            index += 2
            continue
        if arg.startswith("--wizard-permission-mode="):
            permission_mode = arg.split("=", 1)[1].strip().lower()
            index += 1
            continue
        if arg == "--wizard-content-scope" and index + 1 < len(argv):
            content_scope = argv[index + 1].strip().lower()
            index += 2
            continue
        if arg.startswith("--wizard-content-scope="):
            content_scope = arg.split("=", 1)[1].strip().lower()
            index += 1
            continue
        forwarded.append(arg)
        index += 1
    return profile, permission_mode, content_scope, forwarded


def _apply_wrapper_profile(
    profile: str | None,
    permission_mode: str | None = None,
    content_scope: str | None = None,
) -> dict[str, str]:
    normalized = (profile or _current_profile()).strip().lower()
    if normalized not in PROFILE_NAMES:
        normalized = "full"
    normalized_permission_mode = (permission_mode or _current_permission_mode()).strip().lower()
    if normalized_permission_mode not in PERMISSION_MODES:
        normalized_permission_mode = "full_permissions"
    normalized_content_scope = (content_scope or _current_content_scope()).strip().lower()
    if normalized_content_scope not in CONTENT_SCOPES:
        normalized_content_scope = "narrow_engineering"
    env_updates = {
        "WIZARD_CODEX_PROFILE": normalized,
        "WIZARD_CODEX_PERMISSION_MODE": normalized_permission_mode,
        "WIZARD_CODEX_CONTENT_SCOPE": normalized_content_scope,
    }
    if normalized_permission_mode == "full_permissions":
        # Full-permissions mode is meant to minimize wrapper-induced churn.
        env_updates["WIZARD_CODEX_STOP_HOOK_MAX_AUTO_STEERS"] = "0"
        env_updates["WIZARD_CODEX_STOP_HOOKS"] = ""
    return env_updates


def _permission_mode_cli_settings(permission_mode: str) -> tuple[str, str]:
    if permission_mode == "guarded":
        return "workspace-write", "on-request"
    return "danger-full-access", "never"


def _inject_permission_mode_cli_args(args: list[str]) -> list[str]:
    rewritten = list(args)
    if not rewritten or rewritten[0] == "help" or any(arg in {"-h", "--help"} for arg in rewritten):
        return rewritten
    permission_mode = _current_permission_mode()
    sandbox_mode, approval_policy = _permission_mode_cli_settings(permission_mode)
    if not _has_cli_option(rewritten, {"-s", "--sandbox"}):
        rewritten = ["--sandbox", sandbox_mode, *rewritten]
    if not _has_cli_option(rewritten, {"-a", "--ask-for-approval"}):
        rewritten = ["--ask-for-approval", approval_policy, *rewritten]
    return rewritten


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


def _top_level_prompt(args: list[str]) -> str:
    if not args:
        return ""
    first = args[0]
    if first in CODEX_TOP_LEVEL_COMMANDS:
        return ""
    for index, arg in enumerate(args):
        if index == 0 and arg.startswith("-"):
            continue
        if arg.startswith("-"):
            continue
        return arg.strip()
    return ""


def _has_cli_option(args: list[str], option_names: set[str]) -> bool:
    for arg in args:
        if arg in option_names:
            return True
        if any(arg.startswith(name + "=") for name in option_names if name.startswith("--")):
            return True
    return False


def _inject_codex_route_args(args: list[str], prompt: str, *, has_summary_context: bool) -> tuple[list[str], dict[str, Any]]:
    settings = _choose_codex_route_settings(prompt, has_summary_context=has_summary_context)
    rewritten = list(args)
    model = str(settings.get("model") or "")
    reasoning_effort = str(settings.get("reasoning_effort") or "")
    if model and not _has_cli_option(rewritten, {"-m", "--model"}):
        rewritten = ["-m", model, *rewritten]
    if reasoning_effort and not any("reasoning_effort" in arg for arg in rewritten if arg.startswith("-c")):
        rewritten = ["-c", f'reasoning_effort="{reasoning_effort}"', *rewritten]
    return rewritten, settings


def _rewrite_exec_prompt_args(args: list[str], stdin_text: str) -> tuple[list[str], str, str]:
    prompt_text = _extract_exec_prompt(args, stdin_text)
    if not prompt_text:
        return list(args), stdin_text, prompt_text
    rewritten_prompt = _rewrite_prompt_with_local_summaries(
        prompt_text,
        cwd=os.getcwd(),
    )
    if rewritten_prompt == prompt_text:
        return list(args), stdin_text, prompt_text
    rewritten_args = list(args)
    if any(arg == "-" for arg in rewritten_args):
        return rewritten_args, rewritten_prompt, prompt_text
    for index in range(len(rewritten_args) - 1, 0, -1):
        arg = rewritten_args[index]
        if arg.startswith("-"):
            continue
        rewritten_args[index] = rewritten_prompt
        break
    return rewritten_args, stdin_text, prompt_text


def _parse_jsonl_events(stdout_text: str) -> tuple[str, str, list[str], dict[str, Any] | None]:
    thread_id = ""
    last_message = ""
    lines: list[str] = []
    token_usage: dict[str, Any] | None = None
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
        if payload.get("type") == "turn.completed":
            usage = payload.get("usage")
            if isinstance(usage, dict):
                token_usage = usage
    return thread_id, last_message, lines, token_usage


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
    downstream_args, stdin_text, prompt_text = _rewrite_exec_prompt_args(downstream_args, stdin_text)
    routing_settings: dict[str, Any] | None = None
    if prompt_text:
        downstream_args, routing_settings = _inject_codex_route_args(
            downstream_args,
            prompt_text,
            has_summary_context=_profile_allows_optional_context(),
        )

    completed = subprocess.run(
        _build_windows_command(real_executable, downstream_args),
        input=stdin_text if stdin_text else None,
        capture_output=True,
        text=True,
        check=False,
    )

    thread_id, last_message, lines, token_usage = _parse_jsonl_events(completed.stdout or "")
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
            resumed_thread_id, resumed_message, resumed_lines, resumed_usage = _parse_jsonl_events(resume.stdout or "")
            if resumed_thread_id:
                thread_id = resumed_thread_id
            if resumed_message:
                final_message = resumed_message
            if resumed_lines:
                final_lines.extend(resumed_lines)
            if isinstance(resumed_usage, dict):
                token_usage = resumed_usage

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
    if prompt_text and isinstance(routing_settings, dict):
        _save_summary(
            "routing_decision",
            _routing_sidecar_payload(
                prompt=prompt_text,
                route=routing_settings["route"],
                model=str(routing_settings.get("model") or ""),
                reasoning_effort=str(routing_settings.get("reasoning_effort") or ""),
                gemini=routing_settings.get("gemini") if isinstance(routing_settings.get("gemini"), dict) else None,
            ),
            thread_id=thread_id or "exec",
            cwd=os.getcwd(),
        )
    _persist_turn_sidecars(
        thread_id=thread_id,
        cwd=os.getcwd(),
        last_user=prompt_text,
        earlier_user="",
        assistant_text=final_message,
        token_usage=token_usage if isinstance(token_usage, dict) else None,
    )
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


def diagnose_cache() -> dict[str, Any]:
    import codex_workflow_audit

    return codex_workflow_audit.cache_hotspots(since_days=7, agent="codex")


def diagnose_tokens() -> dict[str, Any]:
    return {
        "continuation": _latest_summaries("continuation"),
        "verification": _latest_summaries("verification"),
        "not_green": _latest_summaries("not_green"),
        "live_runtime": _latest_summaries("live_runtime"),
        "output_distillation": _latest_summaries("output_distillation"),
        "chain_packets": _latest_summaries("chain_packets"),
        "resume_summary": _latest_summaries("resume_summary"),
    }


def diagnose_continuation() -> dict[str, Any]:
    return {"summaries": _latest_summaries("continuation")}


def diagnose_runtime() -> dict[str, Any]:
    return {"summaries": _latest_summaries("live_runtime")}


def diagnose_chains() -> dict[str, Any]:
    return {"summaries": _latest_summaries("chain_packets")}


def diagnose_history() -> dict[str, Any]:
    import codex_workflow_audit

    return codex_workflow_audit.codex_history_report()


def diagnose_resume(thread_id: str = "") -> dict[str, Any]:
    state_path = _state_db_path()
    index_path = _session_index_path()
    latest_summary = _load_latest_summary("resume_summary", thread_id=thread_id) if thread_id else None
    return {
        "state_db": {"path": str(state_path), "exists": state_path.is_file()},
        "session_index": {"path": str(index_path), "exists": index_path.is_file()},
        "resume_summary_count": _count_saved_summaries("resume_summary"),
        "latest_resume_summary": latest_summary,
        "session_record": _load_session_record(thread_id) if thread_id else None,
        "profile": _current_profile(),
        "prefers_compact_resume": _profile_prefers_compact_resume(),
    }


def diagnose_compact(thread_id: str = "") -> dict[str, Any]:
    summary = _load_latest_summary("resume_summary", thread_id=thread_id) if thread_id else None
    if not summary:
        summaries = _latest_summaries("resume_summary", limit=1)
        summary = summaries[0] if summaries else None
    return {
        "profile": _current_profile(),
        "prefers_compact_resume": _profile_prefers_compact_resume(),
        "allows_optional_context": _profile_allows_optional_context(),
        "latest_resume_summary": summary,
    }


def diagnose_routing(prompt: str) -> dict[str, Any]:
    settings = _choose_codex_route_settings(prompt, has_summary_context=bool(_profile_allows_optional_context()))
    return _routing_sidecar_payload(
        prompt=prompt,
        route=settings["route"],
        model=str(settings.get("model") or ""),
        reasoning_effort=str(settings.get("reasoning_effort") or ""),
        gemini=settings.get("gemini") if isinstance(settings.get("gemini"), dict) else None,
    )


def diagnose_task_families() -> dict[str, Any]:
    return {
        "families": task_family_store.list_families(provider="codex"),
        "eval_stats": task_family_store.family_eval_stats("codex"),
    }


def diagnose_skills(prompt: str = "") -> dict[str, Any]:
    cwd = os.getcwd()
    hint = load_latest_skill_hint("codex", cwd=cwd)
    valid, reason = skill_hint_valid(hint, cwd=cwd, prompt=prompt)
    generated = build_skill_hint("codex", prompt, cwd=cwd, source="diagnostic") if prompt else None
    used_generated_hint = False
    if generated:
        save_skill_hint("codex", generated, cwd=cwd)
        hint = generated
        valid = True
        reason = "generated"
        used_generated_hint = True
    return {
        "hint": hint or {},
        "valid": valid,
        "reason": reason,
        "used_generated_hint": used_generated_hint,
        "generated_for_prompt": generated or {},
    }


def list_sessions(limit: int = 25) -> dict[str, Any]:
    threads = _load_state_threads(limit=limit)
    index_rows = _load_session_index()
    rows: list[dict[str, Any]] = []
    for row in threads:
        thread_id = str(row.get("id") or "")
        latest_resume = _load_latest_summary("resume_summary", thread_id=thread_id)
        index_payload = index_rows.get(thread_id, {})
        rows.append(
            {
                "thread_id": thread_id,
                "title": row.get("title") or index_payload.get("thread_name") or "",
                "cwd": _normalize_cwd_for_display(str(row.get("cwd") or "")),
                "updated_at": row.get("updated_at") or index_payload.get("updated_at") or "",
                "model": row.get("model") or "",
                "reasoning_effort": row.get("reasoning_effort") or "",
                "archived": bool(row.get("archived")),
                "resume_summary": bool(latest_resume),
            }
        )
    return {"sessions": rows}


def _handle_diag(args: list[str]) -> int:
    if len(args) < 2 or args[0] != "diag":
        return -1
    topic = args[1]
    if topic == "cache":
        print(json.dumps(diagnose_cache(), indent=2, ensure_ascii=False))
        return 0
    if topic == "tokens":
        print(json.dumps(diagnose_tokens(), indent=2, ensure_ascii=False))
        return 0
    if topic == "continuation":
        print(json.dumps(diagnose_continuation(), indent=2, ensure_ascii=False))
        return 0
    if topic == "runtime":
        print(json.dumps(diagnose_runtime(), indent=2, ensure_ascii=False))
        return 0
    if topic == "chains":
        print(json.dumps(diagnose_chains(), indent=2, ensure_ascii=False))
        return 0
    if topic == "history":
        print(json.dumps(diagnose_history(), indent=2, ensure_ascii=False))
        return 0
    if topic == "resume":
        prompt = " ".join(args[2:]).strip()
        print(json.dumps(diagnose_resume(prompt), indent=2, ensure_ascii=False))
        return 0
    if topic == "compact":
        prompt = " ".join(args[2:]).strip()
        print(json.dumps(diagnose_compact(prompt), indent=2, ensure_ascii=False))
        return 0
    if topic == "routing":
        prompt = " ".join(args[2:]).strip()
        print(json.dumps(diagnose_routing(prompt), indent=2, ensure_ascii=False))
        return 0
    if topic == "task-families":
        print(json.dumps(diagnose_task_families(), indent=2, ensure_ascii=False))
        return 0
    if topic == "skills":
        prompt = " ".join(args[2:]).strip()
        print(json.dumps(diagnose_skills(prompt), indent=2, ensure_ascii=False))
        return 0
    raise SystemExit(f"unknown diagnostic topic: {topic}")


def _handle_sessions(args: list[str]) -> int:
    if not args or args[0] != "sessions":
        return -1
    limit = 25
    forwarded = list(args[1:])
    if forwarded and forwarded[0].isdigit():
        limit = max(1, int(forwarded[0]))
    print(json.dumps(list_sessions(limit=limit), indent=2, ensure_ascii=False))
    return 0


def forward_cli(real_executable: Path, args: list[str], *, env_updates: dict[str, str] | None = None) -> int:
    env = os.environ.copy()
    if env_updates:
        env.update(env_updates)
    env["WIZARD_CODEX_SYSTEM_WRAPPER_BYPASS"] = "1"
    completed = subprocess.run(_build_windows_command(real_executable, args), check=False, env=env)
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(argv if argv is not None else sys.argv[1:])
    wrapper_profile, permission_mode, content_scope, argv = _parse_wrapper_args(raw_argv)
    env_updates = _apply_wrapper_profile(wrapper_profile, permission_mode, content_scope)

    diag_status = _handle_diag(argv)
    if diag_status >= 0:
        return diag_status
    session_status = _handle_sessions(argv)
    if session_status >= 0:
        return session_status

    if "loop" in argv:
        # Wrapper-level `loop` can either run the direct attach CLI or launch
        # a fresh PowerShell Codex session and auto-attach via DAB.
        # Lives in the top-level ai_wrappers/ package; ensure the repo root
        # is on sys.path before the import (this module may be run directly
        # via its absolute path, not as part of a package).
        import sys as _sys
        _repo_root = os.path.normpath(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
        )
        if _repo_root not in _sys.path:
            _sys.path.insert(0, _repo_root)
        from ai_wrappers.idle_watch_loop import (
            run_wrapper_loop as _run_loop,
            split_loop_modifier_args as _split_loop_args,
        )
        loop_present, loop_args, child_args = _split_loop_args(argv)
        if loop_present:
            child_env = os.environ.copy()
            child_env.update(env_updates)
            return _run_loop(loop_args, child_args=child_args, env=child_env)

    real_executable = resolve_real_codex_executable()
    argv = _inject_permission_mode_cli_args(argv)

    if argv and argv[0] == "app-server":
        os.environ.update(env_updates)
        return proxy_app_server(real_executable, argv)
    if argv and argv[0] == "exec":
        os.environ.update(env_updates)
        return run_exec_with_stop_hooks(real_executable, argv)

    forwarded = list(argv)
    prompt = _top_level_prompt(forwarded)
    if prompt:
        forwarded, settings = _inject_codex_route_args(
            forwarded,
            prompt,
            has_summary_context=_profile_allows_optional_context(),
        )
        _save_summary(
            "routing_decision",
            _routing_sidecar_payload(
                prompt=prompt,
                route=settings["route"],
                model=str(settings.get("model") or ""),
                reasoning_effort=str(settings.get("reasoning_effort") or ""),
                gemini=settings.get("gemini") if isinstance(settings.get("gemini"), dict) else None,
            ),
            thread_id="top-level",
            cwd=os.getcwd(),
        )
    return forward_cli(real_executable, forwarded, env_updates=env_updates)


if __name__ == "__main__":
    raise SystemExit(main())
