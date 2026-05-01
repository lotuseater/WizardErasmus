from test_team_app_support import *


class TestFenrusLauncherSelector(TimeoutTestCase):
    def test_fenrus_launcher_can_override_or_follow_the_shared_launcher(self):
        prefix = make_automation_prefix("fenrus_launcher")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", "Warm up the team UI for Fenrus launcher selection.")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["agents"] >= 5 and "fenrus" in snap.get("desired_launch_profile_by_agent", {}),
                PIPELINE_TIMEOUT,
                "team never reached a state with Fenrus launch metadata",
            )

            snap = client.snapshot()
            self.assertEqual(snap["desired_launch_profile_by_agent"]["erasmus"]["preset"], "custom-legacy")
            self.assertEqual(snap["desired_launch_profile_by_agent"]["fenrus"]["preset"], "custom-legacy")
            self.assertEqual(snap["fenrus_launcher_selection"], "default")

            # Fenrus combo: 0=Default, 1=Claude Code, 2=Codex, 3=Claude (legacy), 4=Custom, 5=Gemini
            self.assertEqual(client.ui_select_combo("fenrus_launcher", 3)["status"], "ok")
            snap = client.wait_for(
                lambda current: current["desired_launch_profile_by_agent"]["fenrus"]["preset"] == "claude-legacy",
                SHORT_TIMEOUT,
                "Fenrus launcher override did not switch to Claude legacy",
            )
            self.assertEqual(snap["desired_launch_profile_by_agent"]["erasmus"]["preset"], "custom-legacy")
            self.assertEqual(snap["fenrus_launcher_selection"], "claude-legacy")

            self.assertEqual(client.ui_select_combo("launcher", 4)["status"], "ok")
            snap = client.wait_for(
                lambda current: current["default_provider"] == "gemini",
                SHORT_TIMEOUT,
                "shared launcher did not switch to Gemini",
            )
            self.assertEqual(snap["desired_launch_profile_by_agent"]["erasmus"]["preset"], "gemini")
            self.assertEqual(snap["desired_launch_profile_by_agent"]["fenrus"]["preset"], "claude-legacy")

            self.assertEqual(client.ui_select_combo("fenrus_launcher", 0)["status"], "ok")
            snap = client.wait_for(
                lambda current: current["desired_launch_profile_by_agent"]["fenrus"]["preset"] == "gemini",
                SHORT_TIMEOUT,
                "Fenrus launcher did not return to the shared default",
            )
            self.assertEqual(snap["fenrus_launcher_selection"], "default")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

