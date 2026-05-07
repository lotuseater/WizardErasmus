"""Predict the first moves Claude/Codex is likely to make at the start of a
session, given (project_root, first_user_message).

Used by `hooks/first_moves_hook.py` to speculatively warm `tool_cache.sqlite`
before the model issues its first Read/Grep/Glob/Agent call. It does not call
an LLM or MCP server. It reads the corpus index, optional topic shards, local
repo structure, and optional logic overlay; live logic modes may invoke
bounded SWI-Prolog/ProbLog probes.

Heuristics layered (in order of weight):
  1. Explicit path mentions in the user message ("study repos in C:\\X" ->
     preload Glob X, Read X/README.md, Read X/CLAUDE.md). Highest precision.
  2. Current repo structure and topic shards, so stale corpus data does not
     outrank files that exist now.
  3. Per-project read frequency baseline (e.g. for Wizard_Erasmus, historical
     sessions often read app_window.cpp first; preload it when relevant).
  4. Intent keyword -> tool kind (commit -> git status/log; fix -> recent error
     memories; review -> git diff). Adjusts the bundle composition.
  5. Always-on baseline: CLAUDE.md, README.md at the project root, plus a
     short git status. Cheap, almost never wrong.

Returns at most 14 file reads + 3 search hints + 3 bash commands. The bundle
is intentionally small enough to inspect before acting.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from math import log
from pathlib import Path
from typing import Iterable

DEFAULT_INDEX_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "first_moves_index.json"
)
DEFAULT_COOCCURRENCE_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "first_moves_cooccurrence.json"
)
DEFAULT_SHARD_ROOT = (
    Path(__file__).resolve().parent.parent.parent / "data" / "first_moves"
)
DEFAULT_LOGIC_OVERLAY_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "first_moves_logic_overlay.json"
)
DEFAULT_EMBEDDING_MATRIX = (
    Path(__file__).resolve().parent.parent.parent / "data" / "first_moves_embeddings.npy"
)
DEFAULT_EMBEDDING_META = (
    Path(__file__).resolve().parent.parent.parent / "data" / "first_moves_embedding_meta.json"
)

# Per-repo override: a project may ship its own .first_moves.json at its root
# to declare files the predictor should always preload, plus per-intent extras.
# Schema:
#   {
#     "version": 1,
#     "always_read": ["src/main.py", "README.md"],
#     "intent_overrides": {
#       "fix":   {"always_read": ["docs/known_issues.md"]},
#       "review":{"always_read": [".github/CODEOWNERS"]}
#     },
#     "exclude_paths": ["build/**", ".cache/**"]
#   }
# Paths can be absolute or relative to the project root.
LOCAL_OVERRIDE_FILENAMES = (".first_moves.json", ".first_moves.local.json")

MAX_FILE_READS = 14
MAX_SEARCH_HINTS = 3
MAX_BASH_HINTS = 3
MAX_BYTES_PER_FILE = 64_000   # cap pre-read size (about 1k lines of 64 chars)

# Source-file extensions the lexical / subsystem layers consider when looking
# for implementation files. Ordered so that header files / public APIs are
# surfaced before implementations.
SOURCE_EXTENSIONS = (
    ".h", ".hpp", ".hh", ".pyi",
    ".rs", ".go", ".ts", ".tsx", ".py",
    ".js", ".jsx", ".mjs",
    ".java", ".kt", ".cs",
    ".cpp", ".cc", ".cxx", ".c",
)

# Common English stopwords to drop before taking distinctive prompt tokens for
# lexical matching. Conservative list; undershooting is fine because we cap
# the number of tokens used downstream.
_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "in", "on", "at", "to", "for", "from",
    "by", "with", "is", "are", "was", "were", "be", "been", "being", "have",
    "has", "had", "do", "does", "did", "will", "would", "should", "could",
    "may", "might", "must", "can", "this", "that", "these", "those", "i", "you",
    "we", "they", "he", "she", "it", "what", "how", "why", "when", "where",
    "which", "who", "whom", "find", "study", "look", "explore", "show", "see",
    "make", "use", "using", "used", "their", "ideas", "applicable", "work",
    "works", "any", "some", "all", "more", "less", "if", "but", "not", "no",
    "yes", "also", "than", "then", "so", "very", "much", "many", "few",
    "identify", "before", "making", "change", "changes",
}

_SUBSYSTEM_DOC_FILENAMES = ("README.md", "AGENTS.md", "CLAUDE.md", "SECURITY.md")
_SUBSYSTEM_FOCUS_TOKENS = {
    "plugin", "plugins", "hook", "hooks", "command", "commands", "skill", "skills",
}

_CACHE_CONTEXT_TOKENS = {
    "cache", "caching", "tool_cache", "prompt_cache", "codex_cache",
    "token_usage", "savings", "hotspot", "hotspots",
    "digest", "digests", "distill", "distillation", "output_digest",
}

_CACHE_METRIC_TOKENS = {
    "hit", "hits", "miss", "misses", "operation", "operations", "stats",
}

_CACHE_CONTEXT_PHRASES = (
    r"\bcache[-_ ]?(?:hit|hits|miss|misses|stat|stats|operation|operations)\b",
    r"\b(?:hit|miss)[-_ ]?(?:rate|rates|reason|reasons)\b",
    r"\boperation[-_ ]cache\b",
    r"\b(?:tool|prompt|codex|claude)[-_ ]cache\b",
    r"\btoken[-_ ](?:usage|saving|savings|cache|stats)\b",
    r"\b(?:output|stdout|stderr|command)[-_ ]?(?:digest|distill|distillation|summary)\b",
    r"\blarge[-_ ]output\b",
)

_LOW_SIGNAL_PATH_TOKENS = {
    "repo", "repository", "project", "codebase", "workspace", "tree",
    "read", "reads", "file", "files", "agent", "agents", "tool", "tools",
}

# Subsystems we recognize as top-level subdirs under common project layouts.
_SUBSYS_PARENTS = ("src", "source", "lib", "libs", "pkg", "internal", "core", "c_core", "tools",
                   "modules", "packages")
_SCAN_ROOTS = ("src", "source", "lib", "libs", "pkg", "internal", "core", "c_core",
               "tools", "scripts", "tests", "test")
_SKIP_SCAN_DIRS = {
    ".git", ".hg", ".svn", ".cache", ".claude", ".codex", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".venv", "venv", "env", "__pycache__",
    "build", "dist", "out", "target", "coverage", "node_modules",
    "third_party", "vendor", "bin", "obj", "generated", "__generated__",
    "storybook-static",
}
_SKIP_SOURCE_FILE_SUFFIXES = (
    ".d.ts", ".min.js", ".min.jsx", ".min.mjs",
    ".generated.ts", ".generated.tsx", ".generated.js", ".generated.jsx",
    ".gen.ts", ".gen.tsx", ".gen.js", ".gen.jsx", ".gen.go",
    ".pb.go", ".g.cs", ".designer.cs",
)


def _skip_source_filename(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(_SKIP_SOURCE_FILE_SUFFIXES) or lower.endswith("_pb2.py")


_RELATED_STEM_GROUPS = (
    {
        "move_predictor",
        "first_moves_db",
        "first_moves_hook",
        "first_moves_hit_tracker_hook",
        "session_start_hook",
        "wizard_mcp_server",
        "build_first_moves_logic_overlay",
        "evaluate_first_moves_quality",
        "explore_intercept_hook",
        "codex_preflight",
        "ab_test_first_moves",
        "test_first_moves",
        "test_codex_preflight",
    },
)

TOPIC_KEYWORDS = {
    "logic": {"logic", "prolog", "problog", "solver", "probability", "reasoning"},
    "hooks": {"hook", "hooks", "userpromptsubmit", "sessionstart", "pretooluse", "posttooluse"},
    "tests": {"test", "tests", "pytest", "ctest", "coverage", "fixture"},
    "cache": {"cache", "caching", "freshness", "ttl", "manifest", "index"},
    "security": {"security", "governor", "allowlist", "block", "permission"},
    "gui": {"gui", "ui", "window", "dab", "screenshot", "visual"},
}
LOGIC_MODES = {"off", "cached", "live_bounded", "live_relaxed", "auto"}
DEFAULT_LOGIC_OVERLAY_MIN_SCORE = 0.85
DEFAULT_LOGIC_TIMEOUT_MS = 1500
AUTO_LIVE_MIN_OBSERVATIONS = 5
AUTO_LIVE_MIN_HIT_RATE = 0.05
AUTO_LIVE_LOOKBACK_DAYS = 14
TOPIC_SHARD_MODES = {"off", "auto", "prefer"}

_STRUCTURE_CACHE: dict[str, tuple[str, float, list[Path], bool]] = {}
_FINGERPRINT_CACHE: dict[str, tuple[float, str, str]] = {}
_FINGERPRINT_QUICK_STATE_MAX_CACHED_DIRS = 512
_FINGERPRINT_QUICK_STATE_MAX_SCAN_DIRS = 512
_GIT_FINGERPRINT_PATHSPECS_CACHE: tuple[str, ...] | None = None
_GIT_SOURCE_SCAN_PATHSPECS_CACHE: tuple[str, ...] | None = None
try:
    _FINGERPRINT_CACHE_TTL_SECONDS = max(
        0.0,
        float(os.environ.get("WIZARD_FIRST_MOVES_FINGERPRINT_TTL_SECONDS", "5")),
    )
except ValueError:
    _FINGERPRINT_CACHE_TTL_SECONDS = 5.0


@dataclass
class Move:
    kind: str           # "read" | "grep" | "bash" | "glob"
    payload: dict       # {"file_path":...} / {"pattern":...,"path":...} / {"command":...}
    confidence: float   # 0.0-1.0
    reason: str         # short human-readable why


@dataclass
class PredictionBundle:
    intent: str = "unknown"
    moves: list[Move] = field(default_factory=list)
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)


# --- intent classification ---------------------------------------------------

INTENT_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(study|survey|explore|look at|investigate|read through)\b", re.I), "explore"),
    (re.compile(r"\b(fix|repair|debug|bug|broken|crash|error|fails?|failing|regression)\b", re.I), "fix"),
    (re.compile(r"\b(commit|push|stage|amend)\b", re.I), "commit"),
    (re.compile(r"\b(review|audit|check (?:my|the))\b", re.I), "review"),
    (re.compile(r"\b(refactor|extract|inline|rename)\b", re.I), "refactor"),
    (re.compile(
        r"\b(implement|improve|enhance|extend|update|modify|adjust|tune|harden|add|create|build|make|introduce)\b",
        re.I,
    ), "implement"),
    (re.compile(r"\b(explain|how does|what does|describe)\b", re.I), "explain"),
    (re.compile(r"\b(test|tests|coverage|pytest|ctest)\b", re.I), "test"),
    (re.compile(r"\b(research|compare|borrow ideas|cross.?project)\b", re.I), "research"),
]

WHOLE_REPO_TERMS = re.compile(
    r"\b("
    r"repo|repository|project|codebase|code base|workspace|tree|"
    r"whole repo|entire repo|whole project|entire project|all files|"
    r"look around|look through|read through|study the code|explore the code"
    r")\b",
    re.I,
)
READ_ONLY_REPO_TERMS = re.compile(
    r"\b("
    r"read[- ]only|smallest necessary|necessary read|transcripts?|"
    r"supervis(?:e|ing|ion)|validation|validate|leader|team app|"
    r"live wizard|look at|inspect|check"
    r")\b",
    re.I,
)


def classify_intent(message: str) -> str:
    if not message:
        return "unknown"
    for rx, tag in INTENT_RULES:
        if rx.search(message):
            return tag
    return "unknown"


def is_whole_repo_explore_prompt(message: str) -> bool:
    """True for prompts asking to study/explore the project as a whole.

    This is intentionally narrower than `classify_intent(...) == "explore"`:
    `study src/foo.cpp` should not trigger whole-repo routing, while
    `study the repo` and `explore this project` should.
    """
    if not message or message.lstrip().startswith("/"):
        return False
    intent = classify_intent(message)
    if intent not in {"explore", "research", "explain", "review", "audit"}:
        return False
    return WHOLE_REPO_TERMS.search(message) is not None


def is_repo_readonly_prompt(message: str, project_root: str | None = None) -> bool:
    """True for repo-bound read-only/supervision prompts worth first_moves.

    Codex supervision turns often don't say "explore the repo", but they do
    name the project path and ask for minimal read-only checks. Those should
    still get ranked first reads.
    """
    if not message or message.lstrip().startswith("/"):
        return False
    if is_whole_repo_explore_prompt(message):
        return True
    if not READ_ONLY_REPO_TERMS.search(message):
        return False
    if project_root and any(Path(p).is_dir() for p in extract_paths(message, project_root=project_root)):
        return True
    return WHOLE_REPO_TERMS.search(message) is not None


def _should_route_filename_concepts(
    message: str,
    intent: str,
    mentioned_paths: list[str],
    project_root: str | None,
) -> bool:
    if intent in {"explore", "research", "explain", "audit", "review"}:
        return True
    concept_tokens = set(_distinctive_tokens(message, limit=16))
    if concept_tokens & {
        "first_moves", "move_predictor",
    }:
        return True
    if _has_cache_or_token_context(concept_tokens, message):
        return True
    if is_repo_readonly_prompt(message, project_root=project_root):
        return True
    return any(Path(p).is_dir() for p in mentioned_paths)


# --- explicit path mentions --------------------------------------------------

# Windows: drive letter + colon + slash; Unix: leading / or ~
_PATH_REGEX = re.compile(
    r"""(?P<path>
        (?<![\w\\/.\-:])(?:[A-Za-z]:[\\/])[\w\\/.\-]+  # C:\... or D:/...
        | (?<![\w\\/.\-:])(?:~|/)[\w/.\-]+             # /etc/x or ~/foo
    )""",
    re.VERBOSE,
)

# Relative paths the user often types when "in that repo" context applies:
# `docs/wizard`, `src/mcp`, `tests/foo.py`, etc. Must contain a slash so we
# don't pick up every word in the prompt.
_RELATIVE_PATH_REGEX = re.compile(
    r"(?<![\w\\/])(?P<path>[A-Za-z0-9_.\-]+(?:[\\/][A-Za-z0-9_.\-]+){1,4})"
)


def extract_paths(message: str, project_root: str | None = None) -> list[str]:
    """Extract path mentions from a prompt.

    Always finds absolute paths (Windows drive-letter, Unix root, ~/...).
    When `project_root` is provided, also catches *relative* paths (with at
    least one slash) that resolve to an existing file or directory under
    `project_root`. This handles common patterns like "see docs/wizard in
    that repo" or "look at src/mcp/embed_service.py".
    """
    if not message:
        return []
    seen: list[str] = []
    for m in _PATH_REGEX.finditer(message):
        p = m.group("path").strip(' "\'`,;:')
        if p and p not in seen:
            seen.append(p)
    if project_root:
        for m in _RELATIVE_PATH_REGEX.finditer(message):
            rel = m.group("path").strip(' "\'`,;:')
            if not rel or rel in seen or "/" not in rel and "\\" not in rel:
                continue
            # Skip URLs (got past the absolute regex via http:// pattern).
            if rel.lower().startswith(("http:", "https:", "git:", "ssh:")):
                continue
            try:
                full = os.path.normpath(os.path.join(project_root, rel))
                if os.path.exists(full):
                    if full not in seen:
                        seen.append(full)
            except OSError:
                continue
    return seen


# --- baseline files we always check ----------------------------------------

PROJECT_BASELINE_FILES = (
    "CLAUDE.md",
    "AGENTS.md",
    "README.md",
    "SECURITY.md",
    "docs/repo_navigation_index.md",
    "docs/mcp_navigation_index.md",
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "CMakeLists.txt",
)


def _existing(path: str | Path) -> str | None:
    try:
        p = Path(path)
        if p.is_file():
            try:
                return str(p.resolve(strict=True))
            except OSError:
                return str(p)
    except OSError:
        return None
    return None


def _path_key(path: str | Path) -> str:
    try:
        return os.path.normcase(os.path.normpath(str(Path(path).resolve(strict=False))))
    except OSError:
        return os.path.normcase(os.path.normpath(str(path)))


def _path_is_under_project(path: str | Path, project_root: str | Path | None) -> bool:
    if not project_root:
        return True
    try:
        Path(path).resolve(strict=False).relative_to(Path(project_root).resolve(strict=False))
        return True
    except Exception:
        return False


def _existing_project_file(path: str | Path, project_root: str | Path | None) -> str | None:
    """Resolve a learned candidate only when it is an existing file in the repo."""
    if path is None:
        return None
    raw = str(path)
    if not raw:
        return None
    candidates = [raw]
    if project_root and not os.path.isabs(raw):
        candidates.insert(0, os.path.join(str(project_root), raw))
    for candidate in candidates:
        real = _existing(candidate)
        if real and _path_is_under_project(real, project_root):
            return real
    return None


def _repo_relative_identity(path: Path, project_root: str | None = None) -> str:
    try:
        if project_root:
            rel = path.resolve(strict=False).relative_to(Path(project_root).resolve(strict=False))
            text = rel.as_posix()
        else:
            text = path.as_posix()
    except Exception:
        text = path.as_posix()
    return text.replace("-", "_").replace(".", "_").lower()


def _looks_like_project_root(root: Path) -> bool:
    try:
        if not root.is_dir():
            return False
        for marker in (
            ".git", "src", "source", "lib", "pkg", "internal", "tools",
            "scripts", "tests", "test", "pyproject.toml", "package.json",
            "Cargo.toml", "CMakeLists.txt", "README.md", "AGENTS.md",
            "CLAUDE.md",
        ):
            if (root / marker).exists():
                return True
    except OSError:
        return False
    return False


def _fingerprint_relevant_repo_path(rel_path: str) -> bool:
    rel = rel_path.strip().replace("\\", "/")
    if not rel:
        return False
    rel_lower = rel.lower().lstrip("/")
    name = rel_lower.rsplit("/", 1)[-1]
    baseline = {path.lower() for path in PROJECT_BASELINE_FILES}
    local_overrides = {name.lower() for name in LOCAL_OVERRIDE_FILENAMES}
    if rel_lower in baseline or name in local_overrides:
        return True
    if name == "cmakelists.txt":
        return True
    suffix = Path(rel_lower).suffix.lower()
    if suffix in SOURCE_EXTENSIONS and not _skip_source_filename(name):
        return True
    if rel_lower.startswith(("docs/", "doc/")) and suffix in {".md", ".json", ".toml", ".yaml", ".yml"}:
        return True
    return False


def _git_fingerprint_pathspecs() -> list[str]:
    global _GIT_FINGERPRINT_PATHSPECS_CACHE
    if _GIT_FINGERPRINT_PATHSPECS_CACHE is not None:
        return list(_GIT_FINGERPRINT_PATHSPECS_CACHE)
    specs = [
        *list(_SCAN_ROOTS),
        "docs",
        "doc",
        *list(PROJECT_BASELINE_FILES),
        *list(LOCAL_OVERRIDE_FILENAMES),
        *(f"*{ext}" for ext in SOURCE_EXTENSIONS),
        "*.md",
        "*.toml",
        "*.json",
        "*.yaml",
        "*.yml",
    ]
    _GIT_FINGERPRINT_PATHSPECS_CACHE = tuple(dict.fromkeys(spec for spec in specs if spec))
    return list(_GIT_FINGERPRINT_PATHSPECS_CACHE)


def _git_source_scan_pathspecs() -> list[str]:
    global _GIT_SOURCE_SCAN_PATHSPECS_CACHE
    if _GIT_SOURCE_SCAN_PATHSPECS_CACHE is None:
        _GIT_SOURCE_SCAN_PATHSPECS_CACHE = tuple(
            dict.fromkeys(f"*{ext}" for ext in SOURCE_EXTENSIONS)
        )
    return list(_GIT_SOURCE_SCAN_PATHSPECS_CACHE)


def _fingerprint_quick_state(root: Path) -> str:
    tokens: list[str] = []
    try:
        root_resolved = root.resolve(strict=False)
    except OSError:
        root_resolved = root
    root_key = _path_key(root)
    watch_paths: list[Path] = [root]
    watch_paths.extend(root / name for name in _SCAN_ROOTS)
    watch_paths.extend(root / name for name in PROJECT_BASELINE_FILES)
    watch_paths.extend(root / name for name in LOCAL_OVERRIDE_FILENAMES)
    watch_paths.extend([
        root / ".git" / "index",
        root / ".git" / "HEAD",
    ])
    scan_dirs: set[Path] = set()
    try:
        for name in _SCAN_ROOTS:
            base = root / name
            if not base.is_dir():
                continue
            for dirpath, dirnames, _filenames in os.walk(base):
                dirnames[:] = [
                    d for d in dirnames
                    if d.lower() not in _SKIP_SCAN_DIRS and not d.startswith(".")
                ]
                scan_dirs.add(Path(dirpath))
                if len(scan_dirs) >= _FINGERPRINT_QUICK_STATE_MAX_SCAN_DIRS:
                    break
            if len(scan_dirs) >= _FINGERPRINT_QUICK_STATE_MAX_SCAN_DIRS:
                break
    except OSError:
        pass
    watch_paths.extend(sorted(scan_dirs, key=lambda path: str(path)))
    cached_dirs: set[Path] = set()
    for cached_key, cached in _STRUCTURE_CACHE.items():
        if not cached_key.startswith(f"{root_key}|"):
            continue
        for path in cached[2]:
            try:
                parent = path.resolve(strict=False).parent
                parent.relative_to(root_resolved)
            except Exception:
                continue
            cached_dirs.add(parent)
            if len(cached_dirs) >= _FINGERPRINT_QUICK_STATE_MAX_CACHED_DIRS:
                break
        if len(cached_dirs) >= _FINGERPRINT_QUICK_STATE_MAX_CACHED_DIRS:
            break
    watch_paths.extend(sorted(cached_dirs, key=lambda path: str(path)))
    for path in watch_paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        try:
            rel = path.resolve(strict=False).relative_to(root_resolved).as_posix()
        except Exception:
            rel = str(path)
        tokens.append(f"{rel}:{stat.st_mtime_ns}:{stat.st_size}")
    payload = "\n".join(sorted(tokens))
    return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()


def _refresh_fingerprint_quick_state(project_root: str, fingerprint: str) -> None:
    cache_key = _path_key(project_root)
    cached = _FINGERPRINT_CACHE.get(cache_key)
    if not cached or cached[1] != fingerprint:
        return
    root = Path(project_root)
    _FINGERPRINT_CACHE[cache_key] = (
        cached[0],
        fingerprint,
        _fingerprint_quick_state(root),
    )


def _repo_fingerprint(project_root: str) -> str:
    """Cheap current-layout fingerprint used to invalidate source scans.

    The global corpus can be fresh while a repo has been refactored today.
    This fingerprint lets the predictor refresh its local source-file view
    when HEAD, tracked/untracked git status, or source mtimes change.
    """
    root = Path(project_root)
    cache_key = _path_key(root)
    now = time.time()
    quick_state = _fingerprint_quick_state(root)
    cached = _FINGERPRINT_CACHE.get(cache_key)
    cached_state = cached[2] if cached and len(cached) > 2 else None
    if (
        cached
        and now - cached[0] <= _FINGERPRINT_CACHE_TTL_SECONDS
        and cached_state == quick_state
    ):
        return cached[1]
    if not _looks_like_project_root(root):
        fingerprint = hashlib.sha1(f"nonrepo:{root}".encode("utf-8", errors="ignore")).hexdigest()
        _FINGERPRINT_CACHE[cache_key] = (now, fingerprint, quick_state)
        return fingerprint
    pathspecs = _git_fingerprint_pathspecs()
    try:
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        dirty = subprocess.run(
            ["git", "-C", str(root), "diff", "--name-only", "HEAD", "--", *pathspecs],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        untracked = subprocess.run(
            [
                "git", "-C", str(root), "ls-files",
                "--others", "--exclude-standard", "--", *pathspecs,
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if head.returncode == 0 and dirty.returncode == 0 and untracked.returncode == 0:
            change_lines = sorted(
                [
                    "M " + line.strip().replace("\\", "/")
                    for line in dirty.stdout.splitlines()
                    if _fingerprint_relevant_repo_path(line)
                ]
                + [
                    "?? " + line.strip().replace("\\", "/")
                    for line in untracked.stdout.splitlines()
                    if _fingerprint_relevant_repo_path(line)
                ]
            )
            payload = "\n".join([
                "git",
                head.stdout.strip(),
                str(len(change_lines)),
                *change_lines[:400],
            ])
            fingerprint = hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
            _FINGERPRINT_CACHE[cache_key] = (now, fingerprint, quick_state)
            return fingerprint
    except Exception:
        pass

    latest = 0.0
    count = 0
    try:
        for path in _iter_source_files(str(root), max_files=2500, include_tests=True):
            try:
                stat = path.stat()
            except OSError:
                continue
            latest = max(latest, stat.st_mtime)
            count += 1
        for name in PROJECT_BASELINE_FILES:
            try:
                latest = max(latest, (root / name).stat().st_mtime)
                count += 1
            except OSError:
                pass
    except Exception:
        pass
    payload = f"mtime:{count}:{latest:.6f}:{root}"
    fingerprint = hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
    _FINGERPRINT_CACHE[cache_key] = (now, fingerprint, quick_state)
    return fingerprint


def _repo_head_fingerprint(project_root: str) -> str | None:
    root = Path(project_root)
    if not _looks_like_project_root(root):
        return None
    try:
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if head.returncode != 0:
            return None
        payload = "\n".join(["git-head", head.stdout.strip()])
        return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
    except Exception:
        return None


def _git_changed_source_files(
    project_root: str,
    *,
    prompt_tokens: set[str] | None = None,
    include_unmatched: bool = True,
    limit: int = 6,
) -> list[tuple[str, str]]:
    """Return current modified/untracked source files inside the repo.

    This is a direct-repo freshness signal: after large refactors, the files
    touched in the working tree often beat historical corpus guesses.
    """
    root = Path(project_root)
    if not _looks_like_project_root(root):
        return []
    source_exts = set(SOURCE_EXTENSIONS)
    pathspecs = _git_source_scan_pathspecs()
    commands = (
        (
            "modified",
            ["git", "-C", str(root), "diff", "--name-only", "--diff-filter=ACMRT", "HEAD", "--", *pathspecs],
        ),
        (
            "untracked",
            ["git", "-C", str(root), "ls-files", "--others", "--exclude-standard", "--", *pathspecs],
        ),
    )
    scored: list[tuple[int, int, str, str, str]] = []
    seen: set[str] = set()
    prompt_tokens = prompt_tokens or set()
    for status, cmd in commands:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
        except Exception:
            continue
        if proc.returncode != 0:
            continue
        for line in proc.stdout.splitlines():
            rel = line.strip().replace("\\", "/")
            if not rel:
                continue
            name = rel.rsplit("/", 1)[-1].lower()
            if Path(name).suffix.lower() not in source_exts or _skip_source_filename(name):
                continue
            real = _existing_project_file(root / rel, project_root)
            if not real:
                continue
            key = _path_key(real)
            if key in seen:
                continue
            seen.add(key)
            match_score = len(_source_prompt_token_matches(Path(real), prompt_tokens))
            if match_score <= 0 and not include_unmatched:
                continue
            status_rank = 0 if status == "modified" else 1
            scored.append((-match_score, status_rank, str(real).lower(), real, status))
    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    return [(real, status) for _score, _rank, _sort_path, real, status in scored[:limit]]


_CHANGED_SOURCE_FALLBACK_TOKENS = {
    "refactor", "refactoring", "changed", "dirty", "fresh",
    "modified", "unmodified", "untracked", "uncommitted",
}


def _should_promote_changed_sources(intent: str, prompt_tokens: set[str]) -> bool:
    if intent in {"implement", "fix", "review", "refactor", "test"}:
        return True
    return bool(prompt_tokens & _CHANGED_SOURCE_FALLBACK_TOKENS)


def _allow_unmatched_changed_sources(intent: str, prompt_tokens: set[str]) -> bool:
    return intent in {"review", "refactor"} or bool(
        prompt_tokens & _CHANGED_SOURCE_FALLBACK_TOKENS
    )


def _cached_source_files(
    project_root: str,
    max_files: int,
    *,
    include_tests: bool = True,
) -> tuple[list[Path], str, bool]:
    fingerprint = _repo_fingerprint(project_root)
    if not _looks_like_project_root(Path(project_root)):
        return [], fingerprint, True
    root_key = _path_key(project_root)
    key = f"{root_key}|tests={int(include_tests)}|max={max_files}"
    cached = _STRUCTURE_CACHE.get(key)
    if cached and cached[0] == fingerprint:
        return list(cached[2]), fingerprint, True
    for cached_key, reusable in list(_STRUCTURE_CACHE.items()):
        if not cached_key.startswith(f"{root_key}|") or reusable[0] != fingerprint:
            continue
        parts = dict(
            part.split("=", 1)
            for part in cached_key[len(root_key) + 1:].split("|")
            if "=" in part
        )
        cached_includes_tests = parts.get("tests") == "1"
        try:
            cached_max = int(parts.get("max") or 0)
        except ValueError:
            cached_max = 0
        complete = bool(reusable[3]) if len(reusable) > 3 else len(reusable[2]) < cached_max
        if cached_includes_tests != include_tests and not cached_includes_tests:
            continue
        if not complete and cached_max < max_files:
            continue
        files = list(reusable[2])
        if cached_includes_tests and not include_tests:
            files = [
                path for path in files
                if not any(part.lower() in {"tests", "test"} for part in path.parts)
            ]
            if not complete and len(files) < max_files:
                continue
        returned = files[:max_files]
        derived_complete = complete or len(returned) < max_files
        _STRUCTURE_CACHE[key] = (fingerprint, time.time(), returned, derived_complete)
        _refresh_fingerprint_quick_state(project_root, fingerprint)
        return list(returned), fingerprint, True
    files = list(_iter_source_files(project_root, max_files=max_files, include_tests=include_tests))
    complete = len(files) < max_files
    _STRUCTURE_CACHE[key] = (fingerprint, time.time(), files, complete)
    _refresh_fingerprint_quick_state(project_root, fingerprint)
    return list(files), fingerprint, False


def _distinctive_tokens(message: str, limit: int = 6) -> list[str]:
    """Lowercase, alpha-only, stopword-stripped tokens of length >= 3 from the
    user prompt. Preserves first-occurrence order so the most prominent
    nouns surface first. Used by the lexical-Grep fallback and the
    subsystem-directory router."""
    if not message:
        return []
    raw = re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", message)
    normalized_message = message.lower()
    if re.search(r"\bfirst[-_ ]moves?(?:[-_ ]?predict(?:or)?)?\b", normalized_message):
        raw.insert(0, "first_moves")
    if re.search(r"\bfirst[-_ ]moves?[-_ ]?predict(?:or)?\b", normalized_message):
        raw.insert(0, "move_predictor")
    if re.search(r"\bfirst[-_ ]steps?\b", normalized_message):
        raw.insert(0, "first_steps")
    if re.search(r"\btoken[-_ ]usage\b", normalized_message):
        raw.insert(0, "token_usage")
    seen: list[str] = []
    for tok in raw:
        low = tok.lower()
        if low in _STOPWORDS:
            continue
        if low in seen:
            continue
        seen.append(low)
        if len(seen) >= limit:
            break
    return seen


def _token_dir_names(token: str) -> list[str]:
    """Return a small set of plausible directory-name aliases for a token.

    The routing layer should recognize simple singular/plural variants so a
    prompt mentioning `plugin` still matches a `plugins/` directory and
    `hook` matches `hooks/`.
    """
    variants: list[str] = [token]
    if token.endswith("s") and len(token) > 3:
        variants.append(token[:-1])
    elif len(token) > 3:
        variants.append(token + "s")
    if token.endswith("ies") and len(token) > 4:
        variants.append(token[:-3] + "y")
    elif token.endswith("y") and len(token) > 3:
        variants.append(token[:-1] + "ies")
    seen: set[str] = set()
    ordered: list[str] = []
    for variant in variants:
        if variant in seen:
            continue
        seen.add(variant)
        ordered.append(variant)
    return ordered


def _filename_prompt_score(path: Path, prompt_tokens: list[str]) -> int:
    """Score how strongly a source filename matches prompt nouns.

    Token containment intentionally handles both `console shell` and
    `console_shell`, while a small header bonus favors public API files for
    first reads.
    """
    normalized_tokens: list[str] = []
    for token in prompt_tokens:
        if not token:
            continue
        normalized_tokens.append(token)
        if token.endswith("s") and len(token) > 4:
            normalized_tokens.append(token[:-1])
    prompt_tokens = list(dict.fromkeys(normalized_tokens))

    stem = path.stem.lower()
    filename = path.name.lower()
    score = sum(1 for token in prompt_tokens if token and token in stem)
    if "first_moves" in prompt_tokens and stem == "move_predictor":
        score += 6
    prompt_phrases = [
        "_".join(prompt_tokens[i:j])
        for i in range(len(prompt_tokens))
        for j in range(i + 2, min(len(prompt_tokens), i + 4) + 1)
    ]
    score += 2 * sum(1 for phrase in prompt_phrases if phrase and phrase in stem)
    if score <= 0:
        return 0
    if path.suffix.lower() in {".h", ".hpp", ".hh", ".pyi"}:
        score += 1
    if "internal" in filename:
        score -= 3
    if "test" in filename or "tests" in filename:
        if not any(token in {"test", "tests", "coverage"} for token in prompt_tokens):
            score -= 2
    if "pch" in filename:
        score -= 2
    if "first_moves" in prompt_tokens and "hook" in prompt_tokens and stem == "first_moves_hook":
        score += 4
    if "first_moves" in prompt_tokens and any(token in {"test", "tests"} for token in prompt_tokens):
        if stem == "test_first_moves":
            score += 4
    if not any(token in {"mac", "darwin", "linux", "win", "windows"} for token in prompt_tokens):
        platform_text = "/".join(part.lower() for part in path.parts[-3:])
        if any(marker in platform_text for marker in ("_mac", "macos", "_linux", "_win", "windows")):
            score -= 3
    return max(score, 0)


def _source_identity(path: Path) -> str:
    """Normalized candidate text used by filename/path scoring."""
    parts = list(path.parts)
    lower_parts = [part.lower() for part in parts]
    start = 0
    scan_markers = set(_SCAN_ROOTS) | {"docs", "doc"}
    for i, part in enumerate(lower_parts):
        if part in scan_markers:
            start = i
            break
    pieces = parts[start:] if start else parts[-3:]
    return " ".join(pieces).replace("-", "_").replace(".", "_").lower()


def _has_cache_or_token_context(prompt_tokens: set[str], message: str = "") -> bool:
    if prompt_tokens & _CACHE_CONTEXT_TOKENS:
        return True
    if (prompt_tokens & _CACHE_METRIC_TOKENS) and (
        prompt_tokens & {
            "cache", "caching", "tool_cache", "codex", "claude",
            "token_usage",
        }
    ):
        return True
    normalized = message.lower()
    return any(re.search(pattern, normalized) for pattern in _CACHE_CONTEXT_PHRASES)


def _path_looks_like_cache_surface(path: str | Path) -> bool:
    identity = _source_identity(Path(path))
    return any(
        marker in identity
        for marker in (
            "tool_cache", "cache_bridge", "cache_hook", "cache_config",
            "cache_sweeper", "cache_stats", "cache_miss", "cache_hotspot",
            "codex_workflow_audit", "token_usage", "run_with_digest",
            "output_digest", "output_distill",
        )
    )


def _source_identity_terms(path: Path) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _source_identity(path).replace("_", " ")))


def _source_prompt_token_matches(path: Path, prompt_tokens: Iterable[str]) -> list[str]:
    identity = _source_identity(path)
    terms = _source_identity_terms(path)
    matches: list[str] = []
    for token in prompt_tokens:
        if not token or token in _LOW_SIGNAL_PATH_TOKENS:
            continue
        if len(token) <= 3:
            if token in terms:
                matches.append(token)
        elif token in identity:
            matches.append(token)
    return matches


_DOC_FILE_MENTION_RE = re.compile(
    r"(?P<path>[A-Za-z0-9_./\\-]+\.(?:py|cpp|cc|cxx|c|h|hpp|hh|ts|tsx|js|jsx|mjs|rs|go|cs|java|kt|md|toml|json|yaml|yml))",
    re.I,
)


def _doc_mentioned_project_files(project_root: str, *, limit: int = 8) -> list[tuple[str, str]]:
    """Existing source/config files explicitly named in root docs.

    Refactors often update README/AGENTS before the mined corpus catches up.
    This bounded signal lets current repo docs nominate architecture files
    without requiring the live predictor to understand the whole README.
    """
    root = Path(project_root)
    if not root.is_dir():
        return []
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()
    basename_index: dict[str, list[str]] | None = None
    for doc_name in ("README.md", "AGENTS.md", "CLAUDE.md"):
        doc = root / doc_name
        try:
            text = doc.read_text(encoding="utf-8", errors="replace")[:24_000]
        except OSError:
            continue
        for match in _DOC_FILE_MENTION_RE.finditer(text):
            end = match.end("path")
            if end < len(text) and (text[end].isalnum() or text[end] in {"_", "-"}):
                # Avoid partial URL/domain captures such as `example.c` from
                # `example.com`.
                continue
            raw = match.group("path").strip("`'\"()[]{}.,;:")
            if not raw or raw.lower().startswith(("http", "https")):
                continue
            if raw.startswith(("/", "\\")) and not re.match(r"^[A-Za-z]:[\\/]", raw):
                # Markdown URLs and Unix shell placeholders are not project
                # files; probing them can be slow on Windows.
                continue
            raw_path = Path(raw)
            raw_parts = {part.lower() for part in raw_path.parts}
            if raw_path.suffix.lower() == ".md":
                continue
            if raw_parts & {"benchmark", "benchmarks", "example", "examples"}:
                continue
            full = Path(raw) if os.path.isabs(raw) else root / raw.replace("/", os.sep)
            real = _existing(full)
            if not real:
                # Some docs name just `analysis_engine.py`; find a unique
                # current repo file with that basename, bounded by source scan.
                basename = Path(raw).name.lower()
                if basename_index is None:
                    basename_index = {}
                    source_files, _structure_fp, _structure_cache_hit = _cached_source_files(
                        project_root,
                        max_files=1500,
                        include_tests=True,
                    )
                    for path in source_files:
                        basename_index.setdefault(path.name.lower(), []).append(str(path))
                matches = basename_index.get(basename, [])
                if len(matches) == 1:
                    real = matches[0]
            if not real:
                continue
            key = _path_key(real)
            if key in seen:
                continue
            seen.add(key)
            candidates.append((real, doc_name))
            if len(candidates) >= limit:
                return candidates
    return candidates


def _scan_prefixes(root: Path, scan_names: tuple[str, ...]) -> tuple[str, ...]:
    """Source roots plus importable top-level package dirs.

    Some Python repos keep their primary package at `<repo>/<package>/`
    instead of under `src/`. If `tests/` exists, the older root selection
    scanned tests but missed the package. Keep this bounded by requiring an
    `__init__.py` marker or a repo-name match with Python files inside.
    """
    prefixes = {name.rstrip("/\\") + "/" for name in scan_names}
    try:
        repo_name = root.name.lower().replace("-", "_")
        for child in root.iterdir():
            if not child.is_dir():
                continue
            name = child.name
            if name in _SKIP_SCAN_DIRS or name.startswith("."):
                continue
            normalized = name.lower().replace("-", "_")
            if (child / "__init__.py").is_file() or (
                normalized == repo_name and any(child.glob("*.py"))
            ):
                prefixes.add(name.replace("\\", "/") + "/")
    except OSError:
        pass
    return tuple(sorted(prefixes))


def _source_quality_adjustment(path: Path, prompt_tokens: list[str]) -> float:
    filename = path.name.lower()
    path_text = "/".join(part.lower() for part in path.parts[-5:])
    suffix = path.suffix.lower()
    score = 0.0
    test_requested = any(
        token in {"test", "tests", "coverage", "pytest", "ctest"}
        for token in prompt_tokens
    )
    if suffix in {".h", ".hpp", ".hh", ".pyi"}:
        score += 0.9
    if suffix == ".py":
        score += 0.35
    test_filename = (
        filename.startswith("test_")
        or filename.endswith(("_test.py", "_tests.py"))
        or filename.endswith(("_test.rs", "_tests.rs"))
        or filename.startswith("test-")
    )
    if any(part in {"tests", "test"} for part in path.parts) or test_filename:
        if test_requested:
            score += 0.8
        else:
            score -= 6.0
    if any(part in {"docs", "doc"} for part in path.parts):
        score += 0.25
    if any(part in {"internal", "private"} for part in path.parts):
        score -= 0.9
    if "benchmark" in filename and not any(
        token in {"benchmark", "benchmarks", "performance", "perf"}
        for token in prompt_tokens
    ):
        score -= 2.6
    if "pch" in filename or filename.endswith("_pb2.py"):
        score -= 1.3
    if any(part in _SKIP_SCAN_DIRS for part in path.parts):
        score -= 4.0
    if not any(token in {"mac", "darwin", "linux", "win", "windows"} for token in prompt_tokens):
        if any(marker in path_text for marker in ("_mac", "macos", "_linux", "_win", "windows")):
            score -= 1.6
    return score


def _skip_source_file_by_name(path: Path) -> bool:
    return _skip_source_filename(path.name)


def _prompt_token_weights(prompt_tokens: list[str], candidates: list[Path]) -> dict[str, float]:
    """IDF-like weights over the bounded candidate filename/path index.

    This borrows Cognos' rare-term idea without reading file contents: tokens
    that appear in few candidate paths become more discriminating than generic
    repo-study words.
    """
    if not prompt_tokens or not candidates:
        return {token: 1.0 for token in prompt_tokens}
    identities = [_source_identity(path) for path in candidates]
    total = len(identities)
    weights: dict[str, float] = {}
    for token in prompt_tokens:
        df = sum(1 for identity in identities if token in identity)
        weight = log((total + 1) / (df + 1)) + 1.0
        if token in _LOW_SIGNAL_PATH_TOKENS:
            weight = min(weight, 0.25)
        weights[token] = weight
    return weights


def _current_structure_score_detail(
    path: Path,
    prompt_tokens: list[str],
    project_root: str | None,
) -> tuple[float, list[str]]:
    """Score current repo architecture cues independent of old session history."""
    rel = _repo_relative_identity(path, project_root)
    stem = path.stem.lower()
    tokens = set(prompt_tokens)
    if any(token.endswith("s") and len(token) > 4 for token in list(tokens)):
        tokens.update(token[:-1] for token in list(tokens) if token.endswith("s") and len(token) > 4)

    score = 0.0
    reasons: list[str] = []

    def has(*names: str) -> bool:
        return bool(tokens & set(names))

    serial_flow = {
        "analysis_engine": 9.0,
        "folder_to_doc": 11.0,
        "c_core_runtime": 8.0,
        "analysis_runner": 10.0,
        "pipeline_runner": 10.0,
        "report_sections": 7.0,
        "report_sections_text": 5.5,
        "excel_writer": 5.0,
        "analysis_ranking": 5.0,
        "build_c_core": 4.5,
    }
    if stem in serial_flow and has(
        "analysis", "report", "generation", "pipeline", "flow", "entrypoint",
        "entrypoints", "build", "ranking", "native", "core", "c_core",
    ):
        score += serial_flow[stem]
        reasons.append("current repo architecture")
        if stem == "analysis_engine" and path.suffix.lower() == ".py":
            score += 3.0
            reasons.append("current Python orchestration entrypoint")
        if stem in {"analysis_runner", "pipeline_runner"} and rel.startswith("core/"):
            score += 3.0
            reasons.append("current core runner implementation")

    if stem == "test_analysis_ranking" and has(
        "analysis", "ranking", "test", "tests", "build", "core"
    ):
        score += 9.5
        reasons.append("current analysis ranking test")

    mempalace_flow = {
        "palace": 9.0,
        "searcher": 8.5,
        "miner": 8.0,
        "convo_miner": 8.0,
        "mcp_server": 8.0,
        "knowledge_graph": 7.5,
        "hooks_cli": 7.5,
        "base": 6.0,
        "chroma": 6.5,
    }
    if stem in mempalace_flow and (
        has("memory", "store", "storage", "ingestion", "ingest", "retrieval",
            "retrieve", "search", "hooks", "hook", "plugins", "plugin",
            "backend", "backends")
        or "mempalace/" in rel
    ):
        if stem in {"base", "chroma"} and "backends/" not in rel:
            pass
        else:
            score += mempalace_flow[stem]
            reasons.append("current repo memory architecture")

    agents_flow = {
        "agent": 10.5,
        "run": 10.5,
        "tool": 10.0,
        "tool_execution": 10.0,
        "model_tracing": 9.5,
        "interface": 5.0,
        "openai_responses": 5.0,
        "openai_chatcompletions": 5.0,
        "openai_provider": 5.0,
        "handoffs": 5.5,
        "util": 8.0,
    }
    if stem in agents_flow and has(
        "sdk", "architecture", "agent", "agents", "runner", "run", "execution",
        "tracing", "model", "handoff", "handoffs", "tool", "tools", "mcp",
    ):
        if stem == "agent" and not rel.endswith("src/agents/agent_py"):
            pass
        elif stem == "tool" and not rel.endswith("src/agents/tool_py"):
            pass
        elif stem == "run" and not rel.endswith("src/agents/run_py"):
            pass
        elif stem == "util" and "src/agents/mcp/util_py" not in rel:
            pass
        else:
            score += agents_flow[stem]
            reasons.append("current SDK architecture")

    cognos_flow = {
        "knowledge_base": 9.0,
        "problog_bridge": 9.0,
        "solver_bridge": 8.0,
        "probability": 7.5,
        "memory_consolidator": 7.5,
        "team_orchestrator": 7.0,
        "evidence_fusion": 7.0,
        "corpus_store": 6.0,
    }
    if stem in cognos_flow and has(
        "memory", "probabilistic", "probability", "logic", "prolog",
        "problog", "bridge", "belief", "architecture", "retrieval",
    ):
        score += cognos_flow[stem]
        reasons.append("current logic/memory architecture")

    if stem in {"main", "cli", "__main__"} and has(
        "entrypoint", "entrypoints", "architecture", "flow", "run", "build", "cli"
    ):
        score += 5.0
        reasons.append("current entrypoint")

    wizard_first_moves_flow = {
        "move_predictor": 12.0,
        "first_moves_db": 10.0,
        "build_first_moves_logic_overlay": 9.5,
        "first_moves_hook": 9.0,
        "session_start_hook": 8.7,
        "first_moves_hit_tracker_hook": 8.5,
        "codex_preflight": 8.0,
        "wizard_mcp_server": 7.8,
        "evaluate_first_moves_quality": 7.5,
        "ab_test_first_moves": 7.0,
    }
    first_moves_prompt = has(
        "first_moves", "move_predictor", "first_steps", "predict",
        "predictor", "preflight", "ab_test", "logic", "overlay",
        "prolog", "problog", "refresh", "quality", "evaluate",
        "evaluation",
    )
    if stem in wizard_first_moves_flow and first_moves_prompt:
        score += wizard_first_moves_flow[stem]
        reasons.append("current first_moves architecture")

    wizard_cache_flow = {
        "tool_cache": 12.0,
        "codex_cache_bridge": 11.0,
        "codex_cache_bridge_cli": 10.5,
        "pretool_cache_hook": 10.0,
        "posttool_cache_hook": 9.8,
        "cache_config": 9.0,
        "cache_sweeper": 8.5,
        "codex_workflow_audit": 8.3,
        "wizard_mcp_report_tools": 8.0,
        "wizard_mcp_server": 7.6,
        "run_with_digest": 7.4,
        "benchmark_codex_token_usage": 7.0,
    }
    if stem in wizard_cache_flow and _has_cache_or_token_context(tokens):
        score += wizard_cache_flow[stem]
        reasons.append("current cache/token architecture")

    return score, reasons


def _filename_prompt_score_detail(
    path: Path,
    prompt_tokens: list[str],
    token_weights: dict[str, float],
    project_root: str | None = None,
) -> tuple[float, list[str]]:
    """Weighted filename/path scorer with short human-readable reasons."""
    identity = _source_identity(path)
    stem = path.stem.lower()
    reasons: list[str] = []
    score = 0.0

    matched_tokens = [token for token in prompt_tokens if token and token in identity]
    if matched_tokens:
        score += sum(token_weights.get(token, 1.0) for token in matched_tokens)
        strong = [t for t in matched_tokens if t not in _LOW_SIGNAL_PATH_TOKENS]
        if strong:
            reasons.append("rare/path tokens " + ",".join(strong[:4]))
        else:
            reasons.append("low-signal path tokens")

    prompt_phrases = [
        "_".join(prompt_tokens[i:j])
        for i in range(len(prompt_tokens))
        for j in range(i + 2, min(len(prompt_tokens), i + 4) + 1)
    ]
    phrase_hits = [phrase for phrase in prompt_phrases if phrase and phrase in identity]
    if phrase_hits:
        score += 2.8 * len(phrase_hits)
        reasons.append("exact path phrase")

    # Local aliases for established tool names where the user-facing term and
    # implementation filename intentionally differ.
    if "first_moves" in prompt_tokens and stem == "move_predictor":
        score += 12.5
        reasons.append("first_moves predictor alias")
    if "first_steps" in prompt_tokens and stem == "move_predictor":
        score += 4.0
        reasons.append("first_steps predictor alias")
    if "first_moves" in prompt_tokens and stem == "first_moves_hook":
        score += 4.0
        reasons.append("first_moves hook alias")
    if "first_moves" in prompt_tokens and stem == "first_moves_hit_tracker_hook":
        score += 1.5
        reasons.append("first_moves feedback-hook alias")
    if "first_moves" in prompt_tokens and any(token in {"test", "tests"} for token in prompt_tokens):
        if stem == "test_first_moves":
            score += 4.0
            reasons.append("first_moves tests alias")

    quality = _source_quality_adjustment(path, prompt_tokens)
    score += quality
    if quality >= 0.75:
        reasons.append("source-kind boost")
    elif quality <= -1.0:
        reasons.append("source-kind penalty")

    structure_score, structure_reasons = _current_structure_score_detail(
        path, prompt_tokens, project_root,
    )
    score += structure_score
    reasons.extend(structure_reasons)

    return max(score, 0.0), reasons


def _iter_source_files(project_root: str, max_files: int, *, include_tests: bool = True) -> Iterable[Path]:
    root = Path(project_root)
    scan_names = _SCAN_ROOTS if include_tests else tuple(
        name for name in _SCAN_ROOTS if name not in {"tests", "test"}
    )
    scanned = 0
    source_exts = set(SOURCE_EXTENSIONS)
    try:
        git_root = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=0.5,
            check=False,
        )
        git = subprocess.run(
            [
                "git", "-C", str(root), "ls-files",
                "--cached", "--others", "--exclude-standard",
                "--", *_git_source_scan_pathspecs(),
            ],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
    except Exception:
        git_root = None
        git = None
    git_root_matches = False
    if git_root is not None and git_root.returncode == 0:
        try:
            git_root_matches = Path(git_root.stdout.strip()).resolve() == root.resolve()
        except OSError:
            git_root_matches = False
    if git_root_matches and git is not None and git.returncode == 0 and git.stdout:
        scan_prefixes = _scan_prefixes(root, scan_names)
        for raw in git.stdout.splitlines():
            rel = raw.strip().replace("\\", "/")
            if not rel:
                continue
            path = Path(rel)
            parts = set(path.parts)
            if any(part in _SKIP_SCAN_DIRS or part.startswith(".") for part in parts):
                continue
            if not include_tests and any(part in {"tests", "test"} for part in path.parts):
                continue
            if (
                "/" in rel
                and not rel.startswith(scan_prefixes)
                and not any(rel.startswith(prefix) for prefix in ("docs/", "doc/"))
            ):
                continue
            if path.suffix.lower() not in source_exts:
                continue
            if _skip_source_file_by_name(path):
                continue
            full = root / path
            if not full.is_file():
                continue
            scanned += 1
            if scanned > max_files:
                return
            yield full
        return

    roots = [
        root / prefix.rstrip("/")
        for prefix in _scan_prefixes(root, scan_names)
        if (root / prefix.rstrip("/")).is_dir()
    ]
    if not roots:
        roots = [root]
    try:
        for top_level in root.iterdir():
            if not top_level.is_file():
                continue
            if top_level.suffix.lower() not in source_exts:
                continue
            if _skip_source_file_by_name(top_level):
                continue
            scanned += 1
            if scanned > max_files:
                return
            yield top_level
    except OSError:
        pass
    for scan_root in roots:
        for dirpath, dirnames, filenames in os.walk(scan_root):
            dirnames[:] = [
                d for d in dirnames
                if d not in _SKIP_SCAN_DIRS and not d.startswith(".")
            ]
            for filename in filenames:
                if Path(filename).suffix.lower() not in source_exts:
                    continue
                if _skip_source_file_by_name(Path(filename)):
                    continue
                scanned += 1
                if scanned > max_files:
                    return
                yield Path(dirpath) / filename


# --- index loading -----------------------------------------------------------

_INDEX_CACHE: dict | None = None
_INDEX_MTIME: tuple[int, int, str] | None = None
_INDEX_CACHE_KEY: str | None = None
_LOCAL_CACHE: dict[str, tuple[tuple[int, int, str], dict]] = {}
_COOCCUR_CACHE: dict | None = None
_COOCCUR_MTIME: tuple[int, int, str] | None = None
_COOCCUR_CACHE_KEY: str | None = None
_SHARD_MANIFEST_CACHE: dict | None = None
_SHARD_MANIFEST_MTIME: tuple[int, int, str] | None = None
_SHARD_MANIFEST_CACHE_KEY: str | None = None
_PROJECT_SHARD_CACHE: dict[str, tuple[tuple[int, int, str], dict]] = {}
_TOPIC_SHARD_CACHE: dict[str, tuple[tuple[int, int, str], dict]] = {}
_LOGIC_OVERLAY_CACHE: dict | None = None
_LOGIC_OVERLAY_MTIME: tuple[int, int, str] | None = None
_LOGIC_OVERLAY_CACHE_KEY: str | None = None


def _json_cache_signature(path: Path) -> tuple[str, tuple[int, int, str], bytes] | None:
    try:
        raw = path.read_bytes()
        stat = path.stat()
    except OSError:
        return None
    try:
        key = str(path.resolve(strict=False))
    except Exception:
        key = str(path)
    digest = hashlib.sha1(raw).hexdigest()
    return (
        key,
        (
            int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))),
            int(stat.st_size),
            digest,
        ),
        raw,
    )


def load_cooccurrence(path: Path | None = None) -> dict:
    """Load `data/first_moves_cooccurrence.json` if present. Cached by mtime.
    Returns an empty dict when the file is missing; predictor falls back
    gracefully to its other layers."""
    global _COOCCUR_CACHE, _COOCCUR_MTIME, _COOCCUR_CACHE_KEY
    p = Path(path or DEFAULT_COOCCURRENCE_PATH)
    signature = _json_cache_signature(p)
    if signature is None:
        return {}
    cache_key, cache_signature, raw = signature
    if (
        _COOCCUR_CACHE is not None
        and _COOCCUR_CACHE_KEY == cache_key
        and _COOCCUR_MTIME == cache_signature
    ):
        return _COOCCUR_CACHE
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    _COOCCUR_CACHE = data
    _COOCCUR_MTIME = cache_signature
    _COOCCUR_CACHE_KEY = cache_key
    return data


def load_shard_manifest(shard_root: Path | None = None) -> dict:
    global _SHARD_MANIFEST_CACHE, _SHARD_MANIFEST_MTIME, _SHARD_MANIFEST_CACHE_KEY
    root = Path(shard_root or DEFAULT_SHARD_ROOT)
    manifest_path = root / "manifest.json"
    signature = _json_cache_signature(manifest_path)
    if signature is None:
        return {}
    cache_key, cache_signature, raw = signature
    if (
        _SHARD_MANIFEST_CACHE is not None
        and _SHARD_MANIFEST_CACHE_KEY == cache_key
        and _SHARD_MANIFEST_MTIME == cache_signature
    ):
        return _SHARD_MANIFEST_CACHE
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    _SHARD_MANIFEST_CACHE = data
    _SHARD_MANIFEST_MTIME = cache_signature
    _SHARD_MANIFEST_CACHE_KEY = cache_key
    return data


def _project_shard_id(project_root: str) -> str:
    return hashlib.sha1(_project_key(project_root).encode("utf-8", errors="ignore")).hexdigest()[:16]


def load_project_shard(project_root: str, shard_root: Path | None = None) -> dict:
    if not project_root:
        return {}
    root = Path(shard_root or DEFAULT_SHARD_ROOT)
    manifest = load_shard_manifest(root)
    project_key = _project_key(project_root)
    rel_path = None
    projects = manifest.get("projects") or {}
    if isinstance(projects, dict):
        entry = projects.get(project_key)
        if entry is None:
            for key, value in projects.items():
                if _project_key_equal(str(key), project_key):
                    entry = value
                    break
        if isinstance(entry, dict):
            rel_path = entry.get("path")
    shard_path = root / str(rel_path or f"projects/{_project_shard_id(project_root)}.json")
    signature = _json_cache_signature(shard_path)
    if signature is None:
        return {}
    cache_key, cache_signature, raw = signature
    cached = _PROJECT_SHARD_CACHE.get(cache_key)
    if cached and cached[0] == cache_signature:
        return cached[1]
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    _PROJECT_SHARD_CACHE[cache_key] = (cache_signature, data)
    return data


def load_topic_shard(topic: str, shard_root: Path | None = None) -> dict:
    if not topic:
        return {}
    root = Path(shard_root or DEFAULT_SHARD_ROOT)
    manifest = load_shard_manifest(root)
    rel_path = None
    topics = manifest.get("topics") or {}
    if isinstance(topics, dict):
        entry = topics.get(topic)
        if isinstance(entry, dict):
            rel_path = entry.get("path")
    shard_path = root / str(rel_path or f"topics/{topic}.json")
    signature = _json_cache_signature(shard_path)
    if signature is None:
        return {}
    cache_key, cache_signature, raw = signature
    cached = _TOPIC_SHARD_CACHE.get(cache_key)
    if cached and cached[0] == cache_signature:
        return cached[1]
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    _TOPIC_SHARD_CACHE[cache_key] = (cache_signature, data)
    return data


def load_logic_overlay(path: Path | None = None) -> dict:
    """Load optional offline Prolog/ProbLog overlay.

    This is generated out of band by scripts/build_first_moves_logic_overlay.py.
    The hot predictor never imports Prolog/ProbLog; it only consumes this JSON
    when present and valid.
    """
    global _LOGIC_OVERLAY_CACHE, _LOGIC_OVERLAY_MTIME, _LOGIC_OVERLAY_CACHE_KEY
    p = Path(path or DEFAULT_LOGIC_OVERLAY_PATH)
    signature = _json_cache_signature(p)
    if signature is None:
        return {}
    cache_key, cache_signature, raw = signature
    if (
        _LOGIC_OVERLAY_CACHE is not None
        and _LOGIC_OVERLAY_CACHE_KEY == cache_key
        and _LOGIC_OVERLAY_MTIME == cache_signature
    ):
        return _LOGIC_OVERLAY_CACHE
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    _LOGIC_OVERLAY_CACHE = data
    _LOGIC_OVERLAY_MTIME = cache_signature
    _LOGIC_OVERLAY_CACHE_KEY = cache_key
    return data

# Embedding-NN state. Loaded once per process.
_EMBED_MATRIX = None     # numpy.ndarray, shape (N, dim)
_EMBED_META: dict | None = None
_EMBED_LOAD_FAILED = False


def _load_embedding_index(matrix_path: Path | None = None,
                          meta_path: Path | None = None) -> bool:
    """Load the offline embedding matrix + meta into module-level cache.
    Returns True on success, False if missing or load fails. Idempotent."""
    global _EMBED_MATRIX, _EMBED_META, _EMBED_LOAD_FAILED
    if _EMBED_MATRIX is not None:
        return True
    if _EMBED_LOAD_FAILED:
        return False
    mp = Path(matrix_path or DEFAULT_EMBEDDING_MATRIX)
    jp = Path(meta_path or DEFAULT_EMBEDDING_META)
    if not (mp.is_file() and jp.is_file()):
        _EMBED_LOAD_FAILED = True
        return False
    try:
        import numpy as np  # type: ignore
        with jp.open("r", encoding="utf-8") as fh:
            meta = json.load(fh)
        matrix = np.load(mp)
    except Exception:
        _EMBED_LOAD_FAILED = True
        return False
    _EMBED_MATRIX = matrix
    _EMBED_META = meta
    return True


def nearest_historical_sessions(query_embedding,
                                k: int = 3,
                                min_similarity: float = 0.55,
                                exclude_session_ids: set[str] | None = None) -> list[dict]:
    """Return top-k corpus entries whose first_user_text is closest to the
    given query embedding (cosine sim, since vectors are L2-normalized).

    Each entry: {session_id, project_root, source_agent, similarity,
                 tool_calls}. Returns [] if the embedding index is not
    available, the matrix is empty, or no candidate clears min_similarity.

    `exclude_session_ids`: skip any neighbor with a matching session_id.
    Lets a leave-one-out evaluation avoid the trivial self-match.
    """
    excluded = exclude_session_ids or set()
    if not _load_embedding_index():
        return []
    if _EMBED_MATRIX is None or _EMBED_META is None:
        return []
    try:
        import numpy as np  # type: ignore
    except ImportError:
        return []
    try:
        q = np.asarray(query_embedding, dtype=np.float32).reshape(-1)
        if q.shape[0] != _EMBED_MATRIX.shape[1]:
            return []
        sims = _EMBED_MATRIX @ q
        # Take a wider candidate slice so exclude_session_ids has somewhere
        # to consume; k matches won't survive after excluding the leave-out.
        candidate_slice = max(k * 3, k + len(excluded), 16)
        if sims.size <= candidate_slice:
            idxs = np.argsort(-sims)
        else:
            top = np.argpartition(-sims, candidate_slice)[:candidate_slice]
            idxs = top[np.argsort(-sims[top])]
    except Exception:
        return []
    entries = _EMBED_META.get("entries") or []
    out: list[dict] = []
    for i in idxs:
        sim = float(sims[int(i)])
        if sim < min_similarity:
            continue
        if int(i) >= len(entries):
            continue
        e = entries[int(i)]
        sid = e.get("session_id")
        if sid and sid in excluded:
            continue
        out.append({
            "session_id": sid,
            "project_root": e.get("project_root"),
            "source_agent": e.get("source_agent"),
            "similarity": sim,
            "tool_calls": e.get("tool_calls") or [],
            "intent_text_head": e.get("intent_text_head") or "",
        })
        if len(out) >= k:
            break
    return out


def load_local_overrides(project_root: str) -> dict:
    """Look for `.first_moves.json` at the project root; return its parsed
    contents or {} if none. Cached by mtime per project."""
    if not project_root:
        return {}
    for name in LOCAL_OVERRIDE_FILENAMES:
        candidate = Path(project_root) / name
        signature = _json_cache_signature(candidate)
        if signature is None:
            continue
        cache_key, cache_signature, raw = signature
        cached = _LOCAL_CACHE.get(cache_key)
        if cached and cached[0] == cache_signature:
            return cached[1]
        try:
            data = json.loads(raw.decode("utf-8")) or {}
        except Exception:
            return {}
        if not isinstance(data, dict):
            return {}
        _LOCAL_CACHE[cache_key] = (cache_signature, data)
        return data
    return {}


def load_index(index_path: Path | None = None) -> dict:
    """Load corpus index from disk; cached by mtime."""
    global _INDEX_CACHE, _INDEX_MTIME, _INDEX_CACHE_KEY
    p = Path(index_path or DEFAULT_INDEX_PATH)
    signature = _json_cache_signature(p)
    if signature is None:
        return {}
    cache_key, cache_signature, raw = signature
    if (
        _INDEX_CACHE is not None
        and _INDEX_CACHE_KEY == cache_key
        and _INDEX_MTIME == cache_signature
    ):
        return _INDEX_CACHE
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    _INDEX_CACHE = data
    _INDEX_MTIME = cache_signature
    _INDEX_CACHE_KEY = cache_key
    return data


def _project_key(project_root: str) -> str:
    return os.path.normcase(os.path.normpath(project_root)) if project_root else ""


def _project_key_equal(candidate: str, project_key: str) -> bool:
    if not candidate or not project_key:
        return False
    try:
        candidate_key = os.path.normcase(os.path.normpath(str(candidate)))
    except Exception:
        candidate_key = str(candidate)
    return candidate_key == project_key or candidate_key.lower() == project_key.lower()


def _project_top_reads(index: dict, project_root: str) -> list[dict]:
    if not project_root:
        return []
    shard = load_project_shard(project_root)
    shard_reads = shard.get("top_reads") if isinstance(shard, dict) else None
    if isinstance(shard_reads, list):
        return shard_reads
    key = _project_key(project_root)
    table = index.get("top_reads_per_project") or {}
    # Direct match first, then normalized equality for drive-case/slash drift.
    if key in table:
        return table[key]
    for k, v in table.items():
        if _project_key_equal(str(k), key):
            return v
    return []


def _project_cooccurrence(project_root: str) -> dict:
    shard = load_project_shard(project_root)
    cooccur = shard.get("cooccurrence") if isinstance(shard, dict) else None
    return cooccur if isinstance(cooccur, dict) else {}


def _merged_project_cooccurrence(project_root: str) -> dict:
    """Project shard entries override legacy entries, but missing keys fall back.

    Project shards are intentionally small. Treating them as a full replacement
    loses neighbor support for reads that came from current-structure routing
    rather than the shard's `top_reads` list.
    """
    legacy = load_cooccurrence()
    shard = _project_cooccurrence(project_root)
    if not shard:
        return legacy
    if not legacy:
        return shard
    merged = dict(legacy)
    merged.update(shard)
    return merged


def _topics_for_prompt(prompt: str) -> list[str]:
    tokens = set(_distinctive_tokens(prompt, limit=24))
    text = (prompt or "").lower().replace("-", "_")
    out = []
    for topic, keywords in TOPIC_KEYWORDS.items():
        if tokens & keywords or any(keyword in text for keyword in keywords):
            out.append(topic)
    return out


def _topic_top_reads(prompt: str, *, mode: str = "auto") -> list[dict]:
    if mode not in TOPIC_SHARD_MODES:
        mode = "auto"
    if mode == "off":
        return []
    rows: list[dict] = []
    seen: set[str] = set()
    for topic in _topics_for_prompt(prompt):
        shard = load_topic_shard(topic)
        for entry in shard.get("top_reads") or []:
            if not isinstance(entry, dict):
                continue
            path = entry.get("path")
            if not isinstance(path, str) or not path or path in seen:
                continue
            seen.add(path)
            row = dict(entry)
            row["topic"] = topic
            rows.append(row)
    rows.sort(key=lambda row: -float(row.get("count") or row.get("frequency") or 0.0))
    return rows


def _project_logic_overlay(overlay: dict, project_root: str) -> dict:
    if not overlay or not project_root:
        return {}
    key = _project_key(project_root)
    table = overlay.get("projects") or {}
    if not isinstance(table, dict):
        return {}
    if key in table and isinstance(table[key], dict):
        return table[key]
    for k, v in table.items():
        if not isinstance(v, dict):
            continue
        if _project_key_equal(str(k), key):
            return v
    return {}


def _overlay_fingerprint_matches(project_overlay: dict, project_root: str) -> bool | None:
    if not isinstance(project_overlay, dict):
        return None
    overlay_fingerprint = project_overlay.get("repo_fingerprint")
    overlay_head_fingerprint = project_overlay.get("repo_head_fingerprint")
    if not overlay_fingerprint and not overlay_head_fingerprint:
        return None
    try:
        if overlay_fingerprint:
            current_fingerprint = _repo_fingerprint(project_root)
            if current_fingerprint:
                return str(overlay_fingerprint) == current_fingerprint
        if overlay_head_fingerprint:
            current_head = _repo_head_fingerprint(project_root)
            if current_head:
                return str(overlay_head_fingerprint) == current_head
        return False
    except Exception:
        return None


def _safe_atom(text: str, prefix: str = "p") -> str:
    out = []
    for ch in text.lower():
        out.append(ch if ch.isalnum() else "_")
    atom = "".join(out).strip("_")
    if not atom or atom[0].isdigit():
        atom = f"{prefix}_{atom}"
    return atom[:96]


def _logic_tags_for_path(path: str) -> set[str]:
    lower = path.replace("\\", "/").lower()
    stem = Path(lower).stem.replace("-", "_")
    pieces = {
        token
        for chunk in lower.replace(".", "_").split("/")
        for token in chunk.replace("-", "_").split("_")
        if token
    }
    tags = set(pieces)
    for token in (
        "memory", "logic", "problog", "prolog", "bridge", "solver",
        "probability", "orchestration", "evidence", "fusion", "team",
        "hook", "hooks", "cache", "preflight", "test", "tests",
        "retrieval", "search", "ingestion", "backend", "graph", "mcp",
        "model", "tracing", "tool", "execution", "pipeline", "analysis",
        "report", "runner", "core", "security", "governor", "dab", "gui",
    ):
        if token in lower:
            tags.add(token)
    if "first_moves" in lower or "first-moves" in lower:
        tags.add("first_moves")
    if "move_predictor" in lower or "move-predictor" in lower:
        tags.add("move_predictor")
    if stem:
        tags.add(stem)
    if any(part in lower for part in ("/tests/", "/test_")):
        tags.add("test")
    if lower.endswith((".h", ".hpp", ".pyi")):
        tags.add("interface")
    if lower.endswith((".cpp", ".c", ".py")):
        tags.add("implementation")
    return tags


def _path_looks_like_test_surface(path: str) -> bool:
    lower = path.replace("\\", "/").lower()
    parts = [part for part in lower.split("/") if part]
    if any(part in {"tests", "test"} for part in parts):
        return True
    name = parts[-1] if parts else ""
    return name.startswith("test_") or name.endswith("_test.py") or name.endswith("_test.cpp")


def _logic_prompt_match(entry: dict, prompt_tokens: set[str]) -> int:
    raw_path = str(entry.get("path") or "").replace("\\", "/").lower()
    tags = {
        str(tag).lower().replace("-", "_")
        for tag in (entry.get("tags") or [])
        if isinstance(tag, str)
    }
    score = 0
    for token in prompt_tokens:
        token_norm = token.lower().replace("-", "_")
        if token_norm in tags:
            score += 2
        elif token_norm and token_norm in raw_path:
            score += 1
    if "backend" in tags and prompt_tokens & {
        "memory", "store", "storage", "retrieval", "retrieve", "search",
    }:
        score += 3
    return score


def _live_logic_candidate_entries(
    project_root: str,
    prompt: str,
    *,
    limit: int = 96,
    source_scan_limit: int = 350,
) -> list[dict]:
    counter: dict[str, float] = {}
    for entry in _project_top_reads(load_index(), project_root):
        path = entry.get("path") if isinstance(entry, dict) else None
        if isinstance(path, str) and path:
            counter[path] = max(counter.get(path, 0.0), float(entry.get("frequency") or 0.0) + 0.2)
    for entry in _topic_top_reads(prompt, mode="auto"):
        path = entry.get("path")
        if isinstance(path, str) and path and (
            not os.path.isabs(path) or _path_is_under_project(path, project_root)
        ):
            counter[path] = max(counter.get(path, 0.0), 0.35 + 0.01 * float(entry.get("count") or 0.0))
    try:
        files = list(_iter_source_files(
            project_root,
            max_files=max(0, int(source_scan_limit)),
            include_tests=True,
        ))
    except Exception:
        files = []
    prompt_tokens = set(_distinctive_tokens(prompt, limit=24))
    for path in files:
        real = _existing(str(path))
        if not real:
            continue
        tags = _logic_tags_for_path(real)
        if _path_looks_like_test_surface(real) and not (prompt_tokens & {"test", "tests", "coverage"}):
            continue
        score = 0.08
        if tags & prompt_tokens:
            score += 0.35
        path_norm = real.replace("\\", "/").lower().replace("-", "_")
        if any(token and token in path_norm for token in prompt_tokens):
            score += 0.28
        if tags & {"bridge", "logic", "prolog", "problog", "cache", "hook", "security", "governor", "dab", "gui"}:
            score += 0.18
        counter[real] = max(counter.get(real, 0.0), score)
    entries = []
    for path, base_score in counter.items():
        real = _existing_project_file(path, project_root)
        if not real:
            continue
        tags = sorted(_logic_tags_for_path(real))
        entries.append({
            "path": real,
            "score": max(0.0, min(1.0, base_score)),
            "tags": tags[:16],
            "reason": "live logic candidate facts",
        })
    entries.sort(key=lambda entry: (-_logic_prompt_match(entry, prompt_tokens), -float(entry.get("score") or 0.0)))
    return entries[:limit]


def _run_live_swi(entries: list[dict], timeout_ms: int) -> tuple[set[str], dict]:
    if os.environ.get("WIZARD_FIRST_MOVES_SWIPL", "").strip().lower() in {"0", "false", "no", "off"}:
        return set(), {"status": "disabled"}
    swipl = os.environ.get("WIZARD_FIRST_MOVES_SWIPL") or shutil.which("swipl")
    if not swipl:
        return set(), {"status": "unavailable"}
    atom_by_path: dict[str, str] = {}
    used: set[str] = set()
    facts: list[str] = []
    for i, entry in enumerate(entries):
        path = str(entry.get("path") or "")
        if not path:
            continue
        atom = _safe_atom(f"{i}_{path}")
        while atom in used:
            atom = f"{atom}_{i}"
        used.add(atom)
        atom_by_path[path] = atom
        facts.append(f"candidate({atom}).")
        facts.append(f"stem({atom}, {_safe_atom(Path(path).stem, 's')}).")
        for tag in entry.get("tags") or []:
            facts.append(f"tag({atom}, {_safe_atom(str(tag), 't')}).")
    preamble = r"""
