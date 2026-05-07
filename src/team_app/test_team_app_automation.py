from test_team_app_support import *


class TestAutomationClientResponseCache(unittest.TestCase):
    def test_find_response_recovers_after_in_place_log_compaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            resp_file = Path(tmp) / "resp.jsonl"
            resp_file.write_text(
                "\n".join(
                    json.dumps({"seq": seq, "status": "ok", "cmd": "inspect"})
                    for seq in range(1, 11)
                )
                + "\n",
                encoding="utf-8",
            )

            client = object.__new__(AutomationClient)
            client.resp_file = resp_file
            client._resp_offset = resp_file.stat().st_size
            client._resp_partial = ""
            client._response_cache = {}

            resp_file.write_text(
                "\n".join(
                    json.dumps({"seq": seq, "status": "ok", "cmd": "inspect"})
                    for seq in range(6, 14)
                )
                + "\n",
                encoding="utf-8",
            )
            client._resp_offset = max(0, client._resp_offset - 8)

            response = client._find_response(13)
            self.assertIsNotNone(response)
            self.assertEqual(response["seq"], 13)

    def test_trust_prompt_accepts_ok_response_without_echoed_trust_status(self) -> None:
        class FakeClient:
            def __init__(self) -> None:
                self.snapshots = [
                    {
                        "trust_status": "prompt_required",
                        "pending_trust_project": "C:\\repo",
                    },
                    {
                        "phase": "execution",
                        "pending_resumes": 0,
                    },
                ]
                self.approved = False

            def lightweight_snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
                if self.snapshots:
                    return self.snapshots.pop(0)
                return {
                    "phase": "execution",
                    "pending_resumes": 0,
                }

            def answer_trust_prompt(self, approved: bool) -> dict:
                self.approved = approved
                return {
                    "status": "ok",
                    "pending_trust_project": "",
                }

        client = FakeClient()

        self.assertTrue(approve_trust_if_prompted(client, timeout=0.25))
        self.assertTrue(client.approved)

class TestUiAutomation(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("ui")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        cls.detect_path_dir = ensure_clean_dir(fixture_project_dir("_team_app_detect_path"))
        cls.detect_path_file = cls.detect_path_dir / "notes.md"
        cls.detect_path_file.write_text("path detection", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        shutil.rmtree(cls.detect_path_dir, ignore_errors=True)

    def test_01_startup_snapshot(self):
        snap = assert_idle_shell_snapshot(self.client, expected_team_mode="full")
        self.assertEqual(snap["agents"], 0)
        self.assertIn("default_profile", snap)
        self.assertEqual((snap.get("instance") or {}).get("runtime_mode"), "gui_wrapper")
        self.assertEqual(snap["automation_prefix"], self.automation_prefix)
        self.assertTrue(snap["background_launch_mode"])
        if snap["hwnd"]:
            fg = get_foreground_hwnd()
            if fg:
                self.assertNotEqual(fg, snap["hwnd"])
        self.assertTrue(self.client.events_file.exists())

    def test_01b_terminal_idle_state_has_explicit_message(self):
        text = assert_terminal_idle_state(self.client)
        # Both platforms render a non-empty idle hint; the exact wording
        # diverged (macOS: "Start a team run or restore a session ...",
        # Windows: "Select an agent to see the readable terminal timeline.").
        idle_hints = (
            "Start a team run or restore a session",
            "Select an agent to see the readable terminal timeline",
        )
        self.assertTrue(
            any(hint in text for hint in idle_hints),
            f"terminal idle state missing an onboarding hint; got: {text[:200]}",
        )

    def test_01c_capture_window_writes_bitmap(self):
        target = artifact_file_for(self.automation_prefix, "ui_shell_capture.bmp")
        if target.exists():
            target.unlink()
        response = self.client.capture_window(target)
        self.assertEqual(response["status"], "ok", response)
        self.assertTrue(target.exists(), target)
        payload = target.read_bytes()
        self.assertTrue(payload.startswith(b"BM"), payload[:8])
        self.assertGreater(len(payload), 4096)

    def test_01d_chat_tab_hides_terminal_composer_until_selected(self):
        self.assertEqual(self.client.ui_select_tab("tab", 0)["status"], "ok")
        self.assertEqual(self.client.snapshot()["tab"], 0)
        chat_metrics = self.client.view_metrics("chat_input")
        terminal_metrics = self.client.view_metrics("terminal_input")
        self.assertTrue(chat_metrics.get("visible"), chat_metrics)
        self.assertFalse(terminal_metrics.get("visible"), terminal_metrics)

        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        chat_metrics = self.client.view_metrics("chat_input")
        terminal_metrics = self.client.view_metrics("terminal_input")
        self.assertFalse(chat_metrics.get("visible"), chat_metrics)
        self.assertTrue(terminal_metrics.get("visible"), terminal_metrics)

    def test_01e_input_surfaces_stay_dark_after_editing(self):
        self.assertEqual(self.client.ui_select_tab("tab", 0)["status"], "ok")
        chat_metrics = self.client.view_metrics("chat_input")
        self.assertIn("rect", chat_metrics, chat_metrics)
        self.assertEqual(self.client.ui_set_text("chat_input", "hello dark world")["status"], "ok")
        chat_capture = artifact_file_for(self.automation_prefix, "chat_input_surface.bmp")
        if chat_capture.exists():
            chat_capture.unlink()
        self.assertEqual(self.client.capture_window(chat_capture)["status"], "ok")
        assert_dark_control_surface(self, chat_capture, chat_metrics["rect"], "chat input")

        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        terminal_metrics = self.client.view_metrics("terminal_input")
        self.assertIn("rect", terminal_metrics, terminal_metrics)
        self.assertEqual(self.client.ui_set_text("terminal_input", "terminal dark world")["status"], "ok")
        terminal_capture = artifact_file_for(self.automation_prefix, "terminal_input_surface.bmp")
        if terminal_capture.exists():
            terminal_capture.unlink()
        self.assertEqual(self.client.capture_window(terminal_capture)["status"], "ok")
        assert_dark_control_surface(self, terminal_capture, terminal_metrics["rect"], "terminal input")

    def test_01f_terminal_mode_defaults_to_raw_and_switches_views(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.control_text("terminal_mode"), "Raw")
        self.assertFalse(self.client.view_metrics("terminal_rich").get("visible"))

        self.assertEqual(self.client.ui_select_combo("terminal_mode", 1)["status"], "ok")
        self.assertEqual(self.client.control_text("terminal_mode"), "Mixed")
        self.assertTrue(self.client.view_metrics("terminal_rich").get("visible"))

        self.assertEqual(self.client.ui_select_combo("terminal_mode", 2)["status"], "ok")
        self.assertEqual(self.client.control_text("terminal_mode"), "Readable")
        self.assertTrue(self.client.view_metrics("terminal_rich").get("visible"))

    def test_01g_launcher_combo_click_opens_dropdown(self):
        move_window(find_window_for_pid(self.proc.pid), dx=24, dy=18, dw=80, dh=36)
        before = self.client.view_metrics("launcher")
        self.assertFalse(before.get("dropped"), before)
        self.assertEqual(self.client.ui_click("launcher")["status"], "ok")
        after = self.client.view_metrics("launcher")
        self.assertTrue(after.get("dropped"), after)
        self.assertIn("list_rect", after, after)
        self.assertGreater(after["list_rect"]["height"], 40, after)
        self.assertEqual(self.client.ui_select_combo("launcher", 1)["status"], "ok")

    def test_02_controls_can_be_driven_in_background(self):
        self.assertEqual(self.client.ui_set_text("prompt", "background-safe task")["status"], "ok")
        self.assertEqual(self.client.control_text("prompt"), "background-safe task")
        # Index 3 = Custom (legacy): 0=Claude Code, 1=Codex, 2=Claude (legacy), 3=Custom, 4=Gemini
        self.assertEqual(self.client.ui_select_combo("launcher", 3)["status"], "ok")
        self.assertEqual(self.client.ui_set_text("command", "python src/team_app/fake_agent.py")["status"], "ok")
        self.assertEqual(self.client.ui_set_text("model", "should-not-exist")["status"], "error")
        snap = self.client.snapshot()
        self.assertEqual(snap["default_provider"], "custom-legacy")

    def test_03_multiline_prompt_is_preserved(self):
        text = "first line\r\nsecond line\r\nthird line"
        self.assertEqual(self.client.ui_set_text("prompt", text)["status"], "ok")
        echoed = self.client.control_text("prompt")
        self.assertIn("first line", echoed)
        self.assertIn("second line", echoed)
        self.assertIn("third line", echoed)

    def test_04_shift_enter_keeps_prompt_multiline(self):
        self.assertEqual(self.client.ui_set_text("prompt", "first line")["status"], "ok")
        self.assertEqual(self.client.ui_send_key("prompt", "enter", shift=True)["status"], "ok")
        self.assertEqual(self.client.ui_send_key("prompt", "Z")["status"], "ok")
        echoed = self.client.control_text("prompt")
        self.assertIn("first line", echoed)
        self.assertIn("\n", echoed)
        self.assertTrue(echoed.rstrip().endswith("Z"), echoed)

    def test_05_agent_override_command_is_testable(self):
        configure_fake_backend(self.client)
        self.client.ui_set_text("prompt", "Warm up the team UI")
        self.client.ui_click("go")
        self.client.wait_for(lambda snap: snap["agents"] >= 5, PIPELINE_TIMEOUT, "agents did not appear")
        self.client.select_agent("worker-1", switch_to_terminal=False)
        # Index 2 = Claude (legacy): 0=Claude Code, 1=Codex, 2=Claude (legacy), 3=Custom, 4=Gemini
        self.client.ui_select_combo("launcher", 2)
        self.client.ui_invoke("agent_override_current")
        snap = self.client.snapshot()
        self.assertEqual(snap["active_provider_by_agent"]["worker-1"], "claude-legacy")

    def test_06_file_paths_are_normalized_to_project_directory(self):
        prefix = make_automation_prefix("detect_path")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            before = client.snapshot()["chat_lines"]
            client.ui_set_text("prompt", f"Please inspect {self.detect_path_file} and continue the work there.")
            client.ui_click("go")
            client.wait_for(lambda snap: snap["chat_lines"] > before, PIPELINE_TIMEOUT, "file-path prompt was not processed")
            client.wait_for_chat_text(f"Target project: {self.detect_path_dir}", PIPELINE_TIMEOUT)
            chat = client.get_chat()
            target_lines = [line["text"] for line in chat if line.get("sender") == "System" and line.get("text", "").startswith("Target project: ")]
            self.assertTrue(target_lines, chat)
            self.assertIn(str(self.detect_path_dir), target_lines[-1])
            self.assertNotIn(str(self.detect_path_file), target_lines[-1])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

class TestSidebarArt(TimeoutTestCase):
    def test_sidebar_art_animates_without_blocking_automation(self):
        prefix = make_automation_prefix("sidebar_art")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            first = client.snapshot()
            self.assertTrue(first["sidebar_art_enabled"])
            frame_before = first["sidebar_art_frame"]
            later = client.wait_for(
                lambda snap: snap["sidebar_art_frame"] > frame_before,
                SHORT_TIMEOUT,
                "sidebar art frame did not advance",
            )
            self.assertTrue(later["sidebar_art_enabled"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_sidebar_art_can_be_disabled_without_breaking_startup(self):
        prefix = make_automation_prefix("sidebar_art_off")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_DISABLE_SIDEBAR_ART": "1"},
        )
        client = AutomationClient(prefix)
        try:
            snap = client.snapshot()
            self.assertFalse(snap["sidebar_art_enabled"])
            self.assertEqual(snap["status"], "ok")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

class TestChatPromptEntryAndHistory(TimeoutTestCase):
    def setUp(self):
        super().setUp()
        self.history_dir = artifact_root() / "history"
        shutil.rmtree(self.history_dir, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(self.history_dir, ignore_errors=True)
        super().tearDown()

    def _history_files(self) -> list[Path]:
        if not self.history_dir.exists():
            return []
        return sorted(self.history_dir.glob("message_history*.json"))

    def _read_history_payload(self, name: str) -> dict:
        path = self.history_dir / name
        self.assertTrue(path.exists(), path)
        return json.loads(path.read_text(encoding="utf-8"))

    def test_chat_send_starts_a_run_and_shift_enter_keeps_draft_local(self):
        prefix = make_automation_prefix("chat_prompt_entry")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            self.assertEqual(client.ui_set_text("chat_input", "line one")["status"], "ok")
            self.assertEqual(client.ui_send_key("chat_input", "enter", shift=True)["status"], "ok")
            self.assertEqual(client.ui_send_key("chat_input", "x")["status"], "ok")
            self.assertEqual(client.control_text("chat_input"), "line one\r\nx")

            idle = client.snapshot()
            self.assertEqual(idle["phase"], "idle")

            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            started = client.wait_for(
                lambda current: current["phase"] != "idle" and current["agents"] >= 2,
                PIPELINE_TIMEOUT,
                "chat_send did not start a run from the shared chat input",
            )
            self.assertNotEqual(started["phase"], "idle")
            self.assertEqual(client.control_text("chat_input"), "")

            chat = client.get_chat()
            self.assertTrue(
                any(line.get("sender") == "User" and line.get("text") == "line one\r\nx" for line in chat),
                chat[-8:],
            )

            payload = self._read_history_payload("message_history_global.json")
            self.assertEqual(payload.get("entries"), ["line one\r\nx"])
            self.assertEqual(payload.get("version"), 3)
            self.assertEqual(payload.get("scope"), "global")
            self.assertNotIn(str(ROOT / "build"), json.dumps(payload))
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_up_down_history_recall_restores_draft_and_survives_restart(self):
        first_prefix = make_automation_prefix("chat_history_first")
        proc_first = launch_app(automation_prefix=first_prefix)
        client_first = AutomationClient(first_prefix)
        try:
            configure_fake_backend(client_first, team_mode="simple")

            self.assertEqual(client_first.ui_set_text("chat_input", "first task")["status"], "ok")
            self.assertEqual(client_first.ui_click("chat_send")["status"], "ok")
            client_first.wait_for(
                lambda current: current["phase"] != "idle" and current["agents"] >= 2,
                PIPELINE_TIMEOUT,
                "first task did not start from the shared chat input",
            )

            self.assertEqual(client_first.ui_set_text("chat_input", "follow up")["status"], "ok")
            self.assertEqual(client_first.ui_click("chat_send")["status"], "ok")
            client_first.wait_for_chat_text("follow up", SHORT_TIMEOUT)

            self.assertEqual(client_first.ui_set_text("chat_input", "draft text")["status"], "ok")
            self.assertEqual(client_first.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(client_first.control_text("chat_input"), "follow up")
            self.assertEqual(client_first.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(client_first.control_text("chat_input"), "first task")
            self.assertEqual(client_first.ui_send_key("chat_input", "down")["status"], "ok")
            self.assertEqual(client_first.control_text("chat_input"), "follow up")
            self.assertEqual(client_first.ui_send_key("chat_input", "down")["status"], "ok")
            self.assertEqual(client_first.control_text("chat_input"), "draft text")
        finally:
            kill_app(proc_first)
            clean_auto_files(first_prefix)

        payload = self._read_history_payload("message_history_global.json")
        self.assertEqual(payload.get("entries"), ["first task", "follow up"])
        self.assertEqual(payload.get("scope"), "global")

        second_prefix = make_automation_prefix("chat_history_second")
        proc_second = launch_app(automation_prefix=second_prefix)
        client_second = AutomationClient(second_prefix)
        try:
            self.assertEqual(client_second.control_text("chat_input"), "")
            self.assertEqual(client_second.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(client_second.control_text("chat_input"), "follow up")
            self.assertEqual(client_second.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(client_second.control_text("chat_input"), "first task")
            self.assertEqual(client_second.ui_send_key("chat_input", "down")["status"], "ok")
            self.assertEqual(client_second.control_text("chat_input"), "follow up")
            self.assertEqual(client_second.ui_send_key("chat_input", "down")["status"], "ok")
            self.assertEqual(client_second.control_text("chat_input"), "")
        finally:
            kill_app(proc_second)
            clean_auto_files(second_prefix)

    def test_history_recall_survives_project_switches_and_bootstraps_from_project_files(self):
        mythos_history = {
            "version": 2,
            "project_path": r"C:\Users\Oleh\Documents\GitHub\OpenMythos",
            "entries": [
                r"Please study C:\Users\Oleh\Documents\GitHub\OpenMythos and propose improvements."
            ],
        }
        wizard_history = {
            "version": 2,
            "project_path": r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus",
            "entries": [
                r"Please inspect C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus and fix restore."
            ],
        }
        (self.history_dir / "message_history_a.json").parent.mkdir(parents=True, exist_ok=True)
        (self.history_dir / "message_history_a.json").write_text(
            json.dumps(mythos_history, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        time.sleep(0.05)
        (self.history_dir / "message_history_b.json").write_text(
            json.dumps(wizard_history, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        prefix = make_automation_prefix("chat_history_project_switch")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            self.assertEqual(client.control_text("chat_input"), "")
            self.assertEqual(client.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(
                client.control_text("chat_input"),
                r"Please inspect C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus and fix restore.",
            )
            self.assertEqual(client.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(
                client.control_text("chat_input"),
                r"Please study C:\Users\Oleh\Documents\GitHub\OpenMythos and propose improvements.",
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

        payload = self._read_history_payload("message_history_global.json")
        self.assertEqual(
            payload.get("entries"),
            [
                r"Please study C:\Users\Oleh\Documents\GitHub\OpenMythos and propose improvements.",
                r"Please inspect C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus and fix restore.",
            ],
        )
        self.assertEqual(payload.get("scope"), "global")

class TestOutputViewerResponsiveness(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("viewer_resp")
        cls.restore_state_path = create_large_viewer_restore_state(cls.automation_prefix)
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={"WIZARD_TEAM_APP_UI_TRACE": "1"},
            args=["--restore-run", str(cls.restore_state_path)],
        )
        cls.client = AutomationClient(cls.automation_prefix)
        cls.client.wait_for(
            lambda snap: (
                snap.get("session_title") == "viewer responsiveness fixture" and
                (
                    snap.get("selected_terminal_id") == "worker-1" or
                    snap.get("terminal_tab_count", 0) >= 2
                )
            ),
            PIPELINE_TIMEOUT,
            "large viewer restore fixture did not load",
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def _assert_run_log_has_no_ui_stall(self) -> None:
        run_log_path = Path(self.client.snapshot()["run_log_path"])
        rows = read_jsonl(run_log_path)
        ui_stalls = [row for row in rows if row.get("event") == "ui_stall"]
        self.assertFalse(ui_stalls, f"ui stalls found in {run_log_path}: {ui_stalls[-5:]}")

    def test_large_tab_switches_keep_snapshot_responsive(self):
        recorder = GuiCheckpointRecorder(self.client, self.automation_prefix, self.id())
        success = False
        try:
            recorder.capture("restored-idle", controls=["chat_display", "terminal_rich", "summary"])
            assert_main_tab_switch_responsive(self.client)
            recorder.capture("after-tab-switch-sequence", controls=["chat_display", "terminal_rich", "summary"])
            for _ in range(3):
                follow_up = self.client.send("snapshot", timeout=2.0)
                self.assertEqual(follow_up["status"], "ok")
            self._assert_run_log_has_no_ui_stall()
            success = True
        finally:
            recorder.finalize(success=success)

    def test_terminal_tab_switches_keep_strip_visible_and_content_stable(self):
        recorder = GuiCheckpointRecorder(self.client, self.automation_prefix, self.id())
        success = False
        try:
            self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
            metrics = self.client.view_metrics("agent_tab")
            rect = metrics.get("rect", {})
            self.assertTrue(metrics.get("visible"), metrics)
            self.assertGreater(rect.get("height", 0), 18, metrics)
            self.assertGreater(self.client.snapshot().get("terminal_tab_count", 0), 1)
            recorder.capture("terminal-strip-visible", controls=["agent_tab", "terminal_meta", "terminal_rich"])

            for agent_id in ("worker-1", "worker-2", "worker-1", "worker-2", "worker-1"):
                response = self.client.select_agent(agent_id, switch_to_terminal=True)
                self.assertEqual(response["status"], "ok", response)
                snap = self.client.wait_for(
                    lambda current, expected=agent_id: current.get("selected_terminal_id") == expected,
                    SHORT_TIMEOUT,
                    f"{agent_id} terminal never became selected",
                )
                self.assertEqual(snap.get("tab"), 1, snap)
                terminal_text = self.client.control_text("terminal_rich", timeout=2.0)
                self.assertNotIn("Loading ", terminal_text, terminal_text[:400])
                self.assertNotIn("NO SIGNAL", terminal_text, terminal_text[:400])
                self.assertTrue(terminal_text.strip(), f"{agent_id} terminal text stayed blank")

            recorder.capture("terminal-strip-after-switches", controls=["agent_tab", "terminal_meta", "terminal_rich"])
            self._assert_run_log_has_no_ui_stall()
            success = True
        finally:
            recorder.finalize(success=success)

    def test_terminal_trace_toggle_uses_cached_view_and_preserves_scroll_state(self):
        recorder = GuiCheckpointRecorder(self.client, self.automation_prefix, self.id())
        success = False
        try:
            self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
            self.assertEqual(self.client.select_agent("worker-1", switch_to_terminal=True)["status"], "ok")
            self.client.wait_for(
                lambda current: current.get("selected_terminal_id") == "worker-1",
                SHORT_TIMEOUT,
                "worker-1 terminal never became selected for trace toggle",
            )
            self.assertEqual(self.client.ui_set_check("terminal_trace", False)["status"], "ok")
            recorder.capture("trace-off", controls=["terminal_meta", "terminal_rich"])

            self.assertEqual(self.client.ui_send_key("terminal_rich", "end")["status"], "ok")
            start = self.client.view_metrics("terminal_rich")

            hidden_meta = self.client.control_text("terminal_meta")
            self.assertNotIn("command:", hidden_meta.lower())
            hidden_snap = self.client.snapshot()
            self.assertFalse(hidden_snap["terminal_show_low_signal"])
            self.assertEqual(hidden_snap["selected_terminal_id"], "worker-1")

            self.assertEqual(self.client.ui_set_check("terminal_trace", True)["status"], "ok")
            recorder.capture("trace-on", controls=["terminal_meta", "terminal_rich"])
            traced = self.client.view_metrics("terminal_rich")
            self.assertGreaterEqual(traced["total_lines"], start["total_lines"])
            self.assertEqual(traced["first_visible_line"], start["first_visible_line"])
            traced_snap = self.client.snapshot()
            self.assertTrue(traced_snap["terminal_show_low_signal"])
            self.assertEqual(traced_snap["selected_terminal_id"], "worker-1")
            self.assertEqual(self.client.send("snapshot", timeout=2.0)["status"], "ok")
            success = True
        finally:
            recorder.finalize(success=success)

    def test_wrapper_snapshots_preserve_manual_terminal_selection_and_trace_preference(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.select_agent("worker-2", switch_to_terminal=True)["status"], "ok")
        self.client.wait_for(
            lambda current: current.get("selected_terminal_id") == "worker-2",
            SHORT_TIMEOUT,
            "worker-2 terminal never became selected",
        )
        self.assertEqual(self.client.ui_set_check("terminal_trace", False)["status"], "ok")
        for _ in range(5):
            snap = self.client.send("snapshot", timeout=2.0)
            self.assertEqual(snap["status"], "ok")
            self.assertEqual(snap["selected_terminal_id"], "worker-2", snap)
            self.assertFalse(snap["terminal_show_low_signal"], snap)

        terminal_text = self.client.control_text("terminal_rich", timeout=2.0)
        self.assertTrue(terminal_text.strip(), terminal_text)
        self.assertNotIn("Loading ", terminal_text, terminal_text[:400])
        self.assertNotIn("NO SIGNAL", terminal_text, terminal_text[:400])
        self._assert_run_log_has_no_ui_stall()

    def test_repeated_terminal_switches_keep_wrapper_inspect_alive(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        for agent_id in ("worker-1", "worker-2") * 6:
            response = self.client.select_agent(agent_id, switch_to_terminal=True)
            self.assertEqual(response["status"], "ok", response)
            snap = self.client.send("inspect",
                                    timeout=2.0,
                                    include_chat=False,
                                    include_summary=False,
                                    include_terminals=False)
            self.assertEqual(snap["status"], "ok", snap)
            current = self.client.snapshot(timeout=2.0)
            self.assertEqual(current.get("selected_terminal_id"), agent_id, current)
            terminal_text = self.client.control_text("terminal_rich", timeout=2.0)
            self.assertTrue(terminal_text.strip(), f"{agent_id} terminal text stayed blank")
            self.assertNotIn("Loading ", terminal_text, terminal_text[:400])
            self.assertNotIn("NO SIGNAL", terminal_text, terminal_text[:400])
        self._assert_run_log_has_no_ui_stall()

    def test_raw_mode_falls_back_to_transcript_when_live_pty_is_unavailable(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.select_agent("worker-1", switch_to_terminal=True)["status"], "ok")
        self.assertEqual(self.client.ui_select_combo("terminal_mode", 0)["status"], "ok")

        snap = self.client.snapshot()
        self.assertEqual(snap["selected_terminal_id"], "worker-1")
        terminal_text = self.client.control_text("terminal_rich")
        self.assertIn("Worker 1 complete.", terminal_text)
        self.assertNotIn("NO SIGNAL", terminal_text)

    def test_terminal_scroll_metrics_change_and_return_to_bottom(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.select_agent("worker-1", switch_to_terminal=True)["status"], "ok")
        self.client.wait_for(
            lambda current: current.get("selected_terminal_id") == "worker-1",
            SHORT_TIMEOUT,
            "worker-1 terminal never became selected for scroll test",
        )
        self.assertEqual(self.client.ui_set_check("terminal_trace", True)["status"], "ok")
        self.assertEqual(self.client.ui_send_key("terminal_rich", "end")["status"], "ok")

        start = self.client.view_metrics("terminal_rich")
        self.assertGreaterEqual(start["total_lines"], 1, start)
        for _ in range(6):
            self.assertEqual(self.client.ui_send_key("terminal_rich", "pageup")["status"], "ok")
        for _ in range(3):
            follow_up = self.client.send("snapshot", timeout=2.0)
            self.assertEqual(follow_up["status"], "ok")

        self.assertEqual(self.client.ui_send_key("terminal_rich", "end")["status"], "ok")
        end_metrics = self.client.view_metrics("terminal_rich")
        self.assertGreaterEqual(end_metrics["total_lines"], 1, end_metrics)
        self._assert_run_log_has_no_ui_stall()

    def test_move_window_does_not_block_follow_up_snapshots(self):
        snap = self.client.snapshot()
        self.assertTrue(snap["hwnd"], snap)
        move_window(snap["hwnd"], dx=48, dy=36, dw=60, dh=30)
        for _ in range(5):
            moved = self.client.send("snapshot", timeout=2.0)
            self.assertEqual(moved["status"], "ok")
            self.assertEqual(moved["phase"], "complete")

class TestVisibleWrapperDragResponsiveness(TimeoutTestCase):
    def _wait_for_restored_session(self, client: AutomationClient, expected_title: str) -> list[dict]:
        snapshots: list[dict] = []
        deadline = time.time() + PIPELINE_TIMEOUT
        while time.time() < deadline:
            snap = client.send("snapshot", timeout=2.0)
            snapshots.append(snap)
            if snap.get("session_title") == expected_title:
                return snapshots
            time.sleep(POLL_INTERVAL)
        self.fail(f"restored session {expected_title!r} never loaded: {snapshots[-3:] if snapshots else snapshots}")

    def test_title_bar_drag_during_active_task_keeps_window_responsive(self):
        prefix = make_automation_prefix("visible_drag_live")
        proc = launch_app(
            automation_prefix=prefix,
            background=False,
            extra_env={
                "WIZARD_TEAM_APP_UI_TRACE": "1",
                "WIZARD_FAKE_AGENT_DELAY_MS": "800",
            },
        )
        client = AutomationClient(prefix)
        try:
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client, team_mode="full")
            self.assertEqual(
                client.ui_set_text(
                    "prompt",
                    "Launch a small worker team and keep the title bar drag responsive.",
                )["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=20.0)
            client.wait_for(
                lambda current: current.get("phase") in {"planning", "execution"} and current.get("agents", 0) >= 5,
                PIPELINE_TIMEOUT,
                "team run never reached active planning/execution before title-bar drag",
            )

            snap = client.snapshot()
            hwnd = int((snap.get("instance") or {}).get("hwnd") or 0)
            self.assertTrue(hwnd, snap)
            self.assertTrue(window_responds(hwnd), "window stopped responding before title-bar drag")

            drag_title_bar(hwnd)
            time.sleep(0.5)

            self.assertTrue(window_responds(hwnd), "window stopped responding after title-bar drag")
            for _ in range(4):
                follow_up = client.send("snapshot", timeout=2.0)
                self.assertEqual(follow_up["status"], "ok")
                self.assertIn(follow_up["phase"], {"planning", "execution", "complete"})
                self.assertTrue(window_responds(hwnd), "window became unresponsive during follow-up snapshots")
                time.sleep(0.5)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_terminal_tab_during_active_team_run_keeps_wrapper_snapshots_responsive(self):
        prefix = make_automation_prefix("visible_terminal_live")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_UI_TRACE": "1",
                "WIZARD_FAKE_AGENT_DELAY_MS": "700",
            },
        )
        client = AutomationClient(prefix)
        try:
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client, team_mode="full")
            self.assertEqual(
                client.ui_set_text(
                    "prompt",
                    "Launch a small worker team, keep progress visible, and report results.",
                )["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=20.0)

            active = client.wait_for(
                lambda snap: snap.get("phase") in {"planning", "execution"} and snap.get("agents", 0) >= 5,
                PIPELINE_TIMEOUT,
                "team run never reached active planning/execution",
            )
            run_log_path = Path(active["run_log_path"])

            self.assertEqual(client.ui_select_tab("tab", 1)["status"], "ok")
            metrics = client.view_metrics("agent_tab")
            self.assertTrue(metrics.get("visible"), metrics)
            tab_snapshot = client.snapshot(timeout=2.0)
            self.assertGreaterEqual(int(tab_snapshot.get("terminal_tab_count", 0)), 3, tab_snapshot)

            snapshots: list[dict] = []
            deadline = time.time() + 12.0
            while time.time() < deadline:
                snap = client.snapshot(timeout=2.0)
                snapshots.append(snap)
                self.assertEqual(snap.get("status"), "ok", snap)
                self.assertEqual(snap.get("tab"), 1, snap)
                self.assertIn(snap.get("phase"), {"planning", "execution", "synthesis", "validation", "complete"}, snap)
                self.assertGreaterEqual(int(snap.get("terminal_tab_count", 0)), 3, snap)
                time.sleep(0.4)

            self.assertGreaterEqual(len(snapshots), 8, snapshots)
            terminal_text = client.control_text("terminal_rich")
            self.assertTrue(terminal_text.strip(), "selected terminal stayed blank during active run")

            for agent_id in ("worker-1", "worker-2", "fenrus", "erasmus"):
                response = client.select_agent(agent_id, switch_to_terminal=True)
                self.assertEqual(response["status"], "ok", response)
                selected = client.wait_for(
                    lambda snap, expected=agent_id: snap.get("selected_terminal_id") == expected,
                    SHORT_TIMEOUT,
                    f"{agent_id} terminal never became selected during active run",
                )
                self.assertEqual(selected.get("tab"), 1, selected)
                self.assertEqual(selected.get("selected_terminal_id"), agent_id, selected)
                self.assertGreaterEqual(int(selected.get("terminal_tab_count", 0)), 3, selected)

            rows = read_jsonl(run_log_path)
            bad_rows = [
                row for row in rows
                if row.get("event") in {"ui_stall", "console_inspect_stale", "console_runtime_error"}
            ]
            self.assertFalse(bad_rows, bad_rows[-10:])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_summary_tab_during_active_team_run_stays_responsive(self):
        prefix = make_automation_prefix("visible_summary_live")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_UI_TRACE": "1",
                "WIZARD_FAKE_AGENT_DELAY_MS": "700",
            },
        )
        client = AutomationClient(prefix)
        try:
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client, team_mode="full")
            self.assertEqual(
                client.ui_set_text(
                    "prompt",
                    "Launch a small worker team and keep the summary tab responsive.",
                )["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=20.0)

            active = client.wait_for(
                lambda snap: snap.get("phase") in {"planning", "execution"} and snap.get("agents", 0) >= 5,
                PIPELINE_TIMEOUT,
                "team run never reached active planning/execution before summary tab check",
            )
            run_log_path = Path(active["run_log_path"])

            started = time.time()
            self.assertEqual(client.ui_select_tab("tab", 2)["status"], "ok")
            self.assertLess(time.time() - started, 2.0)
            metrics = client.view_metrics("summary", timeout=2.0)
            self.assertTrue(metrics.get("visible"), metrics)
            summary_text = client.control_text("summary", timeout=2.0)
            self.assertIsInstance(summary_text, str)

            snapshots: list[dict] = []
            deadline = time.time() + 8.0
            while time.time() < deadline:
                snap = client.snapshot(timeout=2.0)
                snapshots.append(snap)
                self.assertEqual(snap.get("status"), "ok", snap)
                self.assertEqual(snap.get("tab"), 2, snap)
                self.assertIn(snap.get("phase"), {"planning", "execution", "synthesis", "validation", "complete"}, snap)
                time.sleep(0.4)
            self.assertGreaterEqual(len(snapshots), 5, snapshots)

            rows = read_jsonl(run_log_path)
            bad_rows = [
                row for row in rows
                if row.get("event") in {"ui_stall", "console_inspect_stale", "console_runtime_error"}
            ]
            self.assertFalse(bad_rows, bad_rows[-10:])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_restore_latest_session_uses_index_quickly(self):
        prefix = make_automation_prefix("restore_resp_latest")
        shared_root = shared_run_artifact_root()
        shared_root.mkdir(parents=True, exist_ok=True)
        restore_state_path = create_restore_responsiveness_fixture(prefix, shared_root)
        recent_entry = {
            "state_path": str(restore_state_path),
            "run_dir": str(restore_state_path.parent),
            "session_id": f"{prefix}_restore_responsiveness_seed",
            "session_title": "restore responsiveness fixture",
            "task_excerpt": "Restore a large saved Team App session without blocking the UI.",
            "phase": "execution",
            "saved_at": "20260410_000000_000",
            "project_path": str(ROOT),
            "session_pid": 0,
            "shutdown_state": "clean",
        }
        shared_recent_index_path().write_text(json.dumps([recent_entry], indent=2), encoding="utf-8")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_UI_TRACE": "1"},
        )
        client = AutomationClient(prefix)
        try:
            wait_for_wrapper_snapshot_ready(client)
            connected = client.wait_for(
                lambda snap: (snap.get("health") or {}).get("console_runtime_connected") is True,
                PIPELINE_TIMEOUT,
                "console runtime never connected before restore responsiveness check",
            )
            run_log_path = Path(connected["run_log_path"])
            started = time.time()
            response = client.ui_invoke("restore_latest_session")
            elapsed = time.time() - started
            self.assertEqual(response["status"], "ok", response)
            self.assertLess(elapsed, 3.0, elapsed)

            snapshots = self._wait_for_restored_session(client, "restore responsiveness fixture")
            self.assertGreaterEqual(len(snapshots), 2)
            self.assertTrue(all(snap["status"] == "ok" for snap in snapshots))

            rows = read_jsonl(run_log_path)
            bad_rows = [row for row in rows if row.get("event") == "ui_stall"]
            self.assertFalse(bad_rows, bad_rows[-10:])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            reset_shared_recent_index()

    def test_restore_latest_session_reports_hidden_runtime_failure_in_wrapper_mode(self):
        prefix = make_automation_prefix("restore_resp_failure")
        reset_shared_recent_index()
        shared_root = shared_run_artifact_root()
        shared_root.mkdir(parents=True, exist_ok=True)
        corrupt_state_path = shared_root / f"{prefix}_corrupt_restore.json"
        corrupt_state_path.write_text("{not valid json", encoding="utf-8")
        shared_recent_index_path().write_text(
            json.dumps(
                [
                    {
                        "state_path": str(corrupt_state_path),
                        "run_dir": str(corrupt_state_path.parent),
                        "session_id": f"{prefix}_corrupt_seed",
                        "session_title": "corrupt restore fixture",
                        "task_excerpt": "Corrupt restore should report an error.",
                        "phase": "execution",
                        "saved_at": "20990101_000000_000",
                        "project_path": str(ROOT),
                        "session_pid": 0,
                        "shutdown_state": "clean",
                    }
                ],
                indent=2,
            ),
            encoding="utf-8",
        )
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_UI_TRACE": "1"},
        )
        client = AutomationClient(prefix)
        try:
            wait_for_wrapper_snapshot_ready(client)
            client.wait_for(
                lambda snap: (snap.get("health") or {}).get("console_runtime_connected") is True,
                PIPELINE_TIMEOUT,
                "console runtime never connected before missing restore check",
            )
            response = client.ui_invoke("restore_latest_session")
            self.assertNotEqual(response.get("status"), "ok", response)
            self.assertTrue(str(response.get("msg", "")).strip(), response)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            try:
                corrupt_state_path.unlink()
            except OSError:
                pass
            reset_shared_recent_index()
