"""
Wizard Shared SQLite Database
==============================
Shared state between C++ bridge service and Python MCP server.
Tables: instances, magichat_messages, progress_snapshots, instance_tasks
"""

import json
import sqlite3
import os
import time
import uuid
from contextlib import contextmanager
from typing import Optional

DEFAULT_DB_PATH = os.environ.get("WIZARD_DB", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "wizard_state.db"
))

SCHEMA = """
CREATE TABLE IF NOT EXISTS structured_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_type TEXT NOT NULL,
    category TEXT,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    keywords TEXT,
    confidence REAL DEFAULT 0.8,
    use_count INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL,
    last_accessed INTEGER,
    last_validated INTEGER,
    decay_rate REAL DEFAULT 0.1,
    project_scope TEXT,
    related_ids TEXT,
    source TEXT DEFAULT 'auto'
);

CREATE INDEX IF NOT EXISTS idx_memory_type ON structured_memory(memory_type);
CREATE INDEX IF NOT EXISTS idx_memory_keywords ON structured_memory(keywords);
CREATE INDEX IF NOT EXISTS idx_memory_project ON structured_memory(project_scope);

CREATE TABLE IF NOT EXISTS instances (
    id TEXT PRIMARY KEY,
    project_path TEXT NOT NULL,
    project_name TEXT NOT NULL,
    vscode_hwnd INTEGER,
    state TEXT DEFAULT 'starting',
    current_task TEXT,
    last_output TEXT,
    created_at INTEGER,
    last_checked INTEGER
);

CREATE TABLE IF NOT EXISTS magichat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    direction TEXT NOT NULL,
    content TEXT NOT NULL,
    target_instance_id TEXT,
    sender TEXT,
    timestamp INTEGER NOT NULL,
    read INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS progress_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id TEXT NOT NULL,
    terminal_text TEXT,
    state TEXT,
    timestamp INTEGER NOT NULL,
    FOREIGN KEY (instance_id) REFERENCES instances(id)
);

CREATE TABLE IF NOT EXISTS instance_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id TEXT NOT NULL,
    instruction TEXT NOT NULL,
    status TEXT DEFAULT 'queued',
    created_at INTEGER,
    completed_at INTEGER,
    FOREIGN KEY (instance_id) REFERENCES instances(id)
);
"""


def _resolve_path(db_path: Optional[str]) -> str:
    """Resolve db_path at call time, not definition time."""
    return db_path if db_path is not None else DEFAULT_DB_PATH


@contextmanager
def get_db(db_path: str = None):
    """Context manager for database connections with WAL mode."""
    conn = sqlite3.connect(_resolve_path(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: str = None):
    """Initialize the database schema."""
    with get_db(db_path) as conn:
        conn.executescript(SCHEMA)


# ── Instance operations ──────────────────────────────────────────────

def create_instance(project_path: str, project_name: Optional[str] = None,
                    db_path: str = None) -> str:
    """Create a new instance record. Returns instance ID."""
    instance_id = str(uuid.uuid4())[:8]
    if not project_name:
        project_name = os.path.basename(project_path.rstrip("/\\"))
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO instances (id, project_path, project_name, state, created_at, last_checked) "
            "VALUES (?, ?, ?, 'starting', ?, ?)",
            (instance_id, project_path, project_name, now, now)
        )
    return instance_id


def update_instance(instance_id: str, db_path: str = None, **kwargs):
    """Update instance fields."""
    allowed = {"vscode_hwnd", "state", "current_task", "last_output", "last_checked"}
    updates = {k: v for k, v in kwargs.items() if k in allowed}
    if not updates:
        return
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = list(updates.values()) + [instance_id]
    with get_db(db_path) as conn:
        conn.execute(f"UPDATE instances SET {set_clause} WHERE id = ?", values)


def get_instance(instance_id: str, db_path: str = None) -> Optional[dict]:
    """Get a single instance by ID."""
    with get_db(db_path) as conn:
        row = conn.execute("SELECT * FROM instances WHERE id = ?", (instance_id,)).fetchone()
        return dict(row) if row else None


def list_instances(db_path: str = None) -> list[dict]:
    """List all non-stopped instances."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM instances WHERE state != 'stopped' ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def delete_instance(instance_id: str, db_path: str = None):
    """Remove an instance."""
    with get_db(db_path) as conn:
        conn.execute("DELETE FROM instances WHERE id = ?", (instance_id,))


# ── MagicHat message operations ─────────────────────────────────────

def queue_magichat_message(direction: str, content: str, sender: str = "wizard",
                           target_instance_id: Optional[str] = None,
                           db_path: str = None) -> int:
    """Queue a message for MagicHat. Returns message ID."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO magichat_messages (direction, content, target_instance_id, sender, timestamp) "
            "VALUES (?, ?, ?, ?, ?)",
            (direction, content, target_instance_id, sender, now)
        )
        return cursor.lastrowid


