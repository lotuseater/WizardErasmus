from test_team_app_support import *

class TestValidationAutoFollowUp(TimeoutTestCase):
    def test_restored_validation_pass_with_follow_up_restarts_planning(self):
        prefix = make_automation_prefix("validation_auto_followup_restore")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "validation_auto_followup_initial.txt"
        follow_up_artifact = project_dir / "validation_auto_followup_next.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, follow_up_artifact):
            if path.exists():
                path.unlink()

        follow_up_task = create_file_prompt(
            follow_up_artifact,
            "validation auto follow-up pass",
            "This is the automatic next task after the validated delivery.",
        )
        initial_task = create_file_prompt(
            initial_artifact,
            "validation auto follow-up initial pass",
        )
        initial_artifact.write_text("validation auto follow-up initial pass", encoding="utf-8")
        payload = {
            "version": 1,
            "session_id": "validation_auto_followup_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "validation",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "validation auto follow-up",
            "target_project_path": str(project_dir),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 2,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": True,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 3,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n- Implement the concrete file output.\n"
                "### Worker 2\n- Verify the artifact and task fit.\n"
                "### Worker 3\n- Check integration and residual risk."
            ),
            "erasmus_history": "",
            "fenrus_history": (
                "Fenrus review: the plan still misses a blocking detail.\n"
                "DECISION: REVISE"
            ),
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "validation auto follow-up fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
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
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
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
                    "status": "done",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "reviewing", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created validation_auto_followup_initial.txt with requested content.",
                "worker-2": "Worker 2 complete. Verified the artifact and task fit.",
                "worker-3": "Worker 3 complete. Checked integration risk and found no blocker.",
            },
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
                "WIZARD_FAKE_AGENT_FINAL_VALIDATION_FOLLOW_UP_ONCE": "1",
                "WIZARD_FAKE_AGENT_FINAL_VALIDATION_FOLLOW_UP_TASK": follow_up_task,
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            client.wait_for_chat_text(
                "Validation approved the current delivery and started an automatic follow-up task.",
                PIPELINE_TIMEOUT,
            )
            snap = client.wait_for(
                lambda current: str(follow_up_artifact) in current["task"]
                and current["phase"] in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "restored validation phase never restarted the automatic follow-up task",
            )
            self.assertIn(str(follow_up_artifact), snap["task"])
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            self.assertTrue(initial_artifact.exists(), initial_artifact)
            self.assertEqual(
                initial_artifact.read_text(encoding="utf-8"),
                "validation auto follow-up initial pass",
            )
            self.assertTrue(follow_up_artifact.exists(), follow_up_artifact)
            self.assertEqual(
                follow_up_artifact.read_text(encoding="utf-8"),
                "validation auto follow-up pass",
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()

class TestValidationFollowUpIndicator(TimeoutTestCase):
    def test_validation_pass_without_follow_up_persists_follow_up_none(self):
        prefix = make_automation_prefix("validation_followup_none")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "validation_followup_none_initial.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, initial_artifact):
            if path.exists():
                path.unlink()

        initial_task = create_file_prompt(
            initial_artifact,
            "validation follow-up none initial pass",
        )
        initial_artifact.write_text("validation follow-up none initial pass", encoding="utf-8")
        payload = {
            "version": 1,
            "session_id": "validation_followup_none_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "validation",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "validation follow-up none",
            "target_project_path": str(project_dir),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 2,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": True,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 3,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n- Implement the concrete file output.\n"
                "### Worker 2\n- Verify the artifact and task fit.\n"
                "### Worker 3\n- Check integration and residual risk."
            ),
            "erasmus_history": "",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "validation follow-up none fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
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
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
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
                    "status": "done",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "reviewing", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created validation_followup_none_initial.txt with requested content.",
                "worker-2": "Worker 2 complete. Verified the artifact and task fit.",
                "worker-3": "Worker 3 complete. Checked integration risk and found no blocker.",
            },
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
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("FOLLOW_UP: NONE", summary)
            snap = client.wait_for(
                lambda current: current["phase"] == "complete",
                PIPELINE_TIMEOUT,
                "validation pass without follow-up never completed",
            )
            self.assertEqual(snap["phase"], "complete")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()

    def test_restore_of_completed_session_without_follow_up_normalizes_summary(self):
        prefix = make_automation_prefix("restore_followup_none")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "restore_followup_none_initial.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, initial_artifact):
            if path.exists():
                path.unlink()

        initial_task = create_file_prompt(
            initial_artifact,
            "restore follow-up none initial pass",
        )
        payload = {
            "version": 1,
            "session_id": "restore_followup_none_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "complete",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "restore follow-up none",
            "target_project_path": str(project_dir),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 2,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": True,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 3,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n- Implement the concrete file output.\n"
                "### Worker 2\n- Verify the artifact and task fit.\n"
                "### Worker 3\n- Check integration and residual risk."
            ),
            "erasmus_history": "",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "restore follow-up none fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
            "validation_result": "Validation complete. The synthesis matches the worker outputs and the task intent. VERDICT: PASS",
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
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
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
                    "status": "done",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "done", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created restore_followup_none_initial.txt with requested content.",
                "worker-2": "Worker 2 complete. Verified the artifact and task fit.",
                "worker-3": "Worker 3 complete. Checked integration risk and found no blocker.",
            },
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
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("FOLLOW_UP: NONE", summary)
            snap = client.snapshot()
            self.assertEqual(snap["phase"], "complete")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()

