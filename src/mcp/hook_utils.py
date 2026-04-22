#!/usr/bin/env python3
"""
Hook Utilities — Shared module for all Wizard Erasmus hooks.
=============================================================
Provides:
- OCR cache (shared between visual_verify_hook and cognitive_pulse_hook)
- Session state (shared between all hooks)
- Conversation context (hooks can see full conversation history)
- Screen state log (timestamped OCR snapshots for visual history)
- Inter-hook communication bus
- Timing helpers
- wizard_db lazy loader

All functions are designed to be FAST (<10ms) and SAFE (no exceptions leak).
"""

import json
import os
import time
import hashlib

# All hooks must disable heavy embedding model (60s load per subprocess)
os.environ["WIZARD_HOOK"] = "1"

TEMP = os.environ.get("TEMP", "/tmp")
WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))

# Shared file paths
OCR_CACHE_FILE = os.path.join(TEMP, "wizard_ocr_cache.json")
LEGACY_SESSION_STATE_FILE = os.path.join(TEMP, "claude_cognitive_session.json")
REPO_DATA_DIR = os.path.join(WIZARD_DIR, "..", "..", "data")
RUNTIME_ARTIFACTS_DIR = os.path.join(REPO_DATA_DIR, "runtime")

# Session reset threshold (2 hours)
SESSION_MAX_AGE = 7200


# --- OCR Cache ---

def write_ocr_cache(hwnd: int, text: str, patterns: list, lines: list,
                    window_title: str = ""):
    """Write OCR scan results to shared cache file. Called by visual_verify_hook."""
    try:
        data = {
            "timestamp": time.time(),
            "hwnd": hwnd,
            "window": window_title[:60],
            "text": text[:2000],  # Cap size
            "patterns": patterns,
            "terminal_lines": lines[-10:] if lines else [],
        }
        with open(OCR_CACHE_FILE, "w") as f:
            json.dump(data, f)
    except Exception:
        pass


def read_ocr_cache(max_age: float = 30.0) -> dict | None:
    """Read OCR cache if fresh enough. Returns dict or None.
    Called by cognitive_pulse_hook instead of spawning DAB subprocess.
    Cost: ~5ms (file read) vs 2-5s (DAB subprocess OCR).
    """
    try:
        with open(OCR_CACHE_FILE, "r") as f:
            data = json.load(f)
        age = time.time() - data.get("timestamp", 0)
        if age <= max_age:
            data["cache_age_seconds"] = round(age, 1)
            return data
        return None
    except Exception:
        return None


# --- Session State ---

