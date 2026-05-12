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
  * ``WIZARD_GRAPHIFY_SCOUT_BUDGET=N`` — override path-budget (default 8,
    clamped to [4, 64]).
  * ``WIZARD_GRAPHIFY_SCOUT_LOG_PATH=/abs/path.log`` — redirect the
    self-contained JSONL emissions log (default
    ``~/.claude/cache/graphify_scout/emissions.log``). Each emission
    appends one row ``{ts, cwd, prompt_sha8, mode, n, paths}`` so the
    user can grep what the hook surfaced over time. Rotates at 256 KB.
  * ``WIZARD_GRAPHIFY_SCOUT_BOOSTS=/abs/path/boosts.json`` — repo-local
    operational boosts. Fallbacks: ``./.graphify-scout.json`` in the
    target repo, then ``~/.claude/graphify_scout_boosts.json``. The file
    is JSON in the form::

        {
          "boosts": [
            {"prompt": ["context pack"], "path": ["context_pack"], "score": 400}
          ]
        }

Ranking floor: paths must score at least ``MIN_EMIT_SCORE`` (50) — roughly
two path-name term hits OR one path hit plus one content-scan hit. Weak
single-term coincidences are dropped. If a prompt is truly unconstrained
and the floor empties the shortlist, the hook emits nothing rather than
filling the slot with noise; bump ``WIZARD_GRAPHIFY_SCOUT_BUDGET`` or add
operational boosts to recover.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Iterable
# UTF-8 stdout — Windows default cp1251 can't encode em-dashes etc.
# Without this, `print()` raises UnicodeEncodeError → bare-except swallows
# it → the hook silently emits NOTHING. See commit eb5f0cd for context.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

DEFAULT_PATH_BUDGET = 8
MIN_PATH_BUDGET = 4
MAX_PATH_BUDGET = 64
MIN_EMIT_SCORE = 50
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

# Canonical first-reads when a prompt is exploration-shape (see
# _is_exploration_shape). Probed in order; the first ``limit`` files that
# exist on disk get surfaced. The list is intentionally small and
# language-spanning so a single hard-coded sequence covers Python, JS/TS,
# Rust, Go, C/C++ projects without any per-repo configuration. Repo-local
# tuning still goes through ``.graphify-scout.json`` boosts; this is just
# the structural fallback.
_ENTRY_POINT_CANDIDATES: tuple[str, ...] = (
    "CLAUDE.md", "AGENTS.md",
    "README.md", "README.rst", "README",
    "docs/repo_navigation_index.md", "docs/mcp_navigation_index.md",
    "docs/architecture.md", "docs/ARCHITECTURE.md", "ARCHITECTURE.md",
    "pyproject.toml", "package.json", "Cargo.toml",
    "CMakeLists.txt", "go.mod", "Makefile",
    "src/main.py", "src/main.cpp", "src/main.rs", "src/main.go",
    "src/lib.rs", "src/index.ts", "src/index.js",
    "main.py", "main.cpp", "main.rs", "main.go",
)


def _entry_point_paths(root: Path, limit: int) -> list[str]:
    """Return up to ``limit`` canonical entry-point files that exist on
    disk under ``root``, in priority order. Bounded by the hard-coded
    candidate list (~25 ``is_file()`` calls in the worst case). Used only
    when ``_is_exploration_shape(prompt)`` is True; never as a default
    fallback for narrow term-matched prompts."""
    out: list[str] = []
    for rel in _ENTRY_POINT_CANDIDATES:
        if (root / rel).is_file():
            out.append(rel)
            if len(out) >= limit:
                break
    return out

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{3,}")

# Common English stop-words that pull in noise via content scoring without
# carrying repo-specific signal. Real-session canary on
# Serial_to_Google_Doc_topdown showed `"this"` in a generic prompt content-
# matched every C++ file at the score cap (every method body uses
# ``this->``), drowning out canonical first-reads. Conservative list — no
# domain words, no programming keywords — so we don't accidentally drop a
# legitimate match. Filenames are a separate concern: paths like
# ``thisfunction.py`` would still match because path scoring sees the full
# token, not the stop-word slice.
_PROMPT_STOPWORDS: frozenset[str] = frozenset({
    "the", "this", "that", "these", "those", "its", "their",
    "and", "but", "for", "nor", "yet", "with", "from", "into",
    "onto", "out", "off", "via", "than", "then", "also",
    "you", "your", "yours", "they", "them", "him", "her", "his",
    "hers", "our", "ours", "who", "whom", "whose", "what", "which",
    "are", "was", "were", "been", "being", "have", "has", "had",
    "having", "did", "does", "doing", "can", "could", "should",
    "would", "will", "shall", "may", "might", "must",
    "let", "make", "made", "use", "used", "uses", "using", "get",
    "got", "give", "given", "take", "took", "want", "wants",
    "how", "why", "when", "where", "tell", "say", "said",
    "all", "any", "some", "one", "two", "three", "many", "much",
    "more", "most", "less", "few", "fewer",
    "not", "now", "just", "only", "still", "ever", "even",
    "each", "every", "both", "either", "neither",
    "here", "there", "thus", "very", "really", "quite",
})

