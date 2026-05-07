from test_team_app_support import *


class TestGuiConsoleWrapper(TimeoutTestCase):
    CONSOLE_EXE = ROOT / "build" / "wizard_team_app_console.exe"

    def setUp(self):
        super().setUp()
        reset_shared_recent_index()

    def test_gui_new_task_keeps_legacy_kickoff_chat_lines_via_console_runtime(self):
        prefix = make_automation_prefix("gui_wrapper_kickoff_chat")
        project_dir = ensure_clean_dir(fixture_project_dir("_gui_wrapper_kickoff_chat"))
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir)},
        )
        client = AutomationClient(prefix)
        try:
            wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            configure_fake_backend(client)
            prompt = f"Please inspect {project_dir} and continue the work there."
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)
            client.wait_for_chat_text(f"Target project: {project_dir}", PIPELINE_TIMEOUT)
            client.wait_for_chat_text("Erasmus is creating the initial plan.", PIPELINE_TIMEOUT)
            chat = client.get_chat()
            system_lines = [line["text"] for line in chat if line.get("sender") == "System"]
            self.assertIn(f"Creating team for: {prompt}", system_lines)
            self.assertIn(f"Target project: {project_dir}", system_lines)
            self.assertIn("Erasmus is creating the initial plan.", system_lines)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_gui_submit_initial_prompt_waits_for_hidden_console_runtime(self):
        prefix = make_automation_prefix("gui_wrapper_buffered_initial_prompt")
        project_dir = ensure_clean_dir(fixture_project_dir("_gui_wrapper_buffered_initial_prompt"))
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_GUI_WRAPPER_CHILD_DELAY_MS": "1500"},
        )
        client = AutomationClient(prefix)
        try:
            prompt = f"Please inspect {project_dir} and continue the work there."
            self.assertFalse(
                any(
                    entry.get("runtime_mode") == "console"
                    and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console")
                    for entry in read_active_instances()
                ),
                "hidden console runtime already connected before the race window opened",
            )

            initial = client.send("submit_initial_prompt", pid=proc.pid, prompt=prompt)
            self.assertEqual(initial.get("status"), "ok")

            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            snap = client.wait_for(
                lambda state: state.get("task") == prompt,
                PIPELINE_TIMEOUT,
                "buffered initial prompt never reached the hidden console runtime",
            )
            self.assertEqual(snap.get("task"), prompt)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_gui_startup_task_launch_does_not_redispatch_after_console_connects(self):
        prefix = make_automation_prefix("gui_wrapper_startup_task_single_dispatch")
        project_dir = ensure_clean_dir(fixture_project_dir("_gui_wrapper_startup_task_single_dispatch"))
        prompt = f"Please inspect {project_dir} and continue the work there."
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_GUI_WRAPPER_CHILD_DELAY_MS": "1500"},
            args=["--startup-task", prompt],
        )
        client = AutomationClient(prefix)
        try:
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            snap = client.wait_for(
                lambda state: state.get("task") == prompt,
                PIPELINE_TIMEOUT,
                "startup task never reached the hidden console runtime",
            )
            self.assertEqual(snap.get("task"), prompt)

            child_events_path = Path(str(child_entry.get("events_path") or ""))
            duplicate_deadline = time.time() + 5.0
            while time.time() < duplicate_deadline:
                create_team_events = [
                    event for event in read_jsonl(child_events_path)
                    if event.get("type") == "automation_command_start"
                    and event.get("cmd") == "create_team"
                ]
                self.assertEqual(
                    create_team_events,
                    [],
                    "startup task should be delivered by --startup-task, not re-dispatched",
                )
                time.sleep(POLL_INTERVAL)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_gui_create_team_timeout_is_deferred_not_retried(self):
        prefix = make_automation_prefix("gui_wrapper_create_team_timeout_deferred")
        project_dir = ensure_clean_dir(fixture_project_dir("_gui_wrapper_create_team_timeout_deferred"))
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_CONSOLE_TASK_DISPATCH_TIMEOUT_MS": "50",
                "WIZARD_TEAM_APP_CONSOLE_TASK_DISPATCH_BACKOFF_MS": "100",
                "WIZARD_TEAM_APP_TEST_CREATE_TEAM_RESPONSE_DELAY_MS": "500",
            },
            keep_artifacts=True,
        )
        client = AutomationClient(prefix)
        child_prefix = wrapper_console_prefix(prefix, proc.pid)
        try:
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client, team_mode="agent")
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            child_pid = int(child_entry["pid"])
            child_events_path = Path(str(child_entry.get("events_path") or ""))

            prompt = f"Please inspect {project_dir} and continue the work there."
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            snap = client.wait_for(
                lambda state: state.get("task") == prompt
                or int(state.get("agents", 0) or 0) > 0,
                PIPELINE_TIMEOUT,
                "timed-out create_team dispatch never synchronized from hidden runtime",
            )
            self.assertTrue(
                snap.get("task") == prompt or int(snap.get("agents", 0) or 0) > 0,
                snap,
            )

            duplicate_deadline = time.time() + 4.0
            create_team_events: list[dict] = []
            latest_child_entry = child_entry
            while time.time() < duplicate_deadline:
                latest_child_entry = wait_for_active_instance(
                    lambda entry: entry.get("automation_prefix") == child_prefix,
                    PIPELINE_TIMEOUT,
                    "hidden console runtime disappeared during timeout defer check",
                )
                self.assertEqual(
                    int(latest_child_entry["pid"]),
                    child_pid,
                    "wrapper should not reconnect after a delivered create_team response timeout",
                )
                create_team_events = [
                    event for event in read_jsonl(child_events_path)
                    if event.get("type") == "automation_command_start"
                    and event.get("cmd") == "create_team"
                ]
                self.assertEqual(
                    len(create_team_events),
                    1,
                    f"timed-out create_team dispatch should not be retried: {create_team_events}",
                )
                time.sleep(POLL_INTERVAL)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_gui_proxy_sequence_survives_hidden_console_response_compaction(self):
        prefix = make_automation_prefix("gui_wrapper_proxy_seq_compaction")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        child_prefix = wrapper_console_prefix(prefix, proc.pid)
        try:
            wait_for_wrapper_snapshot_ready(client)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            child_cmd_path = Path(str(child_entry["cmd_path"]))
            child_resp_path = Path(str(child_entry["resp_path"]))
            child_events_path = Path(str(child_entry["events_path"]))
            existing_child_seqs = [
                int(event.get("seq", 0) or 0)
                for event in read_jsonl(child_events_path)
                if event.get("type") == "automation_command_start"
            ]
            high_seq = max([int(time.time() * 1_000_000), *existing_child_seqs]) + 1_000_000
            tmp_cmd_path = child_cmd_path.with_name(
                f"{child_cmd_path.stem}.{os.getpid()}.{high_seq}.tmp"
            )
            tmp_cmd_path.write_text(
                json.dumps({"seq": high_seq, "cmd": "snapshot_light"}),
                encoding="utf-8",
            )
            os.replace(tmp_cmd_path, child_cmd_path)
            direct_deadline = time.time() + SHORT_TIMEOUT
            direct_response = None
            while time.time() < direct_deadline:
                direct_response = next(
                    (
                        item for item in read_jsonl(child_resp_path)
                        if int(item.get("seq", 0) or 0) == high_seq
                    ),
                    None,
                )
                if direct_response is not None:
                    break
                time.sleep(POLL_INTERVAL)
            self.assertIsNotNone(direct_response, "hidden console did not accept high-seq command")
            self.assertEqual(direct_response.get("status"), "ok", direct_response)
            self.assertGreater(high_seq, 1_000_000_000_000)

            child_resp_path.write_text(
                json.dumps({"seq": 7, "cmd": "snapshot_light", "status": "ok"}) + "\n",
                encoding="utf-8",
            )

            response = client.send(
                "inspect",
                timeout=SHORT_TIMEOUT,
                include_chat=True,
                include_summary=False,
                include_session_preview=False,
                include_terminals=False,
                snapshot_rev="",
                chat_rev="",
            )
            self.assertEqual(response.get("status"), "ok", response)

            child_inspects = []
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline:
                child_inspects = [
                    event for event in read_jsonl(child_events_path)
                    if event.get("type") == "automation_command_start"
                    and event.get("cmd") == "inspect"
                ]
                if any(int(event.get("seq", 0) or 0) > high_seq for event in child_inspects):
                    break
                response = client.send(
                    "inspect",
                    timeout=SHORT_TIMEOUT,
                    include_chat=True,
                    include_summary=False,
                    include_session_preview=False,
                    include_terminals=False,
                    snapshot_rev="",
                    chat_rev="",
                )
                self.assertEqual(response.get("status"), "ok", response)
                time.sleep(POLL_INTERVAL)
            self.assertTrue(child_inspects, "wrapper did not proxy inspect to hidden console")
            self.assertGreater(
                max(int(event.get("seq", 0) or 0) for event in child_inspects),
                high_seq,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_launches_hidden_console_and_closes_it(self):
        prefix = make_automation_prefix("gui_wrapper_close")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        child_prefix = wrapper_console_prefix(prefix, proc.pid)
        try:
            wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            gui_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == prefix,
                PIPELINE_TIMEOUT,
                "GUI wrapper instance never appeared in the beacon",
            )
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            self.assertNotEqual(gui_entry.get("pid"), child_entry.get("pid"))
            snap = client.snapshot()
            self.assertIn(snap["phase"], {"idle", "planning", "execution", "complete"})

            response = client.ui_invoke("close_app")
            self.assertEqual(response["status"], "ok")
            proc.wait(timeout=SHORT_TIMEOUT)
            wait_for_process_exit(
                int(child_entry["pid"]),
                PIPELINE_TIMEOUT,
                "hidden console runtime stayed alive after GUI close",
            )
        finally:
            if proc.poll() is None:
                kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_force_killing_gui_also_kills_hidden_console(self):
        prefix = make_automation_prefix("gui_wrapper_force_kill")
        proc = launch_app(automation_prefix=prefix)
        child_prefix = wrapper_console_prefix(prefix, proc.pid)
        try:
            child_entry = wait_for_active_instance(
                lambda entry: str(entry.get("automation_prefix", "")).startswith(child_prefix),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            subprocess.run(
                ["taskkill", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
            proc.wait(timeout=SHORT_TIMEOUT)
            wait_for_process_exit(
                int(child_entry["pid"]),
                PIPELINE_TIMEOUT,
                "hidden console runtime survived force-killing the GUI wrapper",
            )
        finally:
            if proc.poll() is None:
                kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_marks_snapshot_stale_when_hidden_console_disconnects(self):
        prefix = make_automation_prefix("gui_wrapper_snapshot_stale")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        child_prefix = wrapper_console_prefix(prefix, proc.pid)
        try:
            child_entry = wait_for_active_instance(
                lambda entry: str(entry.get("automation_prefix", "")).startswith(child_prefix),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            ready = client.wait_for(
                lambda state: (state.get("health") or {}).get("console_runtime_connected") is True
                and (state.get("health") or {}).get("console_snapshot_stale") is False
                and (state.get("health") or {}).get("console_last_inspect_status") == "ok",
                PIPELINE_TIMEOUT,
                "GUI wrapper never reached a fresh console-backed snapshot before disconnect test",
            )

            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(child_entry["pid"])],
                capture_output=True,
                timeout=10,
                check=False,
            )
            wait_for_process_exit(
                int(child_entry["pid"]),
                PIPELINE_TIMEOUT,
                "hidden console runtime did not exit after taskkill",
            )

            stale = client.wait_for(
                lambda state: (state.get("health") or {}).get("console_snapshot_stale") is True
                and (state.get("health") or {}).get("console_runtime_connected") is False,
                PIPELINE_TIMEOUT,
                "GUI wrapper never marked console-backed state as stale after child exit",
            )
            self.assertEqual(stale.get("status"), "ok")
        finally:
            if proc.poll() is None:
                kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_launch_uses_wrapper_specific_hidden_console_prefix(self):
        if not self.CONSOLE_EXE.exists():
            raise unittest.SkipTest(
                f"{self.CONSOLE_EXE} not built; run cmake --build build first"
            )

        prefix = make_automation_prefix("gui_wrapper_stale_child_cleanup")
        stale_child_prefix = f"{prefix}_console"
        stale_artifact_dir = artifact_dir_for(stale_child_prefix) / "stale_child" / "transient"
        stale_run_dir = run_artifact_dir_for(stale_child_prefix) / "stale_child" / "runs"
        stale_artifact_dir.mkdir(parents=True, exist_ok=True)
        stale_run_dir.mkdir(parents=True, exist_ok=True)

        stale_env = os.environ.copy()
        stale_env["WIZARD_TEAM_APP_AUTOMATION_PREFIX"] = stale_child_prefix
        stale_env["WIZARD_TEAM_APP_HEADLESS_PROMPTS"] = "1"
        stale_env["WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS"] = "1"
        stale_env["WIZARD_TEAM_APP_TEMP_DIR"] = str(stale_artifact_dir)
        stale_env["WIZARD_TEAM_APP_RUN_ARTIFACT_DIR"] = str(stale_run_dir)
        stale_env["WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT"] = str(shared_run_artifact_root())
        stale_env["WIZARD_TEAM_APP_GUI_WRAPPER_CHILD"] = "1"
        stale_env["WIZARD_TEAM_APP_GUI_WRAPPER_PARENT_PID"] = str(os.getpid())
        stale_env["WIZARD_TEAM_APP_GUI_WRAPPER_INSTANCE_ID"] = "legacy_stale_console"
        stale_proc = subprocess.Popen(
            [str(self.CONSOLE_EXE)],
            cwd=str(ROOT),
            env=stale_env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        proc = None
        try:
            stale_entry = wait_for_active_instance(
                lambda entry: entry.get("pid") == stale_proc.pid,
                PIPELINE_TIMEOUT,
                "stale hidden console never appeared in the beacon",
            )
            self.assertEqual(stale_entry.get("automation_prefix"), stale_child_prefix)

            proc = launch_app(automation_prefix=prefix)
            child_prefix = wrapper_console_prefix(prefix, proc.pid)
            new_child = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix and entry.get("pid") != stale_proc.pid,
                PIPELINE_TIMEOUT,
                "new hidden console runtime never appeared with wrapper-specific prefix",
            )
            self.assertNotEqual(new_child.get("pid"), stale_proc.pid)
            self.assertNotEqual(new_child.get("automation_prefix"), stale_child_prefix)
        finally:
            if proc is not None and proc.poll() is None:
                kill_app(proc)
            if stale_proc.poll() is None:
                kill_app(stale_proc, cooldown=0.0)
            clean_auto_files(prefix)
            clean_auto_files(stale_child_prefix)
            if proc is not None:
                clean_auto_files(wrapper_console_prefix(prefix, proc.pid))

    def test_gui_restarts_hidden_console_after_child_exit_before_submit(self):
        prefix = make_automation_prefix("gui_wrapper_child_restart")
        proc = launch_app(automation_prefix=prefix, keep_artifacts=True)
        client = AutomationClient(prefix)
        child_prefix = wrapper_console_prefix(prefix, proc.pid)
        try:
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client, team_mode="agent")
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            old_child_pid = int(child_entry["pid"])
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(old_child_pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
            time.sleep(POLL_INTERVAL * 2)
            wait_for_wrapper_snapshot_ready(
                client,
                timeout=PIPELINE_TIMEOUT,
                message="GUI wrapper did not become responsive after hidden console exit",
            )

            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            new_child = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix
                and int(entry.get("pid", 0)) != old_child_pid,
                PIPELINE_TIMEOUT,
                "replacement hidden console runtime never appeared",
            )
            self.assertNotEqual(int(new_child["pid"]), old_child_pid)

            client.wait_for(
                lambda state: (state.get("health") or {}).get("console_runtime_connected") is True
                and (state.get("health") or {}).get("console_snapshot_stale") is False,
                PIPELINE_TIMEOUT,
                "GUI wrapper never reconnected to the replacement hidden console",
            )

            child_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix
                and int(entry.get("pid", 0)) == int(new_child["pid"])
                and (entry.get("phase") in ("execution", "validation", "complete")
                     or (entry.get("current_task_state") or {}).get("phase") in ("execution", "validation", "complete")),
                PIPELINE_TIMEOUT,
                "replacement hidden console runtime never advanced beyond planning",
            )

            restore_state_path = Path(new_child["run_artifact_dir"]) / "session_restore.json"
            deadline = time.time() + PIPELINE_TIMEOUT
            payload = {}
            while time.time() < deadline:
                if restore_state_path.exists():
                    try:
                        payload = load_restore_payload(restore_state_path)
                    except PermissionError:
                        time.sleep(POLL_INTERVAL)
                        continue
                    if payload.get("phase") in ("execution", "validation", "complete"):
                        break
                time.sleep(POLL_INTERVAL)

            self.assertIn(
                payload.get("phase"),
                ("execution", "validation", "complete"),
                f"beacon child phase={child_entry.get('phase')} restore_payload={payload}",
            )
            chat_texts = [line.get("text", "") for line in payload.get("chat_lines") or []]
            self.assertIn(
                "Agent mode is active. Erasmus will execute directly and Fenrus will comment on the final result.",
                chat_texts,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_syncs_startup_profile_to_hidden_console_runtime(self):
        prefix = make_automation_prefix("gui_wrapper_profile_sync")
        proc = launch_app(automation_prefix=prefix)
        child_prefix = ""
        try:
            client = AutomationClient(prefix)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            child_prefix = str(child_entry["automation_prefix"])

            configure_fake_codex_backend(client, team_mode="full")

            snap = client.wait_for(
                lambda current: current.get("health", {}).get("console_runtime_connected")
                and (current.get("default_profile") or {}).get("preset") == "codex"
                and "fake_codex_exec.py" in (current.get("default_profile") or {}).get("command", "")
                and not (current.get("default_profile") or {}).get("dangerous_mode", True),
                PIPELINE_TIMEOUT,
                "wrapper snapshot never reflected the hidden console's codex profile",
            )
            profile = snap["default_profile"]
            self.assertEqual(profile.get("preset"), "codex")
            self.assertFalse(profile.get("dangerous_mode", True))
            self.assertIn("fake_codex_exec.py", profile.get("command", ""))
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if child_prefix:
                clean_auto_files(child_prefix)

    def test_gui_pending_task_dispatches_after_profile_sync_inspect(self):
        prefix = make_automation_prefix("gui_wrapper_profile_sync_pending_task")
        project_dir = ensure_clean_dir(fixture_project_dir("_gui_wrapper_profile_sync_pending_task"))
        proc = launch_app(automation_prefix=prefix)
        child_prefix = ""
        try:
            client = AutomationClient(prefix)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            child_prefix = str(child_entry["automation_prefix"])

            configure_fake_codex_backend(client, team_mode="agent")
            prompt = f"Please inspect {project_dir} and continue the work there."
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            snap = client.wait_for(
                lambda current: current.get("task") == prompt
                and int(current.get("agents", 0) or 0) > 0,
                PIPELINE_TIMEOUT,
                "pending task never dispatched after startup profile sync",
            )
            self.assertEqual(snap.get("task"), prompt)
            profile = snap.get("default_profile") or {}
            self.assertEqual(profile.get("preset"), "codex")
            self.assertIn("fake_codex_exec.py", profile.get("command", ""))
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if child_prefix:
                clean_auto_files(child_prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_gui_and_hidden_console_publish_matching_session_preview(self):
        prefix = make_automation_prefix("gui_wrapper_session_preview")
        child_prefix = f"{prefix}_console"
        proc = launch_app(automation_prefix=prefix)
        try:
            client = AutomationClient(prefix)
            wait_for_wrapper_snapshot_ready(client)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            child_prefix = str(child_entry["automation_prefix"])
            configure_fake_codex_backend(client, team_mode="agent")
            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)
            client.wait_for(
                lambda state: state.get("phase") in ("execution", "validation", "complete"),
                PIPELINE_TIMEOUT,
                "GUI wrapper never advanced far enough to publish a shared session preview",
            )
            self.assertEqual(
                client.send("select_agent", agent_id="erasmus", switch_to_terminal=True)["status"],
                "ok",
            )
            client.wait_for(
                lambda state: state.get("selected_agent") == "erasmus"
                and state.get("selected_terminal_id") == "erasmus",
                PIPELINE_TIMEOUT,
                "GUI wrapper never synchronized Erasmus as the selected terminal",
            )

            gui_inspect = client.send(
                "inspect",
                include_chat=True,
                include_summary=True,
                include_session_preview=True,
                include_terminals=True,
            )
            gui_preview = gui_inspect.get("session_preview") or {}
            self.assertTrue(gui_preview, gui_inspect)
            self.assertTrue(gui_inspect.get("session_preview_rev"))

            restore_state_path = Path(child_entry["run_artifact_dir"]) / "session_restore.json"
            deadline = time.time() + PIPELINE_TIMEOUT
            child_payload = {}
            while time.time() < deadline:
                if restore_state_path.exists():
                    child_payload = load_restore_payload(restore_state_path)
                    if child_payload.get("phase") == "complete":
                        break
                time.sleep(POLL_INTERVAL)
            self.assertEqual(child_payload.get("phase"), "complete", child_payload)
            self.assertEqual(gui_preview.get("selected_agent_id"), "erasmus")
            self.assertEqual(gui_preview.get("selected_terminal_agent_id"), "erasmus")
            self.assertIn("Fenrus is reviewing Erasmus's final result.", gui_preview.get("chat_transcript", ""))
            self.assertTrue(gui_preview.get("terminal_title"))
            self.assertTrue(gui_preview.get("terminal_body"))
            child_chat = "\n".join(line.get("text", "") for line in child_payload.get("chat_lines") or [])
            self.assertIn("Validation complete. VERDICT: PASS", child_chat)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_wrapper_snapshot_reports_wrapper_runtime_mode(self):
        prefix = make_automation_prefix("gui_wrapper_snapshot_mode")
        proc = launch_app(automation_prefix=prefix)
        try:
            client = AutomationClient(prefix)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            snap = client.snapshot()
            self.assertEqual((snap.get("instance") or {}).get("runtime_mode"), "gui_wrapper")
            self.assertEqual(snap.get("status"), "ok")
            self.assertEqual(child_entry.get("runtime_mode"), "console")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")

    def test_gui_hej_kickoff_advances_phase_to_execution(self):
        """Regression: a trivial "hej" kickoff must advance the workflow beyond
        planning. Prior bug: ConsoleShell::dispatchPromptToRuntime passed the
        real prompt to requestAgentSession as the initial prompt, which made
        AgentProcess::spawn queue it under the auto-generated
        "<id>-bootstrap" tag. handleCompletedPrompt has no handler for that
        tag, so the plan response was recorded but phase never advanced past
        planning - user saw "Erasmus planning" forever while the agent's
        terminal showed "turn completed"."""
        prefix = make_automation_prefix("hej_advance")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            wait_for_wrapper_snapshot_ready(client)
            wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            # fake_codex matches the live bug's transport (ConPty + codex exec)
            configure_fake_codex_backend(client)
            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            advanced_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console")
                and entry.get("phase") in ("execution", "synthesis", "validation", "complete"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never advanced past planning in the beacon",
            )
            self.assertIn(
                advanced_entry.get("phase"),
                ("execution", "synthesis", "validation", "complete"),
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")

    def test_gui_agent_mode_exports_visible_terminal_mirror_metadata(self):
        prefix = make_automation_prefix("gui_wrapper_visible_agent_terminal")
        proc = launch_app(automation_prefix=prefix, keep_artifacts=True)
        client = AutomationClient(prefix)
        capture_path = run_artifact_dir_for(prefix) / "single_agent_terminal_capture.json"
        try:
            wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client, team_mode="agent")
            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            client.wait_for(
                lambda state: state.get("phase") in ("execution", "validation", "complete"),
                PIPELINE_TIMEOUT,
                "agent-mode wrapper never advanced far enough to publish terminal output",
            )

            deadline = time.time() + PIPELINE_TIMEOUT
            payload = {}
            log_path = None
            while time.time() < deadline:
                if capture_path.exists():
                    payload = json.loads(capture_path.read_text(encoding="utf-8"))
                    candidate = payload.get("log_path", "")
                    if candidate:
                        log_path = Path(candidate)
                        if log_path.exists():
                            content = log_path.read_text(encoding="utf-8", errors="replace")
                            if "[Team App] visible single-agent terminal mirror" in content and len(content.splitlines()) > 4:
                                break
                time.sleep(POLL_INTERVAL)

            self.assertEqual(payload.get("mode"), "capture")
            self.assertTrue(payload.get("title", "").startswith("Team App Single Agent"))
            self.assertEqual(payload.get("agent_id"), "erasmus")
            self.assertIsNotNone(log_path)
            self.assertTrue(log_path.exists(), log_path)
            content = log_path.read_text(encoding="utf-8", errors="replace")
            self.assertIn("[Team App] visible single-agent terminal mirror", content)
            self.assertGreater(len(content.splitlines()), 4, content)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")

    def test_gui_hej_completion_persists_final_visible_state(self):
        """Regression: short agent-mode runs must flush final visible state to
        the hidden console restore payload immediately instead of leaving the
        saved chat/tree frozen in validation."""
        prefix = make_automation_prefix("hej_complete")
        proc = launch_app(automation_prefix=prefix, keep_artifacts=True)
        client = AutomationClient(prefix)
        restore_state_path = None
        try:
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            restore_state_path = Path(child_entry["run_artifact_dir"]) / "session_restore.json"
            configure_fake_codex_backend(client)
            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            wait_for_active_instance(
                lambda item: item.get("runtime_mode") == "console"
                and item.get("wrapper_parent_pid") == proc.pid
                and str(item.get("automation_prefix", "")).startswith(f"{prefix}_console")
                and item.get("phase") == "complete",
                PIPELINE_TIMEOUT,
                "hidden console runtime never reached complete in the beacon",
            )

            deadline = time.time() + 5.0
            payload = {}
            while time.time() < deadline:
                payload = load_restore_payload(restore_state_path)
                if payload.get("phase") == "complete":
                    break
                time.sleep(POLL_INTERVAL)

            self.assertEqual(payload.get("phase"), "complete")
            self.assertEqual(payload.get("team_mode"), "agent")
            self.assertEqual(payload.get("validation_agent_id"), "fenrus")
            self.assertEqual(payload.get("synthesis_agent_id"), "erasmus")
            self.assertEqual(
                sorted((payload.get("last_completed_response") or {}).keys()),
                ["erasmus", "fenrus"],
            )

            tree_agents = payload.get("tree_agents") or []
            self.assertTrue(tree_agents, "restore payload did not persist any visible agents")
            self.assertEqual(tree_agents[0].get("id"), "erasmus")
            self.assertEqual(tree_agents[0].get("status"), "complete")

            chat_lines = payload.get("chat_lines") or []
            chat_texts = [line.get("text", "") for line in chat_lines]
            self.assertIn("Fenrus is reviewing Erasmus's final result.", chat_texts)
            self.assertIn("Validation complete. VERDICT: PASS", chat_texts)
            self.assertIn("Task complete. Summary is available in the Summary tab.", chat_texts)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")

class TestConsoleShellInteractive(TimeoutTestCase):
    """Regression tests for the standalone `wizard_team_app_console.exe`.

    The shipped console must both print its interactive prompt and process
    user commands when launched directly from a terminal. A prior regression
    had init_automation() setting WIZARD_TEAM_APP_TEMP_DIR in the process
    env, which the run loop then read back to decide `automation_mode = true`,
    silently diverting every interactive launch into the sleep-only automation
    branch - no prompt, no command handling.
    """

    CONSOLE_EXE = ROOT / "build" / "wizard_team_app_console.exe"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not cls.CONSOLE_EXE.exists():
            raise unittest.SkipTest(
                f"{cls.CONSOLE_EXE} not built; run cmake --build build first"
            )

    def _clean_env(self) -> dict:
        env = os.environ.copy()
        # Ensure we simulate a fresh user terminal: no automation hints.
        for key in (
            "WIZARD_TEAM_APP_AUTOMATION_PREFIX",
            "WIZARD_TEAM_APP_TEMP_DIR",
            "WIZARD_TEAM_APP_ARTIFACT_DIR",
            "WIZARD_TEAM_APP_RUN_ARTIFACT_DIR",
            "WIZARD_TEAM_APP_GUI_WRAPPER_CHILD",
        ):
            env.pop(key, None)
        return env

    def test_interactive_stdin_prints_prompt_and_handles_options(self):
        proc = subprocess.Popen(
            [str(self.CONSOLE_EXE)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=self._clean_env(),
        )
        try:
            out, _ = proc.communicate(
                input=b"options\nexit\n",
                timeout=SHORT_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=SHORT_TIMEOUT)
            self.fail(
                "console shell hung on piped stdin - automation_mode likely "
                "auto-triggered by init_automation() setting env vars"
            )
        text = out.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, f"non-zero exit; output:\n{text}")
        self.assertIn(
            "Wizard Team App Console", text,
            f"header never flushed to stdout; got:\n{text!r}",
        )
        # The interactive prompt uses the `>` character; confirm we reached
        # the read loop and actually processed the piped `options` command.
        self.assertIn("Launcher:", text, f"`options` output missing:\n{text!r}")
        self.assertIn("Mode:", text, f"`options` output missing:\n{text!r}")

    def test_interactive_scripted_cmd_flag_still_works(self):
        # Keep the pre-existing --cmd path green so the fix doesn't regress it.
        proc = subprocess.Popen(
            [str(self.CONSOLE_EXE), "--cmd", "options", "--cmd", "exit"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=self._clean_env(),
        )
        try:
            out, _ = proc.communicate(timeout=SHORT_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=SHORT_TIMEOUT)
            self.fail("console shell hung on scripted --cmd invocation")
        text = out.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Wizard Team App Console", text)
        self.assertIn("Launcher:", text)

class TestMultiInstanceIsolation(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefix_a = make_automation_prefix("multi_a")
        cls.prefix_b = make_automation_prefix("multi_b")
        cls.proc_a = launch_app(automation_prefix=cls.prefix_a)
        cls.proc_b = launch_app(automation_prefix=cls.prefix_b)
        cls.client_a = AutomationClient(cls.prefix_a)
        cls.client_b = AutomationClient(cls.prefix_b)
        configure_fake_backend(cls.client_a)
        configure_fake_backend(cls.client_b)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc_a)
        kill_app(cls.proc_b)
        clean_auto_files(cls.prefix_a)
        clean_auto_files(cls.prefix_b)

    def test_instances_do_not_cross_talk(self):
        self.assertEqual(self.client_a.snapshot()["automation_prefix"], self.prefix_a)
        self.assertEqual(self.client_b.snapshot()["automation_prefix"], self.prefix_b)

        self.client_a.ui_set_text("prompt", "Instance A multi-instance isolation task")
        self.client_a.ui_click("go")
        approve_trust_if_prompted(self.client_a, timeout=PIPELINE_TIMEOUT)
        self.client_a.wait_for(lambda snap: snap["agents"] >= 6, PIPELINE_TIMEOUT, "instance A did not start")

        snap_b = self.client_b.snapshot()
        self.assertEqual(snap_b["agents"], 0)
        self.assertEqual(snap_b["phase"], "idle")
        self.assertFalse(any(
            "Instance A multi-instance isolation task" in line.get("text", "")
            for line in self.client_b.get_chat()
        ))

        self.client_b.ui_set_text("prompt", "Instance B multi-instance isolation task")
        self.client_b.ui_click("go")
        approve_trust_if_prompted(self.client_b, timeout=PIPELINE_TIMEOUT)
        self.client_b.wait_for(lambda snap: snap["agents"] >= 6, PIPELINE_TIMEOUT, "instance B did not start")

        snap_a = self.client_a.snapshot()
        snap_b = self.client_b.snapshot()
        self.assertEqual(snap_a["automation_prefix"], self.prefix_a)
        self.assertEqual(snap_b["automation_prefix"], self.prefix_b)
        self.assertGreaterEqual(snap_a["agents"], 6)
        self.assertGreaterEqual(snap_b["agents"], 6)
        self.assertTrue(self.client_a.events_file.exists())
        self.assertTrue(self.client_b.events_file.exists())

class TestMultiInstanceOverlap(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefixes = [make_automation_prefix("overlap_a"), make_automation_prefix("overlap_b"), make_automation_prefix("overlap_c")]
        cls.procs = []
        cls.clients = []
        extra_env = {"WIZARD_FAKE_AGENT_DELAY_MS": "350"}
        for prefix in cls.prefixes:
            proc = launch_app(automation_prefix=prefix, extra_env=extra_env)
            client = AutomationClient(prefix)
            configure_fake_backend(client)
            cls.procs.append(proc)
            cls.clients.append(client)

    @classmethod
    def tearDownClass(cls):
        for proc in cls.procs:
            kill_app(proc)
        for prefix in cls.prefixes:
            clean_auto_files(prefix)

    def test_three_instances_overlap_before_any_completes(self):
        prompts = [
            "Overlap task A for concurrent isolation coverage",
            "Overlap task B for concurrent isolation coverage",
            "Overlap task C for concurrent isolation coverage",
        ]
        for client, prompt in zip(self.clients, prompts):
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

        active_snapshots = []
        for client in self.clients:
            snap = client.wait_for(
                lambda current: current["agents"] >= 5 and current["phase"] != "complete",
                PIPELINE_TIMEOUT,
                "instance never reached an overlapping active phase",
            )
            active_snapshots.append(snap)

        self.assertEqual(len(active_snapshots), 3)
        for snap in active_snapshots:
            self.assertGreaterEqual(snap["agents"], 5)
            self.assertIn(snap["phase"], {"planning", "execution", "synthesis", "validation"})

        summaries = [client.control_text("summary") for client in self.clients]
        self.assertTrue(any(not summary.strip() or "VERDICT: PASS" not in summary for summary in summaries))

class TestLauncherDetachment(TimeoutTestCase):
    def test_apps_survive_short_lived_launcher_process(self):
        state_file = artifact_root() / "detach_launcher_state.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        script = f"""
import json, os, pathlib, sys
repo = pathlib.Path(r\"{ROOT}\")
state_file = pathlib.Path(r\"{state_file}\")
os.environ['WIZARD_TEAM_APP_KEEP_TEST_ARTIFACTS'] = '1'
sys.path.insert(0, str(repo / 'src' / 'team_app'))
import test_team_app_support as mod
state = []
for tag in ('detach_test_a', 'detach_test_b', 'detach_test_c'):
    prefix = mod.make_automation_prefix(tag)
    proc = mod.launch_app(automation_prefix=prefix, extra_env={{'WIZARD_FAKE_AGENT_DELAY_MS': '350'}}, track=False)
    client = mod.AutomationClient(prefix)
    mod.configure_fake_backend(client)
    client.ui_set_text('prompt', f'Detach launch overlap task {{tag}}')
    client.ui_click('go')
    snap = client.wait_for(lambda s: s['agents'] >= 6 and s['phase'] != 'complete', 40.0, 'instance did not enter active phase')
    state.append({{'prefix': prefix, 'pid': proc.pid, 'run_log_path': snap.get('run_log_path', '')}})
state_file.write_text(json.dumps(state), encoding='utf-8')
"""
        subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), check=True, timeout=180)
        self.assertTrue(state_file.exists(), state_file)
        state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(len(state), 3)

        time.sleep(5.0)
        try:
            for item in state:
                proc_check = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {item['pid']} -ErrorAction SilentlyContinue) -ne $null"],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=15,
                )
                self.assertIn("True", proc_check.stdout)
                client = AutomationClient(item["prefix"])
                snap = client.snapshot()
                self.assertGreaterEqual(snap["agents"], 6)
                self.assertTrue(Path(item["run_log_path"]).exists(), item["run_log_path"])
        finally:
            for item in state:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(item["pid"])], capture_output=True, timeout=15)
            if state_file.exists():
                state_file.unlink()