def get_unread_messages(direction: str = "incoming",
                        db_path: str = None) -> list[dict]:
    """Get unread messages by direction."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM magichat_messages WHERE direction = ? AND read = 0 ORDER BY timestamp ASC",
            (direction,)
        ).fetchall()
        return [dict(r) for r in rows]


def mark_messages_read(message_ids: list[int], db_path: str = None):
    """Mark messages as read."""
    if not message_ids:
        return
    placeholders = ",".join("?" for _ in message_ids)
    with get_db(db_path) as conn:
        conn.execute(
            f"UPDATE magichat_messages SET read = 1 WHERE id IN ({placeholders})",
            message_ids
        )


# ── Task queue operations ────────────────────────────────────────────

def queue_task(instance_id: str, instruction: str,
               db_path: str = None) -> int:
    """Queue an instruction for an instance. Returns task ID."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO instance_tasks (instance_id, instruction, status, created_at) "
            "VALUES (?, ?, 'queued', ?)",
            (instance_id, instruction, now)
        )
        return cursor.lastrowid


def get_queued_tasks(instance_id: Optional[str] = None,
                     db_path: str = None) -> list[dict]:
    """Get queued tasks, optionally filtered by instance."""
    with get_db(db_path) as conn:
        if instance_id:
            rows = conn.execute(
                "SELECT * FROM instance_tasks WHERE instance_id = ? AND status = 'queued' ORDER BY created_at ASC",
                (instance_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM instance_tasks WHERE status = 'queued' ORDER BY created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]


def update_task_status(task_id: int, status: str, db_path: str = None):
    """Update task status (queued/sent/completed)."""
    updates = {"status": status}
    if status == "completed":
        updates["completed_at"] = int(time.time() * 1000)
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = list(updates.values()) + [task_id]
    with get_db(db_path) as conn:
        conn.execute(f"UPDATE instance_tasks SET {set_clause} WHERE id = ?", values)


# ── Progress snapshots ───────────────────────────────────────────────

def save_snapshot(instance_id: str, terminal_text: str, state: str,
                  db_path: str = None):
    """Save a progress snapshot (OCR capture)."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO progress_snapshots (instance_id, terminal_text, state, timestamp) "
            "VALUES (?, ?, ?, ?)",
            (instance_id, terminal_text, state, now)
        )
        # Keep only last 50 snapshots per instance
        conn.execute(
            "DELETE FROM progress_snapshots WHERE instance_id = ? AND id NOT IN "
            "(SELECT id FROM progress_snapshots WHERE instance_id = ? ORDER BY timestamp DESC LIMIT 50)",
            (instance_id, instance_id)
        )


def get_latest_snapshot(instance_id: str, db_path: str = None) -> Optional[dict]:
    """Get most recent snapshot for an instance."""
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM progress_snapshots WHERE instance_id = ? ORDER BY timestamp DESC LIMIT 1",
            (instance_id,)
        ).fetchone()
        return dict(row) if row else None


# ── Structured memory operations ─────────────────────────────────────

def save_memory(memory_type: str, title: str, content: str,
                category: str = None, keywords: str = None,
                confidence: float = 0.8, project_scope: str = None,
                source: str = "auto", db_path: str = None) -> int:
    """Save a structured memory. Returns memory ID."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO structured_memory "
            "(memory_type, category, title, content, keywords, confidence, "
            "created_at, last_accessed, project_scope, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (memory_type, category, title, content, keywords, confidence,
             now, now, project_scope, source)
        )
        return cursor.lastrowid


