"""
Wizard Shared SQLite Database
==============================
Shared state between C++ bridge service and Python MCP server.
Tables: instances, magichat_messages, progress_snapshots, instance_tasks
"""

import json
import math
import sqlite3
import os
import time
import uuid
from contextlib import contextmanager
from typing import Optional

DEFAULT_DB_PATH = os.environ.get("WIZARD_DB", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "wizard_state.db"
))

# ── Cross-instance memory: per-instance DB directory ──
INSTANCE_DB_DIR = os.environ.get("WIZARD_INSTANCE_DB_DIR", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "instance_dbs"
))

# Extension availability flags (set once at first connection)
_sqlite_vec_available: Optional[bool] = None
_fts5_available: Optional[bool] = None

# ── T3.4: A-MEM retroactive linking (arXiv 2502.12110) ──
# Every save_memory call, after INSERT, scans prior memories in the same
# project_scope for the top-K most cosine-similar and adds bidirectional
# 'similar_to' edges weighted by similarity. Creates the neighborhood graph
# that T3.2 neighbor-support reranking will later traverse.
RETROACTIVE_LINKING_ENABLED = os.environ.get("WIZARD_RETROACTIVE_LINKING", "1") != "0"
RETROACTIVE_LINK_THRESHOLD = float(os.environ.get(
    "WIZARD_RETROACTIVE_LINK_THRESHOLD", "0.70"))
RETROACTIVE_LINK_TOP_K = int(os.environ.get("WIZARD_RETROACTIVE_LINK_TOP_K", "5"))

# ── T3.2: Neighbor-support reranking (Cognos P3) ──
# After primary scoring in recall_memories, give each top-N candidate a small
# bonus proportional to the scores of its graph neighbors that are also in
# the top-N. Lets well-connected candidates edge past isolated ones.
NEIGHBOR_RERANK_ENABLED = os.environ.get("WIZARD_NEIGHBOR_RERANK", "1") != "0"
NEIGHBOR_RERANK_ALPHA = float(os.environ.get("WIZARD_NEIGHBOR_RERANK_ALPHA", "0.10"))
NEIGHBOR_RERANK_TOP_N = int(os.environ.get("WIZARD_NEIGHBOR_RERANK_TOP_N", "30"))

# ── P4: Low-signal query term filter (Cognos knowledge_base.cpp:523-530) ──
# These English tokens dilute IDF-weighted scoring without contributing meaning.
# Stripped from `query_words` before scoring, with fallback to original tokens
# if filtering would empty the list (e.g. user typed only stopwords).
_LOW_SIGNAL_TERMS = frozenset({
    "about", "briefly", "compare", "describe", "difference", "explain",
    "general", "grounded", "lesson", "tell", "using", "works",
})

# ── P8: Word-boundary negation detection (fixes contradiction false-positives) ──
# Issue verified 2026-04-17: original `any(neg in content for neg in negations)`
# substring check matched "no" inside "Cognos", "monitor", "annotation" etc.,
# producing false-positive contradictions on lexically-similar but non-conflicting
# memories. Three reproductions today (memories 122, 123 and earlier worker-1
# scenario in research/Memory_RealTask_Verification_2026_04_17.md).
# Fix: word-boundary regex tokenization + strip common positive-report phrases
# ("no regressions", "no issues") that contain negation words but report success.
_NEGATION_WORDS = frozenset({
    "not", "no", "never", "without", "removed", "deleted",
    "wrong", "incorrect", "false", "broken", "failed",
    "unnecessary", "deprecated", "obsolete", "replaced",
    # Common contractions (apostrophe stripped by tokenizer)
    "isnt", "arent", "wasnt", "werent", "dont", "doesnt",
    "didnt", "wont", "wouldnt", "cant", "cannot",
})
# Phrases where a negation word appears but reports a positive outcome.
# These are stripped from text before negation detection. Order matters:
# longer phrases first so "no regressions" is removed before "no" is sought.
_POSITIVE_REPORT_PATTERNS = (
    "no regressions", "no regression", "no issues", "no issue",
    "no errors", "no error", "no bugs", "no bug", "no warnings",
    "no warning", "no problems", "no problem", "no failures",
    "no failure", "no leaks", "no leak", "no breaking changes",
    "no breaking", "no false positives", "no side effects",
    "no duplicates", "no skipped", "without issues",
    "without errors", "without problems", "not a bug",
    "not a regression", "not a problem",
)
# Lazy-initialized at first call (re is imported at line ~905 of this module).
_NEGATION_TOKEN_RE = None


def _has_negation(text: str) -> bool:
    """Word-boundary negation detection with positive-report phrase exclusion.

    Replaces the buggy `any(neg in text for neg in NEGATIONS)` substring check
    that matched "no" inside "Cognos", "monitor", etc. See P8 comment above.
    """
    global _NEGATION_TOKEN_RE
    if not text:
        return False
    text_lower = text.lower()
    # Strip positive-report phrases (longest-first to avoid partial overlap)
    for phrase in _POSITIVE_REPORT_PATTERNS:
        if phrase in text_lower:
            text_lower = text_lower.replace(phrase, " ")
    # Lazy-init the tokenizer regex (avoids forward reference to `re` at module load)
    if _NEGATION_TOKEN_RE is None:
        import re as _re_neg
        _NEGATION_TOKEN_RE = _re_neg.compile(r"[a-z0-9']+")
    # Tokenize on alphanumeric+apostrophe runs, strip apostrophes for contraction match
    for token in _NEGATION_TOKEN_RE.findall(text_lower):
        if token.replace("'", "") in _NEGATION_WORDS:
            return True
    return False

# ── Embedding import helper ──
# embedding_utils.py lives alongside this file. Bare `from embedding_utils`
# only works if src/mcp is on sys.path (set by MCP server main()). This
# helper resolves relative to __file__ so imports work from any context.
_embedding_mod = None
_embedding_import_attempted = False

def _get_embedding_mod():
    """Return the embedding_utils module, or None if unavailable."""
    global _embedding_mod, _embedding_import_attempted
    if _embedding_import_attempted:
        return _embedding_mod
    _embedding_import_attempted = True
    try:
        import embedding_utils
        _embedding_mod = embedding_utils
    except ImportError:
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "embedding_utils",
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "embedding_utils.py")
            )
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _embedding_mod = mod
        except Exception:
            pass
    return _embedding_mod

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

