from __future__ import annotations

import os
import re
import time
from typing import Any, Callable


GetDbFn = Callable[[str | None], Any]


def memory_stats(get_db: GetDbFn, db_path: str | None = None) -> dict:
    """Get overview of memory by type, category, and freshness."""
    with get_db(db_path) as conn:
        by_type = conn.execute(
            "SELECT memory_type, COUNT(*) as count FROM structured_memory GROUP BY memory_type"
        ).fetchall()
        by_category = conn.execute(
            "SELECT category, COUNT(*) as count FROM structured_memory "
            "WHERE category IS NOT NULL GROUP BY category"
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) as count FROM structured_memory").fetchone()

        now = int(time.time() * 1000)
        day_ms = 86400000
        fresh = conn.execute(
            "SELECT COUNT(*) as count FROM structured_memory WHERE last_accessed > ?",
            (now - 7 * day_ms,),
        ).fetchone()
        stale = conn.execute(
            "SELECT COUNT(*) as count FROM structured_memory WHERE last_accessed < ?",
            (now - 30 * day_ms,),
        ).fetchone()

        return {
            "total": total["count"],
            "by_type": {r["memory_type"]: r["count"] for r in by_type},
            "by_category": {r["category"]: r["count"] for r in by_category},
            "fresh_7d": fresh["count"],
            "stale_30d": stale["count"],
        }


def memory_audit(
    get_db: GetDbFn,
    sample_size: int = 5,
    check_paths: bool = True,
    db_path: str | None = None,
) -> dict:
    """Scan the corpus for memory-health issues."""
    now = int(time.time() * 1000)
    day_ms = 86400000
    with get_db(db_path) as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM structured_memory"
        ).fetchone()["c"]

        trivial = conn.execute(
            "SELECT id FROM structured_memory WHERE length(COALESCE(content,'')) < 20 "
            "ORDER BY id LIMIT ?",
            (sample_size,),
        ).fetchall()
        trivial_count = conn.execute(
            "SELECT COUNT(*) AS c FROM structured_memory "
            "WHERE length(COALESCE(content,'')) < 20"
        ).fetchone()["c"]

        dup_rows = conn.execute(
            "SELECT title, COUNT(*) AS c FROM structured_memory "
            "GROUP BY title HAVING COUNT(*) > 1 ORDER BY c DESC LIMIT ?",
            (sample_size,),
        ).fetchall()
        dup_groups = [{"title": r["title"], "count": r["c"]} for r in dup_rows]
        dup_total = conn.execute(
            "SELECT COUNT(*) AS c FROM (SELECT title FROM structured_memory "
            "GROUP BY title HAVING COUNT(*) > 1)"
        ).fetchone()["c"]

        disproven = conn.execute(
            "SELECT sm.id FROM structured_memory sm "
            "WHERE sm.epistemic_status = 'disproven' "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM memory_edges e "
            "    WHERE e.target_id = sm.id AND e.relationship IN "
            "          ('rebutting_defeater', 'undercutting_defeater')"
            "  ) "
            "ORDER BY sm.id LIMIT ?",
            (sample_size,),
        ).fetchall()
        disproven_count = conn.execute(
            "SELECT COUNT(*) AS c FROM structured_memory sm "
            "WHERE sm.epistemic_status = 'disproven' "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM memory_edges e "
            "    WHERE e.target_id = sm.id AND e.relationship IN "
            "          ('rebutting_defeater', 'undercutting_defeater')"
            "  )"
        ).fetchone()["c"]

        orphans = conn.execute(
            "SELECT sm.id FROM structured_memory sm "
            "WHERE NOT EXISTS (SELECT 1 FROM memory_edges e WHERE e.source_id = sm.id) "
            "  AND NOT EXISTS (SELECT 1 FROM memory_edges e WHERE e.target_id = sm.id) "
            "ORDER BY sm.id LIMIT ?",
            (sample_size,),
        ).fetchall()
        orphan_count = conn.execute(
            "SELECT COUNT(*) AS c FROM structured_memory sm "
            "WHERE NOT EXISTS (SELECT 1 FROM memory_edges e WHERE e.source_id = sm.id) "
            "  AND NOT EXISTS (SELECT 1 FROM memory_edges e WHERE e.target_id = sm.id)"
        ).fetchone()["c"]

        cutoff = now - 60 * day_ms
        unvalidated = conn.execute(
            "SELECT id FROM structured_memory "
            "WHERE last_validated IS NULL AND created_at < ? "
            "ORDER BY id LIMIT ?",
            (cutoff, sample_size),
        ).fetchall()
        unvalidated_count = conn.execute(
            "SELECT COUNT(*) AS c FROM structured_memory "
            "WHERE last_validated IS NULL AND created_at < ?",
            (cutoff,),
        ).fetchone()["c"]

        stale_refs: list[dict[str, Any]] = []
        stale_ref_count = 0
        if check_paths:
            path_re = re.compile(r'(?:[A-Za-z]:[\\/][^\s\'"<>()`]+|/[^\s\'"<>()`]{2,})')
            candidates = conn.execute(
                "SELECT id, content FROM structured_memory "
                "WHERE content LIKE '%:\\%' OR content LIKE '%:/%' OR content LIKE '/%' "
                "ORDER BY id DESC LIMIT 200"
            ).fetchall()
            for row in candidates:
                text = row["content"] or ""
                for match in path_re.findall(text):
                    path_text = match.rstrip(".,;:!?")
                    if len(path_text) < 3:
                        continue
                    try:
                        if os.path.isabs(path_text) and not os.path.exists(path_text):
                            stale_ref_count += 1
                            if len(stale_refs) < sample_size:
                                stale_refs.append({"id": row["id"], "missing_path": path_text})
                            break
                    except (OSError, ValueError):
                        continue

        return {
            "total_memories": total,
            "issues": {
                "empty_or_trivial": {
                    "count": trivial_count,
                    "samples": [r["id"] for r in trivial],
                },
                "duplicate_titles": {
                    "count": dup_total,
                    "samples": dup_groups,
                },
                "disproven_without_defeater": {
                    "count": disproven_count,
                    "samples": [r["id"] for r in disproven],
                },
                "orphan_memories": {
                    "count": orphan_count,
                    "samples": [r["id"] for r in orphans],
                },
                "unvalidated_old": {
                    "count": unvalidated_count,
                    "samples": [r["id"] for r in unvalidated],
                    "threshold_days": 60,
                },
                "stale_file_references": {
                    "count": stale_ref_count,
                    "samples": stale_refs,
                    "checked": check_paths,
                },
            },
        }
