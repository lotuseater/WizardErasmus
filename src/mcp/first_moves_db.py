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
    path TEXT PRIMARY KEY,
    observed INTEGER NOT NULL,
    last_seen INTEGER NOT NULL
);
"""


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
                (p, now),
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


def recent_path_frequencies(
    project_root: str,
    *,
    days: int = 30,
    limit: int = 50,
) -> dict[str, float]:
    """Return {path: relative_weight} for paths observed in the last `days`.
    Weight is `observations / max_observations`, in [0,1]. Empty dict on
    any error or missing DB."""
    db = _db_path(project_root)
    if db is None or not db.exists():
        return {}
    conn = _connect(db)
    if conn is None:
        return {}
    try:
        cutoff = int(time.time()) - days * 86400
        rows = conn.execute(
            "SELECT path, observed FROM path_freq "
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
    max_obs = max(r[1] for r in rows) or 1
    return {path: (count / max_obs) for path, count in rows}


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
        return {
            "db_path": str(db),
            "total_fires": total_fires,
            "unique_paths": unique_paths,
            "last_fired": last_fired,
        }
    except Exception:
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass
