#!/usr/bin/env python3
"""Small Claude chain-packet sidecars for compact PostToolUse reuse."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from claude_session_summary import claude_home, encode_project_cwd


def chain_packet_root() -> Path:
    root = claude_home() / "wizard_sidecars" / "chain_packets"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_session(session_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in (session_id or ""))[:120]


def save_chain_packet(packet: dict[str, Any], *, cwd: str = "", session_id: str = "") -> dict[str, str]:
    normalized = dict(packet)
    normalized["created_at"] = float(normalized.get("created_at") or time.time())
    if cwd:
        normalized["cwd"] = cwd
        normalized["project_key"] = encode_project_cwd(cwd)
    if session_id:
        normalized["session_id"] = session_id
    root = chain_packet_root()
    paths: dict[str, Path] = {"global": root / "latest.json"}
    safe = _safe_session(session_id)
    if safe:
        paths["session"] = root / "sessions" / f"{safe}.json"
    if cwd:
        paths["project"] = root / "projects" / encode_project_cwd(cwd) / "latest.json"
    written: dict[str, str] = {}
    for key, path in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(normalized, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written[key] = str(path)
    return written


def load_latest_chain_packet(*, cwd: str = "", session_id: str = "") -> dict[str, Any] | None:
    root = chain_packet_root()
    paths = [root / "latest.json"]
    safe = _safe_session(session_id)
    if safe:
        paths.append(root / "sessions" / f"{safe}.json")
    if cwd:
        paths.append(root / "projects" / encode_project_cwd(cwd) / "latest.json")
    candidates: list[dict[str, Any]] = []
    for path in paths:
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(payload, dict):
            payload["_path"] = str(path)
            candidates.append(payload)
    if not candidates:
        return None
    return max(candidates, key=lambda item: float(item.get("created_at") or 0.0))
