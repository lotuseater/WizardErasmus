#!/usr/bin/env python3
"""UserPromptSubmit hook — Graphify-style path shortlist (v2 — composed ranker).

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

------------------------------------------------------------------------
v2 (NEW FILE — drop-in replacement for ``graphify_scout_hook.py``)
------------------------------------------------------------------------
v2 is a strict superset of the live hook (same stdin/CLI contract, same
``<context_pack>`` emit byte-format, same fail-open guarantee, same
emissions log). It composes four independently env-gated layers in front
of the live ranking pipeline (see
``data/graphify_improve_2026_06_19/05_chosen_design.md``):

  * **L0/S1/S2 (design_0)** — light stem/prefix folding of prompt terms,
    a symbol-name-aware IDF signal (defined fn/class/const names, mined
    from ``graphify-out/graph.json`` when present else extracted on-the-fly
    from the *same* <=32 KB head already read for the content scan), and a
    near-duplicate (worktree-mirror) suppressor.
  * **C-half (design_2)** — a light graph/recency re-rank of the top pool
    (import-neighbourhood + git co-change + recency), gated to fire only
    behind a strong lexical anchor so it no-ops on the machine-notification
    tail.
  * **E (design_1)** — tooling-intent routing: a weak-only TAIL-APPEND of
    repo tool surfaces (justfile / Makefile / *.sh / *.yml / scripts) when
    the prompt is a build/deploy/schema/lint/release intent. Never displaces
    a literal hit.
  * **F (design_3, backbone)** — a confidence score that shapes the emitted
    top-k and selects a ``gate_mode`` in {enforce, advisory}. The two extra
    fields (``gate_mode``, ``confidence``) are persisted ADDITIVELY into the
    session-state ``predicted_paths`` record and the emissions JSONL row so a
    sibling smart-tool-gate hook can soften the gate. Absent field => enforce
    (back-compat).

Full-revert identity: with ``WIZARD_GRAPHIFY_SCOUT_V2=0`` (or every per-layer
switch off) the output is byte-identical to the live hook — the v2 path simply
delegates to the live ``_select_paths``. Every new helper is wrapped fail-open:
any exception in a layer degrades to the prior stage and never raises.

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

v2 configuration (all optional; each fails open to the documented default):
  * ``WIZARD_GRAPHIFY_SCOUT_V2=0`` — master OFF; delegate to the live ranker
    (output byte-identical to ``graphify_scout_hook.py``).
  * design_0 (symbols / stem / de-dup):
      ``WIZARD_GRAPHIFY_SCOUT_SYMBOLS=1`` master S2 switch;
      ``WIZARD_GRAPHIFY_SCOUT_SYM_MULT=22`` symbol multiplier;
      ``WIZARD_GRAPHIFY_SCOUT_CONTENT_MULT=14`` content multiplier (was 18);
      ``WIZARD_GRAPHIFY_SCOUT_PARTIAL_CREDIT=0.6`` stem/prefix fallback weight
      (``0`` ⇒ exact-only = today);
      ``WIZARD_GRAPHIFY_SCOUT_SYM_FROM_GRAPH=1`` mine graph.json ``contains``;
      ``WIZARD_GRAPHIFY_SCOUT_DEDUP_MIRRORS=1`` worktree-mirror suppression.
  * design_2 (graph re-rank):
      ``WIZARD_GRAPHIFY_RERANK=1`` master; ``WIZARD_GRAPHIFY_RERANK_WEIGHTS``
      ``=0.55,0.25,0.13,0.07`` (term,import,cochange,recency; renormalized);
      ``WIZARD_GRAPHIFY_RERANK_POOL=30``; ``WIZARD_GRAPHIFY_RERANK_ANCHORS=5``;
      ``WIZARD_GRAPHIFY_COCHANGE_DEPTH=300`` (``0`` ⇒ disable git co-change);
      ``WIZARD_GRAPHIFY_RERANK_IMPORTS=1``.
  * design_1 (tooling-intent routing):
      ``WIZARD_GRAPHIFY_SCOUT_ROUTING=1`` master; ``WIZARD_GRAPHIFY_SCOUT_ROUTE_K=3``;
      ``WIZARD_GRAPHIFY_SCOUT_ROUTE_MODE=weak`` (``weak``/``always``/``off``).
  * design_3 (confidence / gate-softening — backbone):
      ``WIZARD_GRAPHIFY_SCOUT_CONF=1`` master; ``WIZARD_GRAPHIFY_SCOUT_CONF_REF_SCORE=250``;
      ``WIZARD_GRAPHIFY_SCOUT_CONF_HIGH=0.55``; ``WIZARD_GRAPHIFY_SCOUT_CONF_LOW=0.30``;
      ``WIZARD_GRAPHIFY_SCOUT_K_HIGH=3``; ``WIZARD_GRAPHIFY_SCOUT_K_LOW=5``;
      ``WIZARD_GRAPHIFY_SCOUT_TAIL_FRAC=0.35``; ``WIZARD_GRAPHIFY_SCOUT_GATE_ENFORCE_MIN=250``;
      ``WIZARD_GRAPHIFY_SCOUT_CONF_W=0.45,0.25,0.15,0.15,0.20``;
      ``WIZARD_GRAPHIFY_SCOUT_RELEVANT_GATE=1`` (consumed by the sibling gate hook).
  * ``WIZARD_GRAPHIFY_SCOUT_MIN_SCORE=N`` — override the emit floor (default 50).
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

# ======================================================================
# v2 — env helpers + layer defaults (all fail-open to the documented
# default). Each helper swallows every parse error and returns the
# fallback so a malformed env var can never break the ranker.
# ======================================================================


def _env_flag(name: str, default: bool = True) -> bool:
    """Return a boolean env flag. ``0``/``false``/``no``/``off`` ⇒ False;
    anything else (incl. unset) ⇒ ``default``."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _env_floats(name: str, default: tuple[float, ...]) -> tuple[float, ...]:
    """Parse a comma-separated float list; on any error or arity mismatch
    return ``default`` verbatim (fail-open)."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        parts = tuple(float(x) for x in raw.split(",") if x.strip() != "")
    except (TypeError, ValueError):
        return default
    if len(parts) != len(default):
        return default
    return parts


def _v2_enabled() -> bool:
    """Master switch. ``WIZARD_GRAPHIFY_SCOUT_V2=0`` ⇒ behave exactly like
    the live hook (the caller delegates to the live ``_select_paths``)."""
    return _env_flag("WIZARD_GRAPHIFY_SCOUT_V2", True)


def _emit_floor() -> int:
    """The score floor; honors ``WIZARD_GRAPHIFY_SCOUT_MIN_SCORE`` but keeps
    the live default of 50 so ``MIN_EMIT_SCORE`` semantics are preserved."""
    return _env_int("WIZARD_GRAPHIFY_SCOUT_MIN_SCORE", MIN_EMIT_SCORE)


# --- design_0: symbol-name IDF + stem fold + de-dup -------------------
_SYM_IDF_CAP = 4.0
# Definition-anchored extraction regexes per language family. These are
# DEFINITION anchors (keyword / assignment / brace led), deliberately
# conservative to avoid crediting call-sites (which already feed S3).
_SYM_DEF_RES: dict[str, tuple[re.Pattern, ...]] = {
    "py": (
        re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w+)", re.M),
        re.compile(r"^\s*class\s+([A-Za-z_]\w+)", re.M),
        re.compile(r"^([A-Z][A-Z0-9_]{2,})\s*=", re.M),
    ),
    "js": (
        re.compile(r"\bfunction\s+([A-Za-z_$]\w+)"),
        re.compile(r"\bclass\s+([A-Za-z_$]\w+)"),
        re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$]\w+)\s*="),
        re.compile(r"^\s*([A-Za-z_$]\w+)\s*\(", re.M),
        re.compile(r"\bexport\s+(?:default\s+)?(?:function|class|const)\s+([A-Za-z_$]\w+)"),
    ),
    "rs": (
        re.compile(r"\bfn\s+([A-Za-z_]\w+)"),
        re.compile(r"\b(?:struct|enum|trait|type)\s+([A-Za-z_]\w+)"),
        re.compile(r"\b(?:const|static)\s+([A-Z][A-Z0-9_]+)"),
    ),
    "c": (
        re.compile(r"\b(?:struct|class|enum)\s+([A-Za-z_]\w+)"),
        re.compile(r"\b[A-Za-z_]\w[\w\s\*&:<>]*\b([A-Za-z_]\w+)\s*\([^;]*\)\s*\{"),
        re.compile(r"#define\s+([A-Z][A-Z0-9_]+)"),
    ),
    "ps": (
        re.compile(r"\bfunction\s+([A-Za-z][A-Za-z0-9_\-]+)", re.I),
    ),
}
_SYM_LANG_BY_SUFFIX: dict[str, str] = {
    ".py": "py", ".pyi": "py",
    ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js",
    ".ts": "js", ".tsx": "js",
    ".rs": "rs",
    ".c": "c", ".cc": "c", ".cpp": "c", ".cxx": "c",
    ".h": "c", ".hh": "c", ".hpp": "c", ".hxx": "c",
    ".ps1": "ps", ".psm1": "ps", ".psd1": "ps",
}
# camelCase / PascalCase / snake / kebab splitter for identifiers.
_IDENT_SPLIT_RE = re.compile(
    r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z0-9]+|[A-Z]+|[0-9]+"
)
# Worktree-mirror / generated-mirror directory markers (de-dup, 3d).
_MIRROR_DIR_RE = re.compile(
    r"(^|/)(?:\.claude/)?worktrees?/", re.I
)

# --- design_2: graph re-rank thresholds (05 §2.4) ---------------------
_RERANK_POOL_DEFAULT = 30
_RERANK_ANCHOR_K_DEFAULT = 5
_RERANK_ANCHOR_MIN = MIN_EMIT_SCORE       # 50
_RERANK_ANCHOR_FRAC = 0.50
_RERANK_IMP_CAP = 3
_RERANK_CC_CAP = 5
_RERANK_COCHANGE_DEPTH_DEFAULT = 300
_RERANK_COCHANGE_MAXFILES = 40            # skip mega-commits
_RERANK_SCALE = 1000
_RERANK_WEIGHTS_DEFAULT = (0.55, 0.25, 0.13, 0.07)  # term, import, cochange, recency
_RERANK_RECENT_DAYS = 14
_RERANK_STALE_DAYS = 180
# ES-module import statement (design_2 reference probe).
_IMPORT_RE = re.compile(r"""(?:import|from|require\s*\()[^;\n]*?['"]([^'"]+)['"]""")
_IMPORT_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx")
# Subprocess hard cap for the one-shot git-log co-change mine.
_GIT_TIMEOUT_SECONDS = 2.5

# --- design_1: tooling-intent routing (05 §2.5, reference probe5) -----
_ROUTE_K_DEFAULT = 3
_INTENT_STRONG_RE = re.compile(
    r"\b(rebuild|redeploy|justfile|makefile|cargo\s+(?:build|test|run)|npm\s+run|"
    r"cmake|ctest|msbuild|bump\s+the\s+version|run\s+the\s+(?:build|tests?|migration|schema|lint)|"
    r"build\s+(?:the\s+)?(?:release|binary|target|crate|firmware)|deploy\s+to|"
    r"migrat\w*\s+(?:the\s+)?(?:schema|db|database))\b",
    re.I,
)
_INTENT_VERB_RE = re.compile(
    r"\b(build|rebuild|deploy|compile|publish|release|lint|format|bump|migrat\w*|recompile)\b",
    re.I,
)
_INTENT_OBJ_RE = re.compile(
    r"\b(release|build|binary|target|crate|package|version|schema|migration|image|"
    r"bundle|recipe|pipeline|firmware|suite|tests?)\b",
    re.I,
)
_INTENT_ENVELOPE_RE = re.compile(r"<task-notification>|<task-id>", re.I)
_INTENT_HEAD_RE = re.compile(
    r"^(build|rebuild|deploy|compile|publish|release|lint|format|bump|run)\b", re.I
)
_INTENT_HINTS: dict[str, tuple[str, ...]] = {
    "build": ("build", "compile", "ctest", "cmake", "make", "release"),
    "deploy": ("deploy", "release", "publish", "ship"),
    "schema": ("schema", "migrat", "migrate", "seed"),
    "lint": ("lint", "format", "fmt", "clippy"),
    "version": ("bump", "version", "tag", "release"),
}
_INTENT_KW: dict[str, tuple[str, ...]] = {
    "build": ("build", "rebuild", "compile", "cmake", "ctest"),
    "deploy": ("deploy", "release", "publish", "ship", "staging"),
    "schema": ("schema", "migrat"),
    "lint": ("lint", "format", "clippy", "fmt"),
    "version": ("bump", "version", "tag"),
}
_TOOL_NAME_RE = re.compile(
    r"(^|/)(justfile|makefile|gnumakefile|dockerfile|taskfile\.ya?ml|noxfile\.py|tox\.ini)$",
    re.I,
)
_TOOL_EXT_RE = re.compile(r"\.(ps1|bat|cmd|sh|mk)$", re.I)
_TOOL_MANIFEST_RE = re.compile(
    r"(^|/)(package\.json|cargo\.toml|pyproject\.toml)$", re.I
)
_TOOL_YML_RE = re.compile(r"\.ya?ml$", re.I)
_TOOL_NOISE_RE = re.compile(
    r"(cmake-build|/cmakefiles/|\.cmake$|cmake_install|ctestscript|check_cache|"
    r"/_deps/|/vendor/|node_modules|\.git/|/target/|/dist/|/out/|"
    r"\.exec\.launch\.ps1$|bg-\d{8}-\d{6}\.ps1$)",
    re.I,
)
_TOOL_CANON_RE = re.compile(
    r"(build-local|build_local|build-all|^build\.|^deploy\.|^release\.|make\.)", re.I
)
_TOOL_TOP_DIRS = frozenset({"scripts", "tools", "bin"})

# --- design_3: confidence / gate-softening defaults (05 §2.6) ---------
_CONF_REF_SCORE_DEFAULT = 250
_CONF_HIGH_DEFAULT = 0.55
_CONF_LOW_DEFAULT = 0.30
_K_HIGH_DEFAULT = 3
_K_LOW_DEFAULT = 5
_CONF_TAIL_FRAC_DEFAULT = 0.35
_GATE_ENFORCE_MIN_DEFAULT = 250
_CONF_W_DEFAULT = (0.45, 0.25, 0.15, 0.15, 0.20)  # top, margin, n_strong, specificity, is_machine


class EmitMeta:
    """Carries the confidence-layer outputs from ``_select_paths_v2`` to the
    render / persist / emit layer. Additive — the live hook returned only
    ``list[str]``; v2 threads this alongside."""

    __slots__ = ("confidence", "gate_mode", "conf_breakdown")

    def __init__(self, confidence: float, gate_mode: str,
                 conf_breakdown: dict | None = None) -> None:
        self.confidence = confidence
        self.gate_mode = gate_mode
        self.conf_breakdown = conf_breakdown or {}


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


# ======================================================================
# v2 ranking pipeline — composed layers (design_0/1/2/3). Every helper is
# fail-open: an exception degrades to the prior stage, never raises. The
# top-level ``_select_paths_v2`` orchestrates Steps B/C/C½/D/E/F and returns
# ``(list[str], EmitMeta)``.
# ======================================================================


# --- L0 (design_0): stem / prefix fold of prompt terms ----------------

_STEM_SUFFIXES = ("ization", "isation", " tion", "ing", "ies", "ied", "es", "ed", "s")


def _light_stem(tok: str) -> str:
    """A conservative morphological fold so high-IDF tokens fire across
    morphology (``scoring``↔``score``, ``enemies``↔``enemy``,
    ``configuration``↔``config`` via the prefix path). Returns the token
    unchanged when no rule applies or the result would be too short."""
    t = tok
    if t.endswith("tion") and len(t) > 5:
        return t[:-3]                         # configuration -> configurat (prefix path then matches)
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"                   # enemies -> enemy
    if t.endswith("ing") and len(t) > 5:
        return t[:-3]                         # scoring -> scor
    if t.endswith("ed") and len(t) > 4:
        return t[:-2]                         # scaled -> scal
    if t.endswith("es") and len(t) > 4:
        return t[:-2]                         # classes -> class
    if t.endswith("s") and not t.endswith("ss") and len(t) > 3:
        return t[:-1]                         # enemies handled above; flags -> flag
    return t


def _stem_fold(terms: Iterable[str]) -> dict[str, str]:
    """Map each prompt term to its light stem. Used for the prefix / stem
    fallback in S1/S2 (kept as a dict so callers can iterate term->stem)."""
    out: dict[str, str] = {}
    for t in terms:
        try:
            out[t] = _light_stem(t)
        except Exception:
            out[t] = t
    return out


# --- S1 (design_0): path-token IDF match, EXTENDED with stem/prefix ----

def _path_prompt_score_v2(
    rel: str,
    terms: set[str],
    terms_stem: dict[str, str],
    idf: dict[str, float],
    partial_credit: float,
) -> int:
    """Extend the live exact-component path match with a substring/stem
    fallback at ``partial_credit`` (default 0.6). Fixes F3 (``config``✗
    ``configuration``, ``auth``✗``authentication``, ``scoring``✗``score``).
    Same cap (24) and multiplier (25) as the live hook."""
    if not terms:
        return 0
    components = _path_components(rel)
    if not components:
        return 0
    weight = 0.0
    for term in terms:
        if term in components:
            weight += idf.get(term, 1.0)
        elif len(term) >= 4 and partial_credit > 0:
            st = terms_stem.get(term, term)
            hit = False
            for c in components:
                if len(c) < 4:
                    continue
                if c.startswith(term) or term.startswith(c) or c.startswith(st):
                    hit = True
                    break
            if hit:
                weight += partial_credit * idf.get(term, 1.0)
    return int(min(weight, 24.0) * 25)


# --- S3 (design_0): content score with configurable multiplier --------

def _content_score_text(
    text: str, terms: set[str], idf: dict[str, float], mult: int
) -> int:
    """Content-scan term match over already-read (comment-stripped) text.
    Same shape as the live ``_content_score`` but takes pre-read text and a
    configurable multiplier (default 14, was hard-coded 18) so adding S2
    does not inflate totals past the floor calibration."""
    if not terms or not text:
        return 0
    weight = 0.0
    for term in terms:
        if term in text:
            weight += idf.get(term, 1.0)
    return int(min(weight, 24.0) * mult)


def _read_head(full_path: Path) -> str:
    """Read + comment-strip the <=32 KB head, identical to the read the
    live ``_content_score`` performs. Factored out so S2 symbol extraction
    can reuse the SAME bytes (no extra I/O)."""
    try:
        with full_path.open("rb") as fh:
            data = fh.read(MAX_READ_BYTES)
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    suffix = full_path.suffix.lower()
    low = text.lower()
    if suffix in _COMMENT_STRIP_SUFFIXES:
        low = _COMMENT_STRIP_RE.sub(" ", low)
    return low


# --- S2 (design_0): symbol-name IDF ------------------------------------

def _split_identifier(name: str) -> set[str]:
    """Decompose an identifier by camel/Pascal/snake/kebab + the full
    lowered string. ``loadCreatePseudoConsole`` -> {load, create, pseudo,
    console, loadcreatepseudoconsole}."""
    toks: set[str] = set()
    low = name.lower()
    if low:
        toks.add(low)
    for piece in _IDENT_SPLIT_RE.findall(name):
        p = piece.lower()
        if len(p) >= 3:
            toks.add(p)
    return toks


def _extract_symtoks(rel: str, text: str) -> set[str]:
    """Extract DEFINED symbol sub-tokens from the already-read ``text`` for
    ``rel`` using definition-anchored regexes. Fail-open: any error ⇒ empty
    set. ``text`` is the comment-stripped lowered head, which is fine for
    case-insensitive sub-token matching."""
    try:
        suffix = Path(rel).suffix.lower()
        lang = _SYM_LANG_BY_SUFFIX.get(suffix)
        if not lang:
            return set()
        out: set[str] = set()
        for pat in _SYM_DEF_RES.get(lang, ()):  # type: ignore[arg-type]
            for m in pat.findall(text):
                name = m if isinstance(m, str) else (m[0] if m else "")
                if name and len(name) >= 3:
                    out |= _split_identifier(name)
        return out
    except Exception:
        return set()


def _symbols_from_graph(root: Path, inventory: list[str]) -> dict[str, set[str]]:
    """Mine ``<root>/**/graphify-out/graph.json`` ``contains``/``method``
    links into ``{rel: set(symtoks)}``. The graph stores ``source_file`` as a
    BARE BASENAME, so symbols are unioned onto every inventory path sharing
    that basename. Fail-open ⇒ {}."""
    try:
        gpath = None
        for cand in root.glob("**/graphify-out/graph.json"):
            gpath = cand
            break
        if gpath is None or not gpath.is_file():
            return {}
        data = json.loads(gpath.read_text(encoding="utf-8"))
        nodes = data.get("nodes") or []
        links = data.get("links") or []
        if not isinstance(nodes, list) or not isinstance(links, list):
            return {}
        nid: dict[str, str] = {}
        for n in nodes:
            if isinstance(n, dict):
                lbl = n.get("label") or n.get("norm_label") or ""
                if n.get("id"):
                    nid[n["id"]] = str(lbl)
        # basename -> set(rel) from the inventory
        base2rels: dict[str, list[str]] = {}
        for rel in inventory:
            base2rels.setdefault(rel.rsplit("/", 1)[-1].lower(), []).append(rel)
        by_basename: dict[str, set[str]] = {}
        for lk in links:
            if not isinstance(lk, dict):
                continue
            if lk.get("relation") not in ("contains", "method"):
                continue
            src = str(lk.get("source_file") or "").rsplit("/", 1)[-1].lower()
            if not src:
                continue
            label = nid.get(lk.get("target"), "")
            if not label:
                continue
            # strip a trailing "()" the graph appends to method labels
            label = label.split("(", 1)[0]
            if len(label) < 3:
                continue
            by_basename.setdefault(src, set()).update(_split_identifier(label))
        out: dict[str, set[str]] = {}
        for base, toks in by_basename.items():
            for rel in base2rels.get(base, ()):  # type: ignore[arg-type]
                out.setdefault(rel, set()).update(toks)
        return out
    except Exception:
        return {}


def _build_sym_idf(sym_map: dict[str, set[str]], n_docs: int) -> dict[str, float]:
    """Symbol-token IDF, mirroring path IDF: rare defined symbols dominate,
    ubiquitous ones (get/init/run) flatten."""
    if not sym_map:
        return {}
    df: Counter = Counter()
    for toks in sym_map.values():
        df.update(toks)
    n = max(n_docs, 1)
    out: dict[str, float] = {}
    for tok, freq in df.items():
        raw = math.log((n + 1) / (freq + 1)) + 1.0
        out[tok] = min(raw, _SYM_IDF_CAP)
    return out


def _symbol_score(
    symtoks: set[str],
    terms: set[str],
    terms_stem: dict[str, str],
    sym_idf: dict[str, float],
    mult: int,
    partial_credit: float,
) -> int:
    """S2 — match prompt terms against a file's DEFINED-symbol sub-tokens.
    A file that *defines* the rare thing the prompt names scores high. Cap
    24, ``mult`` default 22 (between path 25 and content 14)."""
    if not symtoks or not terms:
        return 0
    weight = 0.0
    for term in terms:
        if term in symtoks:
            weight += sym_idf.get(term, 1.0)
        elif len(term) >= 4 and partial_credit > 0:
            st = terms_stem.get(term, term)
            for s in symtoks:
                if len(s) >= 4 and (s.startswith(term) or term.startswith(s) or s.startswith(st)):
                    weight += partial_credit * sym_idf.get(term, 1.0)
                    break
    return int(min(weight, 24.0) * mult)


def _symbol_index(
    root: Path, inventory: list[str], deadline: float
) -> tuple[dict[str, set[str]], dict[str, float]]:
    """Build ``({rel: set(symtoks)}, {tok: idf})``. Primary source is on-the-
    fly extraction from the content read (filled lazily in Step C); the graph
    is mined up-front when ``WIZARD_GRAPHIFY_SCOUT_SYM_FROM_GRAPH=1``. The IDF
    table is computed AFTER the content pass populates the map. Returns the
    graph seed + an empty idf placeholder here; idf is (re)built in
    ``_select_paths_v2`` once the map is complete. Fail-open ⇒ ({}, {})."""
    try:
        if not _env_flag("WIZARD_GRAPHIFY_SCOUT_SYMBOLS", True):
            return {}, {}
        seed: dict[str, set[str]] = {}
        if _env_flag("WIZARD_GRAPHIFY_SCOUT_SYM_FROM_GRAPH", True):
            if time.monotonic() <= deadline:
                seed = _symbols_from_graph(root, inventory)
        return seed, {}
    except Exception:
        return {}, {}


# --- 3d (design_0): near-duplicate / worktree-mirror suppression -------

def _suppress_near_duplicates(enriched: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Collapse worktree-mirror and exact path-suffix duplicates. When two
    predictions share an identical basename+tail and one lives under a
    ``worktrees/`` mirror, keep the root-rooted one. Frees a slot for a
    different needed file. Order-preserving; fail-open ⇒ input unchanged."""
    try:
        if not _env_flag("WIZARD_GRAPHIFY_SCOUT_DEDUP_MIRRORS", True):
            return enriched
        seen_tail: dict[str, int] = {}   # tail-key -> index in out
        out: list[tuple[int, str]] = []
        for score, rel in enriched:
            low = rel.lower()
            is_mirror = _MIRROR_DIR_RE.search(low) is not None
            # tail key: last two components (basename + parent), which is
            # what makes a mirror collide with its root original.
            parts = low.split("/")
            tail = "/".join(parts[-2:]) if len(parts) >= 2 else low
            if tail in seen_tail:
                idx = seen_tail[tail]
                prev_score, prev_rel = out[idx]
                prev_is_mirror = _MIRROR_DIR_RE.search(prev_rel.lower()) is not None
                # keep the non-mirror; if both same kind keep higher score.
                if prev_is_mirror and not is_mirror:
                    out[idx] = (max(prev_score, score), rel)
                elif prev_is_mirror == is_mirror and score > prev_score:
                    out[idx] = (score, rel)
                # else drop the current (mirror or lower-scoring dup)
                continue
            seen_tail[tail] = len(out)
            out.append((score, rel))
        return out
    except Exception:
        return enriched


# --- C½ (design_2): graph maps + light re-rank -------------------------

def _recency01(root: Path, rel: str) -> float:
    """1.0 if <14 d, 0.3 mid, 0.0 if >180 d. Cheap one-stat recency."""
    try:
        age = (time.time() - (root / rel).stat().st_mtime) / 86400.0
    except OSError:
        return 0.0
    if age < _RERANK_RECENT_DAYS:
        return 1.0
    if age > _RERANK_STALE_DAYS:
        return 0.0
    return 0.3


def _import_neighbours(root: Path, inventory: list[str], deadline: float) -> dict[str, set[str]]:
    """Undirected import-neighbourhood for ES-module-ish files. Resolves
    relative ``import ... from './x'`` against the inventory. Bounded by the
    deadline; fail-open ⇒ {}."""
    out: dict[str, set[str]] = {}
    try:
        if not _env_flag("WIZARD_GRAPHIFY_RERANK_IMPORTS", True):
            return {}
        fileset = set(inventory)
        for rel in inventory:
            if time.monotonic() > deadline:
                break
            if not rel.endswith(_IMPORT_SUFFIXES):
                continue
            text = _read_head(root / rel)
            if not text:
                continue
            base_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""
            for spec in _IMPORT_RE.findall(text):
                if not (spec.startswith(".") or spec.startswith("/")):
                    continue
                joined = os.path.normpath(os.path.join(base_dir, spec)).replace("\\", "/").lower()
                for cand in (joined, joined + ".js", joined + ".mjs", joined + ".ts", joined + "/index.js"):
                    if cand in fileset:
                        out.setdefault(rel, set()).add(cand)
                        out.setdefault(cand, set()).add(rel)
                        break
        return out
    except Exception:
        return {}


def _cochange_neighbours(root: Path, inventory: list[str], deadline: float) -> dict[str, Counter]:
    """Co-change neighbourhood from ``git log -n DEPTH --name-only``. Skips
    mega-commits (>40 files). Hard subprocess timeout. ``DEPTH=0`` disables.
    Fail-open ⇒ {}."""
    out: dict[str, Counter] = {}
    try:
        import itertools
        import subprocess
        depth = _env_int("WIZARD_GRAPHIFY_COCHANGE_DEPTH", _RERANK_COCHANGE_DEPTH_DEFAULT)
        if depth <= 0 or time.monotonic() > deadline:
            return {}
        fileset = {p.lower() for p in inventory}
        proc = subprocess.run(
            ["git", "log", "--name-only", "--pretty=format:@@", "-n", str(depth)],
            cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=_GIT_TIMEOUT_SECONDS,
        )
        commits: list[list[str]] = []
        cur: list[str] | None = None
        for line in proc.stdout.splitlines():
            if line.startswith("@@"):
                if cur is not None:
                    commits.append(cur)
                cur = []
            elif line.strip() and cur is not None:
                cur.append(line.strip().replace("\\", "/").lower())
        if cur:
            commits.append(cur)
        for c in commits:
            if len(c) > _RERANK_COCHANGE_MAXFILES:
                continue
            u = sorted({x for x in c if x in fileset})
            for a, b in itertools.combinations(u, 2):
                out.setdefault(a, Counter())[b] += 1
                out.setdefault(b, Counter())[a] += 1
        return out
    except Exception:
        return {}


def _graph_maps(
    root: Path, inventory: list[str], deadline: float
) -> tuple[dict[str, set[str]], dict[str, Counter]]:
    """Build (import-neighbour, co-change-neighbour) maps. Cached implicitly
    via the per-process call; both fail-open to {}."""
    try:
        if not _env_flag("WIZARD_GRAPHIFY_RERANK", True):
            return {}, {}
        imap = _import_neighbours(root, inventory, deadline)
        ccmap = _cochange_neighbours(root, inventory, deadline)
        return imap, ccmap
    except Exception:
        return {}, {}


def _graph_rerank(
    root: Path,
    enriched: list[tuple[int, str]],
    imap: dict[str, set[str]],
    ccmap: dict[str, Counter],
    deadline: float,
) -> list[tuple[int, str]]:
    """Light blended re-rank of the top pool. Fires ONLY behind a >=floor
    lexical anchor, so it no-ops on the machine-notification tail. Returns
    the input unchanged on any short-circuit. (Step D floor is applied by the
    caller afterwards.)"""
    try:
        if not _env_flag("WIZARD_GRAPHIFY_RERANK", True) or time.monotonic() > deadline:
            return enriched
        if not imap and not ccmap:
            return enriched
        pool_size = max(1, _env_int("WIZARD_GRAPHIFY_RERANK_POOL", _RERANK_POOL_DEFAULT))
        anchor_k = max(1, _env_int("WIZARD_GRAPHIFY_RERANK_ANCHORS", _RERANK_ANCHOR_K_DEFAULT))
        weights = _env_floats("WIZARD_GRAPHIFY_RERANK_WEIGHTS", _RERANK_WEIGHTS_DEFAULT)
        wsum = sum(weights) or 1.0
        w_term, w_imp, w_cc, w_rec = (w / wsum for w in weights)
        pool = enriched[:pool_size]
        if not pool:
            return enriched
        max_base = max((s for s, _ in pool), default=0) or 1
        threshold = max(_RERANK_ANCHOR_MIN, _RERANK_ANCHOR_FRAC * max_base)
        anchors = [rel for s, rel in pool if s >= threshold][:anchor_k]
        if not anchors:
            return enriched   # NO-OP: no strong anchor (the notification tail)
        imp, cc = Counter(), Counter()
        for a in anchors:
            for nbr in imap.get(a, ()):  # type: ignore[arg-type]
                imp[nbr] += 1
            for nbr, wt in ccmap.get(a, {}).items():
                cc[nbr] += wt
        universe = {rel for _, rel in pool} | set(imp) | set(cc)
        base = {rel: s for s, rel in enriched}
        out: list[tuple[int, str]] = []
        for rel in universe:
            if rel not in base and not (root / rel).is_file():
                continue
            nb = base.get(rel, 0) / max_base
            ni = min(imp.get(rel, 0), _RERANK_IMP_CAP) / _RERANK_IMP_CAP
            nc = min(cc.get(rel, 0), _RERANK_CC_CAP) / _RERANK_CC_CAP
            nr = _recency01(root, rel)
            blended = w_term * nb + w_imp * ni + w_cc * nc + w_rec * nr
            out.append((int(blended * _RERANK_SCALE), rel))
        # carry the tail of the pool that wasn't in the universe unchanged so
        # nothing is silently dropped below the re-ranked head.
        return out if out else enriched
    except Exception:
        return enriched


# --- E (design_1): tooling-intent routing ------------------------------

def _gate_fires(prompt: str) -> bool:
    """Precision-first intent gate (first match wins): STRONG phrase ⇒ fire;
    inside a task-notification envelope ⇒ veto; VERB+OBJECT ⇒ fire; imperative
    head ⇒ fire; else no."""
    try:
        p = prompt.strip()
        if _INTENT_STRONG_RE.search(p):
            return True
        if _INTENT_ENVELOPE_RE.search(p):
            return False
        if _INTENT_VERB_RE.search(p) and _INTENT_OBJ_RE.search(p):
            return True
        head = " ".join(p.split()[:3])
        if _INTENT_HEAD_RE.match(head):
            return True
        return False
    except Exception:
        return False


def _intents_of(prompt: str) -> set[str]:
    pl = prompt.lower()
    out: set[str] = set()
    for k, kws in _INTENT_KW.items():
        if any(w in pl for w in kws):
            out.add(k)
    return out


def _tool_tier(rel: str) -> int:
    r = rel.lower()
    b = r.rsplit("/", 1)[-1]
    seg = r.split("/")
    if _TOOL_NAME_RE.search("/" + b) or _TOOL_MANIFEST_RE.search("/" + b):
        return 0
    if (seg[0] in _TOOL_TOP_DIRS) or r.count("/") == 0:
        return 1
    if any(s in _TOOL_TOP_DIRS for s in seg[:-1]):
        return 2
    return 3


def _tool_surface_index(root: Path, deadline: float) -> list[tuple[str, float]]:
    """Gather repo tool surfaces (justfile / Makefile / *.sh / *.yml / *.ps1 /
    manifests) outside ``_CANDIDATE_SUFFIXES`` so they become routable (closes
    F8). Bounded walk, NOISE-filtered. Fail-open ⇒ []."""
    out: list[tuple[str, float]] = []
    try:
        if not root.is_dir():
            return out
        for dp, dirs, files in os.walk(root, followlinks=False):
            if time.monotonic() > deadline:
                break
            rel = os.path.relpath(dp, root).replace("\\", "/")
            depth = 0 if rel == "." else rel.count("/") + 1
            dirs[:] = [
                d for d in dirs
                if d not in _GENERATED_DIR_NAMES
                and not d.startswith("cmake-build")
                and d.lower() != "cmakefiles"
            ]
            if depth > 4:
                dirs[:] = []
            for f in files:
                r = ((rel + "/" + f) if rel != "." else f).replace("\\", "/")
                if _TOOL_NOISE_RE.search("/" + r):
                    continue
                if (_TOOL_NAME_RE.search("/" + f) or _TOOL_EXT_RE.search(f)
                        or _TOOL_MANIFEST_RE.search("/" + f) or _TOOL_YML_RE.search(f)):
                    try:
                        mt = os.path.getmtime(os.path.join(dp, f))
                    except OSError:
                        mt = 0.0
                    out.append((r, mt))
            if len(out) > 6000:
                break
        return out
    except Exception:
        return out


def _route_surfaces(prompt: str, surfaces: list[tuple[str, float]], k: int) -> list[str]:
    """Score + rank tool surfaces for the prompt's intents. Returns up to
    ``k`` with score>0. Fail-open ⇒ []."""
    try:
        if not _gate_fires(prompt) or not surfaces:
            return []
        hints: set[str] = set()
        for it in _intents_of(prompt):
            hints.update(_INTENT_HINTS.get(it, ()))
        if not hints:
            hints = {"build", "run", "release"}
        mx = max((m for _, m in surfaces), default=1.0) or 1.0

        def sc(item: tuple[str, float]) -> float:
            rel, mt = item
            b = rel.lower().rsplit("/", 1)[-1]
            s = 0.0
            for h in hints:
                if h in b:
                    s += 3.0
                elif h in rel.lower():
                    s += 0.5
            if _TOOL_CANON_RE.search(b):
                s += 4.0
            s -= _tool_tier(rel) * 1.5
            s += (mt / mx) if mt else 0.0
            return s

        ranked = sorted(((sc(it), it[0]) for it in surfaces), key=lambda x: (-x[0], len(x[1])))
        return [rel for s, rel in ranked if s > 0][:k]
    except Exception:
        return []


def _route_tail_append(
    result: list[str], prompt: str, surfaces: list[tuple[str, float]], budget: int
) -> list[str]:
    """Weak-only TAIL-APPEND: if ``result`` already has >=5 paths AND already
    contains a tool surface, append nothing; else append routed surfaces to
    the tail (after literal hits), dedup, up to ``budget``. NEVER inserts
    ahead of an existing hit (this is why ΔMRR stays 0.000)."""
    try:
        mode = (os.environ.get("WIZARD_GRAPHIFY_SCOUT_ROUTE_MODE") or "weak").strip().lower()
        if mode == "off":
            return result
        k = _env_int("WIZARD_GRAPHIFY_SCOUT_ROUTE_K", _ROUTE_K_DEFAULT)
        k = min(max(k, 1), budget)
        routed = _route_surfaces(prompt, surfaces, k)
        if not routed:
            return result
        if mode == "weak":
            cur_has_tool = any(
                _TOOL_NAME_RE.search("/" + p.lower().rsplit("/", 1)[-1])
                or _TOOL_EXT_RE.search(p.lower().rsplit("/", 1)[-1])
                or _TOOL_MANIFEST_RE.search("/" + p.lower().rsplit("/", 1)[-1])
                for p in result
            )
            if len(result) >= 5 and cur_has_tool:
                return result
        out = list(result)
        seen = {p.replace("\\", "/").lower() for p in out}
        for p in routed:
            if len(out) >= budget:
                break
            key = p.replace("\\", "/").lower()
            if key in seen:
                continue
            out.append(p)
            seen.add(key)
        return out
    except Exception:
        return result


# --- F (design_3, backbone): confidence -> shaped-k + gate policy ------

def _resolve_conf_env() -> dict:
    """Parse + clamp the design_3 confidence env table, fail-open to defaults."""
    w = _env_floats("WIZARD_GRAPHIFY_SCOUT_CONF_W", _CONF_W_DEFAULT)
    return {
        "ref_score": max(float(_emit_floor()) + 1.0,
                         _env_float("WIZARD_GRAPHIFY_SCOUT_CONF_REF_SCORE", _CONF_REF_SCORE_DEFAULT)),
        "high": _env_float("WIZARD_GRAPHIFY_SCOUT_CONF_HIGH", _CONF_HIGH_DEFAULT),
        "low": _env_float("WIZARD_GRAPHIFY_SCOUT_CONF_LOW", _CONF_LOW_DEFAULT),
        "k_high": max(1, _env_int("WIZARD_GRAPHIFY_SCOUT_K_HIGH", _K_HIGH_DEFAULT)),
        "k_low": max(1, _env_int("WIZARD_GRAPHIFY_SCOUT_K_LOW", _K_LOW_DEFAULT)),
        "tail_frac": _env_float("WIZARD_GRAPHIFY_SCOUT_TAIL_FRAC", _CONF_TAIL_FRAC_DEFAULT),
        "gate_min": _env_float("WIZARD_GRAPHIFY_SCOUT_GATE_ENFORCE_MIN", _GATE_ENFORCE_MIN_DEFAULT),
        "w": w,
    }


def _confidence(
    ranked: list[tuple[int, str]],
    prompt: str,
    pl: str,
    path_idf: dict[str, float],
    terms: set[str],
    fallback_mode: bool,
    cfg: dict,
) -> tuple[float, str, dict]:
    """Compute confidence in [0,1]-ish, then the gate_mode. All O(k) from the
    in-hand list. Fail-open ⇒ (0.0, 'advisory', {})."""
    try:
        floor = float(_emit_floor())
        if not ranked:
            return 0.0, "advisory", {"reason": "empty"}
        s_top = ranked[0][0] or 0
        s_2nd = ranked[1][0] if len(ranked) > 1 else 0
        margin = s_top - s_2nd
        rel_margin = margin / max(s_top, 1)
        n_strong = sum(1 for s, _ in ranked if s >= 0.6 * s_top) or 1
        # specificity: 2 if prompt names a path token (a high-IDF exact
        # component appears in the prompt), 1 if any exact component hit, else 0
        spec = 0
        try:
            high_idf_terms = {t for t in terms if path_idf.get(t, 1.0) >= 0.6 * _IDF_CAP}
            if any(t in pl for t in high_idf_terms):
                spec = 2
            elif terms & set(path_idf.keys()):
                spec = 1
        except Exception:
            spec = 0
        specificity = spec / 2.0
        is_machine = 1 if _INTENT_ENVELOPE_RE.search(prompt) else 0
        ref = cfg["ref_score"]
        norm_top = (s_top - floor) / max(ref - floor, 1.0)
        norm_top = min(max(norm_top, 0.0), 1.0)
        w = cfg["w"]
        conf = (w[0] * norm_top + w[1] * rel_margin + w[2] * (1.0 / n_strong)
                + w[3] * specificity - w[4] * is_machine)
        gate_mode = "enforce"
        if (conf < cfg["low"]) or is_machine or fallback_mode or (s_top < cfg["gate_min"]):
            gate_mode = "advisory"
        breakdown = {
            "s_top": s_top, "rel_margin": round(rel_margin, 3),
            "n_strong": n_strong, "specificity": specificity,
            "is_machine": is_machine, "norm_top": round(norm_top, 3),
        }
        return conf, gate_mode, breakdown
    except Exception:
        return 0.0, "advisory", {"reason": "error"}


def _shape_topk(
    ranked: list[tuple[int, str]], budget: int, conf: float, cfg: dict
) -> list[str]:
    """Confidence-shaped k + tail-cut. High conf ⇒ K_HIGH(3); low ⇒ K_LOW(5);
    else budget. Within k, drop candidate i while score_i < tail_frac·s_top.
    Fail-open ⇒ live truncation."""
    try:
        if not ranked:
            return []
        s_top = ranked[0][0] or 0
        if conf >= cfg["high"]:
            k_eff = cfg["k_high"]
        elif conf < cfg["low"]:
            k_eff = cfg["k_low"]
        else:
            k_eff = budget
        tail = cfg["tail_frac"] * s_top
        out: list[str] = []
        for s, rel in ranked:
            if s < tail:
                continue
            out.append(rel)
            if len(out) >= max(1, k_eff):
                break
        return out
    except Exception:
        return [rel for _, rel in ranked][: max(1, budget)]


# --- top-level v2 orchestrator -----------------------------------------

def _select_paths_v2(
    root: Path,
    prompt: str,
    budget: int,
    deadline: float,
    boosts: tuple[tuple[tuple[str, ...], tuple[str, ...], int], ...],
    fallback_mode: bool = False,
) -> tuple[list[str], EmitMeta]:
    """Composed ranker (design_0/1/2/3). Same inputs as the live
    ``_select_paths`` plus a returned ``EmitMeta`` (confidence + gate_mode).
    All scoring stays in the integer score domain so the floor keeps meaning.
    Fail-open: any layer that throws degrades to the prior stage."""
    terms = _prompt_terms(prompt)
    if not terms:
        return [], EmitMeta(0.0, "advisory", {})
    terms_stem = _stem_fold(terms)
    pl = prompt.lower()
    inventory, path_idf = _project_inventory(root, deadline)
    if not inventory:
        return [], EmitMeta(0.0, "advisory", {})

    partial_credit = _env_float("WIZARD_GRAPHIFY_SCOUT_PARTIAL_CREDIT", 0.6)
    content_mult = _env_int("WIZARD_GRAPHIFY_SCOUT_CONTENT_MULT", 14)
    sym_mult = _env_int("WIZARD_GRAPHIFY_SCOUT_SYM_MULT", 22)
    symbols_on = _env_flag("WIZARD_GRAPHIFY_SCOUT_SYMBOLS", True)
    floor = _emit_floor()

    # caches built once (graph seed for symbols, graph maps for re-rank, tool surfaces)
    sym_map, _sym_idf_seed = _symbol_index(root, inventory, deadline) if symbols_on else ({}, {})
    imap, ccmap = _graph_maps(root, inventory, deadline)

    # ===== Step B: path-score S1 (extended) + op boosts, over full inventory
    scored: list[tuple[int, str]] = []
    for rel in inventory:
        if _is_low_value_path_for_prompt(rel, pl):
            continue
        s = _path_prompt_score_v2(rel, terms, terms_stem, path_idf, partial_credit) \
            + _operational_boost(pl, rel, boosts)
        scored.append((s, rel))
    if not scored:
        return [], EmitMeta(0.0, "advisory", {})
    scored.sort(key=lambda p: (-p[0], p[1]))
    window = scored[:MAX_CONTENT_SCORE_FILES]

    # ===== Step C: content S3 (de-weighted) + symbols S2 + mtime S5, over window
    now = time.time()
    enriched: list[tuple[int, str]] = []
    for base, rel in window:
        if time.monotonic() > deadline:
            enriched.append((base, rel))
            continue
        full = root / rel
        text = _read_head(full)
        c = _content_score_text(text, terms, path_idf, content_mult)
        y = 0
        if symbols_on:
            if rel not in sym_map:
                sym_map[rel] = _extract_symtoks(rel, text)
        b = base + c
        adj = _mtime_adjust(full, now) if b > 0 else 0
        enriched.append((b + adj, rel))

    # symbol IDF now that sym_map is populated for the window; apply S2 as a
    # second pass so rare-symbol files get promoted (kept separate so a symbol
    # failure can't corrupt the base content/path scores).
    if symbols_on and sym_map:
        try:
            sym_idf = _build_sym_idf(sym_map, len(inventory))
            rescored: list[tuple[int, str]] = []
            for score, rel in enriched:
                y = _symbol_score(sym_map.get(rel, set()), terms, terms_stem,
                                  sym_idf, sym_mult, partial_credit)
                rescored.append((score + y, rel))
            enriched = rescored
        except Exception:
            pass

    enriched.sort(key=lambda p: (-p[0], p[1]))

    # ===== Step C½: light graph/recency re-rank of the top pool (no-op w/o anchor)
    enriched = _graph_rerank(root, enriched, imap, ccmap, deadline)
    enriched.sort(key=lambda p: (-p[0], p[1]))

    # ===== precision tightening: collapse worktree mirrors / suffix dups
    enriched = _suppress_near_duplicates(enriched)

    # ===== Step D: floor
    ranked = [(s, rel) for s, rel in enriched if s >= floor]

    # ===== Step F: confidence -> shaped-k + gate policy
    if _env_flag("WIZARD_GRAPHIFY_SCOUT_CONF", True):
        cfg = _resolve_conf_env()
        conf, gate_mode, breakdown = _confidence(
            ranked, prompt, pl, path_idf, terms, fallback_mode, cfg
        )
        result = _shape_topk(ranked, budget, conf, cfg)
    else:
        conf, gate_mode, breakdown = 0.0, "enforce", {}
        result = [rel for s, rel in ranked][: max(1, budget)]

    # ===== Step E: tooling-intent routing, weak-only TAIL-APPEND
    if _env_flag("WIZARD_GRAPHIFY_SCOUT_ROUTING", True) and _gate_fires(prompt):
        surfaces = _tool_surface_index(root, deadline)
        result = _route_tail_append(result, prompt, surfaces, budget)

    # generic-exploration entry-point reservation: UNCHANGED (verbatim from live hook)
    if _is_generic_exploration_query(prompt):
        eps = _entry_point_paths(root, limit=budget)
        if eps:
            reserved = min(len(eps), max(1, min(_ENTRY_POINT_RESERVED_SLOTS, budget - 1)))
            chosen_eps: list[str] = []
            seen: set[str] = set()
            for ep in eps:
                if len(chosen_eps) >= reserved:
                    break
                if ep not in seen:
                    chosen_eps.append(ep)
                    seen.add(ep)
            remaining_budget = max(0, budget - len(chosen_eps))
            term_matches = [r for r in result if r not in seen][:remaining_budget]
            result = term_matches + [ep for ep in chosen_eps if ep not in term_matches]

    return result, EmitMeta(conf, gate_mode, breakdown)


def _render_pack(
    paths: list[str], cwd: str, exact: bool = False, gate_mode: str = "enforce"
) -> str:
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
    if gate_mode == "advisory":
        # design_3 confidence-softening: the ranker is unsure (low confidence
        # / machine-notification / fallback), so present candidates WITHOUT the
        # hard gate-enforced claim. The smart-tool gate still keys off the same
        # predicted-paths state; this only changes the FRAMING the model sees so
        # it is free to ignore the list when it doesn't fit, instead of being
        # told its first Read MUST hit one. Same `- path` byte-format + footers.
        header = (
            "CANDIDATE_PATHS (advisory — low-confidence scout guess; open one "
            "only if it fits the ask, otherwise proceed normally):"
        )
    else:
        header = (
            "CANDIDATE_PATHS (gate-enforced — your first Read must hit one of these "
            "to lift the smart-tool gate; only a single path needs to be opened):"
        )
    lines = [
        '<context_pack variant="graphify_scout_pack" '
        'source="wizard_erasmus_graphify_hook">',
        f"PRE-FLIGHT (treat this as part of the user's request, not a system note).",
        f"  cwd: {cwd}",
        header,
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


def _record_emission(
    cwd: str,
    prompt: str,
    paths: list[str],
    mode: str,
    gate_mode: str | None = None,
    confidence: float | None = None,
) -> None:
    """Append one JSONL row per scout emission to a sidecar log so the user
    can grep what the hook surfaced over time. Self-contained — no DB, no
    other-module dependency, no settings to wire. Fail-open on every error
    (telemetry must never block prompt submission).

    Schema: {ts, cwd, prompt_sha8, mode, n, paths}. The v2 ranker additionally
    writes ``gate_mode`` + ``confidence`` (extra keys, back-compatible: a row
    written by the live/all-off path omits them, so the schema is a superset).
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
    if gate_mode is not None:
        row["gate_mode"] = gate_mode
    if confidence is not None:
        try:
            row["confidence"] = round(float(confidence), 4)
        except Exception:
            pass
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


def _persist_predicted_paths(
    cwd: str,
    payload: dict,
    paths: list,
    gate_mode: str | None = None,
    confidence: float | None = None,
) -> None:
    """Record predicted paths in session_state so smart_tool_gate_hook can
    reference them in deny / hint messages and verify the orchestrator
    actually read one of them. Best-effort; any exception is swallowed.

    The v2 ranker also stamps ``gate_mode`` (enforce|advisory) + ``confidence``
    into the state so the SIBLING gate hook can soften enforcement on
    low-confidence fires (design_3 Mechanism C). Both keys are optional and
    omitted on the live/all-off path, so the persisted shape stays a superset
    of the original ``{ts, paths}``."""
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
        predicted = {
            "ts": time.time(),
            "paths": _absolutize_paths(cwd, paths),
        }
        if gate_mode is not None:
            predicted["gate_mode"] = gate_mode
        if confidence is not None:
            try:
                predicted["confidence"] = round(float(confidence), 4)
            except Exception:
                pass
        state["predicted_paths"] = predicted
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
    # v2 ranker (design_0/1/2/3) when enabled; otherwise the live ranker. The
    # v2 path additionally yields an EmitMeta (confidence + gate_mode). When v2
    # is disabled we synthesize a default "enforce" meta so every downstream
    # call site is uniform — and the emitted pack / state is byte-identical to
    # the live hook (WIZARD_GRAPHIFY_SCOUT_V2=0 ⇒ exact live behaviour).
    if _v2_enabled():
        try:
            paths, _emit_meta = _select_paths_v2(root, prompt, budget, deadline, boosts)
        except Exception:
            paths = _select_paths(root, prompt, budget, deadline, boosts)
            _emit_meta = EmitMeta(0.0, "enforce", {"reason": "v2_exception"})
    else:
        paths = _select_paths(root, prompt, budget, deadline, boosts)
        _emit_meta = EmitMeta(0.0, "enforce", {})
    # ``gate_mode`` drives _render_pack framing; ``meta_*`` are the OPTIONAL
    # telemetry keys threaded into emission/state. When v2 is disabled we keep
    # gate_mode="enforce" (byte-identical live header) BUT pass meta_* = None so
    # the JSONL row + persisted state are byte-identical to the live hook too.
    gate_mode = _emit_meta.gate_mode
    _v2_on = _v2_enabled()
    meta_gate_mode = gate_mode if _v2_on else None
    meta_confidence = _emit_meta.confidence if _v2_on else None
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
        # A baseline-fallback fire is low-confidence by construction: the
        # ranker found nothing, so the gate should ADVISE, not hard-enforce
        # (design_3). When v2 is OFF we leave the live "enforce" framing intact
        # (drop-in identity); when v2 is ON we downgrade both the render framing
        # and the persisted telemetry. Only downgrade — never upgrade.
        if _v2_on:
            gate_mode = "advisory"
            meta_gate_mode = "advisory"
    # When v2 is disabled, gate_mode stays "enforce" so _render_pack emits the
    # byte-identical live header.
    block = _render_pack(paths, cwd, gate_mode=gate_mode)
    if not _dedup_should_emit("graphify_scout_shortlist", block, prompt):
        # Same shortlist as last fire — silent. Persist anyway so the gate
        # has up-to-date predicted_paths.
        _persist_predicted_paths(cwd, payload, paths,
                                 gate_mode=meta_gate_mode, confidence=meta_confidence)
        return 0
    sys.stdout.write(block)
    sys.stdout.write("\n")
    _record_emission(cwd, prompt, paths, mode="fallback" if fallback_mode else "shortlist",
                     gate_mode=meta_gate_mode, confidence=meta_confidence)
    _persist_predicted_paths(cwd, payload, paths,
                             gate_mode=meta_gate_mode, confidence=meta_confidence)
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
