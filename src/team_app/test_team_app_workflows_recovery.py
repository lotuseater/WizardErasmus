from test_team_app_support import *

class TestCodexResume(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("codex_resume")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_codex_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "resume_pass.txt")
        cls.resume_marker = "=== resume regression marker ==="
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_FAIL_ONCE": "1",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(cls.capture_path),
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.prompt = (
            create_file_prompt(cls.artifact_file, "resume pass") + "\n"
            f"{cls.resume_marker}\n"
            'Keep the literal path "android/app/src/main/java" intact.'
        )
        cls.client.ui_set_text(
            "prompt",
            cls.prompt,
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client)
        cls.client.wait_for(
            lambda snap: snap["pending_resumes"] >= 1,
            PIPELINE_TIMEOUT,
            "codex failure did not produce a resumable task",
        )
        cls.client.ui_set_text("chat_input", "go on")
        cls.client.ui_click("chat_send")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_go_on_resumes_failed_codex_run(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertEqual(snap["pending_resumes"], 0)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "resume pass")
        self.assertIn("VERDICT: PASS", self.summary)

    def test_resume_invocation_uses_stdin_prompt_transport(self):
        entries = read_jsonl(self.capture_path)
        resume_entries = [
            entry for entry in entries
            if entry.get("args", [])[:2] == ["exec", "resume"]
        ]
        self.assertTrue(resume_entries, entries)
        matching = [
            entry for entry in resume_entries
            if self.resume_marker in entry.get("prompt", "")
        ]
        self.assertTrue(matching, resume_entries)
        self.assertTrue(all(entry.get("prompt_arg") == "-" for entry in matching), matching)
        self.assertTrue(all(entry.get("prompt") != "-" for entry in matching), matching)
        self.assertTrue(
            any("android/app/src/main/java" in entry.get("prompt", "") for entry in matching),
            matching,
        )

class TestCodexStartupTrustRecovery(TimeoutTestCase):
    def test_startup_trust_block_keeps_the_original_prompt_for_resume(self):
        prefix = make_automation_prefix("codex_startup_trust")
        temp_home = fixture_home_dir("_team_app_startup_trust_home")
        project_dir = fixture_project_dir("_team_app_startup_trust_project")
        artifact_path = project_dir / "startup_trust_result.txt"
        ensure_clean_dir(temp_home)
        ensure_clean_dir(project_dir)
        (project_dir / "README.md").write_text("# Startup Trust Fixture\n", encoding="utf-8")

        proc = launch_app(automation_prefix=prefix, home_override=temp_home)
        client = AutomationClient(prefix)
        try:
            client.set_headless_prompts(True)
            configure_fake_codex_backend(client, team_mode="simple")
            prompt = (
                f"Please inspect {project_dir} and create a file called '{artifact_path.name}' "
                "containing the text 'startup trust pass'"
            )
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            blocked = client.wait_for(
                lambda snap: snap["trust_status"] == "prompt_required" and snap["pending_resumes"] == 1,
                PIPELINE_TIMEOUT,
                "startup trust block did not preserve the original prompt as a paused resume",
            )
            self.assertEqual(blocked["agent_protocol_state_by_agent"]["erasmus"], "paused")
            self.assertEqual(blocked["pending_resume_agents"][0]["agent_id"], "erasmus")
            client.wait_for_chat_text("The original prompt was kept.", PIPELINE_TIMEOUT)

            trust = client.answer_trust_prompt(True)
            self.assertEqual(trust["trust_status"], "trusted")
            self.assertEqual(client.ui_set_text("chat_input", "go on")["status"], "ok")
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")

            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            self.assertTrue(artifact_path.exists(), artifact_path)
            self.assertEqual(artifact_path.read_text(encoding="utf-8"), "startup trust pass")
            self.assertEqual(client.snapshot()["pending_resumes"], 0)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(temp_home, ignore_errors=True)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_startup_launcher_failure_auto_resumes_after_command_fix(self):
        prefix = make_automation_prefix("codex_startup_command_fix")
        temp_home = fixture_home_dir("_team_app_startup_command_fix_home")
        project_dir = fixture_project_dir("_team_app_startup_command_fix_project")
        artifact_path = project_dir / "startup_command_fix.txt"
        capture_path = artifact_file_for(prefix, "startup_command_fix_capture.jsonl")
        ensure_clean_dir(temp_home)
        ensure_clean_dir(project_dir)
        (project_dir / "README.md").write_text("# Startup Command Fix Fixture\n", encoding="utf-8")
        if capture_path.exists():
            capture_path.unlink()

        proc = launch_app(
            automation_prefix=prefix,
            home_override=temp_home,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
        )
        client = AutomationClient(prefix)
        try:
            client.set_headless_prompts(True)
            configure_fake_codex_backend(client, team_mode="simple")
            self.assertEqual(
                client.ui_set_text("command", "python definitely_missing_fake_codex.py")["status"],
                "ok",
            )
            prompt = (
                f"Please inspect {project_dir} and create a file called '{artifact_path.name}' "
                "containing the text 'startup command fix pass'"
            )
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            trust = client.answer_trust_prompt(True)
            self.assertEqual(trust["trust_status"], "trusted")

            blocked = client.wait_for(
                lambda snap: snap["trust_status"] == "trusted" and snap["pending_resumes"] == 1,
                PIPELINE_TIMEOUT,
                "startup launcher failure did not preserve a paused pending resume",
            )
            self.assertEqual(blocked["agent_protocol_state_by_agent"]["erasmus"], "paused")
            client.wait_for_chat_text(
                "retry automatically when the startup issue clears",
                PIPELINE_TIMEOUT,
            )
            self.assertFalse(capture_path.exists(), capture_path)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )

            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            self.assertTrue(artifact_path.exists(), artifact_path)
            self.assertEqual(
                artifact_path.read_text(encoding="utf-8"),
                "startup command fix pass",
            )
            self.assertEqual(client.snapshot()["pending_resumes"], 0)
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(temp_home, ignore_errors=True)
            shutil.rmtree(project_dir, ignore_errors=True)
            if capture_path.exists():
                capture_path.unlink()

