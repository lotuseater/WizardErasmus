# Task: Implement Embedding-Based Memory Search

## Goal
Add semantic vector search to the Wizard Erasmus memory system. Currently `recall_memories()` in `src/mcp/wizard_db.py` uses SQL `LIKE '%keyword%'` matching. Upgrade to embedding-based cosine similarity so "DPI scaling issue" finds memories about "high-DPI display problem".

## Current Architecture

### Memory table (`structured_memory` in wizard_db.py)
```sql
CREATE TABLE IF NOT EXISTS structured_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_type TEXT NOT NULL,     -- episodic | semantic | procedural | associative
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
    -- Added via ALTER TABLE:
    epistemic_status TEXT DEFAULT 'believed',
    strength REAL DEFAULT 1.0,
    ease_factor REAL DEFAULT 2.5,
    ...
);
```

### Current search (`recall_memories` at line 473 of wizard_db.py)
- Splits query into words, builds `LOWER(title) LIKE ?` OR conditions
- Scores by: keyword overlap (up to +0.5), Ebbinghaus freshness decay, use_count boost
- Returns top N by composite score

### Key files
- `src/mcp/wizard_db.py` — DB operations, ~2400 lines. `recall_memories()` at line 473, `save_memory()` at line 422, `find_similar_impasse()` at line 1542, `find_contradicting_memories()` at line 1632
- `src/mcp/wizard_mcp_server.py` — MCP tool wrappers, ~6200 lines
- `src/mcp/test_cognitive_tools.py` — Tests

## Implementation Plan

### 1. Add embedding column to structured_memory
```python
# In the ALTER TABLE migration block (~line 260 of wizard_db.py)
("embedding", "BLOB", "NULL"),  # 384-dim float32 vector = 1536 bytes
```

### 2. Create embedding helper module `src/mcp/embedding_utils.py`
```python
"""Embedding utilities for semantic memory search.
Uses sentence-transformers (all-MiniLM-L6-v2) for local embeddings.
Falls back to keyword search if model not available."""

import numpy as np
from functools import lru_cache

_model = None
_model_available = None

def get_model():
    """Lazy-load the sentence-transformers model."""
    global _model, _model_available
    if _model_available is not None:
        return _model if _model_available else None
    try:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer('all-MiniLM-L6-v2')
        _model_available = True
        return _model
    except ImportError:
        _model_available = False
        return None

def embed_text(text: str) -> bytes | None:
    """Embed text into a 384-dim vector, returned as bytes (float32).
    Returns None if model not available."""
    model = get_model()
    if model is None:
        return None
    vec = model.encode(text, normalize_embeddings=True)
    return vec.astype(np.float32).tobytes()

def cosine_similarity(vec_bytes_a: bytes, vec_bytes_b: bytes) -> float:
    """Compute cosine similarity between two embedding byte vectors."""
    a = np.frombuffer(vec_bytes_a, dtype=np.float32)
    b = np.frombuffer(vec_bytes_b, dtype=np.float32)
    return float(np.dot(a, b))  # Already normalized, so dot = cosine

def embedding_available() -> bool:
    """Check if embedding model is available."""
    return get_model() is not None
```

### 3. Modify `save_memory()` in wizard_db.py (~line 422)
After inserting the memory, compute and store embedding:
```python
from . import embedding_utils  # or: from embedding_utils import embed_text

# After the INSERT, compute embedding
text_for_embedding = f"{title}. {content}"
emb = embedding_utils.embed_text(text_for_embedding)
if emb is not None:
    conn.execute("UPDATE structured_memory SET embedding = ? WHERE id = ?", (emb, new_id))
```

### 4. Upgrade `recall_memories()` in wizard_db.py (~line 473)
Add embedding-based scoring path. If model available, use vector search; otherwise fall back to current keyword search:
```python
def recall_memories(query, ...):
    # Try embedding search first
    query_embedding = embedding_utils.embed_text(query)

    if query_embedding is not None:
        # Fetch all memories with embeddings (or filter by type/category first)
        rows = conn.execute(
            "SELECT * FROM structured_memory WHERE embedding IS NOT NULL"
            + (" AND memory_type = ?" if memory_type else "")
            + (" AND category = ?" if category else "")
            + " AND epistemic_status NOT IN ('disproven', 'superseded')",
            params
        ).fetchall()

        # Score by cosine similarity + freshness
        for row in rows:
            m = dict(row)
            sim = embedding_utils.cosine_similarity(query_embedding, m["embedding"])
            # Combine: 70% semantic + 30% existing score (freshness, use_count, etc.)
            m["_semantic_score"] = sim
            m["_score"] = sim * 0.7 + keyword_score * 0.3

        # ... rest of scoring/sorting
    else:
        # Fall back to current keyword search (unchanged)
```

### 5. Add `embed_all_memories()` migration function
For existing memories without embeddings:
```python
def embed_all_memories(batch_size=50, db_path=None):
    """Backfill embeddings for all memories that don't have one yet."""
    if not embedding_utils.embedding_available():
        return {"error": "sentence-transformers not installed"}

    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT id, title, content FROM structured_memory WHERE embedding IS NULL"
        ).fetchall()

    embedded = 0
    for row in rows:
        text = f"{row['title']}. {row['content']}"
        emb = embedding_utils.embed_text(text)
        if emb:
            with get_db(db_path) as conn:
                conn.execute("UPDATE structured_memory SET embedding = ? WHERE id = ?",
                            (emb, row['id']))
            embedded += 1

    return {"embedded": embedded, "total": len(rows)}
```

### 6. Add MCP tool in wizard_mcp_server.py
```python
@tool("embed_memories",
      "Backfill embeddings for all memories. Run once after installing sentence-transformers. "
      "Enables semantic search (find 'DPI issue' when memory says 'display scaling problem').",
      {}, [])
def tool_embed_memories(args):
    return db().embed_all_memories()
```

### 7. Also upgrade these functions to use embeddings:
- `find_similar_impasse()` (line 1542) — search by embedding instead of keyword
- `find_contradicting_memories()` (line 1632) — find semantically similar then check negation
- `spreading_activation()` (line 839) — could use embedding similarity as edge weight

### 8. Tests (add to test_cognitive_tools.py)
- Test `embed_text()` returns correct size bytes (384 * 4 = 1536)
- Test `cosine_similarity()` with known vectors
- Test `recall_memories()` with embedding enabled finds semantic matches
- Test fallback to keyword search when model not available
- Test `embed_all_memories()` backfill
- Mock the model for CI (don't require 500MB download in tests)

## Key Design Decisions
1. **Graceful degradation**: If `sentence-transformers` not installed, everything works as before
2. **Model choice**: `all-MiniLM-L6-v2` — 80MB, 384 dims, fast, good quality
3. **Storage**: BLOB in SQLite (1.5KB per memory), not a separate vector DB
4. **Scoring**: Hybrid 70% semantic + 30% keyword/freshness, not pure vector search
5. **No external API**: All local, no network calls for embeddings

## Install dependency
```bash
pip install sentence-transformers numpy
```

## Files to modify
1. `src/mcp/wizard_db.py` — add embedding column, modify save_memory, recall_memories, find_similar_impasse, add embed_all_memories
2. `src/mcp/wizard_mcp_server.py` — add embed_memories tool
3. `src/mcp/embedding_utils.py` — NEW: embedding helper module
4. `src/mcp/test_cognitive_tools.py` — add embedding tests
