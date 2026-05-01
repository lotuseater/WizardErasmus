"""Per-repo SQLite store for first_moves_hook observations.

Each project root gets a `.first_moves.db` file the hook creates on first
fire. It records each session's prefetch event (prompt sha256, intent,
paths actually pre-read) so the predictor can favor paths the user has
already worked with *in this specific repo* — even when the global corpus
hasn't seen the project yet.

Lifecycle:
  - The hook writes one row per fire via `record_prefetch`.
  - The predictor calls `recent_path_frequencies` to get a {path: weight}
    map for the last N days and uses the weight as an additional confidence
    nudge (capped low; never overrides user-mentioned paths).

Storage size is bounded by `prune` which trims the table to the last
KEEP_ROWS rows on each write. A typical user with 50 repos will end up
with ~50 small DB files (a few KB each).

Fail-open: every public function returns silently / safely on any error.
"""

from __future__ import annotations

import json
import os
import hashlib
import sqlite3
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Iterable

DB_FILENAME = ".first_moves.db"
KEEP_ROWS = 500          # trim threshold: bounded per-repo footprint
RECENCY_HALFLIFE_DAYS = 14.0   # forgetting_penalty halflife (Cognos pattern)
CORPUS_REFRESH_AGE_SECONDS = 6 * 3600
CORPUS_MANIFEST_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data" / "first_moves_corpus.manifest.json"
)
CORPUS_REFRESH_STATUS_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data" / "first_moves_refresh_status.json"
)
LOGIC_OVERLAY_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data" / "first_moves_logic_overlay.json"
)
LOGIC_OVERLAY_REFRESH_STATUS_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data" / "first_moves_logic_overlay_refresh_status.json"
)


def _norm(p: str) -> str:
    """Canonical form for path lookups: normpath + casefold (Windows is case-
    insensitive). Bare-bones reimplementation of `tool_cache._normalize_path`
    so we don't have to import it from the cache layer.
    """
    if not p:
        return p
    try:
        n = os.path.normpath(p).replace("\\", "/")
    except Exception:
        n = p
    if os.name == "nt":
        n = n.casefold()
    return n

_SCHEMA = """
CREATE TABLE IF NOT EXISTS prefetch_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fired_at      INTEGER NOT NULL,
    session_id    TEXT,
    prompt_sha256 TEXT,
    intent        TEXT,
    paths_json    TEXT NOT NULL,
    n_paths       INTEGER NOT NULL,
    confidence    REAL
);
CREATE INDEX IF NOT EXISTS prefetch_log_time ON prefetch_log(fired_at DESC);
CREATE TABLE IF NOT EXISTS path_freq (
    path        TEXT PRIMARY KEY,
    observed    INTEGER NOT NULL,
    hit_count   INTEGER NOT NULL DEFAULT 0,
    last_seen   INTEGER NOT NULL,
    last_hit_at INTEGER
);
CREATE TABLE IF NOT EXISTS first_moves_meta (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS logic_advice_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    called_at     INTEGER NOT NULL,
    mode          TEXT,
    status        TEXT,
    elapsed_ms    INTEGER,
    candidates    INTEGER NOT NULL DEFAULT 0,
    accepted      INTEGER NOT NULL DEFAULT 0,
    timeout       INTEGER NOT NULL DEFAULT 0,
    sources_json  TEXT
);
CREATE INDEX IF NOT EXISTS logic_advice_log_time ON logic_advice_log(called_at DESC);
CREATE TABLE IF NOT EXISTS prefetch_path_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fired_at      INTEGER NOT NULL,
    session_id    TEXT,
    path          TEXT NOT NULL,
    source_layer  TEXT,
    logic_mode    TEXT,
    hit_count     INTEGER NOT NULL DEFAULT 0,
    last_hit_at   INTEGER
);
CREATE INDEX IF NOT EXISTS prefetch_path_log_path_time
    ON prefetch_path_log(path, fired_at DESC);
"""

# Hits are credited only if a Read on the path lands within this many seconds
# of the prefetch. Beyond this, the model presumably re-discovered the path on
# its own merits — not a win caused by our prefetch.
HIT_WINDOW_SECONDS = 30 * 60   # 30 minutes

_FINGERPRINT_SOURCE_SUFFIXES = {
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp",
    ".py", ".pyi", ".rs", ".go", ".ts", ".tsx", ".js", ".jsx", ".mjs",
    ".java", ".kt", ".cs",
}
_SKIP_SOURCE_FILE_SUFFIXES = (
    ".d.ts", ".min.js", ".min.jsx", ".min.mjs",
    ".generated.ts", ".generated.tsx", ".generated.js", ".generated.jsx",
    ".gen.ts", ".gen.tsx", ".gen.js", ".gen.jsx", ".gen.go",
    ".pb.go", ".g.cs", ".designer.cs",
)
_FINGERPRINT_DOC_SUFFIXES = {".md", ".json", ".toml", ".yaml", ".yml"}
_FINGERPRINT_SCAN_ROOTS = (
    "src", "source", "lib", "libs", "pkg", "internal", "core", "c_core",
    "tools", "scripts", "tests", "test", "docs", "doc",
)
_FINGERPRINT_SKIP_DIRS = {
    ".git", ".hg", ".svn",
    ".venv", "venv", "env",
    "build", "dist", "out", "target", "coverage",
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    "bin", "obj", "generated", "__generated__", "storybook-static",
}
_FINGERPRINT_BASELINE_FILES = {
    "claude.md",
    "agents.md",
    "readme.md",
    "pyproject.toml",
    "package.json",
    "cargo.toml",
    "cmakelists.txt",
    ".first_moves.json",
    ".first_moves.local.json",
}
_GIT_FINGERPRINT_PATHSPECS_CACHE: tuple[str, ...] | None = None