class TestHealthRecovery(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("health_recovery")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "watchdog_pass.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_DELAY_ONCE_MS": "12000",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "500",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "1000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "1000",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "watchdog pass"),
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client)
        cls.client.wait_for(
            lambda snap: snap["agents"] >= 5 and snap["phase"] == "planning",
            PIPELINE_TIMEOUT,
            "health recovery run never entered planning",
        )
        time.sleep(1.5)
        cls.client.ui_invoke("health_check")
        cls.client.wait_for_chat_text("Health watchdog restarted stalled work", PIPELINE_TIMEOUT)
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_health_watchdog_recovers_stalled_codex_turn(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertEqual(snap["pending_resumes"], 0)
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "watchdog pass")

class TestServerWaitAwareness(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("server_wait")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "server_wait_pass.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_DELAY_ONCE_MS": "4000",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "500",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "800",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "10000",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "server wait pass"),
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client)
        cls.client.wait_for(
            lambda snap: snap["agents"] >= 5 and snap["phase"] == "planning",
            PIPELINE_TIMEOUT,
            "server-wait run never entered planning",
        )
        time.sleep(1.5)
        cls.client.ui_invoke("health_check")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_watchdog_does_not_restart_a_turn_that_is_only_waiting_on_server(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["pending_resumes"], 0)
        chat = self.client.get_chat()
        self.assertFalse(any("Health watchdog restarted stalled work" in line.get("text", "") for line in chat))
        summary = self.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
        self.assertIn("VERDICT: PASS", summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "server wait pass")

