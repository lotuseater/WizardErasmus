"""Idempotent restore for the 2026-04-19 over-revision incident.

Background: on 2026-04-19 two `mcp__wizard__memory_revise` calls contracted ten
unrelated `self_knowledge` memories because `find_contradicting_memories`
lacked a `memory_type` scope filter and a cosine-similarity floor. See
`research/Memory_Audit_FirstRun_2026_04_19.md` (commit 5f91603) for the full
incident case study and root-cause analysis.

This script:
  1. Restores any of the ten targeted memory IDs that are still
     `epistemic_status='superseded'` back to `'believed'` (no-op otherwise).
  2. Appends one `restore` row per memory to `belief_revision_log` linking
     back to the Commit 1 research doc.

Safe to re-run. Designed to be fully idempotent via a checksummed `reason`
string that guards against duplicate insertions of the same restore entry.

Usage:
    python scripts/restore_memory_incident_2026_04_19.py [--db wizard_state.db]
"""
from __future__ import annotations

import argparse
import sqlite3
import time
from pathlib import Path


TARGET_IDS = [10303, 10284, 10290, 10308, 10306, 10291, 10298, 10293, 10299, 10309]
RESTORE_TAG = "incident-2026-04-19-commit-5f91603"
RESTORE_REASON = (
    "Post-mitigation restore (see research/Memory_Audit_FirstRun_2026_04_19.md, "
    f"commit 5f91603). Tag: {RESTORE_TAG}. Matcher fix lands in the next commit: "
    "find_contradicting_memories gains a memory_type scope filter and a cosine "
    "floor of 0.82 so lexical overlap on 'test' / 'memory' can no longer contract "
    "unrelated self_knowledge rows."
)


def _default_db() -> Path:
    here = Path(__file__).resolve().parent.parent
    candidates = [here / "wizard_state.db", here / "data" / "wizard_state.db"]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


def _log_already_present(conn: sqlite3.Connection, memory_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM belief_revision_log "
        "WHERE memory_id = ? AND operation = 'restore' AND reason LIKE ? LIMIT 1",
        (memory_id, f"%{RESTORE_TAG}%"),
    ).fetchone()
    return row is not None


def restore(db_path: Path) -> dict:
    now = int(time.time() * 1000)
    status_changed: list[int] = []
    log_added: list[int] = []

    with sqlite3.connect(db_path) as conn:
        placeholders = ",".join("?" for _ in TARGET_IDS)
        cur = conn.execute(
            f"UPDATE structured_memory SET epistemic_status = 'believed' "
            f"WHERE id IN ({placeholders}) AND epistemic_status = 'superseded'",
            TARGET_IDS,
        )
        if cur.rowcount:
            restored = conn.execute(
                f"SELECT id FROM structured_memory WHERE id IN ({placeholders}) "
                f"AND epistemic_status = 'believed'",
                TARGET_IDS,
            ).fetchall()
            status_changed = [r[0] for r in restored]

        for mem_id in TARGET_IDS:
            if _log_already_present(conn, mem_id):
                continue
            conn.execute(
                "INSERT INTO belief_revision_log "
                "(operation, memory_id, old_content, new_content, reason, "
                "contradicting_ids, created_at) "
                "VALUES ('restore', ?, NULL, NULL, ?, '[]', ?)",
                (mem_id, RESTORE_REASON, now),
            )
            log_added.append(mem_id)

        conn.commit()

    return {
        "db": str(db_path),
        "status_changed": status_changed,
        "log_added": log_added,
        "targets": TARGET_IDS,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, default=None, help="Path to wizard_state.db")
    args = ap.parse_args()
    db_path = args.db or _default_db()
    if not db_path.exists():
        raise SystemExit(f"DB not found: {db_path}")
    report = restore(db_path)
    print("[restore_memory_incident_2026_04_19]")
    for k, v in report.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
