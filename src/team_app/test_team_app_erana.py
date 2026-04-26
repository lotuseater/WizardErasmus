"""Erana commentary scenarios for Wizard Erasmus Team App UI automation."""

from __future__ import annotations

from test_team_app import (
    AutomationClient,
    PIPELINE_TIMEOUT,
    TimeoutTestCase,
    artifact_file_for,
    clean_auto_files,
    configure_fake_backend,
    create_file_prompt,
    kill_app,
    launch_app,
    make_automation_prefix,
    read_jsonl,
    run_artifact_dir_for,
    scratch_file_for,
)


class TestEranaCommentary(TimeoutTestCase):
    def test_erana_warmup_is_started_early_and_reaches_erasmus_revisions(self):
        prefix = make_automation_prefix("erana_warmup_revision")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        artifact_file = artifact_file_for(prefix, "erana_warmup.txt")
        if state_file.exists():
            state_file.unlink()
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(state_file),
                "WIZARD_FAKE_AGENT_PLAN_REVISE_ONCE": "1",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", create_file_prompt(artifact_file, "Erana warmup pass"))
            client.ui_click("go")
            client.wait_for_chat_text("Erana suggestion:", PIPELINE_TIMEOUT)
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("PASS", summary)

            gemini_entries = read_jsonl(run_artifact_dir_for(prefix) / "fake_gemini_capture.jsonl")
            self.assertTrue(
                any("Initial task warm-up before Erasmus plans" in entry.get("prompt", "") for entry in gemini_entries),
                gemini_entries,
            )

            agent_entries = read_jsonl(run_artifact_dir_for(prefix) / "fake_agent_capture.jsonl")
            revise_prompts = [
                entry for entry in agent_entries
                if "Fenrus reviewed your plan and requested revisions." in entry.get("prompt", "")
            ]
            self.assertTrue(revise_prompts, agent_entries)
            self.assertTrue(
                any("Optional Erana advisory:" in entry.get("prompt", "") for entry in revise_prompts),
                revise_prompts,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if state_file.exists():
                state_file.unlink()

    def test_erana_comments_on_plans_without_blocking_execution(self):
        prefix = make_automation_prefix("erana_comment")
        artifact_file = artifact_file_for(prefix, "erana_comment.txt")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", create_file_prompt(artifact_file, "Erana pass"))
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["agents"] >= 6 and snap["active_provider_by_agent"].get("Erana") == "gemini",
                PIPELINE_TIMEOUT,
                "Erana did not appear in the full team",
            )
            chat = client.wait_for_chat_text("Erana suggestion:", PIPELINE_TIMEOUT)
            self.assertTrue(any(line.get("sender") == "Erana" for line in chat))
            transcript = client.wait_for_terminal("Erana", "Erana suggestion:", PIPELINE_TIMEOUT)
            self.assertIn("Erana suggestion:", transcript)
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("PASS", summary)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_erana_advice_is_forwarded_into_subworker_execution_prompts(self):
        prefix = make_automation_prefix("erana_subworker_prompt")
        artifact_file = artifact_file_for(prefix, "erana_subworker_prompt.txt")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_DELAY_MS": "150",
                "WIZARD_FAKE_GEMINI_DELAY_MS": "0",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", create_file_prompt(artifact_file, "Erana subworker prompt pass"))
            client.ui_click("go")
            client.wait_for_chat_text("Erana suggestion:", PIPELINE_TIMEOUT)
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("PASS", summary)

            agent_entries = read_jsonl(run_artifact_dir_for(prefix) / "fake_agent_capture.jsonl")
            subworker_prompts = [
                entry for entry in agent_entries
                if "execute your subtask directly in the target project" in entry.get("prompt", "").lower()
            ]
            self.assertTrue(subworker_prompts, agent_entries)
            self.assertTrue(
                any("Optional Erana advisory:" in entry.get("prompt", "") for entry in subworker_prompts),
                subworker_prompts,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_erana_comments_when_subworker_results_enter_worker_review(self):
        prefix = make_automation_prefix("erana_subworker_review")
        artifact_file = artifact_file_for(prefix, "erana_subworker_review.txt")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", create_file_prompt(artifact_file, "Erana review pass"))
            client.ui_click("go")
            chat = client.wait_for_chat_text("completed result under worker review", PIPELINE_TIMEOUT)
            self.assertTrue(
                any(
                    line.get("sender") == "Erana"
                    and "completed result under worker review" in line.get("text", "")
                    for line in chat
                )
            )
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("PASS", summary)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_erana_unavailable_does_not_block_the_run(self):
        prefix = make_automation_prefix("erana_unavailable")
        artifact_file = artifact_file_for(prefix, "erana_unavailable.txt")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_GEMINI_UNAVAILABLE": "1"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            client.ui_set_text("prompt", create_file_prompt(artifact_file, "Erana unavailable pass"))
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["agents"] >= 3,
                PIPELINE_TIMEOUT,
                "Erana agent did not appear",
            )
            client.wait_for(
                lambda snap: snap["agent_status_by_agent"].get("Erana") in {"waiting", "commenting"},
                PIPELINE_TIMEOUT,
                "Erana did not remain retryable after Gemini was unavailable",
            )
            chat = client.wait_for_chat_text("Gemini unavailable:", PIPELINE_TIMEOUT)
            self.assertTrue(any(line.get("sender") == "Erana" for line in chat))
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("PASS", summary)
            snap = client.snapshot()
            self.assertIn(snap["agent_status_by_agent"]["Erana"], {"waiting", "commenting"})
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_erana_suggestions_can_be_adopted_or_deferred_by_agents(self):
        prefix = make_automation_prefix("erana_adoption")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        capture_path = run_artifact_dir_for(prefix) / "fake_agent_capture.jsonl"
        artifact_file = artifact_file_for(prefix, "erana_adoption.txt")
        if state_file.exists():
            state_file.unlink()
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(capture_path),
                "WIZARD_FAKE_AGENT_ERANA_ERASMUS_BEHAVIOR": "adopt",
                "WIZARD_FAKE_AGENT_ERANA_WORKER_BEHAVIOR": "defer",
                "WIZARD_FAKE_AGENT_ERANA_SUBWORKER_BEHAVIOR": "adopt",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", create_file_prompt(artifact_file, "Erana adoption pass"))
            client.ui_click("go")
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("PASS", summary)

            entries = read_jsonl(capture_path)
            erasmus_adoption = [
                entry for entry in entries
                if "you are wizard erasmus" in entry.get("prompt", "").lower()
                and "Applied Erana suggestion:" in entry.get("response", "")
            ]
            worker_defer = [
                entry for entry in entries
                if "you are worker-" in entry.get("prompt", "").lower()
                and "Deferred Erana suggestion" in entry.get("response", "")
            ]
            subworker_adoption = [
                entry for entry in entries
                if "-subworker-" in entry.get("prompt", "").lower()
                and "Applied Erana suggestion:" in entry.get("response", "")
            ]
            self.assertTrue(erasmus_adoption, entries)
            self.assertTrue(worker_defer, entries)
            self.assertTrue(subworker_adoption, entries)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if state_file.exists():
                state_file.unlink()
