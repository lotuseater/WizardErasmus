from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

import history_importer
import tool_cache
import wizard_db


HOME = Path.home()
DEFAULT_CODEX_HISTORY_FILE = HOME / ".codex" / "history.jsonl"
DEFAULT_CODEX_SESSIONS_DIR = HOME / ".codex" / "sessions"

_PROMPT_FAMILY_PATTERNS: dict[str, str] = {
    "continue_prompts": r"\b(go on|continue|resume|keep going|carry on|go ahead|do it|finish it|fix it)\b",
    "commit_push": r"\b(commit|push)\b",
    "test_verify": r"\b(test|verify|check)\b",
    "review_findings": r"\b(review|findings|audit)\b",
    "research_docs": r"\b(research|study|document|markdown|md doc)\b",
    "live_runtime": r"\b(running|launched|session|screenshot|visual|gui|live app|runtime)\b",
    "history_recovery": r"\b(history|conversation|conversations|recent talks|older talks|interrupted|reboot|resume where)\b",
    "cache_memory": r"\b(cache|memory|skill|skills|hook|wrapper|tool)\b",
    "fix_debug": r"\b(fix|broken|failed|stuck|issue|bug|improve)\b",
}
_REPO_HINT_RE = re.compile(r"GitHub[\\/](?P<repo>[A-Za-z0-9_.-]+)")
_ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]:[\\/][^\s\"'`|<>()]{3,}\.(?:c|cc|cpp|h|hpp|py|md|json|toml|ya?ml|txt|ini|cmake))(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def _normalize_prompt(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", text.strip().lower())
    return collapsed


def _load_history_entries(history_path: Path) -> list[str]:
    if not history_path.is_file():
        return []
    entries: list[str] = []
    with history_path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            text = payload.get("text")
            if isinstance(text, str) and text.strip():
                entries.append(text.strip())
    return entries


def _recent_session_files(sessions_dir: Path, limit: int) -> list[Path]:
    if not sessions_dir.is_dir():
        return []
    files = [path for path in sessions_dir.rglob("*.jsonl") if path.is_file()]
    files.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return files[:limit]


def _safe_ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 4)


def codex_history_report(
    history_path: str | None = None,
    sessions_dir: str | None = None,
    session_sample_limit: int = 80,
    top_n: int = 15,
) -> dict[str, Any]:
    history_file = Path(history_path).expanduser().resolve() if history_path else DEFAULT_CODEX_HISTORY_FILE
    sessions_root = Path(sessions_dir).expanduser().resolve() if sessions_dir else DEFAULT_CODEX_SESSIONS_DIR

    prompts = _load_history_entries(history_file)
    prompt_counter = Counter(_normalize_prompt(prompt) for prompt in prompts if prompt.strip())
    family_counts = {
        name: sum(1 for prompt in prompts if re.search(pattern, prompt, re.IGNORECASE))
        for name, pattern in _PROMPT_FAMILY_PATTERNS.items()
    }

    repo_counter: Counter[str] = Counter()
    abs_path_counter: Counter[str] = Counter()
    for prompt in prompts:
        repo_counter.update(match.group("repo") for match in _REPO_HINT_RE.finditer(prompt))
        abs_path_counter.update(match.group(1) for match in _ABS_PATH_RE.finditer(prompt))

    sampled_sessions = _recent_session_files(sessions_root, session_sample_limit)
    path_hint_counter: Counter[str] = Counter()
    bash_hint_counter: Counter[str] = Counter()
    session_message_count = 0
    for session_file in sampled_sessions:
        messages = history_importer._load_jsonl_messages(session_file)
        session_message_count += len(messages)
        hints = history_importer._extract_cache_hints(messages, max_paths=1000, max_bash=1000)
        for row in hints.get("top_read_paths", []):
            path_hint_counter[str(row.get("path", ""))] += int(row.get("hits", 0))
        for row in hints.get("top_bash_commands", []):
            bash_hint_counter[str(row.get("command", ""))] += int(row.get("hits", 0))

    return {
        "history_path": str(history_file),
        "sessions_dir": str(sessions_root),
        "history_entries": len(prompts),
        "session_sample_limit": session_sample_limit,
        "sampled_session_files": len(sampled_sessions),
        "sampled_session_messages": session_message_count,
        "prompt_family_counts": family_counts,
        "top_exact_prompts": [
            {"prompt": prompt, "count": count}
            for prompt, count in prompt_counter.most_common(top_n)
        ],
        "top_repo_mentions": [
            {"repo": repo, "count": count}
            for repo, count in repo_counter.most_common(top_n)
        ],
        "top_absolute_paths": [
            {"path": path, "count": count}
            for path, count in abs_path_counter.most_common(top_n)
        ],
        "top_hot_paths": [
            {"path": path, "count": count}
            for path, count in path_hint_counter.most_common(top_n)
        ],
        "top_hot_commands": [
            {"command": command, "count": count}
            for command, count in bash_hint_counter.most_common(top_n)
        ],
    }


def memory_hygiene_report(
    db_path: str | None = None,
    index_path: str | None = None,
    sample_size: int = 10,
) -> dict[str, Any]:
    audit = wizard_db.memory_audit(sample_size=sample_size, check_paths=True, db_path=db_path)
    sync = wizard_db.sync_memory_index(index_path=index_path, db_path=db_path)
    with wizard_db.get_db(db_path) as conn:
        by_type = conn.execute(
            "SELECT memory_type, COUNT(*) AS count FROM structured_memory GROUP BY memory_type ORDER BY count DESC"
        ).fetchall()
        by_source = conn.execute(
            "SELECT COALESCE(source, 'unknown') AS source, COUNT(*) AS count "
            "FROM structured_memory GROUP BY COALESCE(source, 'unknown') ORDER BY count DESC"
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) AS count FROM structured_memory").fetchone()["count"]
        episodic = conn.execute(
            "SELECT COUNT(*) AS count FROM structured_memory WHERE memory_type = 'episodic'"
        ).fetchone()["count"]
        orphaned = conn.execute(
            "SELECT COUNT(*) AS count FROM structured_memory m "
            "WHERE NOT EXISTS (SELECT 1 FROM memory_edges e WHERE e.source_id = m.id OR e.target_id = m.id)"
        ).fetchone()["count"]

    return {
        "db_path": db_path or wizard_db.DEFAULT_DB_PATH,
        "total_memories": total,
        "episodic_memories": episodic,
        "episodic_ratio": _safe_ratio(episodic, total),
        "orphan_memories": orphaned,
        "by_type": [dict(row) for row in by_type],
        "by_source": [dict(row) for row in by_source],
        "memory_audit": audit,
        "sync_memory_index": sync,
    }


def cache_hotspots(
    since_days: int = 7,
    agent: str | None = None,
    include_test: bool = False,
) -> dict[str, Any]:
    cache_stats = tool_cache.stats(
        since_days=since_days,
        agent=agent,
        include_test=include_test,
    )
    miss_reasons = tool_cache.miss_reason_stats(since_days=since_days)
    top_tools = sorted(
        cache_stats.get("per_tool", []),
        key=lambda item: (item.get("hits", 0), item.get("entries", 0)),
        reverse=True,
    )[:10]
    top_keys = cache_stats.get("top_keys", [])[:10]
    suspicious_test_keys = [
        item for item in top_keys
        if "pytest" in str(item.get("input_preview", "")).lower()
        or "temp" in str(item.get("input_preview", "")).lower()
    ]
    return {
        "since_days": since_days,
        "agent_filter": agent or "all",
        "include_test": include_test,
        "stats": cache_stats,
        "miss_reasons": miss_reasons,
        "top_tools": top_tools,
        "suspicious_test_keys": suspicious_test_keys,
    }