-- ── Relational schemas: reusable abstractions above individual memories ──
CREATE TABLE IF NOT EXISTS schema_memories (
    memory_id INTEGER PRIMARY KEY,
    schema_type TEXT NOT NULL,
    role_labels TEXT DEFAULT '[]',
    relation_pattern TEXT,
    canonical_statement TEXT NOT NULL,
    positive_examples TEXT DEFAULT '[]',
    negative_examples TEXT DEFAULT '[]',
    transfer_success_count INTEGER DEFAULT 0,
    transfer_failure_count INTEGER DEFAULT 0,
    transfer_success_rate REAL DEFAULT 0.5,
    domain_scope TEXT,
    provenance TEXT DEFAULT '[]',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (memory_id) REFERENCES structured_memory(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_schema_type ON schema_memories(schema_type);
CREATE INDEX IF NOT EXISTS idx_schema_domain ON schema_memories(domain_scope);
CREATE INDEX IF NOT EXISTS idx_schema_success_rate ON schema_memories(transfer_success_rate DESC);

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
-- P1 (2026-04-17, Cognos port from probability.cpp:56-118):
-- alpha/beta added so the posterior is a proper Beta distribution.
-- Posterior variance = (a*b) / ((a+b)^2 * (a+b+1)) strictly decreases
-- as supporting evidence accumulates, distinguishing 10 observations
-- of the same belief from 2 observations (which the additive-decibel
-- model alone cannot capture).
CREATE TABLE IF NOT EXISTS bayesian_hypotheses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    task_context TEXT NOT NULL,
    hypothesis TEXT NOT NULL,
    prior_db REAL DEFAULT 0.0,
    current_db REAL DEFAULT 0.0,
    evidence_log TEXT DEFAULT '[]',
    alpha REAL DEFAULT 5.0,
    beta REAL DEFAULT 5.0,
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
    launch_command TEXT DEFAULT 'claude',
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

-- ── Cross-instance memory broadcasts (pub/sub notifications) ────────
CREATE TABLE IF NOT EXISTS memory_broadcasts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id INTEGER NOT NULL,
    source_instance_id TEXT NOT NULL,
    target_instance_id TEXT,
    broadcast_type TEXT NOT NULL DEFAULT 'shared',
    message TEXT,
    status TEXT DEFAULT 'pending',
    created_at INTEGER NOT NULL,
    delivered_at INTEGER,
    FOREIGN KEY (memory_id) REFERENCES structured_memory(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_broadcast_target ON memory_broadcasts(target_instance_id, status);
CREATE INDEX IF NOT EXISTS idx_broadcast_source ON memory_broadcasts(source_instance_id);
CREATE INDEX IF NOT EXISTS idx_broadcast_status ON memory_broadcasts(status);

-- ── Agent Teams: coordinated multi-instance work ────────────────────
CREATE TABLE IF NOT EXISTS agent_teams (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    task TEXT NOT NULL,
    status TEXT DEFAULT 'forming',
    overseer_instance_id TEXT,
    parent_team_id TEXT,
    depth INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL,
    started_at INTEGER,
    completed_at INTEGER,
    result_summary TEXT,
    FOREIGN KEY (parent_team_id) REFERENCES agent_teams(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_team_status ON agent_teams(status);

CREATE TABLE IF NOT EXISTS team_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'worker',
    subtask TEXT,
    status TEXT DEFAULT 'assigned',
    progress TEXT,
    waiting_on_type TEXT,
    waiting_on_target TEXT,
    dependency_note TEXT,
    last_checked INTEGER,
    FOREIGN KEY (team_id) REFERENCES agent_teams(id) ON DELETE CASCADE,
    UNIQUE(team_id, instance_id)
);

CREATE INDEX IF NOT EXISTS idx_member_team ON team_members(team_id);
CREATE INDEX IF NOT EXISTS idx_member_instance ON team_members(instance_id);

CREATE TABLE IF NOT EXISTS team_beliefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    belief_summary TEXT NOT NULL,
    current_focus TEXT,
    believed_state TEXT,
    blocker TEXT,
    next_step TEXT,
    confidence REAL DEFAULT 0.5,
    source TEXT DEFAULT 'wizard-sync',
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (team_id) REFERENCES agent_teams(id) ON DELETE CASCADE,
    UNIQUE(team_id, instance_id)
);

CREATE INDEX IF NOT EXISTS idx_team_beliefs_team ON team_beliefs(team_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_team_beliefs_instance ON team_beliefs(instance_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS team_dependencies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id TEXT NOT NULL,
    source_instance_id TEXT NOT NULL,
    target_instance_id TEXT,
    dependency_kind TEXT NOT NULL DEFAULT 'worker',
    dependency_label TEXT NOT NULL,
    blocking INTEGER DEFAULT 1,
    status TEXT DEFAULT 'active',
    source TEXT DEFAULT 'wizard-sync',
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (team_id) REFERENCES agent_teams(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_team_dependencies_team ON team_dependencies(team_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_team_dependencies_source ON team_dependencies(source_instance_id, status);
CREATE INDEX IF NOT EXISTS idx_team_dependencies_target ON team_dependencies(target_instance_id, status);

CREATE TABLE IF NOT EXISTS team_context (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    priority TEXT DEFAULT 'normal',
    source_instance_id TEXT,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (team_id) REFERENCES agent_teams(id) ON DELETE CASCADE,
    UNIQUE(team_id, key)
);

CREATE INDEX IF NOT EXISTS idx_context_team ON team_context(team_id);
CREATE INDEX IF NOT EXISTS idx_context_priority ON team_context(priority);

CREATE TABLE IF NOT EXISTS team_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id TEXT NOT NULL,
    instance_id TEXT,
    event_type TEXT NOT NULL,
    severity TEXT DEFAULT 'info',
    source TEXT DEFAULT 'wizard-recovery',
    summary TEXT NOT NULL,
    details_json TEXT,
    confidence REAL DEFAULT 0.5,
    auto_applied INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (team_id) REFERENCES agent_teams(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_team_events_team ON team_events(team_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_team_events_instance ON team_events(instance_id, created_at DESC);
"""


def _resolve_path(db_path: Optional[str]) -> str:
    """Resolve db_path at call time, not definition time."""
    return db_path if db_path is not None else DEFAULT_DB_PATH


@contextmanager
def get_db(db_path: str = None):
    """Context manager for database connections with WAL mode.
    Loads sqlite-vec extension for native vector KNN search if available."""
    global _sqlite_vec_available
    conn = sqlite3.connect(_resolve_path(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")

    # Load sqlite-vec for native vector search (probe once, cache result)
    if _sqlite_vec_available is None:
        try:
            import sqlite_vec
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            _sqlite_vec_available = True
        except (ImportError, OSError, sqlite3.OperationalError):
            _sqlite_vec_available = False
    elif _sqlite_vec_available:
        try:
            import sqlite_vec
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
        except Exception:
            pass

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
            ("last_decayed_at", "INTEGER", "NULL"),
            # v9: cross-instance memory sharing
            ("instance_id", "TEXT", "NULL"),
            ("visibility", "TEXT", "'global'"),
        ]:
            try:
                conn.execute(
                    f"ALTER TABLE structured_memory ADD COLUMN {col} {typ} DEFAULT {default}"
                )
            except sqlite3.OperationalError:
                pass  # Column already exists

        # Index for cross-instance queries
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_instance "
                "ON structured_memory(instance_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_visibility "
                "ON structured_memory(visibility)"
            )
        except sqlite3.OperationalError:
            pass

        # Migrations for agent_teams hierarchical support
        for col, typ, default in [
            ("parent_team_id", "TEXT", "NULL"),
            ("depth", "INTEGER", "0"),
        ]:
            try:
                conn.execute(
                    f"ALTER TABLE agent_teams ADD COLUMN {col} {typ} DEFAULT {default}"
                )
            except sqlite3.OperationalError:
                pass
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_team_parent "
                "ON agent_teams(parent_team_id)"
            )
        except sqlite3.OperationalError:
            pass

        for col, typ, default in [
            ("launch_command", "TEXT", "'claude'"),
        ]:
            try:
                conn.execute(
                    f"ALTER TABLE instances ADD COLUMN {col} {typ} DEFAULT {default}"
                )
            except sqlite3.OperationalError:
                pass

        for col, typ, default in [
            ("waiting_on_type", "TEXT", "NULL"),
            ("waiting_on_target", "TEXT", "NULL"),
            ("dependency_note", "TEXT", "NULL"),
        ]:
            try:
                conn.execute(
                    f"ALTER TABLE team_members ADD COLUMN {col} {typ} DEFAULT {default}"
                )
            except sqlite3.OperationalError:
                pass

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

        # P1 (2026-04-17): Beta-binomial posterior tracking on bayesian_hypotheses.
        # Cognos port from src/core/probability.cpp:75-76, 92-110.
        # Existing rows get alpha=beta=5.0 (prior Beta(5,5) ≈ uniform-ish),
        # which is consistent with prior_db=0.0 (50/50). Subsequent
        # update_hypothesis_evidence calls evolve them into the proper posterior.
        for col, typ, default in [
            ("alpha", "REAL", "5.0"),
            ("beta", "REAL", "5.0"),
        ]:
            try:
                conn.execute(
                    f"ALTER TABLE bayesian_hypotheses ADD COLUMN {col} {typ} DEFAULT {default}"
                )
            except sqlite3.OperationalError:
                pass

        # ── sqlite-vec: native vector KNN search ──
        # Creates vec0 virtual table for 384-dim cosine similarity search.
        # Replaces Python-side brute-force cosine loop with C-native KNN.
        global _sqlite_vec_available
        if _sqlite_vec_available:
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS vec_memory USING vec0("
                    "  embedding float[384] distance_metric=cosine"
                    ")"
                )
                # Backfill: insert any existing embeddings not yet in vec_memory
                conn.execute(
                    "INSERT OR IGNORE INTO vec_memory(rowid, embedding) "
                    "SELECT id, embedding FROM structured_memory "
                    "WHERE embedding IS NOT NULL"
                )
            except sqlite3.OperationalError:
                pass  # Table may already exist or extension not loaded

        # ── FTS5: full-text search replacing LIKE '%word%' patterns ──
        # Ranked results with bm25() scoring, stemming, phrase matching.
        global _fts5_available
        if _fts5_available is None:
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5("
                    "  title, content, keywords, "
                    "  content='structured_memory', content_rowid='id'"
                    ")"
                )
                _fts5_available = True
                # Backfill: rebuild from structured_memory
                try:
                    conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild')")
                except sqlite3.OperationalError:
                    pass
            except sqlite3.OperationalError:
                _fts5_available = False


# ── Instance operations ──────────────────────────────────────────────

def create_instance(project_path: str, project_name: Optional[str] = None,
                    launch_command: str = "claude",
                    instance_id: Optional[str] = None,
                    db_path: str = None) -> str:
    """Create a new instance record. Returns instance ID."""
    instance_id = (instance_id or "").strip() or str(uuid.uuid4())[:8]
    if not project_name:
        project_name = os.path.basename(project_path.rstrip("/\\"))
    launch_command = (launch_command or "claude").strip() or "claude"
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO instances (id, project_path, project_name, launch_command, state, created_at, last_checked) "
            "VALUES (?, ?, ?, ?, 'starting', ?, ?)",
            (instance_id, project_path, project_name, launch_command, now, now)
        )
    return instance_id


def update_instance(instance_id: str, db_path: str = None, **kwargs):
    """Update instance fields."""
    allowed = {"vscode_hwnd", "state", "current_task", "last_output", "last_checked", "launch_command", "project_name"}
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


def list_recent_snapshots(instance_id: str, limit: int = 5,
                          db_path: str = None) -> list[dict]:
    """Get recent snapshots for an instance, newest first."""
    safe_limit = max(1, int(limit))
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM progress_snapshots WHERE instance_id = ? "
            "ORDER BY timestamp DESC LIMIT ?",
            (instance_id, safe_limit)
        ).fetchall()
        return [dict(r) for r in rows]


# ── Structured memory operations ─────────────────────────────────────

# Per-memory-type decay rates (Cognos port — slower decay for durable knowledge).
# Lower decay_rate = memory is retained longer (SOAR/ACT-R inspired).
# Applied in _freshness_score: R = exp(-(age * dr) / (1 + log1p(uc))).
_TYPE_DECAY_RATES = {
    "semantic":    0.008,  # timeless facts decay slowest
    "procedural":  0.015,  # compiled patterns, how-to knowledge
    "associative": 0.012,  # graph relations between concepts
    "episodic":    0.020,  # specific events, faster decay
}


def _decay_rate_for_type(memory_type: str) -> float:
    """Lookup Cognos-style per-type decay rate. Falls back to 0.1 for unknown types."""
    return _TYPE_DECAY_RATES.get((memory_type or "").lower(), 0.1)


def _json_list(value) -> list:
    """Normalize JSON-backed list fields to a list."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return []
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            return [value]
    return [value]


def _unique_list(values) -> list:
    """Deduplicate while preserving order."""
    seen = set()
    result = []
    for item in _json_list(values):
        key = json.dumps(item, sort_keys=True) if isinstance(item, (dict, list)) else str(item)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _retroactive_link(conn, new_rowid: int, emb: Optional[bytes],
                      project_scope: Optional[str], now_ms: int) -> int:
    """A-MEM retroactive linking (arXiv 2502.12110).

    After a new memory is inserted, find the top-K existing memories with
    highest cosine similarity (in the same project_scope) and create
    bidirectional `similar_to` edges weighted by similarity. Returns the
    number of (src,tgt,rel) edge rows inserted or updated.

    Fails silently on any error — linking is an optimization, never a
    blocker on save.
    """
    if not RETROACTIVE_LINKING_ENABLED or emb is None:
        return 0
    try:
        try:
            from embedding_utils import batch_cosine_similarity
        except ImportError:
            from .embedding_utils import batch_cosine_similarity  # type: ignore

        if project_scope is None:
            rows = conn.execute(
                "SELECT id, embedding FROM structured_memory "
                "WHERE id != ? AND embedding IS NOT NULL "
                "  AND project_scope IS NULL",
                (new_rowid,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, embedding FROM structured_memory "
                "WHERE id != ? AND embedding IS NOT NULL "
                "  AND (project_scope = ? OR project_scope IS NULL)",
                (new_rowid, project_scope)
            ).fetchall()
        if not rows:
            return 0

        ids = [int(r["id"]) for r in rows]
        embs = [r["embedding"] for r in rows]
        sims = batch_cosine_similarity(emb, embs)

        scored = [(ids[i], float(sims[i])) for i in range(len(ids))
                  if float(sims[i]) >= RETROACTIVE_LINK_THRESHOLD]
        scored.sort(key=lambda p: p[1], reverse=True)
        scored = scored[:RETROACTIVE_LINK_TOP_K]

        edges = 0
        for nbr_id, sim in scored:
            for src, tgt in ((new_rowid, nbr_id), (nbr_id, new_rowid)):
                try:
                    conn.execute(
                        "INSERT INTO memory_edges "
                        "(source_id, target_id, relationship, weight, "
                        " created_at, last_activated) "
                        "VALUES (?, ?, 'similar_to', ?, ?, ?)",
                        (src, tgt, sim, now_ms, now_ms)
                    )
                    edges += 1
                except sqlite3.IntegrityError:
                    conn.execute(
                        "UPDATE memory_edges "
                        "SET weight = MAX(weight, ?), last_activated = ? "
                        "WHERE source_id = ? AND target_id = ? "
                        "  AND relationship = 'similar_to'",
                        (sim, now_ms, src, tgt)
                    )
                    edges += 1
        return edges
    except Exception:
        return 0


def _neighbor_rerank(conn, scored: list,
                     alpha: float = None,
                     top_n: int = None) -> None:
    """T3.2 neighbor-support reranking.

    Within the top-N of `scored`, each candidate receives a score boost
    proportional to the scores of its graph neighbors that are *also* in the
    top-N. Mutates `scored` in place (updates `_score`, records the boost in
    `_score_breakdown`) and re-sorts.

    Why bounded to top-N: only "coherent neighborhoods" in the current
    retrieval window should compound. A well-connected but off-topic memory
    shouldn't be pulled up just because its neighbors are off-topic too.
    """
    if not NEIGHBOR_RERANK_ENABLED or not scored:
        return
    if alpha is None:
        alpha = NEIGHBOR_RERANK_ALPHA
    if top_n is None:
        top_n = NEIGHBOR_RERANK_TOP_N

    top = scored[:top_n]
    ids = [int(m["id"]) for m in top if "id" in m]
    if len(ids) < 2:
        return
    score_by_id = {int(m["id"]): float(m.get("_score", 0.0))
                   for m in top if "id" in m}

    placeholders = ",".join("?" * len(ids))
    try:
        rows = conn.execute(
            f"SELECT source_id, target_id, weight FROM memory_edges "
            f"WHERE source_id IN ({placeholders}) "
            f"  AND target_id IN ({placeholders})",
            (*ids, *ids)
        ).fetchall()
    except Exception:
        return
    if not rows:
        return

    support = {mid: 0.0 for mid in score_by_id}
    for r in rows:
        src = int(r["source_id"])
        tgt = int(r["target_id"])
        w = float(r["weight"])
        # Candidate `src` is boosted by the in-set score of its neighbor `tgt`.
        if src in score_by_id and tgt in score_by_id:
            support[src] += w * score_by_id[tgt]

    changed = False
    for m in top:
        mid = int(m.get("id", -1))
        s = support.get(mid, 0.0)
        if s > 0:
            boost = alpha * s
            m["_score"] = round(float(m.get("_score", 0.0)) + boost, 6)
            bd = m.setdefault("_score_breakdown", {})
            bd["neighbor_support"] = round(s, 4)
            bd["neighbor_boost"] = round(boost, 4)
            changed = True
    if changed:
        scored.sort(key=lambda x: x.get("_score", 0.0), reverse=True)


def save_memory(memory_type: str, title: str, content: str,
                category: str = None, keywords: str = None,
                confidence: float = 0.8, project_scope: str = None,
                source: str = "auto", instance_id: str = None,
                visibility: str = "global", db_path: str = None,
                *,
                relations: dict = None) -> int:
    """Save a structured memory. Returns memory ID.

    instance_id: which instance created this memory (provenance tracking).
    visibility: 'global' (all instances), 'project' (same project), 'private' (owner only).
    relations: optional dict mapping edge name -> target memory ID (or list of IDs).
        Edges are inserted into ``memory_edges`` next to the new row. Recognized
        relation names follow ``research/metaphor_relational_memory_study_2026_04_18.md``
        (Gentner-style structure mapping):
          - ``analog_of`` (symmetric): structurally similar case in another domain.
          - ``metaphor_for`` (asymmetric: source -> target): source domain provides
            vocabulary/structure for the target; reverse edge not implied.
          - ``contrast_with`` (symmetric): negative analogy / counterexample — what
            the new memory is NOT like, useful for gating over-transfer.
        Pre-existing free-form relations remain accepted (``similar_to``, ``depends_on``,
        ``causes``, ``fixed_by``, ``related_to``, ...). Any string is a valid edge
        label — new relation types need no schema change. Self-loops and duplicate
        ``(source, target, relationship)`` triples are silently ignored.
    """
    now = int(time.time() * 1000)
    decay_rate = _decay_rate_for_type(memory_type)

    # Compute embedding OUTSIDE the transaction to avoid holding the DB lock
    # during model loading (which can take seconds on first call).
    emb = None
    mod = _get_embedding_mod()
    if mod is not None:
        try:
            emb = mod.embed_text(f"{title}. {content}")
        except Exception:
            pass  # Graceful degradation if embeddings unavailable

    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO structured_memory "
            "(memory_type, category, title, content, keywords, confidence, "
            "created_at, last_accessed, project_scope, source, embedding, "
            "instance_id, visibility, decay_rate) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (memory_type, category, title, content, keywords, confidence,
             now, now, project_scope, source, emb, instance_id, visibility, decay_rate)
        )
        rowid = cursor.lastrowid

        # T3.4 A-MEM retroactive linking: link to semantically-similar neighbors.
        _retroactive_link(conn, rowid, emb, project_scope, now)

        # Relational-memory edges (Gentner structure-mapping; metaphor study 2026-04-18).
        # ``relations`` maps edge-label -> target memory id (or list of ids).
        # Symmetric labels insert a reverse edge; asymmetric labels do not.
        if relations:
            _SYMMETRIC_RELATIONS = {
                "analog_of", "similar_to", "contrast_with",
                "related_to", "co_activated",
            }
            for rel_name, targets in relations.items():
                if targets is None or not rel_name:
                    continue
                if isinstance(targets, int):
                    targets = [targets]
                elif not isinstance(targets, (list, tuple, set)):
                    continue  # Ignore unsupported shapes; stay forward-compatible
                rel_label = str(rel_name).strip()
                if not rel_label:
                    continue
                for target_id in targets:
                    try:
                        tgt = int(target_id)
                    except (TypeError, ValueError):
                        continue
                    if tgt == rowid:
                        continue  # No self-loops
                    try:
                        conn.execute(
                            "INSERT OR IGNORE INTO memory_edges "
                            "(source_id, target_id, relationship, weight, "
                            " created_at, last_activated) "
                            "VALUES (?, ?, ?, 1.0, ?, ?)",
                            (rowid, tgt, rel_label, now, now)
                        )
                        if rel_label in _SYMMETRIC_RELATIONS:
                            conn.execute(
                                "INSERT OR IGNORE INTO memory_edges "
                                "(source_id, target_id, relationship, weight, "
                                " created_at, last_activated) "
                                "VALUES (?, ?, ?, 1.0, ?, ?)",
                                (tgt, rowid, rel_label, now, now)
                            )
                    except sqlite3.Error:
                        pass  # FK missing / row gone — tolerated, caller gets id regardless

        # Sync FTS5 index
        if _fts5_available:
            try:
                conn.execute(
                    "INSERT INTO memory_fts(rowid, title, content, keywords) "
                    "VALUES (?, ?, ?, ?)",
                    (rowid, title, content, keywords)
                )
            except sqlite3.OperationalError:
                pass

        # Sync vec_memory index
        if _sqlite_vec_available and emb is not None:
            try:
                conn.execute(
                    "INSERT INTO vec_memory(rowid, embedding) VALUES (?, ?)",
                    (rowid, emb)
                )
            except sqlite3.OperationalError:
                pass

        return rowid


def get_schema_memory(memory_id: int, db_path: str = None) -> Optional[dict]:
    """Fetch a schema memory and its structured-memory payload."""
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT sm.*, sc.schema_type, sc.role_labels, sc.relation_pattern, "
            "sc.canonical_statement, sc.positive_examples, sc.negative_examples, "
            "sc.transfer_success_count, sc.transfer_failure_count, "
            "sc.transfer_success_rate, sc.domain_scope, sc.provenance "
            "FROM structured_memory sm "
            "JOIN schema_memories sc ON sc.memory_id = sm.id "
            "WHERE sm.id = ?",
            (memory_id,)
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result.pop("embedding", None)
        for key in ("role_labels", "positive_examples", "negative_examples", "provenance"):
            result[key] = _json_list(result.get(key))
        return result


def get_memory(memory_id: int, db_path: str = None) -> Optional[dict]:
    """Fetch one structured memory row by ID."""
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM structured_memory WHERE id = ?",
            (memory_id,)
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result.pop("embedding", None)
        return result


def save_schema_memory(schema_type: str, canonical_statement: str,
                       relation_pattern: str = None, roles: list[str] = None,
                       positive_examples: list[int] = None,
                       negative_examples: list[int] = None,
                       domain_scope: str = None, confidence: float = 0.7,
                       provenance: list[str] = None,
                       project_scope: str = None,
                       source: str = "schema_induction",
                       db_path: str = None) -> dict:
    """Create or update a reusable relation schema backed by structured_memory."""
    now = int(time.time() * 1000)
    roles = _unique_list(roles)
    positive_examples = [int(v) for v in _unique_list(positive_examples) if str(v).strip()]
    negative_examples = [int(v) for v in _unique_list(negative_examples) if str(v).strip()]
    provenance = _unique_list(provenance)
    schema_type = (schema_type or "").strip()
    canonical_statement = (canonical_statement or "").strip()
    relation_pattern = (relation_pattern or "").strip() or None
    domain_scope = (domain_scope or "").strip() or None
    if not schema_type or not canonical_statement:
        raise ValueError("schema_type and canonical_statement are required")

    title = f"{schema_type} schema"
    content_parts = [canonical_statement]
    if relation_pattern:
        content_parts.append(f"Pattern: {relation_pattern}")
    if roles:
        content_parts.append(f"Roles: {', '.join(roles)}")
    content = "\n".join(content_parts)
    keywords = ",".join(
        v for v in _unique_list([schema_type, domain_scope, *roles]) if v
    )

    with get_db(db_path) as conn:
        existing = conn.execute(
            "SELECT memory_id, role_labels, positive_examples, negative_examples, provenance "
            "FROM schema_memories WHERE schema_type = ? AND canonical_statement = ? "
            "AND COALESCE(domain_scope, '') = COALESCE(?, '')",
            (schema_type, canonical_statement, domain_scope)
        ).fetchone()

    if existing:
        memory_id = existing["memory_id"]
        merged_roles = _unique_list(_json_list(existing["role_labels"]) + roles)
        merged_pos = _unique_list(_json_list(existing["positive_examples"]) + positive_examples)
        merged_neg = _unique_list(_json_list(existing["negative_examples"]) + negative_examples)
        merged_prov = _unique_list(_json_list(existing["provenance"]) + provenance)
        with get_db(db_path) as conn:
            conn.execute(
                "UPDATE structured_memory SET title = ?, content = ?, keywords = ?, "
                "confidence = MAX(confidence, ?), category = ?, project_scope = COALESCE(project_scope, ?), "
                "source = COALESCE(source, ?) WHERE id = ?",
                (title, content, keywords, confidence, "relation_schema", project_scope, source, memory_id)
            )
            conn.execute(
                "UPDATE schema_memories SET role_labels = ?, relation_pattern = ?, "
                "positive_examples = ?, negative_examples = ?, domain_scope = COALESCE(?, domain_scope), "
                "provenance = ?, updated_at = ? WHERE memory_id = ?",
                (
                    json.dumps(merged_roles),
                    relation_pattern,
                    json.dumps(merged_pos),
                    json.dumps(merged_neg),
                    domain_scope,
                    json.dumps(merged_prov),
                    now,
                    memory_id,
                )
            )
    else:
        memory_id = save_memory(
            memory_type="schema",
            title=title,
            content=content,
            category="relation_schema",
            keywords=keywords,
            confidence=confidence,
            project_scope=project_scope,
            source=source,
            db_path=db_path,
        )
        with get_db(db_path) as conn:
            conn.execute(
                "INSERT INTO schema_memories "
                "(memory_id, schema_type, role_labels, relation_pattern, canonical_statement, "
                "positive_examples, negative_examples, domain_scope, provenance, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    memory_id,
                    schema_type,
                    json.dumps(roles),
                    relation_pattern,
                    canonical_statement,
                    json.dumps(positive_examples),
                    json.dumps(negative_examples),
                    domain_scope,
                    json.dumps(provenance),
                    now,
                    now,
                )
            )

    for example_id in positive_examples:
        add_edge(memory_id, example_id, "schema_example", weight=1.4, db_path=db_path)
        add_edge(example_id, memory_id, "instantiates_schema", weight=1.1, db_path=db_path)
    for example_id in negative_examples:
        add_edge(memory_id, example_id, "schema_counterexample", weight=1.1, db_path=db_path)
        add_edge(example_id, memory_id, "counterexample_to_schema", weight=0.9, db_path=db_path)

    return get_schema_memory(memory_id, db_path)


def recall_schema_memories(query: str = None, schema_type: str = None,
                           domain_scope: str = None, max_results: int = 5,
                           db_path: str = None) -> list[dict]:
    """Recall reusable schemas, preferring structurally-relevant matches."""
    seed_query = query or schema_type or domain_scope
    candidates = recall_memories(
        query=seed_query,
        memory_type="schema",
        category="relation_schema",
        max_results=max_results * 3,
        db_path=db_path,
    )
    results = []
    for memory in candidates:
        schema = get_schema_memory(memory["id"], db_path=db_path)
        if not schema:
            continue
        if schema_type and schema.get("schema_type") != schema_type:
            continue
        if domain_scope and schema.get("domain_scope") not in (None, "", domain_scope):
            continue
        bonus = 0.0
        if schema_type and schema.get("schema_type") == schema_type:
            bonus += 0.15
        if domain_scope and schema.get("domain_scope") == domain_scope:
            bonus += 0.10
        success_count = int(schema.get("transfer_success_count") or 0)
        failure_count = int(schema.get("transfer_failure_count") or 0)
        total_outcomes = success_count + failure_count
        success_rate_value = schema.get("transfer_success_rate")
        success_rate = 0.5 if success_rate_value is None else float(success_rate_value)

        calibration = 0.0
        if total_outcomes > 0:
            # Neutral prior at 0.5. Reward proven schemas modestly, but penalize
            # repeated failures harder so bad transfer patterns stop dominating recall.
            calibration += (success_rate - 0.5) * 0.40
            calibration += min(total_outcomes, 6) * 0.02
            if failure_count >= 2 and success_count == 0:
                calibration -= 0.28
            elif failure_count > success_count:
                calibration -= min(0.18, (failure_count - success_count) * 0.06)

        schema["_score"] = round(
            memory.get("_score", memory.get("confidence", 0.0)) + bonus + calibration,
            6,
        )
        results.append(schema)
    results.sort(key=lambda item: item.get("_score", 0.0), reverse=True)
    return results[:max_results]


def record_schema_outcome(schema_memory_id: int, success: bool,
                          example_memory_id: int = None,
                          note: str = None,
                          db_path: str = None) -> dict:
    """Update transfer calibration for a schema and optionally link an example."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT transfer_success_count, transfer_failure_count, positive_examples, negative_examples, provenance "
            "FROM schema_memories WHERE memory_id = ?",
            (schema_memory_id,)
        ).fetchone()
        if not row:
            raise ValueError(f"Schema memory {schema_memory_id} not found")
        success_count = int(row["transfer_success_count"] or 0)
        failure_count = int(row["transfer_failure_count"] or 0)
        positive_examples = _json_list(row["positive_examples"])
        negative_examples = _json_list(row["negative_examples"])
        provenance = _json_list(row["provenance"])
        if success:
            success_count += 1
            if example_memory_id is not None:
                positive_examples = _unique_list(positive_examples + [int(example_memory_id)])
        else:
            failure_count += 1
            if example_memory_id is not None:
                negative_examples = _unique_list(negative_examples + [int(example_memory_id)])
        if note:
            label = "success" if success else "failure"
            provenance = _unique_list(provenance + [f"outcome:{label}:{note.strip()[:240]}"])
        total = success_count + failure_count
        success_rate = success_count / total if total else 0.5
        conn.execute(
            "UPDATE schema_memories SET transfer_success_count = ?, transfer_failure_count = ?, "
            "transfer_success_rate = ?, positive_examples = ?, negative_examples = ?, provenance = ?, updated_at = ? "
            "WHERE memory_id = ?",
            (
                success_count,
                failure_count,
                success_rate,
                json.dumps(positive_examples),
                json.dumps(negative_examples),
                json.dumps(provenance),
                now,
                schema_memory_id,
            )
        )
    if example_memory_id is not None:
        relation = "schema_validated_by" if success else "schema_failed_on"
        add_edge(schema_memory_id, int(example_memory_id), relation, weight=1.2, db_path=db_path)
    return get_schema_memory(schema_memory_id, db_path)


def _freshness_score(m: dict, now: int, day_ms: int) -> float:
    """Cognos-consistent retention: R = e^(-(age * dr) / (1 + log1p(uc))).

    Matches the decay formula in decay_memories() so retrieval scoring
    and background decay agree on which memories are fresh.
    use_count lets frequently-accessed memories resist forgetting.
    strength floor of 5.0 prevents old rows from vanishing.
    """
    import math
    age_days = (now - (m.get("last_accessed") or m.get("created_at") or now)) / day_ms
    if age_days <= 0:
        return 1.0
    dr = m.get("decay_rate") or 0.1
    uc = m.get("use_count") or 0
    strength = max(m.get("strength") or 30.0, 5.0)
    # Cognos formula: use_count dampens decay via log1p denominator
    cognos = math.exp(-(age_days * dr) / (1 + math.log1p(uc)))
    # Blend with Ebbinghaus strength curve to keep the strength floor meaningful
    ebbinghaus = math.exp(-age_days / strength)
    return max(cognos, ebbinghaus)


def _bigram_score(query_words: list[str], text: str) -> float:
    """Compute bigram overlap between query and text.

    Returns matching_bigrams / query_bigrams (0.0-1.0).
    Helps "build C++ bridge" rank higher for a memory containing
    that exact phrase vs one with those words scattered.
    """
    if len(query_words) < 2 or not text:
        return 0.0
    q_bigrams = set()
    for i in range(len(query_words) - 1):
        q_bigrams.add((query_words[i], query_words[i + 1]))
    if not q_bigrams:
        return 0.0
    text_lower = text.lower().split()
    t_bigrams = set()
    for i in range(len(text_lower) - 1):
        t_bigrams.add((text_lower[i], text_lower[i + 1]))
    matching = len(q_bigrams & t_bigrams)
    return matching / len(q_bigrams)


# ── P5: Curated source trust bonus (Cognos knowledge_base.cpp:631-640) ──
# Memories created by trusted internal seeders (self-knowledge, validated
# procedures) should outrank incidental episodic memories on equal lexical
# overlap. Returned bonus is added to the post-freshness score so it has
# the same magnitude impact as a high bigram match.
_CURATED_SOURCE_BONUS = {
    "self_knowledge":           0.10,  # seeded curated facts (D3 ports)
    "self_knowledge_fact":      0.10,  # alt name used by some seeders
    "self_knowledge_doc":       0.08,
    "reliable_knowledge_fact":  0.12,
    "reliable_knowledge":       0.12,
    "command_catalog":          0.08,
    "procedure":                0.08,  # compiled production patterns
    "validated":                0.08,  # promoted believed -> known
}


def _curated_source_bonus(source) -> float:
    """Lookup additive bonus for a memory's source field.

    Returns 0.0 for unknown / NULL / 'auto' (the default user-saved source).
    Magnitudes mirror the Cognos curated weights so seeded self-knowledge
    outranks incidental memories on otherwise-equal queries.
    """
    if not source:
        return 0.0
    return _CURATED_SOURCE_BONUS.get(source, 0.0)


# ── P6: Exact title match bonus (Cognos knowledge_base.cpp:669-671) ──
# When the normalized user query is identical to the normalized memory
# title, treat that memory as a near-deterministic hit. The Cognos value
# of +0.40 is large enough to overcome lexical overlap from larger but
# less specific memories. Normalization strips punctuation and collapses
# whitespace so "build c++ bridge" matches "Build C++ Bridge!".
import re as _re_p6
_NORMALIZE_RE = _re_p6.compile(r"[^a-z0-9\s]+")


def _normalize_for_exact_match(text: str) -> str:
    """Lowercase, strip non-alphanumeric, collapse whitespace."""
    if not text:
        return ""
    s = _NORMALIZE_RE.sub(" ", text.lower())
    return " ".join(s.split())


def _exact_title_match_bonus(query: str, title: str) -> float:
    """Return 0.40 if normalized query exactly matches normalized title."""
    if not query or not title:
        return 0.0
    if _normalize_for_exact_match(query) == _normalize_for_exact_match(title):
        return 0.40
    return 0.0


# ── P2: Focus coverage split (Cognos knowledge_base.cpp:589-591) ──
# Cognos computes metadata_focus and content_focus separately (from per-field
# IDF sums) and blends them 0.65 / 0.35 — a memory whose *title/keywords*
# match the query ranks higher than one where the query only appears buried
# in content. Wizard lacks precomputed IDF per field, so we approximate with
# coverage ratios (fraction of query tokens present in the field). A token
# appearing in BOTH metadata AND content is counted toward both sums, so a
# full title+body match returns 1.0, title-only 0.65, body-only 0.35.
def _focus_coverage(query_tokens: list[str], title, content, keywords) -> float:
    """Return Cognos-style blended focus score in [0, 1].

    metadata := title + keywords (weight 0.65)
    content  := content body     (weight 0.35)

    Falls back to 0.0 on empty query or all-empty fields.
    """
    if not query_tokens:
        return 0.0
    n = len(query_tokens)
    metadata = f"{title or ''} {keywords or ''}".lower()
    body = (content or "").lower()
    meta_match = sum(1 for w in query_tokens if w in metadata) / n
    cont_match = sum(1 for w in query_tokens if w in body) / n
    blended = 0.65 * meta_match + 0.35 * cont_match
    return blended if blended < 1.0 else 1.0


def _build_filter_clause(memory_type, category, project_scope, source=None):
    """Build WHERE conditions for type/category/scope/source filtering.
    Truth status penalties are applied in scoring instead of hard-filtering."""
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
    if source:
        conditions.append("source = ?")
        params.append(source)
    return conditions, params


def recall_memories(query: str = None, memory_type: str = None,
                    category: str = None, project_scope: str = None,
                    max_results: int = 10, source: str = None,
                    db_path: str = None) -> list[dict]:
    """Recall memories with hybrid search, type filter, and freshness decay.

    Three-tier search strategy (best available wins):
    1. sqlite-vec KNN + FTS5 bm25 + Reciprocal Rank Fusion (fastest, best quality)
    2. Batch numpy cosine + FTS5 bm25 (fast, good quality)
    3. Keyword LIKE fallback (always available)

    All tiers apply Ebbinghaus freshness decay and confidence weighting."""
    import math

    # Try embedding search path first
    query_embedding = None
    if query:
        mod = _get_embedding_mod()
        if mod is not None:
            try:
                query_embedding = mod.embed_text(query)
            except Exception:
                pass

    with get_db(db_path) as conn:
        now = int(time.time() * 1000)
        day_ms = 86400000
        query_words = [w.lower() for w in query.strip().split() if len(w) >= 2] if query else []
        # P4: strip low-signal terms (about, explain, etc.) — fall back to
        # original tokens if filtering empties the list (Cognos pattern).
        if query_words:
            _filtered = [w for w in query_words if w not in _LOW_SIGNAL_TERMS]
            if _filtered:
                query_words = _filtered
        filter_conds, filter_params = _build_filter_clause(memory_type, category, project_scope, source)

        # ── Tier 1: sqlite-vec KNN + FTS5 bm25 + RRF ──
        if query_embedding is not None and _sqlite_vec_available:
            # Vec KNN: single C-native query returns top candidates by cosine distance
            vec_k = max(max_results * 5, 50)  # Over-fetch for RRF blending
            try:
                vec_rows = conn.execute(
                    "SELECT v.rowid, v.distance, m.* FROM vec_memory v "
                    "JOIN structured_memory m ON v.rowid = m.id "
                    "WHERE v.embedding MATCH ? AND k = ?",
                    (query_embedding, vec_k)
                ).fetchall()
            except sqlite3.OperationalError:
                vec_rows = []

            # Build vec rank: rowid -> rank position (1-based)
            vec_rank = {}
            for rank, row in enumerate(vec_rows, 1):
                m = dict(row)
                mid = m["id"]
                # Filter by type/category/scope in Python (vec0 can't filter in SQL)
                if memory_type and m.get("memory_type") != memory_type:
                    continue
                if category and m.get("category") != category:
                    continue
                if project_scope and m.get("project_scope") not in (project_scope, None):
                    continue
                if source and m.get("source") != source:
                    continue
                vec_rank[mid] = rank

            # FTS5 bm25: ranked full-text search
            fts_rank = {}
            if _fts5_available and query_words:
                fts_query = " OR ".join(query_words)
                try:
                    fts_rows = conn.execute(
                        "SELECT rowid, rank FROM memory_fts WHERE memory_fts MATCH ? "
                        "ORDER BY rank LIMIT ?",
                        (fts_query, vec_k)
                    ).fetchall()
                    for rank, row in enumerate(fts_rows, 1):
                        fts_rank[row["rowid"]] = rank
                except sqlite3.OperationalError:
                    pass

            # Reciprocal Rank Fusion: RRF(d) = sum(1 / (k + rank_i))
            # k=60 is standard constant from Cormack et al. (2009)
            RRF_K = 60
            all_ids = set(vec_rank.keys()) | set(fts_rank.keys())
            rrf_scores = {}
            for mid in all_ids:
                score = 0.0
                if mid in vec_rank:
                    score += 1.0 / (RRF_K + vec_rank[mid])
                if mid in fts_rank:
                    score += 1.0 / (RRF_K + fts_rank[mid])
                rrf_scores[mid] = score

            # Fetch full memory data for top candidates
            top_ids = sorted(rrf_scores, key=rrf_scores.get, reverse=True)[:max_results * 3]
            if not top_ids:
                # Fall through to keyword fallback below
                pass
            else:
                placeholders = ",".join("?" for _ in top_ids)
                # Apply filter_conds to the final SELECT so FTS-ranked candidates
                # also honor memory_type / category / project_scope / source filters.
                extra_filter = (" AND " + " AND ".join(filter_conds)) if filter_conds else ""
                mem_rows = conn.execute(
                    f"SELECT * FROM structured_memory WHERE id IN ({placeholders}){extra_filter}",
                    top_ids + list(filter_params)
                ).fetchall()
                mem_map = {}
                for row in mem_rows:
                    m = dict(row)
                    m.pop("embedding", None)
                    mem_map[m["id"]] = m

                scored = []
                for mid in top_ids:
                    m = mem_map.get(mid)
                    if not m:
                        continue
                    rrf = rrf_scores[mid]
                    freshness = _freshness_score(m, now, day_ms)
                    conf = m.get("confidence", 0.5)
                    # Salience floor: high-confidence memories resist freshness decay
                    if conf > 0.8:
                        freshness = max(freshness, 0.3)
                    base = (rrf * 0.62 + conf * 0.08) * max(freshness, 0.05)
                    use_bonus = math.log1p(m.get("use_count", 0) or 0) / math.log(8) * 0.04
                    bigram_bonus = 0.0
                    if len(query_words) >= 2:
                        searchable_t1 = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
                        bigram_bonus = _bigram_score(query_words, searchable_t1) * 0.06
                    source_bonus = _curated_source_bonus(m.get("source"))
                    exact_bonus = _exact_title_match_bonus(query, m.get("title", ""))
                    score = base + use_bonus + bigram_bonus + source_bonus + exact_bonus
                    # Truth status penalties (soft filter, not hard exclusion)
                    es = m.get("epistemic_status", "believed")
                    es_mul = 1.0
                    if es == "superseded":
                        es_mul = 0.70
                    elif es == "disproven":
                        es_mul = 0.50
                    score *= es_mul
                    m["_score"] = round(score, 6)
                    m["_score_breakdown"] = {
                        "tier": "vec_rrf",
                        "rrf": round(rrf, 4),
                        "freshness": round(freshness, 4),
                        "confidence": round(conf, 4),
                        "use_bonus": round(use_bonus, 4),
                        "bigram_bonus": round(bigram_bonus, 4),
                        "source_bonus": round(source_bonus, 4),
                        "exact_title_bonus": round(exact_bonus, 4),
                        "epistemic_multiplier": es_mul,
                    }
                    m["_semantic_sim"] = round(1.0 - (vec_rows[vec_rank[mid] - 1]["distance"]
                                                      if mid in vec_rank else 1.0), 3)
                    scored.append(m)

                scored.sort(key=lambda m: m["_score"], reverse=True)
                _neighbor_rerank(conn, scored)
                results = scored[:max_results]
                _update_access(conn, results, now)
                return results

        # ── Tier 2: Batch numpy cosine + FTS5 bm25 ──
        if query_embedding is not None:
            mod = _get_embedding_mod()

            # Vector candidates: fetch embeddings and compute batch cosine
            vec_conds = ["embedding IS NOT NULL"] + filter_conds
            vec_where = " AND ".join(vec_conds)
            rows = conn.execute(
                f"SELECT * FROM structured_memory WHERE {vec_where} "
                f"ORDER BY last_accessed DESC LIMIT 500",
                filter_params
            ).fetchall()

            mem_dicts = []
            emb_bytes_list = []
            for row in rows:
                m = dict(row)
                emb_bytes = m.pop("embedding", None)
                if emb_bytes:
                    emb_bytes_list.append(emb_bytes)
                    mem_dicts.append(m)

            # Batch cosine: single BLAS matmul
            if emb_bytes_list and mod:
                sims = mod.batch_cosine_similarity(query_embedding, emb_bytes_list)
                for m, sim in zip(mem_dicts, sims):
                    m["_semantic_sim"] = float(sim)

            # FTS5 candidates (if available)
            fts_ids = set()
            if _fts5_available and query_words:
                fts_query = " OR ".join(query_words)
                try:
                    fts_rows = conn.execute(
                        "SELECT rowid FROM memory_fts WHERE memory_fts MATCH ? LIMIT ?",
                        (fts_query, max_results * 5)
                    ).fetchall()
                    fts_ids = {r["rowid"] for r in fts_rows}
                except sqlite3.OperationalError:
                    pass

            # Also fetch keyword-matched un-embedded memories
            kw_conds = ["embedding IS NULL"] + filter_conds
            if query_words:
                word_conds = []
                kw_params = list(filter_params)
                for word in query_words:
                    pattern = f"%{word}%"
                    word_conds.append(
                        "(LOWER(title) LIKE ? OR LOWER(content) LIKE ? OR LOWER(keywords) LIKE ?)")
                    kw_params.extend([pattern, pattern, pattern])
                kw_conds.append("(" + " OR ".join(word_conds) + ")")
            else:
                kw_params = list(filter_params)
            kw_where = " AND ".join(kw_conds)
            kw_rows = conn.execute(
                f"SELECT * FROM structured_memory WHERE {kw_where} LIMIT ?",
                kw_params + [max_results * 3]
            ).fetchall()

            scored = []
            for m in mem_dicts:
                semantic_sim = m.pop("_semantic_sim", 0.0)
                # P2: focus coverage split — title/keywords weight 0.65,
                # content weight 0.35. Replaces the flat unified keyword match.
                if query_words:
                    focus_score = _focus_coverage(
                        query_words, m.get("title", ""), m.get("content", ""),
                        m.get("keywords", ""))
                    searchable = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
                else:
                    focus_score = 0.0
                    searchable = ""
                # Boost if also found by FTS5
                fts_boost = 0.1 if m["id"] in fts_ids else 0.0
                relevance = semantic_sim * 0.7 + focus_score * 0.3 + fts_boost
                conf = m.get("confidence", 0.5)
                freshness = _freshness_score(m, now, day_ms)
                if conf > 0.8:
                    freshness = max(freshness, 0.3)
                score = (relevance * 0.8 + conf * 0.2) * max(freshness, 0.05)
                score += math.log1p(m.get("use_count", 0) or 0) / math.log(8) * 0.04
                if len(query_words) >= 2:
                    score += _bigram_score(query_words, searchable) * 0.06
                # P5: curated source trust bonus
                score += _curated_source_bonus(m.get("source"))
                # P6: exact title match bonus
                score += _exact_title_match_bonus(query, m.get("title", ""))
                es = m.get("epistemic_status", "believed")
                if es == "superseded":
                    score *= 0.70
                elif es == "disproven":
                    score *= 0.50
                m["_score"] = round(score, 3)
                m["_semantic_sim"] = round(semantic_sim, 3)
                scored.append(m)

            for row in kw_rows:
                m = dict(row)
                m.pop("embedding", None)
                # P2: focus coverage split (metadata 0.65, content 0.35)
                if query_words:
                    focus_score = _focus_coverage(
                        query_words, m.get("title", ""), m.get("content", ""),
                        m.get("keywords", ""))
                else:
                    focus_score = 0.0
                fts_boost = 0.1 if m["id"] in fts_ids else 0.0
                conf = m.get("confidence", 0.5)
                freshness = _freshness_score(m, now, day_ms)
                if conf > 0.8:
                    freshness = max(freshness, 0.3)
                score = ((focus_score + fts_boost) * 0.8 + conf * 0.2) * max(freshness, 0.05)
                score += math.log1p(m.get("use_count", 0) or 0) / math.log(8) * 0.04
                if len(query_words) >= 2:
                    kw_searchable = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
                    score += _bigram_score(query_words, kw_searchable) * 0.06
                # P5: curated source trust bonus
                score += _curated_source_bonus(m.get("source"))
                # P6: exact title match bonus
                score += _exact_title_match_bonus(query, m.get("title", ""))
                es = m.get("epistemic_status", "believed")
                if es == "superseded":
                    score *= 0.70
                elif es == "disproven":
                    score *= 0.50
                m["_score"] = round(score, 3)
                m["_semantic_sim"] = 0.0
                scored.append(m)

        else:
            # ── Tier 3: Keyword-only fallback ──
            # Use FTS5 if available, otherwise fall back to LIKE patterns
            scored = []
            if _fts5_available and query_words:
                fts_query = " OR ".join(query_words)
                try:
                    fts_rows = conn.execute(
                        "SELECT rowid, rank FROM memory_fts WHERE memory_fts MATCH ? "
                        "ORDER BY rank LIMIT ?",
                        (fts_query, max_results * 5)
                    ).fetchall()
                    fts_ids = [r["rowid"] for r in fts_rows]
                    if fts_ids:
                        placeholders = ",".join("?" for _ in fts_ids)
                        filt = " AND ".join(filter_conds) if filter_conds else "1=1"
                        mem_rows = conn.execute(
                            f"SELECT * FROM structured_memory "
                            f"WHERE id IN ({placeholders}) AND {filt}",
                            fts_ids + filter_params
                        ).fetchall()
                        # bm25 rank is negative (lower = better), convert to score
                        rank_map = {r["rowid"]: -r["rank"] for r in fts_rows}
                        for row in mem_rows:
                            m = dict(row)
                            m.pop("embedding", None)
                            bm25 = rank_map.get(m["id"], 0.0)
                            conf = m.get("confidence", 0.5)
                            freshness = _freshness_score(m, now, day_ms)
                            if conf > 0.8:
                                freshness = max(freshness, 0.3)
                            score = (bm25 * 0.5 + conf * 0.2) * max(freshness, 0.05)
                            score += math.log1p(m.get("use_count", 0) or 0) / math.log(8) * 0.04
                            if len(query_words) >= 2:
                                bm_searchable = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
                                score += _bigram_score(query_words, bm_searchable) * 0.06
                            # P5: curated source trust bonus
                            score += _curated_source_bonus(m.get("source"))
                            # P6: exact title match bonus
                            score += _exact_title_match_bonus(query, m.get("title", ""))
                            es = m.get("epistemic_status", "believed")
                            if es == "superseded":
                                score *= 0.70
                            elif es == "disproven":
                                score *= 0.50
                            m["_score"] = round(score, 3)
                            scored.append(m)
                except sqlite3.OperationalError:
                    pass  # Fall through to LIKE

            if not scored:
                # LIKE fallback (always works, no extensions needed)
                conditions = list(filter_conds)
                params = list(filter_params)
                if query_words:
                    word_conditions = []
                    for word in query_words:
                        pattern = f"%{word}%"
                        word_conditions.append(
                            "(LOWER(title) LIKE ? OR LOWER(content) LIKE ? OR LOWER(keywords) LIKE ?)")
                        params.extend([pattern, pattern, pattern])
                    conditions.append("(" + " OR ".join(word_conditions) + ")")

                where = " AND ".join(conditions) if conditions else "1=1"
                rows = conn.execute(
                    f"SELECT * FROM structured_memory WHERE {where} "
                    f"ORDER BY last_accessed DESC, confidence DESC LIMIT ?",
                    params + [max_results * 3]
                ).fetchall()
                for row in rows:
                    m = dict(row)
                    m.pop("embedding", None)
                    score = m.get("confidence", 0.5)
                    if query_words:
                        # P2: focus coverage split (metadata 0.65, content 0.35)
                        focus_score = _focus_coverage(
                            query_words, m.get("title", ""), m.get("content", ""),
                            m.get("keywords", ""))
                        score += focus_score * 0.5
                        searchable = f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
                        if len(query_words) >= 2:
                            score += _bigram_score(query_words, searchable) * 0.06
                    conf = m.get("confidence", 0.5)
                    freshness = _freshness_score(m, now, day_ms)
                    if conf > 0.8:
                        freshness = max(freshness, 0.3)
                    score *= max(freshness, 0.05)
                    score += math.log1p(m.get("use_count", 0) or 0) / math.log(8) * 0.04
                    # P5: curated source trust bonus
                    score += _curated_source_bonus(m.get("source"))
                    # P6: exact title match bonus
                    score += _exact_title_match_bonus(query, m.get("title", ""))
                    es = m.get("epistemic_status", "believed")
                    if es == "superseded":
                        score *= 0.70
                    elif es == "disproven":
                        score *= 0.50
                    m["_score"] = round(score, 3)
                    scored.append(m)

        # Sort by computed score descending, take top N
        scored.sort(key=lambda m: m["_score"], reverse=True)
        _neighbor_rerank(conn, scored)
        results = scored[:max_results]
        _update_access(conn, results, now)
        return results


def _update_access(conn, results: list[dict], now: int):
    """Update access time, use_count, and SM-2 strength for returned memories."""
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


def memory_audit(sample_size: int = 5, check_paths: bool = True,
                 db_path: str = None) -> dict:
    """T3.3 — scan the corpus for memory-health issues.

    Returns per-issue buckets with ``count`` and up to ``sample_size``
    representative memory_ids. This is a read-only probe — nothing is
    modified; the caller decides which issues to remediate via
    delete_memory / memory_revise / add_defeater.

    Issues surfaced (each is cheap — O(n) over structured_memory +
    memory_edges):

    - empty_or_trivial: content length < 20 chars
    - duplicate_titles: groups of 2+ memories with identical titles
    - disproven_without_defeater: epistemic_status='disproven' but no
      rebutting/undercutting edges exist pointing to the memory
    - orphan_memories: zero edges in either direction
    - unvalidated_old: created > 60 days ago AND last_validated IS NULL
    - stale_file_references: content mentions an absolute file path that
      no longer exists on disk (sampled; path check gated by check_paths)
    """
    import os as _os
    import re as _re
    now = int(time.time() * 1000)
    day_ms = 86400000
    with get_db(db_path) as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM structured_memory"
        ).fetchone()["c"]

        # empty_or_trivial
        trivial = conn.execute(
            "SELECT id FROM structured_memory WHERE length(COALESCE(content,'')) < 20 "
            "ORDER BY id LIMIT ?",
            (sample_size,),
        ).fetchall()
        trivial_count = conn.execute(
            "SELECT COUNT(*) AS c FROM structured_memory "
            "WHERE length(COALESCE(content,'')) < 20"
        ).fetchone()["c"]

        # duplicate_titles — group by title HAVING count > 1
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

        # disproven_without_defeater — 'disproven' rows that have NO edge
        # of type rebutting_defeater / undercutting_defeater pointing at them.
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

        # orphan_memories — zero edges in either direction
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

        # unvalidated_old — older than 60 days with no last_validated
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

        # stale_file_references — optional, sampled to avoid N disk stats.
        # Scan up to 200 memories that mention absolute paths; report the
        # first `sample_size` whose paths are missing on disk.
        stale_refs: list[dict] = []
        stale_ref_count = 0
        if check_paths:
            # Match Windows absolute paths (C:/..., C:\...) and Unix absolute paths (/foo/bar).
            # Intentionally conservative — we do not want to flag `~/foo`, `./foo`, or
            # relative refs, since those are evaluated against unpredictable cwds.
            path_re = _re.compile(
                r'(?:[A-Za-z]:[\\/][^\s\'"<>()`]+|/[^\s\'"<>()`]{2,})'
            )
            scanned = 0
            candidates = conn.execute(
                "SELECT id, content FROM structured_memory "
                "WHERE content LIKE '%:\\%' OR content LIKE '%:/%' OR content LIKE '/%' "
                "ORDER BY id DESC LIMIT 200"
            ).fetchall()
            for row in candidates:
                scanned += 1
                text = row["content"] or ""
                for m in path_re.findall(text):
                    # Strip common trailing punctuation that path_re may grab
                    p = m.rstrip(".,;:!?")
                    if len(p) < 3:
                        continue
                    try:
                        if _os.path.isabs(p) and not _os.path.exists(p):
                            stale_ref_count += 1
                            if len(stale_refs) < sample_size:
                                stale_refs.append(
                                    {"id": row["id"], "missing_path": p}
                                )
                            break  # Only report one missing path per memory
                    except (OSError, ValueError):
                        # Windows path handling can raise ValueError on malformed input;
                        # treat as "can't verify, skip" rather than as a stale reference.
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
                   decay_rate: float = None, db_path: str = None) -> int:
    """Apply Ebbinghaus-style decay to memory confidence.
    Uses strength-based exponential decay: R = e^(-t/S).
    Returns number of memories decayed.

    Optimized: computes decay in Python but batches all UPDATEs via executemany
    (1 round-trip instead of N individual UPDATEs)."""
    import math
    now = int(time.time() * 1000)
    day_ms = 86400000
    hour_ms = 3600000
    with get_db(db_path) as conn:
        # Get memories that haven't been accessed recently
        # Skip memories already decayed within the last hour
        stale_threshold = now - 7 * day_ms
        decay_skip = now - hour_ms
        rows = conn.execute(
            "SELECT id, confidence, decay_rate, use_count, last_accessed, created_at, "
            "last_decayed_at "
            "FROM structured_memory WHERE last_accessed < ? AND confidence > ? "
            "AND (last_decayed_at IS NULL OR last_decayed_at < ?)",
            (stale_threshold, min_confidence, decay_skip)
        ).fetchall()

        # Use-count-aware decay: frequent memories resist forgetting
        updates = []
        for row in rows:
            age_days = (now - (row["last_accessed"] or row["created_at"] or now)) / day_ms
            dr = row["decay_rate"] or 0.1
            uc = row["use_count"] or 0
            retention = math.exp(-(age_days * dr) / (1 + math.log1p(uc)))
            new_conf = max(min_confidence, row["confidence"] * retention)
            if new_conf < row["confidence"]:
                updates.append((round(new_conf, 4), now, row["id"]))

        # Batch UPDATE with last_decayed_at timestamp
        if updates:
            conn.executemany(
                "UPDATE structured_memory SET confidence = ?, last_decayed_at = ? WHERE id = ?",
                updates
            )

        # Delete very old memories below minimum confidence
        expiry = now - max_age_days * day_ms
        conn.execute(
            "DELETE FROM structured_memory WHERE last_accessed < ? AND confidence <= ?",
            (expiry, min_confidence)
        )
        return len(updates)


def cross_project_search(query: str, max_results: int = 10,
                         instance_id: str = None,
                         db_path: str = None) -> list[dict]:
    """Search memories across ALL projects with case-insensitive matching and relevance scoring.
    Respects visibility: private memories only visible to owning instance."""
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
        keyword_clause = " OR ".join(conditions)

        # Visibility filter: skip private memories from other instances
        vis_clause = _visibility_filter(instance_id)
        where = f"({keyword_clause}) AND {vis_clause}"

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
            m.pop("embedding", None)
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
    Returns memories sorted by activation strength.

    Optimized: prefetches adjacency list in 1 query (not N+1), uses deque for O(1) popleft."""
    from collections import deque, defaultdict

    if not start_ids:
        return []

    activations = {}  # memory_id -> activation level
    to_process = deque()

    # Seed initial nodes
    for mid in start_ids:
        activations[mid] = initial_activation
        to_process.append((mid, initial_activation))

    with get_db(db_path) as conn:
        # Prefetch ALL edges into in-memory adjacency list (1 query, not N)
        # We fetch edges where either endpoint is in our start set, plus 1-hop neighbors.
        # For max_nodes=20 this is at most a few hundred edges — trivial for SQLite.
        all_edges = conn.execute(
            "SELECT source_id, target_id, weight FROM memory_edges "
            "WHERE weight >= ?",
            (min_activation,)
        ).fetchall()

        adj = defaultdict(list)  # node -> [(neighbor, weight), ...]
        for e in all_edges:
            adj[e["source_id"]].append((e["target_id"], e["weight"] or 1.0))
            adj[e["target_id"]].append((e["source_id"], e["weight"] or 1.0))

        # Spread activation (BFS with decay) — pure in-memory, zero DB queries
        visited_edges = set()
        while to_process and len(activations) < max_nodes:
            current_id, current_activation = to_process.popleft()  # O(1) vs list.pop(0) O(n)
            if current_activation < min_activation:
                continue
            for target, weight in adj.get(current_id, []):
                edge_key = (current_id, target)
                if edge_key in visited_edges:
                    continue
                visited_edges.add(edge_key)
                spread = current_activation * decay_factor * weight
                if spread < min_activation:
                    continue
                if target in activations:
                    activations[target] = max(activations[target], spread)
                else:
                    activations[target] = spread
                    to_process.append((target, spread))

        # Fetch full memory data for activated nodes (1 query)
        if not activations:
            return []
        placeholders = ",".join("?" for _ in activations)
        rows = conn.execute(
            f"SELECT * FROM structured_memory WHERE id IN ({placeholders})",
            list(activations.keys())
        ).fetchall()
        results = []
        for row in rows:
            m = dict(row)
            m.pop("embedding", None)
            m["_activation"] = round(activations[m["id"]], 4)
            results.append(m)
        results.sort(key=lambda m: m["_activation"], reverse=True)
        return results


def hebbian_strengthen(memory_ids: list[int], session_id: str = None,
                       strengthen_amount: float = 0.1, db_path: str = None) -> int:
    """Hebbian learning: strengthen edges between co-activated memories.
    'Neurons that fire together wire together.'
    When multiple memories are recalled in the same context, strengthen their connections.

    Optimized: batch upsert via INSERT ... ON CONFLICT instead of O(n^2) individual queries.
    Uses UNIQUE(source_id, target_id, relationship) constraint on memory_edges."""
    if len(memory_ids) < 2:
        return 0
    now = int(time.time() * 1000)

    # Build all pairs (bidirectional)
    pairs = []
    for i in range(len(memory_ids)):
        for j in range(i + 1, len(memory_ids)):
            id1, id2 = memory_ids[i], memory_ids[j]
            if id1 != id2:
                pairs.append((id1, id2))
                pairs.append((id2, id1))

    if not pairs:
        return 0

    with get_db(db_path) as conn:
        # Single executemany with ON CONFLICT — 1 round-trip instead of O(n^2)
        conn.executemany(
            "INSERT INTO memory_edges "
            "(source_id, target_id, relationship, weight, created_at, last_activated, co_activation_count) "
            "VALUES (?, ?, 'co_activated', ?, ?, ?, 1) "
            "ON CONFLICT(source_id, target_id, relationship) DO UPDATE SET "
            "weight = MIN(weight + ?, 5.0), "
            "co_activation_count = co_activation_count + 1, "
            "last_activated = ?",
            [(s, t, strengthen_amount, now, now, strengthen_amount, now) for s, t in pairs]
        )
    return len(pairs)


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


# ── Relation-schema induction: auto-create reusable schemas during consolidation ──
# Mirrors the Cognos MemoryConsolidator pattern (cross_repo_relational_schema_plan,
# Wizard Phase 2→3). When the same relation cue appears in >= _SCHEMA_MIN_EXAMPLES
# distinct memories within a scope, we induce a schema/<relation> row and link
# contributing memories as schema_example edges. Conservative: uses cue markers,
# not LLM inference; thresholds keep induction above the noise floor.
_SCHEMA_INDUCTION_MARKERS = {
    "depends_on": ["depends on", "requires", "needs ", "blocked by", "relies on"],
    "causes": ["causes", "leads to", "results in", "breaks", "triggers"],
    "fixed_by": ["fixed by", "solved by", "resolved with", "workaround for",
                 "mitigated by", "patched by"],
    "conflicts_with": ["conflicts with", "incompatible with", "diverges from",
                       "mismatch between"],
    "enables": ["enables", "allows", "unlocks", "makes possible"],
    "explains": ["explains why", "accounts for", "because", "reason is"],
}
_SCHEMA_INDUCTION_CANONICAL_STATEMENT = {
    "depends_on": "One thing depends on another when the first cannot function without the second.",
    "causes": "One event causes another when its occurrence produces the second as an effect.",
    "fixed_by": "A problem is fixed by a change when that change removes the failure condition.",
    "conflicts_with": "Two artifacts conflict when applying both violates an invariant.",
    "enables": "A capability enables an outcome when it removes a precondition barrier.",
    "explains": "An explanation accounts for an observation by giving a sufficient cause or rule.",
}
_SCHEMA_INDUCTION_ROLE_LABELS = {
    "depends_on": ["dependent", "dependency"],
    "causes": ["cause", "effect"],
    "fixed_by": ["problem", "remedy"],
    "conflicts_with": ["party_a", "party_b"],
    "enables": ["capability", "outcome"],
    "explains": ["explanation", "observation"],
}
_SCHEMA_INDUCTION_MIN_EXAMPLES = 2
_SCHEMA_INDUCTION_MAX_EXAMPLES = 5
_SCHEMA_INDUCTION_WINDOW_DAYS = 60


def induce_relation_schemas(db_path: str = None,
                            window_days: int = _SCHEMA_INDUCTION_WINDOW_DAYS,
                            min_examples: int = _SCHEMA_INDUCTION_MIN_EXAMPLES,
                            max_examples: int = _SCHEMA_INDUCTION_MAX_EXAMPLES) -> dict:
    """Scan recent memories for recurring relation cues and induce schemas.

    Returns per-relation counts: {"depends_on": {"created": 1, "updated": 0,
    "examples": 3}, ...}. Conservative: requires >= min_examples distinct
    memories to create/update a schema. Idempotent via save_schema_memory's
    canonical upsert.
    """
    now_ms = int(time.time() * 1000)
    window_ms = window_days * 86400000
    summary: dict = {"relations": {}, "schemas_created": 0, "schemas_updated": 0,
                     "examples_linked": 0}

    # 1. Collect recent memories (episodic + semantic + procedural). Skip
    #    memories that already *are* schemas so we don't feed induction back
    #    into itself.
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT id, title, content, project_scope, memory_type "
            "FROM structured_memory "
            "WHERE memory_type != 'schema' "
            "AND (category IS NULL OR category != 'relation_schema') "
            "AND last_accessed >= ? "
            "LIMIT 500",
            (now_ms - window_ms,)
        ).fetchall()

    # 2. Bucket memory IDs per relation based on cue hits.
    per_relation: dict = {}  # relation -> {scope -> set(memory_id)}
    for row in rows:
        m = dict(row)
        haystack = f"{m.get('title') or ''} {m.get('content') or ''}".lower()
        if not haystack.strip():
            continue
        scope = (m.get("project_scope") or "").strip() or None
        for relation, cues in _SCHEMA_INDUCTION_MARKERS.items():
            if not any(cue in haystack for cue in cues):
                continue
            per_relation.setdefault(relation, {}).setdefault(scope, set()).add(m["id"])

    # 3. For each (relation, scope) bucket above threshold, upsert a schema.
    for relation, by_scope in per_relation.items():
        for scope, example_ids in by_scope.items():
            if len(example_ids) < min_examples:
                continue
            examples = sorted(example_ids)[:max_examples]
            canonical = _SCHEMA_INDUCTION_CANONICAL_STATEMENT.get(
                relation, f"Generalized {relation} relation between two entities.")
            roles = list(_SCHEMA_INDUCTION_ROLE_LABELS.get(relation, ["left", "right"]))
            pattern = f"{roles[0]} {relation} {roles[1]}"
            existing_before = None
            try:
                existing_rows = None
                with get_db(db_path) as conn:
                    existing_rows = conn.execute(
                        "SELECT memory_id FROM schema_memories "
                        "WHERE schema_type = ? AND canonical_statement = ?",
                        (relation, canonical)
                    ).fetchall()
                existing_before = existing_rows[0]["memory_id"] if existing_rows else None
            except Exception:
                existing_before = None

            schema = save_schema_memory(
                schema_type=relation,
                canonical_statement=canonical,
                relation_pattern=pattern,
                roles=roles,
                positive_examples=examples,
                domain_scope=scope,
                project_scope=scope,
                confidence=0.68,
                provenance=["consolidator:auto_induced"],
                source="schema_induction",
                db_path=db_path,
            )
            if not schema:
                continue
            bucket = summary["relations"].setdefault(relation, {
                "created": 0, "updated": 0, "examples": 0})
            bucket["examples"] += len(examples)
            summary["examples_linked"] += len(examples)
            if existing_before is None:
                bucket["created"] += 1
                summary["schemas_created"] += 1
            else:
                bucket["updated"] += 1
                summary["schemas_updated"] += 1
    return summary


def consolidate_memories(db_path: str = None) -> dict:
    """Memory consolidation (like sleep).
    1. Strengthen frequently co-activated edges
    2. Promote high-use episodic → semantic
    3. Prune orphan low-confidence nodes
    4. Decay weak edges
    5. Induce relation schemas from recurring cue patterns"""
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

    # 5. Induce relation schemas outside the write txn so save_schema_memory
    #    can open its own connection without nested-tx contention.
    try:
        stats["schema_induction"] = induce_relation_schemas(db_path=db_path)
    except Exception as exc:
        stats["schema_induction"] = {"error": str(exc)}

    # 6. M2 (memory_system_audit_2026_04_20.md): auto-invoke memory_audit
    #    so orphan / stale / duplicate warnings surface on every consolidate
    #    run instead of requiring a separate manual call. Bounded sample_size
    #    keeps it cheap; path-existence check catches stale refs that would
    #    otherwise bias recall scoring.
    try:
        stats["audit"] = memory_audit(
            sample_size=10, check_paths=True, db_path=db_path
        )
    except Exception as exc:
        stats["audit"] = {"error": str(exc)}

    return stats


def sync_memory_index(index_path: str = None, db_path: str = None) -> dict:
    """M2 (memory_system_audit_2026_04_20.md): return a drift diff for
    MEMORY.md.

    Compares the index file's link targets against the .md files present
    on disk in the memory directory and (best-effort) against the DB.
    Returns:
        {
          "index_path": "...",
          "index_entries": [...],         # "- [title](file.md) — hook" lines
          "duplicate_entries": [           # same target appears twice
              {"target": "file.md", "line_numbers": [18, 72]}
          ],
          "missing_files": [               # index references a file that
              "feedback_foo.md"            # doesn't exist on disk
          ],
          "orphan_files": [                # .md file not referenced in index
              "notes_scratch.md"
          ],
        }

    Idempotent and read-only — computes and returns the diff but does NOT
    rewrite MEMORY.md. Caller decides whether to apply.
    """
    import os as _os
    import re as _re

    result: dict = {
        "index_path": "",
        "index_entries": 0,
        "duplicate_entries": [],
        "missing_files": [],
        "orphan_files": [],
    }

    if not index_path:
        # Default: the current session's MEMORY.md under ~/.claude/projects/.
        candidate = _os.environ.get("CLAUDE_PROJECT_DIR") or _os.getcwd()
        safe = candidate.replace(":", "-").replace("\\", "-").replace("/", "-")
        default = _os.path.join(
            _os.path.expanduser("~"),
            ".claude",
            "projects",
            f"C--{safe.lstrip('-')}",
            "memory",
            "MEMORY.md",
        )
        index_path = default

    result["index_path"] = index_path
    if not _os.path.isfile(index_path):
        result["error"] = f"index file not found: {index_path}"
        return result

    memory_dir = _os.path.dirname(index_path)
    # Parse index: one link per line like `- [Title](target.md) — hook`.
    link_re = _re.compile(r"\(([^)]+\.md)\)")
    targets_by_line: list[tuple[int, str]] = []
    try:
        with open(index_path, "r", encoding="utf-8") as f:
            for lineno, line in enumerate(f, start=1):
                m = link_re.search(line)
                if not m:
                    continue
                target = m.group(1).strip()
                if target:
                    targets_by_line.append((lineno, target))
    except OSError as exc:
        result["error"] = f"read failed: {exc}"
        return result

    result["index_entries"] = len(targets_by_line)

    # Duplicate: same target on more than one line.
    by_target: dict[str, list[int]] = {}
    for lineno, target in targets_by_line:
        by_target.setdefault(target, []).append(lineno)
    for target, lines in by_target.items():
        if len(lines) > 1:
            result["duplicate_entries"].append(
                {"target": target, "line_numbers": lines}
            )

    # Missing: target referenced but file absent.
    on_disk: set[str] = set()
    try:
        for name in _os.listdir(memory_dir):
            if name.endswith(".md") and name != "MEMORY.md":
                on_disk.add(name)
    except OSError:
        pass

    referenced: set[str] = {t for _, t in targets_by_line}
    result["missing_files"] = sorted(referenced - on_disk)
    result["orphan_files"] = sorted(on_disk - referenced)

    return result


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


def wm_set(session_id: str, key: str, value: str,
           relevance: float = 1.0, db_path: str = None) -> int:
    """Set a key-value pair in working memory (upsert semantics).

    Stores as JSON {"key": key, "value": value} in the content column.
    If a matching key already exists for this session, updates it in place.
    Unlike wm_load, wm_set entries don't count against the 7-item eviction
    limit because they serve as infrastructure flags (idempotency, etc.).
    """
    import json as _json
    now = int(time.time() * 1000)
    content_json = _json.dumps({"key": key, "value": value})
    key_pattern = f'"key": "{key}"'

    with get_db(db_path) as conn:
        # Check for existing entry with same key
        existing = conn.execute(
            "SELECT id FROM working_memory "
            "WHERE session_id = ? AND content LIKE ?",
            (session_id, f'%{key_pattern}%')
        ).fetchone()

        if existing:
            conn.execute(
                "UPDATE working_memory SET content = ?, relevance = ?, added_at = ? "
                "WHERE id = ?",
                (content_json, relevance, now, existing["id"])
            )
            return existing["id"]
        else:
            cursor = conn.execute(
                "INSERT INTO working_memory (session_id, memory_id, content, relevance, added_at) "
                "VALUES (?, NULL, ?, ?, ?)",
                (session_id, content_json, relevance, now)
            )
            return cursor.lastrowid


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


def wm_clear_all(db_path: str = None):
    """Clear all working memory entries (e.g., at session start)."""
    with get_db(db_path) as conn:
        conn.execute("DELETE FROM working_memory")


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

# P1 (2026-04-17): Beta-binomial helpers ported from Cognos probability.cpp.
# Rationale: the additive-decibel model can sum to the same `current_db` from
# 2 confident observations or 10 weak observations, but a downstream caller
# needs to distinguish those — only Beta(α, β) tracks accumulated evidence
# count via the spread of the posterior.
#   db_to_probability:    inverse of 10*log10(p/(1-p)); maps current_db → p.
#   probability_to_db:    forward direction (used at result-building time).
#   beta_variance:        Var[Beta(α,β)] = αβ / ((α+β)²·(α+β+1)).
#                         Strictly decreases as α and β grow with more
#                         observations of the same kind, exposing the
#                         "10 vs 2" distinction Cognos relies on.
#   evidence_strength:    |likelihood_db| / 10 (so 10db ≈ one unit of
#                         observation, matching Cognos init scale of α≈p*10).

def _db_to_probability(db_value: float) -> float:
    odds = 10.0 ** (db_value / 10.0)
    return odds / (1.0 + odds)


def _probability_to_db(p: float) -> float:
    p = max(1e-9, min(1.0 - 1e-9, p))
    import math as _math
    return 10.0 * _math.log10(p / (1.0 - p))


def _beta_variance(alpha: float, beta: float) -> float:
    s = alpha + beta
    if s <= 0.0:
        return 0.0
    return (alpha * beta) / (s * s * (s + 1.0))


def _beta_credible_interval(alpha: float, beta: float, level: float = 0.95) -> tuple[float, float]:
    """Return a (lower, upper) equal-tailed credible interval for Beta(α,β).

    Plan T2.1: the Cognos port left posterior mean and variance on
    bayesian_confidence but not the uncertainty bounds the plan
    requested (scipy.stats.beta.interval(0.95, α, β)). Adding them
    lets callers see "mean 0.72, 95% CI [0.54, 0.87]" instead of only
    the point estimate.

    Falls back to a normal approximation μ ± 1.96·σ when scipy isn't
    available so the hook never hard-fails on environments that strip
    scipy. The approximation is tighter-than-exact at very small α+β
    and wider-than-exact near 0/1 — callers should treat small-n CIs
    as advisory.
    """
    if alpha <= 0.0 or beta <= 0.0:
        return (0.0, 1.0)
    try:
        from scipy.stats import beta as _beta_dist  # type: ignore
        lo, hi = _beta_dist.interval(level, alpha, beta)
        return (float(max(0.0, lo)), float(min(1.0, hi)))
    except Exception:
        import math as _math
        mean = alpha / (alpha + beta)
        var = _beta_variance(alpha, beta)
        sigma = _math.sqrt(max(var, 0.0))
        if level >= 0.99:
            z = 2.576
        elif level >= 0.95:
            z = 1.96
        elif level >= 0.9:
            z = 1.645
        else:
            z = 1.0
        return (max(0.0, mean - z * sigma), min(1.0, mean + z * sigma))


def _evidence_strength(likelihood_db: float) -> float:
    """Map evidence in decibels to a Beta-update strength.
    10db ≈ one observation (matches Cognos's α₀ = p·10 init scale).
    Floor at 0.05 prevents zero-weight evidence from being silently ignored."""
    return max(0.05, abs(float(likelihood_db)) / 10.0)


def create_hypothesis_set(session_id: str, task_context: str,
                          hypotheses: list[dict],
                          db_path: str = None) -> list[int]:
    """Create a set of competing hypotheses for Bayesian evaluation.
    Each hypothesis dict: {"name": str, "prior_db": float}.
    Returns list of hypothesis IDs.

    P1: Initialises α/β from the prior so subsequent update_hypothesis_evidence
    calls produce a proper Beta posterior whose variance decreases with
    repeated supporting evidence (Cognos probability.cpp:75-76)."""
    now = int(time.time() * 1000)
    ids = []
    with get_db(db_path) as conn:
        for h in hypotheses:
            prior_db = float(h.get("prior_db", 0.0))
            prior_p = _db_to_probability(prior_db)
            # Cognos init: alpha = max(1, p*10), beta = max(1, (1-p)*10)
            alpha0 = max(1.0, prior_p * 10.0)
            beta0 = max(1.0, (1.0 - prior_p) * 10.0)
            cursor = conn.execute(
                "INSERT INTO bayesian_hypotheses "
                "(session_id, task_context, hypothesis, prior_db, current_db, "
                " alpha, beta, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, task_context, h["name"],
                 prior_db, prior_db, alpha0, beta0, now)
            )
            ids.append(cursor.lastrowid)
    return ids


def update_hypothesis_evidence(hypothesis_id: int, evidence_desc: str,
                                likelihood_db: float,
                                db_path: str = None) -> dict:
    """Update a hypothesis with new evidence (in decibels).
    likelihood_db = 10 * log10(P(evidence|H) / P(evidence|not-H))
    Positive = supports hypothesis, negative = undermines it.

    P1 (2026-04-17, Cognos port): Also updates α/β so the caller can read
    posterior_variance and observation_count (α+β-prior_mass) from the result.
    Variance strictly decreases when consistent supporting evidence is added,
    even when current_db's increase saturates."""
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

        # Beta update: positive likelihood_db → α += strength, negative → β += strength
        # Defensively coalesce alpha/beta in case migration just ran on a row
        # written before the column existed (DEFAULT applies on read but not retroactively
        # in some sqlite versions).
        alpha = float(h.get("alpha") or 5.0)
        beta = float(h.get("beta") or 5.0)
        strength = _evidence_strength(likelihood_db)
        if likelihood_db >= 0.0:
            alpha += strength
        else:
            beta += strength

        new_p = alpha / (alpha + beta)
        variance = _beta_variance(alpha, beta)
        ci_lo, ci_hi = _beta_credible_interval(alpha, beta, 0.95)
        # Effective observation count above the Beta(5,5) baseline prior.
        # Surfaces "we've seen 10 confirmations" vs "we've seen 2".
        observation_count = max(0.0, (alpha + beta) - 10.0)

        conn.execute(
            "UPDATE bayesian_hypotheses "
            "SET current_db = ?, evidence_log = ?, alpha = ?, beta = ? "
            "WHERE id = ?",
            (new_db, json.dumps(evidence_log), alpha, beta, hypothesis_id)
        )
        return {
            "hypothesis": h["hypothesis"],
            "prior_db": h["prior_db"],
            "current_db": round(new_db, 2),
            "evidence_count": len(evidence_log),
            "level": "HIGH" if new_db > 10 else "MEDIUM" if new_db > 0 else "LOW",
            # P1 additions (Cognos parity):
            "alpha": round(alpha, 4),
            "beta": round(beta, 4),
            "posterior_probability": round(new_p, 4),
            "posterior_variance": round(variance, 6),
            "credible_interval_95": [round(ci_lo, 4), round(ci_hi, 4)],
            "observation_count": round(observation_count, 2),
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


def recall_procedure(query: str, db_path: str = None) -> list[dict]:
    """Look up compiled procedures by exact name, prefix match, or keyword search.
    Returns a list of matching patterns sorted by success_count."""
    # Exact name match
    patterns = get_compiled_patterns(db_path=db_path)
    exact = [p for p in patterns if p["pattern_name"] == query]
    if exact:
        return exact

    # Prefix match on first step
    prefix = find_matching_pattern(query, db_path=db_path)
    if prefix:
        return prefix

    # Keyword search: match query words against pattern_name AND steps content
    query_words = {w.lower() for w in query.split() if len(w) >= 3}
    if query_words:
        scored = []
        for p in patterns:
            name_words = {w.lower() for w in p["pattern_name"].replace("-", "_").split("_")}
            steps_text = (p.get("steps") or "").lower()
            name_overlap = len(query_words & name_words)
            steps_overlap = sum(1 for w in query_words if w in steps_text)
            total = name_overlap + steps_overlap * 0.5
            if total > 0:
                scored.append((total, p))
        scored.sort(key=lambda x: (-x[0], -x[1].get("success_count", 0)))
        if scored:
            return [s[1] for s in scored[:5]]

    return []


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
    mod = _get_embedding_mod()
    goal_emb = None
    if mod is not None:
        try:
            goal_emb = mod.embed_text(goal)
        except Exception:
            pass

    words = [w.lower() for w in goal.strip().split() if len(w) >= 3]

    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM impasse_log WHERE status = 'resolved' "
            "ORDER BY resolved_at DESC LIMIT 50"
        ).fetchall()

        if not rows:
            return []

        # Batch-embed all row texts once instead of per-row (avoids N model calls)
        scored = []
        if goal_emb is not None and mod is not None:
            texts = []
            for row in rows:
                m = dict(row)
                texts.append(f"{m.get('original_goal', '')} {m.get('stuck_description', '')}")
            try:
                model = mod.get_model()
                if model is not None:
                    import numpy as np
                    vecs = model.encode(texts, normalize_embeddings=True)
                    goal_vec = np.frombuffer(goal_emb, dtype=np.float32)
                    sims = vecs @ goal_vec
                    for i, row in enumerate(rows):
                        m = dict(row)
                        m["_score"] = float(sims[i])
                        scored.append(m)
                    scored.sort(key=lambda m: m["_score"], reverse=True)
                    return scored[:5]
            except Exception:
                pass  # Fall through to keyword matching

        for row in rows:
            m = dict(row)
            text = f"{m.get('original_goal', '')} {m.get('stuck_description', '')}"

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
                                 db_path: str = None, *,
                                 memory_type: str = None,
                                 cosine_floor: float = 0.82,
                                 new_embedding: bytes = None) -> list[dict]:
    """Find memories that may contradict the given content.

    Uses embedding similarity to find semantically related memories, then
    negation-polarity analysis to detect contradictions. Falls back to
    keyword overlap if embeddings unavailable.

    Gating controls (additive; defaults preserve backward compat for pure
    embedding-present callers that previously relied on the 0.3 soft filter):

    ``memory_type``
        When provided, restricts candidate retrieval to rows whose
        ``memory_type`` matches exactly. Use this from revise_belief so a
        ``semantic`` revise can never contract a ``procedural`` anti-pattern
        row via keyword overlap alone. Motivated by the 2026-04-19
        over-revision incident (10 false positives from 'test'/'memory'
        co-occurrence). See research/Memory_Audit_FirstRun_2026_04_19.md.

    ``cosine_floor``
        Minimum cosine similarity (default 0.82) that a candidate must clear
        before any lexical / negation-polarity scoring. Replaces the old
        0.3 soft-threshold + 0.3x score boost that let lexically-adjacent
        rows survive at ~0.4-0.65 cosine. Candidates without a
        ``_semantic_sim`` (embedding-less fallback path) are not subject to
        this floor; each such row is tagged ``cosine_gated=False`` so audits
        can detect un-gated runs.

    ``new_embedding``
        Pre-computed embedding for ``content``. If set, skips the embedder
        call. Primarily for tests and hot-path callers.
    """
    words = [w.lower() for w in content.strip().split() if len(w) >= 3]
    if not words:
        return []

    # Negation indicators that flip meaning. Used for two purposes:
    #  1) topic-word filtering (token-level, keep as-is).
    #  2) Polarity check via _has_negation() — uses word-boundary regex + positive-
    #     report exclusions to avoid the substring false-positives ("no" in "Cognos")
    #     that motivated P8. See module-level _NEGATION_WORDS for the full set used
    #     by _has_negation().
    negations = {"not", "no", "never", "without", "removed", "deleted",
                 "wrong", "incorrect", "false", "broken", "failed",
                 "unnecessary", "deprecated", "obsolete", "replaced"}

    content_lower = content.lower()
    # P8: word-boundary negation detection (was substring-match → false positives)
    content_has_negation = _has_negation(content)

    # Try embedding-based candidate retrieval
    content_emb = new_embedding
    mod = _get_embedding_mod()
    if content_emb is None and mod is not None:
        try:
            content_emb = mod.embed_text(content)
        except Exception:
            pass

    with get_db(db_path) as conn:
        if content_emb is not None:
            candidates = []

            # Tier 1: sqlite-vec KNN (single C-native query)
            if _sqlite_vec_available:
                try:
                    sql = (
                        "SELECT v.rowid, v.distance, m.* FROM vec_memory v "
                        "JOIN structured_memory m ON v.rowid = m.id "
                        "WHERE v.embedding MATCH ? AND k = 50"
                    )
                    params_vec: list = [content_emb]
                    if memory_type:
                        sql += " AND m.memory_type = ?"
                        params_vec.append(memory_type)
                    vec_rows = conn.execute(sql, params_vec).fetchall()
                    for row in vec_rows:
                        m = dict(row)
                        m.pop("embedding", None)
                        sim = 1.0 - m.pop("distance", 1.0)
                        if sim > 0.3 and m.get("epistemic_status") != "disproven":
                            m["_semantic_sim"] = round(sim, 4)
                            candidates.append(m)
                    candidates = candidates[:20]
                except sqlite3.OperationalError:
                    candidates = []  # Fall through to batch cosine

            # Tier 2: Batch numpy cosine
            if not candidates:
                sql = (
                    "SELECT * FROM structured_memory "
                    "WHERE embedding IS NOT NULL AND epistemic_status != 'disproven'"
                )
                params_bc: list = []
                if memory_type:
                    sql += " AND memory_type = ?"
                    params_bc.append(memory_type)
                sql += " ORDER BY last_accessed DESC LIMIT 500"
                rows = conn.execute(sql, params_bc).fetchall()
                mem_dicts = []
                emb_bytes_list = []
                for row in rows:
                    m = dict(row)
                    emb = m.pop("embedding", None)
                    if emb:
                        mem_dicts.append(m)
                        emb_bytes_list.append(emb)
                if emb_bytes_list:
                    sims = mod.batch_cosine_similarity(content_emb, emb_bytes_list)
                    for m, sim in zip(mem_dicts, sims):
                        if sim > 0.3:
                            m["_semantic_sim"] = float(sim)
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
            sql = (
                f"SELECT * FROM structured_memory WHERE ({where}) "
                f"AND epistemic_status != 'disproven'"
            )
            if memory_type:
                sql += " AND memory_type = ?"
                params.append(memory_type)
            sql += " ORDER BY confidence DESC LIMIT 20"
            rows = conn.execute(sql, params).fetchall()
            candidates = [dict(r) for r in rows]
            for c in candidates:
                c.pop("embedding", None)

        # Cosine-similarity floor (2026-04-19 mitigation):
        # Drop candidates below cosine_floor BEFORE any lexical / negation-polarity
        # scoring runs. This replaces the old 0.3 soft-threshold + 0.3x score
        # boost that allowed lexically-adjacent rows (shared 'test'/'memory' tokens
        # at ~0.45 cosine) to be surfaced as contradictions. Candidates without a
        # cosine score (embedding-less fallback path) pass through the floor gate
        # but are tagged so audits/tests can see the detector ran un-gated.
        gated_candidates = []
        for m in candidates:
            if "_semantic_sim" in m:
                if m["_semantic_sim"] >= cosine_floor:
                    m["cosine_gated"] = True
                    gated_candidates.append(m)
                # else: below floor -> drop silently
            else:
                m["cosine_gated"] = False
                gated_candidates.append(m)
        candidates = gated_candidates

        # Negation polarity analysis on gated candidates
        contradictions = []
        for m in candidates:
            m_content_raw = m.get("content", "")
            m_content = m_content_raw.lower()
            # P8: word-boundary negation detection (was substring-match → false positives)
            m_has_negation = _has_negation(m_content_raw)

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
    if batch_size is None or batch_size < 1:
        batch_size = 50
    mod = _get_embedding_mod()
    if mod is None:
        return {"error": "embedding_utils module not found"}
    if not mod.embedding_available():
        return {"error": "sentence-transformers not installed. Run: pip install sentence-transformers numpy"}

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
                    emb = mod.embed_text(text)
                    if emb is not None:
                        conn.execute(
                            "UPDATE structured_memory SET embedding = ? WHERE id = ?",
                            (emb, row["id"])
                        )
                        # Sync vec_memory index
                        if _sqlite_vec_available:
                            try:
                                conn.execute(
                                    "INSERT OR REPLACE INTO vec_memory(rowid, embedding) "
                                    "VALUES (?, ?)",
                                    (row["id"], emb)
                                )
                            except sqlite3.OperationalError:
                                pass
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

    # Step 1: Find contradicting memories (contraction candidates).
    # Pass memory_type so the type-scope filter is engaged by default (2026-04-19
    # mitigation). See research/Memory_Audit_FirstRun_2026_04_19.md for context.
    contradictions = find_contradicting_memories(
        new_content, keywords, db_path, memory_type=memory_type
    )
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
    These are candidates for new associative edges.

    Optimized: precomputes keyword sets once, batch-fetches existing edges
    into a set (1 query instead of O(n^2) queries)."""
    with get_db(db_path) as conn:
        # Get memories with keywords
        rows = conn.execute(
            "SELECT id, title, keywords, memory_type FROM structured_memory "
            "WHERE keywords IS NOT NULL AND keywords != '' "
            "AND epistemic_status NOT IN ('disproven', 'superseded') "
            "ORDER BY last_accessed DESC LIMIT 100"
        ).fetchall()

        memories = [dict(r) for r in rows]
        if len(memories) < 2:
            return []

        # Precompute keyword sets ONCE per memory (was recomputed O(n) times per memory)
        kw_map = {}
        for m in memories:
            kw_map[m["id"]] = set(
                w.lower().strip() for w in (m.get("keywords") or "").split(",") if w.strip()
            )

        # Batch-fetch ALL existing edges into a set (1 query instead of O(n^2))
        mem_id_list = [m["id"] for m in memories]
        placeholders = ",".join("?" for _ in mem_id_list)
        edge_rows = conn.execute(
            f"SELECT source_id, target_id FROM memory_edges "
            f"WHERE source_id IN ({placeholders}) AND target_id IN ({placeholders})",
            mem_id_list + mem_id_list
        ).fetchall()
        existing_edges = set()
        for e in edge_rows:
            existing_edges.add((min(e["source_id"], e["target_id"]),
                                max(e["source_id"], e["target_id"])))

        # Find keyword overlap — Jaccard threshold + edge cap
        candidates = []
        for i, m1 in enumerate(memories):
            kw1 = kw_map[m1["id"]]
            if not kw1:
                continue
            for m2 in memories[i+1:]:
                kw2 = kw_map[m2["id"]]
                if not kw2:
                    continue
                shared = kw1 & kw2
                jaccard = len(shared) / max(len(kw1 | kw2), 1)
                if jaccard >= 0.22:
                    pair = (min(m1["id"], m2["id"]), max(m1["id"], m2["id"]))
                    if pair not in existing_edges:
                        candidates.append({
                            "memory_1": {"id": m1["id"], "title": m1["title"]},
                            "memory_2": {"id": m2["id"], "title": m2["title"]},
                            "shared_keywords": list(shared),
                            "overlap_score": jaccard,
                        })

        candidates.sort(key=lambda c: c["overlap_score"], reverse=True)
        return candidates[:5]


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


# ── Cross-Instance Memory Sharing ──────────────────────────────────────

# Instance DB schema: lightweight version of structured_memory + edges
INSTANCE_SCHEMA = """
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
    source TEXT DEFAULT 'auto',
    visibility TEXT DEFAULT 'private',
    shared_global_id INTEGER,
    epistemic_status TEXT DEFAULT 'believed',
    strength REAL DEFAULT 30.0,
    embedding BLOB
);
CREATE INDEX IF NOT EXISTS idx_memory_type ON structured_memory(memory_type);
CREATE INDEX IF NOT EXISTS idx_memory_keywords ON structured_memory(keywords);
CREATE INDEX IF NOT EXISTS idx_memory_project ON structured_memory(project_scope);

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
"""


def _visibility_filter(instance_id: str = None) -> str:
    """Build SQL WHERE clause for visibility-based access control.
    Private memories visible only to their owning instance."""
    if instance_id:
        return (f"(visibility IS NULL OR visibility != 'private' "
                f"OR instance_id = '{instance_id}' OR instance_id IS NULL)")
    return "(visibility IS NULL OR visibility != 'private' OR instance_id IS NULL)"


def get_instance_db_path(instance_id: str) -> str:
    """Get the database path for a specific instance's private memories."""
    os.makedirs(INSTANCE_DB_DIR, exist_ok=True)
    # Sanitize instance_id for filename safety
    safe_id = "".join(c for c in instance_id if c.isalnum() or c in "-_")
    return os.path.join(INSTANCE_DB_DIR, f"wizard_instance_{safe_id}.db")


@contextmanager
def get_instance_db(instance_id: str):
    """Context manager for instance-scoped database connections."""
    db_path = get_instance_db_path(instance_id)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_instance_db(instance_id: str):
    """Initialize an instance's private memory database."""
    with get_instance_db(instance_id) as conn:
        conn.executescript(INSTANCE_SCHEMA)


def save_memory_private(instance_id: str, memory_type: str, title: str,
                        content: str, category: str = None,
                        keywords: str = None, confidence: float = 0.8,
                        project_scope: str = None,
                        source: str = "auto") -> int:
    """Save a memory to an instance's private database. Returns memory ID."""
    init_instance_db(instance_id)
    now = int(time.time() * 1000)

    emb = None
    mod = _get_embedding_mod()
    if mod is not None:
        try:
            emb = mod.embed_text(f"{title}. {content}")
        except Exception:
            pass

    with get_instance_db(instance_id) as conn:
        cursor = conn.execute(
            "INSERT INTO structured_memory "
            "(memory_type, category, title, content, keywords, confidence, "
            "created_at, last_accessed, project_scope, source, visibility, embedding) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'private', ?)",
            (memory_type, category, title, content, keywords, confidence,
             now, now, project_scope, source, emb)
        )
        return cursor.lastrowid


def recall_instance_memories(instance_id: str, query: str = None,
                             memory_type: str = None, category: str = None,
                             project_scope: str = None,
                             max_results: int = 10) -> list[dict]:
    """Recall memories from an instance's private database only."""
    import math
    instance_db_path = get_instance_db_path(instance_id)
    if not os.path.exists(instance_db_path):
        return []

    with get_instance_db(instance_id) as conn:
        now = int(time.time() * 1000)
        day_ms = 86400000
        conditions = ["epistemic_status NOT IN ('disproven', 'superseded')"]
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
            words = [w.lower() for w in query.strip().split() if len(w) >= 2]
            if words:
                word_conds = []
                for word in words:
                    pattern = f"%{word}%"
                    word_conds.append(
                        "(LOWER(title) LIKE ? OR LOWER(content) LIKE ? "
                        "OR LOWER(keywords) LIKE ?)")
                    params.extend([pattern, pattern, pattern])
                conditions.append(f"({' OR '.join(word_conds)})")

        where = " AND ".join(conditions) if conditions else "1=1"
        rows = conn.execute(
            f"SELECT * FROM structured_memory WHERE {where} "
            f"ORDER BY last_accessed DESC LIMIT ?",
            params + [max_results * 3]
        ).fetchall()

        results = []
        query_words = ([w.lower() for w in query.strip().split() if len(w) >= 2]
                       if query else [])
        for row in rows:
            m = dict(row)
            m.pop("embedding", None)
            freshness = _freshness_score(m, now, day_ms)
            if query_words:
                searchable = (f"{m.get('title', '')} {m.get('content', '')} "
                              f"{m.get('keywords', '')}").lower()
                kw_score = sum(1 for w in query_words if w in searchable) / max(len(query_words), 1)
            else:
                kw_score = 0.5
            m["_score"] = round(
                kw_score * 0.6 + m.get("confidence", 0.5) * 0.2 + freshness * 0.2, 4)
            m["_source"] = f"instance:{instance_id}"
            m["_visibility"] = "private"
            results.append(m)

        results.sort(key=lambda m: m["_score"], reverse=True)
        return results[:max_results]


def recall_memories_scoped(instance_id: str = None, query: str = None,
                           memory_type: str = None, category: str = None,
                           project_scope: str = None, max_results: int = 10,
                           db_path: str = None) -> list[dict]:
    """Recall memories with cross-instance visibility scoping.

    Merges results from:
    1. Instance's private DB (if instance_id given)
    2. Shared DB (global + project-scoped memories, respecting visibility)

    Returns combined results sorted by relevance."""
    results = []
    seen_titles = set()

    # 1. Query instance's private memories
    if instance_id:
        private_results = recall_instance_memories(
            instance_id, query, memory_type, category,
            project_scope, max_results)
        for m in private_results:
            seen_titles.add(m.get("title", "").lower())
            results.append(m)

    # 2. Query shared DB (global + project memories)
    shared_results = recall_memories(
        query=query, memory_type=memory_type, category=category,
        project_scope=project_scope, max_results=max_results,
        db_path=db_path)

    for m in shared_results:
        # Skip private memories belonging to OTHER instances
        vis = m.get("visibility", "global")
        owner = m.get("instance_id")
        if vis == "private" and owner and owner != instance_id:
            continue
        m["_source"] = "shared"
        m["_visibility"] = vis or "global"
        # Deduplicate by title
        title_lower = m.get("title", "").lower()
        if title_lower not in seen_titles:
            seen_titles.add(title_lower)
            results.append(m)

    results.sort(key=lambda m: m.get("_score", m.get("confidence", 0.5)),
                 reverse=True)
    return results[:max_results]


def share_memory_to_global(instance_id: str, memory_id: int,
                           visibility: str = "global",
                           db_path: str = None) -> dict:
    """Copy a private memory from an instance DB to the shared global DB.
    Returns the new global memory ID and broadcast info."""
    instance_db_path = get_instance_db_path(instance_id)
    if not os.path.exists(instance_db_path):
        return {"error": f"No instance DB found for {instance_id}"}

    # Read from instance DB
    with get_instance_db(instance_id) as conn:
        row = conn.execute(
            "SELECT * FROM structured_memory WHERE id = ?", (memory_id,)
        ).fetchone()
        if not row:
            return {"error": f"Memory {memory_id} not found in instance {instance_id}"}
        mem = dict(row)

    # Check if already shared
    if mem.get("shared_global_id"):
        return {"status": "already_shared",
                "global_memory_id": mem["shared_global_id"]}

    # Save to shared DB with provenance
    global_id = save_memory(
        memory_type=mem["memory_type"],
        title=mem["title"],
        content=mem["content"],
        category=mem.get("category"),
        keywords=mem.get("keywords"),
        confidence=mem.get("confidence", 0.8),
        project_scope=mem.get("project_scope"),
        source=f"shared_from:{instance_id}",
        instance_id=instance_id,
        visibility=visibility,
        db_path=db_path
    )

    # Mark as shared in instance DB
    with get_instance_db(instance_id) as conn:
        conn.execute(
            "UPDATE structured_memory SET shared_global_id = ? WHERE id = ?",
            (global_id, memory_id)
        )

    # Auto-broadcast to other instances
    bcast_id = broadcast_memory(
        source_instance_id=instance_id,
        memory_id=global_id,
        broadcast_type="shared",
        message=f"Memory '{mem['title']}' shared as {visibility}",
        db_path=db_path
    )

    return {
        "status": "ok",
        "instance_memory_id": memory_id,
        "global_memory_id": global_id,
        "visibility": visibility,
        "broadcast_id": bcast_id,
    }


def broadcast_memory(source_instance_id: str, memory_id: int,
                     broadcast_type: str = "shared",
                     message: str = "", target_instance_id: str = None,
                     db_path: str = None) -> int:
    """Create a broadcast notification for other instances.
    target_instance_id=None means broadcast to ALL instances."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO memory_broadcasts "
            "(memory_id, source_instance_id, target_instance_id, "
            "broadcast_type, message, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (memory_id, source_instance_id, target_instance_id,
             broadcast_type, message, now)
        )
        return cursor.lastrowid


def receive_broadcasts(instance_id: str, since_ms: int = None,
                       mark_delivered: bool = True,
                       db_path: str = None) -> list[dict]:
    """Poll for broadcast notifications targeted at this instance.
    Returns unread broadcasts (global or specifically targeted)."""
    with get_db(db_path) as conn:
        conditions = [
            "b.status = 'pending'",
            "(b.target_instance_id IS NULL OR b.target_instance_id = ?)",
            "b.source_instance_id != ?",
        ]
        params = [instance_id, instance_id]

        if since_ms:
            conditions.append("b.created_at > ?")
            params.append(since_ms)

        where = " AND ".join(conditions)
        rows = conn.execute(
            f"SELECT b.*, m.title AS memory_title, m.memory_type, "
            f"m.content AS memory_content, m.project_scope "
            f"FROM memory_broadcasts b "
            f"LEFT JOIN structured_memory m ON b.memory_id = m.id "
            f"WHERE {where} ORDER BY b.created_at ASC",
            params
        ).fetchall()

        results = [dict(r) for r in rows]

        if mark_delivered and results:
            now = int(time.time() * 1000)
            ids = [r["id"] for r in results]
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE memory_broadcasts SET status = 'delivered', "
                f"delivered_at = ? WHERE id IN ({placeholders})",
                [now] + ids
            )

        return results


def instance_memory_stats(instance_id: str, db_path: str = None) -> dict:
    """Get memory statistics for a specific instance (private + shared)."""
    stats = {"instance_id": instance_id, "private": {}, "shared": {}}

    # Private DB stats
    instance_db_path = get_instance_db_path(instance_id)
    if os.path.exists(instance_db_path):
        with get_instance_db(instance_id) as conn:
            total = conn.execute(
                "SELECT COUNT(*) AS count FROM structured_memory"
            ).fetchone()
            by_type = conn.execute(
                "SELECT memory_type, COUNT(*) AS count "
                "FROM structured_memory GROUP BY memory_type"
            ).fetchall()
            shared_count = conn.execute(
                "SELECT COUNT(*) AS count FROM structured_memory "
                "WHERE shared_global_id IS NOT NULL"
            ).fetchone()
            stats["private"] = {
                "total": total["count"],
                "by_type": {r["memory_type"]: r["count"] for r in by_type},
                "already_shared": shared_count["count"],
            }
    else:
        stats["private"] = {"total": 0, "note": "No instance DB exists yet"}

    # Shared DB stats (memories owned by this instance)
    with get_db(db_path) as conn:
        owned = conn.execute(
            "SELECT COUNT(*) AS count FROM structured_memory "
            "WHERE instance_id = ?",
            (instance_id,)
        ).fetchone()
        by_vis = conn.execute(
            "SELECT visibility, COUNT(*) AS count FROM structured_memory "
            "WHERE instance_id = ? GROUP BY visibility",
            (instance_id,)
        ).fetchall()
        pending = conn.execute(
            "SELECT COUNT(*) AS count FROM memory_broadcasts "
            "WHERE (target_instance_id IS NULL OR target_instance_id = ?) "
            "AND source_instance_id != ? AND status = 'pending'",
            (instance_id, instance_id)
        ).fetchone()
        stats["shared"] = {
            "owned_in_global": owned["count"],
            "by_visibility": {(r["visibility"] or "global"): r["count"]
                              for r in by_vis},
            "pending_broadcasts": pending["count"],
        }

    return stats


def list_instance_dbs() -> list[dict]:
    """List all instance databases and their memory counts."""
    if not os.path.exists(INSTANCE_DB_DIR):
        return []
    results = []
    for fname in os.listdir(INSTANCE_DB_DIR):
        if fname.startswith("wizard_instance_") and fname.endswith(".db"):
            inst_id = fname[len("wizard_instance_"):-len(".db")]
            db_path = os.path.join(INSTANCE_DB_DIR, fname)
            try:
                conn = sqlite3.connect(db_path, timeout=5)
                conn.row_factory = sqlite3.Row
                total = conn.execute(
                    "SELECT COUNT(*) AS count FROM structured_memory"
                ).fetchone()
                conn.close()
                results.append({
                    "instance_id": inst_id,
                    "db_path": db_path,
                    "memory_count": total["count"],
                    "size_kb": round(os.path.getsize(db_path) / 1024, 1),
                })
            except Exception:
                results.append({
                    "instance_id": inst_id,
                    "db_path": db_path,
                    "error": "Could not read DB",
                })
    return results


# ── Agent Teams: Coordinated Multi-Instance Work ───────────────────────

def create_team(name: str, task: str, overseer_instance_id: str = "wizard-main",
                parent_team_id: str = None, db_path: str = None) -> str:
    """Create a new agent team. Returns team ID.
    parent_team_id: for sub-teams (manager→workers), set to the parent team's ID."""
    team_id = str(uuid.uuid4())[:8]
    now = int(time.time() * 1000)

    # Calculate depth from parent
    depth = 0
    if parent_team_id:
        with get_db(db_path) as conn:
            row = conn.execute(
                "SELECT depth FROM agent_teams WHERE id = ?", (parent_team_id,)
            ).fetchone()
            if row:
                depth = (row["depth"] or 0) + 1

    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO agent_teams "
            "(id, name, task, status, overseer_instance_id, parent_team_id, depth, created_at) "
            "VALUES (?, ?, ?, 'forming', ?, ?, ?, ?)",
            (team_id, name, task, overseer_instance_id, parent_team_id, depth, now)
        )
    return team_id


def add_team_member(team_id: str, instance_id: str, role: str = "worker",
                    subtask: str = None, db_path: str = None):
    """Add a member to a team."""
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO team_members "
            "(team_id, instance_id, role, subtask, status, last_checked, waiting_on_type, waiting_on_target, dependency_note) "
            "VALUES (?, ?, ?, ?, 'assigned', ?, NULL, NULL, NULL)",
            (team_id, instance_id, role, subtask, int(time.time() * 1000))
        )


def remove_team_member(team_id: str, instance_id: str, db_path: str = None):
    """Remove a member from a team."""
    with get_db(db_path) as conn:
        conn.execute(
            "DELETE FROM team_members WHERE team_id = ? AND instance_id = ?",
            (team_id, instance_id)
        )
        conn.execute(
            "DELETE FROM team_beliefs WHERE team_id = ? AND instance_id = ?",
            (team_id, instance_id)
        )
        conn.execute(
            "DELETE FROM team_dependencies WHERE team_id = ? AND (source_instance_id = ? OR target_instance_id = ?)",
            (team_id, instance_id, instance_id)
        )


def update_team_member(team_id: str, instance_id: str,
                       db_path: str = None, **kwargs):
    """Update a team member's status, progress, subtask, or last_checked."""
    allowed = {
        "status", "progress", "subtask", "last_checked",
        "waiting_on_type", "waiting_on_target", "dependency_note",
    }
    updates = {k: v for k, v in kwargs.items() if k in allowed}
    if not updates:
        return
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = list(updates.values()) + [team_id, instance_id]
    with get_db(db_path) as conn:
        conn.execute(
            f"UPDATE team_members SET {set_clause} "
            f"WHERE team_id = ? AND instance_id = ?", values)


def replace_team_member_instance(team_id: str, old_instance_id: str,
                                 new_instance_id: str, db_path: str = None,
                                 **kwargs):
    """Move a member row to a new instance after restart."""
    allowed = {
        "status", "progress", "subtask", "last_checked",
        "waiting_on_type", "waiting_on_target", "dependency_note",
    }
    updates = {k: v for k, v in kwargs.items() if k in allowed}
    updates["instance_id"] = new_instance_id
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = list(updates.values()) + [team_id, old_instance_id]
    with get_db(db_path) as conn:
        conn.execute(
            f"UPDATE team_members SET {set_clause} "
            f"WHERE team_id = ? AND instance_id = ?",
            values
        )
        conn.execute(
            "UPDATE team_beliefs SET instance_id = ?, updated_at = ? "
            "WHERE team_id = ? AND instance_id = ?",
            (new_instance_id, int(time.time() * 1000), team_id, old_instance_id)
        )
        conn.execute(
            "UPDATE team_dependencies SET source_instance_id = ?, updated_at = ? "
            "WHERE team_id = ? AND source_instance_id = ?",
            (new_instance_id, int(time.time() * 1000), team_id, old_instance_id)
        )
        conn.execute(
            "UPDATE team_dependencies SET target_instance_id = ?, updated_at = ? "
            "WHERE team_id = ? AND target_instance_id = ?",
            (new_instance_id, int(time.time() * 1000), team_id, old_instance_id)
        )


def set_team_belief(team_id: str, instance_id: str, belief_summary: str,
                    current_focus: str = None, believed_state: str = None,
                    blocker: str = None, next_step: str = None,
                    confidence: float = 0.5, source: str = "wizard-sync",
                    preserve_manual: bool = False,
                    db_path: str = None):
    """Insert or update a worker belief card for a team."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM team_beliefs WHERE team_id = ? AND instance_id = ?",
            (team_id, instance_id)
        ).fetchone()
        if existing and preserve_manual and (existing["source"] or "").startswith("manual"):
            return
        conn.execute(
            "INSERT INTO team_beliefs "
            "(team_id, instance_id, belief_summary, current_focus, believed_state, blocker, next_step, confidence, source, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(team_id, instance_id) DO UPDATE SET "
            "belief_summary=excluded.belief_summary, current_focus=excluded.current_focus, "
            "believed_state=excluded.believed_state, blocker=excluded.blocker, next_step=excluded.next_step, "
            "confidence=excluded.confidence, source=excluded.source, updated_at=excluded.updated_at",
            (
                team_id,
                instance_id,
                belief_summary,
                current_focus,
                believed_state,
                blocker,
                next_step,
                float(confidence),
                source,
                now,
            )
        )


def list_team_beliefs(team_id: str, instance_id: str = None,
                      db_path: str = None) -> list[dict]:
    """List belief cards for a team."""
    values = [team_id]
    where = "WHERE team_id = ?"
    if instance_id:
        where += " AND instance_id = ?"
        values.append(instance_id)
    with get_db(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM team_beliefs {where} ORDER BY updated_at DESC",
            values
        ).fetchall()
        return [dict(row) for row in rows]


def replace_team_dependencies(team_id: str, source_instance_id: str,
                              dependencies: list[dict], source: str = "wizard-sync",
                              db_path: str = None):
    """Replace derived dependencies for a worker while preserving other sources."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "DELETE FROM team_dependencies WHERE team_id = ? AND source_instance_id = ? AND source = ?",
            (team_id, source_instance_id, source)
        )
        for dep in dependencies:
            conn.execute(
                "INSERT INTO team_dependencies "
                "(team_id, source_instance_id, target_instance_id, dependency_kind, dependency_label, blocking, status, source, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    team_id,
                    source_instance_id,
                    dep.get("target_instance_id"),
                    dep.get("dependency_kind", "worker"),
                    dep.get("dependency_label") or dep.get("target_instance_id") or dep.get("dependency_kind", "worker"),
                    1 if dep.get("blocking", True) else 0,
                    dep.get("status", "active"),
                    source,
                    now,
                )
            )


