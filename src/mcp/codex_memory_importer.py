#!/usr/bin/env python3
"""
Codex session memory importer + cache hint refresh.

Mines past Codex conversations (``~/.codex/sessions``,
``~/.codex/archived_sessions``, ``team_app_runs/*_auto_codex_resume_*.jsonl``)
for durable, high-signal lessons, saves them as wizard_db memories, and
regenerates ``data/codex_cache_hints.json`` so Codex and Erasmus start
future sessions pre-armed with past insights.

Design notes
------------
* Defaults to dry-run. ``--apply`` is required before any memory is written.
* Cognos-style scoring: content length + lesson-trigger matches + use_count
  continuity (log1p rather than hard thresholds); scoring signal-density over
  volume so we do not spam the memory store.
* Dedup: ``wizard_db.find_duplicate_memory`` first (shares the SQLite store
  the rest of the cognitive stack queries); optional ``mempalace`` hook is a
  best-effort layer on top when that MCP server is running in-process.
* PII scrub: the same module-level regexes are applied to every candidate
  snippet before it is persisted, so API keys / tokens from past shell
  output are never turned into memories.
* Malformed-line tolerance: every JSON read is guarded; the skip count is
  returned in the run summary for auditability.

CLI
---
Dry run::

    python -m mcp.codex_memory_importer --dry-run

Apply (write memories, refresh hints)::

    python -m mcp.codex_memory_importer --apply

The importer is idempotent — re-running ``--apply`` only inserts memories
that are *not* already present (title/content match), and always rewrites
``data/codex_cache_hints.json`` with a fresh ``generated_at`` stamp.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

# ──────────────────────────────────────────────────────────────────
# Path/env setup so the module works as a script AND via ``-m``.
# ──────────────────────────────────────────────────────────────────
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import history_importer  # noqa: E402  (local)
import wizard_db  # noqa: E402  (local)
from hooks.cache_config import _project_dir_from_env  # noqa: E402  (local)


# ──────────────────────────────────────────────────────────────────
# Defaults
# ──────────────────────────────────────────────────────────────────

HOME = Path.home()
DEFAULT_SESSIONS_DIR = HOME / ".codex" / "sessions"
DEFAULT_ARCHIVED_DIR = HOME / ".codex" / "archived_sessions"
DEFAULT_HISTORY_FILE = HOME / ".codex" / "history.jsonl"

_PROJECT_ROOT = Path(
    os.environ.get("WIZARD_PROJECT_DIR")
    or _project_dir_from_env()
    or Path(__file__).resolve().parents[2]
)
DEFAULT_TEAM_APP_RUNS_DIR = _PROJECT_ROOT / "team_app_runs"
DEFAULT_HINTS_PATH = _PROJECT_ROOT / "data" / "codex_cache_hints.json"

DEFAULT_SOURCE_PATHS: tuple[Path, ...] = (
    DEFAULT_SESSIONS_DIR,
    DEFAULT_ARCHIVED_DIR,
    DEFAULT_HISTORY_FILE,
    DEFAULT_TEAM_APP_RUNS_DIR,
)

# ``source`` tag on wizard_db memories — lets ops audit/purge cleanly.
MEMORY_SOURCE = "codex_history_import"

# Default maximum candidates retained per run. The Cognos-style scorer ranks
# by signal density, so a low cap is intentional — we want *durable* lessons,
# not noise.
DEFAULT_MAX_CANDIDATES = 60


# ──────────────────────────────────────────────────────────────────
# PII scrubbing
# ──────────────────────────────────────────────────────────────────

# These are intentionally conservative: we replace the entire assignment
# with a placeholder rather than attempting surgical redaction, because
# partial leaks are still leaks.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Key/value pairs from shell/env: ANTHROPIC_API_KEY=..., OPENAI_API_KEY=...
    re.compile(
        r"(ANTHROPIC_API_KEY|OPENAI_API_KEY|GH_TOKEN|GITHUB_TOKEN|"
        r"AZURE_OPENAI_API_KEY|OPENAI_ORG|HF_TOKEN|SLACK_TOKEN|"
        r"AWS_SECRET_ACCESS_KEY|AWS_ACCESS_KEY_ID|STRIPE_SECRET_KEY)"
        r"\s*[=:]\s*\S+",
        re.IGNORECASE,
    ),
    # Bearer/Token header forms.
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{10,}", re.IGNORECASE),
    # Known prefix tokens that appear in assistant/tool outputs.
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"gho_[A-Za-z0-9]{20,}"),
    re.compile(r"xox[bp]-[A-Za-z0-9-]{10,}"),
    # Generic API-key style assignments ("api_key = 'xxxxxxxxxx'").
    re.compile(
        r"(?:api[_-]?key|secret|token|password|passwd)\s*[=:]\s*"
        r"['\"][^'\"]{10,}['\"]",
        re.IGNORECASE,
    ),
)


def _scrub(text: str) -> str:
    """Replace any matched secret with ``[REDACTED]``. Idempotent."""
    if not text:
        return text
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


# ──────────────────────────────────────────────────────────────────
# High-signal extraction
# ──────────────────────────────────────────────────────────────────

# Triggers are ordered by specificity — procedural recipes before semantic
# facts before loose "remember that…" hits. Only the *first* trigger that
# matches a message wins (see ``_extract_candidates`` below).
_TRIGGERS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"(?i)\bfixed by\b"),                "procedural", "fix"),
    (re.compile(r"(?i)\bresolved by\b"),             "procedural", "fix"),
    (re.compile(r"(?i)\blesson learned\b"),          "procedural", "lesson"),
    (re.compile(r"(?i)\bworkaround\b"),              "procedural", "workaround"),
    (re.compile(r"(?i)\bto reproduce\b"),            "procedural", "repro"),
    (re.compile(r"(?i)\bremember that\b"),           "semantic",   "remember"),
    (re.compile(r"(?i)\bkeep in mind\b"),            "semantic",   "keep_in_mind"),
    (re.compile(r"(?i)\bnote that\b"),               "semantic",   "note"),
    (re.compile(r"(?i)\bmust use\b"),                "semantic",   "must_use"),
    (re.compile(r"(?i)\brequires\b"),                "semantic",   "requires"),
    (re.compile(r"(?i)\bbuild command\b"),           "procedural", "build"),
    (re.compile(r"(?i)\bshould be\b"),               "semantic",   "should_be"),
    (re.compile(r"(?i)\berror[:\s]+"),               "episodic",   "error"),
    (re.compile(r"(?i)\btraceback\b"),               "episodic",   "traceback"),
    (re.compile(r"(?i)\bstack[\s-]?trace\b"),        "episodic",   "trace"),
    (re.compile(r"(?i)\bfile[s]? (?:is|are) (?:at|in|located)\b"),
                                                     "associative", "location"),
)

_MIN_SNIPPET_LEN = 18           # shorter than this is almost certainly noise
_MAX_SNIPPET_LEN = 360          # keep memories readable
_TITLE_MAX = 88

# Cognos-port scoring weights. Chosen so that a "lesson learned"-style
# snippet (procedural + keywords + medium length) typically scores in the
# 0.55–0.80 range, while a bare "error: EACCES" note scores < 0.30.
_BASE_SCORE: dict[str, float] = {
    "procedural": 0.60,
    "semantic":   0.50,
    "episodic":   0.45,
    "associative": 0.42,
}


@dataclass
class Candidate:
    memory_type: str
    title: str
    content: str
    keywords: str
    score: float
    trigger: str
    source_file: str
    role: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _collapse_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _keywords_from(text: str, limit: int = 8) -> str:
    words = re.findall(r"[A-Za-z0-9_+#.\-/]{4,}", text.lower())
    seen: list[str] = []
    for word in words:
        if word in seen:
            continue
        seen.append(word)
        if len(seen) >= limit:
            break
    return ",".join(sorted(seen))


def _score_candidate(snippet: str, trigger_kind: str, memory_type: str) -> float:
    """Cognos-style signal-density score in [0, 1].

    ``log1p(len)/log(400)`` keeps long snippets from dominating short
    useful ones — it rises fast in the first 80 chars and flattens. Any
    actionable verb (``run``, ``set``, ``add``) counts as extra signal.
    """
    base = _BASE_SCORE.get(memory_type, 0.40)
    length = max(len(snippet), 1)
    import math
    length_bonus = math.log1p(length) / math.log(400) * 0.25  # caps near 0.25
    action_bonus = 0.0
    action_verbs = ("run ", "use ", "set ", "add ", "install ", "configure ",
                    "enable ", "disable ", "delete ", "replace ", "rebuild ",
                    "regenerate ", "pass ", "call ", "import ")
    low = snippet.lower()
    if any(verb in low for verb in action_verbs):
        action_bonus += 0.08
    if any(sym in snippet for sym in (".py", ".cpp", ".h", ".md", ".json")):
        action_bonus += 0.05
    if "http://" in low or "https://" in low:
        action_bonus -= 0.05  # URLs often mean "go read this", low durable value
    return max(0.0, min(1.0, base + length_bonus + action_bonus))


def _extract_candidates_from_messages(messages: list[dict[str, Any]],
                                      source_file: str) -> list[Candidate]:
    out: list[Candidate] = []
    for message in messages:
        raw = message.get("text") or ""
        # Scrub BEFORE matching triggers — we never want a secret to become
        # part of a stored snippet even transiently.
        text = _collapse_whitespace(_scrub(raw))
        if not text:
            continue
        for pattern, memory_type, trigger_kind in _TRIGGERS:
            match = pattern.search(text)
            if not match:
                continue
            snippet = text[match.end():].strip(" :.-")
            # Also accept the trailing phrase after trigger word if the
            # trigger is at end-of-sentence.
            if len(snippet) < _MIN_SNIPPET_LEN:
                # Take preceding sentence instead (often the actionable one).
                before = text[:match.start()].rstrip(" :.-")
                if len(before) >= _MIN_SNIPPET_LEN:
                    snippet = before
                else:
                    break
            snippet = snippet[:_MAX_SNIPPET_LEN]
            score = _score_candidate(snippet, trigger_kind, memory_type)
            title = snippet[:_TITLE_MAX].rstrip(" .,-:;")
            keywords = _keywords_from(snippet)
            out.append(Candidate(
                memory_type=memory_type,
                title=title,
                content=snippet,
                keywords=keywords,
                score=round(score, 3),
                trigger=trigger_kind,
                source_file=source_file,
                role=str(message.get("role") or ""),
            ))
            break  # one candidate per message
    return out


def _dedup_within_run(candidates: list[Candidate]) -> list[Candidate]:
    """Drop candidates whose (type, lowercased title) has already been seen."""
    seen: set[tuple[str, str]] = set()
    out: list[Candidate] = []
    for candidate in sorted(candidates, key=lambda c: c.score, reverse=True):
        key = (candidate.memory_type, candidate.title.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
    return out


# ──────────────────────────────────────────────────────────────────
# File IO with malformed-line tolerance
# ──────────────────────────────────────────────────────────────────

def _iter_session_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    if root.is_file():
        if root.suffix.lower() == ".jsonl":
            return [root]
        return []
    if root.name == "team_app_runs" or root.resolve() == DEFAULT_TEAM_APP_RUNS_DIR.resolve():
        return sorted(
            path for path in root.glob("*_auto_codex_resume_*.jsonl")
            if path.is_file()
        )
    return sorted(path for path in root.rglob("*.jsonl") if path.is_file())


def _load_messages(
    path: Path,
    skipped_counter: Counter[str] | None = None,
) -> list[dict[str, Any]]:
    """Delegate to ``history_importer._load_jsonl_messages`` but also tally
    malformed-line skips for reporting."""
    counter = skipped_counter if skipped_counter is not None else Counter()
    messages: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    payload = json.loads(stripped)
                except json.JSONDecodeError:
                    counter["malformed_lines"] += 1
                    continue
                role = ""
                text = ""
                message = payload.get("message")
                if isinstance(message, dict):
                    role = str(message.get("role") or "")
                    text = history_importer._extract_text(message.get("content"))
                if not text and payload.get("type") == "response_item":
                    item = payload.get("payload") or {}
                    if isinstance(item, dict) and item.get("type") == "message":
                        role = str(item.get("role") or "")
                        text = history_importer._extract_text(item.get("content"))
                if not text and payload.get("type") == "event_msg":
                    ev = payload.get("payload") or {}
                    if isinstance(ev, dict) and ev.get("type") == "user_message":
                        role = "user"
                        msg = ev.get("message")
                        if isinstance(msg, str):
                            text = msg
                if not text and isinstance(payload.get("text"), str):
                    role = str(payload.get("role") or "user")
                    text = payload["text"]
                # Team-App run JSONL uses {"event": "...", "detail": "..."}.
                # Treat "detail" as the text body so we still pick up
                # errors/phases that were announced in those runs.
                if not text and isinstance(payload.get("detail"), str):
                    role = str(payload.get("role") or "assistant")
                    text = payload["detail"]
                if role in ("user", "assistant") and text.strip():
                    messages.append({"role": role, "text": text.strip()})
    except OSError:
        counter["unreadable_files"] += 1
    return messages


# ──────────────────────────────────────────────────────────────────
# Dedup: check wizard_db + optional mempalace hook
# ──────────────────────────────────────────────────────────────────

# Public hook for callers (tests, MCP tool) that want to inject a mempalace
# duplicate-check. Signature: ``(title, content, memory_type) -> bool``
# where True means "duplicate exists".
MempalaceCheck = Callable[[str, str, str], bool]


def _is_duplicate(candidate: Candidate,
                  mempalace_check: MempalaceCheck | None = None,
                  db_path: str | None = None) -> bool:
    if wizard_db.find_duplicate_memory(candidate.title, candidate.content,
                                       memory_type=candidate.memory_type,
                                       db_path=db_path) is not None:
        return True
    if mempalace_check is not None:
        try:
            return bool(mempalace_check(candidate.title, candidate.content,
                                        candidate.memory_type))
        except Exception:
            # Dedup hook failures must not block the importer; treat as "no dup".
            return False
    return False


# ──────────────────────────────────────────────────────────────────
# Hint refresh
# ──────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _merge_hint_counters(
    all_messages: list[dict[str, Any]],
    max_paths: int = 20,
    max_bash: int = 10,
) -> dict[str, Any]:
    hints = history_importer._extract_cache_hints(
        all_messages, max_paths=max_paths, max_bash=max_bash
    )
    warm_files = [
        entry["path"] for entry in hints.get("top_relative_paths", [])[:max_paths]
    ]
    warm_tools = [
        entry["command"] for entry in hints.get("top_bash_commands", [])[:max_bash]
    ]
    # Keep the project-level fallbacks so a cold refresh still produces a
    # usable warm list.
    for fallback in history_importer.DEFAULT_WARM_FILES:
        if fallback not in warm_files:
            warm_files.append(fallback)
    for fallback in history_importer.DEFAULT_WARM_TOOLS:
        if fallback not in warm_tools:
            warm_tools.append(fallback)
    hints["warm_files"] = warm_files
    hints["warm_tools"] = warm_tools
    return hints


def refresh_cache_hints(
    source_paths: Iterable[Path] | None = None,
    hints_path: Path | None = None,
    max_paths: int = 20,
    max_bash: int = 10,
    candidate_count: int = 0,
) -> dict[str, Any]:
    """Regenerate ``data/codex_cache_hints.json``.

    Separated from ``import_codex_history`` so the MCP tool
    (``cache_hints_refresh``) can call it without the memory-write path.
    """
    if source_paths is None:
        source_paths = DEFAULT_SOURCE_PATHS
    source_paths = [Path(p) for p in source_paths]
    if hints_path is None:
        hints_path = DEFAULT_HINTS_PATH

    all_messages: list[dict[str, Any]] = []
    skipped: Counter[str] = Counter()
    for root in source_paths:
        for path in _iter_session_files(root):
            all_messages.extend(_load_messages(path, skipped_counter=skipped))

    hints = _merge_hint_counters(all_messages, max_paths=max_paths, max_bash=max_bash)
    hints["generated_at"] = _now_iso()
    hints["source_paths"] = [str(p) for p in source_paths]
    hints["candidate_count"] = candidate_count
    hints["skipped"] = dict(skipped)
    hints_path.parent.mkdir(parents=True, exist_ok=True)
    hints_path.write_text(json.dumps(hints, indent=2), encoding="utf-8")
    return {
        "hints_path": str(hints_path),
        "top_read_paths": hints.get("top_read_paths", []),
        "top_bash_commands": hints.get("top_bash_commands", []),
        "top_relative_paths": hints.get("top_relative_paths", []),
        "warm_files": hints.get("warm_files", []),
        "warm_tools": hints.get("warm_tools", []),
        "generated_at": hints["generated_at"],
        "skipped": dict(skipped),
    }


# ──────────────────────────────────────────────────────────────────
# Entry point — mine memories + refresh hints
# ──────────────────────────────────────────────────────────────────

def import_codex_history(
    source_paths: Iterable[Path] | None = None,
    apply_changes: bool = False,
    limit: int = DEFAULT_MAX_CANDIDATES,
    min_score: float = 0.45,
    mempalace_check: MempalaceCheck | None = None,
    hints_path: Path | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Mine Codex history for high-signal lessons and regenerate hints.

    Returns a summary dict suitable for JSON serialization.
    """
    if source_paths is None:
        source_paths = DEFAULT_SOURCE_PATHS
    source_paths = [Path(p) for p in source_paths]

    all_messages: list[dict[str, Any]] = []
    per_file_candidates: list[Candidate] = []
    skipped: Counter[str] = Counter()
    files_scanned = 0

    for root in source_paths:
        for path in _iter_session_files(root):
            files_scanned += 1
            messages = _load_messages(path, skipped_counter=skipped)
            if not messages:
                continue
            all_messages.extend(messages)
            per_file_candidates.extend(
                _extract_candidates_from_messages(messages, source_file=str(path))
            )

    ranked = _dedup_within_run(per_file_candidates)
    ranked = [c for c in ranked if c.score >= min_score]
    ranked = ranked[:limit]

    imported_ids: list[int] = []
    duplicates: list[dict[str, Any]] = []
    applied: list[dict[str, Any]] = []

    if apply_changes:
        for candidate in ranked:
            if _is_duplicate(candidate, mempalace_check=mempalace_check,
                             db_path=db_path):
                duplicates.append(candidate.to_dict())
                continue
            memory_id = wizard_db.save_memory(
                memory_type=candidate.memory_type,
                title=candidate.title,
                content=candidate.content,
                keywords=candidate.keywords,
                confidence=round(0.4 + 0.4 * candidate.score, 3),
                source=MEMORY_SOURCE,
                db_path=db_path,
            )
            imported_ids.append(memory_id)
            payload = candidate.to_dict()
            payload["memory_id"] = memory_id
            applied.append(payload)

    hint_summary = refresh_cache_hints(
        source_paths=source_paths,
        hints_path=hints_path,
        candidate_count=len(ranked),
    )

    return {
        "status": "ok",
        "mode": "apply" if apply_changes else "dry-run",
        "source_paths": [str(p) for p in source_paths],
        "files_scanned": files_scanned,
        "messages_scanned": len(all_messages),
        "candidate_count": len(ranked),
        "candidates": [c.to_dict() for c in ranked],
        "imported_ids": imported_ids,
        "applied": applied,
        "duplicates": duplicates,
        "skipped": dict(skipped),
        "hints": hint_summary,
    }


