from test_team_app_support import *

class TestRecentRestoreSessions(TimeoutTestCase):
    def test_recent_sessions_list_uses_saved_title_and_restore_latest(self):
        source_prefix = make_automation_prefix("recent_src")
        restore_prefix = make_automation_prefix("recent_dst")
        reset_shared_recent_index()
        proc_source = launch_app(automation_prefix=source_prefix)
        client_source = AutomationClient(source_prefix)
        prompt = "Please review the AppleHedgehog repo and improve recently updated talks ordering."
        try:
            configure_fake_backend(client_source)
            client_source.ui_set_text("prompt", prompt)
            client_source.ui_click("go")
            snap = client_source.wait_for(
                lambda current: current["phase"] == "complete",
                PIPELINE_TIMEOUT,
                "source run never completed",
            )
            source_title = snap["session_title"]
            self.assertTrue(source_title)
            self.assertIn("AppleHedgehog", source_title)
            self.assertEqual(client_source.ui_invoke("close_app")["status"], "ok")
            proc_source.wait(timeout=10)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            snap = client_restore.snapshot()
            self.assertGreaterEqual(len(snap["recent_restore_sessions"]), 1)
            matching = [entry for entry in snap["recent_restore_sessions"] if entry["session_title"] == source_title]
            self.assertTrue(matching)
            self.assertEqual(matching[0]["shutdown_state"], "clean")
            self.assertEqual(client_restore.ui_invoke("restore_latest_session")["status"], "ok")
            restored = client_restore.wait_for(
                lambda current: current["session_title"] == source_title and current["phase"] == "complete",
                SHORT_TIMEOUT,
                "recent restore did not load the saved session",
            )
            self.assertIn(source_title, restored["window_title"])
            self.assertIn("VERDICT: PASS", client_restore.wait_for_summary("VERDICT: PASS", SHORT_TIMEOUT))
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)

    def test_restoring_session_does_not_duplicate_recent_entry(self):
        source_prefix = make_automation_prefix("recent_dup_src")
        restore_prefix = make_automation_prefix("recent_dup_dst")
        reset_shared_recent_index()
        proc_source = launch_app(automation_prefix=source_prefix)
        client_source = AutomationClient(source_prefix)
        prompt = "Please review the AutoEarn repo and produce a concise restoration duplicate regression note."
        try:
            configure_fake_backend(client_source)
            client_source.ui_set_text("prompt", prompt)
            client_source.ui_click("go")
            snap = client_source.wait_for(
                lambda current: current["phase"] == "complete",
                PIPELINE_TIMEOUT,
                "source run never completed",
            )
            source_title = snap["session_title"]
            self.assertTrue(source_title)
            self.assertEqual(client_source.ui_invoke("close_app")["status"], "ok")
            proc_source.wait(timeout=10)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(automation_prefix=restore_prefix)
        client_restore = AutomationClient(restore_prefix)
        try:
            initial = client_restore.wait_for(
                lambda current: any(entry["session_title"] == source_title for entry in current["recent_restore_sessions"]),
                SHORT_TIMEOUT,
                "source session never appeared in the recent session index before restore",
            )
            matching_initial = [entry for entry in initial["recent_restore_sessions"] if entry["session_title"] == source_title]
            self.assertEqual(len(matching_initial), 1, initial["recent_restore_sessions"])
            original_session_id = matching_initial[0]["session_id"]
            self.assertEqual(matching_initial[0]["session_id_display"], original_session_id.split("_")[-3])
            self.assertEqual(matching_initial[0]["shutdown_state"], "clean")

            self.assertEqual(client_restore.ui_invoke("restore_latest_session")["status"], "ok")
            restored = client_restore.wait_for(
                lambda current: current["session_title"] == source_title and current["phase"] == "complete",
                SHORT_TIMEOUT,
                "restored run did not complete",
            )
            self.assertEqual(restored["session_id_display"], restored["session_id"].split("_")[-3])
            self.assertIn(f"#{restored['session_id_display']}", restored["window_title"])
            matching_restored = [entry for entry in restored["recent_restore_sessions"] if entry["session_id"] == original_session_id]
            self.assertEqual(len(matching_restored), 1, restored["recent_restore_sessions"])
            self.assertEqual(matching_restored[0]["session_title"], source_title)
            self.assertEqual(matching_restored[0]["session_id_display"], original_session_id.split("_")[-3])
            self.assertEqual(matching_restored[0]["shutdown_state"], "running")
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)

class TestAbruptSessionDiscovery(TimeoutTestCase):
    def test_abruptly_terminated_session_still_appears_in_recent_restore_list(self):
        source_prefix = make_automation_prefix("abrupt_src")
        restore_prefix = make_automation_prefix("abrupt_dst")
        reset_shared_recent_index()
        proc_source = launch_app(automation_prefix=source_prefix)
        client_source = AutomationClient(source_prefix)
        try:
            configure_fake_backend(client_source)
            client_source.ui_set_text("prompt", "Detached abrupt-close recoverability check for Team App")
            client_source.ui_click("go")
            snap = client_source.wait_for(
                lambda current: current["agents"] >= 6 and current["phase"] in {"planning", "execution"},
                PIPELINE_TIMEOUT,
                "source run never entered an active phase",
            )
            source_title = snap["session_title"]
            restore_state_path = Path(snap["restore_state_path"])
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not restore_state_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(restore_state_path.exists(), restore_state_path)

            kill_app(proc_source)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(automation_prefix=restore_prefix)
        client_restore = AutomationClient(restore_prefix)
        try:
            snap = client_restore.wait_for(
                lambda current: any(
                    entry["session_title"] == source_title
                    for entry in current.get("recent_restore_sessions", [])
                ),
                SHORT_TIMEOUT,
                "abruptly terminated session never appeared in discovered recent sessions",
            )
            matching = [
                entry for entry in snap.get("recent_restore_sessions", [])
                if entry["session_title"] == source_title
            ]
            self.assertTrue(matching)
            self.assertEqual(matching[0]["shutdown_state"], "abrupt")
            self.assertNotEqual(matching[0]["state_path"], str(restore_state_path))
            self.assertTrue(Path(matching[0]["state_path"]).exists())
            self.assertEqual(client_restore.ui_invoke("restore_latest_session")["status"], "ok")
            restored = client_restore.wait_for(
                lambda current: current["session_title"] == source_title,
                SHORT_TIMEOUT,
                "restore_latest_session did not load the discovered abrupt session",
            )
            self.assertEqual(restored["session_title"], source_title)
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
