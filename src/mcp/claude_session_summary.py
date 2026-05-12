#!/usr/bin/env python3
"""Claude session summary helpers for token-saving tooling.

Builds a compact reusable summary from Claude JSONL transcripts and stores
project/session sidecars under ``~/.claude/wizard_sidecars``. This lets the
PreCompact hook persist high-value context and the next SessionStart or wrapper
diagnostic command reuse it without rescanning the full transcript.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any


def claude_home() -> Path:
    explicit = os.environ.get("CLAUDE_HOME")
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / ".claude"


def sidecar_root() -> Path:
    root = claude_home() / "wizard_sidecars"
    root.mkdir(parents=True, exist_ok=True)
    return root


def encode_project_cwd(cwd: str) -> str:
    normalized = (cwd or "").replace("\\", "/").rstrip("/")
    if len(normalized) >= 2 and normalized[1] == ":":
        drive = normalized[0].lower()
        rest = normalized[2:].lstrip("/")
        encoded_rest = rest.replace("/", "-").replace("_", "-")
        return f"{drive}--{encoded_rest}" if encoded_rest else f"{drive}--"
    return normalized.lstrip("/").replace("/", "-").replace("_", "-")


def transcript_for_session(*, session_id: str = "", cwd: str = "") -> Path | None:
    projects_dir = claude_home() / "projects"
    if not projects_dir.is_dir():
        return None

    if session_id:
        matches = sorted(
            projects_dir.rglob(f"{session_id}.jsonl"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if matches:
            return matches[0]

    if cwd:
        encoded = encode_project_cwd(cwd).lower()
        candidates: list[Path] = []
        for entry in projects_dir.iterdir():
            if not entry.is_dir():
                continue
            if encoded and encoded not in entry.name.lower():
                continue
            candidates.extend(entry.glob("*.jsonl"))
        if candidates:
            return max(candidates, key=lambda path: path.stat().st_mtime)
    all_transcripts = list(projects_dir.rglob("*.jsonl"))
    if all_transcripts:
        return max(all_transcripts, key=lambda path: path.stat().st_mtime)
    return None


def _extract_text_content(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    if not isinstance(raw, list):
        return ""
    chunks: list[str] = []
    for block in raw:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            chunks.append(block["text"])
    return "\n".join(part for part in chunks if part)


def _summarize_counter(counter: Counter[str], *, limit: int = 5) -> list[dict[str, Any]]:
    return [{"name": name, "count": count} for name, count in counter.most_common(limit)]


def summarize_transcript(path: Path) -> dict[str, Any]:
    user_count = 0
    assistant_count = 0
    tool_use_count = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_cache_read = 0
    total_cache_creation = 0
    last_user_prompt = ""
    last_assistant_text = ""
    last_timestamp = 0.0
    read_files: Counter[str] = Counter()
    bash_commands: Counter[str] = Counter()
    tools: Counter[str] = Counter()
    model_names: Counter[str] = Counter()

    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                event = json.loads(raw_line)
            except Exception:
                continue

            timestamp_raw = event.get("timestamp")
            if isinstance(timestamp_raw, str):
                # Keep the raw timestamp for output, but also track recency from mtime.
                pass

            message = event.get("message")
            if isinstance(message, dict):
                role = message.get("role")
                usage = message.get("usage") or {}
                if isinstance(message.get("model"), str):
                    model_names[message["model"]] += 1
                if role == "user":
                    user_count += 1
                    text = _extract_text_content(message.get("content"))
                    if text:
                        last_user_prompt = text.strip()
                elif role == "assistant":
                    assistant_count += 1
                    if isinstance(usage, dict):
                        total_input_tokens += int(usage.get("input_tokens") or 0)
                        total_output_tokens += int(usage.get("output_tokens") or 0)
                        total_cache_read += int(usage.get("cache_read_input_tokens") or 0)
                        total_cache_creation += int(usage.get("cache_creation_input_tokens") or 0)
                    text = _extract_text_content(message.get("content"))
                    if text:
                        last_assistant_text = text.strip()

                    content = message.get("content")
                    if isinstance(content, list):
                        for block in content:
                            if not isinstance(block, dict):
                                continue
                            if block.get("type") != "tool_use":
                                continue
                            tool_use_count += 1
                            name = str(block.get("name") or "")
                            if name:
                                tools[name] += 1
                            tool_input = block.get("input") or {}
                            if not isinstance(tool_input, dict):
                                continue
                            if name == "Read":
                                file_path = str(tool_input.get("file_path") or "").strip()
                                if file_path:
                                    read_files[file_path] += 1
                            elif name == "Bash":
                                command = str(tool_input.get("command") or "").strip()
                                if command:
                                    token = command.split(None, 1)[0].lower()
                                    if token:
                                        bash_commands[token] += 1

    try:
        stat = path.stat()
        last_timestamp = stat.st_mtime
    except OSError:
        last_timestamp = time.time()

    token_total = total_input_tokens + total_cache_read + total_cache_creation
    cache_read_ratio = 0.0
    if token_total > 0:
        cache_read_ratio = total_cache_read / token_total

    return {
        "session_id": path.stem,
        "transcript_path": str(path),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(last_timestamp)),
        "user_messages": user_count,
        "assistant_messages": assistant_count,
        "tool_uses": tool_use_count,
        "input_tokens": total_input_tokens,
        "output_tokens": total_output_tokens,
        "cache_read_input_tokens": total_cache_read,
        "cache_creation_input_tokens": total_cache_creation,
        "cache_read_ratio": round(cache_read_ratio, 4),
        "last_user_prompt": last_user_prompt[:800],
        "last_assistant_text": last_assistant_text[:800],
        "top_tools": _summarize_counter(tools),
        "top_read_files": _summarize_counter(read_files),
        "top_bash_commands": _summarize_counter(bash_commands),
        "models": _summarize_counter(model_names),
    }


def _summary_points(summary: dict[str, Any]) -> list[str]:
    points: list[str] = []
    cache_ratio = float(summary.get("cache_read_ratio") or 0.0)
    points.append(
        "recent transcript: "
        f"{summary.get('user_messages', 0)} user / "
        f"{summary.get('assistant_messages', 0)} assistant / "
        f"{summary.get('tool_uses', 0)} tool uses"
    )
    points.append(
        "token reuse: "
        f"cache-read={summary.get('cache_read_input_tokens', 0):,}, "
        f"cache-create={summary.get('cache_creation_input_tokens', 0):,}, "
        f"live-input={summary.get('input_tokens', 0):,}, "
        f"ratio={cache_ratio:.1%}"
    )
    top_files = summary.get("top_read_files") or []
    if top_files:
        # 2026-05-12: cut from 3 → 2 entries. The third entry rarely
        # represents a file the new session will touch; persistent
        # cache_read cost across the whole session outweighs its info
        # value. Shaves ~25 chars from the persistent additionalContext.
        file_bits = [f"{Path(item['name']).name} x{item['count']}" for item in top_files[:2]]
        points.append("hot reads: " + ", ".join(file_bits))
    # 2026-05-12: removed "top tools" line — knowing the previous session
    # used Bash×415 doesn't drive any orchestrator decision in the new
    # session. The line persisted ~80 chars × N turns of cache_read for
    # negligible signal. The data is still available in the sidecar
    # summary file for explicit lookups.
    prompt = str(summary.get("last_user_prompt") or "").strip()
    if prompt:
        single_line = re.sub(r"\s+", " ", prompt)[:220]
        points.append(f"last user goal: {single_line}")
    return points


def compact_context_block(summary: dict[str, Any], *, max_lines: int = 5) -> str:
    points = _summary_points(summary)[:max_lines]
    if not points:
        return ""
    lines = ["Recent compact summary from the previous long Claude session:"]
    lines.extend(f"- {point}" for point in points)
    return "\n".join(lines)


def sidecar_paths(*, session_id: str, cwd: str = "") -> dict[str, Path]:
    root = sidecar_root()
    by_session = root / "sessions" / f"{session_id}.json"
    result = {"session": by_session}
    if cwd:
        project_key = encode_project_cwd(cwd) or "unknown-project"
        result["project"] = root / "projects" / project_key / "latest.json"
    return result


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(temp, path)


def save_summary(summary: dict[str, Any], *, cwd: str = "") -> dict[str, str]:
    session_id = str(summary.get("session_id") or "").strip()
    if not session_id:
        raise ValueError("summary missing session_id")
    payload = dict(summary)
    payload["saved_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    payload["compact_context"] = compact_context_block(payload)
    if cwd:
        payload["cwd"] = cwd
        payload["project_key"] = encode_project_cwd(cwd)

    written: dict[str, str] = {}
    for key, path in sidecar_paths(session_id=session_id, cwd=cwd).items():
        _write_json(path, payload)
        written[key] = str(path)
    return written


def load_latest_project_summary(cwd: str) -> dict[str, Any] | None:
    if not cwd:
        return None
    project_key = encode_project_cwd(cwd)
    if not project_key:
        return None
    path = sidecar_root() / "projects" / project_key / "latest.json"
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return None


def build_and_save_summary(*, session_id: str = "", cwd: str = "") -> dict[str, Any] | None:
    transcript = transcript_for_session(session_id=session_id, cwd=cwd)
    if transcript is None:
        return None
    summary = summarize_transcript(transcript)
    written = save_summary(summary, cwd=cwd)
    result = dict(summary)
    result["sidecars"] = written
    return result
