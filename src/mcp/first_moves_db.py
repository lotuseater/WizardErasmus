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
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Iterable

DB_FILENAME = ".first_moves.db"
KEEP_ROWS = 500          # trim threshold: bounded per-repo footprint
RECENCY_HALFLIFE_DAYS = 14.0   # forgetting_penalty halflife (Cognos pattern)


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
"""

# Hits are credited only if a Read on the path lands within this many seconds
# of the prefetch. Beyond this, the model presumably re-discovered the path on
# its own merits — not a win caused by our prefetch.
HIT_WINDOW_SECONDS = 30 * 60   # 30 minutes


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
        for p in paths_list:
            conn.execute(
                """
                INSERT INTO path_freq(path, observed, last_seen)
                VALUES(?, 1, ?)
                ON CONFLICT(path) DO UPDATE SET
                    observed  = observed + 1,
                    last_seen = excluded.last_seen
                """,
                (_norm(p), now),
            )
        # Bounded retention.
        conn.execute(
            "DELETE FROM prefetch_log WHERE id NOT IN ("
            "  SELECT id FROM prefetch_log ORDER BY id DESC LIMIT ?"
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
        return cur.rowcount > 0
    except Exception:
        return False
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
            "SELECT path, observed, COALESCE(hit_count, 0) FROM path_freq "
            "WHERE last_seen >= ? "
            "ORDER BY observed DESC LIMIT ?",
            (cutoff, limit),
        ).fetchall()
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

    # Re-query last_seen for each row so we can compute the penalty. Cheap:
    # we already have the row PKs and the rows fit in memory.
    db = _db_path(project_root)
    last_seen_map: dict[str, int] = {}
    if db is not None and db.exists():
        conn2 = _connect(db)
        if conn2 is not None:
            try:
                for path, ls in conn2.execute(
                    "SELECT path, last_seen FROM path_freq WHERE last_seen >= ?",
                    (now - days * 86400,),
                ).fetchall():
                    last_seen_map[path] = int(ls or 0)
            except Exception:
                pass
            finally:
                try:
                    conn2.close()
                except Exception:
                    pass

    for path, observed, hits in rows:
        observed = max(int(observed or 0), 1)
        hit_rate = (int(hits or 0) / observed)
        last_seen = last_seen_map.get(path, now)
        age_seconds = max(0, now - int(last_seen))
        recency = math.exp(-(age_seconds / halflife_seconds) * math.log(2))
        # observed * hit-boost * recency. recency in (0, 1].
        score = observed * (1.0 + 2.0 * hit_rate) * recency
        scored.append((path, score))
    max_score = max((s for _, s in scored), default=1.0) or 1.0
    return {path: (s / max_score) for path, s in scored}


def stats(project_root: str) -> dict:
    """Quick stats for debugging / reporting. Cheap; returns {} on error."""
    db = _db_path(project_root)
    if db is None or not db.exists():
        return {}
    conn = _connect(db)
    if conn is None:
        return {}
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
        return {
            "db_path": str(db),
            "total_fires": total_fires,
            "unique_paths": unique_paths,
            "paths_with_hits": paths_with_hits,
            "total_hits": total_hits,
            "hit_rate": (total_hits / max(unique_paths, 1)) if unique_paths else 0.0,
            "last_fired": last_fired,
        }
    except Exception:
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass
