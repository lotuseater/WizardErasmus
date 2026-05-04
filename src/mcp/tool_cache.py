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
import secrets
import shlex
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

_IS_WIN = sys.platform == "win32"


def _cache_db_signal(db_path: Path) -> tuple[int, int]:
    """Return (useful_rows, bytes) for a candidate shared cache DB.

    Resolver-time checks must be cheap and fail-open: malformed, locked, or
    schema-only DBs count as zero useful rows, but still report file size for
    deterministic tie-breaking.
    """
    try:
        size = db_path.stat().st_size
    except OSError:
        return 0, 0
    rows = 0
    conn: sqlite3.Connection | None = None
    try:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=0.25)
        for table in ("tool_cache", "project_cache_state"):
            try:
                value = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                rows += int((value or (0,))[0] or 0)
            except sqlite3.DatabaseError:
                continue
    except sqlite3.DatabaseError:
        rows = 0
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return rows, size


def _resolve_default_cache_dir() -> Path:
    """Pick a user-level cache dir with Codex/Claude compatibility.

    Priority:
      1) explicit WIZARD_TOOL_CACHE_DIR override
      2) keep using whichever existing DB has useful cache/project rows
      3) for new/schema-only DBs, prefer Codex's DB if present
      4) otherwise keep using a legacy Claude DB if present
      5) for new DBs, pick the active agent's default cache dir
      6) if one legacy dir exists, keep using it
      7) default to ~/.codex/cache for new installs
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

    codex_db = codex_cache / "tool_cache.sqlite"
    claude_db = claude_cache / "tool_cache.sqlite"

    # Keep one machine-wide DB once either agent has created it. This prevents
    # Codex from cold-starting in an empty/schema-only ~/.codex/cache DB while
    # Claude's populated legacy DB already holds the shared tool results.
    codex_rows, codex_bytes = _cache_db_signal(codex_db)
    claude_rows, claude_bytes = _cache_db_signal(claude_db)
    if codex_rows > 0 or claude_rows > 0:
        if codex_rows >= claude_rows and codex_rows > 0:
            return codex_cache
        return claude_cache
    if codex_bytes > 0:
        return codex_cache
    if claude_bytes > 0:
        return claude_cache

    if in_codex:
        return codex_cache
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
        # Migrate pre-existing DBs to add session_scope for subagent visibility
        # (Phase D, 2026-04-17). Never part of the cache key; write-only tag.
        try:
            c.execute("ALTER TABLE tool_cache ADD COLUMN session_scope TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("CREATE INDEX IF NOT EXISTS tool_cache_session ON tool_cache(session_scope)")
        except sqlite3.OperationalError:
            pass
        # T1.4 (2026-04-17): segregate synthetic test traffic from production
        # stats. Rows tagged 'test' are excluded from stats() by default so
        # the Claude_Cache_Audit hit-rate numbers reflect real user workflows,
        # not unit-test fixtures.
        try:
            c.execute("ALTER TABLE tool_cache ADD COLUMN source_trust TEXT NOT NULL DEFAULT 'prod'")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("CREATE INDEX IF NOT EXISTS tool_cache_trust ON tool_cache(source_trust)")
        except sqlite3.OperationalError:
            pass
        # Phase C (2026-04-19): sub-category tag for cache_miss_reasons rows.
        # Lets `size_gate`, `full_clear_blocked`, and future structural-block
        # reasons share the parent `disabled_for_tool` reason while remaining
        # distinguishable in telemetry (`SELECT reason, tag, COUNT(*) ...`).
        try:
            c.execute("ALTER TABLE cache_miss_reasons ADD COLUMN tag TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("CREATE INDEX IF NOT EXISTS cache_miss_reasons_tag ON cache_miss_reasons(tag)")
        except sqlite3.OperationalError:
            pass
        # 2026-04 Grep telemetry: privacy-safe repeat fingerprint. The
        # fingerprint is salted locally and never stores raw patterns/paths.
        try:
            c.execute("ALTER TABLE cache_miss_reasons ADD COLUMN key_hash TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("CREATE INDEX IF NOT EXISTS cache_miss_reasons_key_hash ON cache_miss_reasons(key_hash)")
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

-- Per-miss reason log. Populated by get() (ttl_expired, file_dep_changed,
-- no_entry) and by pretool_cache_hook (disabled_for_tool, key_not_canonical,
-- tree_mutated). Drives Phase C decisions: which TTLs to raise, which tools
-- to add to the Bash whitelist, which file-dep policies are too tight.
-- ``tag`` (nullable): sub-category to distinguish structural blocks that
-- share the same ``reason``. For instance Phase C emits
-- (reason='disabled_for_tool', tag='size_gate') for the size-aware write
-- gate and (reason='disabled_for_tool', tag='full_clear_blocked') for the
-- cache_clear foot-gun guard. Old callers that pass no tag get NULL.
CREATE TABLE IF NOT EXISTS cache_miss_reasons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    ts REAL NOT NULL,
    tag TEXT,
    key_hash TEXT
);
CREATE INDEX IF NOT EXISTS cache_miss_reasons_tool ON cache_miss_reasons(tool_name);
CREATE INDEX IF NOT EXISTS cache_miss_reasons_reason ON cache_miss_reasons(reason);
CREATE INDEX IF NOT EXISTS cache_miss_reasons_ts ON cache_miss_reasons(ts);
CREATE INDEX IF NOT EXISTS cache_miss_reasons_tag ON cache_miss_reasons(tag);

CREATE TABLE IF NOT EXISTS project_cache_state (
    project_dir TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    repo_root TEXT NOT NULL,
    remote_url TEXT,
    first_seen_at REAL NOT NULL,
    last_warmed_at REAL NOT NULL,
    warm_count INTEGER NOT NULL DEFAULT 0,
    baseline_paths TEXT NOT NULL DEFAULT '[]',
    hot_paths TEXT NOT NULL DEFAULT '[]',
    last_agent TEXT NOT NULL DEFAULT 'unknown',
    last_session TEXT
);
CREATE INDEX IF NOT EXISTS project_cache_state_last_warmed
    ON project_cache_state(last_warmed_at);
"""

_MISS_REASONS = frozenset({
    "no_entry",
    "ttl_expired",
    "file_dep_changed",
    "tree_mutated",
    "disabled_for_tool",
    "key_not_canonical",
    "stored",
    "skip_tiny",
    "skip_empty",
    "skip_error",
    "skip_size_gate",
})
_STORE_EVENT_REASONS = frozenset({
    "stored",
    "skip_tiny",
    "skip_empty",
    "skip_error",
    "skip_size_gate",
})


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _normalize_miss_tag(tag: Optional[str]) -> Optional[str]:
    if not tag:
        return None
    text = str(tag).strip().lower()
    if not text:
        return None
    out = []
    for ch in text[:96]:
        if ch.isalnum() or ch in (":", "-", "_", "+"):
            out.append(ch)
        elif ch.isspace():
            out.append("-")
        else:
            out.append("-")
    compact = "".join(out).strip("-")
    return compact or None