def _derive_session_key(cwd: str = "", session_id: str = "") -> str:
    """Derive a stable key for the current Claude session/project."""
    env_session_id = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("SESSION_ID")
    if env_session_id:
        return env_session_id
    if session_id:
        return session_id
    if cwd:
        jsonl_path = find_session_jsonl(cwd)
        if jsonl_path:
            return os.path.splitext(os.path.basename(jsonl_path))[0]
        normalized = os.path.normcase(os.path.abspath(cwd))
        return hashlib.sha1(normalized.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return ""


def session_state_path(cwd: str = "", session_id: str = "") -> str:
    """Return the temp-file path for the current session state."""
    key = _derive_session_key(cwd, session_id)
    if not key:
        return LEGACY_SESSION_STATE_FILE
    safe_key = "".join(ch if ch.isalnum() else "_" for ch in key)[:80]
    return os.path.join(TEMP, f"claude_cognitive_session_{safe_key}.json")


def runtime_artifacts_dir() -> str:
    """Return the repo-local directory for mutable runtime artifacts."""
    return os.path.abspath(RUNTIME_ARTIFACTS_DIR)


def runtime_artifact_path(filename: str) -> str:
    """Return the full path for a mutable runtime artifact file."""
    safe_name = os.path.basename(filename)
    return os.path.join(runtime_artifacts_dir(), safe_name)


def load_session_state(cwd: str = "", session_id: str = "") -> dict:
    """Load session state. Returns empty defaults if missing/stale."""
    state_file = session_state_path(cwd, session_id)
    try:
        with open(state_file, "r") as f:
            state = json.load(f)
        # Reset if stale
        if time.time() - state.get("created", 0) > SESSION_MAX_AGE:
            return _default_state()
        return state
    except Exception:
        return _default_state()


def save_session_state(state: dict, cwd: str = "", session_id: str = ""):
    """Save session state atomically (temp file + rename to prevent race conditions)."""
    state_file = session_state_path(cwd, session_id)
    try:
        state_to_save = dict(state)
        created = state_to_save.get("created", 0)
        if not isinstance(created, (int, float)) or created <= 0:
            state_to_save["created"] = time.time()
        elif time.time() - created > SESSION_MAX_AGE:
            # Normalize stale snapshots on write so per-session files survive test/setup writes.
            state_to_save["created"] = time.time()

        import tempfile
        fd, temp_path = tempfile.mkstemp(
            dir=os.path.dirname(state_file), suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(state_to_save, f)
            os.replace(temp_path, state_file)
        except Exception:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
    except Exception:
        pass


def clear_session_state(cwd: str = "", session_id: str = ""):
    """Delete session state after a clean session end."""
    try:
        os.unlink(session_state_path(cwd, session_id))
    except OSError:
        pass


def update_session_state(cwd: str = "", session_id: str = "", **kwargs):
    """Update specific keys in session state."""
    state = load_session_state(cwd, session_id)
    state.update(kwargs)
    save_session_state(state, cwd, session_id)


def _default_state() -> dict:
    return {
        "created": time.time(),
        "edits_count": 0,
        "edited_extensions": [],
    }


def get_session_id(cwd: str = "", session_id: str = "") -> str:
    """Get a stable session ID from the Claude JSONL file when possible."""
    derived = _derive_session_key(cwd, session_id)
    if derived:
        return derived
    state = load_session_state(cwd, session_id)
    return f"session_{int(state.get('created', time.time()))}"


def get_instance_id(cwd: str = "", session_id: str = "") -> str:
    """Get this instance's ID for cross-instance memory sharing.

    Uses WIZARD_INSTANCE_ID env var if set (for spawned instances),
    otherwise derives from session state creation timestamp.
    The Wizard Erasmus orchestrator always uses 'wizard-main'."""
    env_id = os.environ.get("WIZARD_INSTANCE_ID")
    if env_id:
        return env_id
    state = load_session_state(cwd, session_id)
    return state.get("instance_id", "wizard-main")


def get_event_cwd(event: dict | None) -> str:
    """Extract cwd from a hook event when present."""
    if not isinstance(event, dict):
        return ""

    cwd = event.get("cwd")
    if isinstance(cwd, str):
        return cwd

    tool_input = event.get("tool_input")
    if isinstance(tool_input, dict):
        for key in ("cwd", "workdir", "working_directory"):
            value = tool_input.get(key)
            if isinstance(value, str):
                return value
    return ""


def get_event_session_id(event: dict | None) -> str:
    """Extract a stable hook-session identifier from an event when present."""
    if not isinstance(event, dict):
        return ""
    for key in ("session_id", "sessionId"):
        value = event.get(key)
        if isinstance(value, str):
            return value
    return ""


# --- Conversation Context ---
# Hooks can see full conversation history by reading the Claude Code JSONL session file.
# The session file path is discovered from cwd → project hash → most recent JSONL.

CONVERSATION_DB = os.path.join(TEMP, "wizard_conversation.db")

def _get_conv_db():
    """Get SQLite connection for conversation/screen log database."""
    import sqlite3
    conn = sqlite3.connect(CONVERSATION_DB, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS conversation_turns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        timestamp REAL NOT NULL,
        session_id TEXT,
        turn_index INTEGER
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS screen_states (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp REAL NOT NULL,
        hwnd INTEGER,
        window_title TEXT,
        ocr_text TEXT,
        patterns TEXT,
        element_count INTEGER DEFAULT 0
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS hook_bus (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_hook TEXT NOT NULL,
        target_hook TEXT,
        message_type TEXT NOT NULL,
        payload TEXT NOT NULL,
        timestamp REAL NOT NULL,
        consumed INTEGER DEFAULT 0
    )""")
    # Indexes for fast lookups
    conn.execute("CREATE INDEX IF NOT EXISTS idx_conv_session ON conversation_turns(session_id, turn_index DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_screen_time ON screen_states(timestamp DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_bus_target ON hook_bus(target_hook, consumed, timestamp)")
    return conn


def log_conversation_turn(role: str, content: str, session_id: str = ""):
    """Log a conversation turn. Called by UserPromptSubmit (user) and PostToolUse (assistant actions)."""
    conn = None
    try:
        conn = _get_conv_db()
        row = conn.execute(
            "SELECT MAX(turn_index) as mx FROM conversation_turns WHERE session_id = ?",
            (session_id,)
        ).fetchone()
        idx = (row["mx"] or 0) + 1 if row else 1
        conn.execute(
            "INSERT INTO conversation_turns (role, content, timestamp, session_id, turn_index) "
            "VALUES (?, ?, ?, ?, ?)",
            (role, content[:5000], time.time(), session_id, idx)
        )
        conn.commit()
    except Exception:
        pass
    finally:
        if conn:
            conn.close()


def get_recent_turns(n: int = 10, session_id: str = "") -> list[dict]:
    """Get last N conversation turns. Hooks use this for context."""
    conn = None
    try:
        conn = _get_conv_db()
        if session_id:
            rows = conn.execute(
                "SELECT role, content, timestamp, turn_index FROM conversation_turns "
                "WHERE session_id = ? ORDER BY turn_index DESC LIMIT ?",
                (session_id, n)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT role, content, timestamp, turn_index FROM conversation_turns "
                "ORDER BY id DESC LIMIT ?", (n,)
            ).fetchall()
        return [dict(r) for r in reversed(rows)]
    except Exception:
        return []
    finally:
        if conn:
            conn.close()


def get_conversation_summary(n: int = 20) -> str:
    """Get a compact summary of last N turns for hook context injection."""
    turns = get_recent_turns(n)
    if not turns:
        return ""
    parts = []
    for t in turns:
        role = t["role"]
        content = t["content"][:200]
        # Compact: first line only for assistant, full for user
        if role == "assistant":
            content = content.split("\n")[0][:100]
        parts.append(f"[{role}] {content}")
    return "\n".join(parts)


def find_session_jsonl(cwd: str) -> str | None:
    """Find the current Claude Code session JSONL file from cwd.
    Returns the path to the most recently modified JSONL in the project directory."""
    try:
        # Derive project hash from cwd (Claude Code's encoding)
        home = os.path.expanduser("~")
        projects_dir = os.path.join(home, ".claude", "projects")
        if not os.path.exists(projects_dir):
            return None

        # Claude Code encodes: C:\Users\Oleh\...\Wizard_Erasmus
        # → c--Users-Oleh-Documents-GitHub-Wizard-Erasmus
        # Rules: lowercase drive, C: → c--, \ and / → -, _ → - (all special → dash)
        cwd_norm = cwd.replace("\\", "/").rstrip("/")
        if len(cwd_norm) >= 2 and cwd_norm[1] == ":":
            drive = cwd_norm[0].lower()
            rest = cwd_norm[2:].lstrip("/")
            # Replace both / and _ with dashes (Claude Code's encoding)
            rest_encoded = rest.replace("/", "-").replace("_", "-")
            cwd_encoded = f"{drive}--{rest_encoded}"
        else:
            cwd_encoded = cwd_norm.lstrip("/").replace("/", "-").replace("_", "-")

        for entry in os.scandir(projects_dir):
            if not entry.is_dir():
                continue
            dir_name = entry.name
            # Match case-insensitively (Claude Code uses mixed case)
            if (dir_name.lower() == cwd_encoded.lower()
                    or cwd_encoded.lower() in dir_name.lower()):
                # Find most recent JSONL in this dir
                best_path = None
                best_mtime = 0
                for f in os.scandir(entry.path):
                    if f.name.endswith(".jsonl") and f.is_file():
                        mt = f.stat().st_mtime
                        if mt > best_mtime:
                            best_mtime = mt
                            best_path = f.path
                if best_path:
                    return best_path
        return None
    except Exception:
        return None


def load_jsonl_turns(jsonl_path: str, last_n: int = 20) -> list[dict]:
    """Load last N turns from a Claude Code JSONL session file.
    Returns list of {role, content, type} dicts."""
    try:
        turns = []
        with open(jsonl_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    msg = d.get("message", {})
                    role = msg.get("role", "")
                    if role not in ("user", "assistant"):
                        continue
                    content = ""
                    raw = msg.get("content", "")
                    # Cap at 5000 chars: enough headroom for the
                    # premature_stop_hook 1200-char gate to be reachable
                    # while still bounding memory for hook execution.
                    if isinstance(raw, str):
                        content = raw[:5000]
                    elif isinstance(raw, list):
                        for block in raw:
                            if isinstance(block, dict) and block.get("type") == "text":
                                content = block.get("text", "")[:5000]
                                break
                    if content and len(content) > 5:
                        turns.append({"role": role, "content": content})
                except Exception:
                    continue
        return turns[-last_n:]
    except Exception:
        return []


# --- Screen State Log ---

def log_screen_state(hwnd: int, window_title: str, ocr_text: str,
                     patterns: list, element_count: int = 0):
    """Log a screen state snapshot. Called by visual_verify_hook."""
    conn = None
    try:
        conn = _get_conv_db()
        conn.execute(
            "INSERT INTO screen_states (timestamp, hwnd, window_title, ocr_text, patterns, element_count) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (time.time(), hwnd, window_title[:100], ocr_text[:3000],
             json.dumps(patterns), element_count)
        )
        conn.execute(
            "DELETE FROM screen_states WHERE id NOT IN "
            "(SELECT id FROM screen_states ORDER BY id DESC LIMIT 100)"
        )
        conn.commit()
    except Exception:
        pass
    finally:
        if conn:
            conn.close()


def get_screen_history(last_n: int = 5) -> list[dict]:
    """Get recent screen states for temporal visual context."""
    conn = None
    try:
        conn = _get_conv_db()
        rows = conn.execute(
            "SELECT timestamp, window_title, patterns, "
            "SUBSTR(ocr_text, 1, 200) as ocr_preview "
            "FROM screen_states ORDER BY id DESC LIMIT ?", (last_n,)
        ).fetchall()
        return [dict(r) for r in reversed(rows)]
    except Exception:
        return []
    finally:
        if conn:
            conn.close()


# --- Inter-Hook Communication Bus ---

def hook_send(source: str, message_type: str, payload: dict, target: str = ""):
    """Send a message on the hook bus. Other hooks can read it."""
    conn = None
    try:
        conn = _get_conv_db()
        conn.execute(
            "INSERT INTO hook_bus (source_hook, target_hook, message_type, payload, timestamp) "
            "VALUES (?, ?, ?, ?, ?)",
            (source, target, message_type, json.dumps(payload), time.time())
        )
        conn.commit()
    except Exception:
        pass
    finally:
        if conn:
            conn.close()


def hook_receive(target: str = "", message_type: str = "",
                 max_age: float = 60.0, consume: bool = True) -> list[dict]:
    """Read messages from the hook bus. Optionally mark as consumed."""
    try:
        conn = _get_conv_db()
        conditions = ["consumed = 0", f"timestamp > {time.time() - max_age}"]
        params = []
        if target:
            conditions.append("(target_hook = ? OR target_hook = '')")
            params.append(target)
        if message_type:
            conditions.append("message_type = ?")
            params.append(message_type)

        where = " AND ".join(conditions)
        rows = conn.execute(
            f"SELECT id, source_hook, message_type, payload, timestamp "
            f"FROM hook_bus WHERE {where} ORDER BY timestamp",
            params
        ).fetchall()

        results = []
        ids = []
        for r in rows:
            results.append({
                "source": r["source_hook"],
                "type": r["message_type"],
                "payload": json.loads(r["payload"]),
                "timestamp": r["timestamp"],
            })
            ids.append(r["id"])

        if consume and ids:
            conn.execute(
                f"UPDATE hook_bus SET consumed = 1 WHERE id IN ({','.join('?' * len(ids))})",
                ids
            )
            conn.commit()

        conn.execute(f"DELETE FROM hook_bus WHERE timestamp < {time.time() - 300}")
        conn.commit()
        return results
    except Exception:
        return []
    finally:
        if conn:
            conn.close()


# --- wizard_db Lazy Loader ---

_db = None


def get_wizard_db():
    """Lazy-import wizard_db. Returns module or None."""
    global _db
    if _db is not None:
        return _db
    try:
        if WIZARD_DIR not in __import__("sys").path:
            __import__("sys").path.insert(0, WIZARD_DIR)
        import wizard_db
        _db = wizard_db
        return _db
    except Exception:
        return None


# --- Timing Helper ---

class Timer:
    """Simple timing context manager for hook performance tracking."""
    def __init__(self, label: str = ""):
        self.label = label
        self.start = 0.0
        self.elapsed = 0.0

    def __enter__(self):
        self.start = time.perf_counter()
        return self

    def __exit__(self, *args):
        self.elapsed = (time.perf_counter() - self.start) * 1000  # ms

    @property
    def ms(self) -> float:
        return round(self.elapsed, 1)