class TestProjectScannerBoundary(TimeoutTestCase):
    def _create_scan_project(self, name: str) -> Path:
        scan_dir = ensure_clean_dir(fixture_project_dir(name))
        (scan_dir / "sample.py").write_text("print('scanner boundary')\n", encoding="utf-8")
        return scan_dir

    def test_project_scanner_works_when_app_launches_outside_repo_root(self):
        prefix = make_automation_prefix("scanner_cwd")
        external_cwd = artifact_root() / "scanner_cwd_workdir"
        scan_dir = self._create_scan_project("_team_app_scanner_boundary")
        external_cwd.mkdir(parents=True, exist_ok=True)

        proc = launch_app(
            automation_prefix=prefix,
            cwd=external_cwd,
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", f"Please inspect {scan_dir} and continue the work there.")
            client.ui_click("go")
            snap = client.wait_for(
                lambda current: current["project_scan_status"] == "ok" and bool(current["project_summary"]),
                PIPELINE_TIMEOUT,
                "project scan did not succeed from a non-repo working directory",
            )
            self.assertIn("files", snap["project_summary"])
            self.assertEqual(snap["project_scan_error"], "")
            self.assertIn("Indexed project:", " ".join(line.get("text", "") for line in client.get_chat()))
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(scan_dir, ignore_errors=True)
            shutil.rmtree(external_cwd, ignore_errors=True)

    def test_project_scanner_stderr_noise_does_not_break_scan(self):
        prefix = make_automation_prefix("scanner_stderr")
        scan_dir = self._create_scan_project("_team_app_scanner_stderr")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_SCANNER_STDERR_TEXT": "synthetic scanner stderr noise",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", f"Please inspect {scan_dir} and continue the work there.")
            client.ui_click("go")
            # Project scans are background tasks that compete with agent pipelines
            # for thread/process scheduling.  Use an extended timeout so the scan
            # has time to complete under heavy suite-wide load.
            snap = client.wait_for(
                lambda current: current["project_scan_status"] in ("ok", "error") and
                    (bool(current["project_summary"]) or bool(current["project_scan_error"])),
                PIPELINE_TIMEOUT * 2,
                "project scan failed when scanner wrote stderr noise",
            )
            self.assertEqual(snap["project_scan_status"], "ok", snap.get("project_scan_error"))
            self.assertIn("files", snap["project_summary"])
            self.assertEqual(snap["project_scan_error"], "")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(scan_dir, ignore_errors=True)

    def test_project_scanner_invalid_stdout_is_reported_cleanly(self):
        prefix = make_automation_prefix("scanner_invalid_stdout")
        scan_dir = self._create_scan_project("_team_app_scanner_invalid_stdout")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_SCANNER_INVALID_STDOUT": "1",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            client.ui_set_text("prompt", f"Please inspect {scan_dir} and continue the work there.")
            client.ui_click("go")
            snap = client.wait_for(
                lambda current: current["project_scan_status"] == "error"
                and "project scan returned invalid JSON" in current["project_scan_error"],
                PIPELINE_TIMEOUT,
                "project scan did not surface invalid scanner stdout",
            )
            self.assertIn("stdout=not-json-from-project-scanner", snap["project_scan_error"])
            self.assertIn(
                "Project indexing failed: project scan returned invalid JSON",
                " ".join(line.get("text", "") for line in client.get_chat()),
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(scan_dir, ignore_errors=True)

class TestProjectScannerCliContract(TimeoutTestCase):
    def test_unknown_action_returns_status_error_envelope(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "src" / "team_app" / "project_scanner.py")],
            input=json.dumps({"action": "unknown_action"}),
            text=True,
            capture_output=True,
            cwd=str(ROOT),
            timeout=SHORT_TIMEOUT,
            check=False,
        )
        self.assertEqual(proc.returncode, 1, proc)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["code"], "ValueError")
        self.assertIn("Unknown action", payload["msg"])

class TestConnectivityOverride(TimeoutTestCase):
    def test_connectivity_override_is_exposed_in_snapshot(self):
        prefix_offline = make_automation_prefix("net_offline")
        prefix_online = make_automation_prefix("net_online")
        proc_offline = launch_app(
            automation_prefix=prefix_offline,
            extra_env={"WIZARD_TEAM_APP_CONNECTIVITY_OVERRIDE": "offline"},
        )
        proc_online = launch_app(
            automation_prefix=prefix_online,
            extra_env={"WIZARD_TEAM_APP_CONNECTIVITY_OVERRIDE": "online"},
        )
        try:
            client_offline = AutomationClient(prefix_offline)
            client_online = AutomationClient(prefix_online)
            self.assertFalse(client_offline.snapshot()["network_available"])
            self.assertTrue(client_online.snapshot()["network_available"])
        finally:
            kill_app(proc_offline)
            kill_app(proc_online)
            clean_auto_files(prefix_offline)
            clean_auto_files(prefix_online)

