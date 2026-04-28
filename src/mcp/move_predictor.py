"""Predict the first moves Claude/Codex is likely to make at the start of a
session, given (project_root, first_user_message).

Used by `hooks/first_moves_hook.py` to speculatively warm `tool_cache.sqlite`
before the model issues its first Read/Grep/Glob/Agent call. Pure function:
no LLM, no MCP server, no I/O beyond reading the static index file produced
by `scripts/build_first_moves_corpus.py`.

Heuristics layered (in order of weight):
  1. Explicit path mentions in the user message ("study repos in C:\\X" →
     preload Glob X, Read X/README.md, Read X/CLAUDE.md). Highest precision.
  2. Per-project read frequency baseline (e.g. for Wizard_Erasmus, 47% of
     sessions read app_window.cpp first; preload it).
  3. Intent keyword → tool kind (commit → git status/log; fix → recent error
     memories; review → git diff). Adjusts the bundle composition.
  4. Always-on baseline: CLAUDE.md, README.md at the project root, plus a
     short git status. Cheap, almost never wrong.

Returns at most 5 file reads + 3 search hints + 3 bash commands. The bundle
is intentionally small so even when wrong it costs <3k tokens.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

DEFAULT_INDEX_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "first_moves_index.json"
)
DEFAULT_COOCCURRENCE_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "first_moves_cooccurrence.json"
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

MAX_FILE_READS = 8
MAX_SEARCH_HINTS = 3
MAX_BASH_HINTS = 3
MAX_BYTES_PER_FILE = 64_000   # cap pre-read size (≈ 1k lines of 64 chars)

# Source-file extensions the lexical / subsystem layers consider when looking
# for implementation files. Ordered so that header files / public APIs are
# surfaced before implementations.
SOURCE_EXTENSIONS = (".h", ".hpp", ".pyi", ".rs", ".go", ".ts", ".py", ".cpp", ".c")

# Common English stopwords to drop before taking distinctive prompt tokens for
# lexical matching. Conservative list — undershooting is fine because we cap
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
}

# Subsystems we recognize as top-level subdirs under common project layouts.
_SUBSYS_PARENTS = ("src", "source", "lib", "libs", "pkg", "internal", "tools",
                   "modules", "packages")


@dataclass
class Move:
    kind: str           # "read" | "grep" | "bash" | "glob"
    payload: dict       # {"file_path":...} / {"pattern":...,"path":...} / {"command":...}
    confidence: float   # 0.0–1.0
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
    (re.compile(r"\b(fix|bug|broken|crash|error|fails?|failing)\b", re.I), "fix"),
    (re.compile(r"\b(commit|push|stage|amend)\b", re.I), "commit"),
    (re.compile(r"\b(review|audit|check (?:my|the))\b", re.I), "review"),
    (re.compile(r"\b(refactor|extract|inline|rename)\b", re.I), "refactor"),
    (re.compile(r"\b(implement|add|create|build|make|introduce)\b", re.I), "implement"),
    (re.compile(r"\b(test|tests|coverage|pytest|ctest)\b", re.I), "test"),
    (re.compile(r"\b(explain|how does|what does|describe)\b", re.I), "explain"),
    (re.compile(r"\b(research|compare|borrow ideas|cross.?project)\b", re.I), "research"),
]


def classify_intent(message: str) -> str:
    if not message:
        return "unknown"
    for rx, tag in INTENT_RULES:
        if rx.search(message):
            return tag
    return "unknown"


# --- explicit path mentions --------------------------------------------------

# Windows: drive letter + colon + slash; Unix: leading / or ~
_PATH_REGEX = re.compile(
    r"""(?P<path>
        (?:[A-Za-z]:[\\/])[\w\\/.\-]+      # C:\... or D:/...
        | (?:~|/)[\w/.\-]+                 # /etc/x or ~/foo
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
                full = os.path.join(project_root, rel)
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
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "CMakeLists.txt",
)