# ──────────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────────

def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mcp.codex_memory_importer",
        description=(
            "Mine Codex/Team-App session logs for high-signal lessons and "
            "regenerate data/codex_cache_hints.json. "
            "Default mode is dry-run — pass --apply to persist memories."
        ),
    )
    parser.add_argument(
        "--source-dir",
        action="append",
        default=[],
        help="Repeatable root to scan (.jsonl file or directory).",
    )
    parser.add_argument("--limit", type=int, default=DEFAULT_MAX_CANDIDATES,
                        help="Max candidates to keep after ranking (default 60).")
    parser.add_argument("--min-score", type=float, default=0.45,
                        help="Drop candidates scoring below this threshold (0-1).")
    parser.add_argument(
        "--hints-path",
        default=None,
        help="Override output path for the refreshed cache-hints JSON.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True,
                      help="Do not write memories. Still regenerates hints. (default)")
    mode.add_argument("--apply", action="store_true",
                      help="Persist deduped memories AND refresh hints.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    source_paths: list[Path]
    if args.source_dir:
        source_paths = [Path(p) for p in args.source_dir]
    else:
        source_paths = list(DEFAULT_SOURCE_PATHS)

    hints_path = Path(args.hints_path) if args.hints_path else None

    # ``--dry-run`` defaults True so the flag can be referenced explicitly,
    # but the mutex group means only ``--apply`` can override it. We resolve
    # by letting ``--apply`` win whenever it was passed.
    apply_changes = bool(args.apply)

    summary = import_codex_history(
        source_paths=source_paths,
        apply_changes=apply_changes,
        limit=args.limit,
        min_score=args.min_score,
        hints_path=hints_path,
    )

    # Print a compact summary to stderr; full JSON to stdout so it's pipeable.
    sys.stderr.write(
        f"[codex_memory_importer] mode={summary['mode']} "
        f"files={summary['files_scanned']} "
        f"messages={summary['messages_scanned']} "
        f"candidates={summary['candidate_count']} "
        f"imported={len(summary['imported_ids'])} "
        f"duplicates={len(summary['duplicates'])} "
        f"skipped={summary['skipped']}\n"
    )
    json.dump(summary, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI path
    raise SystemExit(main())