def _telemetry_salt() -> bytes:
    env = os.environ.get("WIZARD_TOOL_CACHE_TELEMETRY_SALT")
    if env:
        return env.encode("utf-8", "ignore")
    path = CACHE_DIR / "telemetry_salt"
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                return text.encode("utf-8", "ignore")
        text = secrets.token_hex(32)
        path.write_text(text, encoding="utf-8")
        return text.encode("utf-8")
    except Exception:
        # Last-resort fallback still avoids storing raw patterns/paths; it is
        # less private than the persisted salt only if the local cache DB is
        # exfiltrated and the attacker can brute-force likely low-entropy keys.
        return b"wizard-tool-cache-telemetry-v1"


def _key_fingerprint(key: Optional[str] = None, key_hash: Optional[str] = None) -> Optional[str]:
    if key_hash:
        return _normalize_miss_tag(key_hash)
    if not key:
        return None
    try:
        digest = hashlib.sha256(_telemetry_salt() + str(key).encode("utf-8", "ignore")).hexdigest()
        return digest[:24]
    except Exception:
        return None


def record_miss_reason(
    tool_name: Optional[str],
    reason: str,
    tag: Optional[str] = None,
    *,
    key: Optional[str] = None,
    key_hash: Optional[str] = None,
) -> None:
    """Log why a cache lookup missed. Fail-open, bounded cost.

    Called from inside get() for internal reasons (no_entry, ttl_expired,
    file_dep_changed) and from pretool_cache_hook for external reasons
    (disabled_for_tool, key_not_canonical, tree_mutated). Populates the
    cache_miss_reasons table which cache_stats(breakdown='miss_reasons')
    aggregates for Phase-C tuning.

    Phase C (2026-04-19): optional ``tag`` sub-categorizes structural
    blocks that share the same ``reason``. Examples:
      - (disabled_for_tool, size_gate)          — put() refused an
        oversized output because hit_prob_score < HIT_PROB_FLOOR
      - (disabled_for_tool, full_clear_blocked) — wizard_mcp_server
        cache_clear refused an unqualified wipe
    Legacy callers that pass no ``tag`` store NULL and behave identically
    to before.
    """
    if not reason or reason not in _MISS_REASONS:
        return
    try:
        c = _conn()
        c.execute(
            "INSERT INTO cache_miss_reasons(tool_name, reason, ts, tag, key_hash) "
            "VALUES(?, ?, ?, ?, ?)",
            (
                (tool_name or "unknown"),
                reason,
                time.time(),
                _normalize_miss_tag(tag),
                _key_fingerprint(key=key, key_hash=key_hash),
            ),
        )
    except Exception:
        pass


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


def _current_project_dir() -> str:
    return (
        os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )


def _absolute_search_root(path_value: Any) -> str:
    raw = str(path_value or "").strip()
    base = _current_project_dir()
    try:
        if raw:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = Path(base).expanduser() / path
        else:
            path = Path(base).expanduser()
        return _normalize_path(str(path.resolve(strict=False)))
    except Exception:
        if raw and os.path.isabs(raw):
            return _normalize_path(raw)
        return _normalize_path(os.path.abspath(os.path.join(base, raw or ".")))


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


# T2.2: Bash normalization. Kept local to avoid cross-package imports
# from hooks/ into tool_cache.py (hooks is only importable when its
# directory is on sys.path, which is hook-invocation-only). Pattern
# mirrors hooks.cache_config._normalize_bash_for_cache — keep them in
# sync when either end changes.
import re as _re
# B1 (telemetry row 1 — Bash disabled_for_tool 732/43.2%): mirror the
# semicolon-separator extension from hooks/cache_config.py. Must stay in
# sync with that module's _CD_PREFIX_RE — canonical_key and the hook's
# classifier both apply this prefix-strip.
_CD_PREFIX_RE = _re.compile(
    r'^cd\s+(?:"[^"]*"|\'[^\']*\'|\S+)\s*(?:&&|;)\s*(.+)$'
)
_SAFE_PIPE_RE = _re.compile(
    r'^(.+?)\s*\|\s*(?:head|tail|wc)(?:\s+[\-\w]+)*\s*$'
)
_SAFE_SELECT_OBJECT_PIPE_RE = _re.compile(
    r'^(.+?)\s*\|\s*select-object(?:\s+-skip\s+\d+)?(?:\s+-first\s+\d+)?\s*$',
    _re.IGNORECASE,
)

_GIT_C_PREFIX_RE = _re.compile(
    r'^git\s+-C\s+(?:"([^"]*)"|\'([^\']*)\'|(\S+))\s+(.+)$',
    _re.IGNORECASE,
)


def _normalize_bash_command(command: str) -> str:
    c = (command or "").strip()
    if not c:
        return c
    m = _CD_PREFIX_RE.match(c)
    if m:
        c = m.group(1).strip()
    m2 = _SAFE_PIPE_RE.match(c)
    if m2:
        c = m2.group(1).strip()
    m3 = _SAFE_SELECT_OBJECT_PIPE_RE.match(c)
    if m3:
        c = m3.group(1).strip()
    m4 = _GIT_C_PREFIX_RE.match(c)
    if m4:
        path = next((group for group in m4.groups()[:3] if group is not None), "")
        rest = m4.group(4).strip()
        if rest:
            try:
                repo_path = os.path.normcase(os.path.abspath(os.path.expanduser(path.strip("'\""))))
                current_project = os.path.normcase(
                    os.path.abspath(
                        os.path.expanduser(
                            os.environ.get("CLAUDE_PROJECT_DIR")
                            or os.environ.get("CODEX_PROJECT_DIR")
                            or os.getcwd()
                        )
                    )
                )
            except Exception:
                repo_path = ""
                current_project = ""
            if repo_path and repo_path == current_project:
                c = f"git {rest}"
            elif repo_path:
                c = f"git -C {shlex.quote(repo_path)} {rest}"
    return c


def _normalize_glob_args(clean: dict) -> dict:
    """Normalize Glob search roots to absolute paths for system-wide reuse."""
    out = dict(clean)
    out["path"] = _absolute_search_root(out.get("path"))
    return out


def _normalize_grep_args(clean: dict) -> dict:
    """B4 (telemetry row 4 — Grep no_entry 123/7.3%): tool-specific
    key-normalization so semantically identical Grep calls hash to the
    same key.

    Three folds, each documented on the Grep tool surface:

    1. ``-C`` is an alias for ``context``; Claude sometimes sends one
       form, sometimes the other. Collapse to ``context``.
    2. ``-n`` defaults to ``True``; an explicit ``-n: True`` must
       hash identically to its absence. An explicit ``-n: False`` is
       a real override and is preserved.
    3. ``path`` is often missing or relative. Convert the search root to an
       absolute path so the system-wide cache can safely share hits for the
       same real tree and never collide for ``src`` across different repos.

    Guarded to Grep only so tools with their own meaning for ``path``
    (e.g. a user-defined MCP tool that treats ``path`` as an opaque
    label) stay untouched.
    """
    out = dict(clean)
    # (1) -C / --context alias fold
    if "-C" in out:
        if "context" not in out:
            out["context"] = out["-C"]
        out.pop("-C", None)
    # (2) drop -n when it equals the documented default (True).
    if out.get("-n") is True:
        out.pop("-n", None)
    # (3) absolute search root: missing path means current project/workdir.
    out["path"] = _absolute_search_root(out.get("path"))
    return out


def canonical_key(tool_name: str, kwargs: dict) -> str:
    clean = {k: v for k, v in kwargs.items() if k not in _IGNORED_KEYS}
    # T2.2: fold equivalent Bash forms to the same key. Must happen before
    # _canonicalize path-rewrites and before JSON serialization so `cd X &&
    # git status` and `git status` hash identically. Guarded by a local
    # import so unit tests that exercise canonical_key in isolation don't
    # drag the hooks package in unless Bash is actually the tool.
    if tool_name == "Bash" and isinstance(clean.get("command"), str):
        clean = dict(clean)
        clean["command"] = _normalize_bash_command(clean["command"])
        # Read-only shell outputs such as `git status` are project state.
        # Scope Bash keys to the current project so a hit from one repo cannot
        # satisfy the same command in another repo.
        clean.setdefault("__project_dir", _current_project_dir())
    # B4: Grep-specific key folds. Applied before _canonicalize so the
    # normalized `path` survives the generic absolute-path rewriter.
    if tool_name == "Grep":
        clean = _normalize_grep_args(clean)
    # B5: Glob — drop empty `path` so None / "" / missing all hash
    # identically. Pattern-only Glob calls are the common case.
    if tool_name == "Glob":
        clean = _normalize_glob_args(clean)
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


# B3 (telemetry rows 2+6 — Read no_entry 475/28.1% + file_dep_changed
# 40/2.4%): cap at 256 KB above which content hashing becomes too
# expensive to justify the hit-rate win. Small files (source code,
# configs, tests) dominate Read traffic; the same file saved with no
# real change (format-on-save, `git checkout` of the same revision)
# bumps mtime without changing content and today evicts uselessly.
_CONTENT_HASH_BYTES_CAP = 256 * 1024

# Phase C — size-aware write policy ---------------------------------------
# Cap beyond which an output is only stored if the (tool, project) combo
# has empirical evidence of reuse. 256 KiB (262 144 B) matches
# _CONTENT_HASH_BYTES_CAP on purpose: above this size we're already outside
# the content-hash fallback lane, and a single oversized entry with a poor
# hit prospect tends to crowd out several small high-hit-rate entries after
# eviction. Mirrored in hooks/cache_config.py SIZE_POLICY_THRESHOLD_BYTES
# — telemetry-review changes should land there first to preserve one source
# of truth.
_SIZE_CEILING_BYTES = 262_144  # 256 KiB

# Laplace-smoothed hit probability below which an oversized output is
# dropped. Matches the uninformed prior (α/(α+β) = 1/4) so a brand-new
# (tool, project) combination sits exactly on the threshold and the
# first few large outputs can build evidence. Only when accumulated
# data drives the posterior strictly below 0.25 does the gate fire.
# Mirrored in hooks/cache_config.py HIT_PROB_FLOOR.
_HIT_PROB_THRESHOLD = 0.25


def _read_content_hash(path: str, max_bytes: int = _CONTENT_HASH_BYTES_CAP) -> Optional[str]:
    """Return sha256 hexdigest of the file bytes, or None if the file is
    unreadable or exceeds ``max_bytes``. Double-checks the size during the
    read to avoid TOCTOU races where the file grew between the _stat_dep
    size check and the actual read.
    """
    try:
        h = hashlib.sha256()
        n = 0
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(64 * 1024)
                if not chunk:
                    break
                n += len(chunk)
                if n > max_bytes:
                    return None
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


def _stat_dep(path: str) -> Optional[dict]:
    """mtime + size snapshot. Used on the hot get() path where reading the
    whole file for every freshness check would be prohibitive."""
    try:
        s = os.stat(path)
        return {"path": _normalize_path(path), "mtime_ns": s.st_mtime_ns, "size": s.st_size}
    except FileNotFoundError:
        return {"path": _normalize_path(path), "mtime_ns": 0, "size": -1}
    except Exception:
        return None


def _stat_dep_with_hash(path: str) -> Optional[dict]:
    """Same as ``_stat_dep`` but also stamps a ``sha256`` field when the
    file is small enough (``<= _CONTENT_HASH_BYTES_CAP``). Used on the
    write (``put``) path so the stored deps record carries content-hash
    evidence for the ``_deps_fresh`` fallback. Hot-path reads keep using
    the lighter ``_stat_dep`` and only compute the hash on mtime drift.
    """
    rec = _stat_dep(path)
    if rec is None:
        return None
    size = rec.get("size", -1)
    if isinstance(size, int) and 0 <= size <= _CONTENT_HASH_BYTES_CAP:
        digest = _read_content_hash(path)
        if digest is not None:
            rec["sha256"] = digest
    return rec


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
        if cur["mtime_ns"] == dep.get("mtime_ns") and cur["size"] == dep.get("size"):
            continue  # fast path: mtime + size unchanged, no hash needed
        # B3 fallback: mtime or size drifted. If the stored record has a
        # sha256 and the live file is still under the size cap, recompute
        # the hash and compare. A matching hash means same content — treat
        # dep as fresh despite the mtime bump. Any mismatch or absence of
        # a stored hash falls through to the existing eviction path.
        stored_hash = dep.get("sha256")
        cur_size = cur.get("size", -1)
        if (
            stored_hash
            and isinstance(cur_size, int)
            and 0 <= cur_size <= _CONTENT_HASH_BYTES_CAP
        ):
            cur_hash = _read_content_hash(dep.get("path", ""))
            if cur_hash == stored_hash:
                continue
        return False
    return True


