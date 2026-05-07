from test_team_app_support import *

class TestPlanReviewRevisionLimit(TimeoutTestCase):
    def test_plan_review_limit_requeues_revision_instead_of_forcing_execution(self):
        prefix = make_automation_prefix("plan_review_limit")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        capture_path = run_artifact_dir_for(prefix) / "fake_agent_capture.jsonl"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        if restore_state_path.exists():
            restore_state_path.unlink()
        if state_file.exists():
            state_file.unlink()
        if capture_path.exists():
            capture_path.unlink()

        payload = {
            "version": 1,
            "session_id": "plan_review_limit_seed",
            "session_pid": 99999,
            "saved_at": "20260408_000000_000",
            "shutdown_state": "abrupt",
            "shutdown_snapshot": False,
            "shutdown_reason": "destroy",
            "phase": "planning",
            "team_mode": "full",
            "current_task": "Check plan review revision-limit handling.",
            "session_title": "plan review limit",
            "target_project_path": str(ROOT),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 1,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": False,
            "review_round": 3,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 0,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n"
                "- Inspect the current boundary.\n"
                "### Worker 2\n"
                "- Implement the first safe change.\n"
                "### Worker 3\n"
                "- Verify integration risk."
            ),
            "erasmus_history": (
                "## Plan\n"
                "### Worker 1\n"
                "- Inspect the current boundary.\n"
                "### Worker 2\n"
                "- Implement the first safe change.\n"
                "### Worker 3\n"
                "- Verify integration risk."
            ),
            "fenrus_history": "Fenrus review: the plan still misses a blocking detail.\nDECISION: REVISE",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "plan review limit fixture",
            "synthesis_result": "",
            "validation_result": "",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python src/team_app/fake_agent.py",
                "args": "",
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "planning",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "waiting", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "waiting", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "waiting", "children": []},
                    ],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "reviewing",
                    "children": [],
                },
            ],
            "chat_lines": [],
            "worker_finished": {},
            "last_completed_response": {},
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(state_file),
                "WIZARD_FAKE_AGENT_PLAN_REVISE_ONCE": "1",
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(capture_path),
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            def audit_log_for_snapshot(current: dict) -> Path:
                run_dir = Path(current.get("run_artifact_dir") or run_artifact_dir_for(prefix))
                return run_dir / "state_audit_issues.md"

            def find_audit_log(current: dict) -> Path | None:
                candidates: list[Path] = [
                    audit_log_for_snapshot(current),
                    run_artifact_dir_for(prefix) / "state_audit_issues.md",
                ]
                shared_root = shared_run_artifact_root()
                session_glob = f"session_{prefix.lstrip('_')}*"
                for run_dir in shared_root.glob(session_glob):
                    candidates.append(run_dir / "state_audit_issues.md")
                for candidate in candidates:
                    if candidate.exists():
                        return candidate
                return None

            snap = client.wait_for(
                lambda current: current["phase"] == "planning"
                and current["agent_status_by_agent"].get("erasmus") in {"planning", "working", "paused"}
                and (
                    "keeping the run in planning"
                    in " ".join(line.get("text", "") for line in current.get("_debug_chat", []))
                ),
                PIPELINE_TIMEOUT,
                "plan review limit never reconstructed the missing Erasmus revision turn",
            )
            self.assertIn(snap["agent_status_by_agent"]["erasmus"], {"planning", "working", "paused"})
            audit_log = find_audit_log(snap)

            chat = client.get_chat()
            chat_text = " ".join(line.get("text", "") for line in chat)
            self.assertIn("keeping the run in planning", chat_text)
            self.assertIn("queuing another Erasmus revision", chat_text)
            self.assertNotIn("Workers are launching in live terminal sessions", chat_text)

            self.assertIsNotNone(audit_log, f"state audit log not found for {prefix}")
            assert audit_log is not None
            audit_text = audit_log.read_text(encoding="utf-8")
            self.assertIn("Recovered Plan Revision Beyond Review Limit", audit_text)
            self.assertIn("Recovered Missing Plan Revision Turn", audit_text)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if state_file.exists():
                state_file.unlink()

