"""Global cross-project tool-result cache for Wizard agent sessions.

Stores deterministic tool outputs keyed on canonical (tool_name, inputs) plus
file-dependency mtimes. One SQLite file at the user level covers every project:
a Read cached from one session is reusable from another.

Design:
  - keys are sha256(tool_name + canonical_input_json). Paths are case-folded
    and slash-normalized on Windows, so "c:\\Users\\X" and "C:/users/x" collide.
  - get() revalidates file_deps mtimes before returning; drift = evict + miss.
  - WAL + autocommit so concurrent agent sessions never block each other.
  - All public functions fail-open: any exception is logged and treated as miss.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

_IS_WIN = sys.platform == "win32"


def _resolve_default_cache_dir() -> Path:
    """Pick a user-level cache dir with Codex/Claude compatibility.

    Priority:
      1) explicit WIZARD_TOOL_CACHE_DIR override
      2) if Codex context detected, prefer ~/.codex/cache
      3) if Claude context detected, prefer ~/.claude/cache
      4) if one legacy dir exists, keep using it
      5) default to ~/.codex/cache for new installs
    """
    explicit = (
        os.environ.get("WIZARD_TOOL_CACHE_DIR")
        or os.environ.get("CODEX_TOOL_CACHE_DIR")
        or os.environ.get("CLAUDE_TOOL_CACHE_DIR")
    )
    if explicit:
        return Path(explicit)

    home = Path.home()
    codex_cache = home / ".codex" / "cache"
    claude_cache = home / ".claude" / "cache"

    in_codex = bool(
        os.environ.get("CODEX_HOME")
        or os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CODEX_SESSION_ID")
    )
    in_claude = bool(
        os.environ.get("CLAUDE_PROJECT_DIR")
        or os.environ.get("CLAUDE_SESSION_ID")
    )

    if in_codex:
        return codex_cache if codex_cache.exists() or not claude_cache.exists() else claude_cache
    if in_claude:
        return claude_cache if claude_cache.exists() or not codex_cache.exists() else codex_cache
    if codex_cache.exists() and not claude_cache.exists():
        return codex_cache
    if claude_cache.exists():
        return claude_cache
    return codex_cache


CACHE_DIR = _resolve_default_cache_dir()
DB_PATH = CACHE_DIR / "tool_cache.sqlite"

# 512 MB cap; ~64 KB SQLite page -> max_page_count ~= 8192
_MAX_PAGE_COUNT = 8192

_LOCAL = threading.local()


def _conn() -> sqlite3.Connection:
    c = getattr(_LOCAL, "conn", None)
    if c is None:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(
            str(DB_PATH),
            check_same_thread=False,
            isolation_level=None,
            timeout=5.0,
        )
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute(f"PRAGMA max_page_count={_MAX_PAGE_COUNT}")
        c.executescript(_SCHEMA)
        # Migrate pre-existing DBs to add the invalidations column if absent.
        try:
            c.execute("ALTER TABLE cache_stats_daily ADD COLUMN invalidations INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass
        # Migrate pre-existing DBs to add the source_agent tag column if absent.
        # Tag identifies which agent ("claude"/"codex"/"unknown") stored the entry,
        # so the user can see cross-agent savings via cache_stats --agent=codex.
        try:
            c.execute("ALTER TABLE tool_cache ADD COLUMN source_agent TEXT NOT NULL DEFAULT 'unknown'")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("CREATE INDEX IF NOT EXISTS tool_cache_agent ON tool_cache(source_agent)")
        except sqlite3.OperationalError:
            pass
        _LOCAL.conn = c
    return c


_SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_cache (
    key TEXT PRIMARY KEY,
    tool_name TEXT NOT NULL,
    canonical_input TEXT NOT NULL,
    output_text TEXT NOT NULL,
    file_deps TEXT,
    project_dir TEXT,
    created_at REAL NOT NULL,
    last_hit_at REAL NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 0,
    bytes_out INTEGER NOT NULL,
    ttl_seconds INTEGER NOT NULL DEFAULT 0,
    source_agent TEXT NOT NULL DEFAULT 'unknown'
);
CREATE INDEX IF NOT EXISTS tool_cache_tool ON tool_cache(tool_name);
CREATE INDEX IF NOT EXISTS tool_cache_last_hit ON tool_cache(last_hit_at);
CREATE INDEX IF NOT EXISTS tool_cache_project ON tool_cache(project_dir);
CREATE INDEX IF NOT EXISTS tool_cache_agent ON tool_cache(source_agent);

-- Reverse index: path -> cache_keys. Primary lookup for invalidate_by_path
-- and a future drift-check path that avoids re-parsing file_deps JSON.
CREATE TABLE IF NOT EXISTS cache_deps (
    cache_key TEXT NOT NULL,
    path TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    PRIMARY KEY (cache_key, path)
);
CREATE INDEX IF NOT EXISTS cache_deps_path ON cache_deps(path);

-- Cascade cache_deps rows when their parent tool_cache row is deleted.
CREATE TRIGGER IF NOT EXISTS tool_cache_delete_cascade
AFTER DELETE ON tool_cache
BEGIN
    DELETE FROM cache_deps WHERE cache_key = OLD.key;
END;

CREATE TABLE IF NOT EXISTS cache_stats_daily (
    date TEXT PRIMARY KEY,
    hits INTEGER NOT NULL DEFAULT 0,
    misses INTEGER NOT NULL DEFAULT 0,
    bytes_saved INTEGER NOT NULL DEFAULT 0,
    invalidations INTEGER NOT NULL DEFAULT 0
);
"""


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _bump_stats(hit: bool, bytes_saved: int = 0) -> None:
    try:
        c = _conn()
        c.execute(
            """
            INSERT INTO cache_stats_daily(date, hits, misses, bytes_saved)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                hits = hits + excluded.hits,
                misses = misses + excluded.misses,
                bytes_saved = bytes_saved + excluded.bytes_saved
            """,
            (_today(), 1 if hit else 0, 0 if hit else 1, bytes_saved),
        )
    except Exception:
        pass