def _existing(path: str | Path) -> str | None:
    try:
        if Path(path).is_file():
            return str(path)
    except OSError:
        return None
    return None


def _distinctive_tokens(message: str, limit: int = 6) -> list[str]:
    """Lowercase, alpha-only, stopword-stripped tokens of length >= 3 from the
    user prompt. Preserves first-occurrence order so the most prominent
    nouns surface first. Used by the lexical-Grep fallback and the
    subsystem-directory router."""
    if not message:
        return []
    raw = re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", message)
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


# --- index loading -----------------------------------------------------------

_INDEX_CACHE: dict | None = None
_INDEX_MTIME: float | None = None
_LOCAL_CACHE: dict[str, tuple[float, dict]] = {}
_COOCCUR_CACHE: dict | None = None
_COOCCUR_MTIME: float | None = None


def load_cooccurrence(path: Path | None = None) -> dict:
    """Load `data/first_moves_cooccurrence.json` if present. Cached by mtime.
    Returns an empty dict when the file is missing — predictor falls back
    gracefully to its other layers."""
    global _COOCCUR_CACHE, _COOCCUR_MTIME
    p = Path(path or DEFAULT_COOCCURRENCE_PATH)
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return {}
    if _COOCCUR_CACHE is not None and _COOCCUR_MTIME == mtime:
        return _COOCCUR_CACHE
    try:
        with p.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    _COOCCUR_CACHE = data
    _COOCCUR_MTIME = mtime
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
        # to consume — k matches won't survive after excluding the leave-out.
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
        try:
            mtime = candidate.stat().st_mtime
        except OSError:
            continue
        cached = _LOCAL_CACHE.get(str(candidate))
        if cached and cached[0] == mtime:
            return cached[1]
        try:
            with candidate.open("r", encoding="utf-8") as fh:
                data = json.load(fh) or {}
        except Exception:
            return {}
        if not isinstance(data, dict):
            return {}
        _LOCAL_CACHE[str(candidate)] = (mtime, data)
        return data
    return {}


def load_index(index_path: Path | None = None) -> dict:
    """Load corpus index from disk; cached by mtime."""
    global _INDEX_CACHE, _INDEX_MTIME
    p = Path(index_path or DEFAULT_INDEX_PATH)
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return {}
    if _INDEX_CACHE is not None and _INDEX_MTIME == mtime:
        return _INDEX_CACHE
    try:
        with p.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {}
    _INDEX_CACHE = data
    _INDEX_MTIME = mtime
    return data


def _project_key(project_root: str) -> str:
    return os.path.normcase(os.path.normpath(project_root)) if project_root else ""


def _project_top_reads(index: dict, project_root: str) -> list[dict]:
    if not project_root:
        return []
    key = _project_key(project_root)
    table = index.get("top_reads_per_project") or {}
    # Direct match first, then fuzzy substring fallback (handles drive-case drift).
    if key in table:
        return table[key]
    for k, v in table.items():
        if k.lower() == key.lower() or k.lower().endswith(key.lower()):
            return v
    return []


# --- main entry --------------------------------------------------------------

