"""Tests for embedding_utils.py — vector math and serialization (no model required)."""

import os
import sys
from array import array
import random

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import embedding_utils


def _vec(values):
    return array("f", [float(v) for v in values])


def _normalize(values):
    norm = sum(float(v) * float(v) for v in values) ** 0.5
    return [float(v) / norm for v in values]


class TestBytesToVec:
    def test_round_trip(self):
        original = _vec([1.0, 2.0, 3.0])
        vec_bytes = original.tobytes()
        result = embedding_utils.bytes_to_vec(vec_bytes)
        assert list(result) == pytest.approx(list(original))

    def test_correct_dtype(self):
        vec = _vec([0.0] * 10)
        result = embedding_utils.bytes_to_vec(vec.tobytes())
        if hasattr(result, "dtype"):
            assert str(result.dtype) == "float32"
        else:
            assert result.typecode == "f"


class TestCosineSimilarity:
    def test_identical_vectors(self):
        vec = _vec([1.0, 0.0, 0.0])
        vec_bytes = vec.tobytes()
        sim = embedding_utils.cosine_similarity(vec_bytes, vec_bytes)
        assert abs(sim - 1.0) < 1e-6

    def test_orthogonal_vectors(self):
        a = _vec([1.0, 0.0, 0.0]).tobytes()
        b = _vec([0.0, 1.0, 0.0]).tobytes()
        sim = embedding_utils.cosine_similarity(a, b)
        assert abs(sim) < 1e-6

    def test_opposite_vectors(self):
        a = _vec([1.0, 0.0]).tobytes()
        b = _vec([-1.0, 0.0]).tobytes()
        sim = embedding_utils.cosine_similarity(a, b)
        assert abs(sim + 1.0) < 1e-6


class TestBatchCosineSimilarity:
    def test_empty_candidates(self):
        query = _vec([1.0, 0.0]).tobytes()
        result = embedding_utils.batch_cosine_similarity(query, [])
        assert len(result) == 0

    def test_single_candidate(self):
        query = _vec([1.0, 0.0]).tobytes()
        candidate = _vec([1.0, 0.0]).tobytes()
        result = embedding_utils.batch_cosine_similarity(query, [candidate])
        assert len(result) == 1
        assert abs(result[0] - 1.0) < 1e-6

    def test_multiple_candidates(self):
        query = _vec([1.0, 0.0, 0.0]).tobytes()
        candidates = [
            _vec([1.0, 0.0, 0.0]).tobytes(),
            _vec([0.0, 1.0, 0.0]).tobytes(),
            _vec([-1.0, 0.0, 0.0]).tobytes(),
        ]
        result = embedding_utils.batch_cosine_similarity(query, candidates)
        assert len(result) == 3
        assert abs(result[0] - 1.0) < 1e-6
        assert abs(result[1]) < 1e-6
        assert abs(result[2] + 1.0) < 1e-6

    def test_result_matches_individual(self):
        query = _vec(_normalize([random.uniform(-1.0, 1.0) for _ in range(384)]))
        query_bytes = query.tobytes()

        candidates = []
        for _ in range(5):
            candidate = _vec(_normalize([random.uniform(-1.0, 1.0) for _ in range(384)]))
            candidates.append(candidate.tobytes())

        batch = embedding_utils.batch_cosine_similarity(query_bytes, candidates)
        individual = [embedding_utils.cosine_similarity(query_bytes, c) for c in candidates]
        assert list(batch) == pytest.approx(individual, abs=1e-6)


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