def set_team_dependency(team_id: str, source_instance_id: str,
                        dependency_label: str, dependency_kind: str = "worker",
                        target_instance_id: str = None, blocking: bool = True,
                        status: str = "active", source: str = "manual",
                        db_path: str = None):
    """Append a single dependency edge for a team member."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO team_dependencies "
            "(team_id, source_instance_id, target_instance_id, dependency_kind, dependency_label, blocking, status, source, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                team_id,
                source_instance_id,
                target_instance_id,
                dependency_kind,
                dependency_label,
                1 if blocking else 0,
                status,
                source,
                now,
            )
        )


def list_team_dependencies(team_id: str, source_instance_id: str = None,
                           target_instance_id: str = None,
                           include_resolved: bool = False,
                           db_path: str = None) -> list[dict]:
    """List dependency edges for a team."""
    clauses = ["team_id = ?"]
    values = [team_id]
    if source_instance_id:
        clauses.append("source_instance_id = ?")
        values.append(source_instance_id)
    if target_instance_id:
        clauses.append("target_instance_id = ?")
        values.append(target_instance_id)
    if not include_resolved:
        clauses.append("status != 'resolved'")
    with get_db(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM team_dependencies WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, id DESC",
            values
        ).fetchall()
        return [dict(row) for row in rows]


def prune_team_coordination(team_id: str, valid_instance_ids: list[str],
                            db_path: str = None):
    """Delete belief/dependency rows that no longer belong to active team members."""
    if not valid_instance_ids:
        with get_db(db_path) as conn:
            conn.execute("DELETE FROM team_beliefs WHERE team_id = ?", (team_id,))
            conn.execute("DELETE FROM team_dependencies WHERE team_id = ?", (team_id,))
        return

    placeholders = ",".join("?" for _ in valid_instance_ids)
    values = [team_id] + valid_instance_ids
    with get_db(db_path) as conn:
        conn.execute(
            f"DELETE FROM team_beliefs WHERE team_id = ? AND instance_id NOT IN ({placeholders})",
            values
        )
        conn.execute(
            f"DELETE FROM team_dependencies WHERE team_id = ? "
            f"AND source_instance_id NOT IN ({placeholders}) "
            f"AND (target_instance_id IS NULL OR target_instance_id NOT IN ({placeholders}))",
            values + valid_instance_ids
        )


def get_team(team_id: str, db_path: str = None) -> Optional[dict]:
    """Get team with all members."""
    with get_db(db_path) as conn:
        team = conn.execute(
            "SELECT * FROM agent_teams WHERE id = ?", (team_id,)
        ).fetchone()
        if not team:
            return None
        result = dict(team)
        members = conn.execute(
            "SELECT * FROM team_members WHERE team_id = ? ORDER BY role, instance_id",
            (team_id,)
        ).fetchall()
        result["members"] = [dict(m) for m in members]
        result["beliefs"] = list_team_beliefs(team_id, db_path=db_path)
        result["dependencies"] = list_team_dependencies(team_id, db_path=db_path)
        return result


def list_active_teams(db_path: str = None) -> list[dict]:
    """List all non-completed teams."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT t.*, COUNT(m.id) AS member_count "
            "FROM agent_teams t LEFT JOIN team_members m ON t.id = m.team_id "
            "WHERE t.status NOT IN ('completed', 'cancelled') "
            "GROUP BY t.id ORDER BY t.created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_active_team_trees(db_path: str = None) -> list[dict]:
    """Return full trees for active root teams."""
    result = []
    for team in list_active_teams(db_path):
        if team.get("parent_team_id"):
            continue
        tree = get_team_tree(team["id"], db_path)
        if tree:
            result.append(tree)
    return result


