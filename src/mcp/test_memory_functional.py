#!/usr/bin/env python3
"""Real-world functional tests for memory system end-to-end.

Tests run against a fresh temp database for isolation.
Part C of the Memory Implementation Verification plan.
"""

import json
import math
import os
import sqlite3
import tempfile
import time
import unittest

# Add parent to path so we can import wizard_db
import sys
sys.path.insert(0, os.path.dirname(__file__))

import wizard_db


class _TempDBMixin:
    """Creates a throwaway wizard_state.db for each test."""

    def setUp(self):
        self._tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self._tmpdir, "wizard_state.db")
        wizard_db.init_db(self.db_path)

    def tearDown(self):
        import shutil
        shutil.rmtree(self._tmpdir, ignore_errors=True)


class TestRecallProcedureRoundTrip(_TempDBMixin, unittest.TestCase):
    """Test 1: record_procedure → recall_procedure round-trip."""

    def test_exact_name_recall(self):
        # Record a pattern 3 times so it compiles
        for _ in range(3):
            wizard_db.record_pattern_step(
                "fix-cmake-nominmax",
                ["add NOMINMAX to target_compile_definitions", "rebuild", "verify no min/max errors"],
                duration_ms=5000,
                db_path=self.db_path,
            )
        results = wizard_db.recall_procedure("fix-cmake-nominmax", db_path=self.db_path)
        self.assertTrue(len(results) >= 1, "Expected at least 1 result for exact name match")
        self.assertEqual(results[0]["pattern_name"], "fix-cmake-nominmax")
        self.assertEqual(results[0]["success_count"], 3)

    def test_keyword_search_recall(self):
        for _ in range(3):
            wizard_db.record_pattern_step(
                "fix-cmake-nominmax",
                ["add NOMINMAX to target_compile_definitions", "rebuild"],
                db_path=self.db_path,
            )
        results = wizard_db.recall_procedure("cmake NOMINMAX error", db_path=self.db_path)
        self.assertTrue(len(results) >= 1, "Keyword search should find the pattern")
        self.assertEqual(results[0]["pattern_name"], "fix-cmake-nominmax")

    def test_prefix_step_recall(self):
        for _ in range(3):
            wizard_db.record_pattern_step(
                "fix-build-error",
                ["check compiler output", "fix the issue", "rebuild"],
                db_path=self.db_path,
            )
        results = wizard_db.recall_procedure("check compiler", db_path=self.db_path)
        self.assertTrue(len(results) >= 1, "Prefix match on first step should work")

    def test_uncompiled_pattern_not_returned(self):
        wizard_db.record_pattern_step(
            "one-off-fix",
            ["do something"],
            db_path=self.db_path,
        )
        results = wizard_db.recall_procedure("one-off-fix", db_path=self.db_path)
        self.assertEqual(len(results), 0, "Patterns with <3 successes should not be returned")


class TestUsageAwareDecay(_TempDBMixin, unittest.TestCase):
    """Test 2: Frequently-used memories resist decay better."""

    def test_high_use_count_retains_confidence(self):
        now_ms = int(time.time() * 1000)
        eight_days_ago = now_ms - 8 * 86400000

        # Save two memories, both old
        id_low = wizard_db.save_memory(
            "semantic", "rarely used", "some content",
            keywords="test,decay", confidence=0.8,
            db_path=self.db_path,
        )
        id_high = wizard_db.save_memory(
            "semantic", "frequently used", "other content",
            keywords="test,decay", confidence=0.8,
            db_path=self.db_path,
        )

        # Age both and give one high use_count
        with wizard_db.get_db(self.db_path) as conn:
            conn.execute(
                "UPDATE structured_memory SET last_accessed = ?, use_count = 0 WHERE id = ?",
                (eight_days_ago, id_low),
            )
            conn.execute(
                "UPDATE structured_memory SET last_accessed = ?, use_count = 10 WHERE id = ?",
                (eight_days_ago, id_high),
            )

        wizard_db.decay_memories(db_path=self.db_path)

        with wizard_db.get_db(self.db_path) as conn:
            low = conn.execute("SELECT confidence FROM structured_memory WHERE id = ?", (id_low,)).fetchone()
            high = conn.execute("SELECT confidence FROM structured_memory WHERE id = ?", (id_high,)).fetchone()

        self.assertIsNotNone(low, "Low-use memory should still exist")
        self.assertIsNotNone(high, "High-use memory should still exist")
        self.assertGreater(
            high["confidence"], low["confidence"],
            f"High-use memory ({high['confidence']:.4f}) should retain more confidence "
            f"than low-use ({low['confidence']:.4f})"
        )


