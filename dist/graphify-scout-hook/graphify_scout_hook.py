#!/usr/bin/env python3
"""UserPromptSubmit hook — Graphify-style path shortlist.

Port of the Graphify scout pack from
`open_ai/codex/codex-rs/context-pack/src/lib.rs` (which itself was promoted
from `context-reducer-lab/src/context_pack.rs::render_graphify_scout_pack`).

The pattern: on a fresh task-shaped prompt, walk the project root, score every
candidate file against the prompt's alphanumeric terms (path-name match plus
bounded content scan of the top-N candidates), and emit a `<context_pack>`
block listing the top paths. Claude Code surfaces stdout from
UserPromptSubmit hooks as additional turn context, so the listed paths land
in the model's prompt before it starts exploring.

Failure modes: fail-open (any exception exits 0 with no output).

Disabled by setting WIZARD_GRAPHIFY_SCOUT=0.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Iterable

# Treat empty/no input as "skip silently".
DEFAULT_PATH_BUDGET = 16
MAX_CONTENT_SCORE_FILES = 256
MAX_READ_BYTES = 32_000
MAX_FILES_WALKED = 12_000
MAX_TOTAL_RUNTIME_SECONDS = 1.5

_GENERATED_DIR_NAMES = frozenset(
    {
        ".codex-test-temp",
        ".git",
        ".hg",
        ".svn",
        ".cache",
        ".gsd",
        ".gradle",
        ".idea",
        ".mypy_cache",
        ".next",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".turbo",
        ".venv",
        "__pycache__",
        "_deps",
        "bazel-bin",
        "bazel-out",
        "bazel-testlogs",
        "build",
        "build_clangd",
        "build_dbg",
        "build_standalone",
        "coverage",
        "dist",
        "graphify-out",
        "htmlcov",
        "logs",
        "node_modules",
        "out",
        "pytest-tempfiles",
        "repomix-output",
        "target",
        "venv",
    }
)

_CANDIDATE_SUFFIXES = frozenset(
    {
        ".rs",
        ".ps1",
        ".psm1",
        ".psd1",
        ".c",
        ".cc",
        ".cpp",
        ".cxx",
        ".h",
        ".hpp",
        ".hh",
        ".hxx",
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".bat",
        ".cmd",
        ".toml",
        ".md",
        ".json",
    }
)

_TASK_TRIGGERS = (
    # Original codex set
    "implement",
    "fix",
    "review",
    "debug",
    "test",
    "identify",
    "find",
    "inspect",
    "where",
    "which files",
    "what files",
    "map",
    "explore",
    "codebase",
    "repo",
    "project",
    "integrate",
    "bootstrap",
    "installer",
    "spawn_agent",
    "fresh turn",
    "context pack",
    # Edit-style verbs
    "convert",
    "refactor",
    "remove",
    "delete",
    "add",
    "wire",
    "trace",
    "audit",
    "port",
    "rewrite",
    "rename",
    "move",
    "split",
    "merge",
    "fold",
    "extract",
    "introduce",
    "drop",
    "clean",
    "prune",
    "purge",
    "sync",
    "align",
    "match ",
    "mirror",
    "build",
    "compile",
    "rebuild",
    # Inquiry / discovery / explanation verbs
    "show",
    "list",
    "look ",
    "check",
    "tell",
    "explain",
    "describe",
    "summarize",
    "summarise",
    "outline",
    "walk",
    "compare",
    "diff",
    "scan",
    "study",
    "open",
    "read",
    "search",
    "grep",
    "analyze",
    "analyse",
    "diagnose",
    "investigate",
    "report on",
    "report about",
    # Question shapes — but only with a verb-like word that suggests code work
    "how does",
    "how do ",
    "how is ",
    "how are ",
    "what does",
    "what do ",
    "what is the",
    "where does",
    "where do ",
    "where is the",
    "why does",
    "why do ",
    "why is",
    "when does",
    "when do ",
    # Verification verbs
    "verify",
    "validate",
    "ensure",
    "guarantee",
    "confirm",
    # Tooling / workflow nouns
    "hook",
    "facade",
    "kernel",
    "pipeline",
    "workflow",
    "module",
    "function",
    "class",
    "method",
    "symbol",
    "test case",
    "tests",
)

_OPERATIONAL_BOOSTS = (
    # (prompt-needle tuple, path-substring tuple, boost)
    (("context pack", "context-pack"), ("context_pack",), 400),
    (("first moves", "first_moves"), ("first_moves",), 250),
    (
        ("install", "installer", "bootstrap", "setup"),
        ("install", "bootstrap", "setup", "requirements", ".bat", ".cmd"),
        450,
    ),
    (("hook",), ("/hooks/", "_hook.py", "hooks/"), 350),
    (("mcp",), ("/mcp/", "mcp_"), 300),
    (("verify_mar08", "march 8", "march8", "mar08"), ("verify_mar08",), 400),
    (("c_core", "c-core"), ("c_core",), 250),
    (("standalone", "ranging_analyzer"), ("standalone",), 300),
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{3,}")


def _read_input() -> dict:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def _prompt_terms(prompt: str) -> set[str]:
    return {tok.lower() for tok in _TOKEN_RE.findall(prompt)}


def _is_taskish(prompt: str) -> bool:
    lower = prompt.lower()
    return any(needle in lower for needle in _TASK_TRIGGERS)


def _is_explicit_repo_routing(prompt: str) -> bool:
    lower = prompt.lower()
    routing = (
        "map this repo",
        "map the repo",
        "map this codebase",
        "explore this repo",
        "inspect this repo",
        "inspect the repo",
        "inspect the codebase",
        "where is ",
        "where should ",
        "which files",
        "what files",
        "repo exploration",
        "codebase exploration",
    )
    return any(needle in lower for needle in routing)


_PATH_EXT_RE = re.compile(
    r"\.(?:py|cpp|cc|cxx|c|h|hpp|hxx|hh|rs|ts|tsx|js|jsx|go|java|"
    r"kt|swift|rb|php|cs|fs|ml|mli|ex|exs|md|toml|yaml|yml|json|xml|"
    r"sh|bat|cmd|ps1|psm1|psd1|sql)\b"
)
_PATH_SEP_RE = re.compile(r"[\\/][A-Za-z0-9_.\-]+[\\/][A-Za-z0-9_.\-]+")


def _has_path_extension(prompt: str) -> bool:
    return bool(_PATH_EXT_RE.search(prompt))


def _has_directory_path(prompt: str) -> bool:
    return bool(_PATH_SEP_RE.search(prompt))


def _should_render(prompt: str) -> bool:
    if not prompt or not prompt.strip():
        return False
    if len(_prompt_terms(prompt)) < 2:
        return False
    if _is_taskish(prompt) or _is_explicit_repo_routing(prompt):
        return True
    # Conservative widening: only widen for prompts that explicitly name a
    # file extension or a directory-style path. A bare snake_case/camelCase
    # identifier is too narrow — the canary on Serial_to_Google_Doc_topdown
    # showed it tripled tool_uses and +29% cost vs no hook because the
    # 16-path list invited unnecessary reads for a one-symbol question.
    return _has_path_extension(prompt) or _has_directory_path(prompt)


def _has_existing_pack(prompt: str) -> bool:
    lower = prompt.lower()
    return "<context_pack" in lower or "scout_evidence:" in lower


def _is_low_value_path(rel: str, prompt_lower: str) -> bool:
    lower = rel.lower()
    if lower.startswith("docs/_generated") or "/_generated_" in lower:
        return True
    if "/pytest-tempfiles/" in lower or "/.codex-test-temp/" in lower:
        return True
    if lower.startswith("reports/") or lower == "reports":
        # Codex parity: keep if the user explicitly named the path.
        return rel.lower() not in prompt_lower
    if "/current_scout_cache/" in lower or "/op-compare-" in lower:
        return True
    return False


def _walk_project(root: Path, prompt_lower: str, deadline: float) -> Iterable[str]:
    walked = 0
    for current_root, dirs, files in os.walk(root):
        if time.monotonic() > deadline:
            break
        # Prune in place so os.walk skips generated subtrees.
        dirs[:] = [
            d
            for d in dirs
            if d not in _GENERATED_DIR_NAMES and not d.startswith("cmake-build")
        ]
        rel_root = Path(current_root).relative_to(root)
        for name in files:
            if walked >= MAX_FILES_WALKED:
                return
            walked += 1
            suffix = Path(name).suffix.lower()
            if suffix not in _CANDIDATE_SUFFIXES:
                continue
            rel = (rel_root / name).as_posix() if rel_root.parts else name
            if _is_low_value_path(rel, prompt_lower):
                continue
            yield rel


def _path_prompt_score(path: str, terms: set[str]) -> int:
    if not terms:
        return 0
    lower = path.lower()
    hits = sum(1 for term in terms if term in lower)
    return min(hits, 24) * 25


def _operational_boost(prompt_lower: str, path: str) -> int:
    path_lower = path.lower()
    boost = 0
    for prompt_needles, path_needles, value in _OPERATIONAL_BOOSTS:
        if any(n in prompt_lower for n in prompt_needles) and any(
            n in path_lower for n in path_needles
        ):
            boost += value
    return boost


def _content_score(full_path: Path, terms: set[str]) -> int:
    if not terms:
        return 0
    try:
        with full_path.open("rb") as fh:
            data = fh.read(MAX_READ_BYTES)
    except OSError:
        return 0
    text = data.decode("utf-8", errors="replace").lower()
    hits = sum(1 for term in terms if term in text)
    return min(hits, 24) * 18


def _select_paths(root: Path, prompt: str, budget: int, deadline: float) -> list[str]:
    terms = _prompt_terms(prompt)
    if not terms:
        return []
    prompt_lower = prompt.lower()
    # Collect every candidate at path-only score (matches codex repo_inventory).
    scored: list[tuple[int, str]] = []
    for rel in _walk_project(root, prompt_lower, deadline):
        score = _path_prompt_score(rel, terms) + _operational_boost(prompt_lower, rel)
        scored.append((score, rel))
    if not scored:
        return []
    # Sort, take top window, then content-score that window. Files whose path
    # score was zero can still surface here if their content matches.
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    window = scored[:MAX_CONTENT_SCORE_FILES]
    enriched: list[tuple[int, str]] = []
    for score, rel in window:
        if time.monotonic() > deadline:
            enriched.append((score, rel))
            continue
        full = root / rel
        enriched.append((score + _content_score(full, terms), rel))
    enriched.sort(key=lambda pair: (-pair[0], pair[1]))
    return [rel for score, rel in enriched if score > 0][: max(1, budget)]


def _render_pack(paths: list[str], cwd: str) -> str:
    lines = [
        '<context_pack variant="graphify_scout_pack" '
        'source="wizard_erasmus_graphify_hook">',
        f"CWD: {cwd}",
        "SCOUT_EVIDENCE:",
    ]
    for path in paths:
        lines.append(f"- {path}")
    lines.append(
        "FIRST_READS: read the listed paths first when they fit the task."
    )
    lines.append(
        "FRESHNESS: derived from current repo scan; "
        "read exact files before editing."
    )
    lines.append(
        "VERIFICATION: treat these paths as first reads, not answers."
    )
    lines.append("</context_pack>")
    return "\n".join(lines)


def main() -> int:
    if os.environ.get("WIZARD_GRAPHIFY_SCOUT") == "0":
        return 0
    payload = _read_input()
    prompt = (payload.get("prompt") or "").strip()
    cwd = payload.get("cwd") or os.getcwd()
    if not prompt or not _should_render(prompt) or _has_existing_pack(prompt):
        return 0
    root = Path(cwd)
    if not root.is_dir():
        return 0
    deadline = time.monotonic() + MAX_TOTAL_RUNTIME_SECONDS
    paths = _select_paths(root, prompt, DEFAULT_PATH_BUDGET, deadline)
    if not paths:
        return 0
    sys.stdout.write(_render_pack(paths, cwd))
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        # Fail-open: never block prompt submission.
        sys.exit(0)