class TestTeamPlanFile(TimeoutTestCase):
    def _prepare_project(self, name: str) -> Path:
        project_dir = ensure_clean_dir(fixture_project_dir(name))
        (project_dir / "README.md").write_text("# Team Plan Fixture\n\nUsed to verify TEAM_PLAN.md output.\n", encoding="utf-8")
        (project_dir / "main.py").write_text("print('team plan fixture')\n", encoding="utf-8")
        return project_dir

    def test_full_team_writes_planning_transcript_to_target_repo(self):
        prefix = make_automation_prefix("team_plan_full")
        project_dir = self._prepare_project("_team_app_team_plan_full")
        artifact_name = "team_plan_full_artifact.txt"
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            prompt = (
                f"Please inspect {project_dir} and create a file called '{artifact_name}' "
                "containing the text 'team plan full pass'"
            )
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)

            team_plan_path = project_dir / "TEAM_PLAN.md"
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not team_plan_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(team_plan_path.exists(), team_plan_path)

            text = team_plan_path.read_text(encoding="utf-8")
            self.assertIn("# TEAM_PLAN", text)
            self.assertIn("## Current Planning Snapshot", text)
            self.assertIn("## Planning Transcript", text)
            self.assertIn("Erasmus is creating the initial plan.", text)
            self.assertIn("### Erasmus Latest Plan", text)
            self.assertIn("### worker-1 Current Sub-plan", text)
            self.assertIn("Dispatching the approved subtasks to Worker 1, Worker 2, and Worker 3.", text)
            self.assertIn("DECISION: EXECUTE", text)
            self.assertTrue((project_dir / artifact_name).exists())
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_simple_mode_writes_leader_only_team_plan(self):
        prefix = make_automation_prefix("team_plan_simple")
        project_dir = self._prepare_project("_team_app_team_plan_simple")
        artifact_name = "team_plan_simple_artifact.txt"
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            prompt = (
                f"Please inspect {project_dir} and create a file called '{artifact_name}' "
                "containing the text 'team plan simple pass'"
            )
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)

            team_plan_path = project_dir / "TEAM_PLAN.md"
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not team_plan_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(team_plan_path.exists(), team_plan_path)

            text = team_plan_path.read_text(encoding="utf-8")
            self.assertIn("# TEAM_PLAN", text)
            self.assertIn("### Erasmus Latest Plan", text)
            self.assertIn("DECISION: EXECUTE", text)
            self.assertNotIn("### worker-1 Current Sub-plan", text)
            self.assertNotIn("Dispatching the approved subtasks to Worker 1, Worker 2, and Worker 3.", text)
            self.assertTrue((project_dir / artifact_name).exists())
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

class TestLeadersChatBootstrap(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("leaders")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "leaders_chat.txt")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "chat_input",
            create_file_prompt(cls.artifact_file, "UI E2E pass"),
        )
        cls.client.ui_click("chat_send")
        cls.client.wait_for(lambda snap: snap["agents"] >= 6, PIPELINE_TIMEOUT, "leaders chat did not bootstrap the team")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_leaders_chat_creates_full_team(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["agents"], 15)
        self.assertEqual(snap["terminal_tab_count"], 15)
        self.assertIn(snap["selected_terminal_id"], snap["active_provider_by_agent"])
