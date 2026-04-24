from __future__ import annotations

import json
import time
from typing import Any, Callable


GetDbFn = Callable[[str | None], Any]


def wm_load(
    get_db: GetDbFn,
    session_id: str,
    memory_id: int | None = None,
    content: str | None = None,
    relevance: float = 1.0,
    db_path: str | None = None,
) -> int:
    """Load an item into working memory and enforce the 7-item limit."""
    now = int(time.time() * 1000)
    if not content and memory_id:
        with get_db(db_path) as conn:
            row = conn.execute(
                "SELECT title, content FROM structured_memory WHERE id = ?",
                (memory_id,),
            ).fetchone()
            if row:
                content = f"{row['title']}: {row['content'][:300]}"
    if not content:
        return -1

    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO working_memory (session_id, memory_id, content, relevance, added_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (session_id, memory_id, content, relevance, now),
        )
        wm_id = cursor.lastrowid
        conn.execute(
            "DELETE FROM working_memory WHERE session_id = ? AND id NOT IN "
            "(SELECT id FROM working_memory WHERE session_id = ? "
            "ORDER BY relevance DESC, added_at DESC LIMIT 7)",
            (session_id, session_id),
        )
        return wm_id


def wm_set(
    get_db: GetDbFn,
    session_id: str,
    key: str,
    value: str,
    relevance: float = 1.0,
    db_path: str | None = None,
) -> int:
    """Set a key-value pair in working memory with upsert semantics."""
    now = int(time.time() * 1000)
    content_json = json.dumps({"key": key, "value": value})
    key_pattern = f'"key": "{key}"'

    with get_db(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM working_memory "
            "WHERE session_id = ? AND content LIKE ?",
            (session_id, f"%{key_pattern}%"),
        ).fetchone()

        if existing:
            conn.execute(
                "UPDATE working_memory SET content = ?, relevance = ?, added_at = ? "
                "WHERE id = ?",
                (content_json, relevance, now, existing["id"]),
            )
            return existing["id"]

        cursor = conn.execute(
            "INSERT INTO working_memory (session_id, memory_id, content, relevance, added_at) "
            "VALUES (?, NULL, ?, ?, ?)",
            (session_id, content_json, relevance, now),
        )
        return cursor.lastrowid


def wm_get(get_db: GetDbFn, session_id: str, db_path: str | None = None) -> list[dict]:
    """Get current working-memory contents for a session."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM working_memory WHERE session_id = ? "
            "ORDER BY relevance DESC, added_at DESC",
            (session_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def wm_clear(get_db: GetDbFn, session_id: str, db_path: str | None = None):
    """Clear working memory for a session."""
    with get_db(db_path) as conn:
        conn.execute("DELETE FROM working_memory WHERE session_id = ?", (session_id,))


def wm_clear_all(get_db: GetDbFn, db_path: str | None = None):
    """Clear all working-memory entries."""
    with get_db(db_path) as conn:
        conn.execute("DELETE FROM working_memory")


def wm_update_relevance(
    get_db: GetDbFn,
    wm_id: int,
    relevance: float,
    db_path: str | None = None,
):
    """Update relevance of a working-memory item."""
    with get_db(db_path) as conn:
        conn.execute("UPDATE working_memory SET relevance = ? WHERE id = ?", (relevance, wm_id))