def predict(
    project_root: str,
    first_user_message: str,
    *,
    index_path: Path | None = None,
    max_moves: int = MAX_FILE_READS + MAX_SEARCH_HINTS + MAX_BASH_HINTS,
    query_embedding=None,
    embedding_k: int = 3,
    exclude_session_ids: set[str] | None = None,
) -> PredictionBundle:
    """Return predicted moves for this session opening.

    The caller (the hook) decides which subset to actually execute; this
    function is pure and deterministic so unit tests can assert exactly.
    """
    bundle = PredictionBundle(intent=classify_intent(first_user_message))
    seen_paths: set[str] = set()
    local = load_local_overrides(project_root)
    # Resolve relative path mentions (e.g. "docs/wizard") against project_root
    # so they get the same first-class treatment as absolute paths.
    mentioned_paths = extract_paths(first_user_message, project_root=project_root)

    # 0. Per-repo overrides (.first_moves.json) — strongest signal because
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
            if real and real not in seen_paths:
                seen_paths.add(real)
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": real},
                    confidence=0.97,
                    reason=f"declared in {LOCAL_OVERRIDE_FILENAMES[0]} (always_read)",
                ))
        bundle.notes.append(
            f"loaded local overrides from {LOCAL_OVERRIDE_FILENAMES[0]}"
        )

    # 1. Explicit path mentions in the user message — highest precision.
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
                if _existing(fpath) and fpath not in seen_paths:
                    seen_paths.add(fpath)
                    bundle.moves.append(Move(
                        kind="read",
                        payload={"file_path": fpath},
                        confidence=0.80,
                        reason=f"baseline of mentioned dir {p}",
                    ))
        else:
            real = _existing(p)
            if real and real not in seen_paths:
                seen_paths.add(real)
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
            if _existing(fpath) and fpath not in seen_paths:
                seen_paths.add(fpath)
                conf = 0.95 if fname in ("CLAUDE.md", "AGENTS.md") else 0.6
                bundle.moves.append(Move(
                    kind="read",
                    payload={"file_path": fpath},
                    confidence=conf,
                    reason=f"project baseline ({fname})",
                ))

    # 2b. Subsystem-directory routing (moved up from 3e because an explicit
    # prompt mention of a subsystem is a stronger signal than generic per-repo
    # frequency or co-occurrence). Looks for top-level subdirs matching
    # distinctive prompt tokens, surfaces source files whose filename matches
    # the most prompt tokens.
    if project_root and bundle.intent in {"explore", "research", "explain", "audit"}:
        prompt_tokens_2b = _distinctive_tokens(first_user_message, limit=8)
        for token in prompt_tokens_2b:
            if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
                break
            for parent_subdir in (".",) + _SUBSYS_PARENTS:
                candidate = (
                    Path(project_root) / token
                    if parent_subdir == "."
                    else Path(project_root) / parent_subdir / token
                )
                if not candidate.is_dir():
                    continue
                source_files_2b: list[tuple[Path, int, int]] = []
                try:
                    for ext in SOURCE_EXTENSIONS:
                        for f in candidate.rglob(f"*{ext}"):
                            if not f.is_file():
                                continue
                            try:
                                size = f.stat().st_size
                            except OSError:
                                continue
                            score = sum(1 for t in prompt_tokens_2b
                                        if t in f.name.lower())
                            source_files_2b.append((f, -score, size))
                            if len(source_files_2b) > 80:
                                break
                        if len(source_files_2b) > 80:
                            break
                except OSError:
                    continue
                source_files_2b.sort(key=lambda kv: (kv[1], kv[2]))
                added = 0
                for f, neg_score, _sz in source_files_2b:
                    real = _existing(str(f))
                    if not real or real in seen_paths:
                        continue
                    seen_paths.add(real)
                    score = -neg_score
                    bundle.moves.append(Move(
                        kind="read",
                        payload={"file_path": real},
                        confidence=min(0.78, 0.55 + 0.06 * score),
                        reason=f"subsystem `{parent_subdir}/{token}` matches "
                               f"prompt; filename matches {score} prompt token(s)",
                    ))
                    added += 1
                    if added >= 3 or sum(
                        1 for m in bundle.moves if m.kind == "read"
                    ) >= MAX_FILE_READS:
                        break
                break  # only the first matching parent for this token

    # 3. Per-project frequency baseline from the corpus index.
    index = load_index(index_path)
    for entry in _project_top_reads(index, project_root):
        path = entry.get("path")
        freq = float(entry.get("frequency") or 0.0)
        if not path or freq < 0.20:
            continue
        # Only preload files that EXIST on disk now (the corpus is historical;
        # the file may have been renamed).
        real = _existing(path)
        if not real or real in seen_paths:
            continue
        seen_paths.add(real)
        bundle.moves.append(Move(
            kind="read",
            payload={"file_path": real},
            confidence=min(0.85, 0.30 + freq),
            reason=f"read in {int(freq*100)}% of past sessions in this project",
        ))
        if sum(1 for m in bundle.moves if m.kind == "read") >= MAX_FILE_READS:
            break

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
        if local_freq:
            existing_paths = {m.payload.get("file_path") for m in bundle.moves
                              if m.kind == "read"}
            # 3b.i. Boost confidence on already-listed paths.
            for m in bundle.moves:
                if m.kind != "read":
                    continue
                w = local_freq.get(m.payload.get("file_path") or "")
                if w:
                    m.confidence = min(0.99, m.confidence + 0.05 * w)
                    m.reason = m.reason + f" (+local repo history weight {w:.2f})"
            # 3b.ii. Surface new high-frequency paths the global index missed.
            ranked = sorted(local_freq.items(), key=lambda kv: -kv[1])
            for path, weight in ranked:
                if weight < 0.30:
                    break
                if path in existing_paths or path in seen_paths:
                    continue
                real = _existing(path)
                if not real:
                    continue
                seen_paths.add(real)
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
                real = _existing(fp)
                if not real or real in seen_paths:
                    continue
                seen_paths.add(real)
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
    cooccur = load_cooccurrence()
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
                real = _existing(partner)
                if not real or real in seen_paths:
                    continue
                seen_paths.add(real)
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

    # 3f. Lexical Grep fallback. When fewer than 3 high-confidence (>0.70)
    # reads have been surfaced, run a bounded Grep against project source
    # files for distinctive prompt tokens and add files that match ≥ 2
    # tokens. Closes the gap when the prompt is general but the project
    # has plenty of relevant source.
    high_conf_reads = sum(
        1 for m in bundle.moves
        if m.kind == "read" and m.confidence >= 0.70
    )
    if (project_root and high_conf_reads < 3
            and bundle.intent in {"explore", "research", "explain", "audit", "review"}):
        try:
            from collections import Counter
            tokens = _distinctive_tokens(first_user_message, limit=4)
            if tokens:
                token_pattern = re.compile(
                    r"\b(?:" + "|".join(re.escape(t) for t in tokens) + r")\b",
                    re.IGNORECASE,
                )
                hits_per_file: Counter[str] = Counter()
                root = Path(project_root)
                files_scanned = 0
                # Hard cap: stop after MAX_LEXICAL_FILES source files visited
                # so a giant repo (Wizard_Erasmus has 5000+ files) doesn't blow
                # past the hook's 8s budget. Surfaces the heaviest matches it
                # found before bailing.
                MAX_LEXICAL_FILES = 1500
                for ext in SOURCE_EXTENSIONS:
                    if files_scanned >= MAX_LEXICAL_FILES:
                        break
                    for f in root.rglob(f"*{ext}"):
                        if files_scanned >= MAX_LEXICAL_FILES:
                            break
                        if not f.is_file():
                            continue
                        files_scanned += 1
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
                    if not real or real in seen_paths:
                        continue
                    seen_paths.add(real)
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

    # Trim to caps.
    reads = [m for m in bundle.moves if m.kind == "read"][:MAX_FILE_READS]
    greps = [m for m in bundle.moves if m.kind == "grep"][:MAX_SEARCH_HINTS]
    globs = [m for m in bundle.moves if m.kind == "glob"][:MAX_SEARCH_HINTS]
    bashes = [m for m in bundle.moves if m.kind == "bash"][:MAX_BASH_HINTS]
    bundle.moves = (reads + greps + globs + bashes)[:max_moves]

    # Aggregate confidence: max of any move (a single very-confident hint is
    # enough to justify firing the hook).
    bundle.confidence = max((m.confidence for m in bundle.moves), default=0.0)
    if not index:
        bundle.notes.append("no corpus index loaded — using on-disk baseline only")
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
    args = p.parse_args(argv)
    bundle = predict(args.project_root, args.message, index_path=args.index_path)
    json.dump(to_dict(bundle), sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