def _normalize_path(p: str) -> str:
    if not p:
        return p
    try:
        n = os.path.normpath(p).replace("\\", "/")
    except Exception:
        n = p
    if _IS_WIN:
        n = n.casefold()
    return n


def _canonicalize(value: Any) -> Any:
    if isinstance(value, str):
        # Heuristic: if it looks like an absolute path on this OS, normalize it.
        if _IS_WIN and len(value) >= 2 and value[1] == ":" and (len(value) == 2 or value[2] in "\\/"):
            return _normalize_path(value)
        if value.startswith("/") or value.startswith("\\"):
            return _normalize_path(value)
        return value
    if isinstance(value, list):
        return [_canonicalize(v) for v in value]
    if isinstance(value, tuple):
        return [_canonicalize(v) for v in value]
    if isinstance(value, dict):
        return {k: _canonicalize(v) for k, v in value.items()}
    return value


# Keys dropped before hashing — ambient fields that don't change behavior.
_IGNORED_KEYS = frozenset({"description", "rerun"})


def canonical_key(tool_name: str, kwargs: dict) -> str:
    clean = {k: v for k, v in kwargs.items() if k not in _IGNORED_KEYS}
    canon = {"tool": tool_name, "args": _canonicalize(clean)}
    blob = json.dumps(canon, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass
class CacheHit:
    key: str
    tool_name: str
    output_text: str
    bytes_out: int
    hit_count: int
    created_at: float
    last_hit_at: float
    source_agent: str = "unknown"


def _stat_dep(path: str) -> Optional[dict]:
    try:
        s = os.stat(path)
        return {"path": _normalize_path(path), "mtime_ns": s.st_mtime_ns, "size": s.st_size}
    except FileNotFoundError:
        return {"path": _normalize_path(path), "mtime_ns": 0, "size": -1}
    except Exception:
        return None


def _deps_fresh(stored_deps_json: Optional[str]) -> bool:
    if not stored_deps_json:
        return True
    try:
        stored = json.loads(stored_deps_json)
    except Exception:
        return False
    if not isinstance(stored, list):
        return False
    for dep in stored:
        if not isinstance(dep, dict):
            return False
        cur = _stat_dep(dep.get("path", ""))
        if cur is None:
            return False
        if cur["mtime_ns"] != dep.get("mtime_ns") or cur["size"] != dep.get("size"):
            return False
    return True


def get(key: str) -> Optional[CacheHit]:
    try:
        c = _conn()
        row = c.execute(
            "SELECT tool_name, output_text, file_deps, created_at, last_hit_at, "
            "hit_count, bytes_out, ttl_seconds, COALESCE(source_agent,'unknown') "
            "FROM tool_cache WHERE key = ?",
            (key,),
        ).fetchone()
        if not row:
            _bump_stats(hit=False)
            return None
        (tool_name, output_text, deps_json, created_at, last_hit_at,
         hit_count, bytes_out, ttl, source_agent) = row
        now = time.time()
        if ttl and now - created_at > ttl:
            c.execute("DELETE FROM tool_cache WHERE key = ?", (key,))
            _bump_stats(hit=False)
            return None
        if not _deps_fresh(deps_json):
            c.execute("DELETE FROM tool_cache WHERE key = ?", (key,))
            _bump_stats(hit=False)
            return None
        c.execute(
            "UPDATE tool_cache SET last_hit_at = ?, hit_count = hit_count + 1 WHERE key = ?",
            (now, key),
        )
        _bump_stats(hit=True, bytes_saved=bytes_out)
        return CacheHit(
            key=key,
            tool_name=tool_name,
            output_text=output_text,
            bytes_out=bytes_out,
            hit_count=hit_count + 1,
            created_at=created_at,
            last_hit_at=now,
            source_agent=source_agent or "unknown",
        )
    except Exception:
        return None


_VALID_AGENTS = frozenset({"claude", "codex", "unknown"})


def _normalize_agent(agent: Optional[str]) -> str:
    if not agent:
        return "unknown"
    a = agent.strip().lower()
    if a in _VALID_AGENTS:
        return a
    return "unknown"


def put(
    key: str,
    tool_name: str,
    canonical_input: str,
    output_text: str,
    file_deps: Optional[Iterable[str]] = None,
    project_dir: Optional[str] = None,
    ttl: int = 0,
    source_agent: Optional[str] = None,
) -> None:
    try:
        now = time.time()
        deps_records: list[dict] = []
        if file_deps:
            deps_records = [d for d in (_stat_dep(p) for p in file_deps) if d is not None]
        deps_json = json.dumps(deps_records, sort_keys=True, ensure_ascii=False) if deps_records else None
        bytes_out = len(output_text.encode("utf-8"))
        normalized_project = _normalize_path(project_dir) if project_dir else None
        agent_tag = _normalize_agent(source_agent)
        c = _conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute(
                """
                INSERT INTO tool_cache(key, tool_name, canonical_input, output_text,
                                       file_deps, project_dir, created_at, last_hit_at,
                                       hit_count, bytes_out, ttl_seconds, source_agent)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    output_text = excluded.output_text,
                    file_deps = excluded.file_deps,
                    project_dir = excluded.project_dir,
                    created_at = excluded.created_at,
                    last_hit_at = excluded.last_hit_at,
                    bytes_out = excluded.bytes_out,
                    ttl_seconds = excluded.ttl_seconds,
                    source_agent = excluded.source_agent
                """,
                (key, tool_name, canonical_input, output_text, deps_json,
                 normalized_project, now, now, bytes_out, ttl, agent_tag),
            )
            # Rebuild the reverse index for this key. Cheap: deps_records is tiny.
            c.execute("DELETE FROM cache_deps WHERE cache_key = ?", (key,))
            if deps_records:
                c.executemany(
                    "INSERT INTO cache_deps(cache_key, path, mtime_ns, size) VALUES(?, ?, ?, ?)",
                    [(key, d["path"], d.get("mtime_ns", 0), d.get("size", -1)) for d in deps_records],
                )
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
        _maybe_evict()
    except Exception:
        pass


def _bump_invalidations(n: int) -> None:
    if n <= 0:
        return
    try:
        c = _conn()
        c.execute(
            """
            INSERT INTO cache_stats_daily(date, hits, misses, bytes_saved, invalidations)
            VALUES (?, 0, 0, 0, ?)
            ON CONFLICT(date) DO UPDATE SET invalidations = invalidations + excluded.invalidations
            """,
            (_today(), n),
        )
    except Exception:
        pass


def invalidate_by_path(path: str) -> int:
    """Delete every cache entry that depends on `path`. Returns count deleted.

    O(log n + k) where k is the number of dependent entries. The reverse index
    (cache_deps) makes this fast enough to call from a PostToolUse hook on
    every Edit/Write/MultiEdit without adding noticeable latency.
    """
    if not path:
        return 0
    try:
        norm = _normalize_path(path)
        c = _conn()
        row = c.execute(
            "SELECT COUNT(*) FROM cache_deps WHERE path = ?", (norm,)
        ).fetchone()
        candidates = row[0] if row else 0
        if candidates == 0:
            return 0
        deleted = c.execute(
            """
            DELETE FROM tool_cache
            WHERE key IN (SELECT cache_key FROM cache_deps WHERE path = ?)
            """,
            (norm,),
        ).rowcount
        _bump_invalidations(deleted)
        return deleted
    except Exception:
        return 0


def invalidate_by_project(
    project_dir: str,
    tool_names: Optional[Iterable[str]] = ("Grep", "Glob", "Bash"),
) -> int:
    """Purge cache entries for a project scoped to the given tool set.

    Intended to be called after Edit/Write/MultiEdit: Grep/Glob/Bash results
    depend on unlisted tree state that the mtime+size reverse-index check
    cannot see, so the safe move on any edit is to drop them in the affected
    project and let them re-populate on demand. Read entries are handled by
    invalidate_by_path and are NOT purged here (they are per-file, not tree).
    """
    if not project_dir:
        return 0
    try:
        norm = _normalize_path(project_dir)
        c = _conn()
        if not tool_names:
            deleted = c.execute(
                "DELETE FROM tool_cache WHERE project_dir = ?", (norm,)
            ).rowcount
        else:
            names = tuple(tool_names)
            placeholders = ",".join("?" * len(names))
            deleted = c.execute(
                f"DELETE FROM tool_cache WHERE project_dir = ? AND tool_name IN ({placeholders})",
                (norm, *names),
            ).rowcount
        _bump_invalidations(deleted)
        return deleted
    except Exception:
        return 0


def invalidate_by_dir(
    project_dir: str,
    affected_dir: str,
    tool_names: tuple[str, ...] = ("Grep", "Glob", "Bash"),
) -> int:
    """Purge entries whose search scope overlaps `affected_dir`.

    For entries with an explicit path in canonical_input, only invalidate
    when the entry's path is an ancestor of affected_dir or vice versa.
    Entries without a discoverable path are conservatively purged.
    """
    if not project_dir or not affected_dir:
        return 0
    try:
        norm_proj = _normalize_path(project_dir)
        norm_dir = _normalize_path(affected_dir).rstrip("/") + "/"
        c = _conn()
        names = tuple(tool_names)
        placeholders = ",".join("?" * len(names))
        rows = c.execute(
            f"SELECT key, canonical_input FROM tool_cache "
            f"WHERE project_dir = ? AND tool_name IN ({placeholders})",
            (norm_proj, *names),
        ).fetchall()
        if not rows:
            return 0
        keys_to_delete: list[str] = []
        for key, ci in rows:
            entry_path = ""
            try:
                args = json.loads(ci)
                raw = args.get("path") or ""
                if raw:
                    entry_path = _normalize_path(raw).rstrip("/") + "/"
            except Exception:
                pass
            if not entry_path:
                keys_to_delete.append(key)
                continue
            if norm_dir.startswith(entry_path) or entry_path.startswith(norm_dir):
                keys_to_delete.append(key)
        if not keys_to_delete:
            return 0
        ph = ",".join("?" * len(keys_to_delete))
        deleted = c.execute(
            f"DELETE FROM tool_cache WHERE key IN ({ph})",
            keys_to_delete,
        ).rowcount
        _bump_invalidations(deleted)
        return deleted
    except Exception:
        return 0


_EVICT_THRESHOLD = 5000
_EVICT_RATIO = 0.20
_EVICT_ZERO_HIT_DAYS = 7
_last_evict_check = 0.0
_EVICT_CHECK_INTERVAL = 60


def _maybe_evict() -> None:
    global _last_evict_check
    now = time.time()
    if now - _last_evict_check < _EVICT_CHECK_INTERVAL:
        return
    _last_evict_check = now
    try:
        c = _conn()
        count = c.execute("SELECT COUNT(*) FROM tool_cache").fetchone()[0]
        if count <= _EVICT_THRESHOLD:
            return
        cutoff = now - _EVICT_ZERO_HIT_DAYS * 86400
        c.execute(
            "DELETE FROM tool_cache WHERE hit_count = 0 AND created_at < ?",
            (cutoff,),
        )
        remaining = c.execute("SELECT COUNT(*) FROM tool_cache").fetchone()[0]
        if remaining > _EVICT_THRESHOLD:
            to_delete = int(remaining * _EVICT_RATIO)
            c.execute(
                "DELETE FROM tool_cache WHERE key IN ("
                "  SELECT key FROM tool_cache ORDER BY last_hit_at ASC LIMIT ?"
                ")",
                (to_delete,),
            )
        c.execute("PRAGMA incremental_vacuum")
    except Exception:
        pass


def stats(since_days: int = 7, agent: Optional[str] = None) -> dict:
    """Return cross-agent or per-agent cache statistics.

    The `agent` filter scopes per_tool / top_keys / per_agent counters to a
    single agent ("claude" or "codex"). The daily hits/misses counters come
    from the cache_stats_daily aggregator which is not tagged by agent, so
    those remain global for now and are reported alongside the filtered view.
    """
    try:
        c = _conn()
        agent_norm = _normalize_agent(agent) if agent else None
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - since_days * 86400))
        totals = c.execute(
            """
            SELECT COALESCE(SUM(hits),0), COALESCE(SUM(misses),0),
                   COALESCE(SUM(bytes_saved),0),
                   COALESCE(SUM(invalidations),0)
            FROM cache_stats_daily WHERE date >= ?
            """,
            (cutoff,),
        ).fetchone()
        hits, misses, bytes_saved, invalidations = totals or (0, 0, 0, 0)
        total = hits + misses
        hit_rate = (hits / total) if total else 0.0

        # Per-agent entry/byte counters give the user the "Codex savings" view.
        per_agent_rows = c.execute(
            """
            SELECT COALESCE(source_agent,'unknown') AS a,
                   COUNT(*) AS n, COALESCE(SUM(hit_count),0) AS h,
                   COALESCE(SUM(bytes_out),0) AS b
            FROM tool_cache
            GROUP BY a
            ORDER BY h DESC
            """
        ).fetchall()
        per_agent = [
            {"agent": a, "entries": n, "hits": h, "bytes": b}
            for (a, n, h, b) in per_agent_rows
        ]

        if agent_norm:
            per_tool_rows = c.execute(
                """
                SELECT tool_name, COUNT(*) AS n, SUM(hit_count) AS hits,
                       SUM(bytes_out) AS total_bytes
                FROM tool_cache
                WHERE source_agent = ?
                GROUP BY tool_name
                ORDER BY hits DESC
                """,
                (agent_norm,),
            ).fetchall()
            top = c.execute(
                """
                SELECT tool_name, hit_count, bytes_out, last_hit_at, canonical_input,
                       COALESCE(source_agent,'unknown') AS a
                FROM tool_cache
                WHERE source_agent = ?
                ORDER BY hit_count DESC
                LIMIT 20
                """,
                (agent_norm,),
            ).fetchall()
        else:
            per_tool_rows = c.execute(
                """
                SELECT tool_name, COUNT(*) AS n, SUM(hit_count) AS hits,
                       SUM(bytes_out) AS total_bytes
                FROM tool_cache
                GROUP BY tool_name
                ORDER BY hits DESC
                """
            ).fetchall()
            top = c.execute(
                """
                SELECT tool_name, hit_count, bytes_out, last_hit_at, canonical_input,
                       COALESCE(source_agent,'unknown') AS a
                FROM tool_cache
                ORDER BY hit_count DESC
                LIMIT 20
                """
            ).fetchall()

        db_size = DB_PATH.stat().st_size if DB_PATH.exists() else 0

        result = {
            "window_days": since_days,
            "hits": hits,
            "misses": misses,
            "invalidations": invalidations,
            "hit_rate": round(hit_rate, 4),
            "bytes_saved": bytes_saved,
            "kb_saved": round(bytes_saved / 1024, 1),
            "db_bytes": db_size,
            "agent_filter": agent_norm or "all",
            "per_agent": per_agent,
            "per_tool": [
                {"tool": t, "entries": n, "hits": h or 0, "bytes": b or 0}
                for (t, n, h, b) in per_tool_rows
            ],
            "top_keys": [
                {
                    "tool": t,
                    "hit_count": h,
                    "bytes": b,
                    "last_hit_age_s": round(time.time() - lh, 1) if lh else None,
                    "input_preview": (ci[:120] + "...") if ci and len(ci) > 120 else ci,
                    "agent": a,
                }
                for (t, h, b, lh, ci, a) in top
            ],
        }
        return result
    except Exception as exc:
        return {"error": str(exc)}