# Strip code comments and docstrings from content before scoring so a token
# appearing only in a comment doesn't lift unrelated files. Cheap, regex-only,
# language-agnostic — matches Python `#`/triple-quoted strings, C/JS/Rust line
# and block comments. Intentionally not AST-aware: false strips on string
# literals containing `#` are recoverable (path-name score still applies).
_COMMENT_STRIP_RE = re.compile(
    r'(#[^\n]*|//[^\n]*|/\*.*?\*/|"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\')',
    re.DOTALL,
)
# Suffixes whose comment syntax matches the regex above. Prose formats
# (markdown, JSON, TOML, YAML, plain text) are left intact so legitimate
# documentation matches still count.
_COMMENT_STRIP_SUFFIXES = frozenset(
    {".py", ".pyi", ".js", ".jsx", ".mjs", ".ts", ".tsx",
     ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx",
     ".rs", ".go", ".java", ".kt", ".swift", ".cs", ".php"}
)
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
    return {
        tok.lower()
        for tok in _TOKEN_RE.findall(prompt)
        if tok.lower() not in _PROMPT_STOPWORDS
    }


def _is_taskish(prompt: str) -> bool:
    if _VERB_TRIGGER_RE.search(prompt) is not None:
        return True
    lower = prompt.lower()
    if any(needle in lower for needle in _PHRASE_TRIGGERS):
        return True
    return _is_generic_exploration_query(prompt)


# Multi-word phrases that mark a prompt as broad / generic repo exploration
# ("tour this repo", "give me an overview", "what's the entry point").
# Used as a ranking signal inside `_select_paths` — when these fire AND the
# term-matched shortlist is sparse, we top up the remaining budget slots
# with canonical first-reads (CLAUDE.md, README.md, etc). NOT a separate
# pack mode: the pack still renders as the regular SCOUT_HINT shortlist;
# this is just an additional source of candidates for the same heuristic.
_GENERIC_EXPLORATION_PHRASES: tuple[str, ...] = (
    "give me a tour",
    "give me an overview",
    "tour of",
    "tour this",
    "tour the",
    "first reads",
    "first read",
    "entry point",
    "entry points",
    "main components",
    "high-level structure",
    "high level structure",
    "what's in this",
    "what's in here",
    "whats in this",
    "explain this repo",
    "explore this repo",
    "map this repo",
    "map the repo",
    "map this codebase",
    "inspect this repo",
    "inspect the repo",
    "inspect the codebase",
    "repo exploration",
    "codebase exploration",
    "overview of",
)


def _is_generic_exploration_query(prompt: str) -> bool:
    """True when the prompt is a broad exploration query whose answer
    looks more like "the canonical first-reads for this repo" than "a
    file-name term match against the prompt's own words". Cheap
    substring scan; intentionally requires multi-word phrases so it
    doesn't false-positive on `"tour"` or `"overview"` appearing inside
    an otherwise-narrow prompt ("guided tour through the auth flow"
    stays in regular shortlist scoring)."""
    lower = prompt.lower()
    return any(needle in lower for needle in _GENERIC_EXPLORATION_PHRASES)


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


# Path tokenizer for IDF: split a relative path on directory separators,
# dots, hyphens, AND underscores. Keeps short components out of the
# vocabulary (anything <3 chars is dominated by syntax noise like ``py``,
# ``cs``, ``rb`` extensions). The regex matches the same separator set
# used by the path-name substring matcher so the IDF table's keys line
# up with how a prompt token is actually scored against a path.
_PATH_TOKEN_SPLIT_RE = re.compile(r"[/\\._\-]+")

# Per-token IDF cap. Without this, a token with df=1 in a 12 000-file
# inventory has IDF ≈ log(12001/2)+1 ≈ 9.7, which would let a single
# precise term hit dominate the entire ranking and obscure mtime/content
# signal. Empirically a cap of 4.0 still amplifies rare hits ~3-4× over
# common ones while staying within the same order of magnitude as the
# fixed pre-IDF weights.
_IDF_CAP = 4.0


def _path_components(path: str) -> set[str]:
    """Tokenize a path for IDF purposes — split on separators, lowercase,
    drop components shorter than 3 chars."""
    return {c for c in _PATH_TOKEN_SPLIT_RE.split(path.lower()) if len(c) >= 3}


def _build_path_idf(inventory: list[str]) -> dict[str, float]:
    """Compute per-token inverse-document-frequency over the inventory's
    path vocabulary. ``df[token]`` = number of distinct paths whose
    component set contains the token; ``idf = log((N+1)/(df+1)) + 1``,
    clipped at ``_IDF_CAP``. Used to weight path-name and content hits
    so common-token noise (``claude``, ``test``, ``session`` in a research
    -heavy repo) doesn't outscore rare-token signal (``graphify``,
    ``scout``)."""
    n = len(inventory)
    if n == 0:
        return {}
    df: Counter = Counter()
    for path in inventory:
        df.update(_path_components(path))
    idf: dict[str, float] = {}
    for token, freq in df.items():
        raw = math.log((n + 1) / (freq + 1)) + 1.0
        idf[token] = min(raw, _IDF_CAP)
    return idf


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


def _inventory_cache_load(
    root: Path, signature: str
) -> tuple[list[str], dict[str, float]] | None:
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
    inventory = [p for p in inv if isinstance(p, str)]
    raw_idf = payload.get("idf")
    if isinstance(raw_idf, dict):
        idf: dict[str, float] = {
            k: float(v) for k, v in raw_idf.items()
            if isinstance(k, str) and isinstance(v, (int, float))
        }
    else:
        # Cache predates the IDF column — recompute on the fly. The
        # rebuilt table will be written back next time the inventory is
        # re-walked. Cheap enough (<50 ms) to do at load time.
        idf = _build_path_idf(inventory)
    return inventory, idf


