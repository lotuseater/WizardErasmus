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

-- ── Brain-like graph: proper edges table (replaces related_ids JSON) ──
CREATE TABLE IF NOT EXISTS memory_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL,
    target_id INTEGER NOT NULL,
    relationship TEXT NOT NULL,
    weight REAL DEFAULT 1.0,
    created_at INTEGER NOT NULL,
    last_activated INTEGER,
    co_activation_count INTEGER DEFAULT 0,
    FOREIGN KEY (source_id) REFERENCES structured_memory(id) ON DELETE CASCADE,
    FOREIGN KEY (target_id) REFERENCES structured_memory(id) ON DELETE CASCADE,
    UNIQUE(source_id, target_id, relationship)
);

CREATE INDEX IF NOT EXISTS idx_edges_source ON memory_edges(source_id);
CREATE INDEX IF NOT EXISTS idx_edges_target ON memory_edges(target_id);
CREATE INDEX IF NOT EXISTS idx_edges_weight ON memory_edges(weight DESC);

-- ── Working memory: session-scoped, ~7 items like human WM ──────────
CREATE TABLE IF NOT EXISTS working_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    memory_id INTEGER,
    content TEXT NOT NULL,
    relevance REAL DEFAULT 1.0,
    added_at INTEGER NOT NULL,
    FOREIGN KEY (memory_id) REFERENCES structured_memory(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_wm_session ON working_memory(session_id);

-- ── Prolog fact store: auto-derived facts from memories ──────────────
CREATE TABLE IF NOT EXISTS prolog_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id INTEGER,
    fact TEXT NOT NULL,
    kb_name TEXT DEFAULT 'auto',
    created_at INTEGER NOT NULL,
    FOREIGN KEY (memory_id) REFERENCES structured_memory(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_prolog_kb ON prolog_facts(kb_name);

-- ── Bayesian confidence: track hypotheses with evidence in decibels ──
CREATE TABLE IF NOT EXISTS bayesian_hypotheses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    task_context TEXT NOT NULL,
    hypothesis TEXT NOT NULL,
    prior_db REAL DEFAULT 0.0,
    current_db REAL DEFAULT 0.0,
    evidence_log TEXT DEFAULT '[]',
    status TEXT DEFAULT 'active',
    outcome TEXT,
    created_at INTEGER NOT NULL,
    resolved_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_bayes_session ON bayesian_hypotheses(session_id);
CREATE INDEX IF NOT EXISTS idx_bayes_status ON bayesian_hypotheses(status);

-- ── Calibration log: track prediction accuracy over time ─────────────
CREATE TABLE IF NOT EXISTS calibration_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    predicted_db REAL NOT NULL,
    predicted_level TEXT NOT NULL,
    actual_outcome TEXT,
    action_description TEXT,
    domain TEXT,
    created_at INTEGER NOT NULL,
    resolved_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_calibration_domain ON calibration_log(domain);

-- ── Production patterns: compiled multi-step procedures (ACT-R) ──────
CREATE TABLE IF NOT EXISTS production_patterns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern_name TEXT NOT NULL UNIQUE,
    steps TEXT NOT NULL,
    preconditions TEXT,
    postconditions TEXT,
    success_count INTEGER DEFAULT 0,
    fail_count INTEGER DEFAULT 0,
    avg_duration_ms INTEGER,
    last_used INTEGER,
    compiled_from TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_patterns_name ON production_patterns(pattern_name);

-- ── Impasse log: track stuck states and resolutions (SOAR) ───────────
CREATE TABLE IF NOT EXISTS impasse_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_goal TEXT NOT NULL,
    stuck_description TEXT NOT NULL,
    attempts INTEGER DEFAULT 0,
    subgoal TEXT,
    resolution TEXT,
    status TEXT DEFAULT 'open',
    created_at INTEGER NOT NULL,
    resolved_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_impasse_status ON impasse_log(status);

-- ── Defeaters: rebutting/undercutting defeaters for memories & hypotheses ─
CREATE TABLE IF NOT EXISTS defeaters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id INTEGER NOT NULL,
    target_type TEXT NOT NULL DEFAULT 'memory',
    defeater_type TEXT NOT NULL DEFAULT 'rebutting',
    description TEXT NOT NULL,
    source_evidence TEXT,
    is_active INTEGER DEFAULT 1,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_defeaters_target ON defeaters(target_id, target_type);

-- ── Belief revision log: audit trail of AGM belief changes ───────────
CREATE TABLE IF NOT EXISTS belief_revision_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation TEXT NOT NULL,
    memory_id INTEGER,
    old_content TEXT,
    new_content TEXT,
    reason TEXT,
    contradicting_ids TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_revision_memory ON belief_revision_log(memory_id);

-- ── Metacognitive routing log: track fast/slow decisions ─────────────
CREATE TABLE IF NOT EXISTS metacognitive_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_description TEXT NOT NULL,
    route TEXT NOT NULL,
    reason TEXT,
    procedure_name TEXT,
    confidence_db REAL,
    complexity_score REAL,
    outcome TEXT,
    created_at INTEGER NOT NULL,
    resolved_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_metacog_route ON metacognitive_log(route);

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
    conn = sqlite3.connect(_resolve_path(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: str = None):
    """Initialize the database schema."""
    with get_db(db_path) as conn:
        conn.executescript(SCHEMA)
        # Migrations: add columns that didn't exist in earlier schema versions
        for col, typ, default in [
            ("epistemic_status", "TEXT", "'believed'"),
            ("verification_method", "TEXT", "NULL"),
            ("strength", "REAL", "1.0"),
            ("ease_factor", "REAL", "2.5"),
            ("review_interval", "REAL", "1.0"),
            ("next_review", "INTEGER", "NULL"),
            ("embedding", "BLOB", "NULL"),
        ]:
            try:
                conn.execute(
                    f"ALTER TABLE structured_memory ADD COLUMN {col} {typ} DEFAULT {default}"
                )
            except sqlite3.OperationalError:
                pass  # Column already exists

        # Migrations for production_patterns table
        for col, typ, default in [
            ("preconditions", "TEXT", "NULL"),
            ("postconditions", "TEXT", "NULL"),
        ]:
            try:
                conn.execute(
                    f"ALTER TABLE production_patterns ADD COLUMN {col} {typ} DEFAULT {default}"
                )
            except sqlite3.OperationalError:
                pass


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
        new_id = cursor.lastrowid

        # Compute and store embedding for semantic search
        try:
            from embedding_utils import embed_text
            emb = embed_text(f"{title}. {content}")
            if emb is not None:
                conn.execute(
                    "UPDATE structured_memory SET embedding = ? WHERE id = ?",
                    (emb, new_id)
                )
        except Exception:
            pass  # Graceful degradation if embeddings unavailable

        return new_id


def recall_memories(query: str = None, memory_type: str = None,
                    category: str = None, project_scope: str = None,
                    max_results: int = 10, db_path: str = None) -> list[dict]:
    """Recall memories with hybrid semantic + keyword search, type filter, and freshness decay.
    Uses embedding cosine similarity when available, falls back to keyword LIKE matching."""
    import math

    # Try embedding search path first
    query_embedding = None
    if query:
        try:
            from embedding_utils import embed_text
            query_embedding = embed_text(query)
        except Exception:
            pass

    with get_db(db_path) as conn:
        now = int(time.time() * 1000)
        day_ms = 86400000
        query_words = [w.lower() for w in query.strip().split() if len(w) >= 2] if query else []

        if query_embedding is not None:
            # ── Semantic search path ──
            # Fetch candidates with embeddings (filtered by type/category/scope)
            conditions = ["embedding IS NOT NULL",
                          "epistemic_status NOT IN ('disproven', 'superseded')"]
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

            where = " AND ".join(conditions)
            rows = conn.execute(
                f"SELECT * FROM structured_memory WHERE {where}",
                params
            ).fetchall()

            # Also fetch keyword-matched rows WITHOUT embeddings (fallback for un-embedded)
            kw_conditions = ["embedding IS NULL",
                             "epistemic_status NOT IN ('disproven', 'superseded')"]
            kw_params = []
            if memory_type:
                kw_conditions.append("memory_type = ?")
                kw_params.append(memory_type)
            if category:
                kw_conditions.append("category = ?")
                kw_params.append(category)
            if project_scope:
                kw_conditions.append("(project_scope = ? OR project_scope IS NULL)")
                kw_params.append(project_scope)
            if query_words:
                word_conds = []
                for word in query_words:
                    pattern = f"%{word}%"
                    word_conds.append(
                        "(LOWER(title) LIKE ? OR LOWER(content) LIKE ? OR LOWER(keywords) LIKE ?)")
                    kw_params.extend([pattern, pattern, pattern])
                kw_conditions.append("(" + " OR ".join(word_conds) + ")")

            kw_where = " AND ".join(kw_conditions)
            kw_rows = conn.execute(
                f"SELECT * FROM structured_memory WHERE {kw_where} LIMIT ?",
                kw_params + [max_results * 3]
            ).fetchall()

            from embedding_utils import cosine_similarity

            scored = []
            for row in rows:
                m = dict(row)
                emb_bytes = m.pop("embedding", None)
                if emb_bytes:
                    semantic_sim = cosine_similarity(query_embedding, emb_bytes)
                else:
                    semantic_sim = 0.0

                # Keyword score for blending
                keyword_score = 0.0
                if query_words:
                    searchable = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
                    matches = sum(1 for w in query_words if w in searchable)
                    keyword_score = matches / len(query_words) if query_words else 0

                # Hybrid: 70% semantic + 30% keyword
                relevance = semantic_sim * 0.7 + keyword_score * 0.3

                # Freshness (Ebbinghaus)
                age_days = (now - (m.get("last_accessed") or m.get("created_at") or now)) / day_ms
                strength = m.get("strength") or 1.0
                freshness = math.exp(-age_days / max(strength, 0.1)) if age_days > 0 else 1.0

                score = (relevance * 0.8 + m.get("confidence", 0.5) * 0.2) * max(freshness, 0.05)
                if m.get("use_count", 0) > 5:
                    score += 0.05

                m["_score"] = round(score, 3)
                m["_semantic_sim"] = round(semantic_sim, 3)
                scored.append(m)

            # Add keyword-only fallback rows (un-embedded memories)
            for row in kw_rows:
                m = dict(row)
                m.pop("embedding", None)
                keyword_score = 0.0
                if query_words:
                    searchable = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
                    matches = sum(1 for w in query_words if w in searchable)
                    keyword_score = matches / len(query_words) if query_words else 0

                age_days = (now - (m.get("last_accessed") or m.get("created_at") or now)) / day_ms
                strength = m.get("strength") or 1.0
                freshness = math.exp(-age_days / max(strength, 0.1)) if age_days > 0 else 1.0

                score = (keyword_score * 0.8 + m.get("confidence", 0.5) * 0.2) * max(freshness, 0.05)
                if m.get("use_count", 0) > 5:
                    score += 0.05

                m["_score"] = round(score, 3)
                m["_semantic_sim"] = 0.0
                scored.append(m)

        else:
            # ── Keyword-only fallback (original path) ──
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
            if query_words:
                word_conditions = []
                for word in query_words:
                    pattern = f"%{word}%"
                    word_conditions.append(
                        "(LOWER(title) LIKE ? OR LOWER(content) LIKE ? OR LOWER(keywords) LIKE ?)")
                    params.extend([pattern, pattern, pattern])
                if word_conditions:
                    conditions.append("(" + " OR ".join(word_conditions) + ")")

            where = " AND ".join(conditions) if conditions else "1=1"
            fetch_limit = max_results * 3
            rows = conn.execute(
                f"SELECT * FROM structured_memory WHERE {where} "
                f"ORDER BY last_accessed DESC, confidence DESC "
                f"LIMIT ?",
                params + [fetch_limit]
            ).fetchall()

            scored = []
            for row in rows:
                m = dict(row)
                m.pop("embedding", None)
                score = m.get("confidence", 0.5)

                if query_words:
                    searchable = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
                    matches = sum(1 for w in query_words if w in searchable)
                    relevance = matches / len(query_words) if query_words else 0
                    score += relevance * 0.5

                age_days = (now - (m.get("last_accessed") or m.get("created_at") or now)) / day_ms
                strength = m.get("strength") or 1.0
                freshness = math.exp(-age_days / max(strength, 0.1)) if age_days > 0 else 1.0
                score *= max(freshness, 0.05)

                if m.get("use_count", 0) > 5:
                    score += 0.1

                m["_score"] = round(score, 3)
                scored.append(m)

        # Sort by computed score descending, take top N
        scored.sort(key=lambda m: m["_score"], reverse=True)
        results = scored[:max_results]

        # Update access time, use_count, and SM-2 strength for returned memories
        ids = [m["id"] for m in results]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE structured_memory SET last_accessed = ?, use_count = use_count + 1, "
                f"strength = MIN(strength * (1.0 + 0.1 * COALESCE(ease_factor, 2.5)), 365.0), "
                f"review_interval = COALESCE(review_interval, 1.0) * COALESCE(ease_factor, 2.5), "
                f"next_review = ? + CAST(COALESCE(review_interval, 1.0) * COALESCE(ease_factor, 2.5) * 86400000 AS INTEGER) "
                f"WHERE id IN ({placeholders})",
                [now, now] + ids
            )

        return results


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
    if id1 == id2:
        return  # Prevent self-links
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


def find_duplicate_memory(title: str, content: str, memory_type: str = None,
                         db_path: str = None) -> Optional[dict]:
    """Check if a similar memory already exists. Returns the match or None."""
    with get_db(db_path) as conn:
        # Check for exact title match first
        row = conn.execute(
            "SELECT * FROM structured_memory WHERE LOWER(title) = LOWER(?)",
            (title,)
        ).fetchone()
        if row:
            return dict(row)
        # Check for high content overlap (first 100 chars)
        snippet = content[:100].lower()
        if len(snippet) > 20:
            row = conn.execute(
                "SELECT * FROM structured_memory WHERE LOWER(SUBSTR(content, 1, 100)) = ?",
                (snippet,)
            ).fetchone()
            if row:
                return dict(row)
    return None


def decay_memories(max_age_days: int = 180, min_confidence: float = 0.1,
                   db_path: str = None) -> int:
    """Apply Ebbinghaus-style decay to memory confidence.
    Uses strength-based exponential decay: R = e^(-t/S).
    Returns number of memories decayed."""
    import math
    now = int(time.time() * 1000)
    day_ms = 86400000
    with get_db(db_path) as conn:
        # Get memories that haven't been accessed recently
        stale_threshold = now - 7 * day_ms  # Check anything older than 7 days
        rows = conn.execute(
            "SELECT id, confidence, strength, last_accessed, created_at "
            "FROM structured_memory WHERE last_accessed < ? AND confidence > ?",
            (stale_threshold, min_confidence)
        ).fetchall()

        decayed = 0
        for row in rows:
            age_days = (now - (row["last_accessed"] or row["created_at"] or now)) / day_ms
            strength = row["strength"] or 1.0
            # Ebbinghaus: R = e^(-t/S)
            retention = math.exp(-age_days / max(strength, 0.1))
            new_conf = max(min_confidence, row["confidence"] * retention)
            if new_conf < row["confidence"]:
                conn.execute(
                    "UPDATE structured_memory SET confidence = ? WHERE id = ?",
                    (round(new_conf, 4), row["id"])
                )
                decayed += 1

        # Delete very old memories below minimum confidence
        expiry = now - max_age_days * day_ms
        conn.execute(
            "DELETE FROM structured_memory WHERE last_accessed < ? AND confidence <= ?",
            (expiry, min_confidence)
        )
        return decayed


def cross_project_search(query: str, max_results: int = 10,
                         db_path: str = None) -> list[dict]:
    """Search memories across ALL projects with case-insensitive matching and relevance scoring."""
    with get_db(db_path) as conn:
        words = [w.lower() for w in query.strip().split() if len(w) >= 2]
        if not words:
            return []
        # Use OR matching for broader recall
        conditions = []
        params = []
        for word in words:
            pattern = f"%{word}%"
            conditions.append(
                "(LOWER(title) LIKE ? OR LOWER(content) LIKE ? OR LOWER(keywords) LIKE ?)")
            params.extend([pattern, pattern, pattern])
        where = " OR ".join(conditions)
        rows = conn.execute(
            f"SELECT * FROM structured_memory WHERE {where} "
            f"ORDER BY confidence DESC, last_accessed DESC "
            f"LIMIT ?",
            params + [max_results * 2]
        ).fetchall()
        # Score by match quality
        results = []
        for row in rows:
            m = dict(row)
            searchable = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
            m["_score"] = sum(1 for w in words if w in searchable) / len(words)
            results.append(m)
        results.sort(key=lambda m: m["_score"], reverse=True)
        return results[:max_results]


# ── Brain-like graph operations (memory_edges table) ─────────────────

def add_edge(source_id: int, target_id: int, relationship: str,
             weight: float = 1.0, db_path: str = None) -> bool:
    """Add a directed edge between two memories. Returns True if created, False if exists."""
    if source_id == target_id:
        return False
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        try:
            conn.execute(
                "INSERT INTO memory_edges (source_id, target_id, relationship, weight, created_at, last_activated) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (source_id, target_id, relationship, weight, now, now)
            )
            return True
        except sqlite3.IntegrityError:
            # Edge already exists — update weight instead
            conn.execute(
                "UPDATE memory_edges SET weight = MAX(weight, ?), last_activated = ? "
                "WHERE source_id = ? AND target_id = ? AND relationship = ?",
                (weight, now, source_id, target_id, relationship)
            )
            return False


def add_bidirectional_edge(id1: int, id2: int, relationship: str,
                           weight: float = 1.0, db_path: str = None):
    """Add edges in both directions (symmetric relationship)."""
    add_edge(id1, id2, relationship, weight, db_path)
    add_edge(id2, id1, relationship, weight, db_path)


def get_neighbors(memory_id: int, direction: str = "both",
                  min_weight: float = 0.0, db_path: str = None) -> list[dict]:
    """Get connected memories. direction: 'outgoing', 'incoming', or 'both'."""
    with get_db(db_path) as conn:
        results = []
        if direction in ("outgoing", "both"):
            rows = conn.execute(
                "SELECT e.*, m.title, m.memory_type, m.category, m.confidence "
                "FROM memory_edges e JOIN structured_memory m ON e.target_id = m.id "
                "WHERE e.source_id = ? AND e.weight >= ? ORDER BY e.weight DESC",
                (memory_id, min_weight)
            ).fetchall()
            results.extend([{**dict(r), "direction": "outgoing"} for r in rows])
        if direction in ("incoming", "both"):
            rows = conn.execute(
                "SELECT e.*, m.title, m.memory_type, m.category, m.confidence "
                "FROM memory_edges e JOIN structured_memory m ON e.source_id = m.id "
                "WHERE e.target_id = ? AND e.weight >= ? ORDER BY e.weight DESC",
                (memory_id, min_weight)
            ).fetchall()
            results.extend([{**dict(r), "direction": "incoming"} for r in rows])
        return results


def spreading_activation(start_ids: list[int], initial_activation: float = 1.0,
                         decay_factor: float = 0.7, min_activation: float = 0.05,
                         max_nodes: int = 20, db_path: str = None) -> list[dict]:
    """Spreading activation through the memory graph.
    Like neural priming: activating memory A spreads energy to connected memories,
    which then spread weaker energy to their neighbors, and so on.
    Returns memories sorted by activation strength."""
    activations = {}  # memory_id -> activation level
    to_process = []

    # Seed initial nodes
    for mid in start_ids:
        activations[mid] = initial_activation
        to_process.append((mid, initial_activation))

    # Spread activation (BFS with decay)
    visited_edges = set()
    while to_process and len(activations) < max_nodes:
        current_id, current_activation = to_process.pop(0)
        if current_activation < min_activation:
            continue
        neighbors = get_neighbors(current_id, db_path=db_path)
        for n in neighbors:
            target = n["target_id"] if n["direction"] == "outgoing" else n["source_id"]
            edge_key = (current_id, target)
            if edge_key in visited_edges:
                continue
            visited_edges.add(edge_key)
            # Activation spreads with decay * edge weight
            spread = current_activation * decay_factor * n.get("weight", 1.0)
            if spread < min_activation:
                continue
            if target in activations:
                activations[target] = max(activations[target], spread)  # Max, not sum
            else:
                activations[target] = spread
                to_process.append((target, spread))

    # Fetch full memory data for activated nodes
    if not activations:
        return []
    with get_db(db_path) as conn:
        placeholders = ",".join("?" for _ in activations)
        rows = conn.execute(
            f"SELECT * FROM structured_memory WHERE id IN ({placeholders})",
            list(activations.keys())
        ).fetchall()
        results = []
        for row in rows:
            m = dict(row)
            m["_activation"] = round(activations[m["id"]], 4)
            results.append(m)
        results.sort(key=lambda m: m["_activation"], reverse=True)
        return results


def hebbian_strengthen(memory_ids: list[int], session_id: str = None,
                       strengthen_amount: float = 0.1, db_path: str = None) -> int:
    """Hebbian learning: strengthen edges between co-activated memories.
    'Neurons that fire together wire together.'
    When multiple memories are recalled in the same context, strengthen their connections.

    Uses a single DB connection for all operations to avoid nested connection
    lock conflicts (SQLite only allows one writer at a time)."""
    if len(memory_ids) < 2:
        return 0
    now = int(time.time() * 1000)
    strengthened = 0
    with get_db(db_path) as conn:
        for i in range(len(memory_ids)):
            for j in range(i + 1, len(memory_ids)):
                id1, id2 = memory_ids[i], memory_ids[j]
                if id1 == id2:
                    continue
                # Try to update existing edge
                result = conn.execute(
                    "UPDATE memory_edges SET weight = MIN(weight + ?, 5.0), "
                    "co_activation_count = co_activation_count + 1, last_activated = ? "
                    "WHERE (source_id = ? AND target_id = ?) OR (source_id = ? AND target_id = ?)",
                    (strengthen_amount, now, id1, id2, id2, id1)
                )
                if result.rowcount > 0:
                    strengthened += result.rowcount
                else:
                    # Create new edges inline (avoid nested get_db connection)
                    try:
                        conn.execute(
                            "INSERT INTO memory_edges "
                            "(source_id, target_id, relationship, weight, created_at, last_activated) "
                            "VALUES (?, ?, 'co_activated', ?, ?, ?)",
                            (id1, id2, strengthen_amount, now, now)
                        )
                        conn.execute(
                            "INSERT INTO memory_edges "
                            "(source_id, target_id, relationship, weight, created_at, last_activated) "
                            "VALUES (?, ?, 'co_activated', ?, ?, ?)",
                            (id2, id1, strengthen_amount, now, now)
                        )
                        strengthened += 2
                    except sqlite3.IntegrityError:
                        # Edge already exists (race condition), just update
                        conn.execute(
                            "UPDATE memory_edges SET weight = MAX(weight, ?), last_activated = ? "
                            "WHERE source_id = ? AND target_id = ?",
                            (strengthen_amount, now, id1, id2)
                        )
                        strengthened += 1
    return strengthened


def memory_centrality(top_n: int = 10, db_path: str = None) -> list[dict]:
    """Find the most connected memories (highest degree centrality).
    These are the 'hub' memories that connect many concepts."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT m.id, m.title, m.memory_type, m.category, m.confidence, "
            "COUNT(DISTINCT e1.id) + COUNT(DISTINCT e2.id) as degree, "
            "COALESCE(SUM(e1.weight), 0) + COALESCE(SUM(e2.weight), 0) as total_weight "
            "FROM structured_memory m "
            "LEFT JOIN memory_edges e1 ON m.id = e1.source_id "
            "LEFT JOIN memory_edges e2 ON m.id = e2.target_id "
            "GROUP BY m.id "
            "HAVING degree > 0 "
            "ORDER BY total_weight DESC "
            "LIMIT ?",
            (top_n,)
        ).fetchall()
        return [dict(r) for r in rows]


def consolidate_memories(db_path: str = None) -> dict:
    """Memory consolidation (like sleep).
    1. Strengthen frequently co-activated edges
    2. Promote high-use episodic → semantic
    3. Prune orphan low-confidence nodes
    4. Decay weak edges"""
    stats = {"promoted": 0, "pruned_orphans": 0, "decayed_edges": 0, "merged": 0}
    now = int(time.time() * 1000)
    day_ms = 86400000

    with get_db(db_path) as conn:
        # 1. Promote frequently-accessed episodic memories to semantic
        # (Facts extracted from repeated experiences)
        rows = conn.execute(
            "SELECT id, title, content, keywords, category FROM structured_memory "
            "WHERE memory_type = 'episodic' AND use_count >= 5 AND confidence >= 0.7"
        ).fetchall()
        for row in rows:
            m = dict(row)
            conn.execute(
                "UPDATE structured_memory SET memory_type = 'semantic', "
                "source = 'consolidated' WHERE id = ?",
                (m["id"],)
            )
            stats["promoted"] += 1

        # 2. Prune orphan low-confidence memories (no edges, low confidence, old)
        stale_threshold = now - 60 * day_ms
        conn.execute(
            "DELETE FROM structured_memory WHERE confidence < 0.2 "
            "AND last_accessed < ? "
            "AND id NOT IN (SELECT DISTINCT source_id FROM memory_edges) "
            "AND id NOT IN (SELECT DISTINCT target_id FROM memory_edges)",
            (stale_threshold,)
        )
        stats["pruned_orphans"] = conn.execute(
            "SELECT changes()").fetchone()[0]

        # 3. Decay weak edges not activated recently
        edge_stale = now - 30 * day_ms
        conn.execute(
            "UPDATE memory_edges SET weight = weight * 0.9 "
            "WHERE last_activated < ? AND weight > 0.1",
            (edge_stale,)
        )
        stats["decayed_edges"] = conn.execute(
            "SELECT changes()").fetchone()[0]

        # 4. Delete very weak edges
        conn.execute("DELETE FROM memory_edges WHERE weight < 0.05")

    return stats


# ── Working memory operations ────────────────────────────────────────

def wm_load(session_id: str, memory_id: int = None, content: str = None,
            relevance: float = 1.0, db_path: str = None) -> int:
    """Load an item into working memory. Enforces ~7 item limit."""
    now = int(time.time() * 1000)
    if not content and memory_id:
        with get_db(db_path) as conn:
            row = conn.execute(
                "SELECT title, content FROM structured_memory WHERE id = ?",
                (memory_id,)
            ).fetchone()
            if row:
                content = f"{row['title']}: {row['content'][:300]}"
    if not content:
        return -1

    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO working_memory (session_id, memory_id, content, relevance, added_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (session_id, memory_id, content, relevance, now)
        )
        wm_id = cursor.lastrowid
        # Enforce ~7 item limit (evict least relevant)
        conn.execute(
            "DELETE FROM working_memory WHERE session_id = ? AND id NOT IN "
            "(SELECT id FROM working_memory WHERE session_id = ? "
            "ORDER BY relevance DESC, added_at DESC LIMIT 7)",
            (session_id, session_id)
        )
        return wm_id


def wm_get(session_id: str, db_path: str = None) -> list[dict]:
    """Get current working memory contents for a session."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM working_memory WHERE session_id = ? "
            "ORDER BY relevance DESC, added_at DESC",
            (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def wm_clear(session_id: str, db_path: str = None):
    """Clear working memory for a session."""
    with get_db(db_path) as conn:
        conn.execute("DELETE FROM working_memory WHERE session_id = ?",
                     (session_id,))


def wm_update_relevance(wm_id: int, relevance: float, db_path: str = None):
    """Update relevance of a working memory item."""
    with get_db(db_path) as conn:
        conn.execute("UPDATE working_memory SET relevance = ? WHERE id = ?",
                     (relevance, wm_id))


# ── Prolog fact store operations ────────────────────────────────────

def store_prolog_fact(fact: str, kb_name: str = "auto",
                      memory_id: int = None, db_path: str = None) -> int:
    """Store an auto-derived Prolog fact linked to a memory."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        # Check for duplicate fact
        existing = conn.execute(
            "SELECT id FROM prolog_facts WHERE fact = ? AND kb_name = ?",
            (fact, kb_name)
        ).fetchone()
        if existing:
            return existing["id"]
        cursor = conn.execute(
            "INSERT INTO prolog_facts (memory_id, fact, kb_name, created_at) "
            "VALUES (?, ?, ?, ?)",
            (memory_id, fact, kb_name, now)
        )
        return cursor.lastrowid


def get_prolog_facts(kb_name: str = "auto", db_path: str = None) -> list[dict]:
    """Get all Prolog facts for a knowledge base."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM prolog_facts WHERE kb_name = ? ORDER BY created_at",
            (kb_name,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_all_prolog_facts(db_path: str = None) -> list[str]:
    """Get all Prolog facts as a flat list of strings."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT fact FROM prolog_facts ORDER BY kb_name, created_at"
        ).fetchall()
        return [r["fact"] for r in rows]


# ── Graph-based recall (uses memory_edges instead of related_ids) ────

def traverse_graph(start_id: int, depth: int = 2,
                   min_weight: float = 0.0, db_path: str = None) -> dict:
    """Traverse the memory graph using the edges table.
    More efficient and feature-rich than the old related_ids JSON traversal."""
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
                "id": mem["id"], "title": mem["title"],
                "type": mem["memory_type"], "category": mem["category"],
                "confidence": mem["confidence"], "project": mem["project_scope"]
            })
            # Follow edges (both directions)
            edges = conn.execute(
                "SELECT * FROM memory_edges WHERE source_id = ? AND weight >= ?",
                (mem_id, min_weight)
            ).fetchall()
            for e in edges:
                result["edges"].append({
                    "from": e["source_id"], "to": e["target_id"],
                    "relationship": e["relationship"],
                    "weight": e["weight"]
                })
                _traverse(e["target_id"], current_depth + 1)

    _traverse(start_id, 0)
    return result


# ── Enhanced memory stats with graph metrics ─────────────────────────

def enhanced_stats(db_path: str = None) -> dict:
    """Memory stats including graph metrics, Bayesian tracking, and cognitive stats."""
    base = memory_stats(db_path)
    with get_db(db_path) as conn:
        edge_count = conn.execute("SELECT COUNT(*) as c FROM memory_edges").fetchone()["c"]
        avg_weight = conn.execute(
            "SELECT AVG(weight) as w FROM memory_edges"
        ).fetchone()["w"]
        wm_count = conn.execute("SELECT COUNT(*) as c FROM working_memory").fetchone()["c"]
        fact_count = conn.execute("SELECT COUNT(*) as c FROM prolog_facts").fetchone()["c"]
        hub_nodes = memory_centrality(top_n=5, db_path=db_path)

        # Bayesian hypothesis stats
        active_hypotheses = conn.execute(
            "SELECT COUNT(*) as c FROM bayesian_hypotheses WHERE status = 'active'"
        ).fetchone()["c"]
        resolved_hypotheses = conn.execute(
            "SELECT COUNT(*) as c FROM bayesian_hypotheses WHERE status = 'resolved'"
        ).fetchone()["c"]

        # Calibration stats
        calibration_total = conn.execute(
            "SELECT COUNT(*) as c FROM calibration_log"
        ).fetchone()["c"]
        calibration_resolved = conn.execute(
            "SELECT COUNT(*) as c FROM calibration_log WHERE actual_outcome IS NOT NULL"
        ).fetchone()["c"]

        # Production patterns
        compiled_count = conn.execute(
            "SELECT COUNT(*) as c FROM production_patterns WHERE success_count >= 3"
        ).fetchone()["c"]
        total_patterns = conn.execute(
            "SELECT COUNT(*) as c FROM production_patterns"
        ).fetchone()["c"]

        # Impasse stats
        open_impasses = conn.execute(
            "SELECT COUNT(*) as c FROM impasse_log WHERE status != 'resolved'"
        ).fetchone()["c"]
        resolved_impasses = conn.execute(
            "SELECT COUNT(*) as c FROM impasse_log WHERE status = 'resolved'"
        ).fetchone()["c"]

        # Chunkable memories
        chunkable = conn.execute(
            "SELECT COUNT(*) as c FROM memory_edges WHERE weight >= 3.5 AND co_activation_count >= 5"
        ).fetchone()["c"]

    base["graph"] = {
        "total_edges": edge_count,
        "avg_edge_weight": round(avg_weight or 0, 3),
        "working_memory_items": wm_count,
        "prolog_facts": fact_count,
        "hub_memories": [{"id": h["id"], "title": h["title"],
                          "degree": h["degree"]} for h in hub_nodes]
    }
    base["bayesian"] = {
        "active_hypotheses": active_hypotheses,
        "resolved_hypotheses": resolved_hypotheses,
    }
    base["calibration"] = {
        "total_predictions": calibration_total,
        "resolved": calibration_resolved,
    }
    base["production_compilation"] = {
        "total_patterns": total_patterns,
        "compiled_procedures": compiled_count,
    }
    base["impasses"] = {
        "open": open_impasses,
        "resolved": resolved_impasses,
    }
    base["chunking"] = {
        "chunkable_pairs": chunkable,
    }
    return base


# ── Bayesian confidence operations ───────────────────────────────────

def create_hypothesis_set(session_id: str, task_context: str,
                          hypotheses: list[dict],
                          db_path: str = None) -> list[int]:
    """Create a set of competing hypotheses for Bayesian evaluation.
    Each hypothesis dict: {"name": str, "prior_db": float}.
    Returns list of hypothesis IDs."""
    now = int(time.time() * 1000)
    ids = []
    with get_db(db_path) as conn:
        for h in hypotheses:
            cursor = conn.execute(
                "INSERT INTO bayesian_hypotheses "
                "(session_id, task_context, hypothesis, prior_db, current_db, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, task_context, h["name"],
                 h.get("prior_db", 0.0), h.get("prior_db", 0.0), now)
            )
            ids.append(cursor.lastrowid)
    return ids


def update_hypothesis_evidence(hypothesis_id: int, evidence_desc: str,
                                likelihood_db: float,
                                db_path: str = None) -> dict:
    """Update a hypothesis with new evidence (in decibels).
    likelihood_db = 10 * log10(P(evidence|H) / P(evidence|not-H))
    Positive = supports hypothesis, negative = undermines it."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM bayesian_hypotheses WHERE id = ?",
            (hypothesis_id,)
        ).fetchone()
        if not row:
            return {"error": "hypothesis not found"}
        h = dict(row)
        evidence_log = json.loads(h["evidence_log"])
        evidence_log.append({
            "description": evidence_desc,
            "db": likelihood_db,
            "timestamp": now
        })
        new_db = h["current_db"] + likelihood_db
        conn.execute(
            "UPDATE bayesian_hypotheses SET current_db = ?, evidence_log = ? WHERE id = ?",
            (new_db, json.dumps(evidence_log), hypothesis_id)
        )
        return {
            "hypothesis": h["hypothesis"],
            "prior_db": h["prior_db"],
            "current_db": round(new_db, 2),
            "evidence_count": len(evidence_log),
            "level": "HIGH" if new_db > 10 else "MEDIUM" if new_db > 0 else "LOW"
        }


def get_hypotheses(session_id: str = None, task_context: str = None,
                   status: str = "active", db_path: str = None) -> list[dict]:
    """Get hypotheses, optionally filtered by session/task/status."""
    with get_db(db_path) as conn:
        conditions = []
        params = []
        if session_id:
            conditions.append("session_id = ?")
            params.append(session_id)
        if task_context:
            conditions.append("task_context LIKE ?")
            params.append(f"%{task_context}%")
        if status:
            conditions.append("status = ?")
            params.append(status)
        where = " AND ".join(conditions) if conditions else "1=1"
        rows = conn.execute(
            f"SELECT * FROM bayesian_hypotheses WHERE {where} ORDER BY current_db DESC",
            params
        ).fetchall()
        return [dict(r) for r in rows]


def resolve_hypothesis(hypothesis_id: int, outcome: str,
                        db_path: str = None):
    """Resolve a hypothesis (correct/incorrect/partial)."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE bayesian_hypotheses SET status = 'resolved', outcome = ?, resolved_at = ? "
            "WHERE id = ?",
            (outcome, now, hypothesis_id)
        )


# ── Calibration log operations ──────────────────────────────────────

def log_calibration(predicted_db: float, predicted_level: str,
                    action_description: str, domain: str = None,
                    db_path: str = None) -> int:
    """Log a confidence prediction for later calibration tracking."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO calibration_log "
            "(predicted_db, predicted_level, action_description, domain, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (predicted_db, predicted_level, action_description, domain, now)
        )
        return cursor.lastrowid


def resolve_calibration(cal_id: int, actual_outcome: str,
                         db_path: str = None):
    """Record the actual outcome for a calibration entry."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE calibration_log SET actual_outcome = ?, resolved_at = ? WHERE id = ?",
            (actual_outcome, now, cal_id)
        )


def get_calibration_stats(domain: str = None, db_path: str = None) -> dict:
    """Compute calibration statistics: how accurate are our confidence predictions?"""
    with get_db(db_path) as conn:
        conditions = ["actual_outcome IS NOT NULL"]
        params = []
        if domain:
            conditions.append("domain = ?")
            params.append(domain)
        where = " AND ".join(conditions)
        rows = conn.execute(
            f"SELECT predicted_level, actual_outcome FROM calibration_log WHERE {where}",
            params
        ).fetchall()

        if not rows:
            return {"total": 0, "message": "No resolved calibration entries yet"}

        # Count accuracy per predicted level
        stats = {"HIGH": {"total": 0, "correct": 0},
                 "MEDIUM": {"total": 0, "correct": 0},
                 "LOW": {"total": 0, "correct": 0}}
        for r in rows:
            level = r["predicted_level"]
            if level in stats:
                stats[level]["total"] += 1
                if r["actual_outcome"] == "success":
                    stats[level]["correct"] += 1

        # Compute accuracy rates
        result = {"total": len(rows), "by_level": {}}
        for level, data in stats.items():
            if data["total"] > 0:
                result["by_level"][level] = {
                    "total": data["total"],
                    "correct": data["correct"],
                    "accuracy": round(data["correct"] / data["total"], 3)
                }
        return result


# ── Production pattern operations (ACT-R compilation) ────────────────

def record_pattern_step(pattern_name: str, steps: list[str],
                         duration_ms: int = None,
                         preconditions: list[str] = None,
                         postconditions: list[str] = None,
                         db_path: str = None) -> dict:
    """Record a completed multi-step pattern. If seen 3+ times, mark as compiled.

    Preconditions: what must be true for this pattern to work (e.g., "file exists", "tests pass")
    Postconditions: what is true after the pattern succeeds (e.g., "build succeeds", "bug fixed")
    Inspired by Curry-Howard correspondence: procedures as typed functions with signatures."""
    now = int(time.time() * 1000)
    steps_json = json.dumps(steps)
    pre_json = json.dumps(preconditions) if preconditions else None
    post_json = json.dumps(postconditions) if postconditions else None
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM production_patterns WHERE pattern_name = ?",
            (pattern_name,)
        ).fetchone()
        if row:
            existing = dict(row)
            new_count = existing["success_count"] + 1
            # Update running average duration
            if duration_ms and existing["avg_duration_ms"]:
                avg = (existing["avg_duration_ms"] * existing["success_count"] + duration_ms) / new_count
            else:
                avg = duration_ms or existing["avg_duration_ms"]
            # Merge preconditions/postconditions (accumulate from multiple invocations)
            update_pre = pre_json or existing.get("preconditions")
            update_post = post_json or existing.get("postconditions")
            conn.execute(
                "UPDATE production_patterns SET success_count = ?, avg_duration_ms = ?, "
                "preconditions = COALESCE(?, preconditions), "
                "postconditions = COALESCE(?, postconditions), "
                "last_used = ? WHERE id = ?",
                (new_count, avg, update_pre, update_post, now, existing["id"])
            )
            compiled = new_count >= 3
            return {
                "pattern": pattern_name, "count": new_count,
                "compiled": compiled,
                "preconditions": preconditions or _parse_json(existing.get("preconditions")),
                "postconditions": postconditions or _parse_json(existing.get("postconditions")),
                "message": f"Pattern '{pattern_name}' seen {new_count} times" +
                           (" — COMPILED as procedure" if compiled else "")
            }
        else:
            conn.execute(
                "INSERT INTO production_patterns "
                "(pattern_name, steps, preconditions, postconditions, "
                "success_count, avg_duration_ms, last_used, created_at) "
                "VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                (pattern_name, steps_json, pre_json, post_json, duration_ms, now, now)
            )
            return {"pattern": pattern_name, "count": 1, "compiled": False,
                    "message": f"New pattern '{pattern_name}' recorded (1/3 for compilation)"}


def _parse_json(s):
    """Safe JSON parse, returns None on failure."""
    if not s:
        return None
    try:
        return json.loads(s)
    except Exception:
        return None


def record_pattern_failure(pattern_name: str, db_path: str = None):
    """Record a pattern failure (decompile if too many failures)."""
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE production_patterns SET fail_count = fail_count + 1 WHERE pattern_name = ?",
            (pattern_name,)
        )


def get_compiled_patterns(min_count: int = 3, db_path: str = None) -> list[dict]:
    """Get all compiled (frequently successful) patterns."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM production_patterns WHERE success_count >= ? "
            "AND (fail_count * 2) < success_count "
            "ORDER BY success_count DESC",
            (min_count,)
        ).fetchall()
        return [dict(r) for r in rows]


def find_matching_pattern(step_prefix: str, db_path: str = None) -> list[dict]:
    """Find compiled patterns that start with a given step (for auto-completion)."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM production_patterns WHERE success_count >= 3 "
            "AND steps LIKE ? ORDER BY success_count DESC LIMIT 5",
            (f'["{step_prefix}%',)
        ).fetchall()
        return [dict(r) for r in rows]


# ── Impasse operations (SOAR-style) ─────────────────────────────────

def create_impasse(original_goal: str, stuck_description: str,
                   attempts: int = 0, db_path: str = None) -> int:
    """Record an impasse (stuck state) for a goal."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO impasse_log "
            "(original_goal, stuck_description, attempts, created_at) "
            "VALUES (?, ?, ?, ?)",
            (original_goal, stuck_description, attempts, now)
        )
        return cursor.lastrowid


