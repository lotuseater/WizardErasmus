"""
Semantic project graph for Wizard Erasmus Team Orchestrator.
Indexes project files by embedding (all-MiniLM-L6-v2) for smart file selection.
Stores in .wizard_project_graph.db using sqlite-vec (same pattern as wizard_db.py).

Uses existing embedding_utils.py from the MCP server.
"""

import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

# The Team App scanner runs as a short-lived CLI helper, so force the
# lightweight path instead of paying a full embedding-model startup cost.
os.environ.setdefault("WIZARD_HOOK", "1")

# numpy is pulled in transitively by sqlite_vec and embedding_utils, and its
# default OpenBLAS build allocates a thread pool sized for up to 24 threads.
# That allocation can fail on memory-pressured machines with
# "OpenBLAS error: Memory allocation still failed after 10 retries, giving up",
# which kills the scan. Pin BLAS to a single thread — we do no heavy linear
# algebra here — before numpy can be imported.
for _var in (
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OMP_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ.setdefault(_var, "1")

# Add MCP directory to path for embedding_utils
_mcp_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mcp")
sys.path.insert(0, _mcp_dir)

# Lazy-loaded embedding utils to avoid torch import overhead unless needed
_embed_text = None
_embedding_available = None
_EMBEDDING_DIM = 384

def get_embed_text():
    global _embed_text, _embedding_available, _EMBEDDING_DIM
    if _embed_text is None:
        try:
            from embedding_utils import embed_text, embedding_available, EMBEDDING_DIM
            _embed_text = embed_text
            _embedding_available = embedding_available
            _EMBEDDING_DIM = EMBEDDING_DIM
        except ImportError:
            _embed_text = lambda text: None
            _embedding_available = lambda: False
            _EMBEDDING_DIM = 384
    return _embed_text

def is_embedding_available():
    global _embedding_available
    if _embedding_available is None:
        get_embed_text()
    return _embedding_available()

def get_embedding_dim():
    return _EMBEDDING_DIM

# File extensions to index (code + docs)
CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".cpp", ".c", ".h", ".hpp",
    ".cs", ".java", ".go", ".rs", ".rb", ".php", ".swift", ".kt",
    ".css", ".scss", ".html", ".vue", ".svelte",
    ".json", ".yaml", ".yml", ".toml", ".xml",
    ".md", ".txt", ".rst",
    ".sh", ".bat", ".ps1",
    ".sql", ".cmake",
}

# Directories to skip
SKIP_DIRS = {
    "node_modules", ".git", "__pycache__", ".venv", "venv",
    "build", "dist", "out", ".next", ".nuxt", "target",
    ".vs", ".idea", ".vscode", "vendor", "packages",
}

# Max file size to index (100KB)
MAX_FILE_SIZE = 100_000

DB_NAME = ".wizard_project_graph.db"


def _apply_test_delay(action: str) -> None:
    if action != "scan":
        return

    always_ms = int(os.environ.get("WIZARD_TEAM_APP_SCANNER_DELAY_MS", "0") or "0")
    if always_ms > 0:
        time.sleep(always_ms / 1000.0)

    once_ms = int(os.environ.get("WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_MS", "0") or "0")
    if once_ms <= 0:
        return

    state_path_value = os.environ.get("WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_STATE")
    if not state_path_value:
        time.sleep(once_ms / 1000.0)
        return

    state_path = Path(state_path_value)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    if state_path.exists():
        return

    state_path.write_text("delayed", encoding="utf-8")
    time.sleep(once_ms / 1000.0)


def _emit_test_stderr_noise(action: str) -> None:
    if action != "scan":
        return

    text = os.environ.get("WIZARD_TEAM_APP_SCANNER_STDERR_TEXT", "")
    if not text:
        return

    sys.stderr.write(text)
    if not text.endswith("\n"):
        sys.stderr.write("\n")
    sys.stderr.flush()


def _emit_test_invalid_stdout(action: str) -> bool:
    if action != "scan":
        return False

    if os.environ.get("WIZARD_TEAM_APP_SCANNER_INVALID_STDOUT", "") != "1":
        return False

    sys.stdout.write("not-json-from-project-scanner")
    sys.stdout.flush()
    return True


