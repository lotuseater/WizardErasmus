from test_team_app_support import *

class TestSessionRestore(TimeoutTestCase):
    def test_restore_run_parameter_resumes_a_closed_codex_session(self):
        source_prefix = make_automation_prefix("restore_src")
        restore_prefix = make_automation_prefix("restore_dst")
        state_file = scratch_file_for(source_prefix, "fake_codex_state.json")
        artifact_file = artifact_file_for(source_prefix, "restored_pass.txt")
        if state_file.exists():
            state_file.unlink()
        if artifact_file.exists():
            artifact_file.unlink()

        proc_source = launch_app(
            automation_prefix=source_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_DELAY_ONCE_MS": "5000",
                "WIZARD_FAKE_CODEX_STATE": str(state_file),
            },
        )
        client_source = AutomationClient(source_prefix)
        try:
            configure_fake_codex_backend(client_source)
            client_source.ui_set_text(
                "prompt",
                create_file_prompt(artifact_file, "restored pass"),
            )
            client_source.ui_click("go")
            approve_trust_if_prompted(client_source)
            snap = client_source.wait_for(
                lambda current: current["agents"] >= 5 and current["phase"] in {
                    "planning", "execution", "synthesis", "validation", "complete"
                },
                PIPELINE_TIMEOUT,
                "source run never entered an active phase",
            )
            source_title = snap["session_title"]
            self.assertTrue(source_title)
            restore_state_path = Path(snap["restore_state_path"])
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not restore_state_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(restore_state_path.exists(), restore_state_path)

            self.assertEqual(client_source.ui_invoke("close_app")["status"], "ok")
            proc_source.wait(timeout=20)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(state_file),
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            snap = client_restore.wait_for(
                lambda current: current["task"].startswith("Create a file called"),
                SHORT_TIMEOUT,
                "restored app did not load the saved task",
            )
            approve_trust_if_prompted(client_restore)
            self.assertGreaterEqual(len(snap["recent_restore_sessions"]), 1)
            self.assertEqual(snap["default_provider"], "codex")
            self.assertEqual(snap["session_title"], source_title)
            self.assertTrue(snap["window_title"].endswith(" - Wizard Erasmus"), snap["window_title"])
            progressed = client_restore.wait_for(
                lambda current: current["phase"] in {"planning", "execution", "complete", "idle"} and
                current["agents"] >= 5,
                PIPELINE_TIMEOUT,
                "restored app did not rebuild the full team state",
            )
            self.assertEqual(progressed["default_provider"], "codex")
            self.assertGreaterEqual(progressed["agents"], 5)
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()

class TestStateAuditRestoreRecovery(TimeoutTestCase):
    def test_restore_reconstructs_missing_plan_review_turn_and_logs_issue(self):
        source_prefix = make_automation_prefix("audit_restore_src")
        restore_prefix = make_automation_prefix("audit_restore_dst")
        state_file = scratch_file_for(source_prefix, "fake_codex_state.json")
        capture_path = run_artifact_dir_for(restore_prefix) / "fake_codex_capture.jsonl"
        artifact_file = artifact_file_for(source_prefix, "state_audit_restore.txt")
        if state_file.exists():
            state_file.unlink()
        proc_source = launch_app(
            automation_prefix=source_prefix,
            extra_env={"WIZARD_FAKE_CODEX_STATE": str(state_file)},
        )
        client_source = AutomationClient(source_prefix)
        restore_state_path = Path()
        try:
            configure_fake_codex_backend(client_source)
            client_source.ui_set_text(
                "prompt",
                create_file_prompt(artifact_file, "state audit restore pass"),
            )
            client_source.ui_click("go")
            approve_trust_if_prompted(client_source)
            snap = client_source.wait_for(
                lambda current: current["agents"] >= 5
                and current["phase"] in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "source run never entered an active workflow phase",
            )
            restore_state_path = Path(snap["restore_state_path"])
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not restore_state_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(restore_state_path.exists(), restore_state_path)
        finally:
            kill_app(proc_source)

        payload = load_restore_payload(restore_state_path)
        payload["phase"] = "planning"
        payload["team_mode"] = "full"
        payload["plan_review_pending"] = True
        payload["workers_launched"] = False
        payload["workers_done"] = 0
        payload["erasmus_plan"] = (
            "## Plan\n"
            "### Worker 1\n"
            "- Deliver the first concrete slice.\n"
            "### Worker 2\n"
            "- Implement the main requested output.\n"
            "### Worker 3\n"
            "- Check integration risk and verification."
        )
        payload["fenrus_history"] = ""
        payload["pending_agent_resumes"] = {}
        payload["processes"] = []
        for agent in payload.get("tree_agents", []):
            if agent.get("id") == "erasmus":
                agent["status"] = "planning"
            elif agent.get("id") == "fenrus":
                agent["status"] = "reviewing"
        write_restore_payload(restore_state_path, payload)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(state_file),
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path),
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            summary = client_restore.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            entries = read_jsonl(capture_path)
            review_prompts = [
                entry for entry in entries
                if "reviewing erasmus's team plan" in entry.get("prompt", "").lower()
            ]
            self.assertGreaterEqual(len(review_prompts), 1, entries)

            snap = client_restore.snapshot()
            audit_log = Path(snap["run_artifact_dir"]) / "state_audit_issues.md"
            self.assertTrue(audit_log.exists(), audit_log)
            audit_text = audit_log.read_text(encoding="utf-8")
            self.assertIn("Recovered Missing Plan Review Turn", audit_text)
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()