def set_impasse_subgoal(impasse_id: int, subgoal: str,
                         db_path: str = None):
    """Set the subgoal to resolve an impasse."""
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE impasse_log SET subgoal = ?, status = 'investigating' WHERE id = ?",
            (subgoal, impasse_id)
        )


def resolve_impasse(impasse_id: int, resolution: str,
                     db_path: str = None):
    """Resolve an impasse with the solution found."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE impasse_log SET resolution = ?, status = 'resolved', resolved_at = ? "
            "WHERE id = ?",
            (resolution, now, impasse_id)
        )


def find_similar_impasse(goal: str, db_path: str = None) -> list[dict]:
    """Find past impasses similar to current goal (for learning from past resolutions).
    Uses embedding similarity when available, falls back to keyword matching."""
    # Try embedding search
    try:
        from embedding_utils import embed_text, cosine_similarity
        goal_emb = embed_text(goal)
    except Exception:
        goal_emb = None

    words = [w.lower() for w in goal.strip().split() if len(w) >= 3]

    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM impasse_log WHERE status = 'resolved' "
            "ORDER BY resolved_at DESC LIMIT 50"
        ).fetchall()

        if not rows:
            return []

        scored = []
        for row in rows:
            m = dict(row)
            text = f"{m.get('original_goal', '')} {m.get('stuck_description', '')}"

            if goal_emb is not None:
                try:
                    row_emb = embed_text(text)
                    if row_emb:
                        m["_score"] = cosine_similarity(goal_emb, row_emb)
                        scored.append(m)
                        continue
                except Exception:
                    pass

            # Keyword fallback
            if words:
                text_lower = text.lower()
                matches = sum(1 for w in words if w in text_lower)
                if matches > 0:
                    m["_score"] = matches / len(words)
                    scored.append(m)

        scored.sort(key=lambda m: m["_score"], reverse=True)
        return scored[:5]


def get_open_impasses(db_path: str = None) -> list[dict]:
    """Get all open (unresolved) impasses."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM impasse_log WHERE status != 'resolved' ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