def clear(
    older_than_days: Optional[int] = None,
    tool_name: Optional[str] = None,
    project_dir: Optional[str] = None,
    agent: Optional[str] = None,
) -> dict:
    try:
        c = _conn()
        where = []
        params: list[Any] = []
        if older_than_days is not None:
            where.append("created_at < ?")
            params.append(time.time() - older_than_days * 86400)
        if tool_name:
            where.append("tool_name = ?")
            params.append(tool_name)
        if project_dir:
            where.append("project_dir = ?")
            params.append(_normalize_path(project_dir))
        if agent:
            where.append("source_agent = ?")
            params.append(_normalize_agent(agent))
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        before = c.execute("SELECT COUNT(*) FROM tool_cache" + clause, params).fetchone()[0]
        c.execute("DELETE FROM tool_cache" + clause, params)
        return {"deleted": before}
    except Exception as exc:
        return {"error": str(exc)}


def inspect(tool_name: str, input_json: str, agent: Optional[str] = None) -> dict:
    try:
        kwargs = json.loads(input_json) if input_json else {}
    except Exception:
        return {"error": "invalid input_json"}
    key = canonical_key(tool_name, kwargs)
    try:
        c = _conn()
        row = c.execute(
            "SELECT file_deps, created_at, last_hit_at, hit_count, bytes_out, "
            "ttl_seconds, COALESCE(source_agent,'unknown') "
            "FROM tool_cache WHERE key = ?",
            (key,),
        ).fetchone()
        if not row:
            return {"key": key, "exists": False, "agent_filter": _normalize_agent(agent) if agent else "all"}
        deps_json, created_at, last_hit_at, hit_count, bytes_out, ttl, stored_agent = row
        if agent:
            agent_norm = _normalize_agent(agent)
            if stored_agent != agent_norm:
                return {
                    "key": key,
                    "exists": False,
                    "agent_filter": agent_norm,
                    "stored_agent": stored_agent,
                    "reason": "entry exists but source_agent mismatch",
                }
        return {
            "key": key,
            "exists": True,
            "created_at": created_at,
            "last_hit_at": last_hit_at,
            "hit_count": hit_count,
            "bytes_out": bytes_out,
            "ttl_seconds": ttl,
            "deps_fresh": _deps_fresh(deps_json),
            "file_deps": json.loads(deps_json) if deps_json else [],
            "source_agent": stored_agent,
            "agent_filter": _normalize_agent(agent) if agent else "all",
        }
    except Exception as exc:
        return {"error": str(exc)}


