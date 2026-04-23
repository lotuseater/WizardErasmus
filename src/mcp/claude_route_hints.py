#!/usr/bin/env python3
"""Claude route-hint sidecars for hook-driven wrapper routing."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from claude_session_summary import claude_home, encode_project_cwd

_PROMPT_TTL_SECONDS = 180


def route_hint_root() -> Path:
    root = claude_home() / "wizard_sidecars" / "route_hints"
    root.mkdir(parents=True, exist_ok=True)
    return root


def prompt_hash(prompt: str) -> str:
    text = (prompt or "").strip()
    if not text:
        return ""
    return hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()


def _safe_session_id(session_id: str) -> str:
    raw = (session_id or "").strip()
    if not raw:
        return ""
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in raw)[:120]


def route_hint_paths(*, session_id: str = "", cwd: str = "") -> dict[str, Path]:
    root = route_hint_root()
    result: dict[str, Path] = {"global": root / "latest.json"}
    safe_session = _safe_session_id(session_id)
    if safe_session:
        result["session"] = root / "sessions" / f"{safe_session}.json"
    if cwd:
        project_key = encode_project_cwd(cwd) or "unknown-project"
        result["project"] = root / "projects" / project_key / "latest.json"
    return result


def helper_kind_for_family(family_id: str) -> str:
    mapping = {
        "commit_push": "commit_message",
        "diff_status_summary": "diff_summary",
        "test_output_summary": "test_summary",
        "summarize_extract": "extract",
        "tools_inventory": "classify",
    }
    return mapping.get((family_id or "").strip(), "")


def _copy_payload(payload: dict[str, Any], *, cwd: str = "", session_id: str = "") -> dict[str, Any]:
    normalized = dict(payload)
    now = time.time()
    normalized["created_at"] = float(normalized.get("created_at") or now)
    normalized["expires_at"] = float(normalized.get("expires_at") or (normalized["created_at"] + _PROMPT_TTL_SECONDS))
    if cwd:
        normalized["cwd"] = cwd
        normalized["project_key"] = encode_project_cwd(cwd)
    if session_id:
        normalized["session_id"] = session_id
    return normalized


def save_route_hint(payload: dict[str, Any], *, cwd: str = "", session_id: str = "") -> dict[str, str]:
    normalized = _copy_payload(payload, cwd=cwd, session_id=session_id)
    written: dict[str, str] = {}
    for key, path in route_hint_paths(session_id=session_id, cwd=cwd).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(normalized, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written[key] = str(path)
    return written


def _read_payload(path: Path) -> dict[str, Any] | None:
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


def load_latest_route_hint(*, session_id: str = "", cwd: str = "") -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []
    for path in route_hint_paths(session_id=session_id, cwd=cwd).values():
        payload = _read_payload(path)
        if payload:
            candidates.append(payload)
    if not candidates:
        return None
    return max(candidates, key=lambda item: float(item.get("created_at") or 0.0))


def hint_is_valid(
    payload: dict[str, Any] | None,
    *,
    cwd: str = "",
    session_id: str = "",
    prompt: str = "",
) -> tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "missing"
    try:
        expires_at = float(payload.get("expires_at") or 0.0)
    except Exception:
        expires_at = 0.0
    if expires_at and expires_at < time.time():
        return False, "expired"
    if cwd:
        payload_cwd = str(payload.get("cwd") or "")
        if payload_cwd and os.path.normcase(os.path.abspath(payload_cwd)) != os.path.normcase(os.path.abspath(cwd)):
            return False, "cwd-mismatch"
    if session_id:
        payload_session_id = str(payload.get("session_id") or "")
        if payload_session_id and payload_session_id != session_id:
            return False, "session-mismatch"
    if prompt:
        expected_hash = prompt_hash(prompt)
        stored_hash = str(payload.get("prompt_hash") or "")
        if stored_hash and expected_hash and stored_hash != expected_hash:
            return False, "prompt-mismatch"
    route_class = str(payload.get("suggested_class") or "")
    if route_class != "safe-cheap":
        return False, "not-promoted"
    confidence = float(payload.get("confidence") or 0.0)
    if confidence < 0.6:
        return False, "low-confidence"
    return True, "ok"
