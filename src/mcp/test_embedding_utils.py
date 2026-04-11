"""Tests for embedding_utils.py — vector math and serialization (no model required)."""

import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import embedding_utils


class TestBytesToVec:
    def test_round_trip(self):
        original = np.array([1.0, 2.0, 3.0], dtype=np.float32)
        vec_bytes = original.tobytes()
        result = embedding_utils.bytes_to_vec(vec_bytes)
        np.testing.assert_array_equal(result, original)

    def test_correct_dtype(self):
        vec = np.zeros(10, dtype=np.float32)
        result = embedding_utils.bytes_to_vec(vec.tobytes())
        assert result.dtype == np.float32


class TestCosineSimilarity:
    def test_identical_vectors(self):
        vec = np.array([1.0, 0.0, 0.0], dtype=np.float32)
        vec_bytes = vec.tobytes()
        sim = embedding_utils.cosine_similarity(vec_bytes, vec_bytes)
        assert abs(sim - 1.0) < 1e-6

    def test_orthogonal_vectors(self):
        a = np.array([1.0, 0.0, 0.0], dtype=np.float32).tobytes()
        b = np.array([0.0, 1.0, 0.0], dtype=np.float32).tobytes()
        sim = embedding_utils.cosine_similarity(a, b)
        assert abs(sim) < 1e-6

    def test_opposite_vectors(self):
        a = np.array([1.0, 0.0], dtype=np.float32).tobytes()
        b = np.array([-1.0, 0.0], dtype=np.float32).tobytes()
        sim = embedding_utils.cosine_similarity(a, b)
        assert abs(sim + 1.0) < 1e-6


class TestBatchCosineSimilarity:
    def test_empty_candidates(self):
        query = np.array([1.0, 0.0], dtype=np.float32).tobytes()
        result = embedding_utils.batch_cosine_similarity(query, [])
        assert len(result) == 0

    def test_single_candidate(self):
        query = np.array([1.0, 0.0], dtype=np.float32).tobytes()
        candidate = np.array([1.0, 0.0], dtype=np.float32).tobytes()
        result = embedding_utils.batch_cosine_similarity(query, [candidate])
        assert len(result) == 1
        assert abs(result[0] - 1.0) < 1e-6

    def test_multiple_candidates(self):
        query = np.array([1.0, 0.0, 0.0], dtype=np.float32).tobytes()
        candidates = [
            np.array([1.0, 0.0, 0.0], dtype=np.float32).tobytes(),
            np.array([0.0, 1.0, 0.0], dtype=np.float32).tobytes(),
            np.array([-1.0, 0.0, 0.0], dtype=np.float32).tobytes(),
        ]
        result = embedding_utils.batch_cosine_similarity(query, candidates)
        assert len(result) == 3
        assert abs(result[0] - 1.0) < 1e-6
        assert abs(result[1]) < 1e-6
        assert abs(result[2] + 1.0) < 1e-6

    def test_result_matches_individual(self):
        query = np.random.randn(384).astype(np.float32)
        query /= np.linalg.norm(query)
        query_bytes = query.tobytes()

        candidates = []
        for _ in range(5):
            c = np.random.randn(384).astype(np.float32)
            c /= np.linalg.norm(c)
            candidates.append(c.tobytes())

        batch = embedding_utils.batch_cosine_similarity(query_bytes, candidates)
        individual = [embedding_utils.cosine_similarity(query_bytes, c) for c in candidates]

        np.testing.assert_allclose(batch, individual, atol=1e-6)


class TestConstants:
    def test_embedding_dim(self):
        assert embedding_utils.EMBEDDING_DIM == 384

    def test_embedding_bytes(self):
        assert embedding_utils.EMBEDDING_BYTES == 384 * 4


class TestEmbeddingAvailable:
    def test_returns_bool(self):
        result = embedding_utils.embedding_available()
        assert isinstance(result, bool)


class TestEmbedText:
    def test_returns_none_when_model_unavailable(self, monkeypatch):
        monkeypatch.setattr(embedding_utils, "_model_available", False)
        result = embedding_utils.embed_text("test")
        assert result is None
        # Reset
        monkeypatch.setattr(embedding_utils, "_model_available", None)
