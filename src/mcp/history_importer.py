#!/usr/bin/env python3
"""
Reviewable importer for prior Claude/Codex JSONL conversations.

Default mode is dry-run. `--apply` is required before any memories are written.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

import wizard_db


HOME = Path.home()
DEFAULT_PROJECTS_DIR = HOME / ".claude" / "projects"

TRIGGER_PATTERNS = (
    ("remember that", "semantic"),
    ("note that", "semantic"),
    ("keep in mind", "semantic"),
    ("lesson learned", "procedural"),
    ("fixed by", "procedural"),
    ("resolved by", "procedural"),
    ("requires", "semantic"),
    ("must use", "semantic"),
)


def _load_jsonl_messages(path: Path) -> list[dict[str, Any]]:
    messages = []
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = payload.get("message", {})
            role = message.get("role")
            content = message.get("content")
            text = ""
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text += block.get("text", "") + "\n"
            if role in ("user", "assistant") and text.strip():
                messages.append({"role": role, "text": text.strip()})
    return messages


def _extract_candidates(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates = []
    for message in messages:
        text = re.sub(r"\s+", " ", message["text"]).strip()
        lowered = text.lower()
        for trigger, memory_type in TRIGGER_PATTERNS:
            idx = lowered.find(trigger)
            if idx < 0:
                continue
            snippet = text[idx + len(trigger):].strip(" :.-")
            if len(snippet) < 12:
                continue
            title = snippet[:72]
            keywords = ",".join(sorted({
                token for token in re.findall(r"[a-zA-Z0-9_+#.-]{4,}", snippet.lower())[:8]
            }))
            candidates.append({
                "memory_type": memory_type,
                "title": title,
                "content": snippet[:360],
                "keywords": keywords,
                "source_role": message["role"],
            })
            break
    deduped = []
    seen = set()
    for candidate in candidates:
        key = (candidate["memory_type"], candidate["title"].lower())
        if key in seen:
            continue
        seen.add(key)
        deduped.append(candidate)
    return deduped


def _iter_session_files(projects_dir: Path) -> list[Path]:
    if not projects_dir.exists():
        return []

    direct_jsonl = sorted(path for path in projects_dir.glob("*.jsonl") if path.is_file())
    nested_jsonl = sorted(path for path in projects_dir.glob("subagent/**/*.jsonl") if path.is_file())
    if direct_jsonl or nested_jsonl:
        return sorted(set(direct_jsonl + nested_jsonl))

    session_files: list[Path] = []
    for project_dir in sorted(projects_dir.iterdir()):
        if not project_dir.is_dir():
            continue
        session_files.extend(sorted(
            path for path in project_dir.rglob("*.jsonl")
            if path.is_file()
        ))
    return session_files


def _scan_history(projects_dir: Path, limit: int) -> list[dict[str, Any]]:
    candidates = []
    for jsonl_path in _iter_session_files(projects_dir):
        messages = _load_jsonl_messages(jsonl_path)
        extracted = _extract_candidates(messages)
        for candidate in extracted:
            candidate["session_file"] = str(jsonl_path)
            candidates.append(candidate)
            if len(candidates) >= limit:
                return candidates
    return candidates


def import_history(projects_dir: Path, apply_changes: bool, limit: int) -> dict[str, Any]:
    candidates = _scan_history(projects_dir, limit)
    result = {
        "status": "ok",
        "mode": "apply" if apply_changes else "dry-run",
        "candidate_count": len(candidates),
        "candidates": candidates,
    }

    if not apply_changes:
        return result

    imported_ids = []
    for candidate in candidates:
        imported_ids.append(wizard_db.save_memory(
            memory_type=candidate["memory_type"],
            title=candidate["title"],
            content=candidate["content"],
            keywords=candidate.get("keywords", ""),
            source="history_importer",
        ))

    result["imported_ids"] = imported_ids
    return result


def main():
    parser = argparse.ArgumentParser(description="Import candidate memories from prior JSONL sessions")
    parser.add_argument("--projects-dir", default=str(DEFAULT_PROJECTS_DIR))
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--apply", action="store_true", help="Actually save candidates to wizard_state.db")
    args = parser.parse_args()

    result = import_history(Path(args.projects_dir), args.apply, args.limit)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