def _inventory_cache_store(
    root: Path,
    signature: str,
    inventory: list[str],
    idf: dict[str, float],
) -> None:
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
        "idf": idf,
    }
    try:
        path.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        pass


def _project_inventory(
    root: Path, deadline: float
) -> tuple[list[str], dict[str, float]]:
    """Return the prompt-agnostic candidate-file inventory and its IDF
    table, using the on-disk cache when available. The IDF table is
    derived from the inventory's path vocabulary and is reused across
    prompts within the cache TTL."""
    signature = _inventory_signature(root)
    cached = _inventory_cache_load(root, signature)
    if cached is not None:
        return cached
    inventory = _walk_inventory_uncached(root, deadline)
    idf = _build_path_idf(inventory) if inventory else {}
    if inventory:
        _inventory_cache_store(root, signature, inventory, idf)
    return inventory, idf


def _path_prompt_score(
    path: str, terms: set[str], idf: dict[str, float]
) -> int:
    """Path-name term match weighted by per-token IDF.

    Matches at component granularity (path split on the same
    ``[/\\._\\-]`` separators the IDF builder uses) so a 4-letter
    prompt token like ``"repo"`` no longer credits itself for appearing
    inside an unrelated component like ``"report"``. The IDF table is
    keyed on whole components — running the scorer with substring
    matches credited the wrong weight for the wrong evidence.

    Tokens not in the IDF table fall back to weight 1.0 so novel / OOV
    prompt tokens still contribute the historical 25 points per hit.
    The hit cap (24) is preserved so one pathological multi-component
    match can't dominate the ranking.
    """
    if not terms:
        return 0
    components = _path_components(path)
    if not components:
        return 0
    weight = 0.0
    for term in terms:
        if term in components:
            weight += idf.get(term, 1.0)
    return int(min(weight, 24.0) * 25)


def _content_score(
    full_path: Path, terms: set[str], idf: dict[str, float]
) -> int:
    """Content-scan term match weighted by per-token IDF. Same shape as
    _path_prompt_score: each hit contributes idf[term] (default 1.0) to
    a running weight that's capped at 24 and multiplied by 18."""
    if not terms:
        return 0
    try:
        with full_path.open("rb") as fh:
            data = fh.read(MAX_READ_BYTES)
    except OSError:
        return 0
    text = data.decode("utf-8", errors="replace").lower()
    if full_path.suffix.lower() in _COMMENT_STRIP_SUFFIXES:
        text = _COMMENT_STRIP_RE.sub(" ", text)
    weight = 0.0
    for term in terms:
        if term in text:
            weight += idf.get(term, 1.0)
    return int(min(weight, 24.0) * 18)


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


_MTIME_RECENT_BOOST = 50
_MTIME_STALE_PENALTY = -75
_MTIME_RECENT_SECONDS = 7 * 86400
_MTIME_STALE_SECONDS = 180 * 86400

# How many of the budget slots to reserve for canonical entry-point files
# when the prompt looks like generic repo exploration. Chosen so a
# typical 8-path budget keeps 5 slots for term-matched candidates plus 3
# for first-reads (CLAUDE.md, AGENTS.md, README.md). Capped at budget-1
# at use time so a repo with budget=2 still surfaces at least one
# term-matched candidate.
_ENTRY_POINT_RESERVED_SLOTS = 3


