"""
Embedding utilities for semantic memory search.
Uses sentence-transformers (all-MiniLM-L6-v2) for local embeddings.
Falls back to keyword search if model not available.
"""

import numpy as np
from typing import Optional

_model = None
_model_available: Optional[bool] = None


def get_model():
    """Lazy-load the sentence-transformers model.
    Disabled in hooks (env WIZARD_HOOK=1) because each subprocess invocation
    would reload the 60s model from scratch."""
    global _model, _model_available
    if _model_available is not None:
        return _model if _model_available else None

    # Hooks set WIZARD_HOOK=1 to skip expensive model loading
    import os
    if os.environ.get("WIZARD_HOOK") == "1":
        _model_available = False
        return None

    try:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer("all-MiniLM-L6-v2")
        _model_available = True
        return _model
    except ImportError:
        _model_available = False
        return None


def embed_text(text: str) -> Optional[bytes]:
    """Embed text into a 384-dim vector, returned as bytes (float32).
    Returns None if model not available."""
    model = get_model()
    if model is None:
        return None
    vec = model.encode(text, normalize_embeddings=True)
    return vec.astype(np.float32).tobytes()


def cosine_similarity(vec_bytes_a: bytes, vec_bytes_b: bytes) -> float:
    """Compute cosine similarity between two embedding byte vectors.
    Vectors are already L2-normalized, so dot product = cosine similarity."""
    a = np.frombuffer(vec_bytes_a, dtype=np.float32)
    b = np.frombuffer(vec_bytes_b, dtype=np.float32)
    return float(np.dot(a, b))


def embedding_available() -> bool:
    """Check if embedding model is available."""
    return get_model() is not None


# Dimension of the embedding vectors (all-MiniLM-L6-v2)
EMBEDDING_DIM = 384
EMBEDDING_BYTES = EMBEDDING_DIM * 4  # float32 = 4 bytes per dim = 1536 bytes
