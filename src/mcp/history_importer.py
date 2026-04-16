#!/usr/bin/env python3
"""
Reviewable importer for prior Claude/Codex JSONL conversations.

Default mode is dry-run. `--apply` is required before any memories are written.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import wizard_db


HOME = Path.home()
DEFAULT_CLAUDE_PROJECTS_DIR = HOME / ".claude" / "projects"
# Backward compatibility for older callers/tests that still import this name.
DEFAULT_PROJECTS_DIR = DEFAULT_CLAUDE_PROJECTS_DIR
DEFAULT_CODEX_SESSIONS_DIR = HOME / ".codex" / "sessions"
DEFAULT_CODEX_ARCHIVED_SESSIONS_DIR = HOME / ".codex" / "archived_sessions"
DEFAULT_CODEX_HISTORY_FILE = HOME / ".codex" / "history.jsonl"
DEFAULT_SOURCE_PATHS = (
    DEFAULT_CLAUDE_PROJECTS_DIR,
    DEFAULT_CODEX_SESSIONS_DIR,
    DEFAULT_CODEX_ARCHIVED_SESSIONS_DIR,
    DEFAULT_CODEX_HISTORY_FILE,
)
DEFAULT_WARM_FILES = (
    "AGENTS.md",
    "memory/MEMORY.md",
    "memory/DECISIONS.md",
    "src/mcp/tool_cache.py",
    "src/mcp/history_importer.py",
)
DEFAULT_WARM_TOOLS = (
    "git status",
    "git diff",
    "git log --oneline -n 20",
    "rg -n",
    "rg --files",
    "get-content -path",
    "get-childitem",
)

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

# Keep path hints focused on source-like files we often re-read.
_PATH_HINT_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]:[\\/][^\s\"'`|<>()]{3,}\.(?:c|cc|cpp|h|hpp|py|md|json|toml|ya?ml|txt|ini|cmake))(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_BASH_HINT_RE = re.compile(
    r"\b("
    r"git status|git diff|git log|git show|"
    r"ctest(?:\s+[-\w./]+)*|"
    r"rg(?:\s+--files)?(?:\s+[-\w./:+*\"'`]+)*|"
    r"get-content(?:\s+[-\w./:+*\"'`]+)*|"
    r"get-childitem(?:\s+[-\w./:+*\"'`]+)*"
    r")\b",
    re.IGNORECASE,
)
_BASH_SPLIT_RE = re.compile(r"\bthen\b|&&|;|\n", re.IGNORECASE)
_REL_PATH_HINT_RE = re.compile(
    r"\b((?:src|include|tests|memory|research)/[A-Za-z0-9_./-]+\.(?:c|cc|cpp|h|hpp|py|md|json|toml|ya?ml|txt|ini|cmake))\b",
    re.IGNORECASE,
)


def _extract_text(content: Any) -> str:
    text = ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            # Claude-style blocks: {"type":"text","text":"..."}
            # Codex-style blocks: {"type":"input_text","text":"..."}
            if block.get("type") in ("text", "input_text", "output_text"):
                chunk = block.get("text")
                if isinstance(chunk, str):
                    text += chunk + "\n"
            elif isinstance(block.get("content"), str):
                text += block["content"] + "\n"
    return text.strip()


def _load_jsonl_messages(path: Path) -> list[dict[str, Any]]:
    messages = []
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue

            role = ""
            text = ""

            # Legacy Claude format: {"message":{"role":"...","content":[...]}}
            message = payload.get("message")
            if isinstance(message, dict):
                role = str(message.get("role") or "")
                text = _extract_text(message.get("content"))

            # Codex session format:
            # {"type":"response_item","payload":{"type":"message","role":"...","content":[...]}}
            if not text and payload.get("type") == "response_item":
                item = payload.get("payload") or {}
                if isinstance(item, dict) and item.get("type") == "message":
                    role = str(item.get("role") or "")
                    text = _extract_text(item.get("content"))

            # Codex session user-event format:
            # {"type":"event_msg","payload":{"type":"user_message","message":"..."}}
            if not text and payload.get("type") == "event_msg":
                event_payload = payload.get("payload") or {}
                if isinstance(event_payload, dict) and event_payload.get("type") == "user_message":
                    role = "user"
                    msg = event_payload.get("message")
                    if isinstance(msg, str):
                        text = msg

            # Codex lightweight history format:
            # {"session_id":"...","ts":...,"text":"..."}
            if not text and isinstance(payload.get("text"), str):
                role = str(payload.get("role") or "user")
                text = payload["text"]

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


def _normalize_hint_path(path: str) -> str:
    normalized = path.replace("\\", "/")
    if len(normalized) >= 2 and normalized[1] == ":":
        normalized = normalized[0].upper() + normalized[1:]
    return normalized


def _normalize_bash_hint(command: str) -> str:
    normalized = re.sub(r"\s+", " ", command.strip().lower())
    if normalized == "rg":
        return "rg -n"
    if normalized.startswith("rg --files"):
        return "rg --files"
    if normalized.startswith("rg "):
        return "rg -n"
    if normalized.startswith("get-content"):
        return "get-content -path"
    if normalized.startswith("get-childitem"):
        return "get-childitem"
    # Collapse ctest variants that only differ by trailing numeric worker args.
    if normalized.startswith("ctest "):
        normalized = re.sub(r"(?:\s+\d+\b)+$", "", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def _iter_bash_hints(text: str):
    for chunk in _BASH_SPLIT_RE.split(text):
        for command in _BASH_HINT_RE.findall(chunk):
            yield command


def _extract_cache_hints(messages: list[dict[str, Any]], max_paths: int = 20, max_bash: int = 10) -> dict[str, Any]:
    path_counts: Counter[str] = Counter()
    rel_path_counts: Counter[str] = Counter()
    bash_counts: Counter[str] = Counter()
    for message in messages:
        text = message.get("text", "")
        for raw in _PATH_HINT_RE.findall(text):
            path_counts[_normalize_hint_path(raw)] += 1
        for raw in _REL_PATH_HINT_RE.findall(text):
            rel_path_counts[raw.replace("\\", "/")] += 1
        for cmd in _iter_bash_hints(text):
            bash_counts[_normalize_bash_hint(cmd)] += 1

    return {
        "top_read_paths": [
            {"path": path, "hits": count}
            for path, count in path_counts.most_common(max_paths)
        ],
        "top_bash_commands": [
            {"command": cmd, "hits": count}
            for cmd, count in bash_counts.most_common(max_bash)
        ],
        "top_relative_paths": [
            {"path": path, "hits": count}
            for path, count in rel_path_counts.most_common(max_paths)
        ],
    }


def _iter_session_files(source_path: Path) -> list[Path]:
    if not source_path.exists():
        return []

    if source_path.is_file():
        return [source_path] if source_path.suffix.lower() == ".jsonl" else []

    direct_jsonl = sorted(path for path in source_path.glob("*.jsonl") if path.is_file())
    nested_jsonl = sorted(path for path in source_path.glob("subagent/**/*.jsonl") if path.is_file())
    if direct_jsonl or nested_jsonl:
        return sorted(set(direct_jsonl + nested_jsonl))

    session_files: list[Path] = []
    for project_dir in sorted(source_path.iterdir()):
        if not project_dir.is_dir():
            continue
        session_files.extend(sorted(
            path for path in project_dir.rglob("*.jsonl")
            if path.is_file()
        ))
    return session_files


def _resolve_source_paths(source_paths: Iterable[Path] | Path) -> list[Path]:
    if isinstance(source_paths, Path):
        roots = [source_paths]
    else:
        roots = [Path(item) for item in source_paths]

    # Backward compatibility: when caller passes exactly the Claude default root,
    # also include Codex roots for parity.
    if len(roots) == 1 and roots[0] in {DEFAULT_CLAUDE_PROJECTS_DIR, DEFAULT_PROJECTS_DIR}:
        roots.extend([
            DEFAULT_CODEX_SESSIONS_DIR,
            DEFAULT_CODEX_ARCHIVED_SESSIONS_DIR,
            DEFAULT_CODEX_HISTORY_FILE,
        ])
    return roots


def _scan_history(source_paths: Iterable[Path] | Path, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    candidates = []
    all_messages: list[dict[str, Any]] = []

    seen_files = set()
    for source_path in _resolve_source_paths(source_paths):
        for jsonl_path in _iter_session_files(source_path):
            if jsonl_path in seen_files:
                continue
            seen_files.add(jsonl_path)
            messages = _load_jsonl_messages(jsonl_path)
            if not messages:
                continue
            all_messages.extend(messages)
            extracted = _extract_candidates(messages)
            for candidate in extracted:
                candidate["session_file"] = str(jsonl_path)
                candidates.append(candidate)
                if len(candidates) >= limit:
                    return candidates, _extract_cache_hints(all_messages)
    return candidates, _extract_cache_hints(all_messages)


def import_history(source_paths: Iterable[Path] | Path, apply_changes: bool, limit: int) -> dict[str, Any]:
    resolved_sources = _resolve_source_paths(source_paths)
    candidates, cache_hints = _scan_history(source_paths, limit)
    warm_files = [item["path"] for item in cache_hints.get("top_relative_paths", [])[:20]]
    warm_tools = [item["command"] for item in cache_hints.get("top_bash_commands", [])[:10]]
    for fallback_file in DEFAULT_WARM_FILES:
        if fallback_file not in warm_files:
            warm_files.append(fallback_file)
    for fallback_tool in DEFAULT_WARM_TOOLS:
        if fallback_tool not in warm_tools:
            warm_tools.append(fallback_tool)
    result = {
        "status": "ok",
        "mode": "apply" if apply_changes else "dry-run",
        "source_paths": [str(p) for p in resolved_sources],
        "candidate_count": len(candidates),
        "candidates": candidates,
        "cache_hints": cache_hints,
        "cache_warm_candidates": {
            "files": warm_files,
            "tools": warm_tools,
        },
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
    parser.add_argument(
        "--projects-dir",
        default=None,
        help="Legacy single-root mode (kept for compatibility).",
    )
    parser.add_argument(
        "--source-dir",
        action="append",
        default=[],
        help="Repeatable source root/file to scan (.jsonl file or directory).",
    )
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--apply", action="store_true", help="Actually save candidates to wizard_state.db")
    args = parser.parse_args()

    source_paths: list[Path] = []
    if args.projects_dir:
        source_paths.append(Path(args.projects_dir))
    if args.source_dir:
        source_paths.extend(Path(item) for item in args.source_dir)
    if not source_paths:
        source_paths = list(DEFAULT_SOURCE_PATHS)

    result = import_history(source_paths, args.apply, args.limit)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
