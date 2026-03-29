#!/usr/bin/env python3
"""Tests for hierarchical agent teams (director→managers→workers).

Tests: 2-layer hierarchy, context propagation, cascade reminders,
cascade completion, hierarchy stats, sub-team creation.
"""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wizard_db


class TestTeamHierarchy(unittest.TestCase):
    """2-layer team hierarchy tests (director→managers→workers)."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = self.tmp.name
        self.tmp.close()
        wizard_db.init_db(self.db_path)

    def tearDown(self):
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    # ── Helper: build a full 2-layer hierarchy ──────────────────────

    def _build_hierarchy(self):
        """Create: director team (3 managers), each manager sub-team (2-3 workers).

        Returns (root_team_id, sub_team_ids)
        """
        # Layer 0: Director team
        root = wizard_db.create_team(
            "refactor-project", "Refactor entire auth+api+db layer",
            overseer_instance_id="wizard-main",
            db_path=self.db_path)

        wizard_db.add_team_member(
            root, "wizard-main", role="overseer",
            subtask="Direct the refactoring", db_path=self.db_path)

        # 3 managers
        managers = [
            ("mgr-auth", "Manage auth refactoring"),
            ("mgr-api", "Manage API refactoring"),
            ("mgr-db", "Manage DB refactoring"),
        ]
        for inst_id, subtask in managers:
            wizard_db.add_team_member(
                root, inst_id, role="worker",
                subtask=subtask, db_path=self.db_path)

        wizard_db.set_team_context(
            root, "constraint_compat", "Must keep backward compatibility",
            priority="critical", db_path=self.db_path)
        wizard_db.set_team_context(
            root, "deadline", "Complete by end of sprint",
            priority="high", db_path=self.db_path)

        wizard_db.update_team_status(root, "active", db_path=self.db_path)

        # Layer 1: Sub-teams for each manager
        sub_ids = []

        # Auth sub-team: 3 workers
        auth_sub = wizard_db.create_team(
            "auth-workers", "Split auth: JWT, OAuth, sessions",
            overseer_instance_id="mgr-auth",
            parent_team_id=root, db_path=self.db_path)
        wizard_db.add_team_member(
            auth_sub, "mgr-auth", role="overseer",
            subtask="Coordinate auth workers", db_path=self.db_path)
        for wid, sub in [("w-jwt", "Extract JWT"), ("w-oauth", "Extract OAuth"),
                         ("w-session", "Extract sessions")]:
            wizard_db.add_team_member(
                auth_sub, wid, role="worker",
                subtask=sub, db_path=self.db_path)
        wizard_db.update_team_status(auth_sub, "active", db_path=self.db_path)
        sub_ids.append(auth_sub)

        # API sub-team: 2 workers
        api_sub = wizard_db.create_team(
            "api-workers", "Refactor REST endpoints and GraphQL",
            overseer_instance_id="mgr-api",
            parent_team_id=root, db_path=self.db_path)
        wizard_db.add_team_member(
            api_sub, "mgr-api", role="overseer",
            subtask="Coordinate API workers", db_path=self.db_path)
        for wid, sub in [("w-rest", "Refactor REST"), ("w-graphql", "Refactor GraphQL")]:
            wizard_db.add_team_member(
                api_sub, wid, role="worker",
                subtask=sub, db_path=self.db_path)
        wizard_db.update_team_status(api_sub, "active", db_path=self.db_path)
        sub_ids.append(api_sub)

        # DB sub-team: 3 workers
        db_sub = wizard_db.create_team(
            "db-workers", "Refactor models, migrations, queries",
            overseer_instance_id="mgr-db",
            parent_team_id=root, db_path=self.db_path)
        wizard_db.add_team_member(
            db_sub, "mgr-db", role="overseer",
            subtask="Coordinate DB workers", db_path=self.db_path)
        for wid, sub in [("w-models", "Refactor models"),
                         ("w-migrations", "Write migrations"),
                         ("w-queries", "Optimize queries")]:
            wizard_db.add_team_member(
                db_sub, wid, role="worker",
                subtask=sub, db_path=self.db_path)
        wizard_db.update_team_status(db_sub, "active", db_path=self.db_path)
        sub_ids.append(db_sub)

        return root, sub_ids

    # ── Sub-team creation ───────────────────────────────────────────

    def test_create_sub_team(self):
        """Sub-team has correct parent and depth."""
        root = wizard_db.create_team(
            "root", "Root task", db_path=self.db_path)
        sub = wizard_db.create_team(
            "sub", "Sub task", parent_team_id=root,
            db_path=self.db_path)

        root_team = wizard_db.get_team(root, db_path=self.db_path)
        sub_team = wizard_db.get_team(sub, db_path=self.db_path)

        self.assertEqual(root_team.get("depth", 0), 0)
        self.assertEqual(sub_team.get("depth", 0), 1)
        self.assertEqual(sub_team.get("parent_team_id"), root)

    def test_nested_depth(self):
        """3-level nesting has correct depths."""
        l0 = wizard_db.create_team(
            "l0", "Level 0", db_path=self.db_path)
        l1 = wizard_db.create_team(
            "l1", "Level 1", parent_team_id=l0,
            db_path=self.db_path)
        l2 = wizard_db.create_team(
            "l2", "Level 2", parent_team_id=l1,
            db_path=self.db_path)

        self.assertEqual(wizard_db.get_team(l0, db_path=self.db_path).get("depth", 0), 0)
        self.assertEqual(wizard_db.get_team(l1, db_path=self.db_path).get("depth", 0), 1)
        self.assertEqual(wizard_db.get_team(l2, db_path=self.db_path).get("depth", 0), 2)

    def test_get_sub_teams(self):
        """get_sub_teams returns direct children."""
        root, sub_ids = self._build_hierarchy()
        subs = wizard_db.get_sub_teams(root, db_path=self.db_path)
        self.assertEqual(len(subs), 3)
        returned_ids = {s["id"] for s in subs}
        self.assertEqual(returned_ids, set(sub_ids))

    def test_get_sub_teams_empty(self):
        """Leaf teams have no sub-teams."""
        root, sub_ids = self._build_hierarchy()
        # Sub-teams of a sub-team (leaf) should be empty
        leaf_subs = wizard_db.get_sub_teams(sub_ids[0], db_path=self.db_path)
        self.assertEqual(len(leaf_subs), 0)

    # ── Team tree ───────────────────────────────────────────────────

    def test_get_team_tree(self):
        """get_team_tree returns full recursive hierarchy."""
        root, sub_ids = self._build_hierarchy()
        tree = wizard_db.get_team_tree(root, db_path=self.db_path)

        self.assertEqual(tree["id"], root)
        self.assertEqual(tree["name"], "refactor-project")
        self.assertEqual(len(tree["sub_teams"]), 3)

        # Check sub-team structure
        auth_sub = next(s for s in tree["sub_teams"] if s["name"] == "auth-workers")
        self.assertEqual(len(auth_sub["members"]), 4)  # 1 overseer + 3 workers
        self.assertEqual(auth_sub["depth"], 1)

    def test_tree_has_context(self):
        """Tree includes context items."""
        root, _ = self._build_hierarchy()
        tree = wizard_db.get_team_tree(root, db_path=self.db_path)

        ctx_keys = [c["key"] for c in tree["context"]]
        self.assertIn("constraint_compat", ctx_keys)
        self.assertIn("deadline", ctx_keys)

    # ── Hierarchy stats ─────────────────────────────────────────────

    def test_hierarchy_stats(self):
        """Stats cover the full hierarchy."""
        root, _ = self._build_hierarchy()
        stats = wizard_db.get_team_hierarchy_stats(root, db_path=self.db_path)

        self.assertEqual(stats["total_teams"], 4)  # 1 root + 3 subs
        # Workers: root has 3 managers, subs have 3+2+3=8 workers
        self.assertEqual(stats["total_workers"], 11)
        self.assertEqual(stats["max_depth"], 1)

    def test_hierarchy_stats_stuck(self):
        """Stats detect stuck workers."""
        root, sub_ids = self._build_hierarchy()
        wizard_db.update_team_member(
            sub_ids[0], "w-jwt",
            status="stuck", progress="Build error",
            db_path=self.db_path)

        stats = wizard_db.get_team_hierarchy_stats(root, db_path=self.db_path)
        self.assertIn("w-jwt", stats["stuck_workers"])

    # ── Cascade operations ──────────────────────────────────────────

    def test_remind_cascade(self):
        """Cascade reminder reaches all workers in all sub-teams."""
        root, _ = self._build_hierarchy()
        count = wizard_db.team_remind_cascade(
            root, "CRITICAL: Do not break the API contract",
            db_path=self.db_path)

        # 3 workers in root + 3+2+3=8 in subs = 11 total
        self.assertEqual(count, 11)

        # Each worker should have a broadcast
        for wid in ["w-jwt", "w-oauth", "w-session", "w-rest", "w-graphql",
                     "w-models", "w-migrations", "w-queries"]:
            broadcasts = wizard_db.receive_broadcasts(
                wid, db_path=self.db_path)
            self.assertGreater(len(broadcasts), 0,
                               f"Worker {wid} got no broadcast")

    def test_complete_cascade(self):
        """Cascade completion marks all teams as completed."""
        root, sub_ids = self._build_hierarchy()
        wizard_db.complete_team_cascade(
            root, "All layers refactored successfully",
            db_path=self.db_path)

        # Root should be completed
        root_team = wizard_db.get_team(root, db_path=self.db_path)
        self.assertEqual(root_team["status"], "completed")

        # All sub-teams should be completed
        for sid in sub_ids:
            sub = wizard_db.get_team(sid, db_path=self.db_path)
            self.assertEqual(sub["status"], "completed")

    # ── Context propagation ─────────────────────────────────────────

    def test_context_per_level(self):
        """Each team level can have independent context."""
        root, sub_ids = self._build_hierarchy()

        # Root context (director level)
        wizard_db.set_team_context(
            root, "arch_decision", "Use repository pattern",
            priority="critical", db_path=self.db_path)

        # Sub-team context (manager level)
        wizard_db.set_team_context(
            sub_ids[0], "auth_tech", "Use jose for JWT validation",
            priority="high", db_path=self.db_path)

        root_ctx = wizard_db.get_team_context(root, db_path=self.db_path)
        sub_ctx = wizard_db.get_team_context(sub_ids[0], db_path=self.db_path)

        root_keys = [c["key"] for c in root_ctx]
        sub_keys = [c["key"] for c in sub_ctx]

        self.assertIn("arch_decision", root_keys)
        self.assertNotIn("auth_tech", root_keys)
        self.assertIn("auth_tech", sub_keys)

    # ── Full workflow ───────────────────────────────────────────────

    def test_full_2_layer_workflow(self):
        """End-to-end: create hierarchy → work → progress → remind → complete."""
        root, sub_ids = self._build_hierarchy()

        # 1. Workers report progress
        wizard_db.update_team_member(
            sub_ids[0], "w-jwt",
            status="working", progress="JWT extracted, 5 tests passing",
            db_path=self.db_path)
        wizard_db.update_team_member(
            sub_ids[0], "w-oauth",
            status="stuck", progress="OAuth callback URL issue",
            db_path=self.db_path)
        wizard_db.update_team_member(
            sub_ids[1], "w-rest",
            status="done", progress="All REST endpoints refactored",
            db_path=self.db_path)

        # 2. Director checks stats
        stats = wizard_db.get_team_hierarchy_stats(root, db_path=self.db_path)
        self.assertIn("w-oauth", stats["stuck_workers"])
        self.assertEqual(stats["by_status"].get("stuck", 0), 1)
        self.assertEqual(stats["by_status"].get("done", 0), 1)
        self.assertEqual(stats["by_status"].get("working", 0), 1)

        # 3. Director sends cascade reminder about the stuck issue
        count = wizard_db.team_remind_cascade(
            root, "w-oauth is stuck: check REDIRECT_URI env var",
            db_path=self.db_path)
        self.assertGreater(count, 0)

        # 4. All workers finish (root managers + sub-team workers)
        for tid in [root] + sub_ids:
            team = wizard_db.get_team(tid, db_path=self.db_path)
            for m in team.get("members", []):
                if m["role"] == "worker":
                    wizard_db.update_team_member(
                        tid, m["instance_id"],
                        status="done", progress="Completed",
                        db_path=self.db_path)

        # 5. Cascade completion
        wizard_db.complete_team_cascade(
            root, "Full refactoring complete: auth+api+db",
            db_path=self.db_path)

        final_stats = wizard_db.get_team_hierarchy_stats(root, db_path=self.db_path)
        # All done
        self.assertEqual(final_stats["by_status"].get("done", 0),
                         final_stats["total_workers"])


if __name__ == "__main__":
    unittest.main()