def get_extension_snapshot(db_path: str = None) -> dict:
    """Return a compact snapshot for the VS Code extension.

    Only returns teams and their members.  Solo instances (old sessions,
    Welcome windows, etc.) are excluded — the sidebar only shows agents
    that belong to an active team.
    """
    teams = get_active_team_trees(db_path)

    # Only include instances that belong to active teams
    team_instance_ids: set[str] = set()
    def _collect(tree: dict):
        for m in tree.get("members", []):
            iid = m.get("instance_id") or m.get("id")
            if iid:
                team_instance_ids.add(iid)
        for sub in tree.get("sub_teams", []):
            _collect(sub)
    for t in teams:
        _collect(t)

    all_instances = list_instances(db_path) if team_instance_ids else []
    team_instances = [
        inst for inst in all_instances
        if inst.get("id") in team_instance_ids
    ]

    return {
        "teams": teams,
        "instances": team_instances,
        "events": list_team_events(limit=50, include_details=True, db_path=db_path),
    }


def update_team_status(team_id: str, status: str, result_summary: str = None,
                       db_path: str = None):
    """Update team status. Valid: forming, active, merging, completed, cancelled."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        updates = {"status": status}
        if status == "active":
            updates["started_at"] = now
        elif status in ("completed", "cancelled"):
            updates["completed_at"] = now
        if result_summary is not None:
            updates["result_summary"] = result_summary
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [team_id]
        conn.execute(f"UPDATE agent_teams SET {set_clause} WHERE id = ?", values)


def set_team_context(team_id: str, key: str, value: str,
                     priority: str = "normal", source_instance_id: str = None,
                     db_path: str = None):
    """Set or update a team context entry (overseer's shared state)."""
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "INSERT INTO team_context (team_id, key, value, priority, "
            "source_instance_id, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(team_id, key) DO UPDATE SET "
            "value=excluded.value, priority=excluded.priority, "
            "source_instance_id=excluded.source_instance_id, updated_at=excluded.updated_at",
            (team_id, key, value, priority, source_instance_id, now)
        )


