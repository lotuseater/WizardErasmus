#!/usr/bin/env python3
"""Tests for wizard_mcp_server.py - MCP protocol and tool dispatch."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wizard_mcp_server
import wizard_db


class TestStateInference(unittest.TestCase):
    """Test _infer_state OCR text analysis."""

    def test_idle_prompt(self):
        """Detect idle state from Claude Code > prompt."""
        self.assertEqual(wizard_mcp_server._infer_state("Some output\n>"), "idle")
        self.assertEqual(wizard_mcp_server._infer_state("Done.\n> "), "idle")

    def test_working(self):
        """Default state is working when text is present."""
        self.assertEqual(wizard_mcp_server._infer_state("Reading files...\nAnalyzing code"), "working")

    def test_waiting_input(self):
        """Detect permission/approval prompts."""
        self.assertEqual(wizard_mcp_server._infer_state("Allow this edit?\nyes/no"), "waiting_input")
        self.assertEqual(wizard_mcp_server._infer_state("Do you want to proceed?"), "waiting_input")

    def test_error(self):
        """Detect error state."""
        self.assertEqual(wizard_mcp_server._infer_state("Something\nError: connection failed"), "error")
        self.assertEqual(wizard_mcp_server._infer_state("Traceback (most recent call last)"), "error")

    def test_empty(self):
        """Empty text returns unknown."""
        self.assertEqual(wizard_mcp_server._infer_state(""), "unknown")
        self.assertEqual(wizard_mcp_server._infer_state(None), "unknown")


class TestToolRegistry(unittest.TestCase):
    """Test that all tools are properly registered."""

    def test_tools_registered(self):
        """At least 40 tools should be registered (DAB + VSCode + instance + magichat)."""
        self.assertGreaterEqual(len(wizard_mcp_server.TOOLS), 40)

    def test_tool_names_unique(self):
        """All tool names should be unique."""
        names = [t["name"] for t in wizard_mcp_server.TOOLS]
        self.assertEqual(len(names), len(set(names)))

    def test_all_tools_have_schema(self):
        """Every tool has name, description, inputSchema, and handler."""
        for t in wizard_mcp_server.TOOLS:
            self.assertIn("name", t)
            self.assertIn("description", t)
            self.assertIn("inputSchema", t)
            self.assertIn("handler", t)
            self.assertTrue(callable(t["handler"]))

    def test_dab_tools_present(self):
        """Key DAB tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "dab_find_window", "dab_click", "dab_screenshot", "dab_type_text",
            "dab_send_keys", "dab_ocr", "dab_tree", "dab_list_windows",
            "dab_clipboard_get", "dab_clipboard_set", "dab_scroll",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")

    def test_vscode_tools_present(self):
        """Key VS Code tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "vscode_find", "vscode_open_project", "vscode_command_palette",
            "vscode_terminal_run", "vscode_launch_claude", "vscode_launch_agent",
            "vscode_ocr_terminal",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")

    def test_instance_tools_present(self):
        """Instance management tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "list_instances", "get_instance", "create_instance",
            "stop_instance", "send_to_instance", "read_instance_output",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")

    def test_magichat_tools_present(self):
        """MagicHat communication tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "check_magichat_messages", "send_magichat_update", "mark_messages_read",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")

    def test_team_tools_present(self):
        """Core team orchestration tools should be registered."""
        names = {t["name"] for t in wizard_mcp_server.TOOLS}
        expected = {
            "create_team", "bootstrap_team", "add_team_member", "start_team", "team_status",
        }
        for name in expected:
            self.assertIn(name, names, f"Missing tool: {name}")


class TestMCPProtocol(unittest.TestCase):
    """Test MCP JSON-RPC message handling."""

    def test_handle_tools_list(self):
        """tools/list returns all registered tools."""
        # Capture the response
        responses = []
        original_write = wizard_mcp_server.write_message
        wizard_mcp_server.write_message = lambda msg: responses.append(msg)
        try:
            wizard_mcp_server.handle_tools_list("req-1", {})
            self.assertEqual(len(responses), 1)
            result = responses[0]["result"]
            self.assertIn("tools", result)
            self.assertGreaterEqual(len(result["tools"]), 40)
            # Verify tool structure
            tool = result["tools"][0]
            self.assertIn("name", tool)
            self.assertIn("description", tool)
            self.assertIn("inputSchema", tool)
        finally:
            wizard_mcp_server.write_message = original_write

    def test_handle_initialize(self):
        """initialize returns server info and capabilities."""
        responses = []
        original_write = wizard_mcp_server.write_message
        wizard_mcp_server.write_message = lambda msg: responses.append(msg)
        try:
            wizard_mcp_server.handle_initialize("req-1", {})
            result = responses[0]["result"]
            self.assertEqual(result["serverInfo"]["name"], "wizard-erasmus")
            self.assertIn("tools", result["capabilities"])
        finally:
            wizard_mcp_server.write_message = original_write

    def test_handle_tools_call_unknown(self):
        """Calling unknown tool returns error."""
        responses = []
        original_write = wizard_mcp_server.write_message
        wizard_mcp_server.write_message = lambda msg: responses.append(msg)
        try:
            wizard_mcp_server.handle_tools_call("req-1", {"name": "nonexistent_tool", "arguments": {}})
            result = responses[0]["result"]
            self.assertTrue(result.get("isError", False))
        finally:
            wizard_mcp_server.write_message = original_write


class TestInstanceToolsWithDb(unittest.TestCase):
    """Test instance management tools against a real temp database."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = self.tmp.name
        self.tmp.close()
        wizard_db.init_db(self.db_path)
        # Patch the db() function to use our test database
        self._orig_db_path = wizard_db.DEFAULT_DB_PATH
        wizard_db.DEFAULT_DB_PATH = self.db_path
        # Force reimport of db module in mcp server
        wizard_mcp_server._db = wizard_db

    def tearDown(self):
        wizard_db.DEFAULT_DB_PATH = self._orig_db_path
        wizard_mcp_server._db = None
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def _create_worker_team(self):
        instance_id = wizard_db.create_instance(
            "C:/repo",
            project_name="Worker",
            launch_command="codex",
            db_path=self.db_path,
        )
        team_id = wizard_db.create_team("build", "Fix build failures", db_path=self.db_path)
        wizard_db.add_team_member(team_id, instance_id, role="worker", subtask="Repair CI", db_path=self.db_path)
        return team_id, instance_id

    def _create_bootstrap_team(self, with_fenrus=False):
        result = wizard_mcp_server.tool_create_team({
            "name": "auth-refactor",
            "task": "Refactor auth, tests, and documentation",
            "subtasks": [
                "Refactor auth module",
                "Add verification and tests",
                "Update developer documentation",
            ],
        })
        team_id = result["team_id"]
        fenrus_id = None
        if with_fenrus:
            fenrus_id = wizard_db.create_instance(
                "C:/repo",
                project_name="Fenrus",
                launch_command="codex",
                db_path=self.db_path,
            )
            wizard_db.add_team_member(team_id, fenrus_id, role="reviewer", subtask="Challenge the plan and oversee execution", db_path=self.db_path)
            wizard_db.set_team_context(team_id, "fenrus_instance_id", fenrus_id, priority="high", db_path=self.db_path)
        return team_id, fenrus_id

    def test_list_instances_empty(self):
        """list_instances returns empty list initially."""
        result = wizard_mcp_server.tool_list_instances({})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["instances"], [])

    def test_check_magichat_messages_empty(self):
        """check_magichat_messages returns empty when no messages."""
        result = wizard_mcp_server.tool_check_magichat_messages({})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["count"], 0)

    def test_send_magichat_update(self):
        """send_magichat_update queues a message."""
        result = wizard_mcp_server.tool_send_magichat_update(
            {"message": "Task completed!", "instance_id": "test-123"}
        )
        self.assertEqual(result["status"], "ok")
        self.assertIn("msg_id", result)
        # Verify it's in the outgoing queue
        msgs = wizard_db.get_unread_messages("outgoing", db_path=self.db_path)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["content"], "Task completed!")

    def test_get_instance_not_found(self):
        """get_instance returns error for missing instance."""
        result = wizard_mcp_server.tool_get_instance({"instance_id": "nope"})
        self.assertEqual(result["status"], "error")

    def test_mark_messages_read(self):
        """mark_messages_read works correctly."""
        mid = wizard_db.queue_magichat_message("incoming", "test", sender="user",
                                                db_path=self.db_path)
        result = wizard_mcp_server.tool_mark_messages_read({"message_ids": [mid]})
        self.assertEqual(result["status"], "ok")
        msgs = wizard_db.get_unread_messages("incoming", db_path=self.db_path)
        self.assertEqual(len(msgs), 0)

    def test_prepare_context_includes_schema_briefing(self):
        """prepare_context surfaces schema memories before raw recall."""
        wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build stability depends on dependency compatibility.",
            relation_pattern="artifact depends_on dependency compatibility",
            roles=["artifact", "dependency"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_prepare_context({
            "task_description": "Fix a build dependency compatibility problem",
            "domain": "build",
        })

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["briefing"]["schemas"])
        self.assertEqual(result["briefing"]["schemas"][0]["schema_type"], "depends_on")

    def test_prepare_context_promotes_schema_grounded_examples(self):
        """prepare_context should surface grounded examples alongside schema recall."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build stability depends on dependency compatibility.",
            relation_pattern="artifact depends_on dependency compatibility",
            roles=["artifact", "dependency"],
            domain_scope="build",
            db_path=self.db_path,
        )
        example_id = wizard_db.save_memory(
            "procedural",
            "Protobuf compatibility fix",
            "The build recovered after pinning protobuf to a compatible version and rebuilding.",
            category="build",
            project_scope="Cognos",
            db_path=self.db_path,
        )
        wizard_db.add_edge(schema["id"], example_id, "schema_example", weight=1.4, db_path=self.db_path)

        result = wizard_mcp_server.tool_prepare_context({
            "task_description": "Fix the build after a protobuf compatibility regression",
            "domain": "build",
        })

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["briefing"]["schema_examples"])
        self.assertEqual(result["briefing"]["schema_examples"][0]["schema_type"], "depends_on")
        self.assertEqual(result["briefing"]["relevant_memories"][0]["title"], "Protobuf compatibility fix")

    def test_analogical_transfer_returns_schema_and_role_mapping(self):
        """analogical_transfer explains matched relation patterns, not just overlap."""
        wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build stability depends on dependency compatibility.",
            relation_pattern="artifact depends_on dependency compatibility",
            roles=["artifact", "dependency"],
            domain_scope="build",
            db_path=self.db_path,
        )
        wizard_db.save_memory(
            "procedural",
            "Protobuf mismatch fix",
            "The CI build depends on a compatible protobuf version and was fixed by pinning "
            "protobuf 5.0, regenerating sources, and rebuilding.",
            category="build",
            project_scope="Cognos",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_analogical_transfer({
            "problem_description": "Our current CI build depends on the right protobuf version "
                                   "and the mismatch is breaking linking.",
            "domain": "build",
        })

        self.assertEqual(result["status"], "ok")
        self.assertGreaterEqual(result["analogies_found"], 1)
        self.assertTrue(result["matched_schemas"])
        best = result["analogies"][0]
        self.assertEqual(best["matched_schema"]["schema_type"], "depends_on")
        self.assertEqual(best["role_mapping"]["relation"], "depends_on")
        self.assertIn("relation structure matched explicitly", best["confidence_notes"])
        self.assertIn(best["role_mapping"]["candidate_source"], ("text", "graph", "schema"))

    def test_analogical_transfer_prefers_relation_structure_over_surface_overlap(self):
        """Structurally aligned fixes should win even when lexical overlap is weaker."""
        schema = wizard_db.save_schema_memory(
            schema_type="fixed_by",
            canonical_statement="Build failures are often fixed by restoring dependency order.",
            relation_pattern="failure fixed_by dependency-order correction",
            roles=["failure", "fix"],
            domain_scope="build",
            db_path=self.db_path,
        )
        structured_memory_id = wizard_db.save_memory(
            "procedural",
            "Dependency order fix",
            "The link failure was fixed by rebuilding dependencies in the correct order.",
            category="build",
            project_scope="Cognos",
            db_path=self.db_path,
        )
        noisy_memory_id = wizard_db.save_memory(
            "procedural",
            "Token validation issue",
            "Authentication token mismatch caused user login failures until claims validation was corrected.",
            category="security",
            project_scope="Wizard",
            db_path=self.db_path,
        )
        wizard_db.add_edge(schema["id"], structured_memory_id, "schema_example", weight=1.4, db_path=self.db_path)
        wizard_db.add_edge(structured_memory_id, schema["id"], "instantiates_schema", weight=1.1, db_path=self.db_path)
        wizard_db.add_edge(noisy_memory_id, structured_memory_id, "similar_to", weight=0.5, db_path=self.db_path)

        result = wizard_mcp_server.tool_analogical_transfer({
            "problem_description": "The linker break was resolved after correcting the prerequisite build order.",
            "domain": "build",
        })

        self.assertEqual(result["status"], "ok")
        self.assertGreaterEqual(result["analogies_found"], 1)
        best = result["analogies"][0]
        self.assertEqual(best["source_memory_id"], structured_memory_id)
        self.assertEqual(best["matched_schema"]["schema_type"], "fixed_by")
        self.assertGreater(best["structural_similarity"], best["lexical_similarity"])

    def test_abductive_explain_returns_schema_templates(self):
        """abductive_explain should expose schema-backed hypotheses."""
        wizard_db.save_schema_memory(
            schema_type="fixed_by",
            canonical_statement="Linker failures are often fixed by restoring dependency order.",
            relation_pattern="failure fixed_by dependency-order correction",
            roles=["failure", "fix"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_abductive_explain({
            "observations": ["The linker failure was resolved by rebuilding dependencies in order."],
            "context": "CI build issue after dependency upgrade",
            "domain": "build",
            "max_hypotheses": 4,
        })

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["matched_schemas"])
        self.assertTrue(any("schema_template" in h for h in result["hypotheses"]))
        schema_hypothesis = next(h for h in result["hypotheses"] if "schema_template" in h)
        self.assertEqual(schema_hypothesis["schema_template"]["schema_type"], "fixed_by")

    def test_abductive_explain_persists_schema_handoff_with_session_id(self):
        """Direct abductive_explain calls should persist matched schema IDs when session_id is provided."""
        schema = wizard_db.save_schema_memory(
            schema_type="fixed_by",
            canonical_statement="Linker failures are often fixed by restoring dependency order.",
            relation_pattern="failure fixed_by dependency-order correction",
            roles=["failure", "fix"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_abductive_explain({
            "observations": ["The linker failure was resolved by restoring dependency order."],
            "context": "CI build issue",
            "domain": "build",
            "session_id": "direct-abductive",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn(schema["id"], result["persisted_schema_ids"])

    def test_counterfactual_reason_returns_matched_schemas(self):
        """counterfactual_reason should use schemas as causal templates."""
        wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="A successful build depends on compatible library versions.",
            relation_pattern="build depends_on library compatibility",
            roles=["build", "library version"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_counterfactual_reason({
            "observed_outcome": "The build failed after upgrading protobuf.",
            "what_if": "What if the library version had stayed compatible?",
            "context": "Linking started failing in CI",
            "domain": "build",
        })

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["matched_schemas"])
        self.assertTrue(any(o.get("confidence") == "schema-guided"
                            for o in result["alternative_outcomes"]))

    def test_counterfactual_reason_persists_schema_handoff_with_session_id(self):
        """Direct counterfactual calls should persist matched schema IDs when session_id is provided."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="A successful build depends on compatible library versions.",
            relation_pattern="build depends_on library compatibility",
            roles=["build", "library version"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_counterfactual_reason({
            "observed_outcome": "The build failed after upgrading protobuf.",
            "what_if": "What if the library version had stayed compatible?",
            "context": "Linking started failing in CI",
            "domain": "build",
            "session_id": "direct-counterfactual",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn(schema["id"], result["persisted_schema_ids"])

    def test_error_diagnosis_returns_schema_matches(self):
        """error_diagnosis should surface matched schemas before generic hypotheses."""
        wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Linking success depends on dependency version compatibility.",
            relation_pattern="link step depends_on dependency compatibility",
            roles=["link step", "dependency version"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_error_diagnosis({
            "error_text": "undefined reference errors after protobuf upgrade",
            "context": "CI link step started failing after dependency bump",
            "domain": "build",
        })

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["schemas"])
        self.assertIn("Schema match:", result["recommendation"])

    def test_error_diagnosis_includes_schema_examples(self):
        """error_diagnosis should return grounded example memories for matched schemas."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Linking success depends on dependency version compatibility.",
            relation_pattern="link step depends_on dependency compatibility",
            roles=["link step", "dependency version"],
            domain_scope="build",
            db_path=self.db_path,
        )
        example_id = wizard_db.save_memory(
            "procedural",
            "Pinned protobuf to restore linking",
            "Undefined references disappeared after pinning protobuf to a compatible version.",
            category="build",
            project_scope="Cognos",
            db_path=self.db_path,
        )
        wizard_db.add_edge(schema["id"], example_id, "schema_example", weight=1.3, db_path=self.db_path)

        result = wizard_mcp_server.tool_error_diagnosis({
            "error_text": "undefined reference errors after protobuf upgrade",
            "context": "CI link step started failing after dependency bump",
            "domain": "build",
        })

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["schema_examples"])
        self.assertEqual(result["schema_examples"][0]["memory_id"], example_id)
        self.assertEqual(result["schema_examples"][0]["schema_type"], "depends_on")

    def test_error_diagnosis_persists_schema_handoff_with_session_id(self):
        """Direct error diagnosis calls should persist matched schema IDs when session_id is provided."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Linking success depends on dependency version compatibility.",
            relation_pattern="link step depends_on dependency compatibility",
            roles=["link step", "dependency version"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_error_diagnosis({
            "error_text": "undefined reference errors after protobuf upgrade",
            "context": "CI link step started failing after dependency bump",
            "domain": "build",
            "session_id": "direct-error",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn(schema["id"], result["persisted_schema_ids"])

    def test_record_schema_outcome_tool_updates_transfer_stats(self):
        """record_schema_outcome should calibrate schema trust directly."""
        schema = wizard_db.save_schema_memory(
            schema_type="fixed_by",
            canonical_statement="Link failures are fixed by restoring dependency order.",
            relation_pattern="failure fixed_by dependency-order correction",
            roles=["failure", "fix"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_record_schema_outcome({
            "schema_memory_id": schema["id"],
            "outcome": "success",
            "note": "Direct calibration from tool test",
        })

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["schema_type"], "fixed_by")
        self.assertEqual(result["transfer_success_count"], 1)
        self.assertEqual(result["transfer_failure_count"], 0)
        self.assertEqual(result["transfer_success_rate"], 1.0)

    def test_record_schema_outcome_creates_counterexample_memory(self):
        """record_schema_outcome should persist a grounded negative example when only a note is provided."""
        schema = wizard_db.save_schema_memory(
            schema_type="fixed_by",
            canonical_statement="Link failures are fixed by restoring dependency order.",
            relation_pattern="failure fixed_by dependency-order correction",
            roles=["failure", "fix"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_record_schema_outcome({
            "schema_memory_id": schema["id"],
            "outcome": "failure",
            "example_title": "Dependency order attempt failed",
            "example_content": "Reordering the build did not fix the linker failure.",
            "example_category": "build",
            "note": "The real issue was ABI mismatch, not build order.",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn("created_example_memory", result)
        created_id = result["created_example_memory"]["memory_id"]
        updated = wizard_db.get_schema_memory(schema["id"], db_path=self.db_path)
        self.assertIn(created_id, updated["negative_examples"])
        self.assertTrue(any("ABI mismatch" in item for item in updated["provenance"]))

    def test_record_schema_outcome_can_consume_recent_session_handoff(self):
        """record_schema_outcome should reuse recent persisted schema IDs from session_id."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build stability depends on dependency compatibility.",
            relation_pattern="artifact depends_on dependency compatibility",
            roles=["artifact", "dependency"],
            domain_scope="build",
            db_path=self.db_path,
        )
        wizard_db.save_memory(
            "procedural",
            "Protobuf mismatch fix",
            "The CI build depends on a compatible protobuf version and was fixed by pinning "
            "protobuf 5.0, regenerating sources, and rebuilding.",
            category="build",
            project_scope="Cognos",
            db_path=self.db_path,
        )

        handoff = wizard_mcp_server.tool_analogical_transfer({
            "problem_description": "Our CI build depends on the right protobuf version and the mismatch breaks linking.",
            "domain": "build",
            "session_id": "record-via-session",
        })
        self.assertIn(schema["id"], handoff["persisted_schema_ids"])

        result = wizard_mcp_server.tool_record_schema_outcome({
            "session_id": "record-via-session",
            "outcome": "success",
            "note": "Recorded without manually copying schema IDs",
        })

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["schema_memory_id"], schema["id"])
        self.assertEqual(result["transfer_success_count"], 1)
        self.assertEqual(len(result["updated_schemas"]), 1)

    def test_prepare_context_downranks_failed_schema(self):
        """prepare_context should prefer a validated schema over one with repeated failed transfer."""
        trusted = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build stability depends on dependency compatibility.",
            relation_pattern="artifact depends_on dependency compatibility",
            roles=["artifact", "dependency"],
            domain_scope="build",
            db_path=self.db_path,
        )
        degraded = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build stability depends on dependency compatibility when generated stubs match versions.",
            relation_pattern="artifact depends_on dependency compatibility",
            roles=["artifact", "dependency"],
            domain_scope="build",
            db_path=self.db_path,
        )

        wizard_db.record_schema_outcome(trusted["id"], success=True, db_path=self.db_path)
        wizard_db.record_schema_outcome(degraded["id"], success=False, db_path=self.db_path)
        wizard_db.record_schema_outcome(degraded["id"], success=False, db_path=self.db_path)

        result = wizard_mcp_server.tool_prepare_context({
            "task_description": "Fix a dependency compatibility issue in CI",
            "domain": "build",
        })

        self.assertEqual(result["status"], "ok")
        self.assertGreaterEqual(len(result["briefing"]["schemas"]), 2)
        self.assertEqual(result["briefing"]["schemas"][0]["id"], trusted["id"])

    def test_analogical_transfer_persists_schema_handoff_with_session_id(self):
        """Direct analogical_transfer calls should persist matched schema IDs when session_id is provided."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build stability depends on dependency compatibility.",
            relation_pattern="artifact depends_on dependency compatibility",
            roles=["artifact", "dependency"],
            domain_scope="build",
            db_path=self.db_path,
        )
        wizard_db.save_memory(
            "procedural",
            "Protobuf mismatch fix",
            "The CI build depends on a compatible protobuf version and was fixed by pinning "
            "protobuf 5.0, regenerating sources, and rebuilding.",
            category="build",
            project_scope="Cognos",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_analogical_transfer({
            "problem_description": "Our CI build depends on the right protobuf version and the mismatch breaks linking.",
            "domain": "build",
            "session_id": "direct-analogy",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn(schema["id"], result["persisted_schema_ids"])

    def test_after_success_workflow_records_schema_outcomes(self):
        """after_success workflow should log schema-guided wins when schema IDs are supplied."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build success depends on compatible dependency versions.",
            relation_pattern="build depends_on dependency compatibility",
            roles=["build", "dependency version"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_run_cognitive_workflow({
            "workflow": "after_success",
            "task_description": "Fix protobuf linker issue",
            "domain": "build",
            "goal": "Restore CI build",
            "steps_taken": ["Pin protobuf version", "Regenerate sources", "Rebuild"],
            "lesson_learned": "Dependency compatibility mattered more than code changes.",
            "schema_memory_ids": [schema["id"]],
            "schema_outcome": "success",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn("schema_outcomes", result)
        self.assertEqual(len(result["schema_outcomes"]), 1)
        self.assertEqual(result["schema_outcomes"][0]["transfer_success_count"], 1)

    def test_after_success_workflow_skips_degraded_session_schema_handoff(self):
        """after_success should not reuse recent schemas whose transfer record is degraded."""
        trusted = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build success depends on compatible dependency versions.",
            relation_pattern="build depends_on dependency compatibility",
            roles=["build", "dependency version"],
            domain_scope="build",
            db_path=self.db_path,
        )
        degraded = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build success depends on compatible generated stubs.",
            relation_pattern="build depends_on dependency compatibility",
            roles=["build", "dependency version"],
            domain_scope="build",
            db_path=self.db_path,
        )

        wizard_db.record_schema_outcome(trusted["id"], success=True, db_path=self.db_path)
        wizard_db.record_schema_outcome(degraded["id"], success=False, db_path=self.db_path)
        wizard_db.record_schema_outcome(degraded["id"], success=False, db_path=self.db_path)
        wizard_db.wm_set(
            "sess-degraded",
            "recent_schema_ids",
            json.dumps({"schema_ids": [trusted["id"], degraded["id"]]}),
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_run_cognitive_workflow({
            "workflow": "after_success",
            "task_description": "Fix protobuf dependency compatibility in CI",
            "domain": "build",
            "session_id": "sess-degraded",
            "goal": "Restore CI build",
            "steps_taken": ["Pin dependency", "Rebuild"],
            "lesson_learned": "Dependency compatibility mattered more than source changes.",
        })

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["matched_schema_ids"], [trusted["id"]])
        self.assertIn(degraded["id"], result["skipped_schema_ids"])
        self.assertEqual(len(result.get("schema_outcomes", [])), 1)

    def test_on_error_workflow_collects_schema_ids_from_diagnosis(self):
        """on_error should expose reusable schema IDs from the diagnosis bundle."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Linking depends on dependency version compatibility.",
            relation_pattern="link step depends_on dependency compatibility",
            roles=["link step", "dependency version"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_run_cognitive_workflow({
            "workflow": "on_error",
            "task_description": "undefined reference errors after protobuf upgrade",
            "domain": "build",
            "current_state": "CI link step failing after dependency bump",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn("diagnosis", result)
        self.assertIn(schema["id"], result["matched_schema_ids"])

    def test_full_task_workflow_collects_schema_ids_from_context(self):
        """full_task should expose schema IDs from prepare_context for later after_success reuse."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build stability depends on dependency compatibility.",
            relation_pattern="artifact depends_on dependency compatibility",
            roles=["artifact", "dependency"],
            domain_scope="build",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_run_cognitive_workflow({
            "workflow": "full_task",
            "task_description": "Fix a dependency compatibility issue in CI",
            "domain": "build",
            "have_read_target": True,
            "current_state": "completed successfully",
            "steps_taken": ["Pin dependency", "Rebuild"],
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn(schema["id"], result["matched_schema_ids"])

    def test_after_success_workflow_uses_session_schema_handoff(self):
        """after_success should reuse persisted schema IDs from an earlier workflow in the same session."""
        schema = wizard_db.save_schema_memory(
            schema_type="depends_on",
            canonical_statement="Build success depends on compatible dependency versions.",
            relation_pattern="build depends_on dependency compatibility",
            roles=["build", "dependency version"],
            domain_scope="build",
            db_path=self.db_path,
        )

        preflight = wizard_mcp_server.tool_run_cognitive_workflow({
            "workflow": "full_task",
            "task_description": "Fix protobuf dependency compatibility in CI",
            "domain": "build",
            "session_id": "sess-1",
            "have_read_target": True,
            "current_state": "completed successfully",
            "steps_taken": ["Pin dependency", "Rebuild"],
        })
        self.assertIn(schema["id"], preflight["matched_schema_ids"])

        result = wizard_mcp_server.tool_run_cognitive_workflow({
            "workflow": "after_success",
            "task_description": "Fix protobuf dependency compatibility in CI",
            "domain": "build",
            "session_id": "sess-1",
            "goal": "Restore CI build",
            "steps_taken": ["Pin dependency", "Rebuild"],
            "lesson_learned": "Dependency compatibility mattered more than source changes.",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn(schema["id"], result["matched_schema_ids"])
        self.assertEqual(len(result.get("schema_outcomes", [])), 1)
        self.assertEqual(result["schema_outcomes"][0]["transfer_success_count"], 1)

    def test_full_task_workflow_records_partial_schema_counterexample(self):
        """full_task should be able to write back a partial schema outcome from session handoff."""
        schema = wizard_db.save_schema_memory(
            schema_type="fixed_by",
            canonical_statement="Link failures are fixed by restoring dependency order.",
            relation_pattern="failure fixed_by dependency-order correction",
            roles=["failure", "fix"],
            domain_scope="build",
            db_path=self.db_path,
        )
        wizard_db.wm_set(
            "sess-partial",
            "recent_schema_ids",
            json.dumps({"schema_ids": [schema["id"]]}),
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_run_cognitive_workflow({
            "workflow": "full_task",
            "task_description": "Investigate linker failure after dependency update",
            "domain": "build",
            "session_id": "sess-partial",
            "goal": "Restore successful build",
            "current_state": "Partial progress: dependency order fix did not resolve the issue",
            "lesson_learned": "Dependency order was not the root cause; ABI mismatch remains more likely.",
            "schema_outcome": "partial",
        })

        self.assertEqual(result["status"], "ok")
        self.assertIn("schema_outcomes", result)
        self.assertEqual(result["schema_outcomes"][0]["transfer_failure_count"], 1)
        self.assertTrue(result["schema_outcomes"][0]["negative_examples"])
        updated = wizard_db.get_schema_memory(schema["id"], db_path=self.db_path)
        self.assertTrue(updated["negative_examples"])
        self.assertTrue(any("ABI mismatch" in item for item in updated["provenance"]))

    def test_suggest_team_recovery_reads_output_before_reminding(self):
        """Stale workers should be inspected before stronger recovery is applied."""
        team_id, instance_id = self._create_worker_team()
        wizard_db.update_instance(instance_id, last_output="Still analyzing the failing tests", db_path=self.db_path)

        result = wizard_mcp_server.tool_suggest_team_recovery({
            "team_id": team_id,
            "instance_id": instance_id,
            "stale_refreshes": 2,
            "no_progress_refreshes": 1,
            "minutes_since_change": 9,
        })

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["suggestion"]["action"], "read_output")
        self.assertTrue(result["suggestion"]["auto_apply"])

    def test_suggest_team_recovery_nudges_after_recent_inspection(self):
        """A stale worker that was already inspected should be reminded next."""
        team_id, instance_id = self._create_worker_team()
        wizard_db.append_team_event(
            team_id=team_id,
            instance_id=instance_id,
            event_type="read_output",
            severity="info",
            summary="Inspected output.",
            db_path=self.db_path,
        )

        result = wizard_mcp_server.tool_suggest_team_recovery({
            "team_id": team_id,
            "instance_id": instance_id,
            "stale_refreshes": 3,
            "minutes_since_change": 10,
        })

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["suggestion"]["action"], "remind")
        self.assertEqual(result["suggestion"]["reason"], "stale_after_observation")

    def test_apply_team_recovery_pause_updates_member_and_log(self):
        """Pause recovery marks the worker paused and logs the event."""
        team_id, instance_id = self._create_worker_team()

        result = wizard_mcp_server.tool_apply_team_recovery({
            "team_id": team_id,
            "instance_id": instance_id,
            "action": "pause",
        })

        self.assertEqual(result["status"], "ok")
        member = wizard_db.get_team(team_id, db_path=self.db_path)["members"][0]
        self.assertEqual(member["status"], "paused")
        events = wizard_db.list_team_events(team_id=team_id, instance_id=instance_id, db_path=self.db_path)
        self.assertEqual(events[0]["event_type"], "pause")

    def test_apply_team_recovery_replace_creates_replacement_worker(self):
        """Replacement flow keeps the team moving with a new worker and a logged resume packet."""
        team_id, instance_id = self._create_worker_team()
        wizard_db.update_team_member(
            team_id,
            instance_id,
            status="stuck",
            progress="Still failing after restart",
            db_path=self.db_path,
        )
        wizard_db.update_instance(
            instance_id,
            current_task="Repair CI",
            last_output="manual approach due to tool access confusion",
            db_path=self.db_path,
        )
        wizard_db.save_snapshot(
            instance_id,
            "manual approach due to tool access confusion",
            "working",
            db_path=self.db_path,
        )

        def fake_create_instance(args):
            new_id = wizard_db.create_instance(
                args["project_path"] or "C:/repo",
                project_name=args.get("project_name") or "Worker",
                launch_command=args.get("launch_command") or "codex",
                db_path=self.db_path,
            )
            return {"status": "ok", "instance_id": new_id}

        with patch.object(wizard_mcp_server, "tool_create_instance", side_effect=fake_create_instance), \
                patch.object(wizard_mcp_server, "tool_stop_instance", return_value={"status": "ok"}):
            result = wizard_mcp_server.tool_apply_team_recovery({
                "team_id": team_id,
                "instance_id": instance_id,
                "action": "replace",
                "auto_applied": True,
                "stop_old_instance": True,
            })

        self.assertEqual(result["status"], "ok")
        self.assertIn("new_instance_id", result)
        team = wizard_db.get_team(team_id, db_path=self.db_path)
        old_member = next(member for member in team["members"] if member["instance_id"] == instance_id)
        new_member = next(member for member in team["members"] if member["instance_id"] == result["new_instance_id"])
        self.assertEqual(old_member["status"], "replaced")
        self.assertEqual(new_member["status"], "recovering")
        events = wizard_db.list_team_events(team_id=team_id, instance_id=result["new_instance_id"], include_details=True, db_path=self.db_path)
        self.assertEqual(events[0]["event_type"], "replace")
        self.assertIn("resume_packet", events[0]["details"])

    def test_bootstrap_team_launches_workers_records_plan_and_notifies_fenrus(self):
        """Bootstrapping should launch workers, store the approved plan, and ping Fenrus when attached."""
        team_id, fenrus_id = self._create_bootstrap_team(with_fenrus=True)
        launched = []
        fenrus_messages = []

        def fake_create_instance(args):
            new_id = wizard_db.create_instance(
                args["project_path"],
                project_name=args.get("project_name"),
                launch_command=args.get("launch_command") or "claude",
                db_path=self.db_path,
            )
            launched.append(args)
            return {"status": "ok", "instance_id": new_id}

        def fake_send_to_instance(args):
            fenrus_messages.append(args)
            return {"status": "ok", "msg": "sent"}

        with patch.object(wizard_mcp_server, "tool_create_instance", side_effect=fake_create_instance), \
                patch.object(wizard_mcp_server, "tool_send_to_instance", side_effect=fake_send_to_instance):
            result = wizard_mcp_server.tool_bootstrap_team({
                "team_id": team_id,
                "project_path": "C:/repo",
                "worker_launch_command": "claude",
                "notify_fenrus": True,
            })

        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["workers"]), 3)
        self.assertTrue(result["fenrus_notified"])
        self.assertEqual(len(launched), 3)
        self.assertEqual(fenrus_messages[0]["instance_id"], fenrus_id)
        self.assertIn("Approved team plan", result["approved_plan"])
        self.assertIn("Fenrus", result["approved_by"])
        self.assertIn("assigned subtask: Refactor auth module", launched[0]["initial_instruction"])

        team = wizard_db.get_team(team_id, db_path=self.db_path)
        self.assertEqual(team["status"], "active")
        members = [member for member in team["members"] if member["instance_id"] not in {"wizard-main", fenrus_id}]
        self.assertEqual(len(members), 3)
        plan_context = next(item for item in wizard_db.get_team_context(team_id, db_path=self.db_path) if item["key"] == "approved_plan")
        self.assertIn("Wizard Erasmus and Fenrus", plan_context["value"])
        events = wizard_db.list_team_events(team_id=team_id, db_path=self.db_path)
        self.assertEqual(events[0]["event_type"], "bootstrap_worker")

    def test_bootstrap_team_is_idempotent_after_workers_exist(self):
        """A second bootstrap call should not relaunch workers for the same team."""
        team_id, _ = self._create_bootstrap_team(with_fenrus=False)

        def fake_create_instance(args):
            new_id = wizard_db.create_instance(
                args["project_path"],
                project_name=args.get("project_name"),
                launch_command=args.get("launch_command") or "claude",
                db_path=self.db_path,
            )
            return {"status": "ok", "instance_id": new_id}

        with patch.object(wizard_mcp_server, "tool_create_instance", side_effect=fake_create_instance):
            first = wizard_mcp_server.tool_bootstrap_team({
                "team_id": team_id,
                "project_path": "C:/repo",
            })
            second = wizard_mcp_server.tool_bootstrap_team({
                "team_id": team_id,
                "project_path": "C:/repo",
            })

        self.assertEqual(first["status"], "ok")
        self.assertTrue(second["already_bootstrapped"])
        self.assertEqual(len(second["workers"]), 3)

    def test_sync_team_coordination_creates_belief_cards_and_dependencies(self):
        """Coordination sync should derive belief cards and dependency edges from team state."""
        team_id, instance_id = self._create_worker_team()
        reviewer_id = wizard_db.create_instance("C:/repo", project_name="Reviewer", db_path=self.db_path)
        wizard_db.add_team_member(team_id, reviewer_id, role="reviewer", subtask="Review CI fix", db_path=self.db_path)
        wizard_db.update_team_member(
            team_id,
            instance_id,
            status="blocked",
            progress="Waiting for review",
            waiting_on_type="worker",
            waiting_on_target=reviewer_id,
            dependency_note="Need reviewer sign-off",
            db_path=self.db_path,
        )
        wizard_db.update_instance(instance_id, current_task="Fix CI", last_output="Blocked pending review", db_path=self.db_path)

        result = wizard_mcp_server.tool_sync_team_coordination({"team_id": team_id})

        self.assertEqual(result["status"], "ok")
        beliefs = wizard_db.list_team_beliefs(team_id, instance_id=instance_id, db_path=self.db_path)
        deps = wizard_db.list_team_dependencies(team_id, source_instance_id=instance_id, db_path=self.db_path)
        self.assertEqual(len(beliefs), 1)
        self.assertIn("blocked", beliefs[0]["belief_summary"])
        self.assertEqual(len(deps), 1)
        self.assertEqual(deps[0]["target_instance_id"], reviewer_id)
        self.assertEqual(deps[0]["dependency_kind"], "worker")

    def test_update_team_member_status_records_dependency_note_for_reviewing(self):
        """Review/done status updates should preserve an explicit dependency note."""
        team_id, instance_id = self._create_worker_team()

        result = wizard_mcp_server.tool_update_team_member_status({
            "team_id": team_id,
            "instance_id": instance_id,
            "status": "reviewing",
            "progress": "Patch is ready for review",
        })

        self.assertEqual(result["status"], "ok")
        member = wizard_db.get_team(team_id, db_path=self.db_path)["members"][0]
        self.assertEqual(member["dependency_note"], "No unresolved dependencies declared.")
        beliefs = wizard_db.list_team_beliefs(team_id, instance_id=instance_id, db_path=self.db_path)
        self.assertEqual(len(beliefs), 1)
        self.assertIn("review", (beliefs[0]["believed_state"] or "").lower())

    def test_set_team_dependency_updates_waiting_fields_and_manual_edge(self):
        """Explicit dependency declarations should update both member waiting state and dependency graph."""
        team_id, instance_id = self._create_worker_team()

        result = wizard_mcp_server.tool_set_team_dependency({
            "team_id": team_id,
            "source_instance_id": instance_id,
            "dependency_kind": "tool",
            "dependency_label": "Waiting on codex CLI access",
            "blocking": True,
            "status": "active",
        })

        self.assertEqual(result["status"], "ok")
        member = wizard_db.get_team(team_id, db_path=self.db_path)["members"][0]
        self.assertEqual(member["waiting_on_type"], "tool")
        self.assertEqual(member["dependency_note"], "Waiting on codex CLI access")
        deps = wizard_db.list_team_dependencies(team_id, source_instance_id=instance_id, include_resolved=True, db_path=self.db_path)
        self.assertEqual(len(deps), 1)
        self.assertEqual(deps[0]["source"], "manual:plugin")


if __name__ == "__main__":
    unittest.main()