def recall_memories(query: str = None, memory_type: str = None,
                    category: str = None, project_scope: str = None,
                    max_results: int = 10, db_path: str = None) -> list[dict]:
    """Recall memories with keyword search, type filter, and recency weighting."""
    with get_db(db_path) as conn:
        conditions = []
        params = []

        if memory_type:
            conditions.append("memory_type = ?")
            params.append(memory_type)
        if category:
            conditions.append("category = ?")
            params.append(category)
        if project_scope:
            conditions.append("(project_scope = ? OR project_scope IS NULL)")
            params.append(project_scope)
        if query:
            # Split query into words, match ANY word (OR) for broader recall
            words = query.strip().split()
            word_conditions = []
            for word in words:
                if len(word) < 2:
                    continue
                pattern = f"%{word}%"
                word_conditions.append(
                    "(title LIKE ? OR content LIKE ? OR keywords LIKE ?)")
                params.extend([pattern, pattern, pattern])
            if word_conditions:
                conditions.append("(" + " OR ".join(word_conditions) + ")")

        where = " AND ".join(conditions) if conditions else "1=1"
        rows = conn.execute(
            f"SELECT * FROM structured_memory WHERE {where} "
            f"ORDER BY last_accessed DESC, confidence DESC "
            f"LIMIT ?",
            params + [max_results]
        ).fetchall()

        # Update access time and use_count for returned memories
        ids = [dict(r)["id"] for r in rows]
        if ids:
            now = int(time.time() * 1000)
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE structured_memory SET last_accessed = ?, use_count = use_count + 1 "
                f"WHERE id IN ({placeholders})",
                [now] + ids
            )

        return [dict(r) for r in rows]


def validate_memory(memory_id: int, db_path: str = None):
    """Mark a memory as still valid (resets decay clock)."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE structured_memory SET last_validated = ? WHERE id = ?",
            (now, memory_id)
        )


def link_memories(id1: int, id2: int, relationship: str,
                  db_path: str = None):
    """Create an associative link between two memories."""
    with get_db(db_path) as conn:
        # Store links as JSON array in related_ids
        for src, tgt in [(id1, id2), (id2, id1)]:
            row = conn.execute(
                "SELECT related_ids FROM structured_memory WHERE id = ?",
                (src,)
            ).fetchone()
            if row:
                existing = json.loads(row["related_ids"]) if row["related_ids"] else []
                link = {"id": tgt, "relationship": relationship}
                if not any(l["id"] == tgt for l in existing):
                    existing.append(link)
                    conn.execute(
                        "UPDATE structured_memory SET related_ids = ? WHERE id = ?",
                        (json.dumps(existing), src)
                    )


def memory_stats(db_path: str = None) -> dict:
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
            (now - 7 * day_ms,)
        ).fetchone()
        stale = conn.execute(
            "SELECT COUNT(*) as count FROM structured_memory WHERE last_accessed < ?",
            (now - 30 * day_ms,)
        ).fetchone()

        return {
            "total": total["count"],
            "by_type": {r["memory_type"]: r["count"] for r in by_type},
            "by_category": {r["category"]: r["count"] for r in by_category},
            "fresh_7d": fresh["count"],
            "stale_30d": stale["count"]
        }


def delete_memory(memory_id: int, db_path: str = None):
    """Delete a memory by ID."""
    with get_db(db_path) as conn:
        conn.execute("DELETE FROM structured_memory WHERE id = ?", (memory_id,))


def traverse_knowledge_graph(start_id: int, depth: int = 2,
                             db_path: str = None) -> dict:
    """Traverse the knowledge graph from a starting memory node.
    Returns connected memories up to the given depth."""
    visited = set()
    result = {"nodes": [], "edges": []}

    def _traverse(mem_id: int, current_depth: int):
        if mem_id in visited or current_depth > depth:
            return
        visited.add(mem_id)

        with get_db(db_path) as conn:
            row = conn.execute(
                "SELECT * FROM structured_memory WHERE id = ?", (mem_id,)
            ).fetchone()
            if not row:
                return
            mem = dict(row)
            result["nodes"].append({
                "id": mem["id"],
                "title": mem["title"],
                "type": mem["memory_type"],
                "category": mem["category"],
                "project": mem["project_scope"]
            })

            # Follow links
            if mem.get("related_ids"):
                links = json.loads(mem["related_ids"])
                for link in links:
                    result["edges"].append({
                        "from": mem_id,
                        "to": link["id"],
                        "relationship": link["relationship"]
                    })
                    _traverse(link["id"], current_depth + 1)

    _traverse(start_id, 0)
    return result


def cross_project_search(query: str, max_results: int = 10,
                         db_path: str = None) -> list[dict]:
    """Search memories across ALL projects (global + project-scoped)."""
    with get_db(db_path) as conn:
        words = query.strip().split()
        conditions = []
        params = []
        for word in words:
            pattern = f"%{word}%"
            conditions.append(
                "(title LIKE ? OR content LIKE ? OR keywords LIKE ?)")
            params.extend([pattern, pattern, pattern])
        where = " AND ".join(conditions) if conditions else "1=1"
        rows = conn.execute(
            f"SELECT * FROM structured_memory "
            f"WHERE {where} "
            f"ORDER BY confidence DESC, last_accessed DESC "
            f"LIMIT ?",
            params + [max_results]
        ).fetchall()
        return [dict(r) for r in rows]


# Initialize on import
init_db()
