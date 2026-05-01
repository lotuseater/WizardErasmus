from test_team_app_support import *

class TestProjectScanRecovery(TimeoutTestCase):
    def _prepare_project(self, name: str) -> Path:
        project_dir = ensure_clean_dir(fixture_project_dir(name))
        (project_dir / "README.md").write_text("# Test Project\n\nProject scan recovery fixture.\n", encoding="utf-8")
        (project_dir / "main.py").write_text("print('scan fixture')\n", encoding="utf-8")
        return project_dir

    def test_starting_new_run_does_not_block_on_inflight_project_scan(self):
        prefix = make_automation_prefix("scan_overlap")
        project_dir_a = self._prepare_project("_team_app_scan_overlap_a")
        project_dir_b = self._prepare_project("_team_app_scan_overlap_b")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_SCANNER_DELAY_MS": "4000",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            self.assertEqual(
                client.send(
                    "create_team",
                    timeout=5.0,
                    task=f"Please inspect {project_dir_a} and continue the work there.",
                )["status"],
                "ok",
            )
            client.wait_for(
                lambda current: current["project_scan_status"] == "running",
                SHORT_TIMEOUT,
                "first project scan never entered running state",
            )

            time.sleep(0.3)
            self.assertEqual(
                client.send(
                    "create_team",
                    timeout=2.0,
                    task=f"Please inspect {project_dir_b} and continue the work there.",
                )["status"],
                "ok",
            )

            snap = client.send("snapshot", timeout=2.0)
            self.assertEqual(snap["status"], "ok")
            self.assertEqual(snap["project_scan_status"], "running")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir_a, ignore_errors=True)
            shutil.rmtree(project_dir_b, ignore_errors=True)

    def test_project_scan_timeout_retries_automatically(self):
        prefix = make_automation_prefix("scan_retry")
        project_dir = self._prepare_project("_team_app_scan_retry_project")
        delay_state = artifact_root() / prefix / "scanner_delay_once.txt"
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS": "2500",
                "WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_MS": "5000",
                "WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_STATE": str(delay_state),
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            self.assertEqual(
                client.ui_set_text("prompt", f"Please inspect {project_dir} and continue the work there.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("go")["status"], "ok")
            client.wait_for_chat_text("Project indexing timed out. Retrying automatically.", PIPELINE_TIMEOUT)
            snap = client.wait_for(
                lambda current: current["project_scan_status"] == "ok" and bool(current["project_summary"]),
                PIPELINE_TIMEOUT,
                "project scan never recovered after an automatic retry",
            )
            self.assertEqual(snap["project_scan_status"], "ok")
            self.assertTrue(snap["project_summary"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_trust_approval_restarts_project_scan_automatically(self):
        prefix = make_automation_prefix("scan_trust_retry")
        temp_home = fixture_home_dir("_team_app_scan_retry_home")
        ensure_clean_dir(temp_home)
        project_dir = self._prepare_project("_team_app_scan_trust_project")
        delay_state = artifact_root() / prefix / "scanner_delay_once.txt"
        fake_codex_state = artifact_root() / prefix / "fake_codex_state.json"
        proc = launch_app(
            automation_prefix=prefix,
            home_override=temp_home,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS": "2500",
                "WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_MS": "5000",
                "WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_STATE": str(delay_state),
                "WIZARD_FAKE_CODEX_STATE": str(fake_codex_state),
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_codex_backend(client)
            self.assertEqual(
                client.ui_set_text("prompt", f"Please inspect {project_dir} and continue the work there.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("go")["status"], "ok")
            client.wait_for(
                lambda current: current["trust_status"] == "prompt_required" and bool(current["pending_trust_project"]),
                PIPELINE_TIMEOUT,
                "trust prompt was not raised for the target project",
            )
            resp = client.answer_trust_prompt(True)
            self.assertEqual(resp["status"], "ok")
            self.assertEqual(resp["trust_status"], "trusted")
            snap = client.wait_for(
                lambda current: current["trust_status"] == "trusted"
                and current["project_scan_status"] == "ok"
                and bool(current["project_summary"]),
                PIPELINE_TIMEOUT,
                "project scan did not recover automatically after trust approval",
            )
            self.assertEqual(snap["trust_status"], "trusted")
            self.assertEqual(snap["project_scan_status"], "ok")
            self.assertFalse(snap["pending_trust_project"])
            self.assertTrue(snap["project_summary"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)
            shutil.rmtree(temp_home, ignore_errors=True)

    def test_restored_session_retries_timed_out_project_scan(self):
        source_prefix = make_automation_prefix("scan_restore_src")
        restore_prefix = make_automation_prefix("scan_restore_dst")
        project_dir = self._prepare_project("_team_app_scan_restore_project")

        proc_source = launch_app(
            automation_prefix=source_prefix,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS": "1200",
                "WIZARD_TEAM_APP_SCANNER_DELAY_MS": "4000",
            },
        )
        client_source = AutomationClient(source_prefix)
        restore_state_path = Path()
        source_title = ""
        try:
            configure_fake_backend(client_source, team_mode="simple")
            self.assertEqual(
                client_source.ui_set_text("prompt", f"Please inspect {project_dir} and continue the work there.")["status"],
                "ok",
            )
            self.assertEqual(client_source.ui_click("go")["status"], "ok")
            timed_out = client_source.wait_for(
                lambda current: current["project_scan_status"] == "error"
                and current["project_scan_error"] == "project scan timed out",
                PIPELINE_TIMEOUT,
                "source run never persisted a timed out project scan",
            )
            source_title = timed_out["session_title"]
            restore_state_path = Path(timed_out["restore_state_path"])
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not restore_state_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(restore_state_path.exists(), restore_state_path)
            self.assertEqual(client_source.ui_invoke("close_app")["status"], "ok")
            proc_source.wait(timeout=10)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
            args=["--restore-run", str(restore_state_path)],
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS": "2500",
            },
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            restored = client_restore.wait_for(
                lambda current: current["session_title"] == source_title
                and current["project_scan_status"] == "ok"
                and bool(current["project_summary"]),
                PIPELINE_TIMEOUT,
                "restored session did not retry the timed out project scan",
            )
            self.assertEqual(restored["project_scan_error"], "")
            chat_text = " ".join(line.get("text", "") for line in client_restore.get_chat())
            self.assertIn("Indexed project:", chat_text)
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

class TestSubworkerModelAssignment(TimeoutTestCase):
    """Verify that subworkers get different models based on task complexity."""

    MODEL_ASSIGN_TIMEOUT = PIPELINE_TIMEOUT * 2  # extra time for 9 classifier subprocesses

    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("model_assign")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "model_assign.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "model assignment pass"),
        )
        cls.client.ui_click("go")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", cls.MODEL_ASSIGN_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_subworker_model_assignment_defaults_to_best_model(self):
        """All subworkers should stay on the strongest Claude default now."""
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)

        profiles = snap.get("desired_launch_profile_by_agent", {})
        sw1_model = profiles.get("worker-1-subworker-1", {}).get("model", "")
        sw2_model = profiles.get("worker-1-subworker-2", {}).get("model", "")
        sw3_model = profiles.get("worker-1-subworker-3", {}).get("model", "")

        self.assertEqual(sw1_model, "best", f"Expected strongest default for docs task, got: {sw1_model}")
        self.assertEqual(sw2_model, "best", f"Expected strongest default for implement task, got: {sw2_model}")
        self.assertEqual(sw3_model, "best", f"Expected strongest default for debug task, got: {sw3_model}")

    def test_subworker_metrics_show_only_strong_defaults(self):
        snap = self.client.snapshot()
        metrics = snap.get("token_metrics", {})
        self.assertEqual(metrics.get("subworker_light_model_launches", 0), 0)
        self.assertGreaterEqual(metrics.get("subworker_strong_model_launches", 0), 3)

class TestSubworkerEscalationOnReviewReject(TimeoutTestCase):
    """Verify rejected subworkers already start on the strongest default model."""

    ESCALATION_TIMEOUT = PIPELINE_TIMEOUT * 2  # extra time for classifier subprocesses

    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("escalation")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "escalation.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                # Revise a subworker once; it should still stay on the strongest default.
                "WIZARD_FAKE_AGENT_REVISE_SUBWORKER_RESULT_ONCE": "worker-1-subworker-1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "escalation pass"),
        )
        cls.client.ui_click("go")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", cls.ESCALATION_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_subworker_review_rejection_keeps_strong_default(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)

        profiles = snap.get("desired_launch_profile_by_agent", {})
        sw1_model = profiles.get("worker-1-subworker-1", {}).get("model", "")
        self.assertEqual(sw1_model, "best", f"Expected strongest default to remain in place, got: {sw1_model}")

        metrics = snap.get("token_metrics", {})
        self.assertEqual(metrics.get("subworker_escalations", 0), 0)

class TestSubworkerClassifierStandalone(unittest.TestCase):
    """Unit tests for the Python subworker_classifier.py script."""

    def _run_classifier(self, payload: dict) -> dict:
        script = ROOT / "src" / "team_app" / "subworker_classifier.py"
        proc = subprocess.run(
            [sys.executable, str(script)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_simple_task_still_gets_best_model(self):
        result = self._run_classifier({
            "action": "classify_task",
            "section": "Review and format the documentation for worker-1.",
        })
        self.assertEqual(result["complexity"], "simple")
        self.assertEqual(result["recommended_model"], "best")

    def test_complex_task_gets_best_model(self):
        result = self._run_classifier({
            "action": "classify_task",
            "section": "Implement the core authentication logic and fix security issues.",
        })
        self.assertEqual(result["complexity"], "complex")
        self.assertEqual(result["recommended_model"], "best")

    def test_moderate_task_gets_default(self):
        result = self._run_classifier({
            "action": "classify_task",
            "section": "Handle the next step of the assignment.",
        })
        self.assertEqual(result["complexity"], "moderate")

    def test_escalation_from_sonnet_on_review_reject(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "review_rejected",
            "stall_count": 1,
            "current_model": "claude-sonnet-4-5",
        })
        self.assertTrue(result["escalate"])
        self.assertEqual(result["new_model"], "best")

    def test_no_escalation_when_already_on_best(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "review_rejected",
            "stall_count": 5,
            "current_model": "best",
        })
        self.assertFalse(result["escalate"])

    def test_no_escalation_when_already_on_opus_alias_family(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "review_rejected",
            "stall_count": 5,
            "current_model": "claude-opus-4-6",
        })
        self.assertFalse(result["escalate"])

    def test_no_escalation_on_first_stall(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "stalled",
            "stall_count": 1,
            "current_model": "claude-sonnet-4-5",
        })
        self.assertFalse(result["escalate"])

    def test_escalation_on_repeated_stall(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "stalled",
            "stall_count": 2,
            "current_model": "claude-sonnet-4-5",
        })
        self.assertTrue(result["escalate"])