# ── Memory chunking operations ──────────────────────────────────────

def find_chunkable_memories(weight_threshold: float = 3.5,
                             min_coactivations: int = 5,
                             db_path: str = None) -> list[dict]:
    """Find pairs of memories that should be chunked (merged).
    Returns pairs with strong edges (high weight + many co-activations)."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT e.source_id, e.target_id, e.weight, e.co_activation_count, "
            "m1.title as source_title, m1.memory_type as source_type, "
            "m2.title as target_title, m2.memory_type as target_type "
            "FROM memory_edges e "
            "JOIN structured_memory m1 ON e.source_id = m1.id "
            "JOIN structured_memory m2 ON e.target_id = m2.id "
            "WHERE e.weight >= ? AND e.co_activation_count >= ? "
            "ORDER BY e.weight DESC, e.co_activation_count DESC",
            (weight_threshold, min_coactivations)
        ).fetchall()
        return [dict(r) for r in rows]


def chunk_memories(source_id: int, target_id: int, chunk_title: str,
                   chunk_content: str, db_path: str = None) -> int:
    """Merge two memories into a chunk. Creates new semantic memory,
    links it to originals, and marks originals as chunked."""
    now = int(time.time() * 1000)

    # Step 1: Create chunk memory and read edges (single connection)
    edges_to_copy = []
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO structured_memory "
            "(memory_type, category, title, content, keywords, confidence, "
            "created_at, last_accessed, source) "
            "VALUES ('semantic', 'chunk', ?, ?, ?, 0.9, ?, ?, 'chunked')",
            (chunk_title, chunk_content, f"chunk,merged,{source_id},{target_id}", now, now)
        )
        chunk_id = cursor.lastrowid

        # Read edges to copy (while we have the connection)
        for orig_id in (source_id, target_id):
            edges = conn.execute(
                "SELECT target_id, relationship, weight FROM memory_edges "
                "WHERE source_id = ? AND target_id NOT IN (?, ?)",
                (orig_id, source_id, target_id)
            ).fetchall()
            for e in edges:
                edges_to_copy.append((e["target_id"], e["relationship"], e["weight"]))

    # Step 2: Add edges (separate connections to avoid lock)
    add_edge(chunk_id, source_id, "chunked_from", weight=2.0, db_path=db_path)
    add_edge(chunk_id, target_id, "chunked_from", weight=2.0, db_path=db_path)
    for target, rel, weight in edges_to_copy:
        add_edge(chunk_id, target, rel, weight * 0.8, db_path=db_path)

    return chunk_id


# ── Belief revision operations (AGM framework) ─────────────────────

def find_contradicting_memories(content: str, keywords: str = None,
                                 db_path: str = None) -> list[dict]:
    """Find memories that may contradict the given content.
    Uses embedding similarity to find semantically related memories,
    then negation-polarity analysis to detect contradictions.
    Falls back to keyword overlap if embeddings unavailable."""
    words = [w.lower() for w in content.strip().split() if len(w) >= 3]
    if not words:
        return []

    # Negation indicators that flip meaning
    negations = {"not", "no", "never", "without", "removed", "deleted",
                 "wrong", "incorrect", "false", "broken", "failed",
                 "unnecessary", "deprecated", "obsolete", "replaced"}

    content_lower = content.lower()
    content_has_negation = any(neg in content_lower for neg in negations)

    # Try embedding-based candidate retrieval
    content_emb = None
    try:
        from embedding_utils import embed_text, cosine_similarity
        content_emb = embed_text(content)
    except Exception:
        pass

    with get_db(db_path) as conn:
        if content_emb is not None:
            # Semantic: fetch all non-disproven memories with embeddings
            rows = conn.execute(
                "SELECT * FROM structured_memory "
                "WHERE embedding IS NOT NULL AND epistemic_status != 'disproven' "
            ).fetchall()

            # Score by cosine similarity, keep top candidates
            candidates = []
            for row in rows:
                m = dict(row)
                emb = m.pop("embedding", None)
                if emb:
                    sim = cosine_similarity(content_emb, emb)
                    if sim > 0.3:  # Only consider reasonably similar memories
                        m["_semantic_sim"] = sim
                        candidates.append(m)
            candidates.sort(key=lambda m: m["_semantic_sim"], reverse=True)
            candidates = candidates[:20]
        else:
            # Keyword fallback
            conditions = []
            params = []
            for word in words[:10]:
                if word not in negations:
                    pattern = f"%{word}%"
                    conditions.append(
                        "(LOWER(title) LIKE ? OR LOWER(content) LIKE ?)")
                    params.extend([pattern, pattern])
            if not conditions:
                return []
            where = " OR ".join(conditions)
            rows = conn.execute(
                f"SELECT * FROM structured_memory WHERE ({where}) "
                f"AND epistemic_status != 'disproven' "
                f"ORDER BY confidence DESC LIMIT 20",
                params
            ).fetchall()
            candidates = [dict(r) for r in rows]
            for c in candidates:
                c.pop("embedding", None)

        # Negation polarity analysis on candidates
        contradictions = []
        for m in candidates:
            m_content = m.get("content", "").lower()
            m_has_negation = any(neg in m_content for neg in negations)

            if content_has_negation != m_has_negation:
                topic_words = [w for w in words if w not in negations]
                shared = sum(1 for w in topic_words if w in m_content)
                if shared >= 2 or (shared >= 1 and len(topic_words) <= 3):
                    m["_contradiction_score"] = shared / max(len(topic_words), 1)
                    if "_semantic_sim" in m:
                        m["_contradiction_score"] += m["_semantic_sim"] * 0.3
                    contradictions.append(m)

        contradictions.sort(key=lambda m: m["_contradiction_score"], reverse=True)
        return contradictions[:5]


def embed_all_memories(batch_size: int = 50, db_path: str = None) -> dict:
    """Backfill embeddings for all memories that don't have one yet.
    Run once after installing sentence-transformers to enable semantic search."""
    try:
        from embedding_utils import embed_text, embedding_available
        if not embedding_available():
            return {"error": "sentence-transformers not installed. Run: pip install sentence-transformers numpy"}
    except ImportError:
        return {"error": "embedding_utils module not found"}

    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT id, title, content FROM structured_memory WHERE embedding IS NULL"
        ).fetchall()

    total = len(rows)
    embedded = 0
    errors = 0

    for i in range(0, total, batch_size):
        batch = rows[i:i + batch_size]
        with get_db(db_path) as conn:
            for row in batch:
                text = f"{row['title']}. {row['content']}"
                try:
                    emb = embed_text(text)
                    if emb is not None:
                        conn.execute(
                            "UPDATE structured_memory SET embedding = ? WHERE id = ?",
                            (emb, row["id"])
                        )
                        embedded += 1
                except Exception:
                    errors += 1

    return {"embedded": embedded, "total": total, "errors": errors,
            "remaining": total - embedded - errors}


def revise_belief(new_content: str, new_title: str, memory_type: str = "semantic",
                  category: str = None, keywords: str = None,
                  confidence: float = 0.8, reason: str = None,
                  epistemic_status: str = "believed",
                  db_path: str = None) -> dict:
    """AGM belief revision: add new belief while handling contradictions.
    Implements Levi identity: Revise = Contract(¬new) + Expand(new).

    Returns dict with new_memory_id, contracted_ids, contradictions_found."""
    now = int(time.time() * 1000)

    # Step 1: Find contradicting memories (contraction candidates)
    contradictions = find_contradicting_memories(new_content, keywords, db_path)
    contracted_ids = []

    # Step 2: Contract — mark contradicting beliefs as superseded
    if contradictions:
        with get_db(db_path) as conn:
            for m in contradictions:
                old_status = m.get("epistemic_status", "believed")
                if epistemic_status == "known" or old_status != "known":
                    # New known fact overrides believed; believed overrides believed
                    conn.execute(
                        "UPDATE structured_memory SET epistemic_status = 'superseded', "
                        "confidence = MIN(confidence, 0.3) WHERE id = ?",
                        (m["id"],)
                    )
                    contracted_ids.append(m["id"])
                    # Log the revision
                    conn.execute(
                        "INSERT INTO belief_revision_log "
                        "(operation, memory_id, old_content, new_content, reason, "
                        "contradicting_ids, created_at) "
                        "VALUES ('contract', ?, ?, ?, ?, ?, ?)",
                        (m["id"], m.get("content", "")[:500], new_content[:500],
                         reason or "Contradicted by new evidence",
                         json.dumps(contracted_ids), now)
                    )

    # Step 3: Expand — save the new memory
    new_id = save_memory(
        memory_type=memory_type, title=new_title, content=new_content,
        category=category, keywords=keywords, confidence=confidence,
        source="revision", db_path=db_path
    )

    # Set epistemic status on the new memory
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE structured_memory SET epistemic_status = ? WHERE id = ?",
            (epistemic_status, new_id)
        )

    # Step 4: Create 'contradicts' edges for audit trail
    for cid in contracted_ids:
        add_edge(new_id, cid, "contradicts", weight=2.0, db_path=db_path)

    # Log the expansion
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO belief_revision_log "
            "(operation, memory_id, new_content, reason, contradicting_ids, created_at) "
            "VALUES ('expand', ?, ?, ?, ?, ?)",
            (new_id, new_content[:500], reason or "New belief added",
             json.dumps(contracted_ids), now)
        )

    return {
        "new_memory_id": new_id,
        "contracted_ids": contracted_ids,
        "contradictions_found": len(contradictions),
        "epistemic_status": epistemic_status,
    }


def set_epistemic_status(memory_id: int, status: str,
                          verification_method: str = None,
                          db_path: str = None):
    """Set the epistemic status of a memory (known/believed/suspected/disproven/superseded)."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        updates = {"epistemic_status": status}
        if verification_method:
            updates["verification_method"] = verification_method
        if status == "known":
            updates["last_validated"] = now
            updates["confidence"] = max(0.9, 0.9)  # Floor for known facts
        elif status == "disproven":
            updates["confidence"] = 0.1
        elif status == "suspected":
            pass  # Keep existing confidence
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [memory_id]
        conn.execute(
            f"UPDATE structured_memory SET {set_clause} WHERE id = ?", values
        )