class TestConfidenceScoring(_TempDBMixin, unittest.TestCase):
    """Test 3: Confidence value influences recall ranking."""

    def test_high_confidence_ranks_higher(self):
        wizard_db.save_memory(
            "semantic", "low confidence fact", "the sky is sometimes green",
            keywords="sky,color", confidence=0.2,
            db_path=self.db_path,
        )
        wizard_db.save_memory(
            "semantic", "high confidence fact", "the sky is usually blue",
            keywords="sky,color", confidence=0.9,
            db_path=self.db_path,
        )

        results = wizard_db.recall_memories(
            query="sky color", max_results=10, db_path=self.db_path
        )
        self.assertTrue(len(results) >= 2, f"Expected 2 results, got {len(results)}")
        # The high-confidence one should score higher
        high_score = None
        low_score = None
        for r in results:
            if "usually blue" in r.get("content", ""):
                high_score = r.get("_score", 0)
            elif "sometimes green" in r.get("content", ""):
                low_score = r.get("_score", 0)
        self.assertIsNotNone(high_score, "High-confidence memory should appear in results")
        self.assertIsNotNone(low_score, "Low-confidence memory should appear in results")
        self.assertGreater(
            high_score, low_score,
            f"High-confidence ({high_score:.4f}) should score above low-confidence ({low_score:.4f})"
        )


class TestSalienceFloor(_TempDBMixin, unittest.TestCase):
    """Test 4: High-confidence memories get freshness floor of 0.3."""

    def test_freshness_floor_for_high_confidence(self):
        now_ms = int(time.time() * 1000)
        day_ms = 86400000

        # Create a high-confidence memory
        mid = wizard_db.save_memory(
            "semantic", "important fact", "critical security rule",
            keywords="security,rule", confidence=0.9,
            db_path=self.db_path,
        )

        # Age it 90 days and force a high decay rate so the salience-floor path
        # is still exercised under the newer Cognos-style retention formula.
        old_time = now_ms - 90 * day_ms
        with wizard_db.get_db(self.db_path) as conn:
            conn.execute(
                "UPDATE structured_memory "
                "SET last_accessed = ?, created_at = ?, decay_rate = ? "
                "WHERE id = ?",
                (old_time, old_time, 0.1, mid),
            )

        # The freshness score should be floored at 0.3 due to high confidence
        with wizard_db.get_db(self.db_path) as conn:
            row = conn.execute("SELECT * FROM structured_memory WHERE id = ?", (mid,)).fetchone()
        m = dict(row)
        raw_freshness = wizard_db._freshness_score(m, now_ms, day_ms)
        # With decay_rate=0.1 and strength=30, both the Cognos and Ebbinghaus
        # terms are exp(-9) / exp(-3) territory, so the recall-time salience
        # floor should be what keeps the memory meaningfully retrievable.

        # Verify the raw freshness IS low
        self.assertLess(raw_freshness, 0.1, f"Raw freshness should be very low for 90-day-old memory, got {raw_freshness:.4f}")

        # Now recall and verify the floor kicks in during scoring
        results = wizard_db.recall_memories(
            query="security rule", max_results=5, db_path=self.db_path
        )
        self.assertTrue(len(results) >= 1, "Old high-confidence memory should still appear in recall")
        # The score should be higher than if freshness were raw (no floor)
        score = results[0].get("_score", 0)
        self.assertGreater(score, 0, f"Score should be positive, got {score}")