class TestLeaderServerWaitRecovery(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("leader_server_wait")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_ONCE_MS": "4000",
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "300",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "10000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "10000",
                "WIZARD_TEAM_APP_LEADER_SERVER_WAIT_RECOVERY_MS": "500",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text("prompt", "Leader server wait recovery regression for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution"
            and snap["agent_status_by_agent"]["erasmus"] == "supervising"
            and snap["agent_status_by_agent"]["fenrus"] == "supervising",
            PIPELINE_TIMEOUT,
            "leader server-wait run never entered supervising execution",
        )
        cls.client.ui_invoke("force_oversight")
        cls.client.wait_for(
            lambda snap: (
                snap["agent_protocol_state_by_agent"]["erasmus"] == "waiting_server_reply"
                or snap["agent_protocol_state_by_agent"]["fenrus"] == "waiting_server_reply"
            ),
            PIPELINE_TIMEOUT,
            "forced oversight never produced a waiting leader turn",
        )
        time.sleep(0.8)
        cls.client.ui_invoke("health_check")
        cls.client.wait_for_chat_text("Health watchdog restarted stalled work for ", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_watchdog_recovers_blocking_leader_server_wait_sooner(self):
        snap = self.client.wait_for(
            lambda current: current["pending_resumes"] == 0
            and current["agent_server_wait_ms_by_agent"]["erasmus"] < 4000
            and current["agent_server_wait_ms_by_agent"]["fenrus"] < 4000,
            PIPELINE_TIMEOUT,
            "leader server-wait watchdog did not reset the blocking leader turn",
        )
        chat = self.client.get_chat()
        restart_lines = [
            line for line in chat
            if "Health watchdog restarted stalled work for " in line.get("text", "")
        ]
        self.assertEqual(len(restart_lines), 1, chat[-12:])
        self.assertEqual(snap["pending_resumes"], 0)
        self.assertEqual(snap["phase"], "execution")

class TestPeriodicStateAuditRecovery(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("periodic_state_audit")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_ONCE_MS": "4000",
                "WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_COUNT": "1",
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "300",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "10000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "10000",
                "WIZARD_TEAM_APP_LEADER_SERVER_WAIT_RECOVERY_MS": "500",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
                "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS": "0",
                "WIZARD_TEAM_APP_STATE_AUDIT_SERVER_WAIT_MS": "500",
                "WIZARD_TEAM_APP_STATE_AUDIT_COOLDOWN_MS": "100",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text("prompt", "Periodic state audit recovery regression for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution"
            and snap["agent_status_by_agent"]["erasmus"] == "supervising"
            and snap["agent_status_by_agent"]["fenrus"] == "supervising",
            PIPELINE_TIMEOUT,
            "periodic state-audit run never entered supervising execution",
        )
        cls.client.ui_invoke("force_oversight")
        cls.client.wait_for(
            lambda snap: (
                snap["agent_protocol_state_by_agent"]["erasmus"] == "waiting_server_reply"
                or snap["agent_protocol_state_by_agent"]["fenrus"] == "waiting_server_reply"
            ),
            PIPELINE_TIMEOUT,
            "delayed leader oversight never started",
        )
        time.sleep(0.8)
        cls.client.ui_invoke("health_check")
        cls.client.wait_for_chat_text("State audit restarted blocked work for ", PIPELINE_TIMEOUT)
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_periodic_state_audit_recovers_after_watchdog_budget_is_spent(self):
        chat = self.client.get_chat()
        watchdog_lines = [
            line for line in chat
            if "Health watchdog restarted stalled work for " in line.get("text", "")
        ]
        audit_lines = [
            line for line in chat
            if "State audit restarted blocked work for " in line.get("text", "")
        ]
        self.assertEqual(len(watchdog_lines), 0, chat[-20:])
        self.assertEqual(len(audit_lines), 1, chat[-20:])
        self.assertIn("VERDICT: PASS", self.summary)

        snap = self.client.snapshot()
        audit_log = Path(snap["run_artifact_dir"]) / "state_audit_issues.md"
        self.assertTrue(audit_log.exists(), audit_log)
        audit_text = audit_log.read_text(encoding="utf-8")
        self.assertIn("Recovered Blocked Critical Turn", audit_text)

class TestHealthRecoveryLoopGuard(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("loop_guard")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_DELAY_MS": "4000",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "300",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "300",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "500",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
                "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text("prompt", "Loop-guard regression for stalled Codex recovery")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["agents"] >= 5 and snap["phase"] == "planning",
            PIPELINE_TIMEOUT,
            "loop-guard run never entered planning",
        )
        time.sleep(0.9)
        cls.client.ui_invoke("health_check")
        cls.client.wait_for_chat_text("Health watchdog restarted stalled work", PIPELINE_TIMEOUT)
        time.sleep(0.9)
        cls.client.ui_invoke("health_check")
        time.sleep(5.5)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_watchdog_does_not_loop_restart_without_fresh_progress(self):
        chat = self.client.get_chat()
        restart_lines = [
            line for line in chat
            if "Health watchdog restarted stalled work" in line.get("text", "")
        ]
        self.assertEqual(len(restart_lines), 1, chat[-10:])
        snap = self.client.snapshot()
        self.assertLessEqual(snap["pending_resumes"], 1)
        self.assertIn(
            snap["agent_protocol_state_by_agent"]["erasmus"],
            {"paused", "waiting_server_reply", "response_in_progress", "launching_request", "idle"},
        )

class TestLeaderOversight(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("oversight")
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={"WIZARD_FAKE_AGENT_DELAY_MS": "800"},
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text("prompt", "Oversight regression exercise for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution" and snap["agents"] >= 6,
            PIPELINE_TIMEOUT,
            "team never reached execution for force_oversight coverage",
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_leaders_can_force_oversight_and_note_each_other(self):
        self.assertEqual(self.client.ui_invoke("force_oversight")["status"], "ok")
        self.client.wait_for_chat_text("sent a supervision note to Fenrus", PIPELINE_TIMEOUT)
        self.client.wait_for_chat_text("Acknowledged the peer supervision note", PIPELINE_TIMEOUT)
        self.assertEqual(self.client.ui_invoke("force_oversight")["status"], "ok")
        try:
            self.client.wait_for_chat_text("sent a supervision note to Erasmus", timeout=5.0)
        except TimeoutError:
            pass
        snap = self.client.snapshot()
        self.assertIn(snap["phase"], {"execution", "synthesis", "validation", "complete"})

class TestTeamChatFollowUps(TimeoutTestCase):
    def _prepare_project(self, name: str) -> Path:
        project_dir = ensure_clean_dir(fixture_project_dir(name))
        (project_dir / "README.md").write_text("# Follow-up Fixture\n", encoding="utf-8")
        return project_dir

    def _prepare_completed_restore_fixture(self, prefix: str) -> tuple[Path, Path, Path]:
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "completed_followup_initial.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, initial_artifact):
            if path.exists():
                path.unlink()

        initial_task = create_file_prompt(
            initial_artifact,
            "completed follow-up initial pass",
        )
        initial_artifact.write_text("completed follow-up initial pass", encoding="utf-8")
        payload = {
            "version": 1,
            "session_id": "completed_followup_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "complete",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "completed follow-up fixture",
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
            "project_summary": "completed follow-up restore fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
            "validation_result": (
                "I\u2019m validating the claimed result against the original task and the worker summaries. "
                "The current delivery is acceptable to close, but the remaining gap still needs concrete follow-up work. "
                "VERDICT: PASS WITH NOTES\n"
                "FOLLOW_UP: NONE"
            ),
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
                    "status": "complete",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "complete", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created completed_followup_initial.txt with requested content.",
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
        return restore_state_path, state_file, project_root

    def test_team_chat_can_defer_a_follow_up_and_persist_it_in_team_plan(self):
        prefix = make_automation_prefix("chat_followup_defer")
        project_dir = self._prepare_project("_team_app_followup_defer_project")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_DELAY_MS": "800"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", f"Please inspect {project_dir} and continue the current implementation there.")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["phase"] == "execution" and snap["agents"] >= 5,
                PIPELINE_TIMEOUT,
                "follow-up defer fixture never entered execution",
            )
            self.assertEqual(
                client.ui_set_text("chat_input", "Please handle this later after the current plan completes.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text("I noted the follow-up and will carry it after the current plan completes.", PIPELINE_TIMEOUT)
            client.wait_for_chat_text("queued a deferred follow-up", PIPELINE_TIMEOUT)
            client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

            team_plan = (project_dir / "TEAM_PLAN.md").read_text(encoding="utf-8")
            self.assertIn("Deferred Follow-ups", team_plan)
            self.assertIn("Revisit the requested follow-up after the current implementation finishes.", team_plan)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_team_chat_can_adjust_the_active_implementation(self):
        prefix = make_automation_prefix("chat_followup_adjust")
        project_dir = self._prepare_project("_team_app_followup_adjust_project")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_DELAY_MS": "500"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", f"Please inspect {project_dir} and continue the current implementation there.")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["phase"] == "execution"
                and snap["agents"] >= 5
                and snap["agent_status_by_agent"].get("worker-2") in {"planning", "working", "supervising"},
                PIPELINE_TIMEOUT,
                "follow-up adjust fixture never entered execution",
            )
            self.assertEqual(
                client.ui_set_text("chat_input", "Please change the implementation right now and redirect worker-2.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text("adjusting the active implementation now", PIPELINE_TIMEOUT)
            client.wait_for_chat_text("Erasmus adjusted the active implementation in response to the user follow-up.", PIPELINE_TIMEOUT)
            chat = client.get_chat()
            deadline = time.time() + PIPELINE_TIMEOUT
            while time.time() < deadline:
                chat = client.get_chat()
                if any(
                    line.get("sender") == "System"
                    and (
                        "Erasmus redirected Worker 2." in line.get("text", "")
                        or "Erasmus redirected Worker 2's sub-plan." in line.get("text", "")
                        or "Erasmus sent Worker 2 back for sub-plan revision." in line.get("text", "")
                    )
                    for line in chat
                ):
                    break
                time.sleep(POLL_INTERVAL)
            else:
                self.fail(f"chat never showed a Worker 2 redirect or revision: {chat[-8:] if chat else chat}")
            client.wait_for_chat_text("Erasmus sent a supervision note to Fenrus.", PIPELINE_TIMEOUT)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_team_chat_preempts_a_low_priority_leader_turn_for_follow_up(self):
        prefix = make_automation_prefix("chat_followup_preempt")
        state_file = scratch_file_for(prefix, "fake_codex_state.json")
        if state_file.exists():
            state_file.unlink()
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(state_file),
                "WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_ONCE_MS": "4000",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_codex_backend(client)
            client.ui_set_text("prompt", "Follow-up preemption regression for Team App")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["phase"] == "execution"
                and snap["agent_status_by_agent"].get("erasmus") == "supervising",
                PIPELINE_TIMEOUT,
                "follow-up preemption fixture never entered supervising execution",
            )
            self.assertEqual(client.ui_invoke("force_oversight")["status"], "ok")
            client.wait_for(
                lambda snap: snap["agent_protocol_state_by_agent"].get("erasmus") == "waiting_server_reply",
                PIPELINE_TIMEOUT,
                "forced oversight never produced a waiting Erasmus turn",
            )
            self.assertEqual(
                client.ui_set_text("chat_input", "Chrome with Instagram is already opened.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text(
                "paused a low-priority supervision turn so your follow-up can run immediately",
                SHORT_TIMEOUT,
            )
            client.wait_for_chat_text(
                "I reviewed the follow-up and the current implementation can continue unchanged.",
                SHORT_TIMEOUT,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if state_file.exists():
                state_file.unlink()

    def test_completed_session_chat_follow_up_starts_new_task(self):
        prefix = make_automation_prefix("chat_followup_complete")
        restore_state_path, state_file, project_root = self._prepare_completed_restore_fixture(prefix)
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["phase"] == "complete" and current["session_title"] == "completed follow-up fixture",
                PIPELINE_TIMEOUT,
                "completed follow-up fixture never restored",
            )
            validation = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            message = f"\"{validation.split('## fenrus Validation', 1)[-1].strip()}\" -- follow up, please do"
            self.assertEqual(client.ui_set_text("chat_input", message)["status"], "ok")
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text(
                "I noted the completed delivery and will start a concrete follow-up now.",
                PIPELINE_TIMEOUT,
            )
            client.wait_for_chat_text(
                "Erasmus started a new follow-up task from the completed session.",
                PIPELINE_TIMEOUT,
            )
            followup = client.wait_for(
                lambda current: "Continue the same project and finish the remaining follow-up work." in current["task"]
                and current["phase"] in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "completed-session chat follow-up never started a new task",
            )
            self.assertNotEqual(followup["task"], snap["task"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()

    def test_completed_session_go_on_reports_no_paused_resume(self):
        prefix = make_automation_prefix("chat_followup_complete_resume")
        restore_state_path, state_file, project_root = self._prepare_completed_restore_fixture(prefix)
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["phase"] == "complete" and current["session_title"] == "completed follow-up fixture",
                PIPELINE_TIMEOUT,
                "completed follow-up fixture never restored",
            )
            self.assertEqual(client.ui_set_text("chat_input", "go on")["status"], "ok")
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text(
                "This restored session is already complete; describe the next follow-up task instead of typing 'go on'.",
                PIPELINE_TIMEOUT,
            )
            after = client.snapshot()
            self.assertEqual(after["phase"], "complete")
            self.assertEqual(after["task"], snap["task"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()

class TestWorkerSubplanRevision(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("subplan_revision")
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_REVISE_WORKER3_SUBPLAN": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text("prompt", "Sub-plan revision regression for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution"
            and snap["agent_status_by_agent"].get("worker-3") == "planning"
            and snap["tree_children_by_agent"].get("worker-3") == [],
            PIPELINE_TIMEOUT,
            "worker-3 never reached pre-subworker planning state",
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_supervisor_revision_keeps_worker_in_planning_until_subworkers_launch(self):
        deadline = time.time() + PIPELINE_TIMEOUT
        while time.time() < deadline:
            response = self.client.ui_invoke("force_oversight")
            if response.get("status") == "ok":
                try:
                    self.client.wait_for_chat_text("Worker 3's sub-plan", timeout=2.0)
                    break
                except TimeoutError:
                    pass
            time.sleep(POLL_INTERVAL)
        else:
            self.fail("leader oversight never redirected worker-3 back through sub-plan revision")

        snap = self.client.wait_for(
            lambda current: current["agent_status_by_agent"].get("worker-3") == "planning"
            and current["tree_children_by_agent"].get("worker-3") == [],
            PIPELINE_TIMEOUT,
            "worker-3 left planning or launched subworkers during a sub-plan revision",
        )
        self.assertEqual(snap["agent_status_by_agent"]["worker-3"], "planning")
        self.assertEqual(snap["tree_children_by_agent"]["worker-3"], [])

class TestNonActionableWorkerSubplanReview(TimeoutTestCase):
    def test_non_actionable_review_keeps_worker_in_planning(self):
        prefix = make_automation_prefix("subplan_non_actionable")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_MALFORMED_SUBPLAN_REVIEWER": "fenrus"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", "Non-actionable sub-plan review regression for Team App")
            client.ui_click("go")
            client.wait_for_chat_text("Fenrus review for Worker 3 was not actionable.", PIPELINE_TIMEOUT)
            snap = client.snapshot()
            self.assertEqual(snap["agent_status_by_agent"].get("worker-3"), "planning")
            self.assertEqual(snap["tree_children_by_agent"].get("worker-3"), [])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

class TestTrustPromptAutomation(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_home = fixture_home_dir("_team_app_test_home")
        ensure_clean_dir(cls.temp_home)
        cls.automation_prefix = make_automation_prefix("trust")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix, home_override=cls.temp_home)
        cls.client = AutomationClient(cls.automation_prefix)
        cls.client.set_headless_prompts(True)
        cls.project_dir = ensure_clean_dir(fixture_project_dir("_team_app_trust_project"))

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        shutil.rmtree(cls.temp_home, ignore_errors=True)
        shutil.rmtree(cls.project_dir, ignore_errors=True)

    def test_01_trust_request_blocks_without_answer(self):
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "blocked")
        self.assertEqual(resp["trust_status"], "prompt_required")
        self.assertTrue(resp["pending_trust_project"])

    def test_02_trust_request_can_be_denied(self):
        self.client.answer_trust_prompt(False)
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "blocked")
        self.assertEqual(resp["trust_status"], "denied")

    def test_03_trust_request_can_be_approved_headlessly(self):
        self.client.answer_trust_prompt(True)
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["trust_status"], "trusted")
        config_path = self.temp_home / ".codex" / "config.toml"
        self.assertTrue(config_path.exists())
        self.assertIn("trust_level = \"trusted\"", config_path.read_text(encoding="utf-8"))