# ── Defeater operations ─────────────────────────────────────────────

def add_defeater(target_id: int, target_type: str, defeater_type: str,
                 description: str, source_evidence: str = None,
                 db_path: str = None) -> int:
    """Add a defeater for a memory or hypothesis.
    defeater_type: 'rebutting' (attacks conclusion) or 'undercutting' (attacks inference)."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO defeaters "
            "(target_id, target_type, defeater_type, description, source_evidence, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (target_id, target_type, defeater_type, description, source_evidence, now)
        )
        return cursor.lastrowid


def get_defeaters(target_id: int, target_type: str = "memory",
                  active_only: bool = True, db_path: str = None) -> list[dict]:
    """Get all defeaters for a memory or hypothesis."""
    with get_db(db_path) as conn:
        conditions = ["target_id = ?", "target_type = ?"]
        params = [target_id, target_type]
        if active_only:
            conditions.append("is_active = 1")
        where = " AND ".join(conditions)
        rows = conn.execute(
            f"SELECT * FROM defeaters WHERE {where} ORDER BY created_at DESC",
            params
        ).fetchall()
        return [dict(r) for r in rows]


def deactivate_defeater(defeater_id: int, db_path: str = None):
    """Deactivate a defeater (evidence no longer relevant)."""
    with get_db(db_path) as conn:
        conn.execute("UPDATE defeaters SET is_active = 0 WHERE id = ?",
                     (defeater_id,))


def get_revision_history(memory_id: int = None, limit: int = 20,
                          db_path: str = None) -> list[dict]:
    """Get belief revision history, optionally filtered by memory."""
    with get_db(db_path) as conn:
        if memory_id:
            rows = conn.execute(
                "SELECT * FROM belief_revision_log WHERE memory_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (memory_id, limit)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM belief_revision_log ORDER BY created_at DESC LIMIT ?",
                (limit,)
            ).fetchall()
        return [dict(r) for r in rows]


# ── Spaced repetition operations (SM-2 scheduling) ──────────────────

def get_memories_due_for_review(max_results: int = 10,
                                 db_path: str = None) -> list[dict]:
    """Get memories due for spaced repetition review (next_review <= now).
    Returns memories sorted by overdue urgency."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM structured_memory "
            "WHERE next_review IS NOT NULL AND next_review <= ? "
            "AND epistemic_status NOT IN ('disproven', 'superseded') "
            "ORDER BY next_review ASC LIMIT ?",
            (now, max_results)
        ).fetchall()
        results = []
        for row in rows:
            m = dict(row)
            m["overdue_days"] = round((now - (m["next_review"] or now)) / 86400000, 1)
            results.append(m)
        return results