class TestCodexLaunchProfileRefresh(TimeoutTestCase):
    def test_reused_codex_session_updates_launch_profile_metadata_after_override(self):
        prefix = make_automation_prefix("profile_refresh")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_DELAY_MS": "250"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_codex_backend(client, team_mode="simple")
            client.ui_set_text("prompt", "Launch profile refresh regression for reused Codex sessions.")
            client.ui_click("go")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)
            client.wait_for(
                lambda snap: any(
                    status in {"reviewing", "working", "supervising"}
                    for status in snap["agent_status_by_agent"].values()
                ),
                PIPELINE_TIMEOUT,
                "initial codex run never reached a live leader session",
            )

            response = client.select_agent("fenrus", switch_to_terminal=True)
            self.assertEqual(response["status"], "ok")
            self.assertEqual(response["selected_agent"], "fenrus")
            client.ui_set_text("command", "python src/team_app/fake_codex_exec.py --profile-refresh-marker")
            self.assertEqual(client.ui_invoke("agent_override_current")["status"], "ok")
            snap = client.wait_for(
                lambda current: current["session_launch_profile_by_agent"]["fenrus"]["command"]
                == "python src/team_app/fake_codex_exec.py --profile-refresh-marker",
                SHORT_TIMEOUT,
                "agent override did not update the reused codex session metadata",
            )
            self.assertEqual(snap["session_launch_profile_by_agent"]["fenrus"]["preset"], "codex")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

class TestDeterministicPipeline(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("pipeline")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "pipeline_result.txt")
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "UI E2E pass"),
        )
        cls.client.ui_click("go")
        # 14 agents without Erana (disabled by default), 15 with Erana
        cls.client.wait_for(lambda snap: snap["agents"] >= 5, PIPELINE_TIMEOUT, "full team did not start")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_01_pipeline_reaches_summary(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["tab"], 2)
        self.assertEqual(snap["phase"], "complete")
        self.assertGreaterEqual(snap["agents"], 14)
        self.assertEqual(snap["default_provider"], "custom-legacy")
        self.assertGreaterEqual(snap["terminal_tab_count"], 5)
        self.assertEqual(snap["agent_status_by_agent"]["erasmus"], "complete")
        self.assertEqual(snap["agent_status_by_agent"]["fenrus"], "complete")
        if "Erana" in snap["agent_status_by_agent"]:
            self.assertIn(snap["agent_status_by_agent"]["Erana"], {"waiting", "commenting"})
            self.assertEqual(snap["active_provider_by_agent"]["Erana"], "gemini")
            self.assertEqual(snap["session_launch_profile_by_agent"]["Erana"]["preset"], "custom-legacy")
            self.assertEqual(snap["session_launch_profile_by_agent"]["Erana"]["interactive_backend"], "pty")
            self.assertIn("fake_gemini_headless.py", snap["session_launch_profile_by_agent"]["Erana"]["command"])
        self.assertEqual(snap["tree_children_by_agent"]["erasmus"], ["worker-1", "worker-2", "worker-3"])
        self.assertEqual(len(snap["tree_children_by_agent"]["worker-1"]), 3)
        self.assertIn("PASS", self.summary)

    def test_02_worker_terminal_tabs_are_selectable(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        response = self.client.select_agent("worker-1", switch_to_terminal=True)
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["selected_terminal_id"], "worker-1")
        snap = self.client.wait_for(lambda current: current["tab"] == 1, SHORT_TIMEOUT, "terminal tab did not stay visible")
        transcript = self.client.wait_for_terminal("worker-1", "worker-1 synthesis complete")
        self.assertIn("worker-1 synthesis complete", transcript)
        response = self.client.select_agent("worker-1-subworker-1", switch_to_terminal=True)
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["selected_terminal_id"], "worker-1-subworker-1")
        subworker_transcript = self.client.wait_for_terminal("worker-1-subworker-1", "worker-1-subworker-1 complete")
        self.assertIn("worker-1-subworker-1 complete", subworker_transcript)

    def test_02b_worker_tree_selection_stays_stable_and_keeps_agent_transcripts_separate(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")

        for agent_id, expected_text in (
            ("worker-1", "worker-1 synthesis complete"),
            ("worker-2", "worker-2 synthesis complete"),
            ("worker-1-subworker-1", "worker-1-subworker-1 complete"),
            ("worker-1", "worker-1 synthesis complete"),
        ):
            response = self.client.ui_invoke(f'tree_select_agent:{{"agent_id":"{agent_id}"}}')
            self.assertEqual(response["status"], "ok")
            snap = self.client.wait_for(
                lambda current, target=agent_id: current["selected_terminal_id"] == target,
                SHORT_TIMEOUT,
                f"tree selection never settled on {agent_id}",
            )
            self.assertEqual(snap["selected_terminal_id"], agent_id)
            transcript = self.client.wait_for_terminal(agent_id, expected_text)
            self.assertIn(expected_text, transcript)
            if agent_id == "worker-1":
                self.assertNotIn("worker-2 synthesis complete", transcript)
            if agent_id == "worker-2":
                self.assertNotIn("worker-1 synthesis complete", transcript)

    def test_03_terminal_composer_routes_messages(self):
        response = self.client.select_agent("worker-2", switch_to_terminal=True)
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["selected_terminal_id"], "worker-2")
        terminal_meta = self.client.control_text("terminal_meta")
        send_label = self.client.control_text("terminal_send")
        self.assertIn("Queued turn control", terminal_meta)
        self.assertEqual(send_label, "Queue Turn")
        self.assertEqual(self.client.ui_set_text("terminal_input", "Please report current status")["status"], "ok")
        self.assertEqual(self.client.ui_click("terminal_send")["status"], "ok")
        transcript = self.client.wait_for_terminal("worker-2", "Completed the requested step")
        self.assertIn("Completed the requested step", transcript)

    def test_04_chat_enter_submits_without_focus(self):
        self.assertEqual(self.client.ui_select_tab("tab", 0)["status"], "ok")
        self.assertEqual(self.client.ui_set_text("chat_input", "Ping from Enter key")["status"], "ok")
        self.assertEqual(self.client.ui_send_key("chat_input", "enter")["status"], "ok")
        deadline = time.time() + SHORT_TIMEOUT
        while time.time() < deadline:
            chat = self.client.get_chat()
            if any(line.get("sender") == "User" and "Ping from Enter key" in line.get("text", "") for line in chat):
                break
            time.sleep(POLL_INTERVAL)
        else:
            self.fail("chat send via Enter did not add a user line")

    def test_05_requested_artifact_was_created(self):
        self.assertTrue(self.artifact_file.exists(), f"expected artifact at {self.artifact_file}")
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "UI E2E pass")
        self.assertFalse((ROOT / self.artifact_file.name).exists())