def _load_entry(
    key: str,
    tool_name_hint: Optional[str] = None,
    *,
    bump_hit: bool,
    record_miss: bool,
    miss_tag: Optional[str] = None,
) -> Optional[CacheHit]:
    try:
        c = _conn()
        row = c.execute(
            "SELECT tool_name, output_text, file_deps, created_at, last_hit_at, "
            "hit_count, bytes_out, ttl_seconds, COALESCE(source_agent,'unknown') "
            "FROM tool_cache WHERE key = ?",
            (key,),
        ).fetchone()
        if not row:
            if record_miss:
                _bump_stats(hit=False)
                record_miss_reason(tool_name_hint, "no_entry", tag=miss_tag, key=key)
            return None
        (tool_name, output_text, deps_json, created_at, last_hit_at,
         hit_count, bytes_out, ttl, source_agent) = row
        now = time.time()
        if ttl and now - created_at > ttl:
            c.execute("DELETE FROM tool_cache WHERE key = ?", (key,))
            if record_miss:
                _bump_stats(hit=False)
                record_miss_reason(tool_name, "ttl_expired", key=key)
            return None
        if not _deps_fresh(deps_json):
            c.execute("DELETE FROM tool_cache WHERE key = ?", (key,))
            if record_miss:
                _bump_stats(hit=False)
                record_miss_reason(tool_name, "file_dep_changed", key=key)
            return None
        effective_last_hit = last_hit_at
        effective_hit_count = hit_count
        if bump_hit:
            c.execute(
                "UPDATE tool_cache SET last_hit_at = ?, hit_count = hit_count + 1 WHERE key = ?",
                (now, key),
            )
            _bump_stats(hit=True, bytes_saved=bytes_out)
            effective_last_hit = now
            effective_hit_count = hit_count + 1
        return CacheHit(
            key=key,
            tool_name=tool_name,
            output_text=output_text,
            bytes_out=bytes_out,
            hit_count=effective_hit_count,
            created_at=created_at,
            last_hit_at=effective_last_hit,
            source_agent=source_agent or "unknown",
        )
    except Exception:
        return None


def get(
    key: str,
    tool_name_hint: Optional[str] = None,
    miss_tag: Optional[str] = None,
) -> Optional[CacheHit]:
    return _load_entry(
        key,
        tool_name_hint,
        bump_hit=True,
        record_miss=True,
        miss_tag=miss_tag,
    )


def probe(key: str, tool_name_hint: Optional[str] = None) -> Optional[CacheHit]:
    """Freshness-check an entry without changing counters or miss telemetry.

    Used by cache-warming paths that need to know whether a reusable whole-file
    Read entry already exists. A probe still evicts stale rows, but it does not
    count as either a cache miss or a cache hit because no tool call was
    avoided yet.
    """
    return _load_entry(key, tool_name_hint, bump_hit=False, record_miss=False)


def record_hit(hit: CacheHit) -> CacheHit:
    """Credit a real hit against an already-found fresh cache entry.

    Slice fallbacks first prove a whole-file entry is fresh via ``probe()`` and
    only then attempt to derive the requested slice. When that derivation
    succeeds, this helper applies the normal hit accounting to the backing row:
    increment ``hit_count``, refresh ``last_hit_at``, and add ``bytes_saved``
    using the backing entry's stored ``bytes_out``.
    """
    try:
        now = time.time()
        c = _conn()
        updated = c.execute(
            "UPDATE tool_cache SET last_hit_at = ?, hit_count = hit_count + 1 WHERE key = ?",
            (now, hit.key),
        ).rowcount
        if updated:
            _bump_stats(hit=True, bytes_saved=hit.bytes_out)
            return CacheHit(
                key=hit.key,
                tool_name=hit.tool_name,
                output_text=hit.output_text,
                bytes_out=hit.bytes_out,
                hit_count=hit.hit_count + 1,
                created_at=hit.created_at,
                last_hit_at=now,
                source_agent=hit.source_agent,
            )
    except Exception:
        pass
    return hit


def count_hit(key: str, tool_name_hint: Optional[str] = None) -> Optional[CacheHit]:
    """Count a cache hit when the caller already knows a miss must stay silent.

    Used by slice-fallback paths: the exact slice key already missed once, so
    re-checking the backing whole-file key must not log a second `no_entry`.
    When the backing entry exists, we still want normal hit accounting on that
    row (`hit_count`, `last_hit_at`, daily `hits`, and `bytes_saved`).
    """
    return _load_entry(key, tool_name_hint, bump_hit=True, record_miss=False)


_VALID_AGENTS = frozenset({"claude", "codex", "unknown"})


def _normalize_agent(agent: Optional[str]) -> str:
    if not agent:
        return "unknown"
    a = agent.strip().lower()
    if a in _VALID_AGENTS:
        return a
    return "unknown"


def _detect_session_scope() -> Optional[str]:
    """Best-effort session identifier for write-time tagging.

    Prefers explicit env vars. Falls back to None if we cannot tell which
    session produced this write. Never used in keys — only as a label so
    `stats(group_by='session')` can show subagent cache sharing.
    """
    for key in ("CLAUDE_SESSION_ID", "CODEX_SESSION_ID", "WIZARD_AGENT_SESSION"):
        v = os.environ.get(key)
        if v:
            return v[:64]
    # Weak fallback: project dir hash — lets us at least distinguish parent
    # projects when no session id is exported.
    cwd = os.environ.get("CLAUDE_PROJECT_DIR") or os.environ.get("CODEX_PROJECT_DIR")
    if cwd:
        return "proj:" + hashlib.sha1(cwd.encode("utf-8", "replace")).hexdigest()[:12]
    return None


_VALID_TRUST = frozenset({"prod", "test", "prefetch"})

# Real tool-call writes land here; included in hit-rate stats and project
# warm-list queries. ``prefetch`` is treated as production data (the bytes
# WERE the tool's output) but stays distinguishable for sweeper queries
# that want to identify pre-warmed entries that never saw a downstream hit.
_LIVE_TRUST = frozenset({"prod", "prefetch"})