def schedule_review(memory_id: int, quality: int = 4,
                    db_path: str = None) -> dict:
    """Update SM-2 parameters after reviewing a memory.
    quality: 0-5 (0=complete blackout, 5=perfect recall).
    Returns updated scheduling parameters."""
    import math
    now = int(time.time() * 1000)
    day_ms = 86400000
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM structured_memory WHERE id = ?",
            (memory_id,)
        ).fetchone()
        if not row:
            return {"error": "memory not found"}

        m = dict(row)
        ease = m.get("ease_factor") or 2.5
        interval = m.get("review_interval") or 1.0
        strength = m.get("strength") or 1.0
        use_count = m.get("use_count") or 0

        # SM-2 ease factor adjustment
        # EF' = EF + (0.1 - (5-q) * (0.08 + (5-q) * 0.02))
        ease = max(1.3, ease + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)))

        if quality >= 3:
            # Successful recall: extend interval
            if use_count <= 1:
                interval = 1.0
            elif use_count == 2:
                interval = 6.0
            else:
                interval = interval * ease
            # Strengthen memory
            strength = min(365.0, strength * (1.0 + 0.1 * ease))
        else:
            # Failed recall: reset interval, weaken
            interval = 1.0
            strength = max(0.5, strength * 0.8)

        next_review = now + int(interval * day_ms)

        conn.execute(
            "UPDATE structured_memory SET ease_factor = ?, review_interval = ?, "
            "strength = ?, next_review = ?, last_accessed = ?, use_count = use_count + 1 "
            "WHERE id = ?",
            (round(ease, 3), round(interval, 2), round(strength, 3),
             next_review, now, memory_id)
        )

        return {
            "memory_id": memory_id,
            "quality": quality,
            "new_ease_factor": round(ease, 3),
            "new_interval_days": round(interval, 2),
            "new_strength": round(strength, 3),
            "next_review_in_days": round(interval, 1),
        }


