#!/usr/bin/env python3
"""Tests for agent team coordination (v9).

Tests: team creation, member management, context sharing,
broadcasting reminders, status tracking, team lifecycle.
"""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wizard_db


class TestAgentTeams(unittest.TestCase):
    """Agent team coordination tests."""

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

    # ── Team creation ───────────────────────────────────────────────

    def test_create_team(self):
        """Creating a team returns a valid ID."""
        team_id = wizard_db.create_team(
            "test-team", "Refactor auth module", db_path=self.db_path)
        self.assertIsInstance(team_id, str)
        self.assertTrue(len(team_id) > 0)

    def test_create_team_default_status(self):
        """New team starts in 'forming' status."""
        team_id = wizard_db.create_team(
            "t", "task", db_path=self.db_path)
        team = wizard_db.get_team(team_id, db_path=self.db_path)
        self.assertEqual(team["status"], "forming")

    def test_extension_snapshot_returns_root_trees_and_instances(self):
        """Extension snapshot returns root teams plus active instances."""
        root = wizard_db.create_team("root", "Root task", db_path=self.db_path)
        child = wizard_db.create_team(
            "child", "Child task", parent_team_id=root, db_path=self.db_path)
        self.assertTrue(child)
        inst_id = wizard_db.create_instance("C:/projects/example", project_name="Fenrus", db_path=self.db_path)
        wizard_db.add_team_member(root, inst_id, role="worker", db_path=self.db_path)

        snapshot = wizard_db.get_extension_snapshot(db_path=self.db_path)

        self.assertEqual(len(snapshot["teams"]), 1)
        self.assertEqual(snapshot["teams"][0]["id"], root)
        self.assertEqual(len(snapshot["teams"][0]["sub_teams"]), 1)
        self.assertEqual(snapshot["teams"][0]["sub_teams"][0]["id"], child)
        # Only team-member instances appear in the snapshot
        self.assertEqual(len(snapshot["instances"]), 1)

    def test_get_team_not_found(self):
        """Getting nonexistent team returns None."""
        result = wizard_db.get_team("nope", db_path=self.db_path)
        self.assertIsNone(result)

    # ── Members ─────────────────────────────────────────────────────

    def test_add_team_member(self):
        """Adding members associates them with the team."""
        team_id = wizard_db.create_team(
            "t", "task", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-A", role="worker",
            subtask="Handle API endpoints", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-B", role="worker",
            subtask="Handle DB models", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "wizard-main", role="overseer",
            subtask="Monitor", db_path=self.db_path)

        team = wizard_db.get_team(team_id, db_path=self.db_path)
        self.assertEqual(len(team["members"]), 3)
        roles = {m["role"] for m in team["members"]}
        self.assertIn("worker", roles)
        self.assertIn("overseer", roles)

    def test_add_duplicate_member_replaces(self):
        """Adding same instance again replaces (upsert)."""
        team_id = wizard_db.create_team(
            "t", "task", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-A", subtask="Old task", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-A", subtask="New task", db_path=self.db_path)

        team = wizard_db.get_team(team_id, db_path=self.db_path)
        a_members = [m for m in team["members"] if m["instance_id"] == "inst-A"]
        self.assertEqual(len(a_members), 1)
        self.assertEqual(a_members[0]["subtask"], "New task")

    def test_update_team_member(self):
        """Updating member status and progress works."""
        team_id = wizard_db.create_team(
            "t", "task", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-A", db_path=self.db_path)
        wizard_db.update_team_member(
            team_id, "inst-A",
            status="working", progress="50% done, 3 endpoints",
            db_path=self.db_path)

        team = wizard_db.get_team(team_id, db_path=self.db_path)
        member = team["members"][0]
        self.assertEqual(member["status"], "working")
        self.assertIn("50%", member["progress"])

    # ── Team status lifecycle ───────────────────────────────────────

    def test_team_lifecycle(self):
        """Team goes through forming → active → completed."""
        team_id = wizard_db.create_team(
            "lifecycle", "test lifecycle", db_path=self.db_path)

        # Forming
        team = wizard_db.get_team(team_id, db_path=self.db_path)
        self.assertEqual(team["status"], "forming")

        # Active
        wizard_db.update_team_status(team_id, "active", db_path=self.db_path)
        team = wizard_db.get_team(team_id, db_path=self.db_path)
        self.assertEqual(team["status"], "active")
        self.assertIsNotNone(team["started_at"])

        # Completed
        wizard_db.update_team_status(
            team_id, "completed",
            result_summary="All 5 endpoints refactored",
            db_path=self.db_path)
        team = wizard_db.get_team(team_id, db_path=self.db_path)
        self.assertEqual(team["status"], "completed")
        self.assertIsNotNone(team["completed_at"])
        self.assertIn("endpoints", team["result_summary"])

    def test_list_active_teams(self):
        """Only non-completed teams appear in active list."""
        t1 = wizard_db.create_team("t1", "task1", db_path=self.db_path)
        t2 = wizard_db.create_team("t2", "task2", db_path=self.db_path)
        wizard_db.update_team_status(t1, "completed", db_path=self.db_path)

        active = wizard_db.list_active_teams(db_path=self.db_path)
        ids = [t["id"] for t in active]
        self.assertNotIn(t1, ids)
        self.assertIn(t2, ids)

    # ── Team context ────────────────────────────────────────────────

    def test_set_and_get_context(self):
        """Context items can be stored and retrieved."""
        team_id = wizard_db.create_team(
            "ctx", "context test", db_path=self.db_path)

        wizard_db.set_team_context(
            team_id, "api_constraint",
            "Must maintain backward compatibility with v2 API",
            priority="critical", db_path=self.db_path)
        wizard_db.set_team_context(
            team_id, "tech_note",
            "Use pydantic v2 models",
            priority="normal", db_path=self.db_path)

        ctx = wizard_db.get_team_context(team_id, db_path=self.db_path)
        self.assertEqual(len(ctx), 2)
        # Critical should sort first
        self.assertEqual(ctx[0]["priority"], "critical")
        self.assertIn("backward", ctx[0]["value"])

    def test_context_upsert(self):
        """Setting same key updates the value."""
        team_id = wizard_db.create_team(
            "upsert", "test", db_path=self.db_path)

        wizard_db.set_team_context(
            team_id, "status", "Phase 1", db_path=self.db_path)
        wizard_db.set_team_context(
            team_id, "status", "Phase 2", db_path=self.db_path)

        ctx = wizard_db.get_team_context(team_id, db_path=self.db_path)
        status_items = [c for c in ctx if c["key"] == "status"]
        self.assertEqual(len(status_items), 1)
        self.assertEqual(status_items[0]["value"], "Phase 2")

    def test_context_filter_by_priority(self):
        """Can filter context by priority level."""
        team_id = wizard_db.create_team(
            "filter", "test", db_path=self.db_path)

        wizard_db.set_team_context(
            team_id, "critical1", "Must do X", priority="critical",
            db_path=self.db_path)
        wizard_db.set_team_context(
            team_id, "normal1", "Nice to know",
            priority="normal", db_path=self.db_path)

        critical_only = wizard_db.get_team_context(
            team_id, priority="critical", db_path=self.db_path)
        self.assertEqual(len(critical_only), 1)
        self.assertEqual(critical_only[0]["key"], "critical1")

    def test_delete_context(self):
        """Can remove a context entry."""
        team_id = wizard_db.create_team(
            "del", "test", db_path=self.db_path)
        wizard_db.set_team_context(
            team_id, "temp", "temporary", db_path=self.db_path)
        wizard_db.delete_team_context(
            team_id, "temp", db_path=self.db_path)

        ctx = wizard_db.get_team_context(team_id, db_path=self.db_path)
        keys = [c["key"] for c in ctx]
        self.assertNotIn("temp", keys)

    # ── Team for instance lookup ────────────────────────────────────

    def test_get_team_for_instance(self):
        """Workers can find their team."""
        team_id = wizard_db.create_team(
            "lookup", "test", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-X", db_path=self.db_path)
        wizard_db.update_team_status(team_id, "active", db_path=self.db_path)

        found = wizard_db.get_team_for_instance(
            "inst-X", db_path=self.db_path)
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], team_id)

    def test_get_team_for_instance_none(self):
        """Instance not in any team returns None."""
        result = wizard_db.get_team_for_instance(
            "orphan", db_path=self.db_path)
        self.assertIsNone(result)

    def test_get_team_for_instance_ignores_completed(self):
        """Completed teams don't show up."""
        team_id = wizard_db.create_team(
            "done", "test", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-Y", db_path=self.db_path)
        wizard_db.update_team_status(team_id, "completed", db_path=self.db_path)

        result = wizard_db.get_team_for_instance(
            "inst-Y", db_path=self.db_path)
        self.assertIsNone(result)

    # ── Team reminders ──────────────────────────────────────────────

    def test_team_remind_all(self):
        """Overseer can broadcast reminders to all workers."""
        team_id = wizard_db.create_team(
            "remind", "test", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-A", role="worker", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-B", role="worker", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "wizard-main", role="overseer", db_path=self.db_path)

        count = wizard_db.team_remind_all(
            team_id,
            "Remember: API must be backward compatible with v2",
            db_path=self.db_path)

        # Only workers get reminders, not the overseer
        self.assertEqual(count, 2)

        # Workers can receive via broadcasts
        a_broadcasts = wizard_db.receive_broadcasts(
            "inst-A", db_path=self.db_path)
        b_broadcasts = wizard_db.receive_broadcasts(
            "inst-B", db_path=self.db_path)
        self.assertEqual(len(a_broadcasts), 1)
        self.assertEqual(len(b_broadcasts), 1)
        self.assertIn("backward compatible", a_broadcasts[0]["message"])

    # ── End-to-end workflow ─────────────────────────────────────────

    def test_full_team_workflow(self):
        """End-to-end: create team → assign → context → remind → complete."""
        # 1. Create team
        team_id = wizard_db.create_team(
            "auth-refactor", "Refactor auth module: split JWT, OAuth, and session",
            db_path=self.db_path)

        # 2. Add members
        wizard_db.add_team_member(
            team_id, "wizard-main", role="overseer",
            subtask="Monitor and coordinate", db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-jwt", role="worker",
            subtask="Extract JWT handling into jwt_service.py",
            db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-oauth", role="worker",
            subtask="Extract OAuth into oauth_provider.py",
            db_path=self.db_path)
        wizard_db.add_team_member(
            team_id, "inst-session", role="worker",
            subtask="Extract session management into session_store.py",
            db_path=self.db_path)

        # 3. Set context
        wizard_db.set_team_context(
            team_id, "constraint_compat",
            "All three modules must use the same User model from models.py",
            priority="critical", db_path=self.db_path)
        wizard_db.set_team_context(
            team_id, "constraint_tests",
            "Each module needs its own test file",
            priority="high", db_path=self.db_path)

        # 4. Start team
        wizard_db.update_team_status(team_id, "active", db_path=self.db_path)

        # 5. Workers report progress
        wizard_db.update_team_member(
            team_id, "inst-jwt",
            status="working", progress="JWT service extracted, 3 tests passing",
            db_path=self.db_path)
        wizard_db.update_team_member(
            team_id, "inst-oauth",
            status="stuck", progress="OAuth callback URL issue",
            db_path=self.db_path)

        # 6. Overseer sends reminder
        wizard_db.team_remind_all(
            team_id,
            "inst-oauth is stuck on callback URLs. Check if REDIRECT_URI env var is set.",
            db_path=self.db_path)

        # 7. Check status
        team = wizard_db.get_team(team_id, db_path=self.db_path)
        statuses = {m["instance_id"]: m["status"] for m in team["members"]}
        self.assertEqual(statuses["inst-jwt"], "working")
        self.assertEqual(statuses["inst-oauth"], "stuck")
        self.assertEqual(statuses["inst-session"], "assigned")

        # 8. Complete
        wizard_db.update_team_status(
            team_id, "completed",
            result_summary="Auth split into 3 modules, all tests passing",
            db_path=self.db_path)

        final = wizard_db.get_team(team_id, db_path=self.db_path)
        self.assertEqual(final["status"], "completed")
        self.assertIn("3 modules", final["result_summary"])


if __name__ == "__main__":
    unittest.main()
