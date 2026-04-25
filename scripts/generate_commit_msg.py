#!/usr/bin/env python3
"""Deterministic commit-message generator.

Builds a conventional-commit subject line from ``git diff --stat --cached``
plus a small verb table, no LLM call. When the diff is too sprawling or
mixed for the heuristic to be honest, prints ``LOW_CONFIDENCE`` on its own
first line so the caller can hand control back to Claude.

Stdlib only. Designed to be invokable from a PreToolUse hook with a
≤2 s budget; heaviest call is ``git diff --stat --cached`` itself.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Iterable


# Verb table in priority order: first regex hit wins.
# Keys are conventional-commit verbs the script will emit.
VERB_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("test",     re.compile(r"(?:^|/)(?:tests?|test_[^/]+\.py|.+_test\.(?:py|cpp|h)|conftest\.py)$", re.IGNORECASE)),
    ("docs",     re.compile(r"(?:^|/)(?:docs?/|README|CHANGELOG|.+\.md)$", re.IGNORECASE)),
    ("chore",    re.compile(r"(?:^|/)(?:\.gitignore|\.gitattributes|.+\.yml|.+\.yaml|.+\.toml|.+\.cmake|CMakeLists\.txt|requirements.+\.txt|package(?:-lock)?\.json)$", re.IGNORECASE)),
    ("ci",       re.compile(r"(?:^|/)(?:\.github/|\.gitlab-ci\.yml|azure-pipelines\.yml|tox\.ini)", re.IGNORECASE)),
    ("style",    re.compile(r"(?:^|/).+\.(?:css|scss|less)$", re.IGNORECASE)),
)
DEFAULT_VERB = "feat"
FIX_HINTS = re.compile(r"\b(?:fix|bug|crash|regression|hotfix|patch)\b", re.IGNORECASE)
REFACTOR_HINTS = re.compile(r"\b(?:refactor|cleanup|extract|rename|reorganize)\b", re.IGNORECASE)


def _run(cmd: list[str], cwd: Path | None = None) -> str:
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10, cwd=str(cwd) if cwd else None
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _diff_stat_cached(cwd: Path) -> list[tuple[str, int]]:
    """Return [(path, churn), ...] from ``git diff --stat --cached``."""
    raw = _run(["git", "diff", "--stat=200", "--cached"], cwd=cwd)
    rows: list[tuple[str, int]] = []
    for line in raw.splitlines():
        if "|" not in line:
            continue
        try:
            path_part, count_part = line.split("|", 1)
            path = path_part.strip()
            churn_match = re.search(r"\d+", count_part)
            churn = int(churn_match.group()) if churn_match else 0
            if path and not path.startswith("Bin "):
                rows.append((path, churn))
        except (ValueError, AttributeError):
            continue
    return rows


def _classify_files(files: list[str]) -> str:
    """Pick the conventional-commit verb based on changed file mix."""
    counts: Counter[str] = Counter()
    for path in files:
        for verb, pattern in VERB_RULES:
            if pattern.search(path):
                counts[verb] += 1
                break
        else:
            counts[DEFAULT_VERB] += 1
    if not counts:
        return DEFAULT_VERB
    # When ≥70% of files match a single verb, that verb wins.
    total = sum(counts.values())
    top_verb, top_n = counts.most_common(1)[0]
    if top_n / total >= 0.7:
        return top_verb
    return DEFAULT_VERB


def _scope_from_paths(files: list[str]) -> str:
    """Pick a top-level scope (e.g. team_app, mcp, docs) from changed paths."""
    if not files:
        return ""
    scopes: Counter[str] = Counter()
    for path in files:
        parts = Path(path).parts
        if not parts:
            continue
        if parts[0] in {"src", "tests", "scripts", "docs", "ai_wrappers", "skills"}:
            scope = parts[1] if len(parts) > 1 else parts[0]
        else:
            scope = parts[0]
        # Strip extensions for files at the root.
        scope = re.sub(r"\.(?:py|cpp|h|md|json|yaml|yml|toml|cmake)$", "", scope)
        scopes[scope] += 1
    top_scope, _ = scopes.most_common(1)[0]
    return top_scope[:24]


def _adjust_verb_with_recent_commits(verb: str, cwd: Path) -> str:
    """Look at the last 5 commit subjects: if the user has been fixing or
    refactoring, prefer that over the default 'feat' for ambiguous diffs."""
    if verb != DEFAULT_VERB:
        return verb
    raw = _run(["git", "log", "-5", "--format=%s"], cwd=cwd)
    if FIX_HINTS.search(raw):
        return "fix"
    if REFACTOR_HINTS.search(raw):
        return "refactor"
    return verb


def _summary_from_files(files: list[str]) -> str:
    """One short noun phrase describing what files were touched."""
    if not files:
        return "update"
    if len(files) == 1:
        return f"update {Path(files[0]).name}"
    parents = {Path(f).parts[0] for f in files if Path(f).parts}
    if len(parents) == 1:
        only = next(iter(parents))
        return f"update {only}/" if "/" not in only else f"update {only}"
    return f"update {len(files)} files"


def generate(cwd: Path) -> tuple[str, list[str]]:
    """Return (commit_message, reasons). Empty message means LOW_CONFIDENCE.

    LOW_CONFIDENCE is emitted when:
    - No staged files (caller should not be writing a commit message).
    - >25 files staged across >3 distinct top-level scopes (sprawling diff —
      Claude is more likely to summarize honestly).
    - Mixed verbs with no dominant category AND >10 files (heuristic too weak).
    """
    rows = _diff_stat_cached(cwd)
    files = [path for path, _ in rows]
    reasons: list[str] = []

    if not files:
        return "", ["no staged files"]

    if len(files) > 25:
        scopes_count = len({Path(f).parts[0] for f in files if Path(f).parts})
        if scopes_count > 3:
            return "", [f"sprawling: {len(files)} files across {scopes_count} top-level scopes"]

    verb = _classify_files(files)
    verb = _adjust_verb_with_recent_commits(verb, cwd)
    scope = _scope_from_paths(files)
    summary = _summary_from_files(files)

    counts: Counter[str] = Counter()
    for path in files:
        for v, pattern in VERB_RULES:
            if pattern.search(path):
                counts[v] += 1
                break
        else:
            counts[DEFAULT_VERB] += 1
    if len(counts) >= 3 and len(files) > 10:
        return "", [f"mixed verbs ({dict(counts)}) on {len(files)} files; heuristic too weak"]

    msg = f"{verb}({scope}): {summary}" if scope else f"{verb}: {summary}"
    if len(msg) > 72:
        msg = msg[:69] + "..."
    reasons.append(f"verb={verb} scope={scope} files={len(files)}")
    return msg, reasons


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", type=Path, default=Path.cwd(), help="Repo working dir")
    parser.add_argument("--show-reasons", action="store_true", help="Print reasoning to stderr")
    args = parser.parse_args(argv)

    msg, reasons = generate(args.cwd)
    if args.show_reasons:
        for r in reasons:
            print(f"# {r}", file=sys.stderr)
    if not msg:
        sys.stdout.write("LOW_CONFIDENCE\n" + (reasons[0] if reasons else "no reason captured") + "\n")
        return 2
    sys.stdout.write(msg + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
