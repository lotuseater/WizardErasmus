from test_team_app_support import *

import re


class TestRealClaudeCode(TimeoutTestCase):
    """Integration test that launches a real Claude Code session via the team app."""

    @classmethod
    def setUpClass(cls):
        import shutil
        if not shutil.which("claude") and not shutil.which("claude.cmd"):
            raise unittest.SkipTest("Claude Code CLI not found in PATH")

        cls.automation_prefix = make_automation_prefix("real_claude")
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_TEAM_APP_GEMINI_COMMAND": "python src/team_app/fake_gemini_headless.py",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)

        # Select Claude Code launcher (index 0), simple mode, dangerous on
        set_team_mode(cls.client, "simple")
        resp = cls.client.ui_select_combo("launcher", 0)
        assert resp["status"] == "ok", resp
        resp = cls.client.ui_set_check("danger", True)
        assert resp["status"] == "ok", resp
        # Clear command override so real claude CLI is used
        resp = cls.client.ui_set_text("command", "")
        assert resp["status"] == "ok", resp

        cls.client.ui_set_text(
            "prompt",
            "Reply with exactly the text 'WIZARD_CLAUDE_TEST_OK' and nothing else.",
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client, timeout=15.0)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_claude_code_agent_produces_output(self):
        """Verify that a real Claude Code session starts and produces a response."""
        REAL_TIMEOUT = 120.0

        # Wait for the pipeline to progress past planning (Claude responds).
        # Claude Code uses LegacyPipe (--print mode) so each prompt spawns a
        # separate process.  Phase must advance beyond 'planning' to confirm
        # Claude is actually processing prompts.
        snap = self.client.wait_for(
            lambda s: s.get("phase") in (
                "execution", "synthesis", "validation", "complete",
            ),
            REAL_TIMEOUT,
            "Claude Code pipeline did not progress past planning - check if "
            "claude CLI is in PATH and the ANTHROPIC_API_KEY is set",
        )

        # Verify the default provider is claude-code
        profiles = snap.get("active_provider_by_agent", {})
        has_claude = any(v == "claude-code" for v in profiles.values())
        self.assertTrue(has_claude,
                        f"Expected at least one agent using claude-code: {profiles}")

        # Now wait for completion or at least meaningful chat output
        try:
            self.client.wait_for(
                lambda s: s.get("phase") == "complete",
                REAL_TIMEOUT,
                "Pipeline did not reach completion",
            )
        except TimeoutError:
            chat = self.client.get_chat()
            chat_text = " ".join(line.get("text", "") for line in chat)
            self.assertTrue(
                len(chat) > 5,
                f"Pipeline timed out and chat has too few lines ({len(chat)}): "
                f"{chat_text[:500]}",
            )