def cached(
    tool_name: str,
    file_deps_fn: Optional[Callable[..., Iterable[str]]] = None,
    ttl: int = 0,
    project_dir_fn: Optional[Callable[..., Optional[str]]] = None,
    source_agent: Optional[str] = None,
):
    """Decorator. Memoizes a function's return value in the global cache.

    The function must accept keyword arguments (or be callable with them); positional
    arguments are converted to kwargs via co_varnames. Return value must be JSON-
    serializable (we store the repr string). If serialization fails, we skip caching.
    """

    def decorate(fn):
        varnames = fn.__code__.co_varnames[: fn.__code__.co_argcount]

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            merged = dict(kwargs)
            for name, val in zip(varnames, args):
                merged.setdefault(name, val)
            key = canonical_key(tool_name, merged)
            hit = get(key)
            if hit is not None:
                try:
                    return json.loads(hit.output_text)
                except Exception:
                    return hit.output_text
            result = fn(*args, **kwargs)
            try:
                output_text = json.dumps(result, ensure_ascii=False, default=str)
            except Exception:
                return result
            deps = None
            try:
                if file_deps_fn is not None:
                    deps = list(file_deps_fn(**merged))
            except Exception:
                deps = None
            project_dir = None
            try:
                if project_dir_fn is not None:
                    project_dir = project_dir_fn(**merged)
            except Exception:
                project_dir = None
            put(
                key,
                tool_name,
                json.dumps(merged, sort_keys=True, ensure_ascii=False, default=str),
                output_text,
                file_deps=deps,
                project_dir=project_dir,
                ttl=ttl,
                source_agent=source_agent,
            )
            return result

        wrapper.__wrapped__ = fn
        return wrapper

    return decorate


def warm(paths: list[str], project_dir: Optional[str] = None) -> dict:
    """Proactively load files into the cache under a synthetic Read key.

    This doesn't actually pre-stage content for Claude Code's Read tool (the hook
    does that on demand), but it DOES touch stat() for every path so the first
    real Read benefits from warm OS-level page cache.
    """
    touched = 0
    missing = 0
    for p in paths or []:
        try:
            if os.path.isfile(p):
                # Force the OS to page in the file so the subsequent Read is fast.
                with open(p, "rb") as fh:
                    _ = fh.read(1024 * 64)
                touched += 1
            else:
                missing += 1
        except Exception:
            missing += 1
    return {"touched": touched, "missing": missing, "project_dir": project_dir}