def get_team_context(team_id: str, priority: str = None,
                     db_path: str = None) -> list[dict]:
    """Get all context entries for a team, optionally filtered by priority."""
    with get_db(db_path) as conn:
        if priority:
            rows = conn.execute(
                "SELECT * FROM team_context WHERE team_id = ? AND priority = ? "
                "ORDER BY updated_at DESC",
                (team_id, priority)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM team_context WHERE team_id = ? "
                "ORDER BY CASE priority "
                "  WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
                "  WHEN 'normal' THEN 2 WHEN 'low' THEN 3 END, "
                "updated_at DESC",
                (team_id,)
            ).fetchall()
        return [dict(r) for r in rows]


def delete_team_context(team_id: str, key: str, db_path: str = None):
    """Remove a context entry."""
    with get_db(db_path) as conn:
        conn.execute(
            "DELETE FROM team_context WHERE team_id = ? AND key = ?",
            (team_id, key)
        )


def append_team_event(team_id: str, event_type: str, summary: str,
                      severity: str = "info", source: str = "wizard-recovery",
                      details_json=None, confidence: float = 0.5,
                      auto_applied: bool = False,
                      instance_id: str = None, db_path: str = None) -> int:
    """Append a recovery/coordination event for a team."""
    now = int(time.time() * 1000)
    if details_json is None:
        details_text = None
    elif isinstance(details_json, str):
        details_text = details_json
    else:
        details_text = json.dumps(details_json, ensure_ascii=True)
    # Cap details_json at 10 KB to prevent DB bloat (966 MB incident 2026-04-16)
    if details_text and len(details_text) > 10240:
        details_text = details_text[:10240] + "... [truncated]"
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO team_events "
            "(team_id, instance_id, event_type, severity, source, summary, details_json, confidence, auto_applied, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                team_id,
                instance_id,
                event_type,
                severity,
                source,
                summary,
                details_text,
                float(confidence),
                1 if auto_applied else 0,
                now,
            )
        )
        return cursor.lastrowid