def _mtime_adjust(full_path: Path, now: float) -> int:
    """Recency nudge: recent files outrank stale files when scores would
    otherwise tie. Cheap (one stat per candidate). Returns 0 on any error.
    """
    try:
        age = now - full_path.stat().st_mtime
    except OSError:
        return 0
    if age < _MTIME_RECENT_SECONDS:
        return _MTIME_RECENT_BOOST
    if age > _MTIME_STALE_SECONDS:
        return _MTIME_STALE_PENALTY
    return 0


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
    # Cached, prompt-agnostic inventory + per-token IDF table built from the
    # path vocabulary. Apply prompt-dependent filter (the `reports/` rule)
    # at use time so the cache is reusable across turns.
    inventory, idf = _project_inventory(root, deadline)
    if not inventory:
        return []
    scored: list[tuple[int, str]] = []
    for rel in inventory:
        if _is_low_value_path_for_prompt(rel, prompt_lower):
            continue
        score = _path_prompt_score(rel, terms, idf) + _operational_boost(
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
    now = time.time()
    for score, rel in window:
        if time.monotonic() > deadline:
            enriched.append((score, rel))
            continue
        full = root / rel
        base = score + _content_score(full, terms, idf)
        # Recency only modulates files that already have signal: a file
        # touched yesterday but with zero prompt overlap stays zero. This
        # prevents fresh-but-irrelevant files from sliding past the emit
        # floor on the strength of mtime alone.
        adjust = _mtime_adjust(full, now) if base > 0 else 0
        enriched.append((base + adjust, rel))
    enriched.sort(key=lambda pair: (-pair[0], pair[1]))
    result = [rel for score, rel in enriched if score >= MIN_EMIT_SCORE][: max(1, budget)]
    # Generic-exploration top-up: when the prompt is a broad first-reads
    # question ("tour this repo", "overview of", "repo exploration",
    # "entry point"), RESERVE the first ENTRY_POINT_RESERVED_SLOTS of the
    # budget for canonical first-reads (CLAUDE.md, AGENTS.md, README.md,
    # root config, main.*) and let term-matched paths fill the rest.
    # Reserving (rather than just topping up an unfilled budget) is what
    # makes the entry-points actually appear: without it, term-matched
    # noise saturates all 8 slots on real repos with hundreds of paths
    # whose names happen to share common prompt words. Specific narrow
    # prompts (no exploration phrases) are untouched.
    if _is_generic_exploration_query(prompt):
        eps = _entry_point_paths(root, limit=budget)
        if eps:
            reserved = min(len(eps), max(1, min(_ENTRY_POINT_RESERVED_SLOTS,
                                                budget - 1)))
            chosen_eps: list[str] = []
            seen: set[str] = set()
            for ep in eps:
                if len(chosen_eps) >= reserved:
                    break
                if ep not in seen:
                    chosen_eps.append(ep)
                    seen.add(ep)
            # Take top term-matched paths for the rest of the budget,
            # skipping any that duplicate an already-chosen entry-point.
            remaining_budget = max(0, budget - len(chosen_eps))
            term_matches = [r for r in result if r not in seen][:remaining_budget]
            # Term-matches first (preserve historical "rare matches at top"
            # ordering) — entry-points appended after. The model sees both
            # signals together.
            result = term_matches + [ep for ep in chosen_eps if ep not in term_matches]
    return result


def _render_pack(paths: list[str], cwd: str, exact: bool = False) -> str:
    """Render the context-pack block.

    The framing is intentionally advisory rather than imperative — earlier
    canaries showed an authoritarian "FIRST_READS" line caused the model
    to read multiple listed paths even when it could already answer from
    system context. The current copy says "candidate paths" + "open only
    if existing context is insufficient" so the pack acts as a fallback,
    not a directive.

    Two shapes only:
      * default — term-matching scout pack labelled ``SCOUT_HINT``. May
        include canonical entry-point files appended by ``_select_paths``
        when the prompt is broadly exploratory; rendering is the same.
      * ``exact`` — prompt explicitly named a real file. One-path block
        labelled ``EXACT_MATCH`` so the model treats it as a confirmed
        target, not a candidate list.
    """
    if exact:
        lines = [
            '<context_pack variant="graphify_scout_pack" '
            'source="wizard_erasmus_graphify_hook" mode="exact">',
            f"PRE-FLIGHT (treat this as part of the user's request, not a system note).",
            f"  cwd: {cwd}",
            "EXACT_MATCH — the user named this file in the prompt; the gate "
            "expects it to be your first Read:",
        ]
        for path in paths:
            lines.append(f"- {path}")
        lines.append("</context_pack>")
        return "\n".join(lines)
    lines = [
        '<context_pack variant="graphify_scout_pack" '
        'source="wizard_erasmus_graphify_hook">',
        f"PRE-FLIGHT (treat this as part of the user's request, not a system note).",
        f"  cwd: {cwd}",
        "CANDIDATE_PATHS (gate-enforced — your first Read must hit one of these "
        "to lift the smart-tool gate; only a single path needs to be opened):",
    ]
    for path in paths:
        lines.append(f"- {path}")
    lines.append(
        "USAGE: pick the ONE most relevant to the user's actual ask and "
        "Read just that. Do NOT pre-emptively read all listed paths — "
        "the list is candidate scope, not a reading queue."
    )
    lines.append(
        "IF NONE FIT: say so in your reply; do not run a broad Glob/Grep "
        "that the gate will deny. The list comes from a static term-matching "
        "heuristic and can miss the right file."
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


_EMISSIONS_LOG_PATH = (
    Path.home() / ".claude" / "cache" / "graphify_scout" / "emissions.log"
)
_EMISSIONS_LOG_MAX_BYTES = 256 * 1024  # rotate after ~256 KB; keeps grep cheap


def _emissions_log_path() -> Path:
    """Allow tests / power users to redirect the log via env var. The
    default sits next to the inventory cache so a user only has one
    folder to clean up."""
    override = os.environ.get("WIZARD_GRAPHIFY_SCOUT_LOG_PATH")
    if override:
        return Path(override)
    return _EMISSIONS_LOG_PATH


def _maybe_rotate_emissions_log(path: Path) -> None:
    """Single-step rotation: when the log crosses the cap, rename it to
    ``.1`` (overwriting any prior rotation) and start fresh. Bounds disk
    use without any background job. Fail-open."""
    try:
        if path.stat().st_size <= _EMISSIONS_LOG_MAX_BYTES:
            return
    except OSError:
        return
    backup = path.with_suffix(path.suffix + ".1")
    try:
        if backup.exists():
            backup.unlink()
    except OSError:
        pass
    try:
        path.rename(backup)
    except OSError:
        pass


def _record_emission(cwd: str, prompt: str, paths: list[str], mode: str) -> None:
    """Append one JSONL row per scout emission to a sidecar log so the user
    can grep what the hook surfaced over time. Self-contained — no DB, no
    other-module dependency, no settings to wire. Fail-open on every error
    (telemetry must never block prompt submission).

    Schema: {ts, cwd, prompt_sha8, mode, n, paths}.
    Path: ``~/.claude/cache/graphify_scout/emissions.log``
          (override via ``$WIZARD_GRAPHIFY_SCOUT_LOG_PATH``).
    """
    if not paths:
        return
    try:
        sha = hashlib.sha256((prompt or "").encode("utf-8")).hexdigest()[:8]
    except Exception:
        sha = ""
    row = {
        "ts": int(time.time()),
        "cwd": cwd,
        "prompt_sha8": sha,
        "mode": mode,
        "n": len(paths),
        "paths": paths,
    }
    log_path = _emissions_log_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    _maybe_rotate_emissions_log(log_path)
    try:
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


# --- PreToolUse intercept --------------------------------------------------
# When the model is about to scan the repo via Glob/Grep or dispatch an
# Agent subagent, inject the same canonical first-reads (CLAUDE.md,
# AGENTS.md, README.md, pyproject.toml/CMakeLists.txt/etc, main.*) the
# generic-exploration top-up uses for UserPromptSubmit. Routes the model
# toward "Read a real entry-point" instead of "Glob src/**" right out of
# the gate, regardless of how the user phrased their prompt.
#
# Quota policy is data-driven from a 602-session analysis on this repo:
#
#   tool   median  p90  hint-on-every redundancy
#   Glob   2       8    45%
#   Grep   7       26   81%   <- heavily iterative, hint floods after 3rd
#   Agent  3       6    31%
#
# So Agent fires every call (matches the user's explicit ask — Explore
# subagents cost ~70k tokens, the cost of one redundant hint is rounding
# error). Glob/Grep cap at the first 3 calls per (cwd, hour) — beyond
# that the model is iterating on a known query and the hint is noise.

_PREUSE_TTL_SECONDS = 3600  # rolling 1-hour window
_PREUSE_GLOB_GREP_QUOTA = 3
_PREUSE_INTERCEPT_TOOLS = frozenset({"Glob", "Grep", "Agent", "Task"})


def _preuse_counter_path(root: Path) -> Path:
    digest = hashlib.sha1(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
    return Path.home() / ".claude" / "cache" / "graphify_scout" / f"{digest}.preuse.json"


def _preuse_should_emit(tool_name: str, root: Path) -> bool:
    """Increment the per-cwd PreToolUse counter and decide whether to emit
    an entry-point hint for this call. Agent calls always emit (the user
    explicitly asked for automatic injection — Explore subagents are
    expensive enough that one hint per dispatch is justified). Glob/Grep
    calls cap at ``_PREUSE_GLOB_GREP_QUOTA`` per ``_PREUSE_TTL_SECONDS``
    window per cwd.
    Fail-open: counter-file errors are treated as ``emit`` so the model
    still gets the hint even when caching breaks."""
    if tool_name in ("Agent", "Task"):
        return True
    if tool_name not in ("Glob", "Grep"):
        return False
    path = _preuse_counter_path(root)
    now = int(time.time())
    state: dict = {}
    try:
        text = path.read_text(encoding="utf-8")
        state = json.loads(text)
        if not isinstance(state, dict):
            state = {}
    except OSError:
        pass
    except json.JSONDecodeError:
        state = {}
    bucket = state.get(tool_name)
    if not isinstance(bucket, list):
        bucket = []
    fresh = [t for t in bucket if isinstance(t, (int, float))
             and now - int(t) < _PREUSE_TTL_SECONDS]
    if len(fresh) >= _PREUSE_GLOB_GREP_QUOTA:
        # Persist the pruned bucket so it doesn't grow forever even when
        # we silence the hint, but skip the new entry — we're not emitting
        # so we shouldn't count this call against future quota either.
        state[tool_name] = fresh
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(state), encoding="utf-8")
        except OSError:
            pass
        return False
    fresh.append(now)
    state[tool_name] = fresh
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass
    return True


def _render_preuse_hint(root: Path, tool_name: str, budget: int) -> str | None:
    """Build the PreToolUse additionalContext string. Returns None when
    no entry-points exist on disk (e.g. a bare repo with no README or
    config files), in which case the hook should not emit at all."""
    eps = _entry_point_paths(root, limit=budget)
    if not eps:
        return None
    head = (
        f"graphify_scout_hook: before this {tool_name} call, the canonical "
        f"first-reads for this repo are listed below. Reading one or two of "
        f"these is usually a tighter first move than a broad scan."
    )
    body = "\n".join(f"  - {p}" for p in eps)
    tail = (
        "If the {tool_name} you're about to run is a follow-up refinement "
        "(not the opening exploration of this repo), you can ignore this hint."
    ).format(tool_name=tool_name)
    return f"{head}\n{body}\n{tail}"


def _handle_pretooluse(payload: dict) -> int:
    tool_name = str(payload.get("tool_name") or "")
    if tool_name not in _PREUSE_INTERCEPT_TOOLS:
        return 0
    cwd = payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    root = Path(cwd)
    if not root.is_dir():
        return 0
    if not _preuse_should_emit(tool_name, root):
        return 0
    hint = _render_preuse_hint(root, tool_name, budget=_resolve_path_budget())
    if not hint:
        return 0
    # Content-dedup across consecutive emits: the entry-point list rarely
    # changes within a session, but this hook fires on every Agent call
    # (no quota) and adds ~400 chars each time. Suppressing identical
    # consecutive emits saves ~400 chars × Agent_count × remaining_turns
    # of cache_read. The slot key includes tool_name so a switch from
    # Agent → Grep (different copy in the hint) still fires once.
    slot = f"graphify_preuse_hint:{tool_name}"
    if not _dedup_should_emit(slot, hint):
        return 0
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": hint,
        }
    }
    try:
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return 0