def _normalize_trust(trust: Optional[str]) -> str:
    """Resolve the trust tag from arg + env; default 'prod'.

    T1.4 (2026-04-17): let tests tag their writes as ``test`` so production
    stats can exclude them by default. Accepts an explicit arg, falls back
    to ``WIZARD_TOOL_CACHE_TRUST`` env, otherwise ``prod``.

    2026-05-04: ``prefetch`` added to the valid set. ``first_moves_hook``
    has been calling ``put(..., source_trust='prefetch')`` since the hook
    landed, but ``_VALID_TRUST`` rejected it and silently downgraded to
    ``'prod'`` — so dead-prefetch rows were indistinguishable from real
    cache hits. Extending the set fixes the tagging; queries that filter
    by ``source_trust='prod'`` need to also include ``'prefetch'`` to
    avoid regressing the metrics they previously reported (see
    ``_LIVE_TRUST`` above).
    """
    candidate = (trust or os.environ.get("WIZARD_TOOL_CACHE_TRUST") or "prod").strip().lower()
    if candidate in _VALID_TRUST:
        return candidate
    return "prod"


_PROJECT_BASELINE_FILES = (
    "CLAUDE.md",
    "AGENTS.md",
    "README.md",
    "README.txt",
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "CMakeLists.txt",
    ".mcp.json",
    "docs/repo_navigation_index.md",
    "docs/mcp_navigation_index.md",
    "memory/MEMORY.md",
    "memory/DECISIONS.md",
)
_PROJECT_READ_MAX_BYTES = 1024 * 1024


def _project_root_for(path: str) -> Path:
    base = Path(path or os.getcwd()).expanduser()
    try:
        base = base.resolve()
    except OSError:
        base = base.absolute()
    if base.is_file():
        base = base.parent
    for candidate in (base, *base.parents):
        if (candidate / ".git").exists():
            return candidate
    return base


def _is_github_project(root: Path) -> bool:
    norm = _normalize_path(str(root)).replace("\\", "/")
    if "/documents/github/" in norm:
        return True
    return (root / ".git").exists()


def _read_git_remote(root: Path) -> str:
    config = root / ".git" / "config"
    if not config.is_file():
        return ""
    try:
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    in_origin = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            in_origin = 'remote "origin"' in line
            continue
        if in_origin and line.startswith("url"):
            _, _, value = line.partition("=")
            return value.strip()
    return ""