class TestSimpleModePipeline(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("simple_pipeline")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "simple_mode_result.txt")
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_USE_MANAGED_TERMINAL_CMDLET": "1",
                "WIZARD_TEAM_APP_DISABLE_GUI_WRAPPER": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client, team_mode="simple")
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "simple mode pass"),
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client, timeout=PIPELINE_TIMEOUT)
        cls.pipeline_snapshot = cls.client.wait_for(
            lambda current: current.get("team_mode") == "simple" and current.get("agents") == 2,
            PIPELINE_TIMEOUT,
            "simple mode pipeline never exposed the two leader agents",
        )
        cls.summary = "\n".join(
            line.get("text", "")
            for line in cls.client.wait_for_chat_text("VERDICT: PASS", PIPELINE_TIMEOUT)
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_simple_mode_uses_two_leaders(self):
        snap = self.pipeline_snapshot
        self.assertEqual(snap["team_mode"], "simple")
        self.assertEqual(snap["agents"], 2)
        providers = snap.get("active_provider_by_agent") or snap.get("session_launch_profile_by_agent") or {}
        if providers:
            self.assertEqual(set(providers.keys()), {"erasmus", "fenrus"})
        execution_agent = snap.get("simple_execution_agent")
        supervisor_agent = snap.get("simple_supervisor_agent")
        if execution_agent or supervisor_agent:
            self.assertIn(execution_agent, {"erasmus", "fenrus"})
            self.assertIn(supervisor_agent, {"erasmus", "fenrus"})
            self.assertNotEqual(execution_agent, supervisor_agent)
        self.assertEqual(snap["tree_children_by_agent"]["erasmus"], [])
        self.assertEqual(snap["tree_children_by_agent"]["fenrus"], [])
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "simple mode pass")
        self.assertIn("VERDICT: PASS", self.summary)