def _init_db(db_path: str) -> sqlite3.Connection:
    """Initialize the project graph database."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")

    conn.executescript("""
        CREATE TABLE IF NOT EXISTS project_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            relative_path TEXT NOT NULL UNIQUE,
            language TEXT,
            size_bytes INTEGER,
            first_500_chars TEXT,
            summary TEXT,
            embedding BLOB,
            last_modified INTEGER,
            indexed_at INTEGER
        );

        CREATE TABLE IF NOT EXISTS file_dependencies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_file_id INTEGER NOT NULL,
            target_path TEXT NOT NULL,
            dependency_type TEXT NOT NULL,
            FOREIGN KEY (source_file_id) REFERENCES project_files(id)
        );

        CREATE TABLE IF NOT EXISTS scan_metadata (
            key TEXT PRIMARY KEY,
            value TEXT
        );
    """)

    # Try to create sqlite-vec virtual table
    try:
        import sqlite_vec
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.execute(f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS vec_project_files USING vec0(
                embedding float[{get_embedding_dim()}] distance_metric=cosine
            )
        """)
    except (ImportError, Exception):
        pass  # sqlite-vec not available, use batch numpy fallback

    return conn


def _detect_language(path: str) -> str:
    """Detect language from file extension."""
    ext = os.path.splitext(path)[1].lower()
    lang_map = {
        ".py": "python", ".js": "javascript", ".ts": "typescript",
        ".jsx": "javascript", ".tsx": "typescript",
        ".cpp": "cpp", ".c": "c", ".h": "c_header", ".hpp": "cpp_header",
        ".cs": "csharp", ".java": "java", ".go": "go", ".rs": "rust",
        ".rb": "ruby", ".php": "php", ".swift": "swift", ".kt": "kotlin",
        ".css": "css", ".scss": "scss", ".html": "html",
        ".vue": "vue", ".svelte": "svelte",
        ".json": "json", ".yaml": "yaml", ".yml": "yaml",
        ".toml": "toml", ".xml": "xml",
        ".md": "markdown", ".txt": "text", ".rst": "rst",
        ".sh": "shell", ".bat": "batch", ".ps1": "powershell",
        ".sql": "sql", ".cmake": "cmake",
    }
    return lang_map.get(ext, "unknown")


def _extract_imports(content: str, language: str) -> list:
    """Extract import/include dependencies from file content."""
    deps = []
    if language == "python":
        for m in re.finditer(r"^(?:from|import)\s+([\w.]+)", content, re.MULTILINE):
            deps.append(("import", m.group(1)))
    elif language in ("javascript", "typescript"):
        for m in re.finditer(r"""(?:import|require)\s*\(?['"]([^'"]+)['"]""", content):
            deps.append(("import", m.group(1)))
    elif language in ("c", "cpp", "c_header", "cpp_header"):
        for m in re.finditer(r'#include\s*[<"]([^>"]+)[>"]', content):
            deps.append(("include", m.group(1)))
    elif language == "go":
        for m in re.finditer(r'"([^"]+)"', content[:2000]):
            if "/" in m.group(1):
                deps.append(("import", m.group(1)))
    return deps


def scan_project(project_path: str, db_path: str = None) -> dict:
    """Scan project directory, embed file summaries, store in SQLite."""
    t0 = time.time()
    project_path = os.path.abspath(project_path)
    if db_path is None:
        db_path = os.path.join(project_path, DB_NAME)

    conn = _init_db(db_path)
    has_embeddings = is_embedding_available()

    files_indexed = 0
    languages = {}
    total_size = 0

    for root, dirs, files in os.walk(project_path):
        # Skip excluded directories
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]

        for fname in files:
            ext = os.path.splitext(fname)[1].lower()
            if ext not in CODE_EXTENSIONS:
                continue

            fpath = os.path.join(root, fname)
            rel_path = os.path.relpath(fpath, project_path).replace("\\", "/")

            try:
                stat = os.stat(fpath)
                if stat.st_size > MAX_FILE_SIZE or stat.st_size == 0:
                    continue

                # Check if already indexed and up-to-date
                row = conn.execute(
                    "SELECT last_modified FROM project_files WHERE relative_path = ?",
                    (rel_path,)
                ).fetchone()
                if row and row[0] >= int(stat.st_mtime):
                    files_indexed += 1
                    continue

                # Read file content
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()

                first_500 = content[:500]
                language = _detect_language(fname)
                languages[language] = languages.get(language, 0) + 1
                total_size += stat.st_size

                # Generate summary (first non-empty line + file description)
                lines = [l.strip() for l in content.split("\n") if l.strip()]
                summary = lines[0][:200] if lines else fname

                # Embed file content for semantic search
                emb = None
                if has_embeddings:
                    # Embed: filename + first 500 chars of content
                    embed_text_input = f"{rel_path}\n{first_500}"
                    emb = get_embed_text()(embed_text_input)

                # Upsert file record
                conn.execute("""
                    INSERT INTO project_files (relative_path, language, size_bytes,
                        first_500_chars, summary, embedding, last_modified, indexed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(relative_path) DO UPDATE SET
                        language=excluded.language, size_bytes=excluded.size_bytes,
                        first_500_chars=excluded.first_500_chars, summary=excluded.summary,
                        embedding=excluded.embedding, last_modified=excluded.last_modified,
                        indexed_at=excluded.indexed_at
                """, (rel_path, language, stat.st_size, first_500, summary,
                      emb, int(stat.st_mtime), int(time.time())))

                # Sync to vec table if embedding exists
                if emb:
                    file_id = conn.execute(
                        "SELECT id FROM project_files WHERE relative_path = ?", (rel_path,)
                    ).fetchone()[0]
                    try:
                        conn.execute(
                            "INSERT OR REPLACE INTO vec_project_files (rowid, embedding) VALUES (?, ?)",
                            (file_id, emb)
                        )
                    except Exception:
                        pass  # sqlite-vec may not be available

                # Extract dependencies
                deps = _extract_imports(content, language)
                if deps:
                    file_id = conn.execute(
                        "SELECT id FROM project_files WHERE relative_path = ?", (rel_path,)
                    ).fetchone()[0]
                    conn.execute("DELETE FROM file_dependencies WHERE source_file_id = ?", (file_id,))
                    for dep_type, target in deps:
                        conn.execute(
                            "INSERT INTO file_dependencies (source_file_id, target_path, dependency_type) VALUES (?, ?, ?)",
                            (file_id, target, dep_type)
                        )

                files_indexed += 1

            except (OSError, UnicodeDecodeError):
                continue

    conn.commit()

    # Build structure summary
    lang_parts = [f"{lang} ({cnt})" for lang, cnt in
                  sorted(languages.items(), key=lambda x: -x[1])[:5]]
    summary = f"{files_indexed} files, {len(languages)} languages: {', '.join(lang_parts)}"

    conn.execute(
        "INSERT OR REPLACE INTO scan_metadata (key, value) VALUES (?, ?)",
        ("last_scan_summary", summary)
    )
    conn.commit()
    conn.close()

    return {
        "files_indexed": files_indexed,
        "languages": languages,
        "db_path": db_path,
        "duration_ms": int((time.time() - t0) * 1000),
        "structure_summary": summary,
        "has_embeddings": has_embeddings,
    }