def memory_cache_stack_report(
    history_path: str | None = None,
    sessions_dir: str | None = None,
    db_path: str | None = None,
    index_path: str | None = None,
    session_sample_limit: int = 80,
    top_n: int = 15,
    since_days: int = 7,
    agent: str | None = None,
    include_test: bool = False,
) -> dict[str, Any]:
    return {
        "codex_history_report": codex_history_report(
            history_path=history_path,
            sessions_dir=sessions_dir,
            session_sample_limit=session_sample_limit,
            top_n=top_n,
        ),
        "memory_hygiene_report": memory_hygiene_report(
            db_path=db_path,
            index_path=index_path,
        ),
        "cache_hotspots": cache_hotspots(
            since_days=since_days,
            agent=agent,
            include_test=include_test,
        ),
    }


def _fmt_counter_rows(rows: list[dict[str, Any]], key: str, value: str) -> list[str]:
    lines: list[str] = []
    for row in rows:
        lines.append(f"- `{row[key]}`: `{row[value]}`")
    return lines or ["- none"]


def render_history_report_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Codex History Repeated Workflows",
        "",
        "## Scope",
        "",
        f"- history file: `{report['history_path']}`",
        f"- sessions dir: `{report['sessions_dir']}`",
        f"- history entries: `{report['history_entries']}`",
        f"- sampled session files: `{report['sampled_session_files']}`",
        f"- sampled session messages: `{report['sampled_session_messages']}`",
        "",
        "## Prompt Family Counts",
        "",
    ]
    lines.extend(
        f"- `{name}`: `{count}`"
        for name, count in report["prompt_family_counts"].items()
    )
    lines.extend([
        "",
        "## Top Exact Prompts",
        "",
    ])
    lines.extend(_fmt_counter_rows(report["top_exact_prompts"], "prompt", "count"))
    lines.extend([
        "",
        "## Top Repo Mentions",
        "",
    ])
    lines.extend(_fmt_counter_rows(report["top_repo_mentions"], "repo", "count"))
    lines.extend([
        "",
        "## Hot Paths",
        "",
    ])
    lines.extend(_fmt_counter_rows(report["top_hot_paths"], "path", "count"))
    lines.extend([
        "",
        "## Hot Commands",
        "",
    ])
    lines.extend(_fmt_counter_rows(report["top_hot_commands"], "command", "count"))
    lines.append("")
    return "\n".join(lines)


def render_memory_cache_stack_markdown(report: dict[str, Any]) -> str:
    history = report["codex_history_report"]
    memory = report["memory_hygiene_report"]
    cache = report["cache_hotspots"]
    lines = [
        "# Codex Memory And Cache Stack Audit",
        "",
        "## History Summary",
        "",
        f"- history entries: `{history['history_entries']}`",
        f"- sampled sessions: `{history['sampled_session_files']}`",
        "",
        "## Memory Hygiene",
        "",
        f"- total memories: `{memory['total_memories']}`",
        f"- episodic memories: `{memory['episodic_memories']}`",
        f"- episodic ratio: `{memory['episodic_ratio']}`",
        f"- orphan memories: `{memory['orphan_memories']}`",
        f"- index duplicates: `{len(memory['sync_memory_index'].get('duplicate_entries', []))}`",
        f"- missing indexed files: `{len(memory['sync_memory_index'].get('missing_files', []))}`",
        f"- orphan markdown files: `{len(memory['sync_memory_index'].get('orphan_files', []))}`",
        "",
        "## Cache Hotspots",
        "",
        f"- cache hit rate: `{cache['stats'].get('hit_rate', 0)}`",
        f"- hits: `{cache['stats'].get('hits', 0)}`",
        f"- misses: `{cache['stats'].get('misses', 0)}`",
        f"- invalidations: `{cache['stats'].get('invalidations', 0)}`",
        "",
        "## Top Cache Tools",
        "",
    ]
    lines.extend(
        f"- `{row['tool']}`: entries `{row['entries']}`, hits `{row['hits']}`, bytes `{row['bytes']}`"
        for row in cache["top_tools"]
    )
    lines.extend([
        "",
        "## Top Miss Reasons",
        "",
    ])
    lines.extend(
        f"- `{reason}`: `{count}`"
        for reason, count in cache["miss_reasons"].get("by_reason", {}).items()
        if count
    )
    lines.append("")
    return "\n".join(lines)