def list_team_events(team_id: str = None, instance_id: str = None,
                     limit: int = 50, db_path: str = None,
                     include_details: bool = False) -> list[dict]:
    """List team events, newest first.

    By default excludes the potentially huge details_json column.
    Pass include_details=True to fetch and parse it.
    """
    safe_limit = max(1, int(limit))
    clauses = []
    values = []
    if team_id:
        clauses.append("team_id = ?")
        values.append(team_id)
    if instance_id:
        clauses.append("instance_id = ?")
        values.append(instance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    values.append(safe_limit)
    columns = "*" if include_details else (
        "id, team_id, instance_id, event_type, severity, source, "
        "summary, confidence, auto_applied, created_at"
    )
    with get_db(db_path) as conn:
        rows = conn.execute(
            f"SELECT {columns} FROM team_events {where} ORDER BY created_at DESC LIMIT ?",
            values
        ).fetchall()
        result = []
        for row in rows:
            event = dict(row)
            if include_details and event.get("details_json"):
                try:
                    event["details"] = json.loads(event["details_json"])
                except (TypeError, json.JSONDecodeError):
                    event["details"] = event["details_json"]
            else:
                event["details"] = None
            result.append(event)
        return result


def get_team_for_instance(instance_id: str, db_path: str = None) -> Optional[dict]:
    """Find the active team an instance belongs to (if any)."""
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT t.* FROM agent_teams t "
            "JOIN team_members m ON t.id = m.team_id "
            "WHERE m.instance_id = ? AND t.status IN ('forming', 'active', 'merging') "
            "ORDER BY t.created_at DESC LIMIT 1",
            (instance_id,)
        ).fetchone()
        if not row:
            return None
        team = dict(row)
        members = conn.execute(
            "SELECT * FROM team_members WHERE team_id = ?", (team["id"],)
        ).fetchall()
        team["members"] = [dict(m) for m in members]
        team["beliefs"] = list_team_beliefs(team["id"], db_path=db_path)
        team["dependencies"] = list_team_dependencies(team["id"], db_path=db_path)
        return team