# ── Metacognitive routing operations ─────────────────────────────────

def log_metacognitive_decision(task_description: str, route: str,
                                reason: str = None, procedure_name: str = None,
                                confidence_db: float = None,
                                complexity_score: float = None,
                                db_path: str = None) -> int:
    """Log a metacognitive routing decision (fast/slow)."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO metacognitive_log "
            "(task_description, route, reason, procedure_name, "
            "confidence_db, complexity_score, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (task_description, route, reason, procedure_name,
             confidence_db, complexity_score, now)
        )
        return cursor.lastrowid


def resolve_metacognitive_decision(decision_id: int, outcome: str,
                                    db_path: str = None):
    """Record the outcome of a metacognitive decision (success/failure/partial)."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE metacognitive_log SET outcome = ?, resolved_at = ? WHERE id = ?",
            (outcome, now, decision_id)
        )


def get_metacognitive_stats(db_path: str = None) -> dict:
    """Get accuracy stats for metacognitive routing decisions."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT route, outcome, COUNT(*) as count FROM metacognitive_log "
            "WHERE outcome IS NOT NULL GROUP BY route, outcome"
        ).fetchall()
        stats = {"fast": {"total": 0, "success": 0},
                 "slow": {"total": 0, "success": 0}}
        for r in rows:
            route = r["route"]
            if route in stats:
                stats[route]["total"] += r["count"]
                if r["outcome"] == "success":
                    stats[route]["success"] += r["count"]
        for route in stats:
            total = stats[route]["total"]
            stats[route]["accuracy"] = round(
                stats[route]["success"] / total, 3) if total > 0 else None
        return stats


# ── Experience replay operations ─────────────────────────────────────

def find_recent_episodes(days: int = 7, min_count: int = 3,
                          db_path: str = None) -> list[dict]:
    """Find recent episodic memories for experience replay."""
    now = int(time.time() * 1000)
    cutoff = now - days * 86400000
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM structured_memory "
            "WHERE memory_type = 'episodic' AND created_at > ? "
            "ORDER BY created_at DESC",
            (cutoff,)
        ).fetchall()
        return [dict(r) for r in rows]


def find_keyword_patterns(memories: list[dict], min_frequency: int = 2) -> list[dict]:
    """Find frequently co-occurring keywords across a set of memories.
    Returns keyword pairs with their co-occurrence count."""
    from collections import Counter
    word_pairs = Counter()
    word_counts = Counter()

    for m in memories:
        words = set()
        for field in ("title", "content", "keywords"):
            text = m.get(field, "") or ""
            words.update(w.lower() for w in text.split() if len(w) >= 3)
        word_list = sorted(words)
        for w in word_list:
            word_counts[w] += 1
        for i, w1 in enumerate(word_list):
            for w2 in word_list[i+1:]:
                word_pairs[(w1, w2)] += 1

    # Filter by frequency
    patterns = []
    for (w1, w2), count in word_pairs.most_common(20):
        if count >= min_frequency:
            patterns.append({
                "words": [w1, w2],
                "co_occurrences": count,
                "individual_counts": [word_counts[w1], word_counts[w2]],
            })
    return patterns


def discover_implicit_associations(db_path: str = None) -> list[dict]:
    """Find pairs of memories that share keywords but aren't linked.
    These are candidates for new associative edges."""
    with get_db(db_path) as conn:
        # Get memories with keywords
        rows = conn.execute(
            "SELECT id, title, keywords, memory_type FROM structured_memory "
            "WHERE keywords IS NOT NULL AND keywords != '' "
            "AND epistemic_status NOT IN ('disproven', 'superseded') "
            "ORDER BY last_accessed DESC LIMIT 100"
        ).fetchall()

        # Find keyword overlap between unlinked pairs
        memories = [dict(r) for r in rows]
        candidates = []
        seen_pairs = set()

        for i, m1 in enumerate(memories):
            kw1 = set(w.lower() for w in (m1.get("keywords") or "").split(",") if w.strip())
            for m2 in memories[i+1:]:
                pair = (min(m1["id"], m2["id"]), max(m1["id"], m2["id"]))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)

                kw2 = set(w.lower() for w in (m2.get("keywords") or "").split(",") if w.strip())
                shared = kw1 & kw2
                if len(shared) >= 2:
                    # Check if already linked
                    existing = conn.execute(
                        "SELECT COUNT(*) as c FROM memory_edges "
                        "WHERE (source_id = ? AND target_id = ?) "
                        "OR (source_id = ? AND target_id = ?)",
                        (m1["id"], m2["id"], m2["id"], m1["id"])
                    ).fetchone()["c"]
                    if existing == 0:
                        candidates.append({
                            "memory_1": {"id": m1["id"], "title": m1["title"]},
                            "memory_2": {"id": m2["id"], "title": m2["title"]},
                            "shared_keywords": list(shared),
                            "overlap_score": len(shared) / max(len(kw1 | kw2), 1),
                        })

        candidates.sort(key=lambda c: c["overlap_score"], reverse=True)
        return candidates[:15]


# ── Dung's Argumentation Framework (grounded extension) ──────────────

def compute_grounded_extension(db_path: str = None) -> dict:
    """Compute the grounded extension of the memory attack graph.
    Uses Dung's (1995) iterative labelling algorithm:
    - IN: memory defends itself against all attacks (acceptable)
    - OUT: memory is defeated by an IN-labelled attacker
    - UNDEC: cannot be determined (mutual attacks, cycles)

    Attack sources: memory_edges with relationship='contradicts' + active defeaters.
    Returns {in: [...], out: [...], undec: [...]} with memory IDs and titles."""
    with get_db(db_path) as conn:
        # Get all non-disproven memories
        memories = conn.execute(
            "SELECT id, title, memory_type, confidence, epistemic_status "
            "FROM structured_memory "
            "WHERE epistemic_status NOT IN ('disproven', 'superseded')"
        ).fetchall()
        mem_ids = {m["id"] for m in memories}
        mem_map = {m["id"]: dict(m) for m in memories}

        if not mem_ids:
            return {"in": [], "out": [], "undec": []}

        # Build attack graph from contradicts edges
        attacks = {}  # target_id -> set of attacker_ids
        for mid in mem_ids:
            attacks[mid] = set()

        edges = conn.execute(
            "SELECT source_id, target_id FROM memory_edges "
            "WHERE relationship = 'contradicts'"
        ).fetchall()
        for e in edges:
            s, t = e["source_id"], e["target_id"]
            if t in mem_ids and s in mem_ids:
                attacks[t].add(s)

        # Also add attacks from active rebutting defeaters
        defeater_rows = conn.execute(
            "SELECT target_id, description FROM defeaters "
            "WHERE target_type = 'memory' AND defeater_type = 'rebutting' "
            "AND is_active = 1"
        ).fetchall()
        # Rebutting defeaters are virtual attackers — we track them by target
        defeated_by_defeater = {d["target_id"] for d in defeater_rows if d["target_id"] in mem_ids}

        # Iterative labelling (grounded semantics)
        labels = {}  # id -> 'IN' | 'OUT' | 'UNDEC'

        # Phase 1: Mark memories with no attackers as IN
        changed = True
        while changed:
            changed = False
            for mid in mem_ids:
                if mid in labels:
                    continue
                attackers = attacks.get(mid, set())
                live_attackers = {a for a in attackers if a not in labels or labels[a] != 'OUT'}

                # Also check if defeated by a rebutting defeater
                has_defeater = mid in defeated_by_defeater

                if not live_attackers and not has_defeater:
                    # No live attackers — mark as IN
                    labels[mid] = 'IN'
                    changed = True
                elif has_defeater or any(labels.get(a) == 'IN' for a in attackers):
                    # Attacked by an IN-labelled memory or active defeater — mark as OUT
                    labels[mid] = 'OUT'
                    changed = True

        # Phase 2: Everything unlabelled is UNDEC
        for mid in mem_ids:
            if mid not in labels:
                labels[mid] = 'UNDEC'

        # Build result
        result = {"in": [], "out": [], "undec": []}
        for mid, label in labels.items():
            info = mem_map.get(mid, {})
            entry = {
                "id": mid,
                "title": info.get("title", ""),
                "memory_type": info.get("memory_type", ""),
                "confidence": info.get("confidence", 0),
                "epistemic_status": info.get("epistemic_status", ""),
                "attackers": list(attacks.get(mid, set())),
                "has_defeater": mid in defeated_by_defeater,
            }
            result[label.lower()].append(entry)

        return result


# ── Tool Usage Tracking (AutoTool transition graph) ──────────────────

def _ensure_tool_usage_table(db_path: str = None):
    """Create tool_usage_log table if it doesn't exist."""
    with get_db(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tool_usage_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tool_name TEXT NOT NULL,
                context_type TEXT DEFAULT 'general',
                success INTEGER DEFAULT 1,
                prev_tool TEXT,
                timestamp INTEGER NOT NULL
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_usage_tool "
            "ON tool_usage_log(tool_name)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_usage_prev "
            "ON tool_usage_log(prev_tool)")