def find_relevant_files(task: str, project_path: str,
                        top_k: int = 10, db_path: str = None) -> dict:
    """Find the K most relevant files for a task via embedding similarity."""
    project_path = os.path.abspath(project_path)
    if db_path is None:
        db_path = os.path.join(project_path, DB_NAME)

    if not os.path.exists(db_path):
        return {"files": [], "error": "Project not scanned yet"}

    conn = _init_db(db_path)

    # Try embedding-based search first
    query_emb = get_embed_text()(task) if is_embedding_available() else None

    results = []

    if query_emb:
        # Try sqlite-vec KNN
        try:
            rows = conn.execute("""
                SELECT v.rowid, v.distance, f.relative_path, f.summary, f.language, f.size_bytes
                FROM vec_project_files v
                JOIN project_files f ON v.rowid = f.id
                WHERE v.embedding MATCH ? AND k = ?
            """, (query_emb, top_k)).fetchall()

            for row in rows:
                results.append({
                    "path": row[2],
                    "score": round(1.0 - row[1], 3),  # distance → similarity
                    "summary": row[3],
                    "language": row[4],
                    "size": row[5],
                })
        except Exception:
            # Fallback to batch numpy cosine
            try:
                from embedding_utils import batch_cosine_similarity, bytes_to_vec
                import numpy as np

                rows = conn.execute(
                    "SELECT id, relative_path, summary, language, size_bytes, embedding "
                    "FROM project_files WHERE embedding IS NOT NULL"
                ).fetchall()

                if rows:
                    embeddings = [r[5] for r in rows]
                    scores = batch_cosine_similarity(query_emb, embeddings)
                    top_idx = np.argsort(scores)[-top_k:][::-1]

                    for idx in top_idx:
                        r = rows[idx]
                        results.append({
                            "path": r[1],
                            "score": round(float(scores[idx]), 3),
                            "summary": r[2],
                            "language": r[3],
                            "size": r[4],
                        })
            except ImportError:
                pass

    # Fallback: keyword matching (parameterized queries to prevent SQL injection)
    if not results:
        words = [w for w in task.lower().split()[:5] if w.isalnum()]
        if words:
            conditions = " OR ".join(
                "LOWER(relative_path) LIKE ? OR LOWER(summary) LIKE ?"
                for _ in words
            )
            params = []
            for w in words:
                like_param = f"%{w}%"
                params.extend([like_param, like_param])
            params.append(top_k)
            rows = conn.execute(
                f"SELECT relative_path, summary, language, size_bytes "
                f"FROM project_files WHERE {conditions} LIMIT ?",
                params
            ).fetchall()
            for r in rows:
                results.append({
                    "path": r[0], "score": 0.5, "summary": r[1],
                    "language": r[2], "size": r[3],
                })

    conn.close()
    return {"files": results, "count": len(results)}