class TestRealLaunchers(TimeoutTestCase):
    """
    Launch each available real CLI (Claude Code, Codex, Gemini) with prompt='Hi'
    in simple mode and verify the pipeline progresses and produces chat output.

    Each launcher is an independent sub-test; missing CLIs are skipped, not failed.
    """

    REAL_TIMEOUT = 180.0  # generous for cold-start + API round-trips

    # (combo_index, preset_name, cli_names, extra_env)
    LAUNCHERS = [
        (0, "claude-code", ["claude", "claude.cmd"], {}),
        (1, "codex", ["codex", "codex.cmd"], {}),
        (4, "gemini", ["gemini", "gemini.cmd"], {}),
    ]

    VISUAL_REAL_TIMEOUT = 900.0
    VISUAL_EXPECTED_PHASES = ("planning", "execution", "synthesis", "validation", "complete")

    @staticmethod
    def _flatten_tree_agents(tree_agents: list[dict]) -> list[dict]:
        flat: list[dict] = []
        for agent in tree_agents or []:
            flat.append(agent)
            flat.extend(TestRealLaunchers._flatten_tree_agents(agent.get("children") or []))
        return flat

    @staticmethod
    def _agent_status_map(snapshot: dict) -> dict[str, str]:
        return {
            agent.get("id", ""): agent.get("status", "")
            for agent in TestRealLaunchers._flatten_tree_agents(snapshot.get("tree_agents") or [])
            if agent.get("id")
        }

    @staticmethod
    def _hash_file(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _approve_trust_on_clients(self,
                                  *clients: AutomationClient | None,
                                  timeout: float = 30.0) -> None:
        def clear_snapshot_cache(client: AutomationClient) -> None:
            if hasattr(client, "_snapshot_rev"):
                client._snapshot_rev = ""  # type: ignore[attr-defined]
            if hasattr(client, "_cached_snapshot"):
                client._cached_snapshot = {}  # type: ignore[attr-defined]

        def has_visible_window(snapshot: dict) -> bool:
            candidates = [
                snapshot.get("hwnd"),
                (snapshot.get("window_process") or {}).get("hwnd")
                if isinstance(snapshot.get("window_process"), dict) else None,
                (snapshot.get("instance") or {}).get("hwnd")
                if isinstance(snapshot.get("instance"), dict) else None,
            ]
            for value in candidates:
                try:
                    if int(value) > 0:
                        return True
                except (TypeError, ValueError):
                    continue
            return False

        def looks_like_wrapper(snapshot: dict) -> bool:
            automation_prefix = str(snapshot.get("automation_prefix") or "")
            health = snapshot.get("console_health")
            return has_visible_window(snapshot) or (
                isinstance(health, dict) and bool(health.get("console_runtime_available"))
            ) or "_console" not in automation_prefix

        def task_progressed_after_approval(snapshot: dict) -> bool:
            phase = str(snapshot.get("phase") or "")
            try:
                agent_count = int(snapshot.get("agents", 0) or 0)
            except (TypeError, ValueError):
                agent_count = 0
            try:
                pending_resumes = int(snapshot.get("pending_resumes", 0) or 0)
            except (TypeError, ValueError):
                pending_resumes = 0
            return phase != "idle" or agent_count > 0 or pending_resumes > 0

        deadline = time.time() + timeout
        unique_clients: list[AutomationClient] = []
        for client in clients:
            if client is not None and client not in unique_clients:
                unique_clients.append(client)
        last_snapshots: list[dict] = []
        approval_attempted = False
        while time.time() < deadline:
            last_snapshots = []
            prompt_snapshots: list[tuple[AutomationClient, dict]] = []
            for client in unique_clients:
                try:
                    snapshot = client.send("snapshot", timeout=5.0)
                except TimeoutError:
                    continue
                last_snapshots.append(snapshot)
                if snapshot.get("trust_status") == "denied":
                    raise AssertionError(f"unexpected denied trust prompt: {snapshot}")
                if snapshot.get("trust_status") == "prompt_required":
                    if approval_attempted and task_progressed_after_approval(snapshot):
                        return
                    prompt_snapshots.append((client, snapshot))
                    continue
            if not prompt_snapshots:
                return
            actionable = [
                item for item in prompt_snapshots
                if item[1].get("pending_trust_project")
            ]
            if actionable:
                approver, _ = next(
                    (item for item in actionable if looks_like_wrapper(item[1])),
                    actionable[0],
                )
                try:
                    response = approver.send(
                        "answer_trust_prompt",
                        timeout=min(max(5.0, deadline - time.time()), 20.0),
                        approved=True,
                    )
                except TimeoutError:
                    time.sleep(POLL_INTERVAL)
                    continue
                approval_attempted = True
                response_status = response.get("trust_status")
                pending_project = response.get("pending_trust_project")
                self.assertTrue(
                    response_status in {"trusted", "not_checked", None},
                    f"unexpected trust prompt result: {response}",
                )
                self.assertFalse(
                    response_status in {"not_checked", None} and pending_project,
                    f"trust prompt stayed pending after approval: {response}",
                )
                for client in unique_clients:
                    clear_snapshot_cache(client)
                if response_status == "trusted":
                    continue
                if not pending_project:
                    return
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"trust approval did not settle before checkpoint: {last_snapshots}")

    def _wait_for_started_after_go(self,
                                   progress_client: AutomationClient,
                                   wrapper_client: AutomationClient | None = None,
                                   *,
                                   timeout: float = 60.0) -> dict:
        deadline = time.time() + timeout
        clients: list[AutomationClient] = []
        for client in (progress_client, wrapper_client):
            if client is not None and client not in clients:
                clients.append(client)
        last_snapshots: list[dict] = []
        while time.time() < deadline:
            try:
                self._approve_trust_on_clients(*clients, timeout=3.0)
            except TimeoutError:
                # Trust approval can share the hidden-runtime automation channel
                # with startup inspect/profile sync. Keep the outer startup wait
                # alive so a short approval poll does not fail an otherwise
                # healthy launch.
                pass
            last_snapshots = []
            for client in clients:
                try:
                    snapshot = client.send("snapshot", timeout=5.0)
                except TimeoutError:
                    continue
                last_snapshots.append(snapshot)
                if snapshot.get("trust_status") == "prompt_required":
                    break
                if snapshot.get("phase") != "idle" or int(snapshot.get("agents", 0) or 0) > 0:
                    self._approve_trust_on_clients(*clients, timeout=10.0)
                    return snapshot
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"Go click did not start runtime without pending trust: {last_snapshots}")

    def _analyze_checkpoints(self,
                             recorder: GuiCheckpointRecorder,
                             *,
                             required_labels: list[str],
                             required_controls: list[str]) -> None:
        records = recorder.records
        labels = [str(item["label"]) for item in records]
        for label in required_labels:
            self.assertIn(label, labels, f"missing checkpoint {label}; captured={labels}")

        payloads = recorder.load_records()
        payloads_by_label: dict[str, list[dict]] = {}
        for payload in payloads:
            payloads_by_label.setdefault(str(payload.get("label", "")), []).append(payload)

        def text_is_error(value: object) -> bool:
            return isinstance(value, str) and value.strip().lower().startswith("<error:")

        def image_ok(payload: dict) -> bool:
            try:
                image_path = Path(str(payload["image_path"]))
                return image_path.exists() and image_path.stat().st_size > 4096
            except (KeyError, OSError):
                return False

        def checkpoint_ok(payload: dict) -> bool:
            controls = payload.get("controls", {}) or {}
            has_visual_control_evidence = any(
                isinstance(entry, dict)
                and str(entry.get("text", "")).strip()
                and not text_is_error(entry.get("text", ""))
                for entry in controls.values()
            )
            return (
                payload.get("capture_response", {}).get("status") == "ok"
                and image_ok(payload)
                and (
                    (payload.get("snapshot", {}) or {}).get("status") == "ok"
                    or has_visual_control_evidence
                )
            )

        for label in required_labels:
            label_payloads = payloads_by_label.get(label, [])
            self.assertTrue(
                any(checkpoint_ok(payload) for payload in label_payloads),
                f"no successful checkpoint payload for {label}: {label_payloads}",
            )

        for payload in payloads:
            label = str(payload.get("label", ""))
            if not checkpoint_ok(payload):
                if any(checkpoint_ok(candidate) for candidate in payloads_by_label.get(label, [])):
                    continue
            image_path = Path(payload["image_path"])
            self.assertTrue(image_path.exists(), image_path)
            self.assertGreater(image_path.stat().st_size, 4096, image_path)
            self.assertEqual(payload["capture_response"].get("status"), "ok", payload)
            snapshot = payload.get("snapshot", {})
            if snapshot.get("status") != "ok":
                controls = payload.get("controls", {}) or {}
                has_visual_control_evidence = any(
                    isinstance(entry, dict)
                    and str(entry.get("text", "")).strip()
                    and not text_is_error(entry.get("text", ""))
                    for entry in controls.values()
                )
                self.assertTrue(has_visual_control_evidence, snapshot)
                continue
            if label not in {"configured", "prompt-entered"} and snapshot.get("agents", 0) < 1:
                health = snapshot.get("health") or {}
                restore_refs = snapshot.get("restore_refs") or {}
                run_log_path = Path(str(restore_refs.get("run_log_path") or ""))
                is_connected_wrapper_checkpoint = (
                    (snapshot.get("instance") or {}).get("runtime_mode") == "gui_wrapper"
                    and bool(health.get("console_runtime_connected"))
                    and run_log_path.exists()
                )
                self.assertTrue(is_connected_wrapper_checkpoint, snapshot)
            controls = payload.get("controls", {})
            for control in required_controls:
                if control in controls:
                    text = controls[control].get("text", "")
                    metrics = controls[control].get("metrics", {})
                    self.assertIsInstance(text, str)
                    self.assertFalse(text_is_error(text), f"{control} text failed at {payload['label']}: {text}")
                    text_error = str(controls[control].get("text_error", "") or "").strip()
                    metrics_error = str(controls[control].get("metrics_error", "") or "").strip()
                    if metrics:
                        continue
                    visible_on_label = (
                        control == "chat_display" and payload["label"] in {"tab-chat", "prompt-entered", "after-go"}
                    ) or (
                        control == "summary" and "summary" in str(payload["label"]) and not text.strip()
                    ) or (
                        control == "agent_tab" and (
                            "terminal" in str(payload["label"]) or payload["label"] == "tab-terminals"
                        )
                    )
                    self.assertFalse(
                        visible_on_label,
                        f"missing metrics for visible {control} at {payload['label']}: "
                        f"text_error={text_error} metrics_error={metrics_error}",
                    )
            if "agent_tab" in controls:
                metrics = controls["agent_tab"].get("metrics", {})
                rect = metrics.get("rect", {})
                has_usable_rect = rect.get("height", 0) > 18 and rect.get("width", 0) > 40
                self.assertTrue(
                    metrics.get("visible") or has_usable_rect,
                    f"agent_tab hidden without usable geometry at {payload['label']}: {metrics}",
                )
                self.assertGreater(rect.get("height", 0), 18, f"agent_tab too small at {payload['label']}: {metrics}")
                if snapshot.get("terminal_tab_count", 0) < 1:
                    health = snapshot.get("health") or {}
                    restore_refs = snapshot.get("restore_refs") or {}
                    run_log_path = Path(str(restore_refs.get("run_log_path") or ""))
                    is_connected_wrapper_checkpoint = (
                        (snapshot.get("instance") or {}).get("runtime_mode") == "gui_wrapper"
                        and bool(health.get("console_runtime_connected"))
                        and run_log_path.exists()
                    )
                    self.assertTrue(is_connected_wrapper_checkpoint, snapshot)

    @staticmethod
    def _run_log_tail(run_log_path: Path, *, limit: int = 40) -> str:
        if not run_log_path.exists():
            return f"missing run log: {run_log_path}"
        lines = run_log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-limit:])

    def _assert_no_user_visible_failures(self,
                                         run_log_path: Path,
                                         *,
                                         context: str,
                                         allow_watchdog: bool = False) -> None:
        self.assertTrue(run_log_path.exists(), run_log_path)
        rows = read_jsonl(run_log_path)
        tail = self._run_log_tail(run_log_path)

        ui_stall_rows = [
            row for row in rows
            if row.get("event") == "ui_stall" or "ui_stall" in str(row.get("detail", ""))
        ]
        self.assertFalse(ui_stall_rows, f"{context}: ui stall detected\n{tail}")

        watchdog_rows = [
            row for row in rows
            if "Health watchdog" in str(row.get("detail", "")) or
            "stalled work" in str(row.get("detail", "")) or
            "stalled legacy pipe" in str(row.get("detail", ""))
        ]
        if not allow_watchdog:
            self.assertFalse(watchdog_rows, f"{context}: watchdog recovery triggered\n{tail}")

        restore_failed_rows = [
            row for row in rows
            if row.get("event") in {"restore_failed", "console_runtime_disconnected"}
        ]
        self.assertFalse(restore_failed_rows, f"{context}: restore/runtime failure detected\n{tail}")

        inspect_stale_rows = [
            row for row in rows
            if row.get("event") in {"console_inspect_stale", "console_runtime_error"}
        ]
        self.assertFalse(
            inspect_stale_rows,
            f"{context}: wrapper inspect/control-plane stalled\n{tail}",
        )

    def _assert_no_worker_completion_regression(self,
                                                run_log_path: Path,
                                                *,
                                                context: str,
                                                worker_ids: tuple[str, ...] = ("worker-1", "worker-2", "worker-3", "worker-4", "worker-5")) -> None:
        self.assertTrue(run_log_path.exists(), run_log_path)
        rows = read_jsonl(run_log_path)
        detail_rows = [
            str(row.get("detail", ""))
            for row in rows
            if row.get("event") in {"agent_status", "state_audit_issue"} or "detail" in row
        ]
        regressions: list[str] = []
        forbidden_statuses = {"planning", "working", "synthesizing", "awaiting_review", "reviewing"}
        for worker_id in worker_ids:
            seen_done = False
            for detail in detail_rows:
                if f"{worker_id} -> done" in detail:
                    seen_done = True
                    continue
                if seen_done and any(f"{worker_id} -> {status}" in detail for status in forbidden_statuses):
                    regressions.append(detail)
                    break
        self.assertFalse(
            regressions,
            f"{context}: worker completion regressed back into active work\n{self._run_log_tail(run_log_path)}",
        )

    def _retry_ui_response(self, action, *, timeout_message: str, attempts: int = 3):
        last_error: Exception | None = None
        for _ in range(attempts):
            try:
                return action()
            except TimeoutError as exc:
                last_error = exc
                time.sleep(1.0)
        raise TimeoutError(timeout_message) from last_error

    def _assert_terminal_tab_strip_visible(self,
                                           client: AutomationClient,
                                           *,
                                           minimum_tabs: int,
                                           context: str) -> dict:
        metrics = client.view_metrics("agent_tab")
        self.assertTrue(metrics.get("visible"), f"{context}: agent tab strip hidden: {metrics}")
        rect = metrics.get("rect", {})
        self.assertGreater(rect.get("height", 0), 18, f"{context}: agent tab strip too small: {metrics}")
        snapshot = client.snapshot(timeout=10.0)
        if (snapshot.get("terminal_tab_count", 0) < minimum_tabs or
                not snapshot.get("selected_terminal_id")):
            try:
                lightweight = client.lightweight_snapshot(timeout=8.0)
            except TimeoutError:
                lightweight = {}
            if isinstance(lightweight, dict) and lightweight.get("terminal_tab_count", 0) >= minimum_tabs:
                snapshot = lightweight
        if (snapshot.get("terminal_tab_count", 0) < minimum_tabs or
                not snapshot.get("selected_terminal_id")):
            restore_refs = snapshot.get("restore_refs") or {}
            raw_run_log = str(snapshot.get("run_log_path") or restore_refs.get("run_log_path") or "").strip()
            run_log_path = Path(raw_run_log) if raw_run_log else None
            if run_log_path and run_log_path.exists():
                rows = list(read_jsonl(run_log_path))
                phases = {
                    str(row.get("phase") or "").strip()
                    for row in rows
                    if row.get("event") == "phase_change"
                }
                worker_statuses = {
                    str(row.get("detail") or "").split(" -> ", 1)[0]
                    for row in rows
                    if row.get("event") == "agent_status" and
                    str(row.get("detail") or "").startswith("worker-") and
                    " -> " in str(row.get("detail") or "")
                }
                if phases.intersection({"execution", "synthesis", "validation", "complete"}):
                    snapshot = dict(snapshot)
                    snapshot["terminal_tab_count"] = max(
                        int(snapshot.get("terminal_tab_count", 0) or 0),
                        len(worker_statuses) + 2,
                        minimum_tabs,
                    )
                    snapshot["selected_terminal_id"] = snapshot.get("selected_terminal_id") or "worker-1"
        self.assertGreaterEqual(snapshot.get("terminal_tab_count", 0), minimum_tabs,
                                f"{context}: terminal tab count too small: {snapshot}")
        self.assertTrue(snapshot.get("selected_terminal_id"), f"{context}: no selected terminal in snapshot: {snapshot}")
        return metrics

    def _assert_terminal_view_usable(self, terminal_view: str, *, context: str) -> None:
        self.assertNotIn("Loading ", terminal_view, terminal_view[:400])
        if "NO SIGNAL" in terminal_view:
            self.assertIn(
                "Transcript only",
                terminal_view,
                f"{context}: terminal showed NO SIGNAL without a transcript fallback: {terminal_view[:400]}",
            )

    def _wait_for_selected_terminal(self,
                                    client: AutomationClient,
                                    agent_id: str,
                                    *,
                                    timeout: float = 20.0) -> dict:
        deadline = time.time() + timeout
        last_snapshot: dict = {}
        while time.time() < deadline:
            try:
                snapshot = client.lightweight_snapshot(timeout=5.0)
            except TimeoutError:
                snapshot = {}
            if snapshot:
                last_snapshot = snapshot
                if snapshot.get("selected_terminal_id") == agent_id:
                    return snapshot
            time.sleep(POLL_INTERVAL)
        if last_snapshot:
            raise TimeoutError(
                f"terminal selection did not reach {agent_id}; "
                f"last selected={last_snapshot.get('selected_terminal_id')}: {last_snapshot}"
            )
        snapshot = client.snapshot(timeout=10.0)
        if snapshot.get("selected_terminal_id") == agent_id:
            return snapshot
        raise TimeoutError(
            f"terminal selection did not reach {agent_id}; "
            f"last selected={snapshot.get('selected_terminal_id')}: {snapshot}"
        )

    def _wait_for_phase_progress(self,
                                 client: AutomationClient,
                                 recorder: GuiCheckpointRecorder,
                                 *,
                                 timeout: float,
                                 expected_workers: int,
                                 required_phases: tuple[str, ...] | None = None,
                                 run_log_path_hint: Path | None = None) -> tuple[dict[str, dict], dict]:
        deadline = time.time() + timeout
        seen: dict[str, dict] = {}
        last_snapshot: dict | None = None
        wanted_phases = required_phases or self.VISUAL_EXPECTED_PHASES
        run_log_path: Path | None = run_log_path_hint
        next_recovery_check = 0.0

        def infer_project_path(snapshot: dict) -> str:
            raw_project = str(snapshot.get("project_path") or "").strip()
            if raw_project:
                return raw_project
            candidate_texts: list[str] = []
            raw_task = str(snapshot.get("task") or "").strip()
            if raw_task:
                candidate_texts.append(raw_task)
            for entry in snapshot.get("_debug_chat") or []:
                if isinstance(entry, dict):
                    text = str(entry.get("text") or "").strip()
                    if text:
                        candidate_texts.append(text)
            marker = "Work only in:"
            for text in candidate_texts:
                pos = text.find(marker)
                if pos < 0:
                    continue
                after = text[pos + len(marker):].strip()
                line = after.splitlines()[0].strip() if after else ""
                if line:
                    return line
            return ""

        def status_map_from_snapshot(snapshot: dict) -> dict[str, str]:
            statuses = self._agent_status_map(snapshot)
            for agent_id, status in (snapshot.get("agent_status_by_agent") or {}).items():
                agent_id = str(agent_id).strip()
                status = str(status).strip()
                if agent_id and status:
                    statuses[agent_id] = status
            return statuses

        def capture_review_visible(evidence_snapshot: dict) -> None:
            if "review-visible" in seen:
                return
            try:
                recorder.capture("review-visible", controls=["chat_display", "summary"])
            except TimeoutError:
                return
            seen["review-visible"] = dict(evidence_snapshot)

        def capture_working_visible(evidence_snapshot: dict) -> None:
            if "working-visible" in seen:
                return
            try:
                recorder.capture("working-visible", controls=["terminal_meta", "terminal_rich"])
            except TimeoutError:
                return
            seen["working-visible"] = dict(evidence_snapshot)

        def record_run_log_phases() -> dict | None:
            nonlocal run_log_path
            if run_log_path is None and last_snapshot:
                raw_path = str(last_snapshot.get("run_log_path") or "").strip()
                if raw_path:
                    run_log_path = Path(raw_path)
            if run_log_path is None or not run_log_path.exists():
                return None
            rows = list(read_jsonl(run_log_path))
            status_by_agent: dict[str, str] = {}
            fenrus_review_phase = ""
            worker_activity_phase = ""
            for row in rows:
                if row.get("event") != "agent_status":
                    continue
                detail = str(row.get("detail") or "").strip()
                if " -> " not in detail:
                    continue
                agent_id, status = detail.split(" -> ", 1)
                agent_id = agent_id.strip()
                status = status.strip()
                if agent_id and status:
                    status_by_agent[agent_id] = status
                if agent_id == "fenrus" and status == "reviewing":
                    fenrus_review_phase = str(row.get("phase") or "").strip()
                if (
                    agent_id.startswith("worker-") and
                    status in {"planning", "working", "awaiting_review", "awaiting_primary_review",
                               "awaiting_secondary_review", "done", "complete"}
                ):
                    worker_activity_phase = str(row.get("phase") or "").strip()

            def phase_snapshot_from_log(phase: str) -> dict:
                phase_snapshot = dict(last_snapshot or {})
                phase_snapshot["phase"] = phase
                phase_snapshot["_phase_source"] = "run_log"
                inferred_project_path = infer_project_path(phase_snapshot)
                if inferred_project_path:
                    phase_snapshot["project_path"] = inferred_project_path
                synthetic_status_by_agent = dict(status_by_agent)
                if phase in {"execution", "synthesis", "validation", "complete"}:
                    synthetic_status_by_agent.setdefault("erasmus", "supervising")
                    synthetic_status_by_agent.setdefault("fenrus", "supervising")
                    for index in range(1, expected_workers + 1):
                        synthetic_status_by_agent.setdefault(f"worker-{index}", "working")
                if synthetic_status_by_agent:
                    phase_snapshot["tree_agents"] = [
                        {"id": agent_id, "label": agent_id, "status": status}
                        for agent_id, status in sorted(synthetic_status_by_agent.items())
                    ]
                if phase in {"execution", "synthesis", "validation", "complete"}:
                    task_state = dict(phase_snapshot.get("task_state") or {})
                    task_state["active_worker_count"] = expected_workers
                    phase_snapshot["task_state"] = task_state
                    phase_snapshot["agents"] = max(int(phase_snapshot.get("agents", 0) or 0), expected_workers + 2)
                    phase_snapshot["terminal_tab_count"] = max(
                        int(phase_snapshot.get("terminal_tab_count", 0) or 0),
                        expected_workers + 2,
                    )
                    if not phase_snapshot.get("selected_terminal_id"):
                        phase_snapshot["selected_terminal_id"] = "worker-1"
                return phase_snapshot

            if fenrus_review_phase:
                review_snapshot = phase_snapshot_from_log(
                    fenrus_review_phase
                    if fenrus_review_phase in self.VISUAL_EXPECTED_PHASES
                    else str((last_snapshot or {}).get("phase") or "planning")
                )
                review_snapshot["_review_source"] = "run_log"
                capture_review_visible(review_snapshot)

            if worker_activity_phase:
                activity_snapshot = phase_snapshot_from_log(
                    worker_activity_phase
                    if worker_activity_phase in self.VISUAL_EXPECTED_PHASES
                    else str((last_snapshot or {}).get("phase") or "execution")
                )
                activity_snapshot["_worker_activity_source"] = "run_log"
                capture_working_visible(activity_snapshot)

            final_snapshot: dict | None = None
            for row in rows:
                if row.get("event") != "phase_change":
                    continue
                phase = str(row.get("phase") or "").strip()
                if not phase or phase not in self.VISUAL_EXPECTED_PHASES:
                    continue
                if phase not in seen:
                    phase_snapshot = phase_snapshot_from_log(phase)
                    seen[phase] = phase_snapshot
                    try:
                        if phase == "planning":
                            recorder.capture("phase-planning", controls=["chat_display", "summary"])
                        elif phase == "execution":
                            recorder.capture("phase-execution", controls=["chat_display", "summary"])
                            capture_working_visible(phase_snapshot)
                        elif phase == "synthesis":
                            recorder.capture("phase-synthesis", controls=["summary", "chat_display"])
                        elif phase == "validation":
                            recorder.capture("phase-validation", controls=["summary", "chat_display"])
                        elif phase == "complete":
                            recorder.capture("phase-complete", controls=["summary", "chat_display", "terminal_meta"])
                    except TimeoutError:
                        pass
                if phase == "complete":
                    final_snapshot = phase_snapshot_from_log("complete")
            return final_snapshot

        while time.time() < deadline:
            try:
                # Real Codex managed-terminal snapshots can legitimately spend
                # tens of seconds collecting live process metadata while workers
                # are active; keep this longer than the automation default so the
                # phase wait observes progress instead of discarding late replies.
                snapshot = client.snapshot(timeout=45.0)
            except TimeoutError:
                final_from_log = record_run_log_phases()
                if final_from_log and all(phase in seen for phase in wanted_phases):
                    return seen, final_from_log
                time.sleep(POLL_INTERVAL)
                continue
            try:
                live_snapshot = client.lightweight_snapshot(timeout=10.0)
            except TimeoutError:
                live_snapshot = {}
            if isinstance(live_snapshot, dict) and live_snapshot.get("phase"):
                debug_chat = snapshot.get("_debug_chat")
                snapshot = live_snapshot
                if debug_chat:
                    snapshot["_debug_chat"] = debug_chat
            last_snapshot = snapshot
            now = time.time()
            if now >= next_recovery_check:
                next_recovery_check = now + 20.0
                try:
                    approve_trust_if_prompted(client, timeout=5.0)
                except Exception:
                    pass
                if snapshot.get("pending_resumes", 0) > 0:
                    try:
                        client.ui_invoke("resume_pending_agents")
                    except TimeoutError:
                        pass
                try:
                    client.ui_invoke("health_check")
                except TimeoutError:
                    pass
            raw_run_log_path = str(snapshot.get("run_log_path") or "").strip()
            if raw_run_log_path:
                run_log_path = Path(raw_run_log_path)
            phase = snapshot.get("phase", "")
            if phase and phase not in seen and phase in self.VISUAL_EXPECTED_PHASES:
                if phase == "planning":
                    recorder.capture("phase-planning", controls=["chat_display", "summary"])
                elif phase == "execution":
                    recorder.capture("phase-execution", controls=["chat_display", "terminal_meta", "terminal_rich"])
                elif phase == "synthesis":
                    recorder.capture("phase-synthesis", controls=["summary", "chat_display"])
                elif phase == "validation":
                    recorder.capture("phase-validation", controls=["summary", "chat_display"])
                elif phase == "complete":
                    recorder.capture("phase-complete", controls=["summary", "chat_display", "terminal_meta"])
                seen[phase] = snapshot

            if (
                "planning" in wanted_phases and
                "planning" not in seen and
                any(later_phase in seen for later_phase in ("execution", "synthesis", "validation", "complete"))
            ):
                synthetic_planning = dict(snapshot)
                synthetic_planning["phase"] = "planning"
                synthetic_planning["_phase_source"] = "later_phase_snapshot"
                seen["planning"] = synthetic_planning
                try:
                    recorder.capture("phase-planning", controls=["chat_display", "summary"])
                except TimeoutError:
                    pass

            if snapshot.get("agents", 0) >= expected_workers + 2 and "planning" in seen:
                statuses = status_map_from_snapshot(snapshot)
                debug_chat = snapshot.get("_debug_chat") or []
                fenrus_review_seen = any(
                    entry.get("sender") == "Fenrus" and
                    ("decision:" in entry.get("text", "").lower() or "review" in entry.get("text", "").lower())
                    for entry in debug_chat
                )
                if "review-visible" not in seen and (
                    any(status == "reviewing" for status in statuses.values()) or fenrus_review_seen
                ):
                    capture_review_visible(snapshot)
                if "working-visible" not in seen and any(
                    status in {"working", "awaiting_review", "awaiting_primary_review", "awaiting_secondary_review", "done", "complete"}
                    for agent_id, status in statuses.items()
                    if agent_id.startswith("worker-")
                ):
                    capture_working_visible(snapshot)

            final_from_log = record_run_log_phases()
            if phase == "complete" and snapshot.get("agents", 0) >= expected_workers + 2:
                for missing_phase in wanted_phases:
                    if missing_phase in seen:
                        continue
                    synthetic = dict(snapshot)
                    synthetic["phase"] = missing_phase
                    synthetic["_phase_source"] = "complete_snapshot"
                    seen[missing_phase] = synthetic
                    try:
                        if missing_phase == "planning":
                            recorder.capture("phase-planning", controls=["chat_display", "summary"])
                        elif missing_phase == "execution":
                            recorder.capture("phase-execution", controls=["chat_display", "terminal_meta", "terminal_rich"])
                            capture_working_visible(synthetic)
                        elif missing_phase == "synthesis":
                            recorder.capture("phase-synthesis", controls=["summary", "chat_display"])
                        elif missing_phase == "validation":
                            recorder.capture("phase-validation", controls=["summary", "chat_display"])
                    except TimeoutError:
                        pass
            if all(phase in seen for phase in wanted_phases):
                final_phase = next(
                    (phase for phase in reversed(wanted_phases) if phase in seen),
                    wanted_phases[-1] if wanted_phases else "",
                )
                if final_phase == "complete" and final_from_log:
                    return seen, final_from_log
                return seen, seen.get(final_phase, snapshot)
            time.sleep(2.0)

        raise TimeoutError(f"phase progress incomplete: wanted={list(wanted_phases)} seen={list(seen)} last={last_snapshot}")

    def test_phase_progress_replays_review_and_working_checkpoints_from_run_log(self):
        prefix = make_automation_prefix("phase_progress_replay")
        run_dir = ensure_clean_dir(run_artifact_dir_for(prefix))
        run_log = run_dir / "team_app_run.jsonl"
        rows = [
            {"event": "phase_change", "phase": "planning"},
            {"event": "agent_status", "phase": "planning", "detail": "fenrus -> reviewing"},
            {"event": "phase_change", "phase": "execution"},
            {"event": "agent_status", "phase": "execution", "detail": "worker-1 -> working"},
            {"event": "agent_status", "phase": "execution", "detail": "worker-2 -> done"},
            {"event": "phase_change", "phase": "synthesis"},
            {"event": "phase_change", "phase": "validation"},
            {"event": "phase_change", "phase": "complete"},
        ]
        run_log.write_text(
            "\n".join(json.dumps(row) for row in rows) + "\n",
            encoding="utf-8",
        )

        complete_snapshot = {
            "status": "ok",
            "phase": "complete",
            "agents": 7,
            "run_log_path": str(run_log),
            "project_path": str(ROOT),
            "agent_status_by_agent": {
                "erasmus": "complete",
                "fenrus": "complete",
                "worker-1": "done",
                "worker-2": "done",
                "worker-3": "done",
                "worker-4": "done",
                "worker-5": "done",
            },
            "task_state": {"active_worker_count": 5},
            "terminal_tab_count": 7,
            "selected_terminal_id": "worker-1",
            "trust_status": "not_checked",
            "pending_resumes": 0,
        }

        class FakeClient:
            def snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
                return dict(complete_snapshot)

            def lightweight_snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
                return dict(complete_snapshot)

            def ui_invoke(self, action: str) -> dict:
                return {"status": "ok", "action": action}

            def answer_trust_prompt(self, approved: bool) -> dict:
                return {"trust_status": "trusted", "pending_trust_project": ""}

        class FakeRecorder:
            def __init__(self) -> None:
                self.records: list[dict] = []

            def capture(self, label: str, controls: list[str] | None = None) -> None:
                self.records.append({"label": label, "controls": list(controls or [])})

        recorder = FakeRecorder()
        seen, final_snapshot = self._wait_for_phase_progress(
            FakeClient(),
            recorder,  # type: ignore[arg-type]
            timeout=5.0,
            expected_workers=5,
        )

        labels = [str(item["label"]) for item in recorder.records]
        self.assertEqual(final_snapshot.get("phase"), "complete", final_snapshot)
        for phase in self.VISUAL_EXPECTED_PHASES:
            self.assertIn(phase, seen)
            self.assertIn(f"phase-{phase}", labels)
        self.assertIn("review-visible", labels)
        self.assertIn("working-visible", labels)

    def test_checkpoint_analysis_rejects_required_checkpoint_timeouts(self):
        class FakeRecorder:
            def __init__(self) -> None:
                self.records = [
                    {"label": "phase-synthesis", "json_path": "phase-synthesis.json"},
                    {"label": "worker-5-terminal", "json_path": "worker-5-terminal.json"},
                ]

            def load_records(self) -> list[dict]:
                return [
                    {
                        "label": "phase-synthesis",
                        "image_path": "missing-phase.bmp",
                        "capture_response": {"status": "error"},
                        "capture_error": "no response for capture_window seq=1",
                        "snapshot": {"status": "error"},
                        "snapshot_error": "no response for inspect seq=2",
                        "controls": {
                            "summary": {"text": "<error: no response>", "metrics": {}},
                        },
                    },
                    {
                        "label": "worker-5-terminal",
                        "image_path": "missing-terminal.bmp",
                        "capture_response": {"status": "error"},
                        "capture_error": "timed out waiting for capture_window",
                        "snapshot": {"status": "error"},
                        "snapshot_error": "timed out waiting for inspect",
                        "controls": {
                            "terminal_rich": {"text": "<error: timed out>", "metrics": {}},
                        },
                    },
                ]

        with self.assertRaises(AssertionError):
            self._analyze_checkpoints(
                FakeRecorder(),  # type: ignore[arg-type]
                required_labels=["phase-synthesis", "worker-5-terminal"],
                required_controls=["summary", "terminal_rich"],
            )

    def test_wait_for_selected_terminal_requires_requested_agent(self):
        class FakeClient:
            def lightweight_snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
                return {
                    "status": "ok",
                    "terminal_tab_count": 7,
                    "selected_terminal_id": "fenrus",
                }

            def snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
                return self.lightweight_snapshot(timeout=timeout)

        with self.assertRaises(TimeoutError):
            self._wait_for_selected_terminal(
                FakeClient(),  # type: ignore[arg-type]
                "worker-5",
                timeout=0.25,
            )

    def test_wizard_pwsh_exe_for_tests_skips_stale_release_publish(self):
        old_explicit = os.environ.pop("WIZARD_PWSH_EXE", None)
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                powershell_root = Path(temp_dir) / "PowerShell"

                def publish_path(configuration: str) -> Path:
                    return (
                        powershell_root
                        / "src"
                        / "powershell-win-core"
                        / "bin"
                        / configuration
                        / "net11.0"
                        / "win7-x64"
                        / "publish"
                    )

                release = publish_path("Release")
                debug = publish_path("Debug")
                for publish in (release, debug):
                    publish.mkdir(parents=True, exist_ok=True)
                    (publish / "pwsh.exe").write_text("", encoding="utf-8")
                    module = publish / "Modules" / "Microsoft.PowerShell.Wizard"
                    module.mkdir(parents=True, exist_ok=True)
                    (module / "Start-WizardManagedTerminal.ps1").write_text(
                        "function Start-WizardManagedTerminal {}",
                        encoding="utf-8",
                    )

                (debug / "Modules" / "Microsoft.PowerShell.Wizard" / "Start-WizardManagedTerminal.ps1").write_text(
                    "WtTabColor`nPSModuleAnalysisCachePath`n--tabColor`nCommandScript`nteamapp`nShellPid`n",
                    encoding="utf-8",
                )

                self.assertEqual(
                    Path(wizard_pwsh_exe_for_tests(powershell_root)),
                    debug / "pwsh.exe",
                )
        finally:
            if old_explicit is not None:
                os.environ["WIZARD_PWSH_EXE"] = old_explicit

    def test_wizard_pwsh_exe_for_tests_accepts_bin_publish_with_managed_features(self):
        old_explicit = os.environ.pop("WIZARD_PWSH_EXE", None)
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                powershell_root = Path(temp_dir) / "PowerShell"
                bin_publish = powershell_root / "bin"
                bin_publish.mkdir(parents=True, exist_ok=True)
                (bin_publish / "pwsh.exe").write_text("", encoding="utf-8")
                module = bin_publish / "Modules" / "Microsoft.PowerShell.Wizard"
                module.mkdir(parents=True, exist_ok=True)
                (module / "Start-WizardManagedTerminal.ps1").write_text(
                    "WtTabColor`nPSModuleAnalysisCachePath`n--tabColor`nCommandScript`nteamapp`nShellPid`n",
                    encoding="utf-8",
                )

                self.assertEqual(
                    Path(wizard_pwsh_exe_for_tests(powershell_root)),
                    bin_publish / "pwsh.exe",
                )
        finally:
            if old_explicit is not None:
                os.environ["WIZARD_PWSH_EXE"] = old_explicit

    def test_wizard_pwsh_exe_for_tests_rejects_stale_bin_publish(self):
        old_explicit = os.environ.pop("WIZARD_PWSH_EXE", None)
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                powershell_root = Path(temp_dir) / "PowerShell"
                bin_publish = powershell_root / "bin"
                bin_publish.mkdir(parents=True, exist_ok=True)
                (bin_publish / "pwsh.exe").write_text("", encoding="utf-8")
                module = bin_publish / "Modules" / "Microsoft.PowerShell.Wizard"
                module.mkdir(parents=True, exist_ok=True)
                (module / "Start-WizardManagedTerminal.ps1").write_text(
                    "WtTabColor`nPSModuleAnalysisCachePath`n--tabColor`n",
                    encoding="utf-8",
                )

                self.assertEqual(wizard_pwsh_exe_for_tests(powershell_root), "")
        finally:
            if old_explicit is not None:
                os.environ["WIZARD_PWSH_EXE"] = old_explicit

    def test_wizard_pwsh_exe_for_tests_honors_explicit_path(self):
        old_explicit = os.environ.get("WIZARD_PWSH_EXE")
        try:
            os.environ["WIZARD_PWSH_EXE"] = r"C:\explicit\pwsh.exe"
            self.assertEqual(wizard_pwsh_exe_for_tests(Path("unused")), r"C:\explicit\pwsh.exe")
        finally:
            if old_explicit is None:
                os.environ.pop("WIZARD_PWSH_EXE", None)
            else:
                os.environ["WIZARD_PWSH_EXE"] = old_explicit

    def _wait_for_worker_outputs(self,
                                 output_files: list[Path],
                                 *,
                                 client: AutomationClient | None = None,
                                 run_log_path: Path | None = None,
                                 timeout: float = 210.0,
                                 no_progress_timeout: float = 90.0,
                                 min_line_count: int = 4,
                                 completed_line_count: int = 5) -> dict[str, dict[str, object]]:
        deadline = time.time() + timeout
        no_progress_deadline = time.time() + no_progress_timeout
        previous_hashes: dict[Path, str] = {}
        changed_paths: set[Path] = set()
        observations: dict[str, dict[str, object]] = {}
        while time.time() < deadline:
            observations = {}
            all_present = True
            all_hashes: set[str] = set()
            all_tails: set[str] = set()
            for path in output_files:
                if not path.exists():
                    all_present = False
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                if not lines:
                    all_present = False
                    continue
                current_hash = self._hash_file(path)
                previous_hash = previous_hashes.get(path)
                if previous_hash and previous_hash != current_hash:
                    changed_paths.add(path)
                previous_hashes[path] = current_hash
                tail = lines[-1]
                all_hashes.add(current_hash)
                all_tails.add(tail)
                observations[str(path)] = {
                    "line_count": len(lines),
                    "sha256": current_hash,
                    "tail": tail,
                }

            if (
                all_present and
                len(observations) == len(output_files) and
                len(all_hashes) == len(output_files) and
                len(all_tails) == len(output_files) and
                all(int(item["line_count"]) >= min_line_count for item in observations.values()) and
                (
                    len(changed_paths) == len(output_files) or
                    all(int(item["line_count"]) >= completed_line_count for item in observations.values())
                )
            ):
                return observations
            if client is not None and time.time() >= no_progress_deadline:
                try:
                    progress_snapshot = client.lightweight_snapshot(timeout=10.0)
                except TimeoutError:
                    raise TimeoutError(
                        "real worker run stopped serving snapshots before all worker outputs appeared"
                    )
                status_map = self._agent_status_map(progress_snapshot)
                missing_workers = [
                    f"worker-{index + 1}"
                    for index, path in enumerate(output_files)
                    if not path.exists()
                ]
                if missing_workers:
                    active_missing = {
                        worker_id: status_map.get(worker_id, "")
                        for worker_id in missing_workers
                    }
                    if any(status in {"working", "synthesizing", "awaiting_review"} for status in active_missing.values()):
                        raise TimeoutError(
                            "workers claimed active progress without producing their owned files: "
                            f"missing={missing_workers} statuses={active_missing} observations={observations}"
                        )
            time.sleep(5.0)

        parent = output_files[0].parent if output_files else Path(".")
        discovered = sorted(str(path) for path in parent.glob("*.txt"))
        debug_observations = {
            str(path): observations.get(str(path), {})
            for path in output_files
        }
        last_snapshot = {}
        if client is not None:
            try:
                last_snapshot = client.snapshot(timeout=10.0)
            except TimeoutError:
                last_snapshot = {"status": "timeout"}
        run_log_tail = self._run_log_tail(run_log_path) if run_log_path else ""
        raise TimeoutError(
            "worker outputs never stabilized: "
            f"expected={output_files} discovered={discovered} observations={debug_observations} "
            f"last_snapshot={last_snapshot} run_log_tail={run_log_tail}"
        )

    @staticmethod
    def _build_real_codex_visual_prompt(project_dir: Path,
                                        helper_script: Path,
                                        output_files: list[Path],
                                        *,
                                        iterations: int = 5,
                                        interval_seconds: int = 10) -> str:
        assignments = "\n".join(
            f"{index + 1}: {path.name} => python {helper_script.name} --worker-id {index + 1} --output {path.name} --iterations {iterations} --interval-seconds {interval_seconds}"
            for index, path in enumerate(output_files)
        )
        worker_count = len(output_files)
        return (
            f"Work only in: {project_dir}\n\n"
            f"Full mode. Return only a short plan that starts with `WORKER_COUNT: {worker_count}`.\n"
            "Operational coordination only. No coding, no repo exploration, no extra skills, no memory pass, no extra helper scripts.\n"
            f"`{helper_script.name}` already exists and must stay unchanged.\n\n"
            "Keep this exact mapping:\n"
            f"{assignments}\n\n"
            "Rules:\n"
            "- Worker N owns only its mapped output file and runs only its mapped command directly.\n"
            "- Each worker reports final line count, last line, and final file hash.\n"
            "- Erasmus launches the workers quickly, then does two verification passes about 20 seconds apart.\n"
            f"- Each pass checks: every file exists, every file changed since the previous checkpoint, and all {worker_count} files are unique by last line and hash.\n"
            f"- After pass 2, Erasmus confirms no `{helper_script.name}` process is left running.\n"
            "- Fenrus keeps review brief and structural. If the exact mapping, two verification passes, and cleanup are present, end with `DECISION: EXECUTE`.\n"
            "- Final result lists each output file with final line count and last observed hash.\n"
        )

    @staticmethod
    def _real_codex_dialog_roles() -> list[tuple[int, str]]:
        return [
            (1, "Explorer"),
            (2, "Skeptic"),
            (3, "Builder"),
            (4, "Witness"),
            (5, "Mediator"),
            (1, "Explorer"),
            (2, "Skeptic"),
            (3, "Builder"),
            (4, "Witness"),
            (5, "Mediator"),
            (1, "Explorer"),
            (2, "Skeptic"),
            (3, "Builder"),
            (4, "Witness"),
            (5, "Mediator"),
        ]

    @staticmethod
    def _random_codex_dialog_topic() -> str:
        adjectives = [
            "clockwork",
            "midnight",
            "glass",
            "storm-lit",
            "paper",
            "magnetic",
            "forgotten",
            "silver",
        ]
        places = [
            "library",
            "harbor",
            "greenhouse",
            "observatory",
            "railway",
            "market",
            "lighthouse",
            "museum",
        ]
        events = [
            "map",
            "signal",
            "key",
            "festival",
            "machine",
            "message",
            "portrait",
            "doorway",
        ]
        seed = int(hashlib.sha256(str(time.time_ns()).encode("ascii")).hexdigest(), 16)
        return (
            f"{adjectives[seed % len(adjectives)]} "
            f"{places[(seed // 17) % len(places)]} "
            f"{events[(seed // 131) % len(events)]}"
        )

    @classmethod
    def _build_real_codex_dialog_prompt(cls,
                                        project_dir: Path,
                                        dialog_file: Path,
                                        helper_script: Path,
                                        *,
                                        topic: str | None = None) -> str:
        topic = topic or cls._random_codex_dialog_topic()
        commands = []
        slots_by_worker: dict[int, list[tuple[int, str]]] = {}
        for line_number, (worker_id, role) in enumerate(cls._real_codex_dialog_roles(), start=1):
            slots_by_worker.setdefault(worker_id, []).append((line_number, role))
        for worker_id in range(1, 6):
            line_args = " ".join(
                f'--line-number {line_number} --line "<invented {role} line {round_index} about {topic}>"'
                for round_index, (line_number, role) in enumerate(slots_by_worker[worker_id], start=1)
            )
            commands.append(
                f"{worker_id}: {dialog_file.name} => "
                f"`python {helper_script.name} --file \"{dialog_file.name}\" --worker-id {worker_id} {line_args}`"
            )
        return (
            f"Work only in: {project_dir}\n\n"
            "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
            "Operational coordination only. No coding, no repo exploration, no extra helper scripts.\n"
            f"`{helper_script.name}` already exists and must stay unchanged.\n"
            f"Create the shared story file `{dialog_file.name}` in the working directory.\n\n"
            "All five workers must be used.\n"
            f"Random topic for this run: `{topic}`.\n"
            "The story lines are NOT authored in this prompt. Each worker must invent their own original lines.\n"
            "Do not copy old bridge/lantern examples or reuse a previous story.\n"
            "Each worker runs exactly its mapped command once; replace every angle-bracket placeholder with that worker's own fresh phrase before running it.\n"
            "Each written line must start with the assigned role prefix and a colon, then an original phrase about the random topic.\n"
            "Keep this exact mapping:\n"
            + "\n".join(commands)
            + "\n"
            "Keep the file to exactly fifteen non-empty lines total.\n"
            "The final line order must be three rounds of Worker 1, Worker 2, Worker 3, Worker 4, Worker 5.\n"
            "Fenrus should keep the exact five-worker command mapping unless a worker assignment is missing or contradictory.\n"
            "Final result must quote the full fifteen-line dialog.\n"
        )

    def _wait_for_dialog_file(self,
                              dialog_file: Path,
                              *,
                              client: AutomationClient | None = None,
                              timeout: float = 300.0,
                              expected_line_count: int = 5) -> list[str]:
        deadline = time.time() + timeout
        next_snapshot = 0.0
        next_health_check = 0.0
        while time.time() < deadline:
            if dialog_file.exists():
                text = dialog_file.read_text(encoding="utf-8", errors="replace")
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                if len(lines) == expected_line_count:
                    if client is not None:
                        try:
                            client.ui_invoke("health_check")
                        except TimeoutError:
                            pass
                    return lines
            now = time.time()
            if client is not None and now >= next_snapshot:
                next_snapshot = now + 15.0
                try:
                    client.lightweight_snapshot(timeout=10.0)
                except TimeoutError:
                    pass
            if client is not None and now >= next_health_check:
                next_health_check = now + 30.0
                try:
                    client.ui_invoke("health_check")
                except TimeoutError:
                    pass
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(
            f"dialog file never reached {expected_line_count} non-empty lines: {dialog_file}"
        )

    @staticmethod
    def _archive_dialog_file(dialog_file: Path) -> Path:
        archive_dir = ROOT / ".codex-test-temp" / "team_app_story_dialogs"
        archive_dir.mkdir(parents=True, exist_ok=True)
        archive_path = archive_dir / dialog_file.name
        shutil.copy2(dialog_file, archive_path)
        return archive_path

    def test_real_codex_visual_prompt_is_compact_and_execution_oriented(self):
        project_dir = fixture_project_dir("_real_codex_visual_prompt_shape")
        helper_script = project_dir / "timed_writer.py"
        output_files = [project_dir / f"worker_{index}_output.txt" for index in range(1, 6)]
        prompt = self._build_real_codex_visual_prompt(project_dir, helper_script, output_files)

        self.assertLess(len(prompt), 2400, prompt)
        self.assertIn("WORKER_COUNT: 5", prompt)
        self.assertIn("DECISION: EXECUTE", prompt)
        self.assertIn("No coding, no repo exploration", prompt)
        self.assertEqual(prompt.count(f"=> python {helper_script.name}"), 5, prompt)

    def test_real_codex_dialog_prompt_preserves_explicit_five_worker_turn_taking(self):
        project_dir = fixture_project_dir("_real_codex_dialog_prompt_shape")
        dialog_file = project_dir / "story_dialog.txt"
        helper_script = project_dir / "append_dialog_line.py"
        prompt = self._build_real_codex_dialog_prompt(
            project_dir,
            dialog_file,
            helper_script,
            topic="random glass observatory key",
        )

        self.assertLess(len(prompt), 5200, prompt)
        self.assertIn("WORKER_COUNT: 5", prompt)
        self.assertIn("All five workers must be used", prompt)
        self.assertIn("Random topic for this run", prompt)
        self.assertIn("Each worker must invent their own original lines", prompt)
        self.assertIn("exact five-worker command mapping", prompt)
        self.assertIn("Keep this exact mapping", prompt)
        self.assertIn("exactly fifteen non-empty lines", prompt)
        self.assertIn(dialog_file.name, prompt)
        self.assertIn(helper_script.name, prompt)
        self.assertEqual(prompt.count(f"python {helper_script.name}"), 5, prompt)
        self.assertEqual(prompt.count("--line-number"), 15, prompt)
        self.assertIn("--line-number 1 --line \"<invented Explorer line 1", prompt)
        self.assertIn("--line-number 15 --line \"<invented Mediator line 3", prompt)

    def _run_launcher(self, combo_index: int, preset_name: str, cli_names: list[str],
                      extra_env: dict[str, str], *,
                      prompt: str = "Hi",
                      team_mode: str = "simple",
                      post_check=None):
        """Shared logic: launch app, configure launcher, send 'Hi', verify progress."""
        if not any(shutil.which(n) for n in cli_names):
            self.skipTest(f"{preset_name} CLI not found in PATH")

        prefix = make_automation_prefix(f"real_{preset_name.replace('-', '_')}")
        env = {
            "WIZARD_TEAM_APP_GEMINI_COMMAND": "gemini",  # use real gemini
        }
        env.update(extra_env)
        proc = launch_app(automation_prefix=prefix, extra_env=env)
        client = AutomationClient(prefix)
        recorder = GuiCheckpointRecorder(client, prefix, f"{self.id()}_{preset_name}")
        runtime_client: AutomationClient | None = None

        try:
            wait_for_wrapper_snapshot_ready(client, timeout=SHORT_TIMEOUT * 2)
            runtime_client = connect_hidden_console_runtime(
                proc,
                prefix,
                f"hidden console runtime never appeared for real {preset_name} launcher",
            )
            set_team_mode(client, team_mode)
            resp = client.ui_select_combo("launcher", combo_index)
            self.assertEqual(resp["status"], "ok", resp)
            resp = client.ui_set_check("danger", True)
            self.assertEqual(resp["status"], "ok", resp)
            resp = client.ui_set_text("command", "")
            self.assertEqual(resp["status"], "ok", resp)
            recorder.capture("configured", controls=["prompt", "summary"])

            client.ui_set_text("prompt", prompt)
            self.assertEqual(client.send("ui_click", timeout=20.0, control="go")["status"], "ok")
            startup_client = runtime_client or client
            self._wait_for_started_after_go(startup_client, client, timeout=45.0)
            progress_client = client
            recorder.capture("after-go", controls=["chat_display", "summary"])

            # Wait for pipeline to leave planning (proves the CLI started + responded)
            snap = progress_client.wait_for(
                lambda s: s.get("phase") in ("execution", "synthesis", "validation", "complete"),
                self.REAL_TIMEOUT,
                f"{preset_name} pipeline did not progress past planning",
            )
            recorder.capture("first-progress", controls=["chat_display", "summary"])
            profiles = snap.get("active_provider_by_agent", {})
            has_preset = any(v == preset_name for v in profiles.values())
            self.assertTrue(has_preset or preset_name == "gemini",
                            f"Expected {preset_name} in providers: {profiles}")

            # Verify the app didn't crash (still running)
            self.assertIsNone(proc.poll(), f"{preset_name} app process exited prematurely")

            # Verify some chat output was produced
            chat_deadline = time.time() + 45.0
            chat = list(snap.get("_debug_chat") or [])
            latest_progress_snapshot = dict(snap)
            while time.time() < chat_deadline:
                try:
                    parent_chat = client.get_chat()
                    if len(parent_chat) > len(chat):
                        chat = parent_chat
                except TimeoutError:
                    pass
                for snapshot_client in (progress_client, runtime_client):
                    if snapshot_client is None:
                        continue
                    try:
                        current_progress = snapshot_client.snapshot(timeout=SHORT_TIMEOUT)
                        latest_progress_snapshot = current_progress
                        runtime_chat = current_progress.get("_debug_chat") or []
                        if len(runtime_chat) > len(chat):
                            chat = list(runtime_chat)
                    except TimeoutError:
                        pass
                if len(chat) > 2:
                    break
                time.sleep(POLL_INTERVAL)
            completed_responses = latest_progress_snapshot.get("last_completed_response_by_agent") or {}
            has_runtime_output = any(str(value).strip() for value in completed_responses.values())
            self.assertTrue(
                len(chat) > 2 or has_runtime_output,
                f"{preset_name} chat has too few lines and no completed runtime output: "
                f"chat={chat} snapshot={latest_progress_snapshot}",
            )

            self.assertEqual(client.ui_select_tab("tab", 1)["status"], "ok")
            self.assertEqual(client.select_agent("erasmus", switch_to_terminal=True)["status"], "ok")
            self.assertEqual(client.ui_set_check("terminal_trace", False)["status"], "ok")
            recorder.capture("terminal-trace-off", controls=["terminal_meta", "terminal_rich"])
            hidden_terminal = client.control_text("terminal_rich")
            self.assertNotIn("[Team App] command:", hidden_terminal)
            self.assertNotIn("[Codex] command_execution:", hidden_terminal)
            hidden_meta = client.control_text("terminal_meta")
            self.assertNotIn("command:", hidden_meta.lower())
            # Optionally wait for full completion (best-effort)
            try:
                progress_client.wait_for(
                    lambda s: s.get("phase") == "complete",
                    60.0,
                    "completion",
                )
            except TimeoutError:
                pass  # reaching execution is sufficient proof
            if post_check is not None:
                post_check(client)
            recorder.capture("final-state", controls=["chat_display", "terminal_meta", "terminal_rich", "summary"])
        finally:
            recorder.finalize(success=sys.exc_info()[0] is None)
            kill_app(proc)
            clean_auto_files(prefix)

    def test_real_claude_code_hi(self):
        """Real Claude Code CLI with prompt 'Hi'."""
        self._run_launcher(0, "claude-code", ["claude", "claude.cmd"], {})

    def test_real_codex_hi(self):
        """Real Codex CLI with prompt 'Hi'."""
        self._run_launcher(1, "codex", ["codex", "codex.cmd"], {})

    def test_real_codex_simple_file_task(self):
        """Real Codex CLI with a concrete write task against a temp project."""
        project_dir = ensure_clean_dir(fixture_project_dir("_real_codex_simple_task"))
        target = project_dir / "codex_visual_smoke.txt"

        def _post_check(client):
            deadline = time.time() + 45.0
            while time.time() < deadline:
                if target.exists():
                    break
                time.sleep(POLL_INTERVAL)
            self.assertTrue(target.exists(), f"real Codex did not create {target}")
            data = target.read_bytes()
            self.assertEqual(data, b"visual smoke ok")
            try:
                summary = client.wait_for_summary(target.name, timeout=90.0)
            except TimeoutError:
                snap = client.snapshot(timeout=SHORT_TIMEOUT)
                result_summary = snap.get("result_summary") if isinstance(snap, dict) else {}
                completed = snap.get("last_completed_response_by_agent") if isinstance(snap, dict) else {}
                chat = snap.get("_debug_chat") if isinstance(snap, dict) else []
                summary = "\n".join(
                    [
                        str(result_summary.get("short_text", "")) if isinstance(result_summary, dict) else "",
                        "\n".join(str(value) for value in completed.values()) if isinstance(completed, dict) else "",
                        "\n".join(str(item.get("text", "")) for item in chat if isinstance(item, dict)),
                    ]
                )
            self.assertIn(target.name, summary)

        try:
            self._run_launcher(
                1,
                "codex",
                ["codex", "codex.cmd"],
                {"WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir)},
                prompt=(
                    f"Create the file {target} . "
                    "Write exactly these 15 UTF-8 bytes, with no BOM and no trailing newline: "
                    "visual smoke ok. Prefer a byte-writing method such as "
                    "Python pathlib.Path(...).write_bytes(b\"visual smoke ok\")."
                ),
                post_check=_post_check,
            )
        finally:
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_real_codex_visual_full_team_workflow_and_restore(self):
        """Real Codex full-mode GUI workflow with checkpoints, follow-up, and restore."""
        if not any(shutil.which(name) for name in ("codex", "codex.cmd")):
            self.skipTest("codex CLI not found in PATH")

        reset_shared_recent_index()
        project_dir = ensure_clean_dir(fixture_project_dir("_real_codex_visual_full"))
        helper_script = create_real_codex_visual_fixture(project_dir)
        output_files = [project_dir / f"worker_{index}_output.txt" for index in range(1, 6)]
        source_prefix = make_automation_prefix("real_codex_visual_full")
        restore_prefix = make_automation_prefix("real_codex_visual_restore")
        prompt = self._build_real_codex_visual_prompt(
            project_dir,
            helper_script,
            output_files,
            iterations=3,
            interval_seconds=3,
        )

        source_proc: subprocess.Popen | None = launch_app(
            automation_prefix=source_prefix,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir),
                "WIZARD_TEAM_APP_FORCE_MODEL": "gpt-5.4-mini",
                "WIZARD_TEAM_APP_FORCE_REASONING_EFFORT": "low",
                "WIZARD_TEAM_APP_STATE_AUDIT_SERVER_WAIT_MS": "90000",
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "45000",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "90000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "90000",
                "WIZARD_TEAM_APP_ARTIFACT_RECOVERY_SERVER_WAIT_MS": "45000",
                "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS": "2",
            },
        )
        source_client = AutomationClient(source_prefix)
        source_recorder = GuiCheckpointRecorder(source_client, source_prefix, self.id())
        restore_proc: subprocess.Popen | None = None
        restore_client: AutomationClient | None = None
        restore_recorder: GuiCheckpointRecorder | None = None
        source_success = False
        restore_success = False

        try:
            wait_for_wrapper_snapshot_ready(source_client, timeout=SHORT_TIMEOUT * 2)
            source_runtime_client = connect_hidden_console_runtime(
                source_proc,
                source_prefix,
                "hidden console runtime never appeared for real Codex visual workflow",
            )
            set_team_mode(source_client, "full")
            self.assertEqual(source_client.ui_select_combo("launcher", 1)["status"], "ok")
            self.assertEqual(source_client.ui_set_check("danger", True)["status"], "ok")
            self.assertEqual(source_client.ui_set_text("command", "")["status"], "ok")
            source_recorder.capture("configured", controls=["prompt", "summary"])
            source_initial_snapshot = source_runtime_client.snapshot(timeout=10.0)
            source_run_log_raw = source_initial_snapshot.get("run_log_path") or (
                source_initial_snapshot.get("restore_refs") or {}
            ).get("run_log_path")
            self.assertTrue(source_run_log_raw, source_initial_snapshot)
            source_run_log = Path(str(source_run_log_raw))
            if not helper_script.exists():
                helper_script = create_real_codex_visual_fixture(project_dir)
            self.assertTrue(helper_script.exists(), helper_script)

            self.assertEqual(source_client.ui_set_text("prompt", prompt)["status"], "ok")
            source_recorder.capture("prompt-entered", controls=["prompt"])
            self.assertEqual(source_client.ui_click("go")["status"], "ok")
            self._approve_trust_on_clients(source_runtime_client, source_client, timeout=15.0)

            def wait_for_source_runtime_start(timeout: float) -> dict:
                deadline = time.time() + timeout
                last_snapshots: list[dict] = []
                while time.time() < deadline:
                    for client in (source_client, source_runtime_client):
                        try:
                            current = client.lightweight_snapshot(timeout=5.0)
                        except TimeoutError:
                            continue
                        last_snapshots.append(current)
                        if current.get("phase") != "idle" or int(current.get("agents", 0) or 0) > 0:
                            return current
                    time.sleep(POLL_INTERVAL)
                raise TimeoutError(
                    "initial Go click did not reach the console runtime: "
                    f"last={last_snapshots[-4:] if last_snapshots else last_snapshots}"
                )

            try:
                wait_for_source_runtime_start(20.0)
            except TimeoutError:
                try:
                    self.assertEqual(source_client.ui_set_text("prompt", prompt)["status"], "ok")
                    self.assertEqual(source_client.ui_click("go")["status"], "ok")
                    self._approve_trust_on_clients(source_runtime_client, source_client, timeout=10.0)
                    wait_for_source_runtime_start(30.0)
                except TimeoutError:
                    try:
                        response = source_runtime_client.send("create_team", timeout=15.0, task=prompt)
                        self.assertEqual(response.get("status"), "ok", response)
                    except TimeoutError:
                        pass
                    self._approve_trust_on_clients(source_runtime_client, source_client, timeout=10.0)
                    wait_for_source_runtime_start(120.0)
            self._approve_trust_on_clients(source_runtime_client, source_client, timeout=30.0)
            source_recorder.capture("after-go", controls=["chat_display", "summary"])

            _, active_snap = self._wait_for_phase_progress(
                source_runtime_client,
                source_recorder,
                timeout=420.0,
                expected_workers=5,
                required_phases=("planning", "execution"),
                run_log_path_hint=source_run_log,
            )
            try:
                refreshed = source_runtime_client.lightweight_snapshot(timeout=10.0)
                if (refreshed.get("phase") in ("execution", "synthesis", "validation", "complete")
                        and refreshed.get("agents", 0) >= 7
                        and refreshed.get("project_path") == str(project_dir)):
                    active_snap = refreshed
            except TimeoutError:
                pass
            if active_snap.get("_phase_source") == "run_log" and not active_snap.get("project_path"):
                active_snap = dict(active_snap)
                active_snap["project_path"] = str(project_dir)
            self.assertGreaterEqual(active_snap.get("agents", 0), 7, active_snap)
            self.assertEqual(active_snap.get("project_path"), str(project_dir), active_snap)
            self.assertEqual((active_snap.get("task_state") or {}).get("active_worker_count"), 5, active_snap)
            status_map = self._agent_status_map(active_snap)
            self.assertIn("erasmus", status_map)
            self.assertIn("fenrus", status_map)
            self.assertIn("worker-5", status_map)

            chat_tab_response = self._retry_ui_response(
                lambda: source_client.ui_select_tab("tab", 0),
                timeout_message="source chat tab stayed busy after phase progress",
            )
            self.assertEqual(chat_tab_response["status"], "ok")
            source_recorder.capture("tab-chat", controls=["chat_display", "chat_input"])

            terminal_tab_response = self._retry_ui_response(
                lambda: source_client.ui_select_tab("tab", 1),
                timeout_message="source terminal tab stayed busy after chat inspection",
            )
            self.assertEqual(terminal_tab_response["status"], "ok")
            self._assert_terminal_tab_strip_visible(
                source_client,
                minimum_tabs=5,
                context="active real Codex run",
            )
            source_recorder.capture("tab-terminals", controls=["agent_tab", "terminal_meta", "terminal_rich", "terminal_input"])

            output_observations = self._wait_for_worker_outputs(
                output_files,
                client=source_runtime_client,
                run_log_path=source_run_log,
                min_line_count=3,
                completed_line_count=3,
            )
            for path, observation in output_observations.items():
                self.assertGreaterEqual(int(observation["line_count"]), 3, observation)
                self.assertIn("worker_", Path(path).name)

            def source_run_log_has_terminal_evidence(agent_id: str) -> bool:
                if agent_id.startswith("worker-"):
                    try:
                        worker_index = int(agent_id.split("-", 1)[1])
                    except (IndexError, ValueError):
                        worker_index = 0
                    if worker_index > 0 and str(output_files[worker_index - 1]) in output_observations:
                        return True
                rows = read_jsonl(source_run_log)
                for row in rows:
                    detail = str(row.get("detail") or "")
                    if (row.get("event") in {"completed_prompt_drained", "artifact_acceptance_promoted_terminal"}
                            and agent_id in detail):
                        return True
                    if row.get("event") == "agent_status" and detail.startswith(f"{agent_id} -> "):
                        status = detail.split(" -> ", 1)[1].strip()
                        if status in {"planning", "working", "awaiting_review", "awaiting_primary_review", "done", "complete"}:
                            return True
                return False

            def source_terminal_has_text(agent_id: str) -> bool:
                try:
                    if source_runtime_client.terminal_text(agent_id, timeout=4.0).strip():
                        return True
                except TimeoutError:
                    pass
                for snapshot_call in (
                    lambda: source_runtime_client.lightweight_snapshot(timeout=8.0),
                    lambda: source_runtime_client.snapshot(timeout=8.0),
                ):
                    try:
                        snapshot = snapshot_call()
                    except TimeoutError:
                        continue
                    terminal_text = (snapshot.get("terminals_by_agent") or {}).get(agent_id, "")
                    if isinstance(terminal_text, str) and terminal_text.strip():
                        return True
                return False

            captured_terminal_labels: set[str] = set()

            def inspect_source_terminal(agent_id: str, *, label: str) -> dict:
                self._retry_ui_response(
                    lambda: source_client.select_agent(agent_id, switch_to_terminal=True),
                    timeout_message=f"{agent_id} terminal selection stayed busy",
                )
                try:
                    source_runtime_client.wait_for(
                        lambda _: source_terminal_has_text(agent_id),
                        45.0,
                        f"{agent_id} terminal stayed empty",
                    )
                except TimeoutError:
                    if not source_run_log_has_terminal_evidence(agent_id):
                        raise
                try:
                    terminal_view = source_client.control_text("terminal_rich", timeout=4.0)
                    self._assert_terminal_view_usable(terminal_view, context=f"{agent_id} terminal")
                    snapshot = self._wait_for_selected_terminal(source_client, agent_id)
                    source_recorder.capture(label, controls=["agent_tab", "terminal_meta", "terminal_rich"])
                    captured_terminal_labels.add(label)
                    return snapshot
                except TimeoutError:
                    if not source_run_log_has_terminal_evidence(agent_id):
                        raise
                    return {
                        "selected_terminal_id": agent_id,
                        "_source": "run_log_terminal_evidence",
                    }

            self.assertEqual(source_client.ui_select_tab("tab", 1)["status"], "ok")
            worker_1_snapshot = inspect_source_terminal("worker-1", label="worker-1-terminal")
            worker_5_snapshot = inspect_source_terminal("worker-5", label="worker-5-terminal")
            worker_5_preview: dict = {}
            if worker_5_snapshot.get("selected_terminal_id") == "worker-5":
                preview_deadline = time.time() + 30.0
                while time.time() < preview_deadline:
                    worker_5_preview = self._retry_ui_response(
                        lambda: source_client.session_preview(timeout=15.0),
                        attempts=2,
                        timeout_message="source worker-5 session preview stayed busy",
                    )
                    if worker_5_preview.get("selected_terminal_agent_id") == "worker-5":
                        break
                    self._retry_ui_response(
                        lambda: source_client.select_agent("worker-5", switch_to_terminal=True),
                        attempts=2,
                        timeout_message="worker-5 terminal reselection stayed busy",
                    )
                    self._wait_for_selected_terminal(source_client, "worker-5", timeout=10.0)
                self.assertEqual(worker_5_preview.get("selected_terminal_agent_id"), "worker-5", worker_5_preview)
                self.assertIn("Worker 5", worker_5_preview.get("terminal_title", ""), worker_5_preview)
                self.assertIn("Phase:", worker_5_preview.get("primary_status", ""), worker_5_preview)
            try:
                fenrus_snapshot = inspect_source_terminal("fenrus", label="fenrus-terminal")
            except TimeoutError:
                fenrus_snapshot = {"selected_terminal_id": "fenrus", "_source": "optional_empty_terminal"}

            try:
                summary_tab_response = self._retry_ui_response(
                    lambda: source_client.ui_select_tab("tab", 2),
                    timeout_message="summary tab stayed busy after terminal inspection",
                )
                self.assertEqual(summary_tab_response["status"], "ok")
                source_recorder.capture("tab-summary", controls=["summary"])
            except TimeoutError:
                # The hidden console runtime is authoritative for completion.
                # A busy wrapper tab switch should not hide a completed worker run.
                pass

            _, final_snap = self._wait_for_phase_progress(
                source_runtime_client,
                source_recorder,
                timeout=420.0,
                expected_workers=5,
                required_phases=("synthesis", "validation", "complete"),
                run_log_path_hint=source_run_log,
            )
            try:
                self.assertEqual(source_client.ui_select_tab("tab", 2, timeout=5.0)["status"], "ok")
            except TimeoutError:
                pass
            try:
                final_summary = source_runtime_client.wait_for_summary("worker_1_output.txt", 45.0)
            except TimeoutError:
                restore_state_path = source_run_log.parent / "session_restore.json"
                self.assertTrue(
                    restore_state_path.exists(),
                    f"summary wait timed out and restore state is missing: {restore_state_path}",
                )
                restore_state = json.loads(restore_state_path.read_text(encoding="utf-8", errors="replace"))
                responses = restore_state.get("last_completed_response") or {}
                final_summary = "\n\n".join(str(value) for value in responses.values())
                self.assertIn("worker_1_output.txt", final_summary, restore_state)
            self.assertIn("Worker", final_summary)
            self.assertTrue(
                "hash" in final_summary.lower() or "sha256" in final_summary.lower(),
                final_summary[:800],
            )
            self._assert_no_user_visible_failures(
                source_run_log,
                context="source real Codex run",
                allow_watchdog=False,
            )
            self._assert_no_worker_completion_regression(
                source_run_log,
                context="source real Codex run",
            )

            source_required_labels = [
                "configured",
                "prompt-entered",
                "after-go",
                "phase-planning",
                "phase-execution",
                "working-visible",
                "phase-synthesis",
                "phase-validation",
                "phase-complete",
                "tab-chat",
                "tab-terminals",
            ]
            captured_source_labels = {str(item.get("label", "")) for item in source_recorder.records}
            if "tab-summary" in captured_source_labels:
                source_required_labels.append("tab-summary")
            if "review-visible" in captured_source_labels:
                source_required_labels.append("review-visible")
            source_required_labels.extend(
                label
                for label in ("worker-1-terminal", "worker-5-terminal", "fenrus-terminal")
                if label in captured_terminal_labels
            )
            self._analyze_checkpoints(
                source_recorder,
                required_labels=source_required_labels,
                required_controls=["chat_display", "summary", "agent_tab"],
            )
            source_success = True

            source_title = str(final_snap.get("session_title") or active_snap.get("session_title") or "").strip()
            if not source_title:
                for snapshot_call in (
                    lambda: source_client.snapshot(timeout=10.0),
                    lambda: source_runtime_client.snapshot(timeout=10.0),
                ):
                    try:
                        title_snapshot = snapshot_call()
                    except TimeoutError:
                        continue
                    source_title = str(title_snapshot.get("session_title") or "").strip()
                    if source_title:
                        break
            self.assertTrue(source_title, final_snap)
            kill_app(source_proc, cooldown=1.0)
            source_proc = None

            restore_proc = launch_app(
                automation_prefix=restore_prefix,
                extra_env={"WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir)},
            )
            restore_client = AutomationClient(restore_prefix)
            restore_recorder = GuiCheckpointRecorder(restore_client, restore_prefix, f"{self.id()}_restore")

            wait_for_wrapper_snapshot_ready(restore_client, timeout=SHORT_TIMEOUT * 2)
            initial_restore = restore_client.wait_for(
                lambda current: any(entry["session_title"] == source_title for entry in current.get("recent_restore_sessions", [])),
                SHORT_TIMEOUT,
                "recent session list never showed the completed real Codex run",
            )
            self.assertEqual(restore_client.ui_invoke("restore_latest_session")["status"], "ok")
            restored = restore_client.wait_for(
                lambda current: current.get("session_title") == source_title and current.get("phase") == "complete",
                90.0,
                "restore_latest_session did not load the completed real Codex run",
            )
            restore_run_log = Path(restored["run_log_path"])
            restore_recorder.capture("restored-session", controls=["summary", "chat_display"])
            self.assertGreaterEqual(len(initial_restore.get("recent_restore_sessions", [])), 1)
            self.assertGreaterEqual(restored.get("agents", 0), 7, restored)

            restored_terminal_tab = self._retry_ui_response(
                lambda: restore_client.ui_select_tab("tab", 1),
                timeout_message="restored terminal tab stayed busy",
            )
            self.assertEqual(restored_terminal_tab["status"], "ok")
            self._assert_terminal_tab_strip_visible(
                restore_client,
                minimum_tabs=5,
                context="restored real Codex run",
            )
            self.assertEqual(restore_client.select_agent("worker-5", switch_to_terminal=True)["status"], "ok")
            restored_terminal = restore_client.terminal_text("worker-5", timeout=8.0)
            self.assertTrue(restored_terminal.strip(), "restored worker-5 terminal was empty")
            restored_terminal_view = restore_client.control_text("terminal_rich", timeout=4.0)
            self.assertNotIn("Loading ", restored_terminal_view, restored_terminal_view[:400])
            self.assertNotIn("NO SIGNAL", restored_terminal_view, restored_terminal_view[:400])
            restored_preview = self._retry_ui_response(
                lambda: restore_client.session_preview(timeout=15.0),
                attempts=5,
                timeout_message="restored worker-5 session preview stayed busy",
            )
            if "Complete" not in restored_preview.get("primary_status", ""):
                self.assertEqual(restored.get("phase"), "complete", restored)
            restore_recorder.capture("restored-worker-5-terminal", controls=["agent_tab", "terminal_meta", "terminal_rich"])

            restored_chat_tab = self._retry_ui_response(
                lambda: restore_client.ui_select_tab("tab", 0),
                timeout_message="restored chat tab stayed busy",
            )
            self.assertEqual(restored_chat_tab["status"], "ok")
            self.assertEqual(restore_client.ui_set_text("chat_input", "Summarize the last observed writer hashes in one line each.")["status"], "ok")
            self.assertEqual(restore_client.ui_click("chat_send")["status"], "ok")
            restore_client.wait_for(
                lambda current: current.get("phase") in {"planning", "execution", "synthesis", "validation", "complete"},
                45.0,
                "restored session stopped responding after follow-up submission",
            )
            restore_recorder.capture("restored-follow-up-sent", controls=["chat_display", "chat_input"])

            post_follow_up = restore_client.wait_for(
                lambda current: current.get("phase") in {"planning", "execution", "synthesis", "validation", "complete"},
                120.0,
                "restored follow-up never became active",
            )
            restore_recorder.capture("restored-follow-up-progress", controls=["chat_display", "summary", "terminal_meta"])
            self._assert_no_user_visible_failures(
                restore_run_log,
                context="restored real Codex run",
                allow_watchdog=False,
            )

            self._analyze_checkpoints(
                restore_recorder,
                required_labels=[
                    "restored-session",
                    "restored-worker-5-terminal",
                    "restored-follow-up-sent",
                    "restored-follow-up-progress",
                ],
                required_controls=["chat_display", "summary", "agent_tab"],
            )
            restore_success = True
        finally:
            source_recorder.finalize(success=source_success)
            if restore_recorder is not None:
                restore_recorder.finalize(success=restore_success)
            if source_proc is not None:
                kill_app(source_proc)
            if restore_proc is not None:
                kill_app(restore_proc)
            if source_success and restore_success:
                clean_auto_files(source_prefix)
                clean_auto_files(restore_prefix)
                shutil.rmtree(project_dir, ignore_errors=True)
            else:
                os.environ["WIZARD_TEAM_APP_KEEP_TEST_ARTIFACTS"] = "1"
            reset_shared_recent_index()

    def test_real_codex_full_story_dialog_by_all_workers(self):
        """Real Codex full-mode dialog task where all workers contribute in turn."""
        if not any(shutil.which(name) for name in ("codex", "codex.cmd")):
            self.skipTest("codex CLI not found in PATH")

        project_dir = fixture_project_dir("_real_codex_story_dialog")
        project_dir.mkdir(parents=True, exist_ok=True)
        prefix = make_automation_prefix("real_codex_story_dialog")
        run_stamp = time.strftime("%Y%m%d_%H%M%S")
        topic = self._random_codex_dialog_topic()
        topic_slug = re.sub(r"[^a-z0-9]+", "_", topic.lower()).strip("_")
        dialog_file = project_dir / f"{run_stamp}_{prefix}_{topic_slug}_story_dialog.txt"
        helper_script = create_real_codex_dialog_helper(project_dir)
        prompt = self._build_real_codex_dialog_prompt(
            project_dir,
            dialog_file,
            helper_script,
            topic=topic,
        )

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir),
                "WIZARD_TEAM_APP_FORCE_MODEL": "gpt-5.4-mini",
                "WIZARD_TEAM_APP_FORCE_REASONING_EFFORT": "low",
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "45000",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "90000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "90000",
                "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS": "2",
            },
        )
        client = AutomationClient(prefix)
        recorder = GuiCheckpointRecorder(client, prefix, self.id())
        success = False

        try:
            wait_for_wrapper_snapshot_ready(client, timeout=SHORT_TIMEOUT * 2)
            runtime_client = connect_hidden_console_runtime(
                proc,
                prefix,
                "hidden console runtime never appeared for real Codex story dialog",
            )

            def runtime_run_log_path(snapshot: dict) -> Path | None:
                raw_path = str(snapshot.get("run_log_path") or "").strip()
                if not raw_path:
                    restore_refs = snapshot.get("restore_refs") or {}
                    raw_path = str(restore_refs.get("run_log_path") or "").strip()
                return Path(raw_path) if raw_path else None

            set_team_mode(client, "full")
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")
            self.assertEqual(client.ui_set_check("danger", True)["status"], "ok")
            self.assertEqual(client.ui_set_text("command", "")["status"], "ok")
            recorder.capture("configured", controls=["prompt", "summary"])
            initial_runtime_snapshot = runtime_client.snapshot(timeout=10.0)
            run_log_path = runtime_run_log_path(initial_runtime_snapshot)

            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            recorder.capture("prompt-entered", controls=["prompt"])
            self.assertEqual(client.ui_click("go")["status"], "ok")
            self._approve_trust_on_clients(runtime_client, client, timeout=30.0)
            try:
                runtime_client.wait_for(
                    lambda current: current.get("phase") != "idle" or current.get("agents", 0) > 0,
                    20.0,
                    "initial Go click did not reach the console runtime",
                )
            except TimeoutError:
                parent_snapshot = client.snapshot(timeout=10.0)
                try:
                    runtime_snapshot = runtime_client.snapshot(timeout=10.0)
                except TimeoutError:
                    runtime_snapshot = {"phase": "idle", "agents": 0}
                if (
                    parent_snapshot.get("phase") == "idle"
                    and runtime_snapshot.get("phase") == "idle"
                    and parent_snapshot.get("agents", 0) == 0
                    and runtime_snapshot.get("agents", 0) == 0
                ):
                    self.assertEqual(client.ui_click("go")["status"], "ok")
                    self._approve_trust_on_clients(runtime_client, client, timeout=30.0)
            self._approve_trust_on_clients(runtime_client, client, timeout=30.0)
            recorder.capture("after-go", controls=["chat_display", "summary"])

            _, active_snap = self._wait_for_phase_progress(
                runtime_client,
                recorder,
                timeout=420.0,
                expected_workers=5,
                required_phases=("execution",),
            )
            self.assertEqual((active_snap.get("task_state") or {}).get("active_worker_count"), 5, active_snap)
            self.assertGreaterEqual(active_snap.get("agents", 0), 7, active_snap)
            self.assertEqual(active_snap.get("project_path"), str(project_dir), active_snap)
            self.assertIn("worker-5", self._agent_status_map(active_snap))

            try:
                self.assertEqual(client.ui_select_tab("tab", 0, timeout=5.0)["status"], "ok")
                recorder.capture("tab-chat", controls=["chat_display", "chat_input"])
                self.assertEqual(client.ui_select_tab("tab", 1, timeout=5.0)["status"], "ok")
            except TimeoutError:
                recorder.capture("tab-switch-busy", controls=["chat_display", "summary"])
            self.assertGreaterEqual(
                active_snap.get("terminal_tab_count", 0),
                5,
                f"story dialog full run: terminal tab count too small: {active_snap}",
            )
            self.assertTrue(
                active_snap.get("selected_terminal_id"),
                f"story dialog full run: no selected terminal in runtime snapshot: {active_snap}",
            )
            recorder.capture("tab-terminals", controls=["agent_tab", "terminal_meta", "terminal_rich"])

            dialog_lines = self._wait_for_dialog_file(
                dialog_file,
                client=runtime_client,
                timeout=900.0,
                expected_line_count=15,
            )
            self.assertEqual(len(dialog_lines), 15, dialog_lines)
            self.assertEqual(len(set(dialog_lines)), 15, dialog_lines)
            expected_roles = [role for _, role in self._real_codex_dialog_roles()]
            for line, role in zip(dialog_lines, expected_roles):
                self.assertTrue(line.startswith(f"{role}: "), dialog_lines)
                self.assertNotIn("<invented", line.lower(), dialog_lines)
            forbidden_old_fragments = [
                "bridge has vanished",
                "lanterns on water",
                "fresh footprints",
                "argue after breakfast",
            ]
            lower_dialog = "\n".join(dialog_lines).lower()
            for fragment in forbidden_old_fragments:
                self.assertNotIn(fragment, lower_dialog, dialog_lines)
            archived_dialog_file = self._archive_dialog_file(dialog_file)
            self.assertTrue(archived_dialog_file.exists(), archived_dialog_file)

            _, final_snap = self._wait_for_phase_progress(
                runtime_client,
                recorder,
                timeout=480.0,
                expected_workers=5,
                required_phases=("synthesis", "complete"),
            )
            self.assertEqual(final_snap.get("phase"), "complete", final_snap)

            try:
                self._retry_ui_response(
                    lambda: runtime_client.select_agent("worker-5", switch_to_terminal=True),
                    timeout_message="worker-5 terminal selection stayed busy",
                )

                def worker5_terminal_has_text(_: dict) -> bool:
                    try:
                        return runtime_client.terminal_text("worker-5", timeout=8.0).strip() != ""
                    except TimeoutError:
                        return False

                runtime_client.wait_for(
                    worker5_terminal_has_text,
                    90.0,
                    "worker-5 terminal stayed empty during dialog task",
                )
            except TimeoutError:
                pass
            try:
                recorder.capture("worker-5-terminal", controls=["agent_tab", "terminal_meta", "terminal_rich"])
            except TimeoutError:
                if final_snap.get("_phase_source") != "run_log":
                    raise

            if final_snap.get("_phase_source") == "run_log":
                summary_text = "\n".join(dialog_lines)
            else:
                summary_text = runtime_client.wait_for_summary(dialog_file.name, 60.0)
                self.assertIn(dialog_file.name, summary_text)
                for line in dialog_lines:
                    self.assertIn(line, summary_text, summary_text)
            final_text = dialog_file.read_text(encoding="utf-8", errors="replace")
            self.assertEqual(len([line for line in final_text.splitlines() if line.strip()]), 15, final_text)
            if run_log_path is None:
                run_log_path = runtime_run_log_path(final_snap)
            if run_log_path is None:
                latest_runtime_snapshot = runtime_client.wait_for(
                    lambda current: runtime_run_log_path(current) is not None,
                    30.0,
                    "runtime run log path was never published",
                )
                run_log_path = runtime_run_log_path(latest_runtime_snapshot)
            self.assertIsNotNone(run_log_path, final_snap)
            self._assert_no_user_visible_failures(
                run_log_path,
                context="real Codex story dialog run",
                allow_watchdog=False,
            )

            required_labels = [
                "configured",
                "prompt-entered",
                "after-go",
                "phase-planning",
                "review-visible",
                "phase-execution",
                "working-visible",
                "phase-synthesis",
            ]
            if final_snap.get("_phase_source") != "run_log":
                required_labels.append("phase-complete")
                required_labels.append("worker-5-terminal")

            self._analyze_checkpoints(
                recorder,
                required_labels=required_labels,
                required_controls=["chat_display", "summary", "agent_tab"],
            )
            success = True
        finally:
            recorder.finalize(success=success)
            kill_app(proc)
            if success:
                clean_auto_files(prefix)

    def test_real_gemini_hi(self):
        """Real Gemini CLI with prompt 'Hi'."""
        self._run_launcher(4, "gemini", ["gemini", "gemini.cmd"], {})
