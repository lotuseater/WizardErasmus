from test_team_app_support import *


class TestRestoreLauncherSwitchRecovery(TimeoutTestCase):
    def _retry_ui_response(self, action, *, timeout_message: str, attempts: int = 3):
        last_error: Exception | None = None
        for _ in range(attempts):
            try:
                return action()
            except TimeoutError as exc:
                last_error = exc
                time.sleep(1.0)
        raise TimeoutError(timeout_message) from last_error

    def _wait_for_console_controls_ready(self, client: AutomationClient) -> None:
        deadline = time.time() + PIPELINE_TIMEOUT
        last: dict | None = None
        while time.time() < deadline:
            try:
                last = client.lightweight_snapshot(timeout=SHORT_TIMEOUT)
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            health = last.get("health") or {}
            has_fresh_ok_inspect = (
                health.get("console_last_inspect_status") == "ok"
                and bool(health.get("console_last_inspect_result_tick"))
            )
            if health.get("console_runtime_connected", True) and (
                not health.get("console_inspect_inflight", False)
                or has_fresh_ok_inspect
            ):
                return
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"restored console controls stayed busy: last={last}")

    def _prepare_restore_fixture(
        self,
        prefix: str,
        *,
        pending_prompt: str | None = (
            "Handling a live follow-up from the user inside Team App.\n\n"
            "User follow-up:\nplease continue with the restored task."
        ),
        include_failed_run: bool = True,
        include_legacy_prompt_processes: bool = False,
        phase: str = "execution",
        workers_launched: bool = True,
    ) -> tuple[Path, Path]:
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        capture_path = artifact_file_for(prefix, "restore_launcher_switch_capture.jsonl")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        capture_path.parent.mkdir(parents=True, exist_ok=True)
        if restore_state_path.exists():
            restore_state_path.unlink()
        if capture_path.exists():
            capture_path.unlink()

        payload = {
            "version": 1,
            "session_id": "restore_launcher_switch_seed",
            "session_pid": 99999,
            "saved_at": "20260408_000000_000",
            "shutdown_state": "abrupt",
            "shutdown_snapshot": False,
            "shutdown_reason": "destroy",
            "phase": phase,
            "team_mode": "full",
            "current_task": "Investigate launcher switching after restore.",
            "session_title": "restore launcher switch",
            "target_project_path": str(ROOT),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 1,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "erasmus",
            "selected_terminal_agent_id": "erasmus",
            "terminal_show_low_signal": False,
            "workers_launched": workers_launched,
            "review_round": 0,
            "oversight_round": 0,
            "workers_done": 0,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": "Existing restored plan",
            "erasmus_history": "Existing restored plan",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "restore launcher switch fixture",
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
                "preset": "claude-code",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "",
                "args": "",
                "model": "claude-opus-4-6",
                "cwd": "",
                "dangerous_mode": True,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {
                "worker-1-subworker-1": {
                    "preset": "claude-code",
                    "use_default": False,
                    "follow_default_launcher": False,
                    "command": "",
                    "args": "",
                    "model": "claude-sonnet-4-5",
                    "cwd": "",
                    "dangerous_mode": True,
                    "interactive_backend": "legacy",
                }
            },
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "paused",
                    "children": [
                        {
                            "id": "worker-1",
                            "label": "Worker 1",
                            "role": "worker",
                            "status": "supervising",
                            "children": [
                                {
                                    "id": "worker-1-subworker-1",
                                    "label": "Worker 1.1",
                                    "role": "subworker",
                                    "status": "working",
                                    "children": [],
                                }
                            ],
                        }
                    ],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "waiting",
                    "children": [],
                },
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1-subworker-1": False},
            "last_completed_response": {},
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {
                "erasmus": {
                    "prompt": pending_prompt or "",
                    "tag": "manual-followup-erasmus-restored",
                    "detail": "You've hit your limit \u00b7 switch launchers to continue.",
                    "wait_for_network": False,
                    "automatic_retry": False,
                    "resume_attempts": 0,
                    "queued_tick": 1,
                    "next_retry_tick": 0,
                }
            },
            "processes": [
                {
                    "id": "erasmus-restored-claude",
                    "role": "leader",
                    "label": "Erasmus",
                    "launch_profile": {
                        "preset": "claude-code",
                        "use_default": True,
                        "follow_default_launcher": False,
                        "command": "",
                        "args": "",
                        "model": "",
                        "cwd": "",
                        "dangerous_mode": True,
                        "interactive_backend": "legacy",
                    },
                    "backend": "legacy",
                    "status": "error",
                    "exit_code": 1,
                    "working_directory": str(ROOT),
                    "session_thread_id": "",
                    "raw_output_buffer": "",
                    "output_buffer": "You've hit your limit \u00b7 switch launchers to continue.",
                    "queued_tasks": [],
                    "codex_exec_transport": False,
                    "stream_json_transport": False,
                    "stream_json_session_id": "",
                }
            ],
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
        if pending_prompt is None:
            payload["pending_agent_resumes"] = {}
        if include_failed_run:
            payload["processes"][0]["failed_run"] = {
                "prompt": "stale prompt",
                "tag": "manual-followup-erasmus-restored",
                "detail": "You've hit your limit \u00b7 switch launchers to continue.",
                "exit_code": 1,
                "likely_transient": False,
            }
        if include_legacy_prompt_processes:
            payload["legacy_prompt_processes"] = {
                "erasmus-restored-claude": {
                    "agent_id": "erasmus",
                    "tag": "manual-followup-erasmus-restored",
                    "prompt": (
                        "Handling a live follow-up from the user inside Team App.\n\n"
                        "User follow-up:\nplease continue with the restored task."
                    ),
                }
            }
            payload["processes"][0]["status"] = "running"
            payload["processes"][0]["exit_code"] = 259
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return restore_state_path, capture_path

    def _approve_restore_trust(self, client: AutomationClient) -> None:
        snap = client.lightweight_snapshot(timeout=PIPELINE_TIMEOUT)
        if snap.get("trust_status") == "prompt_required" and snap.get("pending_trust_project"):
            approved = approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)
            self.assertTrue(approved, snap)
            snap = client.lightweight_snapshot(timeout=PIPELINE_TIMEOUT)
        self.assertNotEqual(snap.get("trust_status"), "denied", snap)

    def _read_capture_lines(self, capture_path: Path) -> list[dict]:
        self.assertTrue(capture_path.exists(), capture_path)
        return [
            json.loads(line)
            for line in capture_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_restored_paused_claude_work_relaunches_on_codex_after_launcher_switch(self):
        prefix = make_automation_prefix("restore_launcher_switch")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path),
                "WIZARD_CODEX_CLI": "python src/team_app/fake_codex_exec.py",
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["worker-1-subworker-1"]["preset"],
                "claude-code",
            )

            self._approve_restore_trust(client)

            self._wait_for_console_controls_ready(client)
            self.assertEqual(
                self._retry_ui_response(
                    lambda: client.ui_set_text(
                        "command",
                        "python src/team_app/fake_codex_exec.py",
                        timeout=PIPELINE_TIMEOUT,
                    ),
                    timeout_message="restored launcher command field stayed busy",
                )["status"],
                "ok",
            )
            self.assertEqual(
                self._retry_ui_response(
                    lambda: client.ui_select_combo("launcher", 1, timeout=PIPELINE_TIMEOUT),
                    timeout_message="restored launcher combo stayed busy",
                )["status"],
                "ok",
            )

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "paused restored work did not relaunch on codex after launcher switch",
            )
            self.assertEqual(snap["active_provider_by_agent"]["erasmus"], "codex")
            self.assertEqual(
                snap["session_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["worker-1-subworker-1"]["preset"],
                "claude-code",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["worker-1-subworker-1"]["model"],
                "claude-sonnet-4-5",
            )
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_launcher_switch_fixture_exports_visible_status_parity(self):
        prefix = make_automation_prefix("restore_launcher_switch_statuses")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertEqual(snap["selected_agent"], "erasmus")
            self.assertEqual(snap["selected_terminal_id"], "erasmus")
            self.assertIn(snap["tab"], {0, 1})
            self.assertIn(snap["agent_status_by_agent"]["erasmus"], {"paused", "working"})
            if snap["agent_status_by_agent"]["erasmus"] == "paused":
                self.assertEqual(snap["agent_status_by_agent"]["erasmus"], "paused")
                self.assertEqual(
                    snap["agent_status_reason_by_agent"]["erasmus"],
                    "paused turn is queued for resume",
                )
            else:
                self.assertEqual(snap["agent_status_by_agent"]["erasmus"], "working")
                self.assertEqual(
                    snap["agent_status_reason_by_agent"]["erasmus"],
                    "executing current turn; waiting on agent response",
                )
            self.assertEqual(snap["agent_status_by_agent"]["fenrus"], "supervising")
            self.assertEqual(snap["agent_status_reason_by_agent"]["fenrus"], "overseeing active worker lanes")
            self.assertEqual(snap["agent_status_by_agent"]["worker-1"], "supervising")
            self.assertEqual(snap["agent_status_reason_by_agent"]["worker-1"], "overseeing active subworkers")
            self.assertEqual(snap["agent_status_by_agent"]["worker-1-subworker-1"], "working")
            self.assertEqual(
                snap["agent_status_reason_by_agent"]["worker-1-subworker-1"],
                "ready to resume saved execution",
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_paused_claude_work_auto_switches_to_codex_without_manual_launcher_change(self):
        prefix = make_automation_prefix("restore_launcher_switch_auto")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)
        payload = load_restore_payload(restore_state_path)
        payload["codex_mcp_ready"] = True
        payload["mcp_status"] = "ready"
        payload["mcp_detail"] = "seeded for auto-switch automation coverage"
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path),
                "WIZARD_CODEX_CLI": "python src/team_app/fake_codex_exec.py",
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )

            self._approve_restore_trust(client)

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "restored paused work did not auto-switch to codex",
            )
            chat_text = " ".join(line.get("text", "") for line in client.get_chat())
            self.assertIn("automatically switched to Codex", chat_text)
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_provider_capacity_pause_auto_retries_when_agent_already_prefers_codex(self):
        prefix = make_automation_prefix("restore_launcher_switch_existing_codex")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)
        payload = load_restore_payload(restore_state_path)
        payload["codex_mcp_ready"] = True
        payload["mcp_status"] = "ready"
        payload["mcp_detail"] = "seeded for existing-codex restore coverage"
        payload["agent_overrides"]["erasmus"] = {
            "preset": "codex",
            "use_default": False,
            "follow_default_launcher": False,
            "command": "",
            "args": "",
            "model": "gpt-5.5",
            "cwd": "",
            "dangerous_mode": True,
            "interactive_backend": "pty",
        }
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path),
                "WIZARD_CODEX_CLI": "python src/team_app/fake_codex_exec.py",
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the existing-codex launcher fixture",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )

            self._approve_restore_trust(client)

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "restored paused work did not auto-retry when Erasmus already preferred codex",
            )
            chat_text = " ".join(line.get("text", "") for line in client.get_chat())
            self.assertIn("automatically switched to Codex", chat_text)
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_paused_claude_work_relaunches_after_command_fix_on_codex(self):
        prefix = make_automation_prefix("restore_launcher_switch_command_fix")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertIn(snap["pending_resumes"], {0, 1})

            self._approve_restore_trust(client)

            self.assertEqual(
                client.ui_set_text("command", "python definitely_missing_fake_codex.py")["status"],
                "ok",
            )
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 1
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex",
                SHORT_TIMEOUT,
                "restored work should still be paused after switching to a broken codex command",
            )
            self.assertFalse(capture_path.exists(), capture_path)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "paused restored work did not relaunch after fixing the codex command",
            )
            self.assertEqual(snap["default_provider"], "codex")
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_launcher_switch_keeps_old_empty_restore_resume_paused(self):
        prefix = make_automation_prefix("restore_launcher_switch_empty_prompt")
        restore_state_path, capture_path = self._prepare_restore_fixture(
            prefix,
            pending_prompt="",
            phase="planning",
            workers_launched=False,
        )

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertIn(snap["pending_resumes"], {0, 1})
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )

            self._approve_restore_trust(client)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 1
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex",
                SHORT_TIMEOUT,
                "empty pending resume should stay paused after switching launchers",
            )
            self.assertFalse(capture_path.exists(), capture_path)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_legacy_prompt_metadata_rebuilds_pending_resume_on_launcher_switch(self):
        prefix = make_automation_prefix("restore_launcher_switch_legacy_prompt")
        restore_state_path, capture_path = self._prepare_restore_fixture(
            prefix,
            pending_prompt=None,
            include_failed_run=False,
            include_legacy_prompt_processes=True,
            phase="planning",
            workers_launched=False,
        )

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored legacy prompt metadata did not rebuild a pending resume",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "claude-code",
            )

            self._approve_restore_trust(client)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "restored legacy prompt metadata did not relaunch on codex after launcher switch",
            )
            self.assertEqual(snap["default_provider"], "codex")
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()