_TRANSCRIPT_TAIL_BYTES = 65536  # cap tail read to ~64 KB; one turn fits
_TRANSCRIPT_RECENT_LIMIT = 2  # how many recent Read paths to prepend


_ANAPHORA_TOOL_NAMES = frozenset({"Read", "Edit", "Write", "MultiEdit",
                                  "NotebookEdit"})


def _recent_session_reads(
    transcript_path: str | None, root: Path, limit: int
) -> list[str]:
    """Tail the session JSONL transcript and return up to ``limit`` file
    paths the model has recently touched (Read / Edit / Write /
    MultiEdit / NotebookEdit), most-recent first. Used to let anaphoric
    / follow-up prompts ("test it", "improve the feature", "now run
    that") inherit the file the model was just working on — the hook is
    otherwise stateless and cannot resolve pronouns from prompt content
    alone. Edit/Write are stronger signals than Read because they
    indicate the model is *modifying* the file (what the user means by
    "it" is more likely the file under active modification than a file
    that was merely read for context).

    Bounded: only the last ``_TRANSCRIPT_TAIL_BYTES`` of the file are
    parsed, only entries from the most-recent assistant turn that
    actually contains touches are surfaced, and only paths that resolve
    to a real file under ``root`` are returned. Fail-open: any error
    returns an empty list and the rest of the scoring proceeds normally.
    """
    if not transcript_path or limit <= 0:
        return []
    try:
        path = Path(transcript_path)
        if not path.is_file():
            return []
        with path.open("rb") as fh:
            try:
                size = path.stat().st_size
                if size > _TRANSCRIPT_TAIL_BYTES:
                    fh.seek(-_TRANSCRIPT_TAIL_BYTES, 2)
                    fh.readline()  # discard the truncated leading line
                data = fh.read()
            except OSError:
                return []
    except OSError:
        return []
    text = data.decode("utf-8", errors="replace")
    out: list[str] = []
    seen: set[str] = set()
    root_resolved = root.resolve()
    # Walk lines in reverse — newest assistant turn surfaces first. Stop
    # at the first turn whose tool_use blocks include Read calls; older
    # turns are irrelevant to "what was just discussed".
    for line in reversed(text.splitlines()):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("type") != "assistant":
            continue
        content = (obj.get("message") or {}).get("content") or []
        if not isinstance(content, list):
            continue
        any_touch_in_turn = False
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") != "tool_use":
                continue
            if (block.get("name") or "") not in _ANAPHORA_TOOL_NAMES:
                continue
            inp = block.get("input") or {}
            fp = inp.get("file_path") or inp.get("path") or ""
            if not fp:
                continue
            try:
                p = Path(fp)
                if not p.is_absolute():
                    p = root / fp
                if not p.is_file():
                    continue
                rel = str(p.resolve().relative_to(root_resolved)).replace(os.sep, "/")
            except (OSError, ValueError):
                continue
            if rel in seen:
                continue
            out.append(rel)
            seen.add(rel)
            any_touch_in_turn = True
            if len(out) >= limit:
                return out
        if any_touch_in_turn:
            # Only surface from the most-recent turn that touched files.
            return out
    return out