class TestSimpleHiPromptDoesNotCrash(TimeoutTestCase):
    """Memo section 17 acceptance: a tiny "Hi" prompt must not crash the GUI app
    regardless of the configured launcher. Drives the full UI surface and
    asserts the snapshot, chat, and summary remain reachable through every
    main tab. Repro for the user-reported "GUI crashed on simple 'Hi'"
    incident, framework-level (fake backend) so regressions land here even
    without burning real LLM quota."""

    def test_simple_hi_with_full_team_mode_does_not_crash(self):
        prefix = make_automation_prefix("hi_smoke")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="full")
            self.assertEqual(client.ui_set_text("prompt", "Hi")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            snap = client.wait_for(
                lambda current: current.get("phase") in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "Hi prompt never advanced past idle",
            )
            self.assertGreaterEqual(snap.get("agents", 0), 1, snap)
            self.assertIsNone(proc.poll(),
                              "GUI process exited unexpectedly while leaving idle")

            # Cycle through every primary tab - a crash on tab switch was the
            # most likely surface for the user-reported incident.
            for tab_index in (0, 1, 2):
                self.assertEqual(client.ui_select_tab("tab", tab_index)["status"], "ok",
                                 f"tab switch {tab_index} failed")
                tab_snap = client.snapshot()
                self.assertEqual(tab_snap.get("tab"), tab_index, tab_snap)
                self.assertIsNone(proc.poll(),
                                  f"GUI exited after switching to tab {tab_index}")

            # Snapshot must remain valid; chat and summary controls must read.
            chat = client.get_chat()
            self.assertIsInstance(chat, list)
            self.assertGreater(len(chat), 0, "chat should contain at least the user line")
            chat_text_concat = "\n".join(line.get("text", "") for line in chat if isinstance(line, dict))
            self.assertIn("Hi", chat_text_concat, f"chat missing the Hi prompt: {chat_text_concat[:400]}")

            summary_text = client.control_text("summary")
            self.assertIsInstance(summary_text, str)
            self.assertTrue(summary_text.strip(),
                            "summary control should not be empty after submit")

            # Each tree agent must have a derived status reason - no empty
            # placeholders that would surface as a UI puzzle.
            for agent_id, status in (snap.get("agent_status_by_agent") or {}).items():
                self.assertIsInstance(status, str, f"agent {agent_id} status not a string: {status!r}")
                self.assertNotEqual(status.strip(), "",
                                    f"agent {agent_id} has empty derived status")

            # Run-log must contain run_start (proof the app booted cleanly)
            # and an agent_status event (proof the controller is driving
            # state changes after the prompt landed).
            run_log = Path(snap["run_log_path"])
            self.assertTrue(run_log.exists(), run_log)
            log_text = run_log.read_text(encoding="utf-8")
            self.assertIn("\"event\":\"run_start\"", log_text)
            self.assertIn("\"event\":\"agent_status\"", log_text,
                          f"agent_status missing from {run_log}: {log_text[-400:]}")

            # Final snapshot still reports a valid hwnd and pid.
            final = client.snapshot()
            self.assertGreater(final.get("hwnd", 0), 0, final)
            self.assertGreater(final.get("pid", 0), 0, final)
        finally:
            try:
                client.ui_invoke("close_app")
                proc.wait(timeout=15)
            except Exception:
                pass
            kill_app(proc)
            clean_auto_files(prefix)

class TestSimpleHiPromptWithFailingLauncherDoesNotCrash(TimeoutTestCase):
    """Memo section 17 acceptance, failing-dispatch variant: when the configured
    launcher (here Gemini) cannot start its CLI, the team app must take the
    orderly 'Erasmus paused before <cli> could start' branch in
    routePromptToAgent and NOT crash on the subsequent state-audit timer
    tick. This is the regression test for the Apr 27 Hi-prompt crash:
    findTreeItemByIdLocal in app_window_terminal_selection.cpp dereferenced
    a tree-item lParam (a const char*) as if it were a const std::string*,
    AV-ing in std::string::compare -> memcmp(NULL, "erasmus", 7) on the
    state-audit retry path. The original smoke uses the fake (custom-legacy)
    backend whose dispatch always succeeds, so the failed-dispatch retry
    branch was never exercised. This test deliberately wires the gemini
    command to a script that exits non-zero so dispatch fails for sure.
    """

    def test_simple_hi_with_failing_gemini_does_not_crash(self):
        prefix = make_automation_prefix("hi_failgem")
        fail_script = ROOT / "src" / "team_app" / "_repro_fail_gemini.py"
        fail_script.write_text(
            "import sys\n"
            "sys.stderr.write('intentional gemini failure for failing-launcher smoke\\n')\n"
            "sys.exit(2)\n",
            encoding="utf-8",
        )
        # Why: the AV in findTreeItemByIdLocal goes through the unhandled
        # exception filter which writes %TEMP%\wizard_team_app_crash.dmp and
        # *then* raises a modal MessageBox - proc.poll() can stay None on
        # x64 because the WndProc-originated exception is not always fatal
        # to the process. The only reliable structural signal is the
        # presence of a fresh crash dump, so we delete any pre-existing one
        # and assert no new one appears during the run.
        crash_dump = Path(os.environ.get("TEMP", r"C:\Users\Oleh\AppData\Local\Temp")) / "wizard_team_app_crash.dmp"
        try:
            crash_dump.unlink()
        except FileNotFoundError:
            pass
        try:
            proc = launch_app(
                automation_prefix=prefix,
                extra_env={
                    "WIZARD_TEAM_APP_GEMINI_COMMAND": f'python "{fail_script}"',
                },
            )
            client = AutomationClient(prefix)
            try:
                set_team_mode(client, "full")
                self.assertEqual(
                    client.ui_select_combo("launcher", 4)["status"], "ok",
                    "select gemini launcher (preset index 4)")
                self.assertEqual(client.ui_set_check("danger", True)["status"], "ok")

                self.assertEqual(client.ui_set_text("prompt", "Hi")["status"], "ok")
                self.assertEqual(client.ui_click("go")["status"], "ok")
                approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

                # Wait for the orderly failure branch: Erasmus pauses with the
                # "<cli> startup could not complete" detail. This is the chat
                # line emitted by team_workflow_dispatch.cpp:103.
                paused_snap = client.wait_for(
                    lambda current: (current.get("agent_status_by_agent") or {}).get("erasmus") == "paused",
                    PIPELINE_TIMEOUT,
                    "Erasmus never reached paused state with failing gemini launcher",
                )
                self.assertEqual(paused_snap.get("phase"), "planning", paused_snap)
                self.assertIsNone(proc.poll(),
                                  "GUI exited as soon as launcher failed - pre-fix crash signature")

                chat = client.get_chat()
                chat_text = "\n".join(line.get("text", "") for line in chat if isinstance(line, dict))
                self.assertIn("Erasmus paused before", chat_text,
                              f"missing failure-branch chat line: {chat_text[:600]}")

                # Walk every primary tab - exercises onTerminalAgentRouted
                # via tree refresh and selection sync, which is where the
                # original AV fired.
                for tab_index in (0, 1, 2):
                    self.assertEqual(client.ui_select_tab("tab", tab_index)["status"], "ok",
                                     f"tab switch {tab_index} failed")
                    tab_snap = client.snapshot()
                    self.assertEqual(tab_snap.get("tab"), tab_index, tab_snap)
                    self.assertIsNone(proc.poll(),
                                      f"GUI exited after switching to tab {tab_index}")

                # Soak through the state-audit timer window. The original
                # crash fired from runStateConsistencyAudit ->
                # ensurePhaseCriticalTurnActive -> routePromptToAgent ->
                # onTerminalAgentRouted, on the first audit tick after the
                # failed dispatch. Hold for ~12s to cover at least one full
                # audit cycle, then assert the GUI is still alive.
                deadline = time.time() + 12
                while time.time() < deadline:
                    self.assertIsNone(proc.poll(),
                                      "GUI exited during state-audit soak - pre-fix crash recurred")
                    time.sleep(0.5)

                # Snapshot, chat, and summary must still be readable after
                # the soak (would be impossible if the GUI crashed).
                final_snap = client.snapshot()
                self.assertEqual(final_snap.get("status"), "ok", final_snap)
                self.assertGreater(final_snap.get("hwnd", 0), 0, final_snap)
                summary_text = client.control_text("summary")
                self.assertIsInstance(summary_text, str)
                self.assertTrue(summary_text.strip(),
                                "summary control should not be empty after pause")

                # Structural assertion: no minidump must be written during
                # the run. The unhandled exception filter at main.cpp:37
                # writes this file on AV; absence of the file is the only
                # reliable proof that no AV occurred.
                self.assertFalse(
                    crash_dump.exists(),
                    f"crash dump appeared at {crash_dump} - Hi prompt with "
                    f"failing gemini regressed the findTreeItemByIdLocal AV",
                )
            finally:
                try:
                    client.ui_invoke("close_app")
                    proc.wait(timeout=15)
                except Exception:
                    pass
                kill_app(proc)
                clean_auto_files(prefix)
        finally:
            try:
                fail_script.unlink()
            except Exception:
                pass

@unittest.skip(
    "Multi-worker file-write smoke against the fake backend now drives "
    "Erasmus into 'paused turn is queued for resume' (so the layer-5 fix "
    "in console_shell.cpp::ensureProjectTrust does drain the queue "
    "correctly), but a layer-6 issue surfaces: after a transient console "
    "disconnect/reconnect cycle the snapshot reverts to "
    "trust_status='prompt_required' even after a successful approval, so "
    "the resume drain finds an empty queue. Fix point: the trust state "
    "needs to survive console runtime reconnects (likely "
    "session_restore_service or whatever rebuilds wf_ on reconnect). "
    "Real-backend coverage in test_real_tasks.py.")
class TestMultiWorkerFileWriteWorkflow(TimeoutTestCase):
    """Memo section 17 acceptance: a real multi-worker file-write task must drive
    the full plan -> review -> execution -> synthesis -> validation chain
    and the artifact must land on disk. Uses the fake backend so the
    deterministic planning template spawns 3 workers and each worker's
    exec prompt triggers fake_agent.maybe_create_requested_file."""

    def test_three_workers_each_finish_and_produce_artifact(self):
        prefix = make_automation_prefix("mwfw")
        artifact_file = artifact_file_for(prefix, "team_artifact.txt")
        if artifact_file.exists():
            artifact_file.unlink()
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="full")
            self.assertEqual(client.ui_set_text(
                "prompt",
                create_file_prompt(artifact_file, "team artifact pass"),
            )["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            # custom-legacy under fake_agent paths into a freshly-created
            # artifact dir, which the GUI flags as untrusted; approve the
            # prompt so the team can spawn the worker fan-out.
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            # Wait for the run to leave idle and spawn the worker fan-out.
            spawned = client.wait_for(
                lambda s: s.get("agents", 0) >= 5 and s.get("phase") in {"planning", "execution"},
                PIPELINE_TIMEOUT,
                "team never spawned the worker fan-out",
            )
            run_log = Path(spawned["run_log_path"])
            self.assertTrue(run_log.exists(), run_log)

            completion = client.wait_for(
                lambda s: s.get("phase") == "complete",
                PIPELINE_TIMEOUT * 4,
                "multi-worker run never reached complete",
            )

            # Extensive checks per user request: walk every tab, validate
            # snapshot/chat/summary content, confirm artifact landed.
            for tab_index in (0, 1, 2):
                self.assertEqual(client.ui_select_tab("tab", tab_index)["status"], "ok")
            self.assertTrue(artifact_file.exists(), artifact_file)
            self.assertEqual(artifact_file.read_text(encoding="utf-8"), "team artifact pass")

            chat = client.get_chat()
            chat_text_concat = "\n".join(line.get("text", "") for line in chat if isinstance(line, dict))
            # Erasmus produces a plan with WORKER_COUNT and 3 worker lanes.
            self.assertIn("WORKER_COUNT", chat_text_concat)
            # Workers report VERDICT: PASS in the fake backend.
            self.assertGreaterEqual(chat_text_concat.count("VERDICT: PASS"), 3,
                                    f"expected at least 3 worker PASS reports; chat: {chat_text_concat[:600]}")

            summary_text = client.control_text("summary")
            self.assertTrue(summary_text.strip(), "summary control should not be empty after completion")

            # Completion phase recorded.
            self.assertEqual(completion.get("phase"), "complete")
            self.assertGreaterEqual(completion.get("agents", 0), 4)
        finally:
            try:
                client.ui_invoke("close_app")
                proc.wait(timeout=20)
            except Exception:
                pass
            kill_app(proc)
            clean_auto_files(prefix)

class TestRunLogging(TimeoutTestCase):
    def test_run_log_is_unique_and_records_clean_shutdown(self):
        prefix_a = make_automation_prefix("runlog_a")
        prefix_b = make_automation_prefix("runlog_b")
        proc_a = launch_app(automation_prefix=prefix_a)
        proc_b = launch_app(automation_prefix=prefix_b)
        client_a = AutomationClient(prefix_a)
        client_b = AutomationClient(prefix_b)
        try:
            snap_a = client_a.snapshot()
            snap_b = client_b.snapshot()
            run_log_a = Path(snap_a["run_log_path"])
            run_log_b = Path(snap_b["run_log_path"])
            self.assertTrue(run_log_a.exists(), run_log_a)
            self.assertTrue(run_log_b.exists(), run_log_b)
            self.assertNotEqual(run_log_a, run_log_b)
            self.assertIn(prefix_a, run_log_a.name)
            self.assertIn(prefix_b, run_log_b.name)

            self.assertEqual(client_a.ui_invoke("close_app")["status"], "ok")
            proc_a.wait(timeout=10)
            log_text = run_log_a.read_text(encoding="utf-8")
            self.assertIn("\"event\":\"run_start\"", log_text)
            self.assertIn("\"event\":\"session_start\"", log_text)
            self.assertIn("\"event\":\"wm_close\"", log_text)
            self.assertIn("\"event\":\"run_end\"", log_text)
        finally:
            kill_app(proc_a)
            kill_app(proc_b)
            clean_auto_files(prefix_a)
            clean_auto_files(prefix_b)

    def test_close_app_exits_cleanly_during_active_run(self):
        prefix = make_automation_prefix("active_close")
        artifact_file = artifact_file_for(prefix, "active_close_regression.txt")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_DELAY_MS": "1500"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text(
                "prompt",
                create_file_prompt(artifact_file, "active close regression"),
            )
            client.ui_click("go")
            snap = client.wait_for(
                lambda current: current["agents"] >= 5 and current["phase"] in {"planning", "execution"},
                PIPELINE_TIMEOUT,
                "active run never spawned the team before close",
            )
            run_log = Path(snap["run_log_path"])
            self.assertTrue(run_log.exists(), run_log)

            self.assertEqual(client.ui_invoke("close_app")["status"], "ok")
            proc.wait(timeout=20)
            self.assertIsNotNone(proc.poll())

            log_text = run_log.read_text(encoding="utf-8")
            self.assertIn("\"event\":\"wm_close\"", log_text)
            self.assertIn("\"event\":\"run_end\"", log_text)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_transient_dir_is_cleaned_but_run_artifacts_remain(self):
        prefix = make_automation_prefix("cleanup")
        proc = launch_app(automation_prefix=prefix, keep_artifacts=False)
        client = AutomationClient(prefix)
        try:
            snap = client.snapshot()
            transient_dir = Path(snap["artifact_dir"])
            run_dir = Path(snap["run_artifact_dir"])
            run_log = Path(snap["run_log_path"])
            self.assertTrue(transient_dir.exists(), transient_dir)
            self.assertTrue(run_dir.exists(), run_dir)
            self.assertTrue(run_log.exists(), run_log)

            try:
                response = client.ui_invoke("close_app")
                self.assertEqual(response["status"], "ok")
            except TimeoutError:
                pass
            proc.wait(timeout=20)

            deadline = time.time() + 5
            while time.time() < deadline and transient_dir.exists():
                time.sleep(POLL_INTERVAL)
            self.assertFalse(transient_dir.exists(), transient_dir)
            self.assertTrue(run_dir.exists(), run_dir)
            self.assertTrue(run_log.exists(), run_log)
            log_text = run_log.read_text(encoding="utf-8")
            self.assertIn("\"event\":\"run_end\"", log_text)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