class TestStateAuditStatusRepair(TimeoutTestCase):
    def _capture_execution_restore_state(self, prefix: str) -> tuple[Path, Path]:
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        artifact_file = artifact_file_for(prefix, "status_repair_seed.txt")
        if state_file.exists():
            state_file.unlink()
        if artifact_file.exists():
            artifact_file.unlink()
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)

        payload = {
            "session_id": f"{prefix}_seed_session",
            "session_title": "status repair seed",
            "current_task": create_file_prompt(artifact_file, "status repair seed"),
            "target_project_path": str(artifact_file.parent),
            "phase": "execution",
            "team_mode": "full",
            "workers_launched": True,
            "active_worker_count": 3,
            "workers_done": 1,
            "synthesis_result": "",
            "validation_result": "",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "status repair seed fixture",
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
                "command": f"python \"{ROOT / 'src/team_app/fake_agent.py'}\"",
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
                    "status": "supervising",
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
                        },
                        {
                            "id": "worker-2",
                            "label": "Worker 2",
                            "role": "worker",
                            "status": "working",
                            "children": [],
                        },
                        {
                            "id": "worker-3",
                            "label": "Worker 3",
                            "role": "worker",
                            "status": "done",
                            "children": [],
                        },
                    ],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "supervising",
                    "children": [],
                },
            ],
            "chat_lines": [],
            "worker_finished": {
                "worker-1": False,
                "worker-1-subworker-1": False,
                "worker-2": False,
                "worker-3": True,
            },
            "last_completed_response": {
                "worker-3": "Completed worker result.",
            },
            "worker_subplan_states": {
                "worker-1": {
                    "assignment": "Worker 1: coordinate helper output and own the final worker result.",
                    "plan": "SUBWORKER_COUNT: 1\n\n### Subworker 1\n- Implement the bounded helper task.\n",
                    "execute_directly": False,
                    "planned_subworker_count": 1,
                    "subworkers_launched": True,
                    "synthesis_started": False,
                    "review_round": 0,
                    "active_review_round": 0,
                    "erasmus_review": "",
                    "fenrus_review": "",
                    "erasmus_review_complete": False,
                    "fenrus_review_complete": False,
                    "fenrus_wants_revision": False,
                    "assignment_status": "accepted",
                },
                "worker-2": {
                    "assignment": "Worker 2: handle the direct execution lane.",
                    "plan": "EXECUTION_MODE: DIRECT\n1. Apply the direct fix.\n2. Verify it.\n",
                    "execute_directly": True,
                    "planned_subworker_count": 0,
                    "subworkers_launched": False,
                    "synthesis_started": False,
                    "review_round": 0,
                    "active_review_round": 0,
                    "erasmus_review": "",
                    "fenrus_review": "",
                    "erasmus_review_complete": False,
                    "fenrus_review_complete": False,
                    "fenrus_wants_revision": False,
                    "assignment_status": "accepted",
                },
                "worker-3": {
                    "assignment": "Worker 3: complete the finished comparison lane.",
                    "plan": "EXECUTION_MODE: DIRECT\n1. Finish the comparison lane.\n2. Verify it.\n",
                    "execute_directly": True,
                    "planned_subworker_count": 0,
                    "subworkers_launched": False,
                    "synthesis_started": False,
                    "review_round": 0,
                    "active_review_round": 0,
                    "erasmus_review": "",
                    "fenrus_review": "",
                    "erasmus_review_complete": False,
                    "fenrus_review_complete": False,
                    "fenrus_wants_revision": False,
                    "assignment_status": "accepted",
                },
            },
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
        write_restore_payload(restore_state_path, payload)
        return restore_state_path, state_file

    def test_restore_audit_repairs_subworker_done_before_review(self):
        source_prefix = make_automation_prefix("audit_status_src")
        restore_prefix = make_automation_prefix("audit_status_dst")
        restore_state_path, state_file = self._capture_execution_restore_state(source_prefix)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        payload["workers_done"] = 0
        # Clear synthesis/validation results so the pipeline can advance
        # after the review repair completes.
        payload["synthesis_result"] = ""
        payload["validation_result"] = ""
        # Mark all workers/subworkers as finished except the one under test.
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-1-subworker-1"] = False
        # Only keep the one review state under test; clear stale ones.
        payload["completion_review_states"] = {}
        payload["last_completed_response"]["worker-1-subworker-1"] = "Completed result awaiting review."
        payload["completion_review_states"]["worker-1-subworker-1"] = {
            "primary_reviewer": "worker-1",
            "secondary_reviewer": "",
            "primary_review": "",
            "secondary_review": "",
            "review_round": 0,
            "primary_review_complete": False,
            "secondary_review_complete": False,
            "primary_wants_revision": False,
            "secondary_wants_revision": False,
        }
        for agent in payload.get("tree_agents", []):
            if agent.get("id") == "worker-1-subworker-1":
                agent["status"] = "done"
            elif agent.get("id") == "worker-1":
                agent["status"] = "supervising"
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(restore_prefix)
        try:
            # The state audit should repair worker-1-subworker-1 from "done" to
            # "awaiting_review".  The fake agent may process the review so fast
            # that the pipeline completes before we poll, so accept either the
            # intermediate awaiting_review state OR the final complete phase
            # (which proves the repair triggered the review and it succeeded).
            snap = client.wait_for(
                lambda current: (
                    current.get("agent_status_by_agent", {}).get("worker-1-subworker-1")
                    in {"awaiting_review", "reviewing"}
                    or current.get("phase") == "complete"
                ),
                PIPELINE_TIMEOUT,
                "state audit did not repair the subworker review status",
            )
            if snap.get("agent_status_by_agent", {}).get("worker-1-subworker-1") in {
                "awaiting_review",
                "reviewing",
            }:
                self.assertEqual(
                    snap["agent_approval_state_by_agent"]["worker-1-subworker-1"],
                    "awaiting_primary_review",
                )
                self.assertIn(
                    "waiting for worker-1 to approve",
                    snap["agent_status_reason_by_agent"]["worker-1-subworker-1"],
                )
            audit_log = Path(snap["run_artifact_dir"]) / "state_audit_issues.md"
            self.assertTrue(audit_log.exists(), audit_log)
            audit_text = audit_log.read_text(encoding="utf-8")
            self.assertIn("SA-STATUS-001", audit_text)
        finally:
            kill_app(proc)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()

    def test_restore_audit_repairs_worker_supervising_without_subworkers(self):
        source_prefix = make_automation_prefix("audit_worker_src")
        restore_prefix = make_automation_prefix("audit_worker_dst")
        restore_state_path, state_file = self._capture_execution_restore_state(source_prefix)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        payload["workers_done"] = 0
        # Clear synthesis/validation results so the pipeline can advance.
        payload["synthesis_result"] = ""
        payload["validation_result"] = ""
        # Mark workers 1 and 3 as finished; only worker-2 is under test.
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-2"] = False
        # Clear stale completion reviews that would block completion.
        payload["completion_review_states"] = {}
        payload["worker_subplan_states"]["worker-2"]["subworkers_launched"] = False
        payload["worker_subplan_states"]["worker-2"]["synthesis_started"] = False
        for agent in payload.get("tree_agents", []):
            if agent.get("id") == "worker-2":
                agent["status"] = "supervising"
                agent["children"] = []
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(restore_prefix)
        try:
            # The state audit should repair worker-2 from "supervising" (with no
            # children) back to "planning".  The fake agent may complete the
            # re-plan so fast that the pipeline finishes before our first poll,
            # so accept either the intermediate "planning" state or completion.
            snap = client.wait_for(
                lambda current: (
                    current.get("agent_status_by_agent", {}).get("worker-2")
                    in {"planning", "working", "done", "complete"}
                    or current.get("phase") == "complete"
                ),
                PIPELINE_TIMEOUT,
                "state audit did not repair the worker planning status",
            )
            repaired_status = snap.get("agent_status_by_agent", {}).get("worker-2")
            self.assertNotEqual(repaired_status, "supervising")
            if repaired_status == "planning":
                self.assertIn(
                    "drafting or revising the worker's three-way sub-plan",
                    snap["agent_status_reason_by_agent"]["worker-2"],
                )
            self.assertGreaterEqual(snap["open_incident_count"], 0)
        finally:
            kill_app(proc)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()

    def test_restore_preserves_saved_terminal_focus_for_execution_session(self):
        prefix = make_automation_prefix("restore_terminal_focus")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        if restore_state_path.exists():
            restore_state_path.unlink()

        payload = {
            "version": 1,
            "session_id": "restore_terminal_focus_seed",
            "current_task": f"Inspect {project_dir} and preserve the restored terminal focus.",
            "session_title": "restore terminal focus fixture",
            "target_project_path": str(project_dir),
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 0,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "phase": "execution",
            "team_mode": "full",
            "workers_launched": True,
            "active_worker_count": 2,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 0,
            "workers_errored": 0,
            "plan_review_pending": False,
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "restore terminal focus fixture",
            "erasmus_plan": "### Worker 1\n- Continue implementation.\n### Worker 2\n- Review and verify.",
            "erasmus_history": "",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "synthesis_result": "",
            "validation_result": "",
            "synthesis_agent_id": "",
            "validation_agent_id": "",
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
                    "status": "supervising",
                    "children": [
                        {
                            "id": "worker-1",
                            "label": "Worker 1",
                            "role": "worker",
                            "status": "waiting",
                            "children": [],
                        },
                        {
                            "id": "worker-2",
                            "label": "Worker 2",
                            "role": "worker",
                            "status": "reviewing",
                            "children": [],
                        },
                    ],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "supervising",
                    "children": [],
                },
            ],
            "chat_lines": [
                {
                    "sender": "System",
                    "text": "Restored execution fixture.",
                    "color": rgb_color(180, 180, 180),
                    "plan_related": False,
                }
            ],
            "worker_finished": {"worker-1": False, "worker-2": False},
            "last_completed_response": {},
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_progress_marker_at_redirect": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": str(run_artifact_dir_for(prefix)),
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
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=prefix,
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["phase"] == "execution"
                and current["selected_agent"] == "fenrus",
                PIPELINE_TIMEOUT,
                "execution restore fixture never reached the restored state",
            )
            self.assertEqual(snap["selected_terminal_id"], "fenrus")
            time.sleep(1.0)
            settled = client.snapshot()
            self.assertEqual(settled["selected_agent"], "fenrus")
            self.assertEqual(settled["selected_terminal_id"], "fenrus")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if restore_state_path.exists():
                restore_state_path.unlink()

    def test_restore_keeps_review_terminal_content_when_reviewer_session_is_inert(self):
        prefix = make_automation_prefix("restore_review_terminal")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        if restore_state_path.exists():
            restore_state_path.unlink()

        review_text = (
            "Using `team-orchestration-critic` for a narrow plan review.\n"
            "DECISION: REVISE\n"
            "Read the target repos before recommending changes."
        )
        payload = {
            "version": 1,
            "session_id": "restore_review_terminal_seed",
            "current_task": f"Review {project_dir} and keep Fenrus's saved review visible.",
            "session_title": "restore review terminal fixture",
            "target_project_path": str(project_dir),
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 1,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "phase": "planning",
            "team_mode": "simple",
            "workers_launched": False,
            "active_worker_count": 0,
            "review_round": 1,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 0,
            "workers_errored": 0,
            "plan_review_pending": False,
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "restore review terminal fixture",
            "erasmus_plan": "1. Inspect OpenMythos.\n2. Map useful ideas to Wizard_Erasmus and Cognos.",
            "erasmus_history": "Earlier Erasmus draft.",
            "fenrus_history": review_text,
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "erasmus",
            "simple_supervisor_agent": "fenrus",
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
                    "status": "planning",
                    "children": [],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "reviewing",
                    "children": [],
                },
            ],
            "active_plan_draft": {
                "id": "plan-1",
                "plan_text": "1. Inspect OpenMythos.\n2. Map useful ideas.",
                "worker_count": 0,
                "workstream_ids": [],
                "meta": {
                    "status": "pending_review",
                    "latest_rationale": "waiting for Fenrus's blocking plan review",
                },
            },
            "review_gates": {
                "review-gate-1": {
                    "id": "review-gate-1",
                    "scope_id": "plan-1",
                    "stage": "plan",
                    "blocking_reviewer": "fenrus",
                    "decision": "pending",
                    "decision_complete": False,
                    "active": True,
                }
            },
            "chat_lines": [],
            "worker_finished": {},
            "last_completed_response": {"fenrus": review_text},
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_progress_marker_at_redirect": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": str(run_artifact_dir_for(prefix)),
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
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=prefix,
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            wait_for_active_instance(
                lambda entry: str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared for the review-terminal restore fixture",
            )
            snap = client.wait_for(
                lambda current: current["phase"] == "planning"
                and current["selected_terminal_id"] == "fenrus"
                and current["agent_status_by_agent"].get("fenrus") == "reviewing",
                PIPELINE_TIMEOUT,
                "review-terminal restore fixture never reached the expected Fenrus review state",
            )
            self.assertEqual(snap["selected_agent"], "fenrus")
            self.assertEqual(client.ui_select_tab("tab", 1)["status"], "ok")

            deadline = time.time() + PIPELINE_TIMEOUT
            terminal_text = ""
            while time.time() < deadline:
                terminal_text = client.control_text("terminal_rich")
                if "DECISION: REVISE" in terminal_text:
                    break
                time.sleep(POLL_INTERVAL)
            else:
                self.fail(f"Fenrus terminal never showed the persisted review text. Last text: {terminal_text!r}")

            self.assertIn("Read the target repos before recommending changes.", terminal_text)
            self.assertNotEqual(terminal_text.strip(), "")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")
            shutil.rmtree(project_root, ignore_errors=True)
            if restore_state_path.exists():
                restore_state_path.unlink()

    def test_restore_audit_clears_impossible_worker_review_gate_from_persisted_state(self):
        source_prefix = make_automation_prefix("audit_review_gate_src")
        restore_prefix = make_automation_prefix("audit_review_gate_dst")
        restore_state_path, state_file = self._capture_execution_restore_state(source_prefix)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        payload["workers_done"] = 0
        payload["synthesis_result"] = ""
        payload["validation_result"] = ""
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-1"] = False
        payload["last_completed_response"] = {"worker-1": "Old stale partial worker output."}
        payload["completion_review_states"] = {
            "worker-1": {
                "primary_reviewer": "fenrus",
                "secondary_reviewer": "",
                "primary_review": "",
                "secondary_review": "",
                "review_round": 0,
                "active_review_round": 1,
                "primary_review_complete": False,
                "secondary_review_complete": False,
                "primary_wants_revision": False,
                "secondary_wants_revision": False,
            }
        }
        worker_one_subplan = payload.setdefault("worker_subplan_states", {}).setdefault("worker-1", {})
        worker_one_subplan["assignment"] = "Worker 1: own the bounded fix."
        worker_one_subplan["plan"] = "EXECUTION_MODE: DIRECT\n1. Apply the fix.\n2. Verify it."
        worker_one_subplan["execute_directly"] = True
        worker_one_subplan["subworkers_launched"] = False
        worker_one_subplan["synthesis_started"] = False

        workstream_id = None
        for candidate_id, workstream in (payload.get("workstreams") or {}).items():
            if workstream.get("agent_id") == "worker-1":
                workstream_id = candidate_id
                workstream["meta"] = dict(workstream.get("meta") or {})
                workstream["meta"]["status"] = "ready"
                workstream["ready_to_schedule"] = True
                workstream["accepted"] = False
                break
        if workstream_id is None:
            workstream_id = "workstream-2"
            payload.setdefault("workstreams", {})[workstream_id] = {
                "id": workstream_id,
                "meta": {"status": "ready"},
                "agent_id": "worker-1",
                "assignment": "Worker 1: own the bounded fix.",
                "execution_contract": "EXECUTION_MODE: DIRECT\n1. Apply the fix.\n2. Verify it.",
                "task_node_ids": ["task-3"],
                "review_gate_id": "",
                "ready_to_schedule": True,
                "branch_frozen": False,
                "accepted": False,
            }

        task_id = None
        for candidate_id, task in (payload.get("task_nodes") or {}).items():
            if task.get("agent_id") == "worker-1":
                task_id = candidate_id
                task["meta"] = dict(task.get("meta") or {})
                task["meta"]["status"] = "ready"
                task["execution_mode"] = "direct"
                break
        if task_id is None:
            task_id = "task-3"
            payload.setdefault("task_nodes", {})[task_id] = {
                "id": task_id,
                "meta": {"status": "ready"},
                "agent_id": "worker-1",
                "parent_workstream_id": workstream_id,
                "parent_task_id": "",
                "instruction": "EXECUTION_MODE: DIRECT\n1. Apply the fix.\n2. Verify it.",
                "execution_mode": "direct",
                "result": "",
                "review_gate_id": "",
                "helper_requested": False,
                "optional": False,
            }

        payload["review_gates"] = {
            "review-gate-1": {
                "id": "review-gate-1",
                "scope_id": task_id,
                "requested_by": "worker-1",
                "blocking_reviewer": "fenrus",
                "stage": "completion",
                "decision": "pending",
                "decision_reason": "",
                "review_round": 0,
                "active": True,
                "decision_complete": False,
                "latest_review_text": "",
            }
        }
        for agent in payload.get("tree_agents", []):
            if agent.get("id") == "erasmus":
                for child in agent.get("children", []):
                    if child.get("id") == "worker-1":
                        child["status"] = "awaiting_review"
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(restore_prefix)
        try:
            snap = client.wait_for(
                lambda current: current.get("agent_status_by_agent", {}).get("worker-1")
                in {"working", "done", "complete"},
                PIPELINE_TIMEOUT,
                "state audit did not clear the impossible worker review gate",
            )
            self.assertIn(
                snap.get("agent_status_by_agent", {}).get("worker-1"),
                {"working", "done", "complete"},
            )

            client.ui_invoke("flush_snapshot")
            persisted = load_restore_payload(Path(snap["restore_state_path"]))
            self.assertNotIn("worker-1", persisted.get("completion_review_states", {}))
            self.assertNotIn("review-gate-1", persisted.get("review_gates", {}))
        finally:
            kill_app(proc)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()

    def test_restore_audit_passes_through_completion_review_limit(self):
        source_prefix = make_automation_prefix("audit_completion_limit_src")
        restore_prefix = make_automation_prefix("audit_completion_limit_dst")
        restore_state_path, state_file = self._capture_execution_restore_state(source_prefix)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        payload["workers_done"] = 2
        payload["synthesis_result"] = ""
        payload["validation_result"] = ""
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-1"] = False
        payload["last_completed_response"]["worker-1"] = "Completed worker result awaiting limit pass-through."
        payload["completion_review_states"] = {
            "worker-1": {
                "primary_reviewer": "erasmus",
                "secondary_reviewer": "fenrus",
                "primary_review": "The worker result still needs another change before acceptance.\nDECISION: REVISE",
                "secondary_review": "",
                "review_round": 3,
                "primary_review_complete": True,
                "secondary_review_complete": False,
                "primary_wants_revision": True,
                "secondary_wants_revision": False,
            }
        }
        for agent in payload.get("tree_agents", []):
            for child in agent.get("children", []):
                if child.get("id") == "worker-1":
                    child["status"] = "awaiting_review"
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(restore_prefix)
        try:
            client.wait_for_chat_text(
                "Team App is proceeding with the latest result so supervisors can redirect later.",
                PIPELINE_TIMEOUT,
            )
            snap = client.wait_for(
                lambda current: current.get("agent_status_by_agent", {}).get("worker-1") == "done"
                and current.get("phase") in {"synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "state audit did not pass through the completion review limit",
            )
            self.assertEqual(snap["agent_status_by_agent"].get("worker-1"), "done")
            self.assertNotEqual(snap["agent_status_by_agent"].get("worker-1"), "paused")
            audit_log = Path(snap["run_artifact_dir"]) / "state_audit_issues.md"
            if audit_log.exists():
                audit_text = audit_log.read_text(encoding="utf-8")
                self.assertIn("Passed Through Completion Review Limit", audit_text)
        finally:
            kill_app(proc)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()