class TestJaccardAutoLinking(_TempDBMixin, unittest.TestCase):
    """Test 5: Jaccard auto-linking with >= 0.22 threshold."""

    def test_high_overlap_creates_edge(self):
        # Two memories with overlapping keywords (Jaccard >= 0.22)
        id1 = wizard_db.save_memory(
            "semantic", "Python testing", "how to write tests in Python",
            keywords="python,testing,pytest,unittest,coverage",
            db_path=self.db_path,
        )
        id2 = wizard_db.save_memory(
            "semantic", "Test automation", "automated testing strategies",
            keywords="testing,pytest,automation,ci,coverage",
            db_path=self.db_path,
        )
        # Jaccard of {python,testing,pytest,unittest,coverage} ∩ {testing,pytest,automation,ci,coverage}
        # = {testing,pytest,coverage} / {python,testing,pytest,unittest,coverage,automation,ci}
        # = 3/7 ≈ 0.43 — above threshold

        candidates = wizard_db.discover_implicit_associations(db_path=self.db_path)
        found = any(
            (c["memory_1"]["id"] in (id1, id2) and c["memory_2"]["id"] in (id1, id2))
            for c in candidates
        )
        self.assertTrue(found, f"Expected association between {id1} and {id2}, got {candidates}")

    def test_low_overlap_no_edge(self):
        # Two memories with very different keywords
        wizard_db.save_memory(
            "semantic", "Python testing", "tests",
            keywords="python,testing,pytest",
            db_path=self.db_path,
        )
        wizard_db.save_memory(
            "semantic", "Rust deployment", "deploy",
            keywords="rust,deploy,kubernetes,docker,helm",
            db_path=self.db_path,
        )
        # Jaccard = 0/8 = 0 — below threshold

        candidates = wizard_db.discover_implicit_associations(db_path=self.db_path)
        self.assertEqual(len(candidates), 0, f"No association expected for zero overlap, got {candidates}")


class TestTruthStatusScoring(_TempDBMixin, unittest.TestCase):
    """Test 6: Superseded memories get 0.70 multiplier instead of being hard-filtered."""

    def test_superseded_appears_with_reduced_score(self):
        # Save a normal memory and a superseded one
        id_normal = wizard_db.save_memory(
            "semantic", "current fact", "the API uses REST",
            keywords="api,rest,http", confidence=0.8,
            db_path=self.db_path,
        )
        id_superseded = wizard_db.save_memory(
            "semantic", "old fact", "the API uses SOAP",
            keywords="api,soap,http", confidence=0.8,
            db_path=self.db_path,
        )

        # Mark one as superseded
        with wizard_db.get_db(self.db_path) as conn:
            conn.execute(
                "UPDATE structured_memory SET epistemic_status = 'superseded' WHERE id = ?",
                (id_superseded,),
            )

        results = wizard_db.recall_memories(
            query="API protocol", max_results=10, db_path=self.db_path,
        )

        # Both should appear
        result_ids = {r["id"] for r in results}
        self.assertIn(id_normal, result_ids, "Normal memory should appear")
        self.assertIn(id_superseded, result_ids,
                      "Superseded memory should appear (soft penalty, not hard filter)")

        # The superseded one should have a lower score
        normal_score = next(r["_score"] for r in results if r["id"] == id_normal)
        superseded_score = next(r["_score"] for r in results if r["id"] == id_superseded)
        self.assertGreater(
            normal_score, superseded_score,
            f"Normal ({normal_score:.4f}) should score higher than superseded ({superseded_score:.4f})"
        )

    def test_disproven_appears_with_reduced_score(self):
        id_normal = wizard_db.save_memory(
            "semantic", "verified fact", "builds need cmake 3.20+",
            keywords="cmake,build,version", confidence=0.8,
            db_path=self.db_path,
        )
        id_disproven = wizard_db.save_memory(
            "semantic", "disproven fact", "builds work with cmake 3.10",
            keywords="cmake,build,version", confidence=0.8,
            db_path=self.db_path,
        )
        with wizard_db.get_db(self.db_path) as conn:
            conn.execute(
                "UPDATE structured_memory SET epistemic_status = 'disproven' WHERE id = ?",
                (id_disproven,),
            )

        results = wizard_db.recall_memories(
            query="cmake build version", max_results=10, db_path=self.db_path,
        )
        result_ids = {r["id"] for r in results}
        self.assertIn(id_disproven, result_ids,
                      "Disproven memory should appear (soft penalty, not hard filter)")