def _skip_source_filename(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(_SKIP_SOURCE_FILE_SUFFIXES) or lower.endswith("_pb2.py")


def _fingerprint_relevant_repo_path(rel_path: str) -> bool:
    rel = rel_path.strip().replace("\\", "/")
    if not rel:
        return False
    rel_lower = rel.lower().lstrip("/")
    name = rel_lower.rsplit("/", 1)[-1]
    if rel_lower in {
        "docs/repo_navigation_index.md",
        "docs/mcp_navigation_index.md",
    }:
        return True
    if name in _FINGERPRINT_BASELINE_FILES:
        return True
    suffix = Path(rel_lower).suffix.lower()
    if suffix in _FINGERPRINT_SOURCE_SUFFIXES and not _skip_source_filename(name):
        return True
    if rel_lower.startswith(("docs/", "doc/")) and suffix in _FINGERPRINT_DOC_SUFFIXES:
        return True
    return False


def _git_fingerprint_pathspecs() -> list[str]:
    global _GIT_FINGERPRINT_PATHSPECS_CACHE
    if _GIT_FINGERPRINT_PATHSPECS_CACHE is not None:
        return list(_GIT_FINGERPRINT_PATHSPECS_CACHE)
    specs = [
        *list(_FINGERPRINT_SCAN_ROOTS),
        "docs/repo_navigation_index.md",
        "docs/mcp_navigation_index.md",
        *list(_FINGERPRINT_BASELINE_FILES),
        *(f"*{suffix}" for suffix in _FINGERPRINT_SOURCE_SUFFIXES),
        *(f"*{suffix}" for suffix in _FINGERPRINT_DOC_SUFFIXES),
    ]
    _GIT_FINGERPRINT_PATHSPECS_CACHE = tuple(dict.fromkeys(spec for spec in specs if spec))
    return list(_GIT_FINGERPRINT_PATHSPECS_CACHE)


def _db_path(project_root: str) -> Path | None:
    if not project_root:
        return None
    try:
        root = Path(project_root)
        if not root.is_dir():
            return None
    except OSError:
        return None
    return root / DB_FILENAME


def _repo_fingerprint(project_root: str) -> str | None:
    if not project_root:
        return None
    root = Path(project_root)
    if not root.is_dir():
        return None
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
            return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
    except Exception:
        pass
    try:
        latest = 0.0
        count = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in _FINGERPRINT_SKIP_DIRS
                and not d.startswith(".")
            ]
            for name in filenames:
                lower_name = name.lower()
                suffix = Path(lower_name).suffix
                is_source = (
                    suffix in _FINGERPRINT_SOURCE_SUFFIXES
                    and not _skip_source_filename(lower_name)
                )
                is_doc = suffix in _FINGERPRINT_DOC_SUFFIXES
                if not (is_source or is_doc):
                    continue
                count += 1
                if count > 2500:
                    break
                try:
                    latest = max(latest, (Path(dirpath) / name).stat().st_mtime)
                except OSError:
                    pass
            if count > 2500:
                break
        payload = f"mtime:{count}:{latest:.6f}:{root}"
        return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
    except Exception:
        return None


def _repo_head_fingerprint(project_root: str) -> str | None:
    if not project_root:
        return None
    root = Path(project_root)
    if not root.is_dir():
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


def _corpus_freshness() -> dict:
    refresh_status = _corpus_refresh_status()
    try:
        stat = CORPUS_MANIFEST_PATH.stat()
    except OSError:
        return {
            **refresh_status,
            "corpus_manifest_path": str(CORPUS_MANIFEST_PATH),
            "corpus_generated_at": None,
            "corpus_age_seconds": None,
            "corpus_manifest_mtime": None,
            "corpus_manifest_age_seconds": None,
            "corpus_refresh_age_seconds": CORPUS_REFRESH_AGE_SECONDS,
            "corpus_refresh_due": True,
            "corpus_latest_source_mtime": None,
            "corpus_source_lag_seconds": None,
            "corpus_transcripts_seen": None,
            "corpus_accepted": None,
            "corpus_accepted_by_agent": {},
            "corpus_extract_cache_path": None,
            "corpus_extract_cache_hits": None,
            "corpus_extract_cache_misses": None,
            "corpus_extract_cache_hit_rate": None,
            "first_moves_shard_manifest_path": None,
            "first_moves_project_shards": None,
            "first_moves_topic_shards": None,
        }
    generated_at = int(stat.st_mtime)
    manifest_mtime = int(stat.st_mtime)
    latest_source_mtime = None
    transcripts_seen = None
    accepted = None
    accepted_by_agent = {}
    extract_cache_path = None
    extract_cache_hits = None
    extract_cache_misses = None
    shard_manifest_path = None
    project_shards = None
    topic_shards = None
    try:
        data = json.loads(CORPUS_MANIFEST_PATH.read_text(encoding="utf-8"))
        generated_at = int(data.get("generated_at") or generated_at)
        latest = data.get("latest_source_mtime")
        latest_source_mtime = int(latest) if latest else None
        transcripts_seen = data.get("transcripts_seen")
        accepted = data.get("accepted")
        accepted_by_agent = data.get("accepted_by_agent") or {}
        extract_cache_path = data.get("extract_cache_path")
        extract_cache_hits = data.get("extract_cache_hits")
        extract_cache_misses = data.get("extract_cache_misses")
        shard_manifest_path = data.get("shard_manifest_path")
        project_shards = data.get("project_shards")
        topic_shards = data.get("topic_shards")
    except Exception:
        pass
    now = int(time.time())
    manifest_age = max(0, now - manifest_mtime)
    source_lag = None
    if latest_source_mtime:
        source_lag = max(0, now - latest_source_mtime)
    cache_hit_rate = None
    if extract_cache_hits is not None or extract_cache_misses is not None:
        try:
            hits = int(extract_cache_hits or 0)
            misses = int(extract_cache_misses or 0)
            cache_total = hits + misses
            cache_hit_rate = hits / cache_total if cache_total else 0.0
        except Exception:
            cache_hit_rate = None
    return {
        **refresh_status,
        "corpus_manifest_path": str(CORPUS_MANIFEST_PATH),
        "corpus_generated_at": generated_at,
        "corpus_age_seconds": max(0, now - generated_at),
        "corpus_manifest_mtime": manifest_mtime,
        "corpus_manifest_age_seconds": manifest_age,
        "corpus_refresh_age_seconds": CORPUS_REFRESH_AGE_SECONDS,
        "corpus_refresh_due": manifest_age >= CORPUS_REFRESH_AGE_SECONDS,
        "corpus_latest_source_mtime": latest_source_mtime,
        "corpus_source_lag_seconds": source_lag,
        "corpus_transcripts_seen": transcripts_seen,
        "corpus_accepted": accepted,
        "corpus_accepted_by_agent": accepted_by_agent,
        "corpus_extract_cache_path": extract_cache_path,
        "corpus_extract_cache_hits": extract_cache_hits,
        "corpus_extract_cache_misses": extract_cache_misses,
        "corpus_extract_cache_hit_rate": cache_hit_rate,
        "first_moves_shard_manifest_path": shard_manifest_path,
        "first_moves_project_shards": project_shards,
        "first_moves_topic_shards": topic_shards,
    }


