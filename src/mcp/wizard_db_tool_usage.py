from __future__ import annotations

import time
from typing import Any, Callable


GetDbFn = Callable[[str | None], Any]


def ensure_tool_usage_table(get_db: GetDbFn, db_path: str | None = None):
    with get_db(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tool_usage_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tool_name TEXT NOT NULL,
                context_type TEXT DEFAULT 'general',
                success INTEGER DEFAULT 1,
                prev_tool TEXT,
                timestamp INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_usage_tool "
            "ON tool_usage_log(tool_name)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_usage_prev "
            "ON tool_usage_log(prev_tool)"
        )


def log_tool_usage(
    get_db: GetDbFn,
    *,
    tool_name: str,
    context_type: str = "general",
    success: bool = True,
    prev_tool: str | None = None,
    db_path: str | None = None,
):
    ensure_tool_usage_table(get_db, db_path)
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO tool_usage_log (tool_name, context_type, success, prev_tool, timestamp) "
            "VALUES (?, ?, ?, ?, ?)",
            (tool_name, context_type, 1 if success else 0, prev_tool, now),
        )


def get_tool_transitions(
    get_db: GetDbFn,
    *,
    last_tool: str | None = None,
    context_type: str | None = None,
    min_count: int = 2,
    db_path: str | None = None,
) -> list[dict]:
    ensure_tool_usage_table(get_db, db_path)
    with get_db(db_path) as conn:
        conditions = []
        params = []

        if last_tool:
            conditions.append("prev_tool = ?")
            params.append(last_tool)
        if context_type:
            conditions.append("context_type = ?")
            params.append(context_type)

        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        rows = conn.execute(
            f"SELECT tool_name, COUNT(*) as count, AVG(success) as success_rate "
            f"FROM tool_usage_log {where} "
            f"GROUP BY tool_name HAVING count >= ? "
            f"ORDER BY count DESC",
            params + [min_count],
        ).fetchall()

        total = sum(r["count"] for r in rows)
        results = []
        for row in rows:
            results.append(
                {
                    "tool": row["tool_name"],
                    "count": row["count"],
                    "probability": round(row["count"] / total, 3) if total > 0 else 0,
                    "success_rate": round(row["success_rate"], 3),
                }
            )
        return results


def get_tool_usage_stats(get_db: GetDbFn, db_path: str | None = None) -> dict:
    ensure_tool_usage_table(get_db, db_path)
    with get_db(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) as c FROM tool_usage_log").fetchone()["c"]
        top_tools = conn.execute(
            "SELECT tool_name, COUNT(*) as count, AVG(success) as success_rate "
            "FROM tool_usage_log GROUP BY tool_name ORDER BY count DESC LIMIT 20"
        ).fetchall()
        top_transitions = conn.execute(
            "SELECT prev_tool, tool_name, COUNT(*) as count "
            "FROM tool_usage_log WHERE prev_tool IS NOT NULL "
            "GROUP BY prev_tool, tool_name ORDER BY count DESC LIMIT 20"
        ).fetchall()
        return {
            "total_invocations": total,
            "top_tools": [dict(row) for row in top_tools],
            "top_transitions": [dict(row) for row in top_transitions],
        }


def get_alternative_tools(
    get_db: GetDbFn,
    *,
    failed_tool: str,
    context_type: str | None = None,
    db_path: str | None = None,
) -> list[dict]:
    ensure_tool_usage_table(get_db, db_path)
    with get_db(db_path) as conn:
        conditions = ["tool_name != ?"]
        params = [failed_tool]
        if context_type:
            conditions.append("context_type = ?")
            params.append(context_type)

        where = "WHERE " + " AND ".join(conditions)
        rows = conn.execute(
            f"SELECT tool_name, COUNT(*) as count, AVG(success) as success_rate "
            f"FROM tool_usage_log {where} "
            f"GROUP BY tool_name HAVING count >= 2 "
            f"ORDER BY (COUNT(*) * AVG(success)) DESC LIMIT 5",
            params,
        ).fetchall()

        pred_rows = conn.execute(
            "SELECT DISTINCT prev_tool FROM tool_usage_log WHERE tool_name = ? AND prev_tool IS NOT NULL",
            (failed_tool,),
        ).fetchall()
        predecessors = [row["prev_tool"] for row in pred_rows]

        alt_from_pred = []
        for predecessor in predecessors[:3]:
            alt_rows = conn.execute(
                "SELECT tool_name, COUNT(*) as count, AVG(success) as success_rate "
                "FROM tool_usage_log WHERE prev_tool = ? AND tool_name != ? "
                "GROUP BY tool_name HAVING count >= 1 "
                "ORDER BY (COUNT(*) * AVG(success)) DESC LIMIT 3",
                (predecessor, failed_tool),
            ).fetchall()
            alt_from_pred.extend([dict(row) for row in alt_rows])

        results = []
        seen = set()
        for row in list(rows) + alt_from_pred:
            name = row["tool_name"] if isinstance(row, dict) else row[0]
            if name in seen:
                continue
            seen.add(name)
            count = row["count"] if isinstance(row, dict) else row[1]
            success_rate = row["success_rate"] if isinstance(row, dict) else row[2]
            results.append(
                {
                    "tool": name,
                    "count": count,
                    "success_rate": round(float(success_rate), 3),
                    "expected_value": round(float(count) * float(success_rate), 2),
                }
            )

        results.sort(key=lambda item: item["expected_value"], reverse=True)
        return results[:5]