def _coerce_project_path(root: Path, raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    path = Path(raw.strip())
    if not path.is_absolute():
        path = root / path
    try:
        if not path.is_file():
            return ""
        return str(path.resolve())
    except OSError:
        return ""


def _project_override_paths(root: Path) -> list[str]:
    out: list[str] = []
    for name in (".first_moves.json", ".first_moves.local.json"):
        path = root / name
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        for raw in payload.get("always_read") or []:
            coerced = _coerce_project_path(root, raw)
            if coerced:
                out.append(coerced)
    return out


def _project_hint_paths(root: Path) -> list[str]:
    hints_path = root / "data" / "codex_cache_hints.json"
    if not hints_path.is_file():
        return []
    try:
        payload = json.loads(hints_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    raw = payload.get("warm_files") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw[:40]:
        coerced = _coerce_project_path(root, item)
        if coerced:
            out.append(coerced)
    return out


def _project_baseline_paths(root: Path) -> list[str]:
    out: list[str] = []
    for rel in _PROJECT_BASELINE_FILES:
        path = root / rel
        if path.is_file():
            out.append(str(path))
    if not any(Path(p).name.lower().startswith("readme") for p in out):
        try:
            for path in sorted(root.glob("README*"))[:2]:
                if path.is_file():
                    out.append(str(path))
        except OSError:
            pass
    out.extend(_project_override_paths(root))
    return out


def _decode_path_list(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except Exception:
        return []
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, str) and item]


def _path_within_root(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _project_existing_hot_paths(norm_project: str, root: Path, limit: int = 8) -> list[str]:
    try:
        rows = _conn().execute(
            """
            SELECT canonical_input
            FROM tool_cache
            WHERE project_dir = ?
              AND tool_name = 'Read'
              AND source_trust IN ('prod','prefetch')
            ORDER BY hit_count DESC, last_hit_at DESC
            LIMIT ?
            """,
            (norm_project, limit),
        ).fetchall()
    except Exception:
        return []
    out: list[str] = []
    for (raw,) in rows:
        try:
            payload = json.loads(raw)
        except Exception:
            continue
        path = payload.get("file_path") if isinstance(payload, dict) else ""
        if not isinstance(path, str) or not path:
            continue
        candidate = Path(path)
        if candidate.is_file() and _path_within_root(candidate, root):
            try:
                out.append(str(candidate.resolve()))
            except OSError:
                continue
    return out


def _project_state_paths(norm_project: str) -> tuple[list[str], list[str], bool]:
    try:
        row = _conn().execute(
            "SELECT baseline_paths, hot_paths FROM project_cache_state WHERE project_dir = ?",
            (norm_project,),
        ).fetchone()
    except Exception:
        return [], [], False
    if not row:
        return [], [], False
    return _decode_path_list(row[0]), _decode_path_list(row[1]), True


def _dedupe_existing_paths(
    paths: Iterable[str],
    limit: int,
    root: Optional[Path] = None,
) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in paths:
        if not raw:
            continue
        try:
            path = Path(raw).expanduser()
            if not path.is_file():
                continue
            if root is not None and not _path_within_root(path, root):
                continue
            text = str(path.resolve())
        except OSError:
            continue
        norm = _normalize_path(text)
        if norm in seen:
            continue
        seen.add(norm)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def _store_project_read(path: str, project_dir: str, agent: str) -> tuple[str, int]:
    key = canonical_key("Read", {"file_path": path})
    if probe(key, tool_name_hint="Read") is not None:
        return "existing", 0
    try:
        size = os.path.getsize(path)
    except OSError:
        return "missing", 0
    if size <= 0 or size > _PROJECT_READ_MAX_BYTES:
        return "skipped_size", size
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "unreadable", size
    envelope = {
        "type": "text",
        "file": {"filePath": path, "content": raw},
    }
    output = json.dumps(envelope, ensure_ascii=False)
    canonical_input = json.dumps({"file_path": path}, sort_keys=True, ensure_ascii=False)
    put(
        key=key,
        tool_name="Read",
        canonical_input=canonical_input,
        output_text=output,
        file_deps=[path],
        project_dir=project_dir,
        ttl=0,
        source_agent=agent,
    )
    if probe(key, tool_name_hint="Read") is None:
        return "skipped_store", size
    return "stored", len(raw)


def warm_project_context(
    project_dir: str,
    *,
    prompt: str = "",
    max_files: int = 20,
    source_agent: Optional[str] = None,
) -> dict[str, Any]:
    """Warm and remember reusable per-project context for GitHub repos.

    The first visit to a GitHub project stores baseline Read entries and a
    project_cache_state row. Later Claude/Codex/agent sessions reuse the same
    DB, so the opening `Read AGENTS/README/navigation` pass is not cold again.
    """
    if not project_dir:
        return {"status": "skipped", "reason": "missing_project_dir"}
    try:
        root = _project_root_for(project_dir)
        if not _is_github_project(root):
            return {"status": "skipped", "reason": "not_github_project", "project_dir": str(root)}
        norm_project = _normalize_path(str(root))
        state_baseline, state_hot, had_state = _project_state_paths(norm_project)
        baseline = _project_baseline_paths(root)
        hint_paths = _project_hint_paths(root)
        existing_hot = _project_existing_hot_paths(norm_project, root)
        candidates = _dedupe_existing_paths(
            [*baseline, *hint_paths, *state_baseline, *state_hot, *existing_hot],
            max(1, int(max_files or 1)),
            root,
        )
        agent = _normalize_agent(source_agent)
        if agent == "unknown":
            agent = _normalize_agent(os.environ.get("WIZARD_AGENT")) or "unknown"
        warmed: list[dict[str, Any]] = []
        counts = {"stored": 0, "existing": 0, "skipped": 0}
        for path in candidates:
            status, nbytes = _store_project_read(path, str(root), agent)
            if status == "stored":
                counts["stored"] += 1
            elif status == "existing":
                counts["existing"] += 1
            else:
                counts["skipped"] += 1
            warmed.append({"path": path, "status": status, "bytes": nbytes})

        now = time.time()
        hot_paths = _dedupe_existing_paths([*existing_hot, *state_hot, *candidates], max_files, root)
        c = _conn()
        c.execute(
            """
            INSERT INTO project_cache_state(
                project_dir, display_name, repo_root, remote_url,
                first_seen_at, last_warmed_at, warm_count,
                baseline_paths, hot_paths, last_agent, last_session
            )
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
            ON CONFLICT(project_dir) DO UPDATE SET
                display_name = excluded.display_name,
                repo_root = excluded.repo_root,
                remote_url = excluded.remote_url,
                last_warmed_at = excluded.last_warmed_at,
                warm_count = project_cache_state.warm_count + 1,
                baseline_paths = excluded.baseline_paths,
                hot_paths = excluded.hot_paths,
                last_agent = excluded.last_agent,
                last_session = excluded.last_session
            """,
            (
                norm_project,
                root.name,
                str(root),
                _read_git_remote(root),
                now,
                now,
                json.dumps(baseline, ensure_ascii=False),
                json.dumps(hot_paths, ensure_ascii=False),
                agent,
                _detect_session_scope(),
            ),
        )
        return {
            "status": "ok",
            "project_dir": str(root),
            "first_warm": not had_state,
            "candidate_count": len(candidates),
            "stored": counts["stored"],
            "existing": counts["existing"],
            "skipped": counts["skipped"],
            "paths": warmed,
            "prompt_hash": hashlib.sha1(prompt.encode("utf-8", "ignore")).hexdigest()[:12] if prompt else "",
        }
    except Exception as exc:
        return {"status": "error", "error": type(exc).__name__}


def project_cache_projects(limit: int = 20) -> list[dict[str, Any]]:
    try:
        rows = _conn().execute(
            """
            SELECT project_dir, display_name, remote_url, first_seen_at,
                   last_warmed_at, warm_count, baseline_paths, hot_paths,
                   last_agent, last_session
            FROM project_cache_state
            ORDER BY last_warmed_at DESC
            LIMIT ?
            """,
            (max(1, int(limit or 1)),),
        ).fetchall()
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        (project, name, remote, first_seen, last_warmed, warm_count,
         baseline, hot, agent, session) = row
        out.append({
            "project_dir": project,
            "display_name": name,
            "remote_url": remote or "",
            "first_seen_at": first_seen,
            "last_warmed_at": last_warmed,
            "warm_count": warm_count,
            "baseline_count": len(_decode_path_list(baseline)),
            "hot_count": len(_decode_path_list(hot)),
            "last_agent": agent,
            "last_session": session or "",
        })
    return out


def put(
    key: str,
    tool_name: str,
    canonical_input: str,
    output_text: str,
    file_deps: Optional[Iterable[str]] = None,
    project_dir: Optional[str] = None,
    ttl: int = 0,
    source_agent: Optional[str] = None,
    session_scope: Optional[str] = None,
    source_trust: Optional[str] = None,
) -> bool:
    try:
        # Phase C (2026-04-19) size-aware write gate. Mirrors the check
        # already performed by posttool_cache_hook.should_store() so
        # bypass paths (Codex bridge, tool_cache.cached decorator,
        # _maybe_cache_full_file recursion) also get rate-limited when
        # a (tool, project) combo has produced a wall of zero-hit
        # entries.
        #
        # A ``test`` trust write is *never* gated — the unit tests
        # intentionally seed 20+ cold entries to force the posterior
        # below the floor and then assert that a follow-up oversized
        # write is dropped. Gating the trust='test' seeding would
        # prevent the fixture itself from landing and make the gate
        # untestable end-to-end.
        trust_tag_for_gate = _normalize_trust(source_trust)
        bytes_len = len(output_text.encode("utf-8"))
        if (
            trust_tag_for_gate == "prod"
            and bytes_len >= _SIZE_CEILING_BYTES
        ):
            score = hit_prob_score(tool_name, project_dir)
            if score < _HIT_PROB_THRESHOLD:
                record_miss_reason(
                    tool_name, "skip_size_gate", tag="size_gate", key=key
                )
                return False
        now = time.time()
        deps_records: list[dict] = []
        if file_deps:
            # B3: use _stat_dep_with_hash on write so the stored deps
            # record carries sha256 for files <= 256 KB. Hot-path get()
            # still uses _stat_dep and only computes the hash on drift.
            deps_records = [d for d in (_stat_dep_with_hash(p) for p in file_deps) if d is not None]
        deps_json = json.dumps(deps_records, sort_keys=True, ensure_ascii=False) if deps_records else None
        bytes_out = len(output_text.encode("utf-8"))
        normalized_project = _normalize_path(project_dir) if project_dir else None
        agent_tag = _normalize_agent(source_agent)
        trust_tag = _normalize_trust(source_trust)
        if session_scope is None:
            session_scope = _detect_session_scope()
        c = _conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute(
                """
                INSERT INTO tool_cache(key, tool_name, canonical_input, output_text,
                                       file_deps, project_dir, created_at, last_hit_at,
                                       hit_count, bytes_out, ttl_seconds, source_agent,
                                       session_scope, source_trust)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    output_text = excluded.output_text,
                    file_deps = excluded.file_deps,
                    project_dir = excluded.project_dir,
                    created_at = excluded.created_at,
                    last_hit_at = excluded.last_hit_at,
                    bytes_out = excluded.bytes_out,
                    ttl_seconds = excluded.ttl_seconds,
                    source_agent = excluded.source_agent,
                    session_scope = excluded.session_scope,
                    source_trust = excluded.source_trust
                """,
                (key, tool_name, canonical_input, output_text, deps_json,
                 normalized_project, now, now, bytes_out, ttl, agent_tag,
                 session_scope, trust_tag),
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
        return True
    except Exception:
        return False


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


def hit_prob_score(tool_name: str, project_dir: Optional[str] = None) -> float:
    """Posterior p(hit | tool_name, project_dir) with a Laplace prior.

    Phase C gate helper for the size-aware write policy in
    posttool_cache_hook. Large outputs (>256 KB) only survive the write
    if this score is >= _HIT_PROB_THRESHOLD (0.25). Small outputs bypass
    the check entirely so fresh (tool, project) combinations can still
    accumulate evidence.

    Smoothing:
      p_hit = (hits + α) / (hits + entries + α + β)
    with α = 1, β = 3 so the uninformed prior is exactly 0.25. A brand-
    new combination therefore sits right on the threshold — subsequent
    observations decide whether large writes stay welcome.

    ``entries`` is the count of currently-resident rows for the
    (tool, project) pair. It's a one-sided proxy for "write events" —
    evictions and UPSERTs collapse multiple writes into one row — but
    it tracks the exact quantity the gate should respond to: if we
    already wrote 20 entries and none ever hit, writing a 21st large
    one is a net DB loss.

    Excludes ``source_trust='test'`` so synthetic traffic from the test
    suite never inflates the prior for real tools.
    """
    try:
        c = _conn()
        if project_dir:
            norm = _normalize_path(project_dir)
            row = c.execute(
                """
                SELECT COALESCE(SUM(hit_count), 0), COUNT(*)
                FROM tool_cache
                WHERE tool_name = ?
                  AND project_dir = ?
                  AND source_trust IN ('prod','prefetch')
                """,
                (tool_name, norm),
            ).fetchone()
        else:
            row = c.execute(
                """
                SELECT COALESCE(SUM(hit_count), 0), COUNT(*)
                FROM tool_cache
                WHERE tool_name = ?
                  AND source_trust IN ('prod','prefetch')
                """,
                (tool_name,),
            ).fetchone()
        hits, entries = (row or (0, 0))
        hits = int(hits or 0)
        entries = int(entries or 0)
        alpha = 1.0
        beta = 3.0
        return (hits + alpha) / (hits + entries + alpha + beta)
    except Exception:
        # Prior-only fallback on any DB error — matches _HIT_PROB_THRESHOLD
        # so the gate behaves as "allow" on a new combo, never spurious skip.
        return _HIT_PROB_THRESHOLD


def should_store(tool_name: str, bytes_out: int,
                 project_dir: Optional[str] = None) -> tuple[bool, str]:
    """Phase C gate for posttool_cache_hook.

    Returns (allow, reason). Small outputs always pass. Oversized
    outputs only pass when hit_prob_score meets _HIT_PROB_THRESHOLD.
    The reason string is for telemetry / log lines; it's never shown
    to the user.
    """
    if bytes_out <= _SIZE_CEILING_BYTES:
        return True, "under_ceiling"
    score = hit_prob_score(tool_name, project_dir)
    if score >= _HIT_PROB_THRESHOLD:
        return True, f"oversize_but_hit_prob={score:.3f}"
    return False, f"oversize_low_hit_prob={score:.3f}"


def miss_reason_stats(since_days: int = 7) -> dict:
    """Aggregate cache_miss_reasons over the last `since_days`.

    Returns a grid keyed by (tool_name, reason) and totals by reason. Used by
    Phase C to decide which lever to pull:
      - ttl_expired dominates → raise TTL for that tool
      - file_dep_changed dominates Read → narrow dep tracking
      - disabled_for_tool dominates Bash → expand _BASH_WHITELIST
      - no_entry dominates Grep with high repeat fingerprints → improve
        canonicalization or store policy before raising TTL

    Also reports ``by_tag`` / ``by_reason_tag`` counts and salted repeat
    fingerprints. Fingerprints prove repeat shape/key behavior without storing
    raw Grep patterns or paths.
    """
    try:
        c = _conn()
        cutoff = time.time() - since_days * 86400
        rows = c.execute(
            """
            SELECT tool_name, reason, COALESCE(tag, '') AS tag, COUNT(*) AS n
            FROM cache_miss_reasons
            WHERE ts >= ?
            GROUP BY tool_name, reason, tag
            ORDER BY n DESC
            """,
            (cutoff,),
        ).fetchall()
        repeat_rows = c.execute(
            """
            SELECT tool_name, reason, COALESCE(tag, '') AS tag, key_hash, COUNT(*) AS n
            FROM cache_miss_reasons
            WHERE ts >= ? AND key_hash IS NOT NULL
            GROUP BY tool_name, reason, tag, key_hash
            HAVING COUNT(*) > 1
            ORDER BY n DESC, tool_name, reason
            LIMIT 50
            """,
            (cutoff,),
        ).fetchall()
        per_tool: dict = {}
        by_reason: dict = {r: 0 for r in _MISS_REASONS}
        by_tag: dict = {}
        by_reason_tag: dict = {}
        total_events = 0
        total_misses = 0
        for tool, reason, tag, n in rows:
            bucket = per_tool.setdefault(tool, {})
            bucket[reason] = bucket.get(reason, 0) + n
            by_reason[reason] = by_reason.get(reason, 0) + n
            if tag:
                by_tag[tag] = by_tag.get(tag, 0) + n
                reason_bucket = by_reason_tag.setdefault(reason, {})
                reason_bucket[tag] = reason_bucket.get(tag, 0) + n
            total_events += n
            if reason not in _STORE_EVENT_REASONS:
                total_misses += n
        repeat_fingerprints = [
            {
                "tool_name": tool,
                "reason": reason,
                "tag": tag or None,
                "key_hash": key_hash,
                "count": int(n),
            }
            for tool, reason, tag, key_hash, n in repeat_rows
        ]
        return {
            "window_days": since_days,
            "total_misses_logged": total_misses,
            "total_events_logged": total_events,
            "by_reason": by_reason,
            "by_tag": by_tag,
            "by_reason_tag": by_reason_tag,
            "repeat_fingerprints": repeat_fingerprints,
            "per_tool": per_tool,
        }
    except Exception as exc:
        return {"error": str(exc)}


def session_stats() -> list[dict]:
    """Per-session entry/hit distribution. Useful to prove subagent sharing.

    Two subagents running the same Grep should show up as two sessions with
    overlapping `tool_name` patterns but only one entry (written by whichever
    ran first) and split hits. Returns rows sorted by hit count descending.
    """
    try:
        c = _conn()
        rows = c.execute(
            """
            SELECT COALESCE(session_scope, '(no-session)') AS s,
                   COUNT(*) AS entries,
                   COALESCE(SUM(hit_count), 0) AS hits,
                   COALESCE(SUM(bytes_out), 0) AS bytes,
                   COALESCE(source_agent, 'unknown') AS agent
            FROM tool_cache
            GROUP BY s, agent
            ORDER BY hits DESC
            LIMIT 30
            """
        ).fetchall()
        return [
            {"session": s, "agent": a, "entries": n, "hits": h, "bytes": b}
            for (s, n, h, b, a) in rows
        ]
    except Exception:
        return []


def stats(since_days: int = 7, agent: Optional[str] = None,
          include_test: bool = False) -> dict:
    """Return cross-agent or per-agent cache statistics.

    The `agent` filter scopes per_tool / top_keys / filtered_totals counters
    to a single agent ("claude" or "codex"). The cache_stats_daily table is
    intentionally preserved as a global compatibility view and is also
    returned under daily_totals so callers do not mistake it for an
    agent-specific hit rate.

    ``include_test``: T1.4 (2026-04-17). When False (default) synthetic rows
    tagged ``source_trust='test'`` are excluded so the hit-rate picture
    reflects real user workflows. Pass True to see the full cache.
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

        trust_clause = "" if include_test else " WHERE source_trust IN ('prod','prefetch')"
        trust_and = "" if include_test else " AND source_trust IN ('prod','prefetch')"

        # Per-agent entry/byte counters give the user the "Codex savings" view.
        per_agent_rows = c.execute(
            f"""
            SELECT COALESCE(source_agent,'unknown') AS a,
                   COUNT(*) AS n, COALESCE(SUM(hit_count),0) AS h,
                   COALESCE(SUM(bytes_out),0) AS b
            FROM tool_cache{trust_clause}
            GROUP BY a
            ORDER BY h DESC
            """
        ).fetchall()
        per_agent = [
            {"agent": a, "entries": n, "hits": h, "bytes": b}
            for (a, n, h, b) in per_agent_rows
        ]

        if agent_norm:
            row_totals = c.execute(
                f"""
                SELECT COUNT(*) AS entries,
                       COALESCE(SUM(hit_count),0) AS hits,
                       COALESCE(SUM(bytes_out),0) AS stored_bytes,
                       COALESCE(SUM(hit_count * bytes_out),0) AS estimated_bytes_saved
                FROM tool_cache
                WHERE source_agent = ?{trust_and}
                """,
                (agent_norm,),
            ).fetchone()
            per_tool_rows = c.execute(
                f"""
                SELECT tool_name, COUNT(*) AS n, SUM(hit_count) AS hits,
                       SUM(bytes_out) AS total_bytes
                FROM tool_cache
                WHERE source_agent = ?{trust_and}
                GROUP BY tool_name
                ORDER BY hits DESC
                """,
                (agent_norm,),
            ).fetchall()
            top = c.execute(
                f"""
                SELECT tool_name, hit_count, bytes_out, last_hit_at, canonical_input,
                       COALESCE(source_agent,'unknown') AS a
                FROM tool_cache
                WHERE source_agent = ?{trust_and}
                ORDER BY hit_count DESC
                LIMIT 20
                """,
                (agent_norm,),
            ).fetchall()
        else:
            row_totals = c.execute(
                f"""
                SELECT COUNT(*) AS entries,
                       COALESCE(SUM(hit_count),0) AS hits,
                       COALESCE(SUM(bytes_out),0) AS stored_bytes,
                       COALESCE(SUM(hit_count * bytes_out),0) AS estimated_bytes_saved
                FROM tool_cache{trust_clause}
                """
            ).fetchone()
            per_tool_rows = c.execute(
                f"""
                SELECT tool_name, COUNT(*) AS n, SUM(hit_count) AS hits,
                       SUM(bytes_out) AS total_bytes
                FROM tool_cache{trust_clause}
                GROUP BY tool_name
                ORDER BY hits DESC
                """
            ).fetchall()
            top = c.execute(
                f"""
                SELECT tool_name, hit_count, bytes_out, last_hit_at, canonical_input,
                       COALESCE(source_agent,'unknown') AS a
                FROM tool_cache{trust_clause}
                ORDER BY hit_count DESC
                LIMIT 20
                """
            ).fetchall()

        db_size = DB_PATH.stat().st_size if DB_PATH.exists() else 0
        row_entries, row_hits, row_stored_bytes, row_saved = row_totals or (0, 0, 0, 0)
        daily_totals = {
            "scope": "global",
            "basis": "cache_stats_daily",
            "hits": hits,
            "misses": misses,
            "invalidations": invalidations,
            "hit_rate": round(hit_rate, 4),
            "bytes_saved": bytes_saved,
            "kb_saved": round(bytes_saved / 1024, 1),
        }
        filtered_totals = {
            "scope": agent_norm or "all",
            "basis": "tool_cache_rows",
            "entries": row_entries,
            "hits": row_hits,
            "stored_bytes": row_stored_bytes,
            "estimated_bytes_saved": row_saved,
            "misses": None,
            "hit_rate": None,
            "note": (
                "Misses are not source-agent tagged; use daily_totals for "
                "global hit/miss rate and filtered_totals for agent-scoped "
                "entry/hit attribution."
            ),
        }

        result = {
            "window_days": since_days,
            "hits": hits,
            "misses": misses,
            "invalidations": invalidations,
            "hit_rate": round(hit_rate, 4),
            "bytes_saved": bytes_saved,
            "kb_saved": round(bytes_saved / 1024, 1),
            "db_bytes": db_size,
            "include_test": bool(include_test),
            "agent_filter": agent_norm or "all",
            "counter_scope": "global_daily",
            "daily_totals": daily_totals,
            "filtered_totals": filtered_totals,
            "scope_note": (
                "Top-level hits/misses/hit_rate are global daily counters. "
                "When agent_filter is not 'all', use filtered_totals for the "
                "agent-scoped row view."
            ),
            "per_agent": per_agent,
            "per_tool": [
                {"tool": t, "entries": n, "hits": h or 0, "bytes": b or 0}
                for (t, n, h, b) in per_tool_rows
            ],
            "project_cache": project_cache_projects(),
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