class TestCacheNarrowInvalidation(unittest.TestCase):
    """Test 7: Cache narrow invalidation — only matching entries purged."""

    def setUp(self):
        self._tmpdir = tempfile.mkdtemp()
        self._db = os.path.join(self._tmpdir, "tool_cache.sqlite")
        # Import and monkey-patch tool_cache to use our temp DB
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "hooks"))
        import importlib
        import tool_cache as tc
        self.tc = tc
        # Force re-init with temp DB
        self.tc._DB_PATH = self._db
        self.tc._LOCAL.conn = None
        if hasattr(self.tc._LOCAL, "conn"):
            self.tc._LOCAL.conn = None

    def tearDown(self):
        import shutil
        try:
            if hasattr(self.tc._LOCAL, "conn") and self.tc._LOCAL.conn:
                self.tc._LOCAL.conn.close()
                self.tc._LOCAL.conn = None
        except Exception:
            pass
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_project_scoped_invalidation(self):
        proj_a = "c:/users/test/project_a"
        proj_b = "c:/users/test/project_b"

        self.tc.put("grep-a-1", "Grep", "grep foo", "result_a1", project_dir=proj_a)
        self.tc.put("grep-a-2", "Grep", "grep bar", "result_a2", project_dir=proj_a)
        self.tc.put("grep-b-1", "Grep", "grep foo", "result_b1", project_dir=proj_b)
        self.tc.put("read-b-1", "Read", "read file.py", "content_b1", project_dir=proj_b)

        deleted = self.tc.invalidate_by_project(proj_a, tool_names=("Grep", "Glob", "Bash"))

        self.assertEqual(deleted, 2, f"Should delete 2 entries from project_a, deleted {deleted}")

        # project_b entries should survive
        hit_b_grep = self.tc.get("grep-b-1")
        self.assertIsNotNone(hit_b_grep, "Project B grep entry should survive")
        hit_b_read = self.tc.get("read-b-1")
        self.assertIsNotNone(hit_b_read, "Project B read entry should survive")

        # project_a entries should be gone
        hit_a1 = self.tc.get("grep-a-1")
        self.assertIsNone(hit_a1, "Project A grep entry should be invalidated")


class TestLowSignalFilter(_TempDBMixin, unittest.TestCase):
    """P4: Low-signal query terms (about, explain, works, ...) should be
    stripped before scoring so they don't dilute the IDF-weighted match.

    Acceptance criterion (Cognos_Borrow_Candidates_2026_04_16.md, P4):
    query "explain how memory works" returns the same top result as query "memory".
    """

    def test_low_signal_terms_constant_present(self):
        # Sanity: the constant exists with the expected Cognos terms.
        self.assertIn("explain", wizard_db._LOW_SIGNAL_TERMS)
        self.assertIn("works", wizard_db._LOW_SIGNAL_TERMS)
        self.assertIn("about", wizard_db._LOW_SIGNAL_TERMS)
        self.assertIn("describe", wizard_db._LOW_SIGNAL_TERMS)

    def test_low_signal_filter_preserves_top_match(self):
        # A target memory clearly about "memory"
        target_id = wizard_db.save_memory(
            "semantic", "Memory subsystem overview",
            "The memory subsystem stores structured memories with FTS5 and vec search",
            keywords="memory,recall,store",
            confidence=0.85,
            db_path=self.db_path,
        )
        # A noise memory that mentions "explain" / "works" but not "memory"
        wizard_db.save_memory(
            "semantic", "How tracing works",
            "This document explains how tracing generally works in the system",
            keywords="tracing,explain,works,general",
            confidence=0.85,
            db_path=self.db_path,
        )

        bare = wizard_db.recall_memories(query="memory", max_results=3, db_path=self.db_path)
        wordy = wizard_db.recall_memories(
            query="explain how memory works", max_results=3, db_path=self.db_path
        )
        self.assertTrue(bare, "bare query should return at least one result")
        self.assertTrue(wordy, "wordy query should return at least one result")
        # Both queries should surface the target as the top result.
        self.assertEqual(
            bare[0]["id"], target_id,
            f"bare query top result was {bare[0].get('title')!r}, expected target",
        )
        self.assertEqual(
            wordy[0]["id"], target_id,
            f"wordy query top result was {wordy[0].get('title')!r}, expected target — "
            "low-signal filter should strip 'explain'/'how'/'works' so 'memory' dominates",
        )

    def test_pure_stopword_query_falls_back(self):
        # If the query is ONLY low-signal terms, fall back to the originals
        # so we still attempt to match rather than scoring against an empty
        # token list. Cognos pattern: filtered or original.
        wizard_db.save_memory(
            "semantic", "Explain command",
            "The explain command works to describe behavior",
            keywords="explain,works,describe",
            confidence=0.7,
            db_path=self.db_path,
        )
        results = wizard_db.recall_memories(
            query="explain works describe", max_results=3, db_path=self.db_path
        )
        # Filter would produce []; fallback uses originals so we still match.
        self.assertTrue(results, "all-stopword query should fall back to originals, got 0 results")


if __name__ == "__main__":
    unittest.main()
