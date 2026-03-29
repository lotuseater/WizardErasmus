#!/usr/bin/env python3
"""Tests for cross-instance memory sharing (v9).

Tests: instance-scoped DBs, visibility, save/recall scoped,
broadcast/receive, share private→global, cross_project_search visibility.
"""

import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wizard_db


class TestCrossInstanceMemory(unittest.TestCase):
    """Cross-instance memory sharing tests."""

    def setUp(self):
        """Create temp shared DB and instance DB directory."""
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = self.tmp.name
        self.tmp.close()

        self.instance_dir = tempfile.mkdtemp(prefix="wizard_inst_")
        self._orig_instance_dir = wizard_db.INSTANCE_DB_DIR
        wizard_db.INSTANCE_DB_DIR = self.instance_dir

        wizard_db.init_db(self.db_path)

    def tearDown(self):
        """Clean up temp files."""
        wizard_db.INSTANCE_DB_DIR = self._orig_instance_dir
        try:
            os.unlink(self.db_path)
        except OSError:
            pass
        shutil.rmtree(self.instance_dir, ignore_errors=True)

    # ── Schema / migration tests ────────────────────────────────────

    def test_shared_db_has_instance_columns(self):
        """Shared DB has instance_id and visibility columns after migration."""
        with wizard_db.get_db(self.db_path) as conn:
            info = conn.execute("PRAGMA table_info(structured_memory)").fetchall()
            col_names = [r["name"] for r in info]
            self.assertIn("instance_id", col_names)
            self.assertIn("visibility", col_names)

    def test_shared_db_has_broadcasts_table(self):
        """Shared DB has memory_broadcasts table."""
        with wizard_db.get_db(self.db_path) as conn:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            table_names = [r["name"] for r in tables]
            self.assertIn("memory_broadcasts", table_names)

    # ── Instance DB creation ────────────────────────────────────────

    def test_get_instance_db_path(self):
        """Instance DB path uses sanitized instance ID."""
        path = wizard_db.get_instance_db_path("abc-123")
        self.assertIn("wizard_instance_abc-123.db", path)
        self.assertTrue(os.path.isdir(os.path.dirname(path)))

    def test_init_instance_db(self):
        """Instance DB can be initialized with correct schema."""
        wizard_db.init_instance_db("test-inst")
        db_path = wizard_db.get_instance_db_path("test-inst")
        self.assertTrue(os.path.exists(db_path))
        with wizard_db.get_instance_db("test-inst") as conn:
            info = conn.execute("PRAGMA table_info(structured_memory)").fetchall()
            col_names = [r["name"] for r in info]
            self.assertIn("visibility", col_names)
            self.assertIn("shared_global_id", col_names)

    def test_instance_db_path_sanitizes_id(self):
        """Instance ID with special chars gets sanitized."""
        path = wizard_db.get_instance_db_path("../evil;id")
        self.assertNotIn("..", os.path.basename(path))
        self.assertNotIn(";", os.path.basename(path))

    # ── Private memory save/recall ──────────────────────────────────

    def test_save_memory_private(self):
        """Save to instance-scoped DB returns valid ID."""
        mem_id = wizard_db.save_memory_private(
            instance_id="inst-A",
            memory_type="semantic",
            title="Private fact",
            content="Only inst-A knows this",
            keywords="private,test",
        )
        self.assertIsInstance(mem_id, int)
        self.assertGreater(mem_id, 0)

    def test_recall_instance_memories(self):
        """Recall from instance DB returns private memories."""
        wizard_db.save_memory_private(
            "inst-A", "semantic", "DPI fix",
            "Set PROCESS_PER_MONITOR_DPI_AWARE", keywords="dpi,display")
        wizard_db.save_memory_private(
            "inst-A", "procedural", "Build steps",
            "cmake --preset default && cmake --build build", keywords="build,cmake")

        results = wizard_db.recall_instance_memories("inst-A", query="dpi")
        self.assertGreater(len(results), 0)
        self.assertEqual(results[0]["_source"], "instance:inst-A")
        self.assertEqual(results[0]["_visibility"], "private")
        self.assertIn("dpi", results[0]["title"].lower())

    def test_recall_instance_memories_empty(self):
        """Recall from non-existent instance DB returns empty."""
        results = wizard_db.recall_instance_memories("nonexistent")
        self.assertEqual(results, [])

    def test_private_memories_isolated_between_instances(self):
        """Instance A cannot see instance B's private memories."""
        wizard_db.save_memory_private(
            "inst-A", "semantic", "A's secret", "Only A knows")
        wizard_db.save_memory_private(
            "inst-B", "semantic", "B's secret", "Only B knows")

        a_results = wizard_db.recall_instance_memories("inst-A", query="secret")
        b_results = wizard_db.recall_instance_memories("inst-B", query="secret")

        a_titles = [m["title"] for m in a_results]
        b_titles = [m["title"] for m in b_results]

        self.assertIn("A's secret", a_titles)
        self.assertNotIn("B's secret", a_titles)
        self.assertIn("B's secret", b_titles)
        self.assertNotIn("A's secret", b_titles)

    # ── Scoped recall (private + shared merge) ──────────────────────

    def test_recall_memories_scoped_merges(self):
        """Scoped recall merges private and shared memories."""
        # Private memory in instance DB
        wizard_db.save_memory_private(
            "inst-A", "semantic", "Private insight",
            "Only A knows this insight", keywords="test")

        # Global memory in shared DB
        wizard_db.save_memory(
            memory_type="semantic", title="Global knowledge",
            content="Everyone knows this", keywords="test",
            db_path=self.db_path)

        results = wizard_db.recall_memories_scoped(
            instance_id="inst-A", query="test",
            db_path=self.db_path)

        titles = [m["title"] for m in results]
        self.assertIn("Private insight", titles)
        self.assertIn("Global knowledge", titles)

    def test_recall_memories_scoped_deduplicates(self):
        """Scoped recall deduplicates by title."""
        wizard_db.save_memory_private(
            "inst-A", "semantic", "Same title",
            "Version from instance A")
        wizard_db.save_memory(
            memory_type="semantic", title="Same title",
            content="Version from shared", db_path=self.db_path)

        results = wizard_db.recall_memories_scoped(
            instance_id="inst-A", query="same title",
            db_path=self.db_path)

        same_title_count = sum(1 for m in results if m["title"] == "Same title")
        self.assertEqual(same_title_count, 1)

    def test_recall_memories_scoped_without_instance(self):
        """Scoped recall without instance_id returns only shared."""
        wizard_db.save_memory(
            memory_type="semantic", title="Shared only",
            content="Visible to all", db_path=self.db_path)

        results = wizard_db.recall_memories_scoped(
            query="shared", db_path=self.db_path)

        self.assertGreater(len(results), 0)
        for m in results:
            self.assertEqual(m["_source"], "shared")

    # ── Visibility in shared DB ─────────────────────────────────────

    def test_save_memory_with_visibility(self):
        """Saving with visibility stores it in shared DB correctly."""
        mem_id = wizard_db.save_memory(
            memory_type="semantic", title="Project scoped",
            content="For this project only",
            instance_id="inst-A", visibility="project",
            db_path=self.db_path)

        with wizard_db.get_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT instance_id, visibility FROM structured_memory WHERE id = ?",
                (mem_id,)
            ).fetchone()
            self.assertEqual(row["instance_id"], "inst-A")
            self.assertEqual(row["visibility"], "project")

    def test_default_visibility_is_global(self):
        """Default visibility for shared DB saves is 'global'."""
        mem_id = wizard_db.save_memory(
            memory_type="semantic", title="Default vis",
            content="Should be global", db_path=self.db_path)

        with wizard_db.get_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT visibility FROM structured_memory WHERE id = ?",
                (mem_id,)
            ).fetchone()
            self.assertEqual(row["visibility"], "global")

    # ── Share private → global ──────────────────────────────────────

    def test_share_memory_to_global(self):
        """Sharing copies from instance DB to shared DB."""
        priv_id = wizard_db.save_memory_private(
            "inst-A", "procedural", "Build fix",
            "Always run cmake --preset before build",
            keywords="build,cmake")

        result = wizard_db.share_memory_to_global(
            instance_id="inst-A", memory_id=priv_id,
            visibility="global", db_path=self.db_path)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["instance_memory_id"], priv_id)
        self.assertIn("global_memory_id", result)
        self.assertIn("broadcast_id", result)

        # Verify in shared DB
        global_id = result["global_memory_id"]
        with wizard_db.get_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM structured_memory WHERE id = ?",
                (global_id,)
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["title"], "Build fix")
            self.assertEqual(row["instance_id"], "inst-A")
            self.assertEqual(row["visibility"], "global")
            self.assertIn("shared_from:inst-A", row["source"])

    def test_share_memory_already_shared(self):
        """Re-sharing an already-shared memory returns status."""
        priv_id = wizard_db.save_memory_private(
            "inst-A", "semantic", "Shared once",
            "This was already shared")

        wizard_db.share_memory_to_global(
            "inst-A", priv_id, db_path=self.db_path)
        result2 = wizard_db.share_memory_to_global(
            "inst-A", priv_id, db_path=self.db_path)

        self.assertEqual(result2["status"], "already_shared")

    def test_share_memory_nonexistent(self):
        """Sharing from non-existent instance DB returns error."""
        result = wizard_db.share_memory_to_global(
            "nonexistent", 999, db_path=self.db_path)
        self.assertIn("error", result)

    def test_share_memory_nonexistent_id(self):
        """Sharing non-existent memory ID returns error."""
        wizard_db.init_instance_db("inst-A")
        result = wizard_db.share_memory_to_global(
            "inst-A", 999, db_path=self.db_path)
        self.assertIn("error", result)

    # ── Broadcasts ──────────────────────────────────────────────────

    def test_broadcast_memory(self):
        """Broadcasting creates a notification in shared DB."""
        mem_id = wizard_db.save_memory(
            memory_type="semantic", title="Broadcast test",
            content="Test content", db_path=self.db_path)

        bcast_id = wizard_db.broadcast_memory(
            source_instance_id="inst-A",
            memory_id=mem_id,
            broadcast_type="alert",
            message="Build pattern changed",
            db_path=self.db_path)

        self.assertIsInstance(bcast_id, int)
        self.assertGreater(bcast_id, 0)

    def test_receive_broadcasts(self):
        """Instance receives broadcasts from other instances."""
        mem_id = wizard_db.save_memory(
            memory_type="semantic", title="Alert test",
            content="Important update", db_path=self.db_path)

        wizard_db.broadcast_memory(
            source_instance_id="inst-A",
            memory_id=mem_id,
            message="New dependency found",
            db_path=self.db_path)

        # inst-B receives it
        received = wizard_db.receive_broadcasts(
            "inst-B", db_path=self.db_path)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["source_instance_id"], "inst-A")
        self.assertEqual(received[0]["memory_title"], "Alert test")

    def test_receive_broadcasts_not_own(self):
        """Instance does NOT receive its own broadcasts."""
        mem_id = wizard_db.save_memory(
            memory_type="semantic", title="Self test",
            content="Test", db_path=self.db_path)

        wizard_db.broadcast_memory(
            source_instance_id="inst-A",
            memory_id=mem_id,
            message="From A",
            db_path=self.db_path)

        received = wizard_db.receive_broadcasts(
            "inst-A", db_path=self.db_path)
        self.assertEqual(len(received), 0)

    def test_receive_broadcasts_targeted(self):
        """Targeted broadcasts only go to the specified instance."""
        mem_id = wizard_db.save_memory(
            memory_type="semantic", title="Targeted",
            content="For B only", db_path=self.db_path)

        wizard_db.broadcast_memory(
            source_instance_id="inst-A",
            memory_id=mem_id,
            message="Just for B",
            target_instance_id="inst-B",
            db_path=self.db_path)

        b_received = wizard_db.receive_broadcasts(
            "inst-B", db_path=self.db_path)
        c_received = wizard_db.receive_broadcasts(
            "inst-C", db_path=self.db_path)

        self.assertEqual(len(b_received), 1)
        self.assertEqual(len(c_received), 0)

    def test_receive_broadcasts_marks_delivered(self):
        """Receiving broadcasts marks them as delivered."""
        mem_id = wizard_db.save_memory(
            memory_type="semantic", title="Delivery test",
            content="Test", db_path=self.db_path)

        wizard_db.broadcast_memory(
            source_instance_id="inst-A",
            memory_id=mem_id,
            message="Check delivery",
            db_path=self.db_path)

        # First receive
        first = wizard_db.receive_broadcasts(
            "inst-B", db_path=self.db_path)
        self.assertEqual(len(first), 1)

        # Second receive — should be empty (already delivered)
        second = wizard_db.receive_broadcasts(
            "inst-B", db_path=self.db_path)
        self.assertEqual(len(second), 0)

    def test_receive_broadcasts_since(self):
        """since_ms filter works correctly."""
        mem_id = wizard_db.save_memory(
            memory_type="semantic", title="Since test",
            content="Test", db_path=self.db_path)

        future_ms = int(time.time() * 1000) + 100000
        wizard_db.broadcast_memory(
            source_instance_id="inst-A",
            memory_id=mem_id,
            message="Old broadcast",
            db_path=self.db_path)

        received = wizard_db.receive_broadcasts(
            "inst-B", since_ms=future_ms,
            mark_delivered=False, db_path=self.db_path)
        self.assertEqual(len(received), 0)

    # ── Cross-project search visibility ─────────────────────────────

    def test_cross_project_search_skips_private(self):
        """Cross-project search respects visibility filtering."""
        wizard_db.save_memory(
            memory_type="semantic", title="Global build tip",
            content="Use ninja generator", visibility="global",
            db_path=self.db_path)
        wizard_db.save_memory(
            memory_type="semantic", title="Private build tip",
            content="Secret ninja config", visibility="private",
            instance_id="inst-A",
            db_path=self.db_path)

        # inst-B should not see inst-A's private memory
        results = wizard_db.cross_project_search(
            "ninja", instance_id="inst-B", db_path=self.db_path)
        titles = [r["title"] for r in results]
        self.assertIn("Global build tip", titles)
        self.assertNotIn("Private build tip", titles)

    def test_cross_project_search_owner_sees_private(self):
        """Owner instance can see its own private memories in search."""
        wizard_db.save_memory(
            memory_type="semantic", title="My private cmake tip",
            content="Use presets", visibility="private",
            instance_id="inst-A",
            db_path=self.db_path)

        results = wizard_db.cross_project_search(
            "cmake", instance_id="inst-A", db_path=self.db_path)
        titles = [r["title"] for r in results]
        self.assertIn("My private cmake tip", titles)

    # ── Instance memory stats ───────────────────────────────────────

    def test_instance_memory_stats_empty(self):
        """Stats for instance with no DB returns zeros."""
        stats = wizard_db.instance_memory_stats(
            "empty-inst", db_path=self.db_path)
        self.assertEqual(stats["instance_id"], "empty-inst")
        self.assertEqual(stats["private"]["total"], 0)

    def test_instance_memory_stats_with_data(self):
        """Stats reflect actual memory counts."""
        wizard_db.save_memory_private(
            "inst-A", "semantic", "Fact 1", "Content 1")
        wizard_db.save_memory_private(
            "inst-A", "procedural", "Step 1", "Do X then Y")
        wizard_db.save_memory(
            memory_type="semantic", title="Shared from A",
            content="Shared content", instance_id="inst-A",
            visibility="global", db_path=self.db_path)

        stats = wizard_db.instance_memory_stats(
            "inst-A", db_path=self.db_path)

        self.assertEqual(stats["private"]["total"], 2)
        self.assertEqual(stats["private"]["by_type"]["semantic"], 1)
        self.assertEqual(stats["private"]["by_type"]["procedural"], 1)
        self.assertEqual(stats["shared"]["owned_in_global"], 1)

    # ── List instance DBs ───────────────────────────────────────────

    def test_list_instance_dbs(self):
        """Lists all instance databases with counts."""
        wizard_db.save_memory_private(
            "inst-X", "semantic", "X mem", "Content")
        wizard_db.save_memory_private(
            "inst-Y", "semantic", "Y mem", "Content")

        dbs = wizard_db.list_instance_dbs()
        ids = [d["instance_id"] for d in dbs]
        self.assertIn("inst-X", ids)
        self.assertIn("inst-Y", ids)
        for d in dbs:
            self.assertIn("memory_count", d)
            self.assertIn("size_kb", d)

    def test_list_instance_dbs_empty(self):
        """Returns empty list when no instance DBs exist."""
        # Clear the instance dir
        shutil.rmtree(self.instance_dir)
        os.makedirs(self.instance_dir)
        dbs = wizard_db.list_instance_dbs()
        self.assertEqual(dbs, [])

    # ── End-to-end workflow ─────────────────────────────────────────

    def test_full_workflow(self):
        """End-to-end: save private → share → broadcast → receive."""
        # 1. Instance A saves a private memory
        priv_id = wizard_db.save_memory_private(
            "inst-A", "procedural", "DPI workaround",
            "Call SetProcessDpiAwarenessContext before CreateWindow",
            keywords="dpi,windows,display")

        # 2. Instance A shares it globally
        share_result = wizard_db.share_memory_to_global(
            "inst-A", priv_id, db_path=self.db_path)
        self.assertEqual(share_result["status"], "ok")

        # 3. Instance B receives the broadcast
        broadcasts = wizard_db.receive_broadcasts(
            "inst-B", db_path=self.db_path)
        self.assertEqual(len(broadcasts), 1)
        self.assertEqual(broadcasts[0]["memory_title"], "DPI workaround")
        self.assertEqual(broadcasts[0]["broadcast_type"], "shared")

        # 4. Instance B can now recall the shared memory
        results = wizard_db.recall_memories_scoped(
            instance_id="inst-B", query="dpi",
            db_path=self.db_path)
        titles = [m["title"] for m in results]
        self.assertIn("DPI workaround", titles)

        # 5. Instance A's private DB still has the original
        priv_results = wizard_db.recall_instance_memories(
            "inst-A", query="dpi")
        self.assertGreater(len(priv_results), 0)
        # And it's marked as shared
        with wizard_db.get_instance_db("inst-A") as conn:
            row = conn.execute(
                "SELECT shared_global_id FROM structured_memory WHERE id = ?",
                (priv_id,)
            ).fetchone()
            self.assertEqual(row["shared_global_id"],
                             share_result["global_memory_id"])

    def test_visibility_filter_sql(self):
        """_visibility_filter generates correct SQL fragments."""
        # With instance_id
        sql = wizard_db._visibility_filter("inst-A")
        self.assertIn("inst-A", sql)
        self.assertIn("private", sql)

        # Without instance_id
        sql = wizard_db._visibility_filter(None)
        self.assertIn("private", sql)
        self.assertNotIn("inst-A", sql)


if __name__ == "__main__":
    unittest.main()