def get_project_summary(project_path: str, max_words: int = 200,
                        db_path: str = None) -> dict:
    """Generate compact project summary for Claude planning prompt."""
    project_path = os.path.abspath(project_path)
    if db_path is None:
        db_path = os.path.join(project_path, DB_NAME)

    if not os.path.exists(db_path):
        return {"summary": "", "error": "Project not scanned yet"}

    conn = _init_db(db_path)

    # Get language stats
    rows = conn.execute(
        "SELECT language, COUNT(*), SUM(size_bytes) FROM project_files GROUP BY language ORDER BY COUNT(*) DESC"
    ).fetchall()
    lang_stats = [f"{r[0]}: {r[1]} files ({r[2] // 1024}KB)" for r in rows[:5]]

    # Get top-level structure
    dirs = conn.execute("""
        SELECT DISTINCT
            CASE WHEN INSTR(relative_path, '/') > 0
                 THEN SUBSTR(relative_path, 1, INSTR(relative_path, '/') - 1)
                 ELSE relative_path
            END AS top_dir
        FROM project_files ORDER BY top_dir
    """).fetchall()
    dir_list = [r[0] for r in dirs[:15]]

    # Get key files (largest, most imported)
    key_files = conn.execute("""
        SELECT relative_path, size_bytes FROM project_files
        ORDER BY size_bytes DESC LIMIT 5
    """).fetchall()

    conn.close()

    summary = (
        f"Languages: {', '.join(lang_stats)}\n"
        f"Structure: {', '.join(dir_list)}\n"
        f"Key files: {', '.join(f[0] + f' ({f[1]//1024}KB)' for f in key_files)}"
    )

    return {"summary": summary, "word_count": len(summary.split())}


def get_file_dependencies(file_path: str, project_path: str,
                          db_path: str = None) -> dict:
    """Get import/dependency graph for a file."""
    project_path = os.path.abspath(project_path)
    if db_path is None:
        db_path = os.path.join(project_path, DB_NAME)

    if not os.path.exists(db_path):
        return {"imports": [], "imported_by": []}

    conn = _init_db(db_path)
    rel_path = os.path.relpath(os.path.abspath(file_path), project_path).replace("\\", "/")

    # Files this file imports
    imports = conn.execute("""
        SELECT d.target_path, d.dependency_type
        FROM file_dependencies d
        JOIN project_files f ON d.source_file_id = f.id
        WHERE f.relative_path = ?
    """, (rel_path,)).fetchall()

    # Files that import this file
    imported_by = conn.execute("""
        SELECT f.relative_path, d.dependency_type
        FROM file_dependencies d
        JOIN project_files f ON d.source_file_id = f.id
        WHERE d.target_path LIKE ?
    """, (f"%{os.path.basename(file_path)}%",)).fetchall()

    conn.close()

    return {
        "imports": [{"path": r[0], "type": r[1]} for r in imports],
        "imported_by": [{"path": r[0], "type": r[1]} for r in imported_by],
    }


# ── CLI entry point ───────────────────────────────────────────────

def main():
    """Read JSON from stdin, dispatch, write a stable JSON envelope to stdout."""
    try:
        payload = json.load(sys.stdin)
        action = payload.get("action", "scan")
        project_path = payload.get("project_path", ".")
        _apply_test_delay(action)
        _emit_test_stderr_noise(action)
        if _emit_test_invalid_stdout(action):
            return 0

        if action == "scan":
            result = scan_project(project_path, payload.get("db_path"))
        elif action == "find_relevant":
            result = find_relevant_files(
                payload.get("task", ""),
                project_path,
                top_k=payload.get("top_k", 10),
                db_path=payload.get("db_path"),
            )
        elif action == "summary":
            result = get_project_summary(
                project_path,
                max_words=payload.get("max_words", 200),
                db_path=payload.get("db_path"),
            )
        elif action == "dependencies":
            result = get_file_dependencies(
                payload["file_path"],
                project_path,
                db_path=payload.get("db_path"),
            )
        else:
            raise ValueError(f"Unknown action: {action}")

        json.dump({
            "version": 1,
            "status": "ok",
            "ok": True,
            "data": result,
        }, sys.stdout, ensure_ascii=False)
        return 0
    except Exception as exc:
        json.dump({
            "version": 1,
            "status": "error",
            "ok": False,
            "code": type(exc).__name__,
            "msg": str(exc),
            "error": {
                "type": type(exc).__name__,
                "message": str(exc),
            },
        }, sys.stdout, ensure_ascii=False)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
