#!/usr/bin/env python3
"""UserPromptSubmit hook — Graphify-style path shortlist.

Port of the Graphify scout pack from
``open_ai/codex/codex-rs/context-pack/src/lib.rs`` (which itself was
promoted from ``context-reducer-lab/src/context_pack.rs::render_graphify_scout_pack``).

The pattern: on a fresh task-shaped prompt, walk the project root, score
every candidate file against the prompt's alphanumeric terms (path-name
match plus bounded content scan of the top-N candidates), and emit a
``<context_pack>`` block listing the top paths. Claude Code surfaces
stdout from UserPromptSubmit hooks as additional turn context, so the
listed paths land in the model's prompt before it starts exploring.

Failure modes: fail-open (any exception exits 0 with no output).

Configuration (all optional):
  * ``WIZARD_GRAPHIFY_SCOUT=0`` — disable the hook entirely.
  * ``WIZARD_GRAPHIFY_SCOUT_BUDGET=N`` — override path-budget (default 16,
    clamped to [4, 64]).
  * ``WIZARD_GRAPHIFY_SCOUT_BOOSTS=/abs/path/boosts.json`` — repo-local
    operational boosts. Fallbacks: ``./.graphify-scout.json`` in the
    target repo, then ``~/.claude/graphify_scout_boosts.json``. The file
    is JSON in the form::

        {
          "boosts": [
            {"prompt": ["context pack"], "path": ["context_pack"], "score": 400}
          ]
        }
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Iterable

DEFAULT_PATH_BUDGET = 16
MIN_PATH_BUDGET = 4
MAX_PATH_BUDGET = 64
MAX_CONTENT_SCORE_FILES = 256
MAX_READ_BYTES = 32_000
MAX_FILES_WALKED = 12_000
MAX_TOTAL_RUNTIME_SECONDS = 1.5
INVENTORY_CACHE_TTL_SECONDS = 300  # 5 minutes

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

# Single-word verbs — matched on word boundaries to avoid false positives
# like ``test`` matching ``contest`` or ``add`` matching ``addition``.
_VERB_TRIGGERS: tuple[str, ...] = (
    # Edit / authoring
    "implement",
    "fix",
    "review",
    "debug",
    "test",
    "tests",
    "verify",
    "validate",
    "ensure",
    "confirm",
    "convert",
    "refactor",
    "remove",
    "delete",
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
    "mirror",
    "build",
    "compile",
    "rebuild",
    "integrate",
    "bootstrap",
    "installer",
    # Inquiry / explanation
    "identify",
    "find",
    "inspect",
    "explore",
    "show",
    "list",
    "check",
    "tell",
    "explain",
    "describe",
    "summarize",
    "summarise",
    "outline",
    "compare",
    "scan",
    "study",
    "analyze",
    "analyse",
    "diagnose",
    "investigate",
    # Tooling / workflow nouns that strongly imply repo work
    "facade",
    "kernel",
    "pipeline",
    "workflow",
    "module",
    "function",
    "class",
    "method",
    "symbol",
    "hook",
    "codebase",
    "repo",
    "project",
)

# Multi-word phrases — substring-matched (case-insensitive). Spaces
# inside the phrase already prevent most false positives.
_PHRASE_TRIGGERS: tuple[str, ...] = (
    "where is",
    "where should",
    "where does",
    "where do ",
    "what is the",
    "what does",
    "what do ",
    "which files",
    "what files",
    "how does",
    "how do ",
    "how is ",
    "how are ",
    "why does",
    "why do ",
    "why is",
    "when does",
    "when do ",
    "spawn_agent",
    "fresh turn",
    "context pack",
    "context-pack",
    "report on",
    "report about",
    "look at",
    "walk through",
)

_VERB_TRIGGER_RE = re.compile(
    r"\b(?:" + "|".join(map(re.escape, _VERB_TRIGGERS)) + r")\b",
    re.IGNORECASE,
)

# Built-in fallback operational boosts kept conservative for portability.
# Repo-specific boosts go in the optional JSON config (see module docstring).
_DEFAULT_OPERATIONAL_BOOSTS: tuple[tuple[tuple[str, ...], tuple[str, ...], int], ...] = (
    (("context pack", "context-pack"), ("context_pack",), 400),
    (("first moves", "first_moves"), ("first_moves",), 250),
    (("hook",), ("/hooks/", "_hook.py", "_hook.ps1"), 350),
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{3,}")
_PATH_EXT_RE = re.compile(
    r"\.(?:py|cpp|cc|cxx|c|h|hpp|hxx|hh|rs|ts|tsx|js|jsx|go|java|"
    r"kt|swift|rb|php|cs|fs|ml|mli|ex|exs|md|toml|yaml|yml|json|xml|"
    r"sh|bat|cmd|ps1|psm1|psd1|sql)\b"
)
_PATH_SEP_RE = re.compile(r"[\\/][A-Za-z0-9_.\-]+[\\/][A-Za-z0-9_.\-]+")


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
    if _VERB_TRIGGER_RE.search(prompt) is not None:
        return True
    lower = prompt.lower()
    return any(needle in lower for needle in _PHRASE_TRIGGERS)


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


def _has_path_extension(prompt: str) -> bool:
    return bool(_PATH_EXT_RE.search(prompt))


def _has_directory_path(prompt: str) -> bool:
    return bool(_PATH_SEP_RE.search(prompt))


_EXPLICIT_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:[A-Za-z0-9_.\-]+[\\/])*"
    r"[A-Za-z0-9_.\-]+\."
    r"(?:py|cpp|cc|cxx|c|h|hpp|hxx|hh|rs|ts|tsx|js|jsx|go|java|"
    r"kt|swift|rb|php|cs|fs|ml|mli|ex|exs|md|toml|yaml|yml|json|xml|"
    r"sh|bat|cmd|ps1|psm1|psd1|sql)\b"
)


def _resolve_explicit_paths(root: Path, prompt: str, max_results: int = 3) -> list[str]:
    """Return paths from the prompt that actually exist in the repo.

    A common failure mode of the scout pack on narrow prompts ("summarise
    pipeline_runner.cpp") is that the user already named the target file,
    but the hook still emits a 16-path list and the model wastes a turn
    reading other paths. When the prompt names files we can verify on
    disk, surface only those — short-circuits the discovery shortlist.
    """
    matches: list[str] = []
    seen: set[str] = set()
    for token in _EXPLICIT_PATH_RE.findall(prompt):
        token = token.replace("\\", "/")
        # If the prompt already includes a directory-style path, prefer it.
        candidate = root / token
        if candidate.is_file() and token not in seen:
            matches.append(token)
            seen.add(token)
            continue
        # Otherwise search for a basename match — bounded scan, prune the
        # same heavy/generated dirs the regular walk skips.
        bare = token.split("/")[-1]
        if not bare or bare in seen:
            continue
        for current_root, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [
                d
                for d in dirs
                if d not in _GENERATED_DIR_NAMES and not d.startswith("cmake-build")
            ]
            if bare in files:
                rel_root = current_root[len(str(root)):].lstrip(os.sep).replace(os.sep, "/")
                rel = f"{rel_root}/{bare}" if rel_root else bare
                if rel not in seen:
                    matches.append(rel)
                    seen.add(rel)
                if len(matches) >= max_results:
                    return matches
                break
        if len(matches) >= max_results:
            break
    return matches


def _should_render(prompt: str) -> bool:
    if not prompt or not prompt.strip():
        return False
    if len(_prompt_terms(prompt)) < 2:
        return False
    if _is_taskish(prompt) or _is_explicit_repo_routing(prompt):
        return True
    # Conservative widening: only widen for prompts that explicitly name a
    # file extension or a directory-style path. A bare snake_case identifier
    # alone is too narrow — the canary on Serial_to_Google_Doc_topdown showed
    # it tripled tool_uses and +29% cost vs no hook because the 16-path list
    # invited unnecessary reads for a one-symbol question.
    return _has_path_extension(prompt) or _has_directory_path(prompt)


def _has_existing_pack(prompt: str) -> bool:
    lower = prompt.lower()
    return "<context_pack" in lower or "scout_evidence:" in lower


def _is_low_value_path_static(rel: str) -> bool:
    """Prompt-independent low-value filters. Runs at walk time so the
    cached inventory stays prompt-agnostic and reusable across turns."""
    lower = rel.lower()
    if lower.startswith("docs/_generated") or "/_generated_" in lower:
        return True
    if "/pytest-tempfiles/" in lower or "/.codex-test-temp/" in lower:
        return True
    if "/current_scout_cache/" in lower or "/op-compare-" in lower:
        return True
    return False


def _is_low_value_path_for_prompt(rel: str, prompt_lower: str) -> bool:
    """Prompt-dependent filter — only the `reports/` rule. Applied at
    use-time so the cached inventory does not need re-keying per prompt."""
    lower = rel.lower()
    if lower.startswith("reports/") or lower == "reports":
        return rel.lower() not in prompt_lower
    return False


def _walk_inventory_uncached(root: Path, deadline: float) -> list[str]:
    walked = 0
    root_len = len(str(root))
    out: list[str] = []
    for current_root, dirs, files in os.walk(root, followlinks=False):
        if time.monotonic() > deadline:
            break
        # Prune in place so os.walk skips generated subtrees.
        dirs[:] = [
            d
            for d in dirs
            if d not in _GENERATED_DIR_NAMES and not d.startswith("cmake-build")
        ]
        # Compute relative root manually for speed (avoid Path.relative_to).
        rel_root = current_root[root_len:].lstrip(os.sep).replace(os.sep, "/")
        for name in files:
            if walked >= MAX_FILES_WALKED:
                return out
            walked += 1
            dot = name.rfind(".")
            if dot < 0:
                continue
            suffix = name[dot:].lower()
            if suffix not in _CANDIDATE_SUFFIXES:
                continue
            rel = f"{rel_root}/{name}" if rel_root else name
            if _is_low_value_path_static(rel):
                continue
            out.append(rel)
    return out


def _inventory_cache_path(root: Path) -> Path:
    digest = hashlib.sha1(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
    return Path.home() / ".claude" / "cache" / "graphify_scout" / f"{digest}.json"


def _inventory_signature(root: Path) -> str:
    """Cheap fingerprint for invalidation — top-level dir mtimes plus a
    handful of canonical project-root files. If a new top-level dir
    appears or a key file is touched, the cache is rejected; the TTL
    covers deeper edits."""
    parts: list[str] = []
    try:
        for entry in sorted(root.iterdir()):
            if entry.name in _GENERATED_DIR_NAMES:
                continue
            if entry.name.startswith("cmake-build"):
                continue
            try:
                stat = entry.stat()
            except OSError:
                continue
            parts.append(f"{entry.name}:{int(stat.st_mtime)}:{int(stat.st_size)}")
    except OSError:
        return ""
    return "|".join(parts)


def _inventory_cache_load(root: Path, signature: str) -> list[str] | None:
    if os.environ.get("WIZARD_GRAPHIFY_SCOUT_DISABLE_CACHE") == "1":
        return None
    path = _inventory_cache_path(root)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("root") != str(root.resolve()):
        return None
    if payload.get("signature") != signature:
        return None
    written = payload.get("written_at")
    if not isinstance(written, (int, float)):
        return None
    if time.time() - written > INVENTORY_CACHE_TTL_SECONDS:
        return None
    inv = payload.get("inventory")
    if not isinstance(inv, list):
        return None
    return [p for p in inv if isinstance(p, str)]


def _inventory_cache_store(root: Path, signature: str, inventory: list[str]) -> None:
    if os.environ.get("WIZARD_GRAPHIFY_SCOUT_DISABLE_CACHE") == "1":
        return
    path = _inventory_cache_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    payload = {
        "root": str(root.resolve()),
        "signature": signature,
        "written_at": time.time(),
        "inventory": inventory,
    }
    try:
        path.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        pass


def _project_inventory(root: Path, deadline: float) -> list[str]:
    """Return the prompt-agnostic candidate-file inventory, using the
    on-disk cache when available."""
    signature = _inventory_signature(root)
    cached = _inventory_cache_load(root, signature)
    if cached is not None:
        return cached
    inventory = _walk_inventory_uncached(root, deadline)
    if inventory:
        _inventory_cache_store(root, signature, inventory)
    return inventory


def _path_prompt_score(path: str, terms: set[str]) -> int:
    if not terms:
        return 0
    lower = path.lower()
    hits = sum(1 for term in terms if term in lower)
    return min(hits, 24) * 25


def _operational_boost(
    prompt_lower: str,
    path: str,
    boosts: tuple[tuple[tuple[str, ...], tuple[str, ...], int], ...],
) -> int:
    path_lower = path.lower()
    boost = 0
    for prompt_needles, path_needles, value in boosts:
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


def _select_paths(
    root: Path,
    prompt: str,
    budget: int,
    deadline: float,
    boosts: tuple[tuple[tuple[str, ...], tuple[str, ...], int], ...],
) -> list[str]:
    terms = _prompt_terms(prompt)
    if not terms:
        return []
    prompt_lower = prompt.lower()
    # Cached, prompt-agnostic inventory. Apply prompt-dependent filter (the
    # `reports/` rule) at use time so the cache is reusable across turns.
    inventory = _project_inventory(root, deadline)
    if not inventory:
        return []
    scored: list[tuple[int, str]] = []
    for rel in inventory:
        if _is_low_value_path_for_prompt(rel, prompt_lower):
            continue
        score = _path_prompt_score(rel, terms) + _operational_boost(
            prompt_lower, rel, boosts
        )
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


def _render_pack(paths: list[str], cwd: str, exact: bool = False) -> str:
    """Render the context-pack block.

    The framing is intentionally advisory rather than imperative — earlier
    canaries showed an authoritarian "FIRST_READS" line caused the model
    to read multiple listed paths even when it could already answer from
    system context. The current copy says "candidate paths" + "open only
    if existing context is insufficient" so the pack acts as a fallback,
    not a directive.
    """
    if exact:
        # Prompt explicitly named a real file in the repo. One-path output
        # with a stronger label so the model treats it as a confirmed
        # target, not a candidate list.
        lines = [
            '<context_pack variant="graphify_scout_pack" '
            'source="wizard_erasmus_graphify_hook" mode="exact">',
            f"CWD: {cwd}",
            "EXACT_MATCH (user named this in the prompt):",
        ]
        for path in paths:
            lines.append(f"- {path}")
        lines.append(
            "NOTE: User explicitly referenced this path; no scout shortlist needed."
        )
        lines.append("</context_pack>")
        return "\n".join(lines)
    lines = [
        '<context_pack variant="graphify_scout_pack" '
        'source="wizard_erasmus_graphify_hook">',
        f"CWD: {cwd}",
        "SCOUT_HINT (candidate paths from a static term-matching heuristic):",
    ]
    for path in paths:
        lines.append(f"- {path}")
    lines.append(
        "USAGE: open these only if existing context is insufficient — "
        "do NOT pre-emptively read multiple listed paths."
    )
    lines.append(
        "FRESHNESS: derived from current repo scan; "
        "read exact files before editing."
    )
    lines.append("</context_pack>")
    return "\n".join(lines)


def _resolve_path_budget() -> int:
    raw = os.environ.get("WIZARD_GRAPHIFY_SCOUT_BUDGET")
    if not raw:
        return DEFAULT_PATH_BUDGET
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_PATH_BUDGET
    if value < MIN_PATH_BUDGET:
        return MIN_PATH_BUDGET
    if value > MAX_PATH_BUDGET:
        return MAX_PATH_BUDGET
    return value


def _load_extra_boosts(
    cwd: Path,
) -> tuple[tuple[tuple[str, ...], tuple[str, ...], int], ...]:
    """Load optional repo-local or user-level operational boosts.

    Search order:
      1. ``$WIZARD_GRAPHIFY_SCOUT_BOOSTS`` (absolute path).
      2. ``<cwd>/.graphify-scout.json`` (per-repo override).
      3. ``~/.claude/graphify_scout_boosts.json`` (per-user default).
    The first file that loads cleanly wins; the rest are ignored.
    """
    candidates = []
    env_path = os.environ.get("WIZARD_GRAPHIFY_SCOUT_BOOSTS")
    if env_path:
        candidates.append(Path(env_path))
    candidates.append(cwd / ".graphify-scout.json")
    candidates.append(Path.home() / ".claude" / "graphify_scout_boosts.json")
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue
        boosts = payload.get("boosts") if isinstance(payload, dict) else None
        if not isinstance(boosts, list):
            continue
        parsed: list[tuple[tuple[str, ...], tuple[str, ...], int]] = []
        for entry in boosts:
            if not isinstance(entry, dict):
                continue
            prompt_needles = tuple(
                str(x).lower() for x in entry.get("prompt", []) if isinstance(x, str)
            )
            path_needles = tuple(
                str(x).lower() for x in entry.get("path", []) if isinstance(x, str)
            )
            try:
                score = int(entry.get("score", 0))
            except (TypeError, ValueError):
                continue
            if prompt_needles and path_needles and score > 0:
                parsed.append((prompt_needles, path_needles, score))
        if parsed:
            return tuple(parsed)
    return ()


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
    # Exact-path short-circuit: when the prompt names a real file in the
    # repo, just hand that file back. Skips the discovery shortlist and
    # avoids the model treating a 16-path list as an invitation to read.
    explicit = _resolve_explicit_paths(root, prompt)
    if explicit:
        sys.stdout.write(_render_pack(explicit, cwd, exact=True))
        sys.stdout.write("\n")
        return 0
    boosts = _DEFAULT_OPERATIONAL_BOOSTS + _load_extra_boosts(root)
    budget = _resolve_path_budget()
    paths = _select_paths(root, prompt, budget, deadline, boosts)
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