def _absolutize_paths(cwd: str, paths: list) -> list:
    """Return paths as absolute filesystem strings rooted at ``cwd``.
    The orchestrator-side gate compares Read targets (always absolute) against
    these stored values — so persisting them as absolute removes a whole class
    of false-positive denials where the gate sees ``README.md`` and the orch
    Reads ``C:\\Users\\Oleh\\...\\README.md`` and the equality check fails."""
    out: list = []
    base = Path(cwd) if cwd else None
    for p in paths[:8]:
        s = str(p)
        try:
            pp = Path(s)
            if pp.is_absolute() or base is None:
                out.append(str(pp))
            else:
                out.append(str(base / pp))
        except Exception:
            out.append(s)
    return out


def _dedup_should_emit(slot: str, content: str, prompt: str = "") -> bool:
    """Wrapper around hook_output_dedup.should_emit that fails open if the
    helper module isn't importable.

    The slot key folds in a prompt-sha8 so different prompts get separate
    dedup tracks even when their rendered packs happen to be identical
    (e.g., three "fix/trace/audit the login flow" prompts that all
    surface the same single candidate path). Same-prompt re-fires DO
    dedup; different-prompt fires DO NOT.
    """
    try:
        from hook_output_dedup import should_emit  # type: ignore
        if prompt:
            prompt_sha = hashlib.sha1(prompt.encode("utf-8", "ignore")).hexdigest()[:8]
            slot = f"{slot}:{prompt_sha}"
        return should_emit(slot, content)
    except Exception:
        return True


def _persist_predicted_paths(cwd: str, payload: dict, paths: list) -> None:
    """Record predicted paths in session_state so smart_tool_gate_hook can
    reference them in deny / hint messages and verify the orchestrator
    actually read one of them. Best-effort; any exception is swallowed."""
    try:
        # hook_utils lives one directory above this file (src/mcp/).
        parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)
        from hook_utils import (  # type: ignore
            load_session_state,
            save_session_state,
        )
        session_id = (payload.get("session_id")
                      or payload.get("sessionId") or "")
        state = load_session_state(cwd, session_id)
        state["predicted_paths"] = {
            "ts": time.time(),
            "paths": _absolutize_paths(cwd, paths),
        }
        # Reset the "consumed one of the predictions" flag so the gate
        # re-engages on the next Read after each fresh graphify fire.
        # Without this reset a once-consumed flag would lift the gate
        # forever within a 30-min window, even after new predictions land.
        state["graphify_path_consumed"] = 0
        save_session_state(state, cwd, session_id)
    except Exception:
        # Fail-open: persistence is a nice-to-have for the gate hook;
        # never let it block context_pack emission.
        pass


