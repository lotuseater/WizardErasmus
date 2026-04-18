"""Unit tests for T3.2 — neighbor-support reranking in recall_memories.

The `_neighbor_rerank` helper is pure (mutates a scored list based on
memory_edges). We test it directly against a tempfile DB so we don't
need to drive the full recall_memories tier switching.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _mk_mem(db, title: str, content: str, score: float) -> dict:
    """Insert a bare minimum structured_memory row, return a scored-candidate dict."""
    now = 1_700_000_000_000
    with db.get_db() as conn:
        cur = conn.execute(
            "INSERT INTO structured_memory "
            "(memory_type, title, content, confidence, created_at, last_accessed, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("episodic", title, content, 0.8, now, now, "test")
        )
        rowid = cur.lastrowid
    return {"id": rowid, "title": title, "content": content,
            "_score": score, "_score_breakdown": {"tier": "stub"}}


class NeighborRerankTests(unittest.TestCase):

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.environ["WIZARD_DB"] = self.db_path
        os.environ.pop("WIZARD_NEIGHBOR_RERANK", None)
        os.environ["WIZARD_NEIGHBOR_RERANK_ALPHA"] = "0.10"
        os.environ["WIZARD_NEIGHBOR_RERANK_TOP_N"] = "30"
        for mod in ("wizard_db",):
            if mod in sys.modules:
                del sys.modules[mod]
        import wizard_db  # type: ignore
        wizard_db.init_db(self.db_path)
        self.db = wizard_db

    def tearDown(self):
        try:
            os.remove(self.db_path)
        except OSError:
            pass
        # Clean up env vars so sibling test files don't inherit leaked state.
        for key in ("WIZARD_DB", "WIZARD_NEIGHBOR_RERANK",
                    "WIZARD_NEIGHBOR_RERANK_ALPHA",
                    "WIZARD_NEIGHBOR_RERANK_TOP_N"):
            os.environ.pop(key, None)

    def _rerank(self, scored):
        with self.db.get_db() as conn:
            self.db._neighbor_rerank(conn, scored)

    # ── correctness ────────────────────────────────────────────────────

    def test_no_edges_no_change(self):
        a = _mk_mem(self.db, "a", "ac", 0.80)
        b = _mk_mem(self.db, "b", "bc", 0.60)
        scored = [a, b]
        before = [m["_score"] for m in scored]
        self._rerank(scored)
        after = [m["_score"] for m in scored]
        self.assertEqual(before, after)
        # Breakdown untouched
        self.assertNotIn("neighbor_support", a["_score_breakdown"])

    def test_connected_candidate_gets_boost(self):
        a = _mk_mem(self.db, "a", "ac", 0.80)
        b = _mk_mem(self.db, "b", "bc", 0.60)
        # A points at B with weight 0.9
        self.db.add_edge(a["id"], b["id"], "similar_to", 0.9, self.db_path)
        scored = [a, b]
        self._rerank(scored)
        # `a` has an outgoing edge to `b`, so `a` is boosted by α * 0.9 * b._score
        # = 0.10 * 0.9 * 0.60 = 0.054
        self.assertAlmostEqual(a["_score"], 0.80 + 0.054, places=4)
        self.assertEqual(a["_score_breakdown"]["neighbor_support"],
                         round(0.9 * 0.60, 4))
        # `b` has no outgoing edge (edge goes a→b, not b→a), no boost.
        self.assertEqual(b["_score"], 0.60)

    def test_bidirectional_edges_both_boost(self):
        a = _mk_mem(self.db, "a", "ac", 0.80)
        b = _mk_mem(self.db, "b", "bc", 0.60)
        self.db.add_bidirectional_edge(a["id"], b["id"], "similar_to", 0.9, self.db_path)
        scored = [a, b]
        self._rerank(scored)
        self.assertGreater(a["_score"], 0.80)
        self.assertGreater(b["_score"], 0.60)

    def test_edge_to_out_of_set_memory_ignored(self):
        # a and b are in the scored set; c is NOT. Edge a→c should be ignored.
        a = _mk_mem(self.db, "a", "ac", 0.80)
        b = _mk_mem(self.db, "b", "bc", 0.60)
        c = _mk_mem(self.db, "c", "cc", 0.99)
        self.db.add_edge(a["id"], c["id"], "similar_to", 0.9, self.db_path)
        scored = [a, b]  # c excluded
        self._rerank(scored)
        self.assertEqual(a["_score"], 0.80)

    def test_reranking_can_reorder(self):
        # b starts below a, but b has 2 in-set neighbors while a has 0.
        a = _mk_mem(self.db, "a", "ac", 0.80)
        b = _mk_mem(self.db, "b", "bc", 0.70)
        c = _mk_mem(self.db, "c", "cc", 0.65)
        d = _mk_mem(self.db, "d", "dc", 0.60)
        # b connects to c and d (strong neighbors)
        self.db.add_edge(b["id"], c["id"], "similar_to", 0.9, self.db_path)
        self.db.add_edge(b["id"], d["id"], "similar_to", 0.9, self.db_path)
        # Use α=1.0 to make the reordering deterministic/visible.
        os.environ["WIZARD_NEIGHBOR_RERANK_ALPHA"] = "1.0"
        import importlib
        importlib.reload(self.db)
        self.db.init_db(self.db_path)
        scored = [a, b, c, d]
        scored.sort(key=lambda m: m["_score"], reverse=True)
        with self.db.get_db() as conn:
            self.db._neighbor_rerank(conn, scored)
        # b's support = 0.9*0.65 + 0.9*0.60 = 1.125; final b = 0.70+1.125 = 1.825 > a (0.80)
        self.assertEqual(scored[0]["id"], b["id"])
        os.environ["WIZARD_NEIGHBOR_RERANK_ALPHA"] = "0.10"

    def test_disabled_via_env(self):
        os.environ["WIZARD_NEIGHBOR_RERANK"] = "0"
        import importlib
        importlib.reload(self.db)
        self.db.init_db(self.db_path)
        a = _mk_mem(self.db, "a", "ac", 0.80)
        b = _mk_mem(self.db, "b", "bc", 0.60)
        self.db.add_edge(a["id"], b["id"], "similar_to", 0.9, self.db_path)
        scored = [a, b]
        before = [m["_score"] for m in scored]
        with self.db.get_db() as conn:
            self.db._neighbor_rerank(conn, scored)
        after = [m["_score"] for m in scored]
        self.assertEqual(before, after)
        os.environ.pop("WIZARD_NEIGHBOR_RERANK", None)

    def test_top_n_bounds_rerank(self):
        # With top_n=2 and 4 candidates, only the first 2 get considered.
        a = _mk_mem(self.db, "a", "ac", 0.90)
        b = _mk_mem(self.db, "b", "bc", 0.80)
        c = _mk_mem(self.db, "c", "cc", 0.20)
        d = _mk_mem(self.db, "d", "dc", 0.10)
        # c-d are similar to each other but OUTSIDE the top_n=2 window.
        self.db.add_edge(c["id"], d["id"], "similar_to", 0.9, self.db_path)
        os.environ["WIZARD_NEIGHBOR_RERANK_TOP_N"] = "2"
        import importlib
        importlib.reload(self.db)
        self.db.init_db(self.db_path)
        scored = [a, b, c, d]
        with self.db.get_db() as conn:
            self.db._neighbor_rerank(conn, scored)
        # c's score must NOT be boosted because c is outside top-2
        self.assertEqual(c["_score"], 0.20)
        os.environ["WIZARD_NEIGHBOR_RERANK_TOP_N"] = "30"

    def test_empty_scored_list_is_safe(self):
        scored = []
        with self.db.get_db() as conn:
            self.db._neighbor_rerank(conn, scored)
        self.assertEqual(scored, [])

    def test_single_candidate_is_safe(self):
        a = _mk_mem(self.db, "a", "ac", 0.80)
        scored = [a]
        with self.db.get_db() as conn:
            self.db._neighbor_rerank(conn, scored)
        self.assertEqual(a["_score"], 0.80)


if __name__ == "__main__":
    unittest.main()
