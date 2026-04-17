"""
Embedding utilities for semantic memory search.
Uses sentence-transformers (all-MiniLM-L6-v2) for local embeddings.
Falls back to keyword search if model not available.
"""

import os
# Suppress HuggingFace Hub warnings before any HF import
# Model is cached locally — no network auth needed
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_OFFLINE", "1")  # Use cache only, no network
import logging
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)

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
        import contextlib, io
        from sentence_transformers import SentenceTransformer
        # Suppress BertModel LOAD REPORT from candle/Rust backend
        with contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            _model = SentenceTransformer("all-MiniLM-L6-v2")
        _model_available = True
        return _model
    except (ImportError, OSError, RuntimeError, Exception):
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


def bytes_to_vec(vec_bytes: bytes) -> np.ndarray:
    """Deserialize embedding bytes to float32 numpy array."""
    return np.frombuffer(vec_bytes, dtype=np.float32)


def cosine_similarity(vec_bytes_a: bytes, vec_bytes_b: bytes) -> float:
    """Compute cosine similarity between two embedding byte vectors.
    Vectors are already L2-normalized, so dot product = cosine similarity."""
    return float(np.dot(bytes_to_vec(vec_bytes_a), bytes_to_vec(vec_bytes_b)))


def batch_cosine_similarity(query_bytes: bytes,
                            candidate_bytes_list: list[bytes]) -> np.ndarray:
    """Compute cosine similarity between one query and many candidates.
    Uses a single BLAS matrix-vector multiply instead of N individual dot products.
    Returns ndarray of similarities (same length as candidate_bytes_list).
    Vectors must be L2-normalized (dot product = cosine similarity)."""
    if not candidate_bytes_list:
        return np.array([], dtype=np.float32)
    query = bytes_to_vec(query_bytes)
    # Stack all candidate vectors into a (N, dim) matrix — single allocation
    matrix = np.vstack([bytes_to_vec(b) for b in candidate_bytes_list])
    # Single BLAS dgemv: (N, 384) @ (384,) → (N,)
    return matrix @ query


def embedding_available() -> bool:
    """Check if embedding model is available."""
    return get_model() is not None


def warmup_async() -> bool:
    """Kick off model loading in a background thread (fire-and-forget).

    Returns True if a warmup thread was started, False if the model is
    already loaded or disabled (WIZARD_HOOK=1). Call at session_start
    so the first user query doesn't pay the 5-30s model load latency.
    """
    global _model_available
    if _model_available is True:
        return False  # Already loaded
    if os.environ.get("WIZARD_HOOK") == "1":
        return False  # Hooks skip model loading
    import threading

    def _warm():
        try:
            m = get_model()
            if m is not None:
                # Tiny encode primes the tokenizer beyond just model load
                m.encode("warmup", normalize_embeddings=True)
        except Exception:
            pass  # Best-effort

    t = threading.Thread(target=_warm, daemon=True, name="embedding-warmup")
    t.start()
    return True


# Dimension of the embedding vectors (all-MiniLM-L6-v2)
EMBEDDING_DIM = 384
EMBEDDING_BYTES = EMBEDDING_DIM * 4  # float32 = 4 bytes per dim = 1536 bytes