:- discontiguous candidate/1.
:- discontiguous stem/2.
:- discontiguous tag/2.
"""
    rules = r"""
important(P) :- tag(P,bridge).
important(P) :- tag(P,logic).
important(P) :- tag(P,prolog).
important(P) :- tag(P,problog).
important(P) :- tag(P,cache).
important(P) :- tag(P,hook).
important(P) :- tag(P,security).
important(P) :- tag(P,governor).
important(P) :- tag(P,dab).
important(P) :- tag(P,gui).
companion(A,B) :- tag(A,interface), tag(B,implementation), stem(A,Stem), stem(B,Stem), A \= B.
selected(P) :- candidate(P), important(P).
selected(P) :- companion(_, P).
print_selected :- forall(selected(P), writeln(P)).
:- initialization(print_selected, main).
"""
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="first_moves_live_swi_") as tmp:
        model = Path(tmp) / "live.pl"
        model.write_text(preamble + "\n".join(facts) + "\n" + rules, encoding="utf-8")
        try:
            proc = subprocess.run(
                [swipl, "-q", "-f", "none", "-s", str(model)],
                capture_output=True,
                text=True,
                timeout=max(0.05, timeout_ms / 1000),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return set(), {
                "status": "timeout",
                "candidate_count": len(atom_by_path),
                "elapsed_ms": int((time.time() - started) * 1000),
            }
    reverse = {atom: path for path, atom in atom_by_path.items()}
    selected = {
        reverse[line.strip()]
        for line in proc.stdout.splitlines()
        if line.strip() in reverse
    }
    return selected, {
        "status": "ok" if proc.returncode == 0 else "error",
        "returncode": proc.returncode,
        "returncode_hex": f"{proc.returncode & 0xffffffff:08x}",
        "candidate_count": len(atom_by_path),
        "selected_count": len(selected),
        "elapsed_ms": int((time.time() - started) * 1000),
        "stderr": proc.stderr[:500],
    }


def _run_live_problog(entries: list[dict], timeout_ms: int) -> tuple[dict[str, float], dict]:
    if os.environ.get("WIZARD_FIRST_MOVES_PROBLOG", "").strip().lower() in {"0", "false", "no", "off"}:
        return {}, {"status": "disabled"}
    atom_by_path: dict[str, str] = {}
    used: set[str] = set()
    lines: list[str] = []
    for i, entry in enumerate(entries):
        path = str(entry.get("path") or "")
        if not path:
            continue
        atom = _safe_atom(f"{i}_{path}")
        while atom in used:
            atom = f"{atom}_{i}"
        used.add(atom)
        atom_by_path[path] = atom
        tags = set(entry.get("tags") or [])
        probs = [0.30]
        if tags & {"logic", "prolog", "problog", "bridge", "cache", "hook", "security", "governor", "dab", "gui"}:
            probs.append(0.68)
        if tags & {"implementation", "interface"}:
            probs.append(0.52)
        if "test" in tags:
            probs.append(0.22)
        for j, prob in enumerate(probs):
            lines.append(f"{prob:.2f}::signal({atom}, e_{j}).")
        lines.append(f"relevant({atom}) :- signal({atom}, _).")
        lines.append(f"query(relevant({atom})).")
    code = """