class TestMcpBootstrapSourceContracts(unittest.TestCase):
    """Source-level guards for the typed MCP bootstrap seam."""

    def _bootstrap_sources(self) -> dict[str, str]:
        team_app_dir = ROOT / "src" / "team_app"
        paths = {
            "contract": team_app_dir / "mcp_bootstrap_contract.h",
            "helper_header": team_app_dir / "mcp_bootstrap_helper.h",
            "helper_impl": team_app_dir / "mcp_bootstrap_helper.cpp",
            "app_window": team_app_dir / "app_window.cpp",
        }
        missing = [str(path.relative_to(ROOT)) for key, path in paths.items() if key != "app_window" and not path.exists()]
        if missing:
            self.skipTest("Typed MCP bootstrap seam not landed yet: " + ", ".join(missing))
        return {
            key: path.read_text(encoding="utf-8", errors="replace")
            for key, path in paths.items()
        }

    def _ensure_codex_mcp_server_body(self, app_window: str) -> str:
        start = app_window.find("bool AppWindow::ensureCodexMcpServer() {")
        end = app_window.find("bool AppWindow::ensureProjectTrust(", start)
        self.assertNotEqual(start, -1, "ensureCodexMcpServer definition not found")
        self.assertNotEqual(end, -1, "ensureProjectTrust definition not found after ensureCodexMcpServer")
        return app_window[start:end]

    def test_helper_contract_pins_typed_bootstrap_result(self):
        sources = self._bootstrap_sources()
        contract = sources["contract"]
        helper_text = sources["helper_header"] + "\n" + sources["helper_impl"]

        self.assertRegex(contract, r"\bstruct\s+McpBootstrapResult\b")
        for field in ("kind", "failed_step", "detail", "retryable", "exit_code", "stderr_excerpt"):
            self.assertRegex(contract, rf"\b{field}\b", f"missing McpBootstrapResult field: {field}")
        for kind in ("ready", "governor_denied", "hard_blocked", "repair_failed", "launcher_failed"):
            self.assertRegex(contract, rf"\b{kind}\b", f"missing bootstrap kind: {kind}")
        for failed_step in ("none", "get", "remove", "add"):
            self.assertRegex(contract, rf"\b{failed_step}\b", f"missing failed_step value: {failed_step}")
        self.assertNotIn("trust_pending", helper_text)

    def test_app_window_consumes_helper_and_keeps_trust_pending_local(self):
        sources = self._bootstrap_sources()
        app_window = sources["app_window"]
        body = self._ensure_codex_mcp_server_body(app_window)

        self.assertIn("mcp_bootstrap_helper.h", app_window)
        self.assertIn("mcp_status_", body)
        self.assertIn("mcp_detail_", body)
        self.assertNotIn('"mcp", "get"', body)
        self.assertNotIn('"mcp", "remove"', body)
        self.assertNotIn('"mcp", "add"', body)

        if "trust_pending" in app_window:
            self.assertIn('trust_status_ == "prompt_required"', app_window)
            self.assertIn("pending_trust_project_", app_window)