class TestSubworkerResultApproval(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("subworker_approval")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_agent_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "subworker_approval.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(cls.capture_path),
                "WIZARD_FAKE_AGENT_REVISE_SUBWORKER_RESULT_ONCE": "worker-1-subworker-2",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "subworker approval pass"),
        )
        cls.client.ui_click("go")
        cls.client.wait_for_chat_text(
            "requested revisions before accepting Subworker 1.2.",
            PIPELINE_TIMEOUT,
        )
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_subworker_result_is_reworked_before_acceptance(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "subworker approval pass")
        self.assertEqual(snap["agent_approval_state_by_agent"]["worker-1-subworker-2"], "approved")
        self.assertEqual(snap["agent_status_by_agent"]["worker-1-subworker-2"], "done")

        entries = read_jsonl(self.capture_path)
        executions = [
            entry for entry in entries
            if "you are worker-1-subworker-2 inside wizard team app." in entry.get("prompt", "").lower()
            and "execute your subtask directly" in entry.get("prompt", "").lower()
        ]
        self.assertGreaterEqual(len(executions), 2, entries)
        revise_reviews = [
            entry for entry in entries
            if "review the completed result from worker-1-subworker-2" in entry.get("prompt", "").lower()
            and "DECISION: REVISE" in entry.get("response", "")
        ]
        self.assertEqual(len(revise_reviews), 1, entries)

class TestWorkerResultApproval(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("worker_approval")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_agent_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "worker_approval.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(cls.capture_path),
                "WIZARD_FAKE_AGENT_REVISE_WORKER_RESULT_ONCE": "worker-2",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "worker approval pass"),
        )
        cls.client.ui_click("go")
        cls.client.wait_for_chat_text(
            "requested revisions before accepting Worker 2.",
            PIPELINE_TIMEOUT,
        )
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_worker_result_is_reworked_before_acceptance(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "worker approval pass")
        self.assertEqual(snap["agent_approval_state_by_agent"]["worker-2"], "approved")
        self.assertEqual(snap["agent_status_by_agent"]["worker-2"], "done")

        entries = read_jsonl(self.capture_path)
        worker_result_prompts = [
            entry for entry in entries
            if "you are worker-2" in entry.get("prompt", "").lower()
            and (
                "synthesize your subworker results into one concise report for erasmus" in entry.get("prompt", "").lower()
                or "current result for your worker assignment was not approved" in entry.get("prompt", "").lower()
            )
        ]
        self.assertGreaterEqual(len(worker_result_prompts), 2, entries)
        revise_reviews = [
            entry for entry in entries
            if "reviewing worker-2's completed execution result" in entry.get("prompt", "").lower()
            and "DECISION: REVISE" in entry.get("response", "")
        ]
        self.assertEqual(len(revise_reviews), 1, entries)

class TestSimpleModeValidationRework(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("simple_validation_rework")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_agent_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "simple_validation_rework.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(cls.capture_path),
                "WIZARD_FAKE_AGENT_SIMPLE_VALIDATION_FAIL_ONCE": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client, team_mode="simple")
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "simple validation rework pass"),
        )
        cls.client.ui_click("go")
        cls.client.wait_for_chat_text(
            "requested execution revisions before completion.",
            PIPELINE_TIMEOUT,
        )
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_simple_mode_fail_reopens_execution(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "simple validation rework pass")

        entries = read_jsonl(self.capture_path)
        executions = [
            entry for entry in entries
            if "wizard team app simple mode" in entry.get("prompt", "").lower()
            and "execute the task directly using the agreed plan" in entry.get("prompt", "").lower()
        ]
        self.assertGreaterEqual(len(executions), 2, entries)
        fails = [
            entry for entry in entries
            if "validate the executor's result" in entry.get("prompt", "").lower()
            and "VERDICT: FAIL" in entry.get("response", "")
        ]
        self.assertEqual(len(fails), 1, entries)

class TestFullValidationRework(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("full_validation_rework")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_agent_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "full_validation_rework.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(cls.capture_path),
                "WIZARD_FAKE_AGENT_FINAL_VALIDATION_FAIL_ONCE": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "full validation rework pass"),
        )
        cls.client.ui_click("go")
        cls.client.wait_for_chat_text(
            "requested synthesis revisions before completion.",
            PIPELINE_TIMEOUT,
        )
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_full_validation_fail_reopens_synthesis(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "full validation rework pass")

        entries = read_jsonl(self.capture_path)
        synthesis_runs = [
            entry for entry in entries
            if "synthesize the worker results" in entry.get("prompt", "").lower()
            or "revise the final synthesis because validation did not approve it" in entry.get("prompt", "").lower()
        ]
        self.assertGreaterEqual(len(synthesis_runs), 2, entries)
        fails = [
            entry for entry in entries
            if "validate the final result" in entry.get("prompt", "").lower()
            and "VERDICT: FAIL" in entry.get("response", "")
        ]
        self.assertEqual(len(fails), 1, entries)
