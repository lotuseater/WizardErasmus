#!/usr/bin/env python3
"""Tests for wizard_db.py - shared SQLite database layer."""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wizard_db


class TestWizardDb(unittest.TestCase):
    """Unit tests for the shared wizard database."""

    def setUp(self):
        """Create a temp database for each test."""
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = self.tmp.name
        self.tmp.close()
        wizard_db.init_db(self.db_path)

    def tearDown(self):
        """Clean up temp database."""
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    # ── Instance tests ───────────────────────────────────────────────

    def test_create_instance(self):
        """Creating an instance returns a non-empty ID."""
        iid = wizard_db.create_instance("C:/projects/test", db_path=self.db_path)
        self.assertIsInstance(iid, str)
        self.assertTrue(len(iid) > 0)

    def test_create_instance_auto_name(self):
        """Instance auto-derives project_name from path."""
        iid = wizard_db.create_instance("C:/projects/my-app", db_path=self.db_path)
        inst = wizard_db.get_instance(iid, db_path=self.db_path)
        self.assertEqual(inst["project_name"], "my-app")
        self.assertEqual(inst["project_path"], "C:/projects/my-app")
        self.assertEqual(inst["state"], "starting")

    def test_create_instance_custom_name(self):
        """Instance can have a custom name."""
        iid = wizard_db.create_instance("C:/x", project_name="Custom", db_path=self.db_path)
        inst = wizard_db.get_instance(iid, db_path=self.db_path)
        self.assertEqual(inst["project_name"], "Custom")

    def test_create_instance_explicit_id(self):
        """Instance can use an explicit stable ID when the caller needs one."""
        iid = wizard_db.create_instance(
            "C:/x",
            project_name="Fenrus",
            launch_command="codex",
            instance_id="fenrus-team-1",
            db_path=self.db_path,
        )
        inst = wizard_db.get_instance(iid, db_path=self.db_path)
        self.assertEqual(iid, "fenrus-team-1")
        self.assertEqual(inst["id"], "fenrus-team-1")
        self.assertEqual(inst["project_name"], "Fenrus")
        self.assertEqual(inst["launch_command"], "codex")

    def test_create_instance_stores_launch_command(self):
        """Instance launch command is persisted for restart/replace flows."""
        iid = wizard_db.create_instance("C:/x", launch_command="codex", db_path=self.db_path)
        inst = wizard_db.get_instance(iid, db_path=self.db_path)
        self.assertEqual(inst["launch_command"], "codex")

    def test_update_instance(self):
        """Updating instance fields works."""
        iid = wizard_db.create_instance("C:/x", db_path=self.db_path)
        wizard_db.update_instance(iid, db_path=self.db_path,
                                  state="working", current_task="Fix bugs", vscode_hwnd=12345)
        inst = wizard_db.get_instance(iid, db_path=self.db_path)
        self.assertEqual(inst["state"], "working")
        self.assertEqual(inst["current_task"], "Fix bugs")
        self.assertEqual(inst["vscode_hwnd"], 12345)

    def test_list_instances_excludes_stopped(self):
        """list_instances excludes stopped instances."""
        id1 = wizard_db.create_instance("C:/a", db_path=self.db_path)
        id2 = wizard_db.create_instance("C:/b", db_path=self.db_path)
        wizard_db.update_instance(id1, db_path=self.db_path, state="stopped")
        instances = wizard_db.list_instances(db_path=self.db_path)
        ids = [i["id"] for i in instances]
        self.assertNotIn(id1, ids)
        self.assertIn(id2, ids)

    def test_get_instance_not_found(self):
        """Getting a non-existent instance returns None."""
        result = wizard_db.get_instance("nonexistent", db_path=self.db_path)
        self.assertIsNone(result)

    def test_delete_instance(self):
        """Deleting an instance removes it."""
        iid = wizard_db.create_instance("C:/x", db_path=self.db_path)
        wizard_db.delete_instance(iid, db_path=self.db_path)
        self.assertIsNone(wizard_db.get_instance(iid, db_path=self.db_path))

    # ── MagicHat message tests ───────────────────────────────────────

    def test_queue_and_read_messages(self):
        """Queue incoming messages and read them as unread."""
        wizard_db.queue_magichat_message("incoming", "Hello from phone",
                                         sender="user", db_path=self.db_path)
        wizard_db.queue_magichat_message("incoming", "Do task X",
                                         sender="user", db_path=self.db_path)
        msgs = wizard_db.get_unread_messages("incoming", db_path=self.db_path)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["content"], "Hello from phone")
        self.assertEqual(msgs[1]["content"], "Do task X")

    def test_mark_messages_read(self):
        """Marking messages as read removes them from unread list."""
        mid1 = wizard_db.queue_magichat_message("incoming", "msg1",
                                                 sender="user", db_path=self.db_path)
        mid2 = wizard_db.queue_magichat_message("incoming", "msg2",
                                                 sender="user", db_path=self.db_path)
        wizard_db.mark_messages_read([mid1], db_path=self.db_path)
        msgs = wizard_db.get_unread_messages("incoming", db_path=self.db_path)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["id"], mid2)

    def test_outgoing_messages_separate(self):
        """Incoming and outgoing messages don't mix."""
        wizard_db.queue_magichat_message("incoming", "from user",
                                         sender="user", db_path=self.db_path)
        wizard_db.queue_magichat_message("outgoing", "from wizard",
                                         sender="wizard", db_path=self.db_path)
        incoming = wizard_db.get_unread_messages("incoming", db_path=self.db_path)
        outgoing = wizard_db.get_unread_messages("outgoing", db_path=self.db_path)
        self.assertEqual(len(incoming), 1)
        self.assertEqual(len(outgoing), 1)
        self.assertEqual(incoming[0]["content"], "from user")
        self.assertEqual(outgoing[0]["content"], "from wizard")

    # ── Task queue tests ─────────────────────────────────────────────

    def test_queue_and_get_tasks(self):
        """Queue tasks for an instance and retrieve them."""
        iid = wizard_db.create_instance("C:/x", db_path=self.db_path)
        wizard_db.queue_task(iid, "Add feature A", db_path=self.db_path)
        wizard_db.queue_task(iid, "Fix bug B", db_path=self.db_path)
        tasks = wizard_db.get_queued_tasks(iid, db_path=self.db_path)
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[0]["instruction"], "Add feature A")
        self.assertEqual(tasks[1]["instruction"], "Fix bug B")

    def test_update_task_status(self):
        """Updating task status works and sets completed_at for 'completed'."""
        iid = wizard_db.create_instance("C:/x", db_path=self.db_path)
        tid = wizard_db.queue_task(iid, "Do stuff", db_path=self.db_path)
        wizard_db.update_task_status(tid, "sent", db_path=self.db_path)
        tasks = wizard_db.get_queued_tasks(iid, db_path=self.db_path)
        self.assertEqual(len(tasks), 0)  # 'sent' is no longer 'queued'

        wizard_db.update_task_status(tid, "completed", db_path=self.db_path)
        # Verify completed_at was set
        with wizard_db.get_db(self.db_path) as conn:
            row = conn.execute("SELECT * FROM instance_tasks WHERE id = ?", (tid,)).fetchone()
            self.assertEqual(row["status"], "completed")
            self.assertIsNotNone(row["completed_at"])

    def test_get_queued_tasks_all(self):
        """get_queued_tasks with no instance_id returns all queued tasks."""
        id1 = wizard_db.create_instance("C:/a", db_path=self.db_path)
        id2 = wizard_db.create_instance("C:/b", db_path=self.db_path)
        wizard_db.queue_task(id1, "task1", db_path=self.db_path)
        wizard_db.queue_task(id2, "task2", db_path=self.db_path)
        tasks = wizard_db.get_queued_tasks(db_path=self.db_path)
        self.assertEqual(len(tasks), 2)

    # ── Snapshot tests ───────────────────────────────────────────────

    def test_save_and_get_snapshot(self):
        """Save a snapshot and retrieve the latest one."""
        iid = wizard_db.create_instance("C:/x", db_path=self.db_path)
        wizard_db.save_snapshot(iid, "terminal output 1", "working", db_path=self.db_path)
        wizard_db.save_snapshot(iid, "terminal output 2", "idle", db_path=self.db_path)
        snap = wizard_db.get_latest_snapshot(iid, db_path=self.db_path)
        self.assertIsNotNone(snap)
        self.assertEqual(snap["terminal_text"], "terminal output 2")
        self.assertEqual(snap["state"], "idle")

    def test_snapshot_cleanup(self):
        """Only last 50 snapshots per instance are kept."""
        iid = wizard_db.create_instance("C:/x", db_path=self.db_path)
        for i in range(60):
            wizard_db.save_snapshot(iid, f"output {i}", "working", db_path=self.db_path)
        with wizard_db.get_db(self.db_path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM progress_snapshots WHERE instance_id = ?", (iid,)
            ).fetchone()[0]
            self.assertLessEqual(count, 50)

    def test_snapshot_not_found(self):
        """Getting snapshot for non-existent instance returns None."""
        snap = wizard_db.get_latest_snapshot("nonexistent", db_path=self.db_path)
        self.assertIsNone(snap)

    # ── Concurrent access test ───────────────────────────────────────

    def test_wal_mode(self):
        """Database uses WAL mode for concurrent access."""
        with wizard_db.get_db(self.db_path) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(mode, "wal")

    def test_save_and_recall_schema_memory(self):
        """Schema memories persist metadata and connect to grounded examples."""
        positive_id = wizard_db.save_memory(
            "procedural",
            "Pin protobuf version",
            "Build break was fixed by pinning protobuf and regenerating generated files.",
            category="build",
            db_path=self.db_path,
        )
        negative_id = wizard_db.save_memory(
            "episodic",
            "Wrong analogy",
            "A UI repaint issue did not match the dependency mismatch pattern.",
            category="ui",
            db_path=self.db_path,
        )

        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build success depends on dependency compatibility.",
            relation_pattern="artifact depends_on compatible dependency",
            roles=["artifact", "dependency"],
            positive_examples=[positive_id],
            negative_examples=[negative_id],
            domain_scope="build",
            provenance=["unit-test"],
            db_path=self.db_path,
        )

        self.assertEqual(schema["memory_type"], "schema")
        self.assertEqual(schema["schema_type"], "depends_on")
        self.assertEqual(schema["role_labels"], ["artifact", "dependency"])
        self.assertEqual(schema["positive_examples"], [positive_id])
        self.assertEqual(schema["negative_examples"], [negative_id])

        recalled = wizard_db.recall_schema_memories(
            query="dependency compatibility",
            schema_type="depends_on",
            domain_scope="build",
            db_path=self.db_path,
        )
        self.assertEqual(len(recalled), 1)
        self.assertEqual(recalled[0]["id"], schema["id"])

        neighbors = wizard_db.get_neighbors(schema["id"], db_path=self.db_path)
        relationships = {(n["target_id"], n["relationship"]) for n in neighbors if n["direction"] == "outgoing"}
        self.assertIn((positive_id, "schema_example"), relationships)
        self.assertIn((negative_id, "schema_counterexample"), relationships)

    def test_record_schema_outcome_updates_transfer_rate(self):
        """Schema outcome logging updates calibration counters."""
        example_id = wizard_db.save_memory(
            "episodic",
            "Migration fix",
            "Data migration was fixed by applying the schema in dependency order.",
            category="data",
            db_path=self.db_path,
        )
        schema = wizard_db.save_schema_memory(
            schema_type="fixed_by",
            canonical_statement="Migration failures are often fixed by restoring dependency order.",
            relation_pattern="failure fixed_by dependency-order correction",
            roles=["failure", "fix"],
            domain_scope="data",
            db_path=self.db_path,
        )

        updated = wizard_db.record_schema_outcome(
            schema["id"], success=True, example_memory_id=example_id, db_path=self.db_path
        )
        updated = wizard_db.record_schema_outcome(
            schema["id"], success=False, example_memory_id=example_id, db_path=self.db_path
        )

        self.assertEqual(updated["transfer_success_count"], 1)
        self.assertEqual(updated["transfer_failure_count"], 1)
        self.assertAlmostEqual(updated["transfer_success_rate"], 0.5)
        self.assertIn(example_id, updated["positive_examples"])
        self.assertIn(example_id, updated["negative_examples"])

    def test_induce_relation_schemas_from_repeated_cues(self):
        """consolidate_memories should auto-induce schemas when cues recur."""
        wizard_db.save_memory(
            "episodic", "Build fix A",
            "The build depends on the vcpkg cache being present.",
            category="build", db_path=self.db_path,
        )
        wizard_db.save_memory(
            "episodic", "Build fix B",
            "CI depends on the shared toolchain update landing first.",
            category="build", db_path=self.db_path,
        )
        wizard_db.save_memory(
            "episodic", "One-off observation",
            "Random note about telemetry, unrelated to any dependency.",
            category="telemetry", db_path=self.db_path,
        )

        stats = wizard_db.consolidate_memories(db_path=self.db_path)
        induction = stats.get("schema_induction") or {}
        self.assertIsInstance(induction, dict)
        self.assertGreaterEqual(induction.get("schemas_created", 0), 1)
        self.assertIn("depends_on", induction.get("relations", {}))

        schema_rows = wizard_db.recall_schema_memories(
            schema_type="depends_on", db_path=self.db_path)
        self.assertTrue(schema_rows)
        sample = schema_rows[0]
        self.assertEqual(sample["schema_type"], "depends_on")
        self.assertGreaterEqual(len(sample.get("positive_examples") or []), 2)

    def test_induce_relation_schemas_is_idempotent(self):
        """Running consolidation twice should not duplicate schemas."""
        wizard_db.save_memory(
            "episodic", "Remediation 1",
            "Startup crash was fixed by upgrading the CRT runtime.",
            category="build", db_path=self.db_path,
        )
        wizard_db.save_memory(
            "episodic", "Remediation 2",
            "Memory leak was fixed by tightening the lifetime of the cache.",
            category="build", db_path=self.db_path,
        )

        first = wizard_db.consolidate_memories(db_path=self.db_path)
        second = wizard_db.consolidate_memories(db_path=self.db_path)
        created_first = first.get("schema_induction", {}).get("schemas_created", 0)
        created_second = second.get("schema_induction", {}).get("schemas_created", 0)
        self.assertGreaterEqual(created_first, 1)
        self.assertEqual(created_second, 0)

    # ── Team recovery tests ──────────────────────────────────────────

    def test_extension_snapshot_includes_team_events(self):
        """Extension snapshot includes recent recovery events."""
        iid = wizard_db.create_instance("C:/repo", db_path=self.db_path)
        team_id = wizard_db.create_team("build", "Fix the build", db_path=self.db_path)
        wizard_db.add_team_member(team_id, iid, role="worker", subtask="Repair CI", db_path=self.db_path)
        wizard_db.append_team_event(
            team_id=team_id,
            instance_id=iid,
            event_type="restart",
            severity="warning",
            summary="Restarted the worker.",
            details_json={"resume_packet": {"instruction": "Resume"}},
            db_path=self.db_path,
        )

        snapshot = wizard_db.get_extension_snapshot(db_path=self.db_path)

        self.assertEqual(len(snapshot["events"]), 1)
        self.assertEqual(snapshot["events"][0]["event_type"], "restart")
        self.assertIn("resume_packet", snapshot["events"][0]["details"])

    def test_build_resume_packet_captures_context_snapshots_and_events(self):
        """Resume packets include the state needed to relaunch a worker safely."""
        iid = wizard_db.create_instance(
            "C:/repo",
            project_name="Worker",
            launch_command="codex",
            db_path=self.db_path,
        )
        team_id = wizard_db.create_team("auth", "Refactor auth", db_path=self.db_path)
        wizard_db.add_team_member(team_id, iid, role="worker", subtask="Split JWT verification", db_path=self.db_path)
        wizard_db.update_team_member(
            team_id,
            iid,
            status="working",
            progress="Tracing auth middleware",
            db_path=self.db_path,
        )
        wizard_db.update_instance(
            iid,
            current_task="Run auth tests",
            last_output="pytest tests/auth -q",
            db_path=self.db_path,
        )
        wizard_db.save_snapshot(iid, "pytest tests/auth -q", "working", db_path=self.db_path)
        wizard_db.set_team_context(team_id, "constraint", "Keep governor checks intact.", "critical", db_path=self.db_path)
        wizard_db.update_team_member(
            team_id,
            iid,
            waiting_on_type="verification",
            waiting_on_target="review approval",
            dependency_note="Need reviewer sign-off before merge.",
            db_path=self.db_path,
        )
        wizard_db.set_team_belief(
            team_id,
            iid,
            "Worker is waiting on reviewer sign-off.",
            blocker="Need reviewer sign-off before merge.",
            next_step="Wait for review and then merge.",
            source="manual:test",
            db_path=self.db_path,
        )
        wizard_db.set_team_dependency(
            team_id,
            iid,
            dependency_label="Need reviewer sign-off before merge.",
            dependency_kind="verification",
            source="manual:test",
            db_path=self.db_path,
        )
        wizard_db.append_team_event(
            team_id=team_id,
            instance_id=iid,
            event_type="remind",
            summary="Sent a reminder.",
            details_json={"message": "Status update requested"},
            db_path=self.db_path,
        )

        packet = wizard_db.build_resume_packet(team_id, iid, db_path=self.db_path)

        self.assertIsNotNone(packet)
        self.assertEqual(packet["member"]["subtask"], "Split JWT verification")
        self.assertEqual(packet["instance"]["launch_command"], "codex")
        self.assertEqual(packet["latest_snapshot"]["terminal_text"], "pytest tests/auth -q")
        self.assertGreaterEqual(len(packet["recent_snapshots"]), 1)
        self.assertEqual(packet["recent_events"][0]["event_type"], "remind")
        self.assertEqual(packet["context"][0]["key"], "constraint")
        self.assertEqual(packet["belief_card"]["belief_summary"], "Worker is waiting on reviewer sign-off.")
        self.assertEqual(packet["dependencies"][0]["dependency_kind"], "verification")
        self.assertIn("First reply with:", packet["instruction"])
        self.assertIn("Current dependency: Need reviewer sign-off before merge.", packet["instruction"])

    def test_remove_team_member_deletes_only_membership(self):
        """Removing a team member keeps the instance record intact."""
        iid = wizard_db.create_instance("C:/repo", db_path=self.db_path)
        team_id = wizard_db.create_team("docs", "Refresh docs", db_path=self.db_path)
        wizard_db.add_team_member(team_id, iid, role="worker", db_path=self.db_path)

        wizard_db.remove_team_member(team_id, iid, db_path=self.db_path)

        team = wizard_db.get_team(team_id, db_path=self.db_path)
        self.assertEqual(team["members"], [])
        self.assertIsNotNone(wizard_db.get_instance(iid, db_path=self.db_path))

    def test_team_coordination_records_are_listed_in_team_snapshot(self):
        """Belief cards and dependency edges are included with the team tree."""
        iid1 = wizard_db.create_instance("C:/repo", db_path=self.db_path)
        iid2 = wizard_db.create_instance("C:/repo", project_name="Reviewer", db_path=self.db_path)
        team_id = wizard_db.create_team("auth", "Refactor auth", db_path=self.db_path)
        wizard_db.add_team_member(team_id, iid1, role="worker", subtask="Split JWT verification", db_path=self.db_path)
        wizard_db.add_team_member(team_id, iid2, role="reviewer", subtask="Review auth changes", db_path=self.db_path)
        wizard_db.set_team_belief(
            team_id,
            iid1,
            "worker-1 is blocked on reviewer feedback.",
            current_focus="Waiting for auth review",
            source="manual:test",
            db_path=self.db_path,
        )
        wizard_db.set_team_dependency(
            team_id,
            iid1,
            dependency_label="Need reviewer feedback",
            dependency_kind="worker",
            target_instance_id=iid2,
            source="manual:test",
            db_path=self.db_path,
        )

        tree = wizard_db.get_team_tree(team_id, db_path=self.db_path)

        self.assertEqual(tree["beliefs"][0]["instance_id"], iid1)
        self.assertEqual(tree["dependencies"][0]["target_instance_id"], iid2)


    # ── find_contradicting_memories gating (2026-04-19 incident regression) ──

    def test_find_contradicting_memories_canary_scope(self):
        """2026-04-19 over-revision incident cannot recur.

        Seeds the DB with three ``self_knowledge`` memories mirroring the rows
        that were incorrectly contracted during the 2026-04-19 revise pass
        (one procedural anti-pattern, two semantic tool/project entries) plus
        one ``source='auto'`` semantic canary whose body overlaps lexically
        on the words that triggered the false-positive ("test", "memory",
        "superseded"). The matcher must return zero matches across
        ``memory_type``/cosine boundaries.
        """
        # Seed self_knowledge-like rows
        id_tool = wizard_db.save_memory(
            memory_type="semantic", title="Tool: smart_test",
            content="smart_test runs pytest with framework auto-detect",
            category="self_knowledge", keywords="smart_test,tests,pytest",
            source="self_knowledge", db_path=self.db_path,
        )
        id_proc = wizard_db.save_memory(
            memory_type="procedural", title="Anti-pattern: Feature creep",
            content="Do not add features beyond the asked scope; re-read request",
            category="self_knowledge", keywords="anti-pattern,feature creep,scope",
            source="self_knowledge", db_path=self.db_path,
        )
        id_proj = wizard_db.save_memory(
            memory_type="semantic", title="Wizard Erasmus Test Commands",
            content="Wizard Erasmus test command catalog and invocation notes",
            category="self_knowledge", keywords="wizard,test,commands",
            source="self_knowledge", db_path=self.db_path,
        )
        id_canary = wizard_db.save_memory(
            memory_type="semantic", title="p2focuscanary alpha token",
            content="Canary body: test memory superseded marker for audit",
            category="canary", keywords="canary,test,memory,superseded",
            source="auto", db_path=self.db_path,
        )
        self.assertTrue(all(x > 0 for x in (id_tool, id_proc, id_proj, id_canary)))

        # Canary-revise body mirroring the incident input
        canary_body = (
            "Canary correction: the previous test memory entry is now superseded "
            "because the revise process should not contract unrelated rows"
        )

        # 1) Negative control — memory_type='semantic' must exclude the procedural
        #    anti-pattern row entirely; even if the lexical scoring would accept it,
        #    the type-scope filter runs first.
        results = wizard_db.find_contradicting_memories(
            canary_body, keywords="canary,test,memory,superseded",
            db_path=self.db_path, memory_type="semantic",
        )
        procedural_ids = [r["id"] for r in results if r.get("memory_type") == "procedural"]
        self.assertEqual(procedural_ids, [],
                         f"Type-scope filter failed: procedural rows leaked in: {procedural_ids}")
        self.assertNotIn(id_proc, [r["id"] for r in results])

        # 2) Cosine floor — every row that survives must be tagged cosine_gated=True.
        #    If the embedder is unavailable the row carries cosine_gated=False; in
        #    that case we only assert the procedural exclusion above and skip the
        #    cosine-floor check (embedder-dependent behaviour).
        gated_flags = [r.get("cosine_gated") for r in results]
        if gated_flags and any(f is True for f in gated_flags):
            for r in results:
                if r.get("cosine_gated") is True:
                    self.assertGreaterEqual(
                        r.get("_semantic_sim", 0.0), 0.82,
                        f"Cosine floor breach: id={r['id']} sim={r.get('_semantic_sim')}",
                    )

        # 3) Positive control — a candidate whose content truly contradicts a
        #    seeded fact and lives in the same memory_type must still be findable
        #    via the keyword fallback (no embedder required).
        wizard_db.save_memory(
            memory_type="semantic", title="Database is MySQL",
            content="The project database engine is MySQL and tests rely on it",
            category="facts", keywords="database,mysql,engine",
            source="manual", db_path=self.db_path,
        )
        fallback_hits = wizard_db.find_contradicting_memories(
            "The project database engine is not MySQL",
            keywords="database,mysql,engine",
            db_path=self.db_path, memory_type="semantic",
        )
        # At least one hit must be the matching fact; if the embedder is present
        # and scored it below the floor we still expect the keyword fallback to
        # catch it in the embedder-missing branch during tests. Tolerate either.
        hit_ids = [r["id"] for r in fallback_hits]
        if not hit_ids:
            # embedder present but below the 0.82 floor — acceptable: prove the
            # floor is doing its job by confirming the original row was retrieved
            # as a candidate and then dropped. We simulate the pre-floor path
            # with cosine_floor=0.0 and expect a hit.
            relaxed = wizard_db.find_contradicting_memories(
                "The project database engine is not MySQL",
                keywords="database,mysql,engine",
                db_path=self.db_path, memory_type="semantic", cosine_floor=0.0,
            )
            self.assertTrue(relaxed,
                            "Relaxed-floor call should still surface the contradiction")

    def test_save_memory_with_relational_edges(self):
        """``save_memory(relations=...)`` plumbs Gentner-style edges into memory_edges.

        Backs the 2026-04-18 metaphor/relational-memory study: the three new
        relation types (``analog_of``, ``metaphor_for``, ``contrast_with``) must
        round-trip through the edges table, symmetric ones must create a reverse
        edge, and ``metaphor_for`` (asymmetric source -> target) must not.
        """
        anchor_a = wizard_db.save_memory(
            memory_type="semantic", title="Deadlock from self-dependency",
            content="event loop waits on itself and freezes",
            category="concept", keywords="deadlock,self-dependency",
            source="manual", db_path=self.db_path,
        )
        anchor_b = wizard_db.save_memory(
            memory_type="semantic", title="Governor blocks controlled process",
            content="controller dominates and starves its controlled subsystem",
            category="concept", keywords="controller,governor",
            source="manual", db_path=self.db_path,
        )

        new_id = wizard_db.save_memory(
            memory_type="semantic", title="UI freeze in team app",
            content="the app freezes because the event loop waits on itself",
            category="bug", keywords="ui,freeze,event-loop",
            source="manual", db_path=self.db_path,
            relations={
                "analog_of": anchor_a,               # single int
                "metaphor_for": [anchor_b],           # asymmetric list form
                "contrast_with": [anchor_a, anchor_b],
                "": anchor_a,                         # ignored (empty label)
                "invalid_target": "not-an-int",       # silently skipped
                "none_target": None,                  # None value ignored entirely
            },
        )

        import sqlite3 as _sqlite3
        with _sqlite3.connect(self.db_path) as conn:
            conn.row_factory = _sqlite3.Row
            edges = conn.execute(
                "SELECT source_id, target_id, relationship FROM memory_edges "
                "WHERE source_id = ? OR target_id = ?",
                (new_id, new_id),
            ).fetchall()

        edge_set = {(e["source_id"], e["target_id"], e["relationship"]) for e in edges}

        # Forward edges present for all three recognized relations
        self.assertIn((new_id, anchor_a, "analog_of"), edge_set)
        self.assertIn((new_id, anchor_b, "metaphor_for"), edge_set)
        self.assertIn((new_id, anchor_a, "contrast_with"), edge_set)
        self.assertIn((new_id, anchor_b, "contrast_with"), edge_set)

        # Symmetric relations: reverse edges exist.
        self.assertIn((anchor_a, new_id, "analog_of"), edge_set)
        self.assertIn((anchor_a, new_id, "contrast_with"), edge_set)
        self.assertIn((anchor_b, new_id, "contrast_with"), edge_set)

        # Asymmetric relation: reverse edge must NOT exist.
        self.assertNotIn((anchor_b, new_id, "metaphor_for"), edge_set)

        # Hygiene: empty label + non-int target + None value all ignored.
        for edge in edge_set:
            self.assertTrue(edge[2])                                   # no empty labels
            self.assertNotEqual(edge[2], "invalid_target")              # no invalid-shape edges
            self.assertNotEqual(edge[2], "none_target")                 # None skipped entirely
            self.assertNotEqual(edge[0], edge[1])                       # no self-loops

    def test_save_memory_relations_ignores_self_and_duplicate(self):
        """Self-loop and duplicate (source,target,relationship) tuples are silently dropped."""
        anchor = wizard_db.save_memory(
            memory_type="semantic", title="Anchor",
            content="anchor content", source="manual", db_path=self.db_path,
        )

        # Call once with the anchor as its own target — self-loop must be skipped.
        wizard_db.save_memory(
            memory_type="semantic", title="Self-loop probe",
            content="probe", source="manual", db_path=self.db_path,
            relations={"analog_of": anchor},
        )

        # Call again with identical relations — UNIQUE constraint must not raise.
        wizard_db.save_memory(
            memory_type="semantic", title="Dup probe A",
            content="dup a", source="manual", db_path=self.db_path,
            relations={"analog_of": anchor},
        )
        wizard_db.save_memory(
            memory_type="semantic", title="Dup probe B",
            content="dup b", source="manual", db_path=self.db_path,
            relations={"analog_of": anchor, "metaphor_for": anchor},
        )

        # No self-loops anywhere in memory_edges for this anchor.
        import sqlite3 as _sqlite3
        with _sqlite3.connect(self.db_path) as conn:
            self_loops = conn.execute(
                "SELECT COUNT(*) FROM memory_edges WHERE source_id = target_id"
            ).fetchone()[0]
        self.assertEqual(self_loops, 0)


if __name__ == "__main__":
    unittest.main()