import json, sys
try:
    from problog import get_evaluatable
    from problog.program import PrologString
except Exception as exc:
    print(json.dumps({"__error__": str(exc)}))
    raise SystemExit(2)
model = sys.stdin.read()
result = get_evaluatable().create_from(PrologString(model)).evaluate()
print(json.dumps({str(k): float(v) for k, v in result.items()}))
"""
    started = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            input="\n".join(lines),
            capture_output=True,
            text=True,
            timeout=max(0.05, timeout_ms / 1000),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {}, {
            "status": "timeout",
            "candidate_count": len(atom_by_path),
            "elapsed_ms": int((time.time() - started) * 1000),
        }
    if proc.returncode != 0:
        return {}, {
            "status": "unavailable" if proc.returncode == 2 else "error",
            "returncode": proc.returncode,
            "returncode_hex": f"{proc.returncode & 0xffffffff:08x}",
            "candidate_count": len(atom_by_path),
            "elapsed_ms": int((time.time() - started) * 1000),
            "stderr": proc.stderr[:500],
        }
    try:
        raw = json.loads(proc.stdout)
    except Exception:
        raw = {}
    reverse = {atom: path for path, atom in atom_by_path.items()}
    scores: dict[str, float] = {}
    for key, score in raw.items():
        atom = str(key)
        if atom.startswith("relevant(") and atom.endswith(")"):
            atom = atom[len("relevant("):-1]
        if atom in reverse:
            scores[reverse[atom]] = float(score)
    return scores, {
        "status": "ok",
        "candidate_count": len(atom_by_path),
        "score_count": len(scores),
        "elapsed_ms": int((time.time() - started) * 1000),
    }


def _read_replacement_value(move: Move) -> float:
    """Higher means more specific/useful when choosing what not to evict."""
    reason = str(move.reason or "")
    if reason == "current first_moves predictor core":
        return 160.0
    if reason.startswith("current first_moves"):
        return 130.0
    if reason.startswith("filename/path score"):
        match = re.search(r"filename/path score\s+([0-9]+(?:\.[0-9]+)?)", reason)
        try:
            return 100.0 + float(match.group(1)) if match else 100.0
        except Exception:
            return 100.0
    if "companion implementation" in reason:
        return 85.0
    if "related first_moves" in reason:
        return 80.0
    if "adjacent backend" in reason or "test counterpart" in reason:
        return 70.0
    if "architecture notes" in reason:
        return 50.0
    return 0.0


def _add_or_replace_read(
    bundle: PredictionBundle,
    seen_paths: set[str],
    move: Move,
    *,
    preserve_baseline: bool = True,
) -> bool:
    path = move.payload.get("file_path")
    if not path:
        return False
    key = _path_key(path)
    if key in seen_paths:
        return False
    read_count = sum(1 for m in bundle.moves if m.kind == "read")
    if read_count < MAX_FILE_READS:
        bundle.moves.append(move)
        seen_paths.add(key)
        return True
    replacement: tuple[float, float, int] | None = None
    for i, existing_move in enumerate(bundle.moves):
        if existing_move.kind != "read":
            continue
        if preserve_baseline and str(existing_move.reason or "").startswith("project baseline"):
            continue
        if existing_move.confidence < move.confidence:
            candidate = (
                existing_move.confidence,
                _read_replacement_value(existing_move),
                -i,
            )
            if replacement is None or candidate < replacement:
                replacement = candidate
    if replacement is None:
        return False
    replace_idx = -replacement[2]
    old_path = bundle.moves[replace_idx].payload.get("file_path")
    if old_path:
        seen_paths.discard(_path_key(old_path))
    bundle.moves[replace_idx] = move
    seen_paths.add(key)
    return True


def _bundle_read_paths(bundle: PredictionBundle) -> list[str]:
    return [
        str(m.payload.get("file_path") or "")
        for m in bundle.moves
        if m.kind == "read" and m.payload.get("file_path")
    ]


def _add_backend_sibling_reads(
    bundle: PredictionBundle,
    seen_paths: set[str],
    source_files: list[Path],
    prompt_tokens: list[str],
) -> int:
    """Add adjacent backend implementations once one backend file wins.

    Store/retrieval prompts usually need both the abstract backend contract and
    the currently dominant concrete backend. This is intentionally directory
    local so it does not turn `backend` into a repo-wide wildcard.
    """
    if not any(token in {
        "backend", "backends", "store", "storage", "retrieval", "retrieve",
        "memory", "search",
    } for token in prompt_tokens):
        return 0
    selected_dirs = {
        Path(path).parent
        for path in _bundle_read_paths(bundle)
        if "backends" in {part.lower() for part in Path(path).parts}
    }
    if not selected_dirs:
        return 0
    priority = {
        "base": 0,
        "chroma": 1,
        "sqlite": 2,
        "duckdb": 3,
        "memory": 4,
    }
    added = 0
    for directory in sorted(selected_dirs, key=lambda p: str(p).lower()):
        discovered: dict[str, Path] = {}
        for f in source_files:
            if f.parent == directory and f.suffix.lower() == ".py" and not f.name.startswith("__"):
                discovered.setdefault(f.stem.lower(), f)
        try:
            for f in directory.glob("*.py"):
                if f.is_file() and not f.name.startswith("__"):
                    discovered.setdefault(f.stem.lower(), f)
        except OSError:
            pass
        siblings = [
            f for stem, f in discovered.items()
            if stem in priority
        ]
        siblings.sort(key=lambda f: (priority.get(f.stem.lower(), 20), f.name.lower()))
        for sibling in siblings:
            if added >= 2:
                return added
            real = _existing(str(sibling))
            if not real or _path_key(real) in seen_paths:
                continue
            if _add_or_replace_read(
                bundle,
                seen_paths,
                Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=0.84,
                    reason="adjacent backend implementation for selected storage interface",
                ),
            ):
                added += 1
    return added


def _add_backend_contract_reads(
    bundle: PredictionBundle,
    seen_paths: set[str],
    project_root: str,
    prompt_tokens: list[str],
) -> int:
    """Add backend contract files even when current-structure routing is off."""
    if not any(token in {
        "backend", "backends", "store", "storage", "retrieval", "retrieve",
        "memory", "search",
    } for token in prompt_tokens):
        return 0
    try:
        source_files, _, _ = _cached_source_files(
            project_root,
            max_files=700,
            include_tests=False,
        )
    except Exception:
        return 0
    priority = {
        "base": 0,
        "chroma": 1,
        "duckdb": 2,
        "memory": 3,
        "sqlite": 4,
    }
    candidates: list[Path] = []
    for f in source_files:
        parts = {part.lower() for part in f.parts}
        if "backends" not in parts and "backend" not in parts:
            continue
        if f.stem.lower() in priority:
            candidates.append(f)
    candidates.sort(key=lambda f: (priority.get(f.stem.lower(), 20), f.name.lower()))
    added = 0
    for sibling in candidates:
        if added >= 2:
            break
        real = _existing(str(sibling))
        if not real or _path_key(real) in seen_paths:
            continue
        if _add_or_replace_read(
            bundle,
            seen_paths,
            Move(
                kind="read",
                payload={"file_path": real},
                confidence=0.82 if sibling.stem.lower() == "base" else 0.78,
                reason="backend contract surface for memory/retrieval prompt",
            ),
        ):
            added += 1
    return added


def _is_preferred_hook_impl(path: Path) -> bool:
    name = path.name.lower()
    stem = path.stem.lower()
    return name in {"hooks.py", "hook.py"} or stem.startswith("hook") or stem.endswith("_hook")


def _add_test_counterpart_reads(
    bundle: PredictionBundle,
    seen_paths: set[str],
    source_files: list[Path],
    prompt_tokens: list[str],
) -> int:
    if not any(token in {
        "coverage", "ctest", "pytest", "build", "ranking",
        "validation",
    } for token in prompt_tokens):
        return 0
    selected_stems = {
        Path(path).stem.lower()
        for path in _bundle_read_paths(bundle)
    }
    if not selected_stems:
        return 0
    scored: list[tuple[int, int, int, Path]] = []
    for f in source_files:
        parts = {part.lower() for part in f.parts}
        if "tests" not in parts and "test" not in parts and not f.name.startswith("test_"):
            continue
        stem = f.stem.lower()
        stem_tokens = set(re.findall(r"[a-z0-9]+", stem))
        overlap = len(stem_tokens & set(prompt_tokens))
        for selected in selected_stems:
            selected_tokens = set(re.findall(r"[a-z0-9]+", selected))
            overlap = max(overlap, len(stem_tokens & selected_tokens))
        if overlap <= 0:
            continue
        try:
            size = f.stat().st_size
        except OSError:
            size = 1_000_000_000
        dir_rank = 0 if (parts & {"tests", "test"}) else 1
        suffix_rank = 0 if f.suffix.lower() in {".cpp", ".c", ".cc", ".cxx"} else 1
        scored.append((-overlap, dir_rank + suffix_rank, size, f))
    scored.sort(key=lambda item: (item[0], item[1], item[2], str(item[3]).lower()))
    added = 0
    for _neg_overlap, _rank, _size, f in scored[:3]:
        real = _existing(str(f))
        if not real or _path_key(real) in seen_paths:
            continue
        overlap = -_neg_overlap
        if _add_or_replace_read(
            bundle,
            seen_paths,
            Move(
                kind="read",
                payload={"file_path": real},
                confidence=0.82,
                reason="test counterpart for selected architecture file",
            ),
        ):
            added += 1
            if added >= 1:
                break
    return added


def _add_current_structure_pin(
    bundle: PredictionBundle,
    seen_paths: set[str],
    project_root: str,
    rel_path: str,
    *,
    confidence: float = 0.89,
    reason: str = "current repo architecture pinned entrypoint",
) -> bool:
    full = Path(project_root) / rel_path
    real = _existing(str(full))
    if not real:
        return False
    key = _path_key(real)
    if key in seen_paths:
        changed = False
        for move in bundle.moves:
            if move.kind != "read":
                continue
            if _path_key(move.payload.get("file_path") or "") != key:
                continue
            if move.confidence < confidence:
                move.confidence = confidence
                move.reason = reason
                changed = True
            break
        return changed
    return _add_or_replace_read(
        bundle,
        seen_paths,
        Move(
            kind="read",
            payload={"file_path": real},
            confidence=confidence,
            reason=reason,
        ),
    )


def _record_logic_advice_telemetry(
    project_root: str,
    advice: dict,
    *,
    accepted: int = 0,
) -> None:
    if not project_root:
        return
    try:
        try:
            from . import first_moves_db  # type: ignore
        except Exception:
            import first_moves_db  # type: ignore
        first_moves_db.record_logic_advice(
            project_root,
            mode=str(advice.get("mode") or ""),
            status=str(advice.get("status") or ""),
            elapsed_ms=advice.get("elapsed_ms"),
            candidates=len(advice.get("candidates") or []),
            accepted=accepted,
            sources=advice.get("sources") or [],
            timeout=_logic_advice_has_timeout(advice),
        )
    except Exception:
        pass


def _logic_advice_has_timeout(value) -> bool:
    if isinstance(value, dict):
        status = str(value.get("status") or "").lower()
        if "timeout" in status:
            return True
        return any(_logic_advice_has_timeout(child) for child in value.values())
    if isinstance(value, (list, tuple)):
        return any(_logic_advice_has_timeout(child) for child in value)
    return False


def _auto_live_quality_gate(project_root: str) -> dict:
    """Return whether `auto` should spend live-reasoner budget in this repo."""
    if os.environ.get("WIZARD_FIRST_MOVES_AUTO_LIVE_TELEMETRY_GATE", "").strip().lower() in {
        "0", "false", "no", "off",
    }:
        return {"status": "disabled"}
    try:
        min_observed = int(os.environ.get(
            "WIZARD_FIRST_MOVES_AUTO_LIVE_MIN_OBS",
            str(AUTO_LIVE_MIN_OBSERVATIONS),
        ))
    except Exception:
        min_observed = AUTO_LIVE_MIN_OBSERVATIONS
    try:
        min_hit_rate = float(os.environ.get(
            "WIZARD_FIRST_MOVES_AUTO_LIVE_MIN_HIT_RATE",
            str(AUTO_LIVE_MIN_HIT_RATE),
        ))
    except Exception:
        min_hit_rate = AUTO_LIVE_MIN_HIT_RATE
    try:
        lookback_days = int(os.environ.get(
            "WIZARD_FIRST_MOVES_AUTO_LIVE_LOOKBACK_DAYS",
            str(AUTO_LIVE_LOOKBACK_DAYS),
        ))
    except Exception:
        lookback_days = AUTO_LIVE_LOOKBACK_DAYS
    min_observed = max(0, min_observed)
    min_hit_rate = max(0.0, min(1.0, min_hit_rate))
    lookback_days = max(0, lookback_days)
    try:
        try:
            from . import first_moves_db  # type: ignore
        except Exception:
            import first_moves_db  # type: ignore
        quality = first_moves_db.logic_prefetch_quality(
            project_root,
            days=lookback_days if lookback_days else None,
        )
    except Exception:
        return {"status": "unknown"}
    observed = int(quality.get("live_logic_prefetch_observed") or 0)
    hits = int(quality.get("live_logic_prefetch_hits") or 0)
    hit_rate = float(quality.get("live_logic_prefetch_hit_rate") or 0.0)
    gate = {
        "status": "ok",
        "observed": observed,
        "hits": hits,
        "hit_rate": hit_rate,
        "min_observed": min_observed,
        "min_hit_rate": min_hit_rate,
        "lookback_days": lookback_days if lookback_days else None,
    }
    if observed >= min_observed and hit_rate < min_hit_rate:
        gate["status"] = "suppressed_low_hit_rate"
    return gate


def _has_usable_logic_candidate(
    entries: Iterable[dict],
    project_root: str,
    prompt_tokens: set[str],
    existing_paths: set[str],
    min_score: float,
) -> bool:
    for entry in entries:
        try:
            score = max(0.0, min(1.0, float(entry.get("score") or 0.0)))
        except Exception:
            continue
        if score < min_score:
            continue
        if prompt_tokens and _logic_prompt_match(entry, prompt_tokens) <= 0:
            continue
        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            continue
        full = raw_path if os.path.isabs(raw_path) else os.path.join(project_root, raw_path)
        real = _existing(full)
        if (
            real
            and _path_is_under_project(real, project_root)
            and _path_key(real) not in existing_paths
        ):
            return True
    return False


_AUTO_LIVE_REASONER_TOKENS = {
    "prolog", "problog", "swi", "swipl", "solver", "solvers",
    "reasoner", "reasoners", "reasoning", "probability",
}
_AUTO_LIVE_PROBLOG_TOKENS = {
    "problog", "probability", "probabilities", "probabilistic",
}
_AUTO_LIVE_PROBLOG_MAX_CANDIDATES = 8
_AUTO_LIVE_PROBLOG_MIN_TIMEOUT_MS = 2500


def _auto_live_existing_reads_allow_live(
    existing_count: int,
    prompt_tokens: set[str],
    auto_topics: Iterable[str],
) -> bool:
    if existing_count < 3:
        return True
    topics = set(auto_topics)
    if "logic" not in topics:
        return False
    if prompt_tokens & _AUTO_LIVE_REASONER_TOKENS:
        return True
    return {"logic", "bridge"} <= prompt_tokens


def _auto_live_prefers_problog(prompt_tokens: set[str]) -> bool:
    return bool(prompt_tokens & _AUTO_LIVE_PROBLOG_TOKENS)


def logic_advice(
    project_root: str,
    prompt: str,
    *,
    existing_read_paths: Iterable[str] = (),
    logic_overlay_path: Path | None = None,
    logic_mode: str = "cached",
    max_additions: int = 1,
    min_score: float = DEFAULT_LOGIC_OVERLAY_MIN_SCORE,
    started_at: float | None = None,
    timeout_ms: int = DEFAULT_LOGIC_TIMEOUT_MS,
) -> dict:
    """Return logic advice from cached overlay and optional live reasoners."""
    start = started_at or time.time()
    mode = logic_mode if logic_mode in LOGIC_MODES else "cached"
    if not project_root:
        return {"status": "no_project", "candidates": []}
    existing = {_path_key(path) for path in existing_read_paths if path}
    prompt_tokens = set(_distinctive_tokens(prompt, limit=16))
    sources: list[str] = []
    logic_status: dict = {"mode": mode}
    entries: list[dict] = []
    overlay_status = "skipped"
    if mode in {"cached", "live_bounded", "live_relaxed", "auto"}:
        overlay = load_logic_overlay(logic_overlay_path)
        project_overlay = _project_logic_overlay(overlay, project_root)
        if not project_overlay:
            overlay_status = "no_overlay"
        else:
            fingerprint_matches = _overlay_fingerprint_matches(project_overlay, project_root)
            if fingerprint_matches is False:
                overlay_status = "stale_fingerprint"
            else:
                overlay_status = "ok"
                raw_entries = project_overlay.get("path_priors") or []
                if isinstance(raw_entries, dict):
                    entries.extend(
                        {"path": path, **value, "source_layer": "cached_overlay"}
                        if isinstance(value, dict)
                        else {"path": path, "score": value, "source_layer": "cached_overlay"}
                        for path, value in raw_entries.items()
                    )
                elif isinstance(raw_entries, list):
                    for entry in raw_entries:
                        if isinstance(entry, dict):
                            row = dict(entry)
                            row["source_layer"] = "cached_overlay"
                            entries.append(row)
                sources.append("cached_overlay")
    live_status = None
    auto_topics = _topics_for_prompt(prompt) if mode == "auto" else []
    cached_overlay_has_candidate = (
        mode == "auto"
        and overlay_status == "ok"
        and _has_usable_logic_candidate(
            entries, project_root, prompt_tokens, existing, min_score,
        )
    )
    auto_live_eligible = (
        mode == "auto"
        and timeout_ms >= 1000
        and bool(auto_topics)
        and _auto_live_existing_reads_allow_live(len(existing), prompt_tokens, auto_topics)
        and not cached_overlay_has_candidate
    )
    auto_live_gate = _auto_live_quality_gate(project_root) if auto_live_eligible else None
    auto_live_suppressed = (
        isinstance(auto_live_gate, dict)
        and auto_live_gate.get("status") == "suppressed_low_hit_rate"
    )
    should_try_live = mode in {"live_bounded", "live_relaxed"} or (
        auto_live_eligible
        and not auto_live_suppressed
    )
    effective_timeout_ms = timeout_ms
    if (
        should_try_live
        and mode == "auto"
        and _auto_live_prefers_problog(prompt_tokens)
    ):
        effective_timeout_ms = max(effective_timeout_ms, _AUTO_LIVE_PROBLOG_MIN_TIMEOUT_MS)
    if should_try_live:
        remaining_ms = max(50, int(effective_timeout_ms - (time.time() - start) * 1000))
        live_entries = _live_logic_candidate_entries(project_root, prompt)
        if not live_entries:
            swi_selected, swi_status = set(), {
                "status": "no_candidates",
                "candidate_count": 0,
                "budget_ms": 0,
            }
            problog_scores, problog_status = {}, {
                "status": "no_candidates",
                "candidate_count": 0,
                "budget_ms": 0,
            }
        elif remaining_ms < 150:
            swi_selected, swi_status = set(), {
                "status": "skipped_budget",
                "candidate_count": len(live_entries),
                "budget_ms": remaining_ms,
            }
            problog_scores, problog_status = {}, {
                "status": "skipped_budget",
                "candidate_count": len(live_entries),
                "budget_ms": remaining_ms,
            }
        else:
            reserve_problog_budget = (
                mode in {"auto", "live_bounded"}
                and _auto_live_prefers_problog(prompt_tokens)
                and remaining_ms >= 800
            )
            if mode == "live_relaxed":
                swi_budget = max(150, min(2000, remaining_ms // 2))
            elif reserve_problog_budget:
                swi_budget = max(150, min(450, remaining_ms - 650))
            else:
                swi_budget = max(150, min(650, remaining_ms))
            swi_selected, swi_status = _run_live_swi(live_entries, swi_budget)
            remaining_after_swi = max(0, int(effective_timeout_ms - (time.time() - start) * 1000))
            run_problog = (
                mode == "live_relaxed" and remaining_after_swi >= 300
            ) or (
                reserve_problog_budget and remaining_after_swi >= 300
            ) or (
                mode in {"live_bounded", "auto"} and remaining_after_swi >= 1500
            )
            if run_problog:
                problog_entries = live_entries
                if reserve_problog_budget:
                    problog_entries = live_entries[:_AUTO_LIVE_PROBLOG_MAX_CANDIDATES]
                if mode == "live_relaxed":
                    problog_budget = max(300, min(3000, remaining_after_swi))
                elif reserve_problog_budget:
                    problog_budget = max(300, min(1500, remaining_after_swi))
                else:
                    problog_budget = max(500, min(1500, remaining_after_swi))
                problog_scores, problog_status = _run_live_problog(problog_entries, problog_budget)
            else:
                problog_scores, problog_status = {}, {
                    "status": "skipped_budget",
                    "candidate_count": len(live_entries),
                    "budget_ms": remaining_after_swi,
                }
        live_status = {"swi": swi_status, "problog": problog_status}
        if effective_timeout_ms != timeout_ms:
            live_status["effective_timeout_ms"] = effective_timeout_ms
        for entry in live_entries:
            path = str(entry.get("path") or "")
            if not path:
                continue
            score = float(entry.get("score") or 0.0)
            reasons = ["live logic facts"]
            source_layer = "live_logic"
            if path in swi_selected:
                score += 0.45
                reasons.append("SWI-Prolog selected")
                source_layer = "live_swi"
            if path in problog_scores:
                prob = problog_scores[path]
                if prob >= 0.55:
                    score += 0.35 * prob
                    reasons.append(f"ProbLog p={prob:.2f}")
                    source_layer = "live_problog" if source_layer == "live_logic" else "live_swi_problog"
            if score < min_score:
                continue
            row = dict(entry)
            row["score"] = min(1.0, score)
            row["reason"] = "; ".join(reasons)
            row["source_layer"] = source_layer
            entries.append(row)
        sources.append("live_logic")
    if not entries:
        status = (
            "auto_live_suppressed"
            if auto_live_suppressed
            else overlay_status if overlay_status in {"no_overlay", "stale_fingerprint"}
            else "no_candidates"
        )
        return {
            "status": status,
            "mode": mode,
            "candidates": [],
            "overlay_status": overlay_status,
            "live_status": live_status,
            "auto_live_gate": auto_live_gate,
            "effective_timeout_ms": effective_timeout_ms,
            "elapsed_ms": int((time.time() - start) * 1000),
        }
    out = []
    for entry in sorted(entries, key=lambda e: (-_logic_prompt_match(e, prompt_tokens), -float(e.get("score") or 0.0))):
        if len(out) >= max(0, int(max_additions)):
            break
        try:
            score = max(0.0, min(1.0, float(entry.get("score") or 0.0)))
        except Exception:
            continue
        if score < min_score:
            continue
        if prompt_tokens and _logic_prompt_match(entry, prompt_tokens) <= 0:
            continue
        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            continue
        full = raw_path if os.path.isabs(raw_path) else os.path.join(project_root, raw_path)
        real = _existing(full)
        if not real or not _path_is_under_project(real, project_root) or _path_key(real) in existing:
            continue
        out.append({
            "path": real,
            "score": score,
            "reason": entry.get("reason") or "cached logic overlay advice",
            "tags": entry.get("tags") or [],
            "prompt_match": _logic_prompt_match(entry, prompt_tokens),
            "source_layer": entry.get("source_layer") or "cached_overlay",
        })
        existing.add(_path_key(real))
    return {
        "status": "ok" if out else "no_candidates",
        "mode": mode,
        "sources": sources,
        "candidates": out,
        "overlay_status": overlay_status,
        "live_status": live_status,
        "auto_live_gate": auto_live_gate,
        "effective_timeout_ms": effective_timeout_ms,
        "elapsed_ms": int((time.time() - start) * 1000),
    }


# --- main entry --------------------------------------------------------------

def predict(
    project_root: str,
    first_user_message: str,
    *,
    index_path: Path | None = None,
    logic_overlay_path: Path | None = None,
    max_moves: int = MAX_FILE_READS + MAX_SEARCH_HINTS + MAX_BASH_HINTS,
    query_embedding=None,
    embedding_k: int = 3,
    exclude_session_ids: set[str] | None = None,
    use_current_structure: bool = True,
    use_logic_overlay: bool = False,
    logic_mode: str = "off",
    logic_timeout_ms: int = DEFAULT_LOGIC_TIMEOUT_MS,
    topic_shards: str = "auto",
    logic_overlay_min_score: float = DEFAULT_LOGIC_OVERLAY_MIN_SCORE,
    logic_overlay_max_additions: int = 1,
) -> PredictionBundle:
    """Return predicted moves for this session opening.

    The caller (the hook) decides which subset to actually execute; this
    function is pure and deterministic so unit tests can assert exactly.
    """
    bundle = PredictionBundle(intent=classify_intent(first_user_message))
    if use_logic_overlay and logic_mode == "off":
        logic_mode = "cached"
    if logic_mode not in LOGIC_MODES:
        logic_mode = "off"
    if topic_shards not in TOPIC_SHARD_MODES:
        topic_shards = "auto"
    seen_paths: set[str] = set()
    local = load_local_overrides(project_root)
    # Resolve relative path mentions (e.g. "docs/wizard") against project_root
    # so they get the same first-class treatment as absolute paths.
    mentioned_paths = extract_paths(first_user_message, project_root=project_root)

    # 0. Per-repo overrides (.first_moves.json) - strongest signal because
    # the project owner declared them. Applies BEFORE everything else so
    # they appear at the top of the bundle.
    if local:
        excludes = {os.path.normcase(os.path.normpath(e))
                    for e in (local.get("exclude_paths") or []) if isinstance(e, str)}
        intent_block = (local.get("intent_overrides") or {}).get(bundle.intent) or {}
        always_read = list(local.get("always_read") or [])
        always_read.extend(intent_block.get("always_read") or [])
        for entry in always_read:
            if not isinstance(entry, str):
                continue
            full = entry if os.path.isabs(entry) else os.path.join(project_root, entry)
            if os.path.normcase(os.path.normpath(full)) in excludes:
                continue
            real = _existing(full)
            if real and _path_key(real) not in seen_paths:
                seen_paths.add(_path_key(real))
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=0.97,
                    reason=f"declared in {LOCAL_OVERRIDE_FILENAMES[0]} (always_read)",
                ))
        bundle.notes.append(
            f"loaded local overrides from {LOCAL_OVERRIDE_FILENAMES[0]}"
        )

    # 1. Explicit path mentions in the user message - highest precision.
    for p in mentioned_paths:
        # If the user mentions a directory, queue Glob + read its README/CLAUDE.md
        # If they mention a file, just queue a Read.
        try:
            is_dir = Path(p).is_dir()
        except OSError:
            is_dir = False
        if is_dir:
            bundle.moves.append(Move(
                kind="glob",
                payload={"pattern": "**/*.md", "path": p},
                confidence=0.85,
                reason=f"user mentioned directory {p}",
            ))
            for fname in ("README.md", "CLAUDE.md", "AGENTS.md"):
                fpath = os.path.join(p, fname)
                real = _existing(fpath)
                if real and _path_key(real) not in seen_paths:
                    seen_paths.add(_path_key(real))
                    bundle.moves.append(Move(
                        kind="read",
                        payload={"file_path": real},
                        confidence=0.80,
                        reason=f"baseline of mentioned dir {p}",
                    ))
        else:
            real = _existing(p)
            if real and _path_key(real) not in seen_paths:
                seen_paths.add(_path_key(real))
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=0.90,
                    reason="user mentioned this exact file",
                ))

    # 2. Project baseline files (CLAUDE.md, README.md, etc.) at the project root.
    if project_root:
        for fname in PROJECT_BASELINE_FILES:
            fpath = os.path.join(project_root, fname)
            real = _existing(fpath)
            if real and _path_key(real) not in seen_paths:
                seen_paths.add(_path_key(real))
                conf = 0.95 if fname in ("CLAUDE.md", "AGENTS.md") else 0.6
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=conf,
                    reason=f"project baseline ({fname})",
                ))

    prompt_tokens_for_current = set(_distinctive_tokens(first_user_message, limit=16))
    if (
        use_current_structure
        and project_root
        and _should_promote_changed_sources(bundle.intent, prompt_tokens_for_current)
    ):
        changed_added = 0
        for real, status in _git_changed_source_files(
            project_root,
            prompt_tokens=prompt_tokens_for_current,
            include_unmatched=_allow_unmatched_changed_sources(
                bundle.intent,
                prompt_tokens_for_current,
            ),
            limit=3,
        ):
            if _add_or_replace_read(
                bundle,
                seen_paths,
                Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=0.87,
                    reason=f"currently changed repo source ({status})",
                ),
            ):
                changed_added += 1
        if changed_added:
            bundle.notes.append(f"changed sources: {changed_added} candidate(s)")

    # 2a. Root docs often contain the freshest architecture map after a
    # refactor. Add a few existing files explicitly named there before broad
    # filename scoring, while keeping declared baseline files pinned first.
    if (
        use_current_structure
        and project_root
        and (
            bundle.intent in {"explore", "research", "explain", "audit", "review"}
            or is_repo_readonly_prompt(first_user_message, project_root=project_root)
        )
    ):
        for real, doc_name in _doc_mentioned_project_files(project_root, limit=4):
            _add_or_replace_read(
                bundle,
                seen_paths,
                Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=0.78,
                    reason=f"mentioned in {doc_name} architecture notes",
                ),
            )

    # 2b. Filename-concept routing. If the prompt names implementation
    # concepts that naturally map to filenames (`console shell`,
    # `agent_process`, `team workflow controller`), surface those files before
    # broad subsystem-directory routing can spend the small read budget.
    route_filename_concepts = bool(
        use_current_structure and project_root and _should_route_filename_concepts(
            first_user_message,
            bundle.intent,
            mentioned_paths,
            project_root,
        )
    )
    prompt_tokens_2a = _distinctive_tokens(first_user_message, limit=16)
    prompt_token_set = set(prompt_tokens_2a)
    if route_filename_concepts:
        if prompt_tokens_2a:
            source_matches: list[tuple[float, int, int, Path, list[str]]] = []
            source_files: list[Path] = []
            try:
                ext_order = {ext: i for i, ext in enumerate(SOURCE_EXTENSIONS)}
                include_tests = any(t in {"test", "tests", "coverage"} for t in prompt_tokens_2a)
                source_files, structure_fp, structure_cache_hit = _cached_source_files(
                    project_root,
                    max_files=2500,
                    include_tests=include_tests,
                )
                bundle.notes.append(
                    "current repo structure "
                    f"{'cache-hit' if structure_cache_hit else 'scanned'} "
                    f"(fingerprint={structure_fp[:12]})"
                )
                token_weights = _prompt_token_weights(prompt_tokens_2a, source_files)
                for f in source_files:
                    score, reasons = _filename_prompt_score_detail(
                        f, prompt_tokens_2a, token_weights, project_root,
                    )
                    if score < 2.2:
                        continue
                    try:
                        size = f.stat().st_size
                    except OSError:
                        continue
                    ext_rank = ext_order.get(f.suffix.lower(), len(ext_order))
                    source_matches.append((-score, ext_rank, size, f, reasons))
            except OSError:
                source_matches = []
            source_matches.sort(key=lambda item: (item[0], item[1], item[2]))
            stems_added: set[str] = set()
            for neg_score, _ext_rank, _size, f, reasons in source_matches:
                stem_key = f.stem.lower()
                if stem_key in stems_added:
                    continue
                real = _existing(str(f))
                if not real or _path_key(real) in seen_paths:
                    continue
                stems_added.add(stem_key)
                seen_paths.add(_path_key(real))
                score = -neg_score
                move = Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=min(0.86, 0.56 + 0.04 * score),
                    reason="filename/path score "
                           f"{score:.1f} ({'; '.join(reasons[:3])})",
                )
                read_count = sum(1 for m in bundle.moves if m.kind == "read")
                if read_count >= MAX_FILE_READS:
                    replacement: tuple[float, float, int] | None = None
                    for i, existing_move in enumerate(bundle.moves):
                        if existing_move.kind != "read":
                            continue
                        if str(existing_move.reason or "").startswith("project baseline"):
                            continue
                        if existing_move.confidence < move.confidence:
                            candidate = (
                                existing_move.confidence,
                                _read_replacement_value(existing_move),
                                -i,
                            )
                            if replacement is None or candidate < replacement:
                                replacement = candidate
                    if replacement is None:
                        seen_paths.discard(_path_key(real))
                        continue
                    replace_idx = -replacement[2]
                    old_path = bundle.moves[replace_idx].payload.get("file_path")
                    if old_path:
                        seen_paths.discard(_path_key(old_path))
                    bundle.moves[replace_idx] = move
                else:
                    bundle.moves.append(move)
                if f.suffix.lower() in {".h", ".hpp", ".pyi"} or "bridge" in stem_key:
                    companions = [
                        candidate for candidate in source_files
                        if candidate != f
                        and candidate.stem.lower() == stem_key
                        and candidate.suffix.lower() in {".cpp", ".c", ".py"}
                    ]
                    companions.sort(key=lambda p: (
                        0 if any(part in {"src", "source"} for part in p.parts) else 1,
                        0 if any(part == "tools" for part in p.parts) else 1,
                        p.suffix.lower(),
                    ))
                    for companion in companions[:2]:
                        companion_real = _existing(str(companion))
                        if not companion_real or _path_key(companion_real) in seen_paths:
                            continue
                        _add_or_replace_read(
                            bundle,
                            seen_paths,
                            Move(
                                kind="read",
                                payload={"file_path": companion_real},
                                confidence=0.84 if "bridge" in stem_key else 0.73,
                                reason="companion implementation/helper for selected interface",
                            ),
                        )
            related_prompt = any(
                token in {
                    "first_moves", "first_steps", "preflight",
                    "hook", "hooks", "test", "tests", "explore",
                }
                for token in prompt_tokens_2a
            )
            if related_prompt and source_files:
                read_stems = {
                    Path(m.payload.get("file_path", "")).stem.lower()
                    for m in bundle.moves
                    if m.kind == "read" and m.payload.get("file_path")
                }
                related_stems: set[str] = set()
                for group in _RELATED_STEM_GROUPS:
                    if read_stems & group:
                        related_stems.update(group)
                related_candidates = [
                    f for f in source_files
                    if f.stem.lower() in related_stems and f.stem.lower() not in read_stems
                ]
                def _candidate_size(path: Path) -> int:
                    try:
                        return path.stat().st_size
                    except OSError:
                        return 1_000_000_000

                related_candidates.sort(key=lambda f: (
                    -_source_quality_adjustment(f, prompt_tokens_2a),
                    f.suffix.lower() not in {".h", ".hpp", ".pyi", ".py"},
                    _candidate_size(f),
                ))
                related_added = 0
                for f in related_candidates:
                    if related_added >= 4:
                        break
                    real = _existing(str(f))
                    if not real or _path_key(real) in seen_paths:
                        continue
                    if _add_or_replace_read(
                        bundle,
                        seen_paths,
                        Move(
                            kind="read",
                            payload={"file_path": real},
                            confidence=(
                                0.88 if f.stem.lower() == "ab_test_first_moves" else 0.80
                            ),
                            reason="related first_moves/preflight source neighbor",
                        ),
                    ):
                        read_stems.add(f.stem.lower())
                        related_added += 1

            _add_backend_sibling_reads(bundle, seen_paths, source_files, prompt_tokens_2a)
            _add_test_counterpart_reads(bundle, seen_paths, source_files, prompt_tokens_2a)
            prompt_token_set = set(prompt_tokens_2a)
            if prompt_token_set & {
                "analysis", "report", "generation", "pipeline", "build", "core",
            }:
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "folder_to_doc.py",
                    reason="current report-generation CLI entrypoint",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "analysis_engine.py",
                    reason="current repo Python orchestration entrypoint",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "c_core_runtime.py",
                    reason="current repo Python/C runtime bridge",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "report_sections.py",
                    reason="current report-section generation entrypoint",
                )
            if prompt_token_set & {
                "memory", "store", "storage", "ingestion", "ingest",
                "retrieval", "retrieve", "search", "hooks", "hook",
                "plugins", "plugin",
            }:
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "mempalace/mcp_server.py",
                    reason="current memory MCP server entrypoint",
                )
            if _has_cache_or_token_context(prompt_token_set, first_user_message):
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/mcp/tool_cache.py",
                    confidence=0.93,
                    reason="current operation-cache core",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/mcp/hooks/codex_cache_bridge.py",
                    confidence=0.90,
                    reason="current Codex cache bridge",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/mcp/hooks/pretool_cache_hook.py",
                    confidence=0.88,
                    reason="current Claude pretool cache hook",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/mcp/codex_workflow_audit.py",
                    confidence=0.89,
                    reason="current cache hotspot/miss audit helper",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/mcp/wizard_mcp_report_tools.py",
                    confidence=0.88,
                    reason="current cache report tool helper",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/mcp/wizard_mcp_server.py",
                    confidence=0.87,
                    reason="current cache MCP tool wrapper",
                )
                if prompt_token_set & {"token", "tokens", "token_usage", "benchmark"}:
                    _add_current_structure_pin(
                        bundle,
                        seen_paths,
                        project_root,
                        "scripts/benchmark_codex_token_usage.py",
                        confidence=0.84,
                        reason="current Codex token benchmark harness",
                    )
                if prompt_token_set & {
                    "token", "tokens", "token_usage", "digest", "digests",
                    "distill", "distillation", "output_digest", "stdout",
                    "stderr", "log", "logs",
                }:
                    _add_current_structure_pin(
                        bundle,
                        seen_paths,
                        project_root,
                        "scripts/run_with_digest.py",
                        confidence=0.85,
                        reason="current compact command-output digest helper",
                    )
            if prompt_token_set & {
                "sdk", "architecture", "agent", "agents", "runner", "run",
                "execution", "tool", "tools",
            }:
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/agents/run.py",
                    reason="current SDK runner entrypoint",
                )
            if "first_moves" in prompt_token_set:
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/mcp/move_predictor.py",
                    confidence=0.93,
                    reason="current first_moves predictor core",
                )
                if prompt_token_set & {"hook", "hooks"}:
                    _add_current_structure_pin(
                        bundle,
                        seen_paths,
                        project_root,
                        "src/mcp/hooks/first_moves_hook.py",
                        confidence=0.91,
                        reason="current first_moves hook dispatcher",
                    )
                    _add_current_structure_pin(
                        bundle,
                        seen_paths,
                        project_root,
                        "src/mcp/hooks/first_moves_hit_tracker_hook.py",
                        confidence=0.90,
                        reason="current first_moves feedback hook",
                    )
                if prompt_token_set & {"codex", "preflight"}:
                    _add_current_structure_pin(
                        bundle,
                        seen_paths,
                        project_root,
                        "src/mcp/codex_preflight.py",
                        confidence=0.90,
                        reason="current first_moves Codex preflight",
                    )
                if prompt_token_set & {
                    "cache", "freshness", "refresh", "overlay", "logic",
                    "prolog", "problog",
                }:
                    _add_current_structure_pin(
                        bundle,
                        seen_paths,
                        project_root,
                        "src/mcp/session_start_hook.py",
                        confidence=0.88,
                        reason="current first_moves refresh hook",
                    )
                if prompt_token_set & {
                    "first_moves_predict", "mcp", "schema", "tool", "tools",
                    "server", "wizard", "codex",
                }:
                    _add_current_structure_pin(
                        bundle,
                        seen_paths,
                        project_root,
                        "src/mcp/wizard_mcp_server.py",
                        confidence=0.87,
                        reason="current first_moves MCP tool wrapper",
                    )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "src/mcp/first_moves_db.py",
                    reason="current first_moves feedback/cache store",
                )
                _add_current_structure_pin(
                    bundle,
                    seen_paths,
                    project_root,
                    "tests/test_first_moves.py",
                    reason="current first_moves regression tests",
                )

    prompt_tokens_2b = _distinctive_tokens(first_user_message, limit=8)
    compound_topical_cues = prompt_token_set & {
        "managed", "agent", "agents", "skill", "skills",
        "tool", "tools", "pattern", "patterns", "cookbook", "cookbooks",
    }

    # 2b. Compound topical-directory routing. Repos like cookbook/pattern
    # trees often encode their main surfaces in compound directory names such
    # as `managed_agents`, `tool_use`, or `patterns/agents`. Surface the
    # relevant README/config plus one likely source file before the generic
    # substring router spends the budget.
    if (use_current_structure and project_root
            and compound_topical_cues
            and (bundle.intent in {"explore", "research", "explain", "audit"} or route_filename_concepts)):
        topical_roots: list[Path] = []
        try:
            root_path = Path(project_root)
            for child in root_path.iterdir():
                if not child.is_dir():
                    continue
                topical_roots.append(child)
                try:
                    for grand in child.iterdir():
                        if grand.is_dir():
                            topical_roots.append(grand)
                except OSError:
                    continue
        except OSError:
            topical_roots = []

        special_topical_dirs: list[Path] = []
        if prompt_token_set & {"managed", "agent", "agents"}:
            for rel_dir in (("managed_agents",), ("patterns", "agents")):
                candidate = root_path.joinpath(*rel_dir)
                if candidate.is_dir():
                    special_topical_dirs.append(candidate)
        if prompt_token_set & {"skill", "skills"}:
            candidate = root_path / "skills"
            if candidate.is_dir():
                special_topical_dirs.append(candidate)
        if prompt_token_set & {"tool", "tools"}:
            candidate = root_path / "tool_use"
            if candidate.is_dir():
                special_topical_dirs.append(candidate)
        for candidate in special_topical_dirs:
            topical_roots.append(candidate)

        def _norm_dir_name(path: Path) -> str:
            try:
                rel = path.relative_to(project_root)
            except Exception:
                rel = path
            return re.sub(r"[^a-z0-9]+", "", rel.as_posix().lower())

        def _norm_token(token: str) -> str:
            return re.sub(r"[^a-z0-9]+", "", token.lower().rstrip("s"))

        topical_scored: list[tuple[int, Path]] = []
        for candidate_dir in topical_roots:
            dir_norm = _norm_dir_name(candidate_dir)
            if not dir_norm:
                continue
            score = 0
            for token in prompt_tokens_2b:
                token_norm = _norm_token(token)
                if not token_norm:
                    continue
                if token_norm in dir_norm or dir_norm in token_norm:
                    score += 2
                    if token_norm in {"managed", "agent", "pattern", "skill", "tool"}:
                        score += 1
            for doc_name in _SUBSYSTEM_DOC_FILENAMES:
                if (candidate_dir / doc_name).is_file():
                    score += 1
            if score:
                topical_scored.append((score, candidate_dir))
        topical_scored.sort(key=lambda kv: (-kv[0], kv[1].as_posix().lower()))

        topical_added = 0
        for score, candidate_dir in topical_scored[:4]:
            if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                break
            primary_files: list[Path] = []
            for doc_name in _SUBSYSTEM_DOC_FILENAMES:
                f = candidate_dir / doc_name
                if f.is_file():
                    primary_files.append(f)
            if not primary_files:
                source_pool: list[Path] = []
                try:
                    for ext in SOURCE_EXTENSIONS:
                        source_pool.extend(
                            f for f in candidate_dir.glob(f"*{ext}") if f.is_file()
                        )
                except OSError:
                    source_pool = []
                source_pool.sort(key=lambda p: (p.stat().st_size if p.is_file() else 10**9, p.name.lower()))
                if source_pool:
                    primary_files.append(source_pool[0])
            rel_text = candidate_dir.relative_to(root_path).as_posix().lower()
            for preferred in ("utilities.py", "util.py", "skill_utils.py", "memory_tool.py"):
                preferred_path = candidate_dir / preferred
                if preferred_path.is_file() and preferred_path not in primary_files:
                    primary_files.append(preferred_path)
                    break
            if rel_text.endswith("managed_agents"):
                preferred_path = candidate_dir / "utilities.py"
                if preferred_path.is_file() and preferred_path not in primary_files:
                    primary_files.append(preferred_path)
            elif rel_text.endswith("patterns/agents"):
                preferred_path = candidate_dir / "util.py"
                if preferred_path.is_file() and preferred_path not in primary_files:
                    primary_files.append(preferred_path)
            elif rel_text.endswith("skills"):
                preferred_path = candidate_dir / "skill_utils.py"
                if preferred_path.is_file() and preferred_path not in primary_files:
                    primary_files.append(preferred_path)
            elif rel_text.endswith("tool_use"):
                preferred_path = candidate_dir / "memory_tool.py"
                if preferred_path.is_file() and preferred_path not in primary_files:
                    primary_files.append(preferred_path)
            for f in primary_files[:2]:
                real = _existing(str(f))
                if not real or _path_key(real) in seen_paths:
                    continue
                seen_paths.add(_path_key(real))
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=min(0.80, 0.58 + 0.04 * score),
                    reason=f"compound topical directory `{candidate_dir.name}` surface",
                ))
                topical_added += 1
                if topical_added >= 4 or sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                    break

    if project_root and prompt_token_set & {
        "backend", "backends", "store", "storage", "retrieval", "retrieve",
        "memory", "search",
    }:
        _add_backend_contract_reads(
            bundle,
            seen_paths,
            project_root,
            prompt_tokens_2a,
        )

    # 2c. Subsystem-directory routing (moved up from 3e because an explicit
    # prompt mention of a subsystem is a stronger signal than generic per-repo
    # frequency or co-occurrence). Looks for top-level subdirs matching
    # distinctive prompt tokens, surfaces source files whose filename matches
    # the most prompt tokens.
    if (use_current_structure and project_root
            and (bundle.intent in {"explore", "research", "explain", "audit"} or route_filename_concepts)):
        prompt_tokens_2b = _distinctive_tokens(first_user_message, limit=8)
        for token in prompt_tokens_2b:
            if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                break
            for parent_subdir in (".",) + _SUBSYS_PARENTS:
                candidate = None
                for token_variant in _token_dir_names(token):
                    probe = (
                        Path(project_root) / token_variant
                        if parent_subdir == "."
                        else Path(project_root) / parent_subdir / token_variant
                    )
                    if probe.is_dir():
                        candidate = probe
                        break
                if candidate is None:
                    continue
                if token in {"plugin", "plugins"} and candidate.name.lower() == "plugins":
                    continue
                source_files_2b: list[tuple[Path, int, int, int, int]] = []
                try:
                    for doc_name in _SUBSYSTEM_DOC_FILENAMES:
                        for f in candidate.rglob(doc_name):
                            if not f.is_file():
                                continue
                            try:
                                size = f.stat().st_size
                            except OSError:
                                continue
                            rel_depth = len(f.relative_to(candidate).parts)
                            rel_text = f.relative_to(candidate).as_posix().lower()
                            first_part = f.relative_to(candidate).parts[0].lower()
                            score = 0
                            for t in prompt_tokens_2b:
                                token_stem = t.rstrip("s")
                                token_hit = (
                                    t in f.name.lower()
                                    or t in rel_text
                                    or (token_stem and token_stem in f.name.lower())
                                    or (token_stem and token_stem in rel_text)
                                )
                                if token_hit:
                                    score += 1
                                    if t in _SUBSYSTEM_FOCUS_TOKENS:
                                        score += 1
                                    if t in first_part:
                                        score += 1
                                        if t in _SUBSYSTEM_FOCUS_TOKENS:
                                            score += 1
                            doc_rank = 0 if f.name.lower() == "readme.md" else 1
                            source_files_2b.append((f, doc_rank, rel_depth, -score, size))
                    for ext in SOURCE_EXTENSIONS:
                        for f in candidate.rglob(f"*{ext}"):
                            if not f.is_file():
                                continue
                            try:
                                size = f.stat().st_size
                            except OSError:
                                continue
                            rel_text = f.relative_to(candidate).as_posix().lower()
                            first_part = f.relative_to(candidate).parts[0].lower()
                            score = 0
                            for t in prompt_tokens_2b:
                                token_stem = t.rstrip("s")
                                token_hit = (
                                    t in f.name.lower()
                                    or t in rel_text
                                    or (token_stem and token_stem in f.name.lower())
                                    or (token_stem and token_stem in rel_text)
                                )
                                if token_hit:
                                    score += 1
                                    if t in _SUBSYSTEM_FOCUS_TOKENS:
                                        score += 1
                                    if t in first_part:
                                        score += 1
                                        if t in _SUBSYSTEM_FOCUS_TOKENS:
                                            score += 1
                            rel_depth = len(f.relative_to(candidate).parts)
                            readme_rank = 2 if f.name.lower().startswith("readme") else 3
                            source_files_2b.append(
                                (f, readme_rank, rel_depth, -score, size)
                            )
                            if len(source_files_2b) > 80:
                                break
                        if len(source_files_2b) > 80:
                            break
                except OSError:
                    continue
                source_files_2b.sort(key=lambda kv: (kv[1], kv[2], kv[3], kv[4]))
                added = 0
                for f, _readme_rank, _rel_depth, neg_score, _sz in source_files_2b:
                    real = _existing(str(f))
                    if not real or _path_key(real) in seen_paths:
                        continue
                    seen_paths.add(_path_key(real))
                    score = -neg_score
                    bundle.moves.append(Move(
                        kind="read",
                        payload={"file_path": real},
                        confidence=min(0.78, 0.55 + 0.06 * score),
                        reason=f"subsystem `{parent_subdir}/{token}` matches "
                               f"prompt; filename matches {score} prompt token(s)",
                    ))
                    added += 1
                    if added >= 5 or sum(
                        1 for m in bundle.moves if m.kind == "read"
                    ) >= MAX_FILE_READS:
                        break
                break  # only the first matching parent for this token

    # 2d. Plugin-ecosystem routing. Plugin-heavy repos benefit from a small
    # set of direct child docs/config files for the `plugins/` tree, even
    # when those child names do not exactly mirror prompt tokens.
    if (use_current_structure and project_root
            and prompt_token_set & {
                "plugin", "plugins", "hook", "hooks", "command",
                "commands", "skill", "skills",
            }):
        plugins_root = Path(project_root) / "plugins"
        if plugins_root.is_dir():
            plugin_children: list[tuple[int, Path]] = []
            plugins_readme = plugins_root / "README.md"
            if plugins_readme.is_file() and _path_key(plugins_readme) not in seen_paths:
                real = _existing(str(plugins_readme))
                if real and _path_key(real) not in seen_paths:
                    seen_paths.add(_path_key(real))
                    bundle.moves.append(Move(
                        kind="read",
                        payload={"file_path": real},
                        confidence=0.64,
                        reason="plugin ecosystem root README",
                    ))
            for child in plugins_root.iterdir():
                if not child.is_dir():
                    continue
                child_name = child.name.lower()
                child_score = 1 if (child / "README.md").is_file() else 0
                for token in prompt_tokens_2b:
                    token_stem = token.rstrip("s")
                    if (
                        token in child_name
                        or (token_stem and token_stem in child_name)
                    ):
                        child_score += 2
                        if token in _SUBSYSTEM_FOCUS_TOKENS:
                            child_score += 1
                if "security" in child_name:
                    child_score += 3
                if "review" in child_name or "toolkit" in child_name:
                    child_score += 5
                if "feature" in child_name:
                    child_score += 6
                if "plugin-dev" in child_name:
                    child_score += 5
                if "code" in child_name:
                    child_score += 2
                if "commit" in child_name:
                    child_score += 2
                if "agent" in child_name:
                    child_score += 1
                if "output-style" in child_name:
                    child_score -= 2
                if "wiggum" in child_name:
                    child_score -= 2
                if "ralph" in child_name:
                    child_score -= 2
                if (child / "hooks" / "hooks.json").is_file():
                    child_score += 2
                    if prompt_token_set & {"hook", "hooks"}:
                        child_score += 3
                if (child / "hooks").is_dir():
                    child_score += 1
                    if prompt_token_set & {"hook", "hooks"}:
                        child_score += 2
                if (child / "commands").is_dir():
                    child_score += 1
                    if prompt_token_set & {"command", "commands"}:
                        child_score += 2
                if (child / "skills").is_dir():
                    child_score += 1
                    if prompt_token_set & {"skill", "skills"}:
                        child_score += 2
                if child_score:
                    plugin_children.append((child_score, child))
            plugin_children.sort(key=lambda kv: (-kv[0], kv[1].name.lower()))
            plugin_children = plugin_children[:7]
            for child_score, child in plugin_children:
                if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                    break
                primary: Path | None = None
                hooks_dir = child / "hooks"
                commands_dir = child / "commands"
                skills_dir = child / "skills"
                readme = child / "README.md"
                if readme.is_file():
                    primary = readme
                hooks_json = child / "hooks" / "hooks.json"
                if primary is None and hooks_json.is_file():
                    primary = hooks_json
                if primary is None:
                    if hooks_dir.is_dir():
                        for f in sorted(hooks_dir.glob("*.py")):
                            if f.is_file() and f.name != "__init__.py":
                                primary = f
                                break
                        if primary is None:
                            for f in sorted(hooks_dir.glob("*.sh")):
                                if f.is_file():
                                    primary = f
                                    break
                if primary is None and commands_dir.is_dir():
                    for f in sorted(commands_dir.glob("*.md")):
                        if f.is_file():
                            primary = f
                            break
                if primary is None and skills_dir.is_dir():
                    for f in sorted(skills_dir.rglob("SKILL.md")):
                        if f.is_file():
                            primary = f
                            break
                if primary is None:
                    continue
                secondary: Path | None = None
                if prompt_token_set & {"hook", "hooks"}:
                    if hooks_dir.is_dir():
                        for f in sorted(hooks_dir.glob("*.py")):
                            if (
                                f.is_file()
                                and f.name != "__init__.py"
                                and f != primary
                                and _is_preferred_hook_impl(f)
                            ):
                                secondary = f
                                break
                        if secondary is None:
                            for f in sorted(hooks_dir.glob("*.sh")):
                                if f.is_file() and f != primary:
                                    secondary = f
                                    break
                elif prompt_token_set & {"command", "commands"} and commands_dir.is_dir():
                    for f in sorted(commands_dir.glob("*.md")):
                        if f.is_file() and f != primary:
                            secondary = f
                            break
                elif prompt_token_set & {"skill", "skills"} and skills_dir.is_dir():
                    for f in sorted(skills_dir.rglob("SKILL.md")):
                        if f.is_file() and f != primary:
                            secondary = f
                            break
                for chosen in (primary, secondary):
                    if chosen is None:
                        continue
                    real = _existing(str(chosen))
                    if not real or _path_key(real) in seen_paths:
                        continue
                    seen_paths.add(_path_key(real))
                    bundle.moves.append(Move(
                        kind="read",
                        payload={"file_path": real},
                        confidence=min(0.80, 0.60 + 0.03 * child_score),
                        reason=f"plugin ecosystem `{child.name}` surface",
                    ))
                    if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                        break
                if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                    break

            examples_root = Path(project_root) / "examples"
            if examples_root.is_dir():
                example_files: list[Path] = []
                hooks_example = examples_root / "hooks"
                if hooks_example.is_dir():
                    for f in sorted(hooks_example.glob("*.py")):
                        if f.is_file():
                            example_files.append(f)
                            break
                settings_readme = examples_root / "settings" / "README.md"
                if settings_readme.is_file():
                    example_files.append(settings_readme)
                for f in example_files:
                    if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                        break
                    real = _existing(str(f))
                    if not real or _path_key(real) in seen_paths:
                        continue
                    seen_paths.add(_path_key(real))
                    bundle.moves.append(Move(
                        kind="read",
                        payload={"file_path": real},
                        confidence=0.68,
                        reason="plugin ecosystem example surface",
                    ))

    # 3. Per-project frequency baseline from the corpus index.
    index = load_index(index_path)
    for entry in _project_top_reads(index, project_root):
        path = entry.get("path")
        freq = float(entry.get("frequency") or 0.0)
        if not path or freq < 0.20:
            continue
        # Only preload files that exist inside the current repo now (the
        # corpus is historical; the file may have been renamed or polluted by
        # a cross-project session).
        real = _existing_project_file(path, project_root)
        if not real or _path_key(real) in seen_paths:
            continue
        seen_paths.add(_path_key(real))
        bundle.moves.append(Move(
            kind="read",
            payload={"file_path": real},
            confidence=min(0.85, 0.30 + freq),
            reason=f"read in {int(freq*100)}% of past sessions in this project",
        ))
        if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
            break

    # 3a. Topic shards are small topical slices of corpus reads. They can
    # narrow later source scanning for prompts that name a known family.
    topic_added = 0
    topic_min_count = 1 if topic_shards == "prefer" else 2
    for entry in _topic_top_reads(first_user_message, mode=topic_shards):
        if topic_added >= 3:
            break
        path = entry.get("path")
        count = int(entry.get("count") or 0)
        if not path or count < topic_min_count:
            continue
        if _path_looks_like_cache_surface(str(path)) and not _has_cache_or_token_context(
            prompt_token_set,
            first_user_message,
        ):
            continue
        real = _existing_project_file(path, project_root)
        if not real:
            continue
        topic = entry.get("topic") or "topic"
        confidence = min(0.82, 0.58 + 0.03 * count)
        if _add_or_replace_read(
            bundle,
            seen_paths,
            Move(
                kind="read",
                payload={"file_path": real},
                confidence=confidence,
                reason=f"{topic} topic shard read ({count} historical hit(s))",
            ),
        ):
            topic_added += 1
    if topic_added:
        bundle.notes.append(f"topic shards: {topic_added} candidate(s)")

    # 3b. Per-repo dynamic DB (`<repo>/.first_moves.db`). Self-tuning signal
    # that grows as the user works in this repo over time. Boosts existing
    # moves and may surface paths the global corpus has not yet learned.
    try:
        from . import first_moves_db  # type: ignore
    except ImportError:
        try:
            import first_moves_db  # type: ignore
        except ImportError:
            first_moves_db = None  # type: ignore
    if first_moves_db is not None and project_root:
        try:
            local_freq = first_moves_db.recent_path_frequencies(project_root)
        except Exception:
            local_freq = {}
        try:
            local_freshness = first_moves_db.local_history_freshness(project_root)
        except Exception:
            local_freshness = {}
        if local_freshness.get("local_history_fingerprint_matches") is False:
            bundle.notes.append(
                "local repo history skipped/penalized: repo fingerprint changed"
            )
        if local_freq:
            filtered_local_freq: dict[str, float] = {}
            for path, weight in local_freq.items():
                real = _existing_project_file(path, project_root)
                if not real:
                    continue
                filtered_local_freq[str(path)] = weight
                filtered_local_freq[real] = weight
                filtered_local_freq[_path_key(real)] = weight
            local_freq = filtered_local_freq
        if local_freq:
            existing_paths = {
                _path_key(m.payload.get("file_path") or "")
                for m in bundle.moves
                if m.kind == "read" and m.payload.get("file_path")
            }
            # 3b.i. Boost confidence on already-listed paths.
            for m in bundle.moves:
                if m.kind != "read":
                    continue
                path_key = _path_key(m.payload.get("file_path") or "")
                w = local_freq.get(m.payload.get("file_path") or "") or local_freq.get(path_key)
                if w:
                    m.confidence = min(0.99, m.confidence + 0.05 * w)
                    m.reason = m.reason + f" (+local repo history weight {w:.2f})"
            # 3b.ii. Surface new high-frequency paths the global index missed.
            ranked = sorted(local_freq.items(), key=lambda kv: -kv[1])
            for path, weight in ranked:
                if weight < 0.30:
                    break
                real = _existing_project_file(path, project_root)
                if not real:
                    continue
                key = _path_key(real)
                if key in existing_paths or key in seen_paths:
                    continue
                seen_paths.add(key)
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=min(0.85, 0.40 + 0.40 * weight),
                    reason=f"local repo history (recent_path_frequencies weight={weight:.2f})",
                ))
                if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                    break

    # 3c. Embedding-NN (opt-in): if the caller passes a precomputed
    # query_embedding, surface the top-k historically-similar sessions'
    # first 5 file-read paths as additional candidate moves. Confidence
    # scaled by cosine similarity. Filtered to existing files.
    if query_embedding is not None:
        try:
            neighbors = nearest_historical_sessions(
                query_embedding, k=embedding_k,
                exclude_session_ids=exclude_session_ids,
            )
        except Exception:
            neighbors = []
        for nb in neighbors:
            sim = float(nb.get("similarity") or 0.0)
            for tc in (nb.get("tool_calls") or []):
                if tc.get("name") != "Read":
                    continue
                inp = tc.get("input") or {}
                fp = inp.get("file_path")
                if not fp:
                    continue
                # Only surface if the file currently exists; skip seen.
                real = _existing_project_file(fp, project_root)
                if not real or _path_key(real) in seen_paths:
                    continue
                seen_paths.add(_path_key(real))
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=min(0.85, 0.30 + 0.60 * sim),
                    reason=f"nearest historical session (cos={sim:.2f}) read this file",
                ))
                if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                    break
            if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                break
        if neighbors:
            bundle.notes.append(
                f"embedding-NN: {len(neighbors)} historical match(es) "
                f"(top sim {neighbors[0]['similarity']:.2f})"
            )

    # 3d. Co-occurrence boost (Cognos `neighbor_support` pattern).
    # For every Read move surfaced so far, look up its top co-occurring
    # partners in the corpus-mined cooccurrence map and queue the heaviest
    # ones if they're not already in the bundle. Bounded so a chatty path
    # can't fill the bundle alone.
    cooccur = _merged_project_cooccurrence(project_root)
    if cooccur:
        partners_added = 0
        max_partners_total = 2
        # Iterate over a snapshot of current reads so newly-appended ones
        # don't recursively trigger more partner lookups in this pass.
        snapshot_reads = [m for m in bundle.moves if m.kind == "read"]
        for parent_move in snapshot_reads:
            parent_path = (parent_move.payload or {}).get("file_path")
            if not parent_path:
                continue
            # The cooccurrence map is keyed on the same casefold/normpath
            # form the corpus miner used, so look up via _normalize.
            try:
                key = os.path.normcase(os.path.normpath(parent_path))
            except OSError:
                key = parent_path
            partners = cooccur.get(key) or cooccur.get(parent_path) or []
            for entry in partners:
                if partners_added >= max_partners_total:
                    break
                partner = entry.get("partner") if isinstance(entry, dict) else None
                count = int(entry.get("count") or 0) if isinstance(entry, dict) else 0
                if not partner or count < 2:
                    continue
                real = _existing_project_file(partner, project_root)
                if not real or _path_key(real) in seen_paths:
                    continue
                seen_paths.add(_path_key(real))
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=min(0.78, 0.45 + 0.05 * count),
                    reason=f"co-occurs with {os.path.basename(parent_path)} "
                           f"in {count} historical session(s)",
                ))
                partners_added += 1
            if partners_added >= max_partners_total:
                break

    # 3e. Optional cached/live Prolog/ProbLog advice. Cached overlay is cheap;
    # live reasoners are opt-in/auto and bounded by the caller's timeout.
    if logic_mode != "off" and project_root:
        advice = logic_advice(
            project_root,
            first_user_message,
            existing_read_paths=[
                m.payload.get("file_path")
                for m in bundle.moves
                if m.kind == "read" and m.payload.get("file_path")
            ],
            logic_overlay_path=logic_overlay_path,
            logic_mode=logic_mode,
            max_additions=logic_overlay_max_additions,
            min_score=logic_overlay_min_score,
            timeout_ms=logic_timeout_ms,
        )
        added = 0
        for entry in advice.get("candidates") or []:
            path = entry.get("path")
            if not path:
                continue
            try:
                score = max(0.0, min(1.0, float(entry.get("score") or 0.0)))
            except Exception:
                score = logic_overlay_min_score
            payload = {"file_path": path}
            source_layer = entry.get("source_layer")
            if isinstance(source_layer, str) and source_layer:
                payload["source_layer"] = source_layer
            payload["logic_mode"] = str(advice.get("mode") or "")
            if _add_or_replace_read(
                bundle,
                seen_paths,
                Move(
                    kind="read",
                    payload=payload,
                    confidence=min(0.84, 0.50 + 0.34 * score),
                    reason=str(entry.get("reason") or "logic advice"),
                ),
            ):
                added += 1
        if advice.get("overlay_status") == "stale_fingerprint":
            bundle.notes.append("logic overlay skipped: repo fingerprint mismatch")
        if added:
            label = "logic overlay" if advice.get("mode") == "cached" else f"logic {advice.get('mode')}"
            bundle.notes.append(f"{label}: {added} candidate(s)")
        elif advice.get("status") == "auto_live_suppressed":
            gate = advice.get("auto_live_gate") or {}
            bundle.notes.append(
                "logic auto: live suppressed by repo telemetry "
                f"(observed={gate.get('observed', 0)}, "
                f"hit_rate={float(gate.get('hit_rate') or 0.0):.3f}, "
                f"lookback_days={gate.get('lookback_days') or 'all'})"
            )
        elif advice.get("status") in {"timeout_partial", "timeout_empty"}:
            bundle.notes.append(f"logic {advice.get('mode')}: {advice.get('status')}")
        live_status = advice.get("live_status")
        if isinstance(live_status, dict):
            swi_status = (
                live_status.get("swi", {}).get("status")
                if isinstance(live_status.get("swi"), dict)
                else None
            )
            problog_status = (
                live_status.get("problog", {}).get("status")
                if isinstance(live_status.get("problog"), dict)
                else None
            )
            timeout_note = ""
            effective_timeout_ms = live_status.get("effective_timeout_ms")
            if isinstance(effective_timeout_ms, (int, float)):
                try:
                    requested_timeout_ms = int(logic_timeout_ms)
                except (TypeError, ValueError):
                    requested_timeout_ms = DEFAULT_LOGIC_TIMEOUT_MS
                if int(effective_timeout_ms) != requested_timeout_ms:
                    timeout_note = f", effective_timeout_ms={int(effective_timeout_ms)}"
            bundle.notes.append(
                f"logic {advice.get('mode')}: live used "
                f"(swi={swi_status or 'unknown'}, problog={problog_status or 'unknown'}{timeout_note})"
            )
        _record_logic_advice_telemetry(project_root, advice, accepted=added)

    # 3f. Lexical Grep fallback. When fewer than 3 high-confidence (>0.70)
    # reads have been surfaced, run a bounded Grep against project source
    # files for distinctive prompt tokens and add files that match at least 2
    # tokens. Closes the gap when the prompt is general but the project
    # has plenty of relevant source.
    high_conf_reads = sum(
        1 for m in bundle.moves
        if m.kind == "read" and m.confidence >= 0.70
    )
    if (use_current_structure and project_root and high_conf_reads < 3
            and (bundle.intent in {"explore", "research", "explain", "audit", "review"}
                 or route_filename_concepts)):
        try:
            from collections import Counter
            tokens = _distinctive_tokens(first_user_message, limit=4)
            if tokens:
                token_pattern = re.compile(
                    r"\b(?:" + "|".join(re.escape(t) for t in tokens) + r")\b",
                    re.IGNORECASE,
                )
                hits_per_file: Counter[str] = Counter()
                # Reuse the bounded, git-aware source-file view instead of a
                # raw repo walk; this keeps the hook out of build/vendor trees.
                MAX_LEXICAL_FILES = 1500
                candidates, structure_fp, structure_cache_hit = _cached_source_files(
                    project_root,
                    max_files=MAX_LEXICAL_FILES,
                    include_tests=True,
                )
                if not any(note.startswith("current repo structure ") for note in bundle.notes):
                    bundle.notes.append(
                        "current repo structure "
                        f"{'cache-hit' if structure_cache_hit else 'scanned'} "
                        f"(fingerprint={structure_fp[:12]})"
                    )
                for f in candidates:
                    if not f.is_file():
                        continue
                    # Skip large generated files.
                    try:
                        if f.stat().st_size > 500_000:
                            continue
                    except OSError:
                        continue
                    try:
                        with f.open("r", encoding="utf-8", errors="ignore") as fh:
                            # Read at most ~32KB; that's plenty to detect
                            # token presence on most non-generated files.
                            content = fh.read(32_000)
                    except OSError:
                        continue
                    matches = {m.group(0).lower() for m in token_pattern.finditer(content)}
                    if len(matches) >= 2:
                        hits_per_file[str(f)] = len(matches)
                # Add up to 2 best lexical matches.
                for path, n in hits_per_file.most_common(4):
                    if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                        break
                    real = _existing(path)
                    if not real or _path_key(real) in seen_paths:
                        continue
                    seen_paths.add(_path_key(real))
                    bundle.moves.append(Move(
                        kind="read",
                        payload={"file_path": real},
                        confidence=min(0.72, 0.45 + 0.08 * n),
                        reason=f"lexical match on {n} prompt tokens",
                    ))
        except Exception:
            pass

    # 4. Intent-driven Bash/Grep hints.
    intent = bundle.intent
    if project_root and intent in {"commit", "review", "fix", "test"}:
        bundle.moves.append(Move(
            kind="bash",
            payload={"command": f"git -C \"{project_root}\" status --short --untracked-files=no"},
            confidence=0.80,
            reason=f"intent={intent} usually wants git state",
        ))
    if project_root and intent in {"commit", "review"}:
        bundle.moves.append(Move(
            kind="bash",
            payload={"command": f"git -C \"{project_root}\" log --oneline -n 8"},
            confidence=0.75,
            reason="recent commit history is part of every commit/review opener",
        ))
    if intent == "fix":
        bundle.moves.append(Move(
            kind="grep",
            payload={"pattern": r"TODO|FIXME|XXX", "output_mode": "files_with_matches"},
            confidence=0.45,
            reason="fix-intent often triggers a TODO scan",
        ))

    # Trim to caps. Keep project baselines in their declared order, then let
    # higher-confidence current-source reads outrank weaker doc-link and
    # history reads that happened to be appended earlier.
    indexed_reads = [
        (idx, m) for idx, m in enumerate(bundle.moves) if m.kind == "read"
    ]
    baseline_reads = [
        item for item in indexed_reads
        if str(item[1].reason or "").startswith("project baseline")
    ]
    other_reads = [
        item for item in indexed_reads
        if not str(item[1].reason or "").startswith("project baseline")
    ]

    def _read_priority(move: Move) -> int:
        reason = str(move.reason or "")
        if reason.startswith("filename/path score"):
            return 0
        if "companion implementation" in reason:
            return 1
        if "adjacent backend" in reason or "test counterpart" in reason:
            return 2
        if "related first_moves" in reason:
            return 2
        if "architecture notes" in reason:
            return 4
        return 3

    other_reads.sort(key=lambda item: (
        -item[1].confidence,
        _read_priority(item[1]),
        item[0],
    ))
    reads = [m for _idx, m in (baseline_reads + other_reads)[:MAX_FILE_READS]]
    greps = [m for m in bundle.moves if m.kind == "grep"][:MAX_SEARCH_HINTS]
    globs = [m for m in bundle.moves if m.kind == "glob"][:MAX_SEARCH_HINTS]
    bashes = [m for m in bundle.moves if m.kind == "bash"][:MAX_BASH_HINTS]
    bundle.moves = (reads + greps + globs + bashes)[:max_moves]

    # Aggregate confidence: max of any move (a single very-confident hint is
    # enough to justify firing the hook).
    bundle.confidence = max((m.confidence for m in bundle.moves), default=0.0)
    if not index:
        bundle.notes.append("no corpus index loaded - using on-disk baseline only")
    return bundle


def to_dict(bundle: PredictionBundle) -> dict:
    return {
        "intent": bundle.intent,
        "confidence": bundle.confidence,
        "notes": list(bundle.notes),
        "moves": [
            {"kind": m.kind, "payload": m.payload, "confidence": m.confidence, "reason": m.reason}
            for m in bundle.moves
        ],
    }


# --- CLI entrypoint for debugging -------------------------------------------

def _cli(argv: list[str]) -> int:
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project-root", required=True)
    p.add_argument("--message", required=True)
    p.add_argument("--index-path", type=Path, default=None)
    p.add_argument("--logic-overlay-path", type=Path, default=None)
    p.add_argument("--use-logic-overlay", action="store_true")
    p.add_argument("--logic-mode", choices=sorted(LOGIC_MODES), default="off")
    p.add_argument("--logic-timeout-ms", type=int, default=DEFAULT_LOGIC_TIMEOUT_MS)
    p.add_argument("--topic-shards", choices=sorted(TOPIC_SHARD_MODES), default="auto")
    p.add_argument("--logic-overlay-min-score", type=float, default=0.85)
    p.add_argument("--logic-overlay-max-additions", type=int, default=1)
    args = p.parse_args(argv)
    bundle = predict(
        args.project_root,
        args.message,
        index_path=args.index_path,
        logic_overlay_path=args.logic_overlay_path,
        use_logic_overlay=args.use_logic_overlay,
        logic_mode=args.logic_mode,
        logic_timeout_ms=args.logic_timeout_ms,
        topic_shards=args.topic_shards,
        logic_overlay_min_score=args.logic_overlay_min_score,
        logic_overlay_max_additions=args.logic_overlay_max_additions,
    )
    json.dump(to_dict(bundle), sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
