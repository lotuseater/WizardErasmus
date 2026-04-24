from __future__ import annotations

import os
import time
import uuid
from typing import Any, Callable, Optional


GetDbFn = Callable[[str | None], Any]


def create_instance(
    get_db: GetDbFn,
    project_path: str,
    project_name: Optional[str] = None,
    launch_command: str = "claude",
    instance_id: Optional[str] = None,
    db_path: str | None = None,
) -> str:
    """Create a new instance record and return its ID."""
    instance_id = (instance_id or "").strip() or str(uuid.uuid4())[:8]
    if not project_name:
        project_name = os.path.basename(project_path.rstrip("/\\"))
    launch_command = (launch_command or "claude").strip() or "claude"
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO instances (id, project_path, project_name, launch_command, state, created_at, last_checked) "
            "VALUES (?, ?, ?, ?, 'starting', ?, ?)",
            (instance_id, project_path, project_name, launch_command, now, now),
        )
    return instance_id


def update_instance(
    get_db: GetDbFn,
    instance_id: str,
    *,
    db_path: str | None = None,
    **kwargs,
):
    """Update mutable instance fields."""
    allowed = {
        "vscode_hwnd",
        "state",
        "current_task",
        "last_output",
        "last_checked",
        "launch_command",
        "project_name",
    }
    updates = {k: v for k, v in kwargs.items() if k in allowed}
    if not updates:
        return
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = list(updates.values()) + [instance_id]
    with get_db(db_path) as conn:
        conn.execute(f"UPDATE instances SET {set_clause} WHERE id = ?", values)


def get_instance(get_db: GetDbFn, instance_id: str, db_path: str | None = None) -> Optional[dict]:
    """Get a single instance by ID."""
    with get_db(db_path) as conn:
        row = conn.execute("SELECT * FROM instances WHERE id = ?", (instance_id,)).fetchone()
        return dict(row) if row else None


def list_instances(get_db: GetDbFn, db_path: str | None = None) -> list[dict]:
    """List all non-stopped instances."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM instances WHERE state != 'stopped' ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def delete_instance(get_db: GetDbFn, instance_id: str, db_path: str | None = None):
    """Remove an instance."""
    with get_db(db_path) as conn:
        conn.execute("DELETE FROM instances WHERE id = ?", (instance_id,))


def queue_magichat_message(
    get_db: GetDbFn,
    direction: str,
    content: str,
    sender: str = "wizard",
    target_instance_id: Optional[str] = None,
    db_path: str | None = None,
) -> int:
    """Queue a MagicHat message and return its row ID."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO magichat_messages (direction, content, target_instance_id, sender, timestamp) "
            "VALUES (?, ?, ?, ?, ?)",
            (direction, content, target_instance_id, sender, now),
        )
        return cursor.lastrowid


def get_unread_messages(
    get_db: GetDbFn,
    direction: str = "incoming",
    db_path: str | None = None,
) -> list[dict]:
    """Get unread messages by direction."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM magichat_messages WHERE direction = ? AND read = 0 ORDER BY timestamp ASC",
            (direction,),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_messages_read(
    get_db: GetDbFn,
    message_ids: list[int],
    db_path: str | None = None,
):
    """Mark messages as read."""
    if not message_ids:
        return
    placeholders = ",".join("?" for _ in message_ids)
    with get_db(db_path) as conn:
        conn.execute(
            f"UPDATE magichat_messages SET read = 1 WHERE id IN ({placeholders})",
            message_ids,
        )


def queue_task(
    get_db: GetDbFn,
    instance_id: str,
    instruction: str,
    db_path: str | None = None,
) -> int:
    """Queue an instruction for an instance and return the task ID."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO instance_tasks (instance_id, instruction, status, created_at) "
            "VALUES (?, ?, 'queued', ?)",
            (instance_id, instruction, now),
        )
        return cursor.lastrowid


def get_queued_tasks(
    get_db: GetDbFn,
    instance_id: Optional[str] = None,
    db_path: str | None = None,
) -> list[dict]:
    """Get queued tasks, optionally filtered by instance."""
    with get_db(db_path) as conn:
        if instance_id:
            rows = conn.execute(
                "SELECT * FROM instance_tasks WHERE instance_id = ? AND status = 'queued' ORDER BY created_at ASC",
                (instance_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM instance_tasks WHERE status = 'queued' ORDER BY created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]


def update_task_status(
    get_db: GetDbFn,
    task_id: int,
    status: str,
    db_path: str | None = None,
):
    """Update task status and stamp completion time when needed."""
    updates = {"status": status}
    if status == "completed":
        updates["completed_at"] = int(time.time() * 1000)
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = list(updates.values()) + [task_id]
    with get_db(db_path) as conn:
        conn.execute(f"UPDATE instance_tasks SET {set_clause} WHERE id = ?", values)


def save_snapshot(
    get_db: GetDbFn,
    instance_id: str,
    terminal_text: str,
    state: str,
    db_path: str | None = None,
):
    """Save a progress snapshot and keep only the most recent 50 rows."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO progress_snapshots (instance_id, terminal_text, state, timestamp) "
            "VALUES (?, ?, ?, ?)",
            (instance_id, terminal_text, state, now),
        )
        conn.execute(
            "DELETE FROM progress_snapshots WHERE instance_id = ? AND id NOT IN "
            "(SELECT id FROM progress_snapshots WHERE instance_id = ? ORDER BY timestamp DESC LIMIT 50)",
            (instance_id, instance_id),
        )


def get_latest_snapshot(
    get_db: GetDbFn,
    instance_id: str,
    db_path: str | None = None,
) -> Optional[dict]:
    """Get the most recent snapshot for an instance."""
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM progress_snapshots WHERE instance_id = ? ORDER BY timestamp DESC LIMIT 1",
            (instance_id,),
        ).fetchone()
        return dict(row) if row else None


def list_recent_snapshots(
    get_db: GetDbFn,
    instance_id: str,
    limit: int = 5,
    db_path: str | None = None,
) -> list[dict]:
    """Get recent snapshots for an instance, newest first."""
    safe_limit = max(1, int(limit))
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM progress_snapshots WHERE instance_id = ? "
            "ORDER BY timestamp DESC LIMIT ?",
            (instance_id, safe_limit),
        ).fetchall()
        return [dict(r) for r in rows]