def log_tool_usage(tool_name: str, context_type: str = "general",
                   success: bool = True, prev_tool: str = None,
                   db_path: str = None):
    """Record a tool invocation for transition graph learning."""
    _ensure_tool_usage_table(db_path)
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO tool_usage_log (tool_name, context_type, success, prev_tool, timestamp) "
            "VALUES (?, ?, ?, ?, ?)",
            (tool_name, context_type, 1 if success else 0, prev_tool, now)
        )


def get_tool_transitions(last_tool: str = None, context_type: str = None,
                          min_count: int = 2, db_path: str = None) -> list[dict]:
    """Get tool transition probabilities from usage history.
    If last_tool given, returns tools that typically follow it.
    Returns sorted by transition probability."""
    _ensure_tool_usage_table(db_path)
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
            f"SELECT tool_name, COUNT(*) as count, "
            f"AVG(success) as success_rate "
            f"FROM tool_usage_log {where} "
            f"GROUP BY tool_name HAVING count >= ? "
            f"ORDER BY count DESC",
            params + [min_count]
        ).fetchall()

        total = sum(r["count"] for r in rows)
        results = []
        for r in rows:
            results.append({
                "tool": r["tool_name"],
                "count": r["count"],
                "probability": round(r["count"] / total, 3) if total > 0 else 0,
                "success_rate": round(r["success_rate"], 3),
            })
        return results