def _corpus_refresh_status() -> dict:
    base = {
        "corpus_refresh_status_path": str(CORPUS_REFRESH_STATUS_PATH),
        "corpus_refresh_status": None,
        "corpus_refresh_status_updated_at": None,
        "corpus_refresh_status_age_seconds": None,
        "corpus_refresh_stage": None,
        "corpus_refresh_returncode": None,
    }
    try:
        data = json.loads(CORPUS_REFRESH_STATUS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return base
    now = int(time.time())
    updated_at = data.get("updated_at")
    try:
        updated_at = int(updated_at) if updated_at is not None else None
    except Exception:
        updated_at = None
    return {
        **base,
        "corpus_refresh_status": data.get("status"),
        "corpus_refresh_status_updated_at": updated_at,
        "corpus_refresh_status_age_seconds": (
            max(0, now - updated_at) if updated_at else None
        ),
        "corpus_refresh_stage": data.get("stage"),
        "corpus_refresh_returncode": (
            data.get("returncode")
            if data.get("returncode") is not None
            else data.get("corpus_returncode")
        ),
    }


def _logic_overlay_status_path(
    logic_overlay_path: str | Path | None = None,
) -> Path:
    if not logic_overlay_path:
        return LOGIC_OVERLAY_REFRESH_STATUS_PATH
    overlay_path = Path(logic_overlay_path)
    try:
        if overlay_path.resolve(strict=False) == LOGIC_OVERLAY_PATH.resolve(strict=False):
            return LOGIC_OVERLAY_REFRESH_STATUS_PATH
    except Exception:
        pass
    return overlay_path.with_name(f"{overlay_path.stem}_refresh_status.json")


def _logic_overlay_refresh_status(
    logic_overlay_path: str | Path | None = None,
) -> dict:
    status_path = _logic_overlay_status_path(logic_overlay_path)
    base = {
        "logic_overlay_refresh_status_path": str(status_path),
        "logic_overlay_refresh_status": None,
        "logic_overlay_refresh_status_updated_at": None,
        "logic_overlay_refresh_status_age_seconds": None,
        "logic_overlay_refresh_stage": None,
        "logic_overlay_refresh_returncode": None,
        "logic_overlay_refresh_status_reason": None,
        "logic_overlay_refresh_status_project_root": None,
    }
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except Exception:
        return base
    now = int(time.time())
    updated_at = data.get("updated_at")
    try:
        updated_at = int(updated_at) if updated_at is not None else None
    except Exception:
        updated_at = None
    return {
        **base,
        "logic_overlay_refresh_status": data.get("status"),
        "logic_overlay_refresh_status_updated_at": updated_at,
        "logic_overlay_refresh_status_age_seconds": (
            max(0, now - updated_at) if updated_at else None
        ),
        "logic_overlay_refresh_stage": data.get("stage"),
        "logic_overlay_refresh_returncode": data.get("returncode"),
        "logic_overlay_refresh_status_reason": data.get("reason"),
        "logic_overlay_refresh_status_project_root": data.get("project_root"),
    }


def _logic_overlay_freshness(
    project_root: str | None = None,
    logic_overlay_path: str | Path | None = None,
) -> dict:
    overlay_path = Path(logic_overlay_path) if logic_overlay_path else LOGIC_OVERLAY_PATH
    refresh_status = _logic_overlay_refresh_status(overlay_path)
    try:
        stat = overlay_path.stat()
    except OSError:
        return {
            **refresh_status,
            "logic_overlay_path": str(overlay_path),
            "logic_overlay_exists": False,
            "logic_overlay_generated_at": None,
            "logic_overlay_age_seconds": None,
            "logic_overlay_projects_written": None,
            "logic_overlay_fresh_projects_added": None,
            "logic_overlay_project_present": False,
            "logic_overlay_project_path_priors": 0,
            "logic_overlay_project_fingerprint": None,
            "logic_overlay_project_fingerprint_matches": None,
            "logic_overlay_project_head_fingerprint": None,
            "logic_overlay_project_head_fingerprint_matches": None,
            "logic_overlay_refresh_due": True,
            "logic_overlay_refresh_reason": "missing_overlay",
        }
    generated_at = int(stat.st_mtime)
    projects_written = None
    fresh_projects_added = None
    project_present = False
    project_path_priors = 0
    project_fingerprint = None
    fingerprint_matches = None
    project_head_fingerprint = None
    head_fingerprint_matches = None
    try:
        data = json.loads(overlay_path.read_text(encoding="utf-8"))
        generated_at = int(data.get("generated_at") or generated_at)
        stats = data.get("stats") or {}
        projects_written = stats.get("projects_written")
        fresh_projects_added = stats.get("fresh_projects_added")
        projects = data.get("projects") or {}
        if project_root and isinstance(projects, dict):
            root_keys = {
                os.path.normcase(os.path.normpath(str(project_root))),
                _norm(str(project_root)),
            }
            for key, info in projects.items():
                if os.path.normcase(os.path.normpath(str(key))) in root_keys or _norm(str(key)) in root_keys:
                    project_present = True
                    priors = (info or {}).get("path_priors") if isinstance(info, dict) else None
                    if isinstance(priors, list):
                        project_path_priors = len(priors)
                    elif isinstance(priors, dict):
                        project_path_priors = len(priors)
                    project_fingerprint = info.get("repo_fingerprint") if isinstance(info, dict) else None
                    project_head_fingerprint = (
                        info.get("repo_head_fingerprint") if isinstance(info, dict) else None
                    )
                    current_fingerprint = _repo_fingerprint(project_root)
                    if project_fingerprint and current_fingerprint:
                        fingerprint_matches = project_fingerprint == current_fingerprint
                    current_head_fingerprint = _repo_head_fingerprint(project_root)
                    if project_head_fingerprint and current_head_fingerprint:
                        head_fingerprint_matches = (
                            project_head_fingerprint == current_head_fingerprint
                        )
                    break
    except Exception:
        pass
    refresh_due = False
    refresh_reason = None
    if project_root:
        if not project_present:
            refresh_due = True
            refresh_reason = "project_missing"
        elif fingerprint_matches is False:
            refresh_due = True
            refresh_reason = "repo_fingerprint_mismatch"
        elif fingerprint_matches is not True and head_fingerprint_matches is False:
            refresh_due = True
            refresh_reason = "repo_fingerprint_mismatch"

    return {
        **refresh_status,
        "logic_overlay_path": str(overlay_path),
        "logic_overlay_exists": True,
        "logic_overlay_generated_at": generated_at,
        "logic_overlay_age_seconds": max(0, int(time.time()) - generated_at),
        "logic_overlay_projects_written": projects_written,
        "logic_overlay_fresh_projects_added": fresh_projects_added,
        "logic_overlay_project_present": project_present,
        "logic_overlay_project_path_priors": project_path_priors,
        "logic_overlay_project_fingerprint": project_fingerprint,
        "logic_overlay_project_fingerprint_matches": fingerprint_matches,
        "logic_overlay_project_head_fingerprint": project_head_fingerprint,
        "logic_overlay_project_head_fingerprint_matches": head_fingerprint_matches,
        "logic_overlay_refresh_due": refresh_due,
        "logic_overlay_refresh_reason": refresh_reason,
    }


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO first_moves_meta(key, value, updated_at)
        VALUES(?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
            value = excluded.value,
            updated_at = excluded.updated_at
        """,
        (key, value, int(time.time())),
    )


def _stored_repo_fingerprint(
    conn: sqlite3.Connection,
) -> tuple[str | None, int | None]:
    row = conn.execute(
        "SELECT value, updated_at FROM first_moves_meta WHERE key = 'repo_fingerprint'"
    ).fetchone()
    if not row:
        return None, None
    updated_at = int(row[1] or 0) if row[1] else None
    return row[0], updated_at


def _connect(path: Path) -> sqlite3.Connection | None:
    try:
        c = sqlite3.connect(str(path), isolation_level=None, timeout=2.0)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.executescript(_SCHEMA)
        # Migrate older DBs that pre-date the hit-tracking columns.
        for col_def in (
            "ALTER TABLE path_freq ADD COLUMN hit_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE path_freq ADD COLUMN last_hit_at INTEGER",
        ):
            try:
                c.execute(col_def)
            except sqlite3.OperationalError:
                pass
        # One-shot retroactive normalization for paths inserted before the
        # 2026-04-28 _norm() fix. Older rows held mixed-case backslash forms
        # like `C:\Users\...\CLAUDE.md`; current code stores `c:/users/.../claude.md`.
        # Without this migration, every hit-tracker lookup against the old
        # rows missed. Idempotent — re-running normalizes already-normalized
        # rows back to themselves.
        try:
            mig_done = c.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='_first_moves_migration'"
            ).fetchone()
            if not mig_done:
                c.execute(
                    "CREATE TABLE _first_moves_migration "
                    "(name TEXT PRIMARY KEY, applied_at INTEGER NOT NULL)"
                )
            applied = c.execute(
                "SELECT 1 FROM _first_moves_migration WHERE name = 'norm_paths_2026_04_28'"
            ).fetchone()
            if not applied:
                rows = c.execute(
                    "SELECT path, observed, hit_count, last_seen, last_hit_at FROM path_freq"
                ).fetchall()
                seen_norm: dict[str, dict] = {}
                for path, obs, hits, ls, lha in rows:
                    n = _norm(path)
                    if n in seen_norm:
                        # Two old paths normalize to the same form — coalesce.
                        agg = seen_norm[n]
                        agg["observed"]   += int(obs or 0)
                        agg["hit_count"]  += int(hits or 0) if hits else 0
                        agg["last_seen"]   = max(agg["last_seen"], int(ls or 0))
                        if lha:
                            agg["last_hit_at"] = max(agg.get("last_hit_at") or 0, int(lha))
                    else:
                        seen_norm[n] = {
                            "observed": int(obs or 0),
                            "hit_count": int(hits or 0) if hits else 0,
                            "last_seen": int(ls or 0),
                            "last_hit_at": int(lha) if lha else None,
                        }
                if seen_norm:
                    c.execute("DELETE FROM path_freq")
                    for n, vals in seen_norm.items():
                        c.execute(
                            "INSERT INTO path_freq(path, observed, hit_count, "
                            "last_seen, last_hit_at) VALUES(?,?,?,?,?)",
                            (n, vals["observed"], vals["hit_count"],
                             vals["last_seen"], vals["last_hit_at"]),
                        )
                c.execute(
                    "INSERT INTO _first_moves_migration(name, applied_at) "
                    "VALUES('norm_paths_2026_04_28', ?)",
                    (int(time.time()),),
                )
        except sqlite3.OperationalError:
            pass
        return c
    except Exception:
        return None


def record_prefetch(
    project_root: str,
    session_id: str,
    prompt_sha256: str,
    intent: str,
    paths: Iterable[str],
    confidence: float,
    path_metadata: dict[str, dict] | None = None,
) -> bool:
    """Append a single prefetch event to the per-repo DB. Returns True on
    success, False on any error (caller should treat as best-effort)."""
    db = _db_path(project_root)
    if db is None:
        return False
    paths_list = [str(p) for p in paths if p]
    if not paths_list:
        return False
    conn = _connect(db)
    if conn is None:
        return False
    try:
        now = int(time.time())
        conn.execute(
            "INSERT INTO prefetch_log "
            "(fired_at, session_id, prompt_sha256, intent, paths_json, n_paths, confidence) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (now, session_id or "", prompt_sha256 or "", intent or "",
             json.dumps(paths_list, ensure_ascii=False), len(paths_list), float(confidence)),
        )
        metadata = path_metadata or {}
        for p in paths_list:
            norm_path = _norm(p)
            meta = metadata.get(p) or metadata.get(norm_path) or {}
            source_layer = ""
            logic_mode = ""
            if isinstance(meta, dict):
                source_layer = str(meta.get("source_layer") or "")
                logic_mode = str(meta.get("logic_mode") or "")
            conn.execute(
                """
                INSERT INTO path_freq(path, observed, last_seen)
                VALUES(?, 1, ?)
                ON CONFLICT(path) DO UPDATE SET
                    observed  = observed + 1,
                    last_seen = excluded.last_seen
                """,
                (norm_path, now),
            )
            conn.execute(
                """
                INSERT INTO prefetch_path_log
                (fired_at, session_id, path, source_layer, logic_mode)
                VALUES (?, ?, ?, ?, ?)
                """,
                (now, session_id or "", norm_path, source_layer, logic_mode),
            )
        fingerprint = _repo_fingerprint(project_root)
        if fingerprint:
            _set_meta(conn, "repo_fingerprint", fingerprint)
            _set_meta(conn, "source_snapshot_kind", "prefetch_paths")
        # Bounded retention.
        conn.execute(
            "DELETE FROM prefetch_log WHERE id NOT IN ("
            "  SELECT id FROM prefetch_log ORDER BY id DESC LIMIT ?"
            ")",
            (KEEP_ROWS,),
        )
        conn.execute(
            "DELETE FROM prefetch_path_log WHERE id NOT IN ("
            "  SELECT id FROM prefetch_path_log ORDER BY id DESC LIMIT ?"
            ")",
            (KEEP_ROWS * 10,),
        )
        return True
    except Exception:
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def record_hit(project_root: str, path: str) -> bool:
    """Credit a confirmed prefetch hit: the model just Read this path AND it
    was prefetched within HIT_WINDOW_SECONDS. Increments `hit_count` and
    updates `last_hit_at`. Idempotency is intentionally NOT enforced — if the
    model re-reads the same prefetched path within the window, that's two
    hits because the prefetch saved two re-reads.
    """
    if not path:
        return False
    db = _db_path(project_root)
    if db is None or not db.exists():
        return False
    conn = _connect(db)
    if conn is None:
        return False
    try:
        now = int(time.time())
        cur = conn.execute(
            "UPDATE path_freq SET hit_count = hit_count + 1, last_hit_at = ? "
            "WHERE path = ?",
            (now, _norm(path)),
        )
        conn.execute(
            """
            UPDATE prefetch_path_log
            SET hit_count = hit_count + 1, last_hit_at = ?
            WHERE id = (
                SELECT id FROM prefetch_path_log
                WHERE path = ? AND fired_at >= ?
                ORDER BY fired_at DESC, id DESC
                LIMIT 1
            )
            """,
            (now, _norm(path), now - HIT_WINDOW_SECONDS),
        )
        return cur.rowcount > 0
    except Exception:
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def record_logic_advice(
    project_root: str,
    *,
    mode: str,
    status: str,
    elapsed_ms: int | None = None,
    candidates: int = 0,
    accepted: int = 0,
    sources: Iterable[str] = (),
    timeout: bool | None = None,
) -> bool:
    """Best-effort telemetry for cached/live logic advice calls."""
    db = _db_path(project_root)
    if db is None:
        return False
    conn = _connect(db)
    if conn is None:
        return False
    try:
        status_text = str(status or "")
        timeout_flag = bool(timeout) if timeout is not None else ("timeout" in status_text)
        conn.execute(
            """
            INSERT INTO logic_advice_log
            (called_at, mode, status, elapsed_ms, candidates, accepted, timeout, sources_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(time.time()),
                str(mode or ""),
                status_text,
                int(elapsed_ms) if elapsed_ms is not None else None,
                max(0, int(candidates or 0)),
                max(0, int(accepted or 0)),
                1 if timeout_flag else 0,
                json.dumps(list(sources or []), ensure_ascii=False),
            ),
        )
        conn.execute(
            "DELETE FROM logic_advice_log WHERE id NOT IN ("
            "  SELECT id FROM logic_advice_log ORDER BY id DESC LIMIT ?"
            ")",
            (KEEP_ROWS,),
        )
        return True
    except Exception:
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def logic_prefetch_quality(project_root: str, *, days: int | None = None) -> dict:
    """Cheap source-level quality signal for logic-sourced prefetches.

    Unlike stats(), this avoids corpus/overlay freshness work so prompt-time
    auto-gating can ask only whether previous live/cached logic prefetches were
    later confirmed by real reads. `days` bounds the lookback window; None uses
    all retained path-level rows.
    """
    lookback_days = None
    cutoff = None
    try:
        if days is not None and int(days) > 0:
            lookback_days = int(days)
            cutoff = int(time.time()) - lookback_days * 86400
    except Exception:
        lookback_days = None
        cutoff = None
    base = {
        "lookback_days": lookback_days,
        "logic_prefetch_observed": 0,
        "logic_prefetch_hits": 0,
        "logic_prefetch_hit_rate": 0.0,
        "logic_prefetch_by_source": {},
        "live_logic_prefetch_observed": 0,
        "live_logic_prefetch_hits": 0,
        "live_logic_prefetch_hit_rate": 0.0,
    }
    db = _db_path(project_root)
    if db is None or not db.exists():
        return base
    conn = _connect(db)
    if conn is None:
        return base
    try:
        logic_where = "COALESCE(source_layer, '') <> ''"
        logic_params: list[int] = []
        if cutoff is not None:
            logic_where += " AND fired_at >= ?"
            logic_params.append(cutoff)
        live_where = "(source_layer = 'live_logic' OR source_layer LIKE 'live_%')"
        live_params: list[int] = []
        if cutoff is not None:
            live_where += " AND fired_at >= ?"
            live_params.append(cutoff)
        logic_prefetch_row = conn.execute(
            f"""
            SELECT COUNT(*), COALESCE(SUM(hit_count), 0)
            FROM prefetch_path_log
            WHERE {logic_where}
            """,
            tuple(logic_params),
        ).fetchone()
        live_logic_prefetch_row = conn.execute(
            f"""
            SELECT COUNT(*), COALESCE(SUM(hit_count), 0)
            FROM prefetch_path_log
            WHERE {live_where}
            """,
            tuple(live_params),
        ).fetchone()
        source_rows = conn.execute(
            f"""
            SELECT source_layer, COUNT(*), COALESCE(SUM(hit_count), 0)
            FROM prefetch_path_log
            WHERE {logic_where}
            GROUP BY source_layer
            ORDER BY COUNT(*) DESC, source_layer ASC
            """,
            tuple(logic_params),
        ).fetchall()
        logic_observed = int(logic_prefetch_row[0] or 0) if logic_prefetch_row else 0
        logic_hits = int(logic_prefetch_row[1] or 0) if logic_prefetch_row else 0
        live_observed = (
            int(live_logic_prefetch_row[0] or 0) if live_logic_prefetch_row else 0
        )
        live_hits = (
            int(live_logic_prefetch_row[1] or 0) if live_logic_prefetch_row else 0
        )
        by_source = {}
        for source, observed, hits in source_rows or []:
            source_key = str(source or "")
            if not source_key:
                continue
            source_observed = int(observed or 0)
            source_hits = int(hits or 0)
            by_source[source_key] = {
                "observed": source_observed,
                "hits": source_hits,
                "hit_rate": (
                    source_hits / max(source_observed, 1)
                    if source_observed else 0.0
                ),
            }
        return {
            **base,
            "lookback_days": lookback_days,
            "logic_prefetch_observed": logic_observed,
            "logic_prefetch_hits": logic_hits,
            "logic_prefetch_hit_rate": (
                logic_hits / max(logic_observed, 1) if logic_observed else 0.0
            ),
            "logic_prefetch_by_source": by_source,
            "live_logic_prefetch_observed": live_observed,
            "live_logic_prefetch_hits": live_hits,
            "live_logic_prefetch_hit_rate": (
                live_hits / max(live_observed, 1) if live_observed else 0.0
            ),
        }
    except Exception:
        return base
    finally:
        try:
            conn.close()
        except Exception:
            pass


def was_prefetched_recently(project_root: str, path: str,
                            *, window_seconds: int = HIT_WINDOW_SECONDS) -> bool:
    """True iff `path` appears in `path_freq` for this repo with last_seen
    within `window_seconds` of now. Cheap point lookup; safe on missing DB."""
    if not path:
        return False
    db = _db_path(project_root)
    if db is None or not db.exists():
        return False
    conn = _connect(db)
    if conn is None:
        return False
    try:
        cutoff = int(time.time()) - window_seconds
        row = conn.execute(
            "SELECT 1 FROM path_freq WHERE path = ? AND last_seen >= ?",
            (_norm(path), cutoff),
        ).fetchone()
        return row is not None
    except Exception:
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def local_history_freshness(project_root: str) -> dict:
    current_fingerprint = _repo_fingerprint(project_root)
    result = {
        "repo_fingerprint": current_fingerprint,
        "stored_repo_fingerprint": None,
        "local_history_fingerprint_matches": None,
        "source_snapshot_age_seconds": None,
    }
    db = _db_path(project_root)
    if db is None or not db.exists():
        return result
    conn = _connect(db)
    if conn is None:
        return result
    try:
        stored_fingerprint, snapshot_updated_at = _stored_repo_fingerprint(conn)
        fingerprint_matches = None
        if stored_fingerprint and current_fingerprint:
            fingerprint_matches = stored_fingerprint == current_fingerprint
        source_snapshot_age = None
        if fingerprint_matches and snapshot_updated_at:
            source_snapshot_age = max(0, int(time.time()) - snapshot_updated_at)
        return {
            **result,
            "stored_repo_fingerprint": stored_fingerprint,
            "local_history_fingerprint_matches": fingerprint_matches,
            "source_snapshot_age_seconds": source_snapshot_age,
        }
    except Exception:
        return result
    finally:
        try:
            conn.close()
        except Exception:
            pass


def recent_path_frequencies(
    project_root: str,
    *,
    days: int = 30,
    limit: int = 50,
) -> dict[str, float]:
    """Return {path: relative_weight} for paths observed in the last `days`.

    Weight blends raw `observed` count with confirmed `hit_count` so paths
    that the model actually re-read after we prefetched them rise to the top.
    Formula:  score = observed * (1 + 2 * hit_rate),  where
              hit_rate = hit_count / observed.
    A path observed 5 times with 3 confirmed hits scores 5 * (1 + 2*0.6) =
    11, while a 5-times-observed-zero-hits path scores 5. Normalised to
    [0,1] against the heaviest score in the result set.
    """
    db = _db_path(project_root)
    if db is None or not db.exists():
        return {}
    conn = _connect(db)
    if conn is None:
        return {}
    try:
        cutoff = int(time.time()) - days * 86400
        rows = conn.execute(
            "SELECT path, observed, COALESCE(hit_count, 0), last_seen FROM path_freq "
            "WHERE last_seen >= ? "
            "ORDER BY observed DESC LIMIT ?",
            (cutoff, limit),
        ).fetchall()
        logic_prefetch_meta: dict[str, dict[str, int]] = {}
        path_keys = [str(row[0]) for row in rows if row and row[0]]
        if path_keys:
            placeholders = ",".join("?" for _ in path_keys)
            for path, total, logic_total, logic_hits in conn.execute(
                f"""
                SELECT
                    path,
                    COUNT(*) AS total,
                    SUM(CASE WHEN COALESCE(source_layer, '') <> '' THEN 1 ELSE 0 END) AS logic_total,
                    SUM(
                        CASE
                            WHEN COALESCE(source_layer, '') <> ''
                             AND COALESCE(hit_count, 0) > 0
                            THEN 1 ELSE 0
                        END
                    ) AS logic_hits
                FROM prefetch_path_log
                WHERE path IN ({placeholders})
                GROUP BY path
                """,
                tuple(path_keys),
            ).fetchall():
                logic_prefetch_meta[str(path)] = {
                    "total": int(total or 0),
                    "logic_total": int(logic_total or 0),
                    "logic_hits": int(logic_hits or 0),
                }
        stored_fingerprint, _ = _stored_repo_fingerprint(conn)
        current_fingerprint = _repo_fingerprint(project_root)
    except Exception:
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass
    if not rows:
        return {}
    # Forgetting penalty (borrowed from Cognos's RetrievalScoreBreakdown):
    # we don't keep a per-observation timestamp, but `last_seen` tells us how
    # stale the most-recent activity is. A path with `observed=5,
    # last_seen=now` outscores one with `observed=5, last_seen=2 weeks ago`.
    import math
    halflife_seconds = RECENCY_HALFLIFE_DAYS * 86400.0
    now = int(time.time())
    scored: list[tuple[str, float]] = []
    fingerprint_mismatch = bool(
        stored_fingerprint and current_fingerprint
        and stored_fingerprint != current_fingerprint
    )

    for path, observed, hits, last_seen in rows:
        observed = max(int(observed or 0), 1)
        hits = int(hits or 0)
        meta = logic_prefetch_meta.get(str(path)) or {}
        if (
            hits <= 0
            and int(meta.get("logic_total") or 0) > 0
            and int(meta.get("logic_total") or 0) == int(meta.get("total") or 0)
            and int(meta.get("logic_hits") or 0) <= 0
        ):
            # Logic-sourced paths should graduate into local history only after
            # a real read confirms them. Otherwise repeated live/cached misses
            # can become self-reinforcing and crowd out better fresh signals.
            continue
        if fingerprint_mismatch and hits <= 0:
            # After a refactor, zero-hit local history is only evidence that
            # we once guessed this path. Drop it until the new repo snapshot
            # records fresh observations. Confirmed hits are kept, but still
            # downweighted below current-structure signals.
            continue
        hit_rate = (hits / observed)
        age_seconds = max(0, now - int(last_seen))
        # Zero-hit observed paths are only "we guessed this", not proof that
        # the file helped. Let them decay faster so refactor-era hot files do
        # not keep displacing current structural matches.
        effective_halflife = halflife_seconds if hits > 0 else halflife_seconds / 2.0
        recency = math.exp(-(age_seconds / effective_halflife) * math.log(2))
        # observed * hit-boost * recency. recency in (0, 1].
        score = observed * (1.0 + 2.0 * hit_rate) * recency
        if fingerprint_mismatch:
            score *= 0.5
        scored.append((path, score))
    max_score = max((s for _, s in scored), default=1.0) or 1.0
    return {path: (s / max_score) for path, s in scored}


def stats(project_root: str, *, logic_overlay_path: str | Path | None = None) -> dict:
    """Quick stats for debugging / reporting. Cheap; returns {} on error."""
    local_freshness = local_history_freshness(project_root)
    current_fingerprint = local_freshness.get("repo_fingerprint")
    base = {
        **_corpus_freshness(),
        **_logic_overlay_freshness(project_root, logic_overlay_path),
        **local_freshness,
        "local_hit_rate": 0.0,
        "zero_hit_observed_paths": 0,
        "logic_advice_calls": 0,
        "logic_advice_candidates": 0,
        "logic_advice_accepted_candidates": 0,
        "logic_advice_accept_rate": 0.0,
        "logic_advice_timeouts": 0,
        "logic_advice_avg_elapsed_ms": 0.0,
        "logic_advice_live_calls": 0,
        "logic_advice_live_candidates": 0,
        "logic_advice_live_accepted_candidates": 0,
        "logic_advice_live_accept_rate": 0.0,
        "logic_advice_live_timeouts": 0,
        "logic_advice_live_avg_elapsed_ms": 0.0,
        "logic_prefetch_observed": 0,
        "logic_prefetch_hits": 0,
        "logic_prefetch_hit_rate": 0.0,
        "logic_prefetch_by_source": {},
        "live_logic_prefetch_observed": 0,
        "live_logic_prefetch_hits": 0,
        "live_logic_prefetch_hit_rate": 0.0,
        "logic_advice_last_mode": None,
        "logic_advice_last_status": None,
        "logic_advice_last_at": None,
    }
    db = _db_path(project_root)
    if db is None or not db.exists():
        return base
    conn = _connect(db)
    if conn is None:
        return base
    try:
        total_fires = conn.execute("SELECT COUNT(*) FROM prefetch_log").fetchone()[0]
        unique_paths = conn.execute("SELECT COUNT(*) FROM path_freq").fetchone()[0]
        last_fired = conn.execute(
            "SELECT MAX(fired_at) FROM prefetch_log"
        ).fetchone()[0]
        total_hits = conn.execute(
            "SELECT COALESCE(SUM(hit_count), 0) FROM path_freq"
        ).fetchone()[0]
        paths_with_hits = conn.execute(
            "SELECT COUNT(*) FROM path_freq WHERE hit_count > 0"
        ).fetchone()[0]
        zero_hit_observed = conn.execute(
            "SELECT COUNT(*) FROM path_freq WHERE COALESCE(hit_count, 0) = 0"
        ).fetchone()[0]
        logic_row = conn.execute(
            """
            SELECT
              COUNT(*),
              COALESCE(SUM(candidates), 0),
              COALESCE(SUM(accepted), 0),
              COALESCE(SUM(timeout), 0),
              COALESCE(AVG(elapsed_ms), 0)
            FROM logic_advice_log
            """
        ).fetchone()
        logic_live_row = conn.execute(
            """
            SELECT
              COUNT(*),
              COALESCE(SUM(candidates), 0),
              COALESCE(SUM(accepted), 0),
              COALESCE(SUM(timeout), 0),
              COALESCE(AVG(elapsed_ms), 0)
            FROM logic_advice_log
            WHERE sources_json LIKE '%live_logic%'
            """
        ).fetchone()
        logic_last = conn.execute(
            "SELECT mode, status, called_at FROM logic_advice_log "
            "ORDER BY called_at DESC LIMIT 1"
        ).fetchone()
        logic_prefetch_row = conn.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(hit_count), 0)
            FROM prefetch_path_log
            WHERE COALESCE(source_layer, '') <> ''
            """
        ).fetchone()
        live_logic_prefetch_row = conn.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(hit_count), 0)
            FROM prefetch_path_log
            WHERE source_layer = 'live_logic' OR source_layer LIKE 'live_%'
            """
        ).fetchone()
        logic_prefetch_source_rows = conn.execute(
            """
            SELECT source_layer, COUNT(*), COALESCE(SUM(hit_count), 0)
            FROM prefetch_path_log
            WHERE COALESCE(source_layer, '') <> ''
            GROUP BY source_layer
            ORDER BY COUNT(*) DESC, source_layer ASC
            """
        ).fetchall()
        logic_candidates = int(logic_row[1] or 0) if logic_row else 0
        logic_accepted = int(logic_row[2] or 0) if logic_row else 0
        live_candidates = int(logic_live_row[1] or 0) if logic_live_row else 0
        live_accepted = int(logic_live_row[2] or 0) if logic_live_row else 0
        logic_prefetch_observed = (
            int(logic_prefetch_row[0] or 0) if logic_prefetch_row else 0
        )
        logic_prefetch_hits = (
            int(logic_prefetch_row[1] or 0) if logic_prefetch_row else 0
        )
        live_logic_prefetch_observed = (
            int(live_logic_prefetch_row[0] or 0) if live_logic_prefetch_row else 0
        )
        live_logic_prefetch_hits = (
            int(live_logic_prefetch_row[1] or 0) if live_logic_prefetch_row else 0
        )
        logic_prefetch_by_source = {}
        for source, observed, hits in logic_prefetch_source_rows or []:
            source_key = str(source or "")
            if not source_key:
                continue
            source_observed = int(observed or 0)
            source_hits = int(hits or 0)
            logic_prefetch_by_source[source_key] = {
                "observed": source_observed,
                "hits": source_hits,
                "hit_rate": (
                    source_hits / max(source_observed, 1)
                    if source_observed else 0.0
                ),
            }
        return {
            **base,
            "db_path": str(db),
            "total_fires": total_fires,
            "unique_paths": unique_paths,
            "paths_with_hits": paths_with_hits,
            "zero_hit_observed_paths": zero_hit_observed,
            "total_hits": total_hits,
            "hit_rate": (total_hits / max(unique_paths, 1)) if unique_paths else 0.0,
            "local_hit_rate": (total_hits / max(total_fires, 1)) if total_fires else 0.0,
            "last_fired": last_fired,
            "logic_advice_calls": int(logic_row[0] or 0) if logic_row else 0,
            "logic_advice_candidates": logic_candidates,
            "logic_advice_accepted_candidates": logic_accepted,
            "logic_advice_accept_rate": (
                logic_accepted / max(logic_candidates, 1)
                if logic_candidates else 0.0
            ),
            "logic_advice_timeouts": int(logic_row[3] or 0) if logic_row else 0,
            "logic_advice_avg_elapsed_ms": float(logic_row[4] or 0.0) if logic_row else 0.0,
            "logic_advice_live_calls": (
                int(logic_live_row[0] or 0) if logic_live_row else 0
            ),
            "logic_advice_live_candidates": live_candidates,
            "logic_advice_live_accepted_candidates": live_accepted,
            "logic_advice_live_accept_rate": (
                live_accepted / max(live_candidates, 1)
                if live_candidates else 0.0
            ),
            "logic_advice_live_timeouts": (
                int(logic_live_row[3] or 0) if logic_live_row else 0
            ),
            "logic_advice_live_avg_elapsed_ms": (
                float(logic_live_row[4] or 0.0) if logic_live_row else 0.0
            ),
            "logic_prefetch_observed": logic_prefetch_observed,
            "logic_prefetch_hits": logic_prefetch_hits,
            "logic_prefetch_hit_rate": (
                logic_prefetch_hits / max(logic_prefetch_observed, 1)
                if logic_prefetch_observed else 0.0
            ),
            "logic_prefetch_by_source": logic_prefetch_by_source,
            "live_logic_prefetch_observed": live_logic_prefetch_observed,
            "live_logic_prefetch_hits": live_logic_prefetch_hits,
            "live_logic_prefetch_hit_rate": (
                live_logic_prefetch_hits / max(live_logic_prefetch_observed, 1)
                if live_logic_prefetch_observed else 0.0
            ),
            "logic_advice_last_mode": logic_last[0] if logic_last else None,
            "logic_advice_last_status": logic_last[1] if logic_last else None,
            "logic_advice_last_at": logic_last[2] if logic_last else None,
        }
    except Exception:
        return base
    finally:
        try:
            conn.close()
        except Exception:
            pass