def build_resume_packet(team_id: str, instance_id: str, db_path: str = None) -> Optional[dict]:
    """Build a compact resume packet for restart/replacement workers."""
    team = get_team(team_id, db_path)
    if not team:
        return None

    member = next((m for m in team.get("members", []) if m["instance_id"] == instance_id), None)
    if not member:
        return None

    instance = get_instance(instance_id, db_path) or {}
    latest_snapshot = get_latest_snapshot(instance_id, db_path)
    recent_snapshots = list_recent_snapshots(instance_id, limit=3, db_path=db_path)
    context = get_team_context(team_id, db_path=db_path)
    events = list_team_events(team_id=team_id, instance_id=instance_id, limit=5, db_path=db_path)
    beliefs = list_team_beliefs(team_id, instance_id=instance_id, db_path=db_path)
    dependencies = list_team_dependencies(team_id, source_instance_id=instance_id, db_path=db_path)

    packet = {
        "team_id": team_id,
        "team_name": team["name"],
        "team_task": team["task"],
        "member": {
            "instance_id": instance_id,
            "role": member.get("role", "worker"),
            "subtask": member.get("subtask"),
            "status": member.get("status", "assigned"),
            "progress": member.get("progress"),
        },
        "instance": {
            "project_path": instance.get("project_path"),
            "project_name": instance.get("project_name"),
            "launch_command": instance.get("launch_command", "claude"),
            "current_task": instance.get("current_task"),
            "last_output": (instance.get("last_output") or "")[:2000],
            "last_checked": instance.get("last_checked"),
        },
        "latest_snapshot": latest_snapshot,
        "recent_snapshots": recent_snapshots,
        "context": context[:12],
        "recent_events": events,
        "belief_card": beliefs[0] if beliefs else None,
        "dependencies": dependencies,
    }

    critical_context = [item["value"] for item in context if item.get("priority") == "critical"][:4]
    high_context = [item["value"] for item in context if item.get("priority") == "high"][:4]
    next_steps = [
        f"Team: {team['name']} ({team_id})",
        f"Task: {team['task']}",
        f"Your role: {member.get('role', 'worker')}",
        f"Your subtask: {member.get('subtask') or instance.get('current_task') or 'Continue the assigned work.'}",
    ]
    if critical_context:
        next_steps.append("Critical context:")
        next_steps.extend(f"- {value}" for value in critical_context)
    if high_context:
        next_steps.append("High-priority context:")
        next_steps.extend(f"- {value}" for value in high_context)
    if member.get("progress"):
        next_steps.append(f"Previous progress: {member['progress']}")
    if member.get("waiting_on_type") or member.get("waiting_on_target"):
        waiting_on = member.get("dependency_note") or member.get("waiting_on_target") or member.get("waiting_on_type")
        next_steps.append(f"Current dependency: {waiting_on}")
    if instance.get("last_output"):
        next_steps.append(f"Last observed terminal output: {(instance['last_output'] or '')[:800]}")
    if dependencies:
        next_steps.append("Current dependencies:")
        next_steps.extend(
            f"- {dep.get('dependency_kind', 'worker')}: {dep.get('dependency_label')}"
            for dep in dependencies[:5]
        )
    if beliefs:
        belief = beliefs[0]
        next_steps.append(f"Overseer belief card: {belief.get('belief_summary')}")
    next_steps.append("First reply with: current state, blockers, next step, and verification command.")

    packet["instruction"] = "\n".join(next_steps)
    return packet