def get_tool_usage_stats(db_path: str = None) -> dict:
    """Get overall tool usage statistics and top transitions."""
    _ensure_tool_usage_table(db_path)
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
            "top_tools": [dict(r) for r in top_tools],
            "top_transitions": [dict(r) for r in top_transitions],
        }


# ── Self-Healing Tool Routing ─────────────────────────────────────────

def get_alternative_tools(failed_tool: str, context_type: str = None,
                           db_path: str = None) -> list[dict]:
    """When a tool fails, suggest alternative tools based on the transition graph.
    Implements self-healing routing: reweight failed tool path to infinity,
    find next best tool. Based on arXiv 2603.01548 pattern.

    Returns tools sorted by expected success (probability * success_rate)."""
    _ensure_tool_usage_table(db_path)
    with get_db(db_path) as conn:
        # Find what tools are typically used in the same context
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
            params
        ).fetchall()

        # Also check what tools follow the same predecessor as the failed tool
        pred_rows = conn.execute(
            "SELECT DISTINCT prev_tool FROM tool_usage_log WHERE tool_name = ? AND prev_tool IS NOT NULL",
            (failed_tool,)
        ).fetchall()
        predecessors = [r["prev_tool"] for r in pred_rows]

        alt_from_pred = []
        for pred in predecessors[:3]:
            alt_rows = conn.execute(
                "SELECT tool_name, COUNT(*) as count, AVG(success) as success_rate "
                "FROM tool_usage_log WHERE prev_tool = ? AND tool_name != ? "
                "GROUP BY tool_name HAVING count >= 1 "
                "ORDER BY (COUNT(*) * AVG(success)) DESC LIMIT 3",
                (pred, failed_tool)
            ).fetchall()
            alt_from_pred.extend([dict(r) for r in alt_rows])

        results = []
        seen = set()
        for r in list(rows) + alt_from_pred:
            name = r["tool_name"] if isinstance(r, dict) else r[0]
            if name in seen:
                continue
            seen.add(name)
            count = r["count"] if isinstance(r, dict) else r[1]
            sr = r["success_rate"] if isinstance(r, dict) else r[2]
            results.append({
                "tool": name,
                "count": count,
                "success_rate": round(float(sr), 3),
                "expected_value": round(float(count) * float(sr), 2),
            })

        results.sort(key=lambda x: x["expected_value"], reverse=True)
        return results[:5]


# ── TF-IDF Memory Scoring ────────────────────────────────────────────

def tfidf_score_memories(query: str, memories: list[dict]) -> list[dict]:
    """Score memories using TF-IDF-like weighting instead of simple keyword match.
    Term frequency = count of query terms in memory text.
    Inverse document frequency = log(N / docs_containing_term).
    Returns memories with _tfidf_score added, sorted by score."""
    if not memories or not query:
        return memories

    words = [w.lower() for w in query.strip().split() if len(w) >= 2]
    if not words:
        return memories

    N = len(memories)

    # Compute document frequency for each term
    doc_freq = {}
    for word in words:
        doc_freq[word] = sum(
            1 for m in memories
            if word in f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
        )

    # Score each memory
    for m in memories:
        text = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
        score = 0.0
        for word in words:
            tf = text.count(word)
            df = doc_freq.get(word, 0)
            if tf > 0 and df > 0:
                # TF-IDF: log(1+tf) * log(N/df)
                import math
                idf = math.log(N / df) if df < N else 0.1
                score += math.log(1 + tf) * idf
        m["_tfidf_score"] = round(score, 4)

    memories.sort(key=lambda m: m.get("_tfidf_score", 0), reverse=True)
    return memories


# Initialize on import
init_db()
