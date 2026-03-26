"""
Wizard Shared SQLite Database
==============================
Shared state between C++ bridge service and Python MCP server.
Tables: instances, magichat_messages, progress_snapshots, instance_tasks
"""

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


# Initialize on import
init_db()
