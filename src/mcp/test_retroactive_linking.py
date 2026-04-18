"""Unit tests for T3.4 — A-MEM retroactive linking in save_memory.

The `_retroactive_link` helper fires after every INSERT. It finds the top-K
most cosine-similar existing memories in the same project_scope and creates
bidirectional `similar_to` edges weighted by the cosine similarity.

Tests use synthetic embeddings (stubbed `_get_embedding_mod`) to avoid loading
sentence-transformers; the critic is pure numerics once the embedding is
produced.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np


HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _vec_bytes(*vals: float) -> bytes:
    """Pack floats into an L2-normalized float32 byte vector of length 384."""
    arr = np.zeros(384, dtype=np.float32)
    for i, v in enumerate(vals):
        arr[i] = float(v)
    n = float(np.linalg.norm(arr))
    if n > 0:
        arr = arr / n
    return arr.astype(np.float32).tobytes()


class _StubEmbedMod:
    """Maps (title . content) → preselected embedding. Defaults to zeros."""

    def __init__(self, table: dict):
        self.table = table

    def embed_text(self, text: str):
        return self.table.get(text, _vec_bytes(1.0))


class RetroactiveLinkingTests(unittest.TestCase):

    def setUp(self):
        # Fresh DB per test
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.db_path = path
        # Force module reimport so env-var reads in module scope are fresh
        for mod in ("wizard_db",):
            if mod in sys.modules:
                del sys.modules[mod]
        os.environ.pop("WIZARD_RETROACTIVE_LINKING", None)
        os.environ["WIZARD_RETROACTIVE_LINK_THRESHOLD"] = "0.70"
        os.environ["WIZARD_RETROACTIVE_LINK_TOP_K"] = "5"
        import wizard_db  # type: ignore
        wizard_db.init_db(self.db_path)
        self.wizard_db = wizard_db

    def tearDown(self):
        try:
            os.remove(self.db_path)
        except OSError:
            pass
        for key in ("WIZARD_DB", "WIZARD_RETROACTIVE_LINKING",
                    "WIZARD_RETROACTIVE_LINK_THRESHOLD",
                    "WIZARD_RETROACTIVE_LINK_TOP_K"):
            os.environ.pop(key, None)

    def _get_edges(self, memory_id: int):
        with self.wizard_db.get_db(self.db_path) as conn:
            return conn.execute(
                "SELECT source_id, target_id, relationship, weight "
                "FROM memory_edges WHERE source_id = ? OR target_id = ?",
                (memory_id, memory_id)
            ).fetchall()

    # ── core behavior ──────────────────────────────────────────────────

    def test_first_memory_creates_no_edges(self):
        # A lone memory has nothing to link to.
        table = {"hello. world": _vec_bytes(1.0, 0.1)}
        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_StubEmbedMod(table)):
            mid = self.wizard_db.save_memory(
                "episodic", "hello", "world",
                project_scope="proj", db_path=self.db_path)
        self.assertEqual(self._get_edges(mid), [])

    def test_similar_neighbor_gets_bidirectional_edge(self):
        # Two near-parallel vectors → cos > 0.99 → bidirectional edges.
        a = _vec_bytes(1.0, 0.05)
        b = _vec_bytes(1.0, 0.06)
        table = {"a. text a": a, "b. text b": b}
        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_StubEmbedMod(table)):
            id_a = self.wizard_db.save_memory(
                "episodic", "a", "text a",
                project_scope="proj", db_path=self.db_path)
            id_b = self.wizard_db.save_memory(
                "episodic", "b", "text b",
                project_scope="proj", db_path=self.db_path)

        edges = self._get_edges(id_b)
        rels = {(r["source_id"], r["target_id"]) for r in edges}
        self.assertIn((id_a, id_b), rels)
        self.assertIn((id_b, id_a), rels)
        for r in edges:
            self.assertEqual(r["relationship"], "similar_to")
            self.assertGreater(r["weight"], 0.99)

    def test_orthogonal_neighbor_yields_no_edges(self):
        # Orthogonal vectors → cos = 0 → below threshold (0.70) → no edges.
        table = {
            "a. text a": _vec_bytes(1.0, 0.0),  # axis 0
            "b. text b": _vec_bytes(0.0, 1.0),  # axis 1
        }
        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_StubEmbedMod(table)):
            self.wizard_db.save_memory(
                "episodic", "a", "text a",
                project_scope="proj", db_path=self.db_path)
            id_b = self.wizard_db.save_memory(
                "episodic", "b", "text b",
                project_scope="proj", db_path=self.db_path)
        self.assertEqual(self._get_edges(id_b), [])

    def test_top_k_cap_is_respected(self):
        # 7 similar memories; cap should keep only the top 5 by similarity.
        os.environ["WIZARD_RETROACTIVE_LINK_TOP_K"] = "5"
        # Force module to pick up new env var
        import importlib
        importlib.reload(self.wizard_db)
        self.wizard_db.init_db(self.db_path)

        # Produce 7 vectors with descending similarity to the 8th (query) vector
        # All have positive axis-0 components (cos > 0.70), spread by axis-1.
        table = {}
        ids = []
        for i in range(7):
            title = f"m{i}"
            content = f"c{i}"
            # axis-0 dominant, small axis-1 jitter keeps cos high but distinct
            table[f"{title}. {content}"] = _vec_bytes(1.0, 0.01 * i)
        table["query. query text"] = _vec_bytes(1.0, 0.005)

        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_StubEmbedMod(table)):
            for i in range(7):
                self.wizard_db.save_memory(
                    "episodic", f"m{i}", f"c{i}",
                    project_scope="proj", db_path=self.db_path)
            qid = self.wizard_db.save_memory(
                "episodic", "query", "query text",
                project_scope="proj", db_path=self.db_path)

        # Outgoing 'similar_to' edges from the query — should be exactly 5.
        with self.wizard_db.get_db(self.db_path) as conn:
            out = conn.execute(
                "SELECT target_id FROM memory_edges "
                "WHERE source_id = ? AND relationship = 'similar_to'",
                (qid,)
            ).fetchall()
        self.assertEqual(len(out), 5)

    def test_disabled_via_env_var(self):
        os.environ["WIZARD_RETROACTIVE_LINKING"] = "0"
        import importlib
        importlib.reload(self.wizard_db)
        self.wizard_db.init_db(self.db_path)

        table = {
            "a. text a": _vec_bytes(1.0, 0.05),
            "b. text b": _vec_bytes(1.0, 0.06),
        }
        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_StubEmbedMod(table)):
            self.wizard_db.save_memory(
                "episodic", "a", "text a",
                project_scope="proj", db_path=self.db_path)
            id_b = self.wizard_db.save_memory(
                "episodic", "b", "text b",
                project_scope="proj", db_path=self.db_path)
        # Even though vectors are near-parallel, linking is disabled → 0 edges.
        self.assertEqual(self._get_edges(id_b), [])
        # Restore for other tests
        os.environ.pop("WIZARD_RETROACTIVE_LINKING", None)

    def test_no_embedding_no_edges(self):
        # Embeddings unavailable (embed_text returns None) → helper is a no-op.

        class _NullMod:
            def embed_text(self, _text):
                return None

        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_NullMod()):
            self.wizard_db.save_memory(
                "episodic", "a", "text a",
                project_scope="proj", db_path=self.db_path)
            id_b = self.wizard_db.save_memory(
                "episodic", "b", "text b",
                project_scope="proj", db_path=self.db_path)
        self.assertEqual(self._get_edges(id_b), [])

    def test_project_scope_isolation(self):
        # A similar memory in a different *non-null* scope must NOT be linked.
        table = {
            "a. text a": _vec_bytes(1.0, 0.05),
            "b. text b": _vec_bytes(1.0, 0.06),
        }
        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_StubEmbedMod(table)):
            self.wizard_db.save_memory(
                "episodic", "a", "text a",
                project_scope="proj-X", db_path=self.db_path)
            id_b = self.wizard_db.save_memory(
                "episodic", "b", "text b",
                project_scope="proj-Y", db_path=self.db_path)
        self.assertEqual(self._get_edges(id_b), [])

    def test_global_scope_links_to_global(self):
        # Both memories are project_scope=NULL (global) → should link.
        table = {
            "a. text a": _vec_bytes(1.0, 0.05),
            "b. text b": _vec_bytes(1.0, 0.06),
        }
        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_StubEmbedMod(table)):
            self.wizard_db.save_memory(
                "episodic", "a", "text a",
                project_scope=None, db_path=self.db_path)
            id_b = self.wizard_db.save_memory(
                "episodic", "b", "text b",
                project_scope=None, db_path=self.db_path)
        edges = self._get_edges(id_b)
        self.assertGreaterEqual(len(edges), 2)

    def test_duplicate_save_updates_weight_not_duplicates_row(self):
        # Saving a third very-similar memory should UPDATE existing edges,
        # not raise IntegrityError.
        table = {
            "a. a1": _vec_bytes(1.0, 0.01),
            "b. b1": _vec_bytes(1.0, 0.02),
            "c. c1": _vec_bytes(1.0, 0.015),
        }
        with mock.patch.object(self.wizard_db, "_get_embedding_mod",
                               return_value=_StubEmbedMod(table)):
            id_a = self.wizard_db.save_memory(
                "episodic", "a", "a1",
                project_scope="proj", db_path=self.db_path)
            id_b = self.wizard_db.save_memory(
                "episodic", "b", "b1",
                project_scope="proj", db_path=self.db_path)
            id_c = self.wizard_db.save_memory(
                "episodic", "c", "c1",
                project_scope="proj", db_path=self.db_path)
        # Uniqueness: no duplicate (src,tgt,rel) triples.
        with self.wizard_db.get_db(self.db_path) as conn:
            rows = conn.execute(
                "SELECT source_id, target_id, relationship, COUNT(*) as n "
                "FROM memory_edges "
                "GROUP BY source_id, target_id, relationship "
                "HAVING n > 1"
            ).fetchall()
        self.assertEqual(len(rows), 0, f"duplicate edge rows: {list(rows)}")


if __name__ == "__main__":
    unittest.main()
