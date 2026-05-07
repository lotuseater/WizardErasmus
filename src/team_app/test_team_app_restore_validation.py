from test_team_app_support import *

class TestValidationAutoFollowUpOnRestore(TimeoutTestCase):
    def test_restore_of_completed_session_restarts_validation_follow_up(self):
        prefix = make_automation_prefix("validation_followup_restore")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "validation_followup_restore_initial.txt"
        follow_up_artifact = project_dir / "validation_followup_restore_next.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, initial_artifact, follow_up_artifact):
            if path.exists():
                path.unlink()

        follow_up_task = create_file_prompt(
            follow_up_artifact,
            "validation follow-up restore next pass",
            "This follow-up should start automatically after restore.",
        )
        initial_task = create_file_prompt(
            initial_artifact,
            "validation follow-up restore initial pass",
        )
        payload = {
            "version": 1,
            "session_id": "validation_followup_restore_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "complete",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "validation follow-up restore",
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
            "project_summary": "validation follow-up restore fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
            "validation_result": (
                "Validation complete. The current delivery is acceptable, but a concrete follow-up should continue automatically.\n"
                f"FOLLOW_UP: {follow_up_task}\n"
                "VERDICT: PASS WITH NOTES"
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
                "worker-1": "Worker 1 complete. Created validation_followup_restore_initial.txt with requested content.",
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
            client.wait_for_chat_text(
                "Validation approved the current delivery and started an automatic follow-up task.",
                PIPELINE_TIMEOUT,
            )
            snap = client.wait_for(
                lambda current: str(follow_up_artifact) in current["task"]
                and current["phase"] in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "restored session never restarted the validation follow-up task",
            )
            self.assertIn(str(follow_up_artifact), snap["task"])
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            self.assertTrue(follow_up_artifact.exists(), follow_up_artifact)
            self.assertEqual(
                follow_up_artifact.read_text(encoding="utf-8"),
                "validation follow-up restore next pass",
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()

class TestRestoreAuditRepairsNonActionableWorkerSubplanReview(TimeoutTestCase):
    def test_restore_requeues_non_actionable_subplan_review(self):
        source_prefix = make_automation_prefix("subplan_non_actionable_src")
        restore_prefix = make_automation_prefix("subplan_non_actionable_dst")
        proc_source = launch_app(
            automation_prefix=source_prefix,
            extra_env={"WIZARD_FAKE_MALFORMED_SUBPLAN_REVIEWER": "fenrus"},
        )
        client_source = AutomationClient(source_prefix)
        restore_state_path = Path()
        try:
            configure_fake_backend(client_source)
            client_source.ui_set_text("prompt", "Restore non-actionable sub-plan review regression for Team App")
            client_source.ui_click("go")
            snap = client_source.wait_for(
                lambda current: current["phase"] == "execution"
                and current["agent_status_by_agent"].get("worker-3") == "planning"
                and current["tree_children_by_agent"].get("worker-3") == [],
                PIPELINE_TIMEOUT,
                "source run never reached worker-3 planning state",
            )
            restore_state_path = Path(snap["restore_state_path"])
            client_source.ui_invoke("flush_snapshot")
            self.assertTrue(restore_state_path.exists(), restore_state_path)
        finally:
            kill_app(proc_source)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-3"] = False
        payload["completion_review_states"] = {}
        payload["worker_subplan_states"]["worker-3"]["erasmus_review"] = (
            "Erasmus review: the sub-plan is concrete enough to execute.\nDECISION: APPROVE"
        )
        payload["worker_subplan_states"]["worker-3"]["erasmus_review_complete"] = True
        payload["worker_subplan_states"]["worker-3"]["erasmus_wants_revision"] = False
        payload["worker_subplan_states"]["worker-3"]["fenrus_review"] = (
            "Fenrus review unavailable right now. Please retry this review later."
        )
        payload["worker_subplan_states"]["worker-3"]["fenrus_review_complete"] = True
        payload["worker_subplan_states"]["worker-3"]["fenrus_wants_revision"] = False
        payload["worker_subplan_states"]["worker-3"]["subworkers_launched"] = False
        payload["worker_subplan_states"]["worker-3"]["synthesis_started"] = False
        for agent in payload.get("tree_agents", []):
            for child in agent.get("children", []):
                if child.get("id") == "worker-3":
                    child["status"] = "planning"
                    child["children"] = []
        write_restore_payload(restore_state_path, payload)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_MALFORMED_SUBPLAN_REVIEWER": "fenrus"},
            args=["--restore-run", str(restore_state_path)],
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            chat = client_restore.wait_for_chat_text(
                "Fenrus review for Worker 3 was not actionable.",
                PIPELINE_TIMEOUT,
            )
            snap = client_restore.snapshot()
            self.assertEqual(snap["agent_status_by_agent"].get("worker-3"), "planning")
            self.assertEqual(snap["tree_children_by_agent"].get("worker-3"), [])
            self.assertTrue(
                any("Worker 3 was not actionable" in line.get("text", "") for line in chat),
                chat[-10:],
            )
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()

class TestRestoreResponsiveness(TimeoutTestCase):
    def _wait_for_restored_session(self, client: AutomationClient, expected_title: str) -> list[dict]:
        snapshots: list[dict] = []
        deadline = time.time() + PIPELINE_TIMEOUT
        while time.time() < deadline:
            snap = client.send("snapshot", timeout=5.0)
            snapshots.append(snap)
            if snap.get("session_title") == expected_title:
                return snapshots
            time.sleep(POLL_INTERVAL)
        self.fail(f"restored session {expected_title!r} never loaded: {snapshots[-3:] if snapshots else snapshots}")

    def test_restore_session_action_returns_quickly_and_keeps_snapshots_alive(self):
        prefix = make_automation_prefix("restore_resp_direct")
        restore_state_path = create_restore_responsiveness_fixture(prefix)
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_UI_TRACE": "1"},
        )
        client = AutomationClient(prefix)
        try:
            run_log_path = Path(client.snapshot()["run_log_path"])
            started = time.time()
            response = client.restore_session(str(restore_state_path))
            elapsed = time.time() - started
            self.assertEqual(response["status"], "ok", response)
            self.assertLess(elapsed, 3.0, elapsed)

            snapshots = self._wait_for_restored_session(client, "restore responsiveness fixture")
            self.assertGreaterEqual(len(snapshots), 2)
            self.assertTrue(all(snap["status"] == "ok" for snap in snapshots))

            rows = read_jsonl(run_log_path)
            details = [row.get("detail", "") for row in rows if row.get("event") == "ui_timing"]
            self.assertTrue(any("section=restore_load" in detail for detail in details), details[-20:])
            self.assertTrue(any("section=restore_apply" in detail for detail in details), details[-20:])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
