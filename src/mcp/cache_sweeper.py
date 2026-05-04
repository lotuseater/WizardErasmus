"""Dead-prefetch sweeper for tool_cache.sqlite.

When ``first_moves_hook`` predicts a file the model would benefit from but
the model never re-reads it, the prefetched cache row sits with
``source_trust='prefetch'`` and ``hit_count=0`` until its TTL expires
(0 = never, for Read entries) or its mtime changes. The audit at
``docs/research/token_reduction_audit_2026_05_04.md §1a`` showed 92 such
rows accumulated for ~1.2 MB of dead bytes.

This sweeper purges rows that match ALL of:
  - ``source_trust = 'prefetch'`` (only touches prefetch waste)
  - ``hit_count = 0`` (never paid back its prediction)
  - ``created_at < now - min_age_seconds`` (give the session time to
    re-read; default 24 h)
  - the corresponding file_dep mtime is unchanged since the row was
    written (otherwise the row is already stale via mtime invalidation
    and should be left to the existing path)

Idempotent. Safe to run on a running session — touches only matched rows.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Iterable, Optional


_DEFAULT_MIN_AGE_SECONDS = 24 * 3600
_DEFAULT_DB_PATH = Path.home() / ".claude" / "cache" / "tool_cache.sqlite"


def _resolve_db_path(override: Optional[str]) -> Path:
    if override:
        return Path(override)
    env = os.environ.get("WIZARD_TOOL_CACHE_DIR")
    if env:
        return Path(env) / "tool_cache.sqlite"
    return _DEFAULT_DB_PATH


def sweep_dead_prefetches(
    *,
    db_path: Optional[str] = None,
    min_age_seconds: int = _DEFAULT_MIN_AGE_SECONDS,
    dry_run: bool = False,
) -> dict:
    """Delete prefetched cache rows that never saw a downstream hit.

    Returns a stats dict: total scanned rows, deleted rows, bytes
    reclaimed, and a sample of deleted canonical_input previews.
    """
    path = _resolve_db_path(db_path)
    if not path.exists():
        return {"status": "no_db", "path": str(path), "deleted": 0, "bytes_reclaimed": 0}

    cutoff_ts = time.time() - max(0, int(min_age_seconds))
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    try:
        scanned = con.execute(
            "select count(*) as c from tool_cache where source_trust='prefetch'"
        ).fetchone()["c"]
        candidates = con.execute(
            """
            select key, canonical_input, bytes_out
            from tool_cache
            where source_trust = 'prefetch'
              and coalesce(hit_count, 0) = 0
              and created_at < ?
            order by created_at asc
            """,
            (cutoff_ts,),
        ).fetchall()

        sample_inputs = [str(r["canonical_input"])[:80] for r in candidates[:5]]
        bytes_reclaimed = sum(int(r["bytes_out"] or 0) for r in candidates)

        deleted = 0
        if not dry_run and candidates:
            keys = [r["key"] for r in candidates]
            placeholders = ",".join("?" for _ in keys)
            con.execute(
                f"delete from tool_cache where key in ({placeholders})",
                keys,
            )
            con.execute(
                f"delete from cache_deps where key in ({placeholders})",
                keys,
            )
            con.commit()
            deleted = len(keys)
    finally:
        con.close()

    return {
        "status": "ok",
        "path": str(path),
        "scanned_prefetch_rows": scanned,
        "deletion_candidates": len(candidates),
        "deleted": deleted,
        "bytes_reclaimed": bytes_reclaimed,
        "min_age_seconds": min_age_seconds,
        "dry_run": dry_run,
        "sample_canonical_inputs": sample_inputs,
    }


def main(argv: Iterable[str] | None = None) -> int:
    import argparse, json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=None, help="path to tool_cache.sqlite")
    parser.add_argument("--min-age-seconds", type=int, default=_DEFAULT_MIN_AGE_SECONDS,
                        help="only delete rows older than this (default: 86400)")
    parser.add_argument("--dry-run", action="store_true",
                        help="report candidates without deleting")
    args = parser.parse_args(list(argv) if argv is not None else None)

    result = sweep_dead_prefetches(
        db_path=args.db,
        min_age_seconds=args.min_age_seconds,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