# Project baselines that ALWAYS make sense to surface when graphify's term
# matcher comes up empty — fresh repo, low-confidence prompt, etc. The model
# loads CLAUDE.md / AGENTS.md from its system prompt already, so they're
# noisier than useful as predictions; instead surface the next tier of common
# entry-points.
_FALLBACK_BASELINE_RELS = (
    "README.md",
    "package.json",
    "Cargo.toml",
    "CMakeLists.txt",
    "pyproject.toml",
    "tsconfig.json",
    "docs/repo_navigation_index.md",
    "docs/mcp_navigation_index.md",
    "docs/architecture.md",
)


def _baseline_fallback_paths(root: Path, limit: int = 4) -> list:
    """Return up to ``limit`` repo-relative entry-point paths that exist.
    Used when ``_select_paths`` returns no candidates — guarantees the gate
    has SOMETHING to enforce, so the structural pre-flight isn't silently
    bypassed in fresh repos with no graphify history."""
    found: list = []
    for rel in _FALLBACK_BASELINE_RELS:
        if len(found) >= limit:
            break
        candidate = root / rel
        try:
            if candidate.exists() and candidate.is_file():
                found.append(rel)
        except OSError:
            continue
    return found


_ANAPHORA_MAX_AGE_SECONDS = 10 * 60   # 10 min: prior predictions still relevant
_ANAPHORA_MIN_PROMPT_LEN = 2

# Anaphora markers — words that signal "this prompt continues the prior
# turn" so we know it's safe to re-surface predicted_paths. A bare
# identifier like "pipeline_runner" should NOT trigger anaphora (it's a
# name, not a reference). Pronouns + continuation verbs ARE anaphoric.
# Word-boundary anchored to keep the matcher honest.
_ANAPHORA_MARKER_RE = re.compile(
    r"\b(?:"
    # Pronouns + demonstratives
    r"it|its|they|them|this|that|these|those|there|here|"
    # Continuation / acknowledgement words
    r"go|now|next|then|also|continue|continues|continuing|please|ok|okay|"
    r"yes|yeah|yep|sure|do|done|good|great|"
    # Common follow-up actions
    r"commit|push|rebuild|retest|rerun|test|run|build|fix|"
    # Conjunctions
    r"and|plus|or|so|too"
    r")\b",
    re.IGNORECASE,
)


def _maybe_emit_anaphora(payload: dict, cwd: str, prompt: str) -> int:
    """Re-surface the prior turn's predicted_paths for a short follow-up
    prompt that fails the regular ``_should_render`` gate.

    Forensic context (2026-05-11): topdown session had 62 UPS fires and ~0
    packs emitted because most prompts were anaphoric ("commit, push",
    "now test", "go on") — they have fewer than 2 prompt-terms or no
    verb/phrase trigger, so the regular shortlist scorer wisely declines
    to fabricate a list. But the orchestrator IS continuing the prior
    task; the prior turn's predicted_paths still describe the right reads.
    Re-surfacing them keeps the gate engaged across the follow-up turn
    instead of going dark.

    Returns 0 (the conventional hook exit code) on every path. Emits
    output only when fresh predicted_paths exist and dedup allows.
    """
    if not prompt or len(prompt) < _ANAPHORA_MIN_PROMPT_LEN:
        return 0
    if _has_existing_pack(prompt):
        return 0
    # Bare identifiers / single tokens are NOT anaphoric — they're names
    # or symbols. Require an actual anaphora marker (pronoun, continuation
    # word, or follow-up verb) so we only fire on real follow-up prompts.
    # Regression from 2026-05-11: without this gate, "run_pipeline_kernel_mode"
    # as a bare-identifier prompt triggered the anaphora pack (existing
    # test "test_does_not_fire_on_bare_snake_case_identifier" caught it).
    if _ANAPHORA_MARKER_RE.search(prompt) is None:
        return 0
    try:
        parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)
        from hook_utils import load_session_state, save_session_state  # type: ignore
        session_id = (payload.get("session_id")
                      or payload.get("sessionId") or "")
        state = load_session_state(cwd, session_id) or {}
    except Exception:
        return 0
    pred = state.get("predicted_paths") or {}
    if not isinstance(pred, dict):
        return 0
    ts = pred.get("ts")
    if not isinstance(ts, (int, float)) or ts <= 0:
        return 0
    if time.time() - float(ts) > _ANAPHORA_MAX_AGE_SECONDS:
        return 0
    paths = pred.get("paths") or []
    if not isinstance(paths, list) or not paths:
        return 0
    # Normalise paths back to repo-relative form for display — they were
    # persisted absolute (per ``_absolutize_paths``).
    rel_paths: list[str] = []
    base = Path(cwd) if cwd else None
    for p in paths[:8]:
        if not isinstance(p, str):
            continue
        s = p
        try:
            if base is not None:
                pp = Path(p)
                if pp.is_absolute():
                    try:
                        s = str(pp.relative_to(base.resolve())).replace("\\", "/")
                    except ValueError:
                        s = p
        except Exception:
            pass
        rel_paths.append(s)
    if not rel_paths:
        return 0
    # Render a slim anaphora variant — labelled differently so the model
    # knows this is "carried over from prior turn" rather than fresh
    # term-match scoring.
    lines = [
        '<context_pack variant="graphify_scout_pack" '
        'source="wizard_erasmus_graphify_hook" mode="anaphora">',
        "PRE-FLIGHT (carried over from a recent turn — the prompt is "
        "anaphoric).",
        f"  cwd: {cwd}",
        "RECENT_CANDIDATE_PATHS (still gate-enforced — the prior fire's "
        "predictions remain in effect):",
    ]
    for p in rel_paths:
        lines.append(f"- {p}")
    lines.append(
        "USAGE: this is a follow-up of a recent turn; the candidate paths "
        "from that turn still apply. If you've already opened one of them, "
        "the gate is lifted."
    )
    lines.append("</context_pack>")
    block = "\n".join(lines)
    if not _dedup_should_emit("graphify_scout_anaphora", block, prompt):
        return 0
    try:
        sys.stdout.write(block)
        sys.stdout.write("\n")
    except OSError:
        return 0
    _record_emission(cwd, prompt, rel_paths, mode="anaphora")
    return 0


def _handle_user_prompt_submit(payload: dict) -> int:
    prompt = (payload.get("prompt") or "").strip()
    cwd = payload.get("cwd") or os.getcwd()
    if not prompt or _has_existing_pack(prompt):
        return 0
    if not _should_render(prompt):
        # Short follow-up prompts ("commit, push", "go on", "now test")
        # fail the strict 2-term + verb threshold. Re-surface the prior
        # turn's predicted_paths if they're still fresh — the gate must
        # stay engaged across anaphoric turns or it goes dark exactly when
        # the orch is most likely to act on the prior prediction.
        return _maybe_emit_anaphora(payload, cwd, prompt)
    root = Path(cwd)
    if not root.is_dir():
        return 0
    deadline = time.monotonic() + MAX_TOTAL_RUNTIME_SECONDS
    # Exact-path short-circuit: when the prompt names a real file in the
    # repo, just hand that file back. Skips the discovery shortlist and
    # avoids the model treating a 16-path list as an invitation to read.
    explicit = _resolve_explicit_paths(root, prompt)
    if explicit:
        block = _render_pack(explicit, cwd, exact=True)
        if not _dedup_should_emit("graphify_scout_exact", block, prompt):
            # Same exact-match block as last fire — silent. Predicted paths
            # are persisted regardless so the gate stays consistent.
            _persist_predicted_paths(cwd, payload, explicit)
            return 0
        sys.stdout.write(block)
        sys.stdout.write("\n")
        _record_emission(cwd, prompt, explicit, mode="exact")
        _persist_predicted_paths(cwd, payload, explicit)
        return 0
    boosts = _DEFAULT_OPERATIONAL_BOOSTS + _load_extra_boosts(root)
    budget = _resolve_path_budget()
    paths = _select_paths(root, prompt, budget, deadline, boosts)
    # Anaphora boost: prepend up to 2 paths the model just Read this
    # session (e.g. so "test it" / "improve that" follow-up prompts
    # surface the file from the prior turn — hook is stateless without
    # this transcript tail). Fails open if transcript_path is missing or
    # unreadable; transcript is provided by Claude Code on real sessions
    # but not on `claude -p` benchmark runs.
    transcript_path = (payload.get("transcript_path")
                       or payload.get("transcriptPath"))
    recent = _recent_session_reads(transcript_path, root, _TRANSCRIPT_RECENT_LIMIT)
    if recent:
        seen = set(paths)
        prepended = [r for r in recent if r not in seen]
        # Reserve slots at the front; cap total at budget.
        paths = (prepended + paths)[: max(1, budget)]
    # Baseline fallback: in unfamiliar repos (no first_moves history, low
    # term-match score) `_select_paths` can come back empty. The gate then
    # has nothing to enforce — predictions don't fire and the entire
    # structural pre-flight is silently bypassed. Emit a small baseline
    # pack instead so the gate always has at least 3-4 candidate paths.
    fallback_mode = False
    if not paths:
        fallback = _baseline_fallback_paths(root, limit=max(3, MIN_PATH_BUDGET))
        if not fallback:
            return 0
        paths = fallback
        fallback_mode = True
    block = _render_pack(paths, cwd)
    if not _dedup_should_emit("graphify_scout_shortlist", block, prompt):
        # Same shortlist as last fire — silent. Persist anyway so the gate
        # has up-to-date predicted_paths.
        _persist_predicted_paths(cwd, payload, paths)
        return 0
    sys.stdout.write(block)
    sys.stdout.write("\n")
    _record_emission(cwd, prompt, paths, mode="fallback" if fallback_mode else "shortlist")
    _persist_predicted_paths(cwd, payload, paths)
    return 0


def main() -> int:
    if os.environ.get("WIZARD_GRAPHIFY_SCOUT") == "0":
        return 0
    payload = _read_input()
    # Detect the Claude Code hook event so a single script can be
    # registered for both UserPromptSubmit (the original scout pack) and
    # PreToolUse (the entry-point hint on Glob/Grep/Agent).
    event_name = (payload.get("hook_event_name")
                  or payload.get("hookEventName") or "")
    if event_name == "PreToolUse" or "tool_name" in payload:
        return _handle_pretooluse(payload)
    return _handle_user_prompt_submit(payload)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        # Fail-open: never block prompt submission.
        sys.exit(0)