def team_remind_all(team_id: str, message: str, source: str = "overseer",
                    db_path: str = None) -> int:
    """Broadcast a context reminder to all team members via memory_broadcasts.
    Returns number of broadcasts created."""
    with get_db(db_path) as conn:
        members = conn.execute(
            "SELECT instance_id FROM team_members WHERE team_id = ? AND role = 'worker'",
            (team_id,)
        ).fetchall()
        now = int(time.time() * 1000)
        # Save reminder as shared memory for persistence
        cursor = conn.execute(
            "INSERT INTO structured_memory "
            "(memory_type, category, title, content, keywords, confidence, "
            "created_at, last_accessed, project_scope, source, visibility) "
            "VALUES ('episodic', 'team', ?, ?, 'team,reminder', 0.9, ?, ?, ?, ?, 'global')",
            (f"Team reminder: {message[:60]}",
             message, now, now, team_id, f"team_remind:{source}")
        )
        mem_id = cursor.lastrowid
        count = 0
        for member in members:
            conn.execute(
                "INSERT INTO memory_broadcasts "
                "(memory_id, source_instance_id, target_instance_id, "
                "broadcast_type, message, status, created_at) "
                "VALUES (?, ?, ?, 'reminder', ?, 'pending', ?)",
                (mem_id, source, member["instance_id"], message, now)
            )
            count += 1
        return count


def get_sub_teams(parent_team_id: str, db_path: str = None) -> list[dict]:
    """Get all direct child teams of a parent team."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM agent_teams WHERE parent_team_id = ? "
            "ORDER BY created_at",
            (parent_team_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_team_tree(team_id: str, db_path: str = None) -> dict:
    """Recursively build the full team hierarchy from a root team.
    Returns nested dict: {team, members, sub_teams: [{team, members, sub_teams}]}."""
    team = get_team(team_id, db_path)
    if not team:
        return {}

    result = {
        "id": team["id"],
        "name": team["name"],
        "task": team["task"],
        "status": team["status"],
        "depth": team.get("depth", 0),
        "parent_team_id": team.get("parent_team_id"),
        "members": team.get("members", []),
        "beliefs": team.get("beliefs", []),
        "dependencies": team.get("dependencies", []),
        "context": [],
        "sub_teams": [],
    }

    # Load context
    result["context"] = get_team_context(team_id, db_path=db_path)

    # Recurse into sub-teams
    subs = get_sub_teams(team_id, db_path)
    for sub in subs:
        sub_tree = get_team_tree(sub["id"], db_path)
        if sub_tree:
            result["sub_teams"].append(sub_tree)

    return result


def team_remind_cascade(team_id: str, message: str, source: str = "overseer",
                        db_path: str = None) -> int:
    """Broadcast a reminder to ALL workers in the hierarchy (including sub-teams).
    Returns total workers notified."""
    count = team_remind_all(team_id, message, source, db_path)

    # Recurse into sub-teams
    subs = get_sub_teams(team_id, db_path)
    for sub in subs:
        count += team_remind_cascade(sub["id"], message, source, db_path)

    return count


def complete_team_cascade(team_id: str, result_summary: str = "",
                          db_path: str = None):
    """Complete a team and all its sub-teams recursively."""
    # Complete sub-teams first (bottom-up)
    subs = get_sub_teams(team_id, db_path)
    for sub in subs:
        complete_team_cascade(sub["id"], f"Parent completed: {result_summary[:80]}", db_path)

    update_team_status(team_id, "completed", result_summary, db_path)


def get_team_hierarchy_stats(team_id: str, db_path: str = None) -> dict:
    """Get aggregate statistics for the full team hierarchy."""
    tree = get_team_tree(team_id, db_path)
    if not tree:
        return {}

    stats = {"total_teams": 0, "total_workers": 0, "max_depth": 0,
             "by_status": {}, "stuck_workers": [], "unchecked_workers": []}
    now = int(time.time() * 1000)
    stale_threshold = 5 * 60 * 1000

    def _walk(node, depth=0):
        stats["total_teams"] += 1
        stats["max_depth"] = max(stats["max_depth"], depth)
        for m in node.get("members", []):
            if m.get("role") != "overseer":
                stats["total_workers"] += 1
                s = m.get("status", "assigned")
                stats["by_status"][s] = stats["by_status"].get(s, 0) + 1
                if s == "stuck":
                    stats["stuck_workers"].append(m["instance_id"])
                last = m.get("last_checked") or 0
                if now - last > stale_threshold and s not in ("done", "assigned"):
                    stats["unchecked_workers"].append(m["instance_id"])
        for sub in node.get("sub_teams", []):
            _walk(sub, depth + 1)

    _walk(tree)
    return stats


def decompose_task(task: str, max_subtasks: int = 7,
                   db_path: str = None) -> dict:
    """Analyze a task description and suggest decomposition into subtasks.

    Uses keyword domain detection, complexity estimation, and past memory
    search to recommend subtasks and team size. The Wizard (LLM) should
    refine these suggestions — this provides the structural framework.

    Returns: {subtasks, domains, complexity, recommended_workers,
              needs_sub_teams, past_similar}
    """
    task_lower = task.lower()

    # ── Domain detection ────────────────────────────────────────────
    DOMAIN_KEYWORDS = {
        "auth": ["auth", "login", "jwt", "oauth", "session", "token", "password",
                 "permission", "rbac", "acl", "sso", "mfa"],
        "api": ["api", "endpoint", "rest", "graphql", "route", "handler",
                "middleware", "request", "response", "controller"],
        "database": ["database", "db", "model", "migration", "schema", "query",
                     "sql", "orm", "table", "column", "index"],
        "frontend": ["ui", "frontend", "component", "react", "vue", "css",
                     "html", "template", "page", "layout", "widget"],
        "testing": ["test", "spec", "fixture", "mock", "assert", "coverage",
                    "integration", "e2e", "unit test"],
        "infrastructure": ["deploy", "ci", "cd", "docker", "k8s", "terraform",
                          "config", "env", "pipeline", "build"],
        "documentation": ["doc", "readme", "comment", "api doc", "swagger",
                         "changelog"],
        "security": ["security", "vulnerability", "audit", "scan", "encrypt",
                    "sanitize", "xss", "injection", "cors"],
        "performance": ["performance", "optimize", "cache", "latency", "profile",
                       "benchmark", "memory", "cpu"],
        "refactor": ["refactor", "restructure", "split", "extract", "reorganize",
                    "clean", "decouple", "modularize"],
    }

    detected_domains = []
    domain_scores = {}
    for domain, keywords in DOMAIN_KEYWORDS.items():
        score = sum(1 for kw in keywords if kw in task_lower)
        if score > 0:
            domain_scores[domain] = score
            detected_domains.append(domain)

    # Sort by relevance
    detected_domains.sort(key=lambda d: domain_scores.get(d, 0), reverse=True)

    # ── Generate subtask suggestions per domain ─────────────────────
    DOMAIN_SUBTASKS = {
        "auth": [
            "Extract/implement authentication logic",
            "Extract/implement authorization and permissions",
            "Write auth unit and integration tests",
        ],
        "api": [
            "Implement/refactor API endpoints and routing",
            "Implement/refactor request validation and middleware",
            "Write API tests and documentation",
        ],
        "database": [
            "Design/refactor data models and schema",
            "Write database migrations",
            "Optimize queries and add indexes",
        ],
        "frontend": [
            "Implement/refactor UI components",
            "Implement styling and responsive layout",
            "Write frontend tests",
        ],
        "testing": [
            "Write unit tests for core logic",
            "Write integration tests",
            "Set up test infrastructure and fixtures",
        ],
        "infrastructure": [
            "Set up CI/CD pipeline",
            "Configure deployment and environments",
            "Write infrastructure-as-code",
        ],
        "security": [
            "Audit and fix security vulnerabilities",
            "Implement input validation and sanitization",
            "Set up security scanning and monitoring",
        ],
        "performance": [
            "Profile and identify bottlenecks",
            "Implement caching and optimization",
            "Write performance benchmarks",
        ],
        "refactor": [
            "Extract modules and define interfaces",
            "Update imports and wire new structure",
            "Update and expand test coverage",
        ],
    }

    subtasks = []
    for domain in detected_domains[:4]:  # Top 4 domains
        domain_subs = DOMAIN_SUBTASKS.get(domain, [])
        for sub in domain_subs:
            if len(subtasks) < max_subtasks:
                # Customize subtask with task context
                subtasks.append(f"[{domain}] {sub}")

    # If no domains detected, create generic subtasks
    if not subtasks:
        subtasks = [
            "Analyze requirements and plan implementation",
            "Implement core functionality",
            "Write tests and verify correctness",
        ]

    # ── Complexity estimation ───────────────────────────────────────
    complexity_signals = 0
    if len(detected_domains) >= 3:
        complexity_signals += 2  # Cross-cutting
    if any(w in task_lower for w in ["entire", "full", "complete", "all", "whole"]):
        complexity_signals += 1  # Broad scope
    if any(w in task_lower for w in ["and", "plus", "also", "both"]):
        complexity_signals += 1  # Multiple concerns
    if len(task) > 200:
        complexity_signals += 1  # Verbose description

    complexity = ("high" if complexity_signals >= 3 else
                  "medium" if complexity_signals >= 1 else "low")

    # ── Recommend team size ─────────────────────────────────────────
    if complexity == "high":
        recommended_workers = min(len(subtasks), max_subtasks)
        needs_sub_teams = len(detected_domains) >= 3
    elif complexity == "medium":
        recommended_workers = min(len(subtasks), 5)
        needs_sub_teams = False
    else:
        recommended_workers = min(len(subtasks), 3)
        needs_sub_teams = False

    # ── Search past memories for similar tasks ──────────────────────
    past_similar = []
    try:
        query = " ".join(detected_domains[:3]) if detected_domains else task[:50]
        memories = recall_memories(query=query, memory_type="procedural",
                                   max_results=3, db_path=db_path)
        for m in memories:
            past_similar.append({
                "title": m.get("title", ""),
                "content": (m.get("content") or "")[:100],
            })
    except Exception:
        pass

    return {
        "subtasks": subtasks[:recommended_workers],
        "all_subtasks": subtasks,
        "domains": detected_domains,
        "complexity": complexity,
        "recommended_workers": recommended_workers,
        "needs_sub_teams": needs_sub_teams,
        "sub_team_suggestion": (
            f"Split into {len(detected_domains)} sub-teams by domain: "
            + ", ".join(detected_domains[:4])
        ) if needs_sub_teams else None,
        "past_similar": past_similar,
    }


# ── TF-IDF Memory Scoring ────────────────────────────────────────────

def tfidf_score_memories(query: str, memories: list[dict]) -> list[dict]:
    """Score memories using TF-IDF-like weighting instead of simple keyword match.
    Term frequency = count of query terms in memory text.
    Inverse document frequency = log(N / docs_containing_term).
    Returns memories with _tfidf_score added, sorted by score.

    Optimized: precomputes searchable text once per memory (not m*n times),
    hoisted math import outside loops."""
    if not memories or not query:
        return memories

    words = [w.lower() for w in query.strip().split() if len(w) >= 2]
    if not words:
        return memories

    import math
    N = len(memories)

    # Precompute searchable text ONCE per memory (was rebuilt m*(n+1) times)
    texts = [f"{m.get('title', '')} {m.get('content', '')} {m.get('keywords', '')}".lower()
             for m in memories]

    # Compute document frequency in single pass over precomputed texts
    doc_freq = {w: sum(1 for t in texts if w in t) for w in words}

    # Score each memory using precomputed text
    for m, text in zip(memories, texts):
        score = 0.0
        for word in words:
            tf = text.count(word)
            df = doc_freq.get(word, 0)
            if tf > 0 and df > 0:
                idf = math.log(N / df) if df < N else 0.1
                score += math.log(1 + tf) * idf
        m["_tfidf_score"] = round(score, 4)

    memories.sort(key=lambda m: m.get("_tfidf_score", 0), reverse=True)
    return memories


# Initialize on import
init_db()
