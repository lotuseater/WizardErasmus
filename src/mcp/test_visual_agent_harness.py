import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace


SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "visual_agent_harness.py"
SPEC = importlib.util.spec_from_file_location("visual_agent_harness", SCRIPT_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("visual_agent_harness", MODULE)
SPEC.loader.exec_module(MODULE)


def test_resolve_vscode_launch_binary_prefers_cli_on_macos(monkeypatch):
    cli = Path("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code")
    monkeypatch.setattr(MODULE.sys, "platform", "darwin")

    resolved = MODULE.resolve_vscode_launch_binary(cli)

    assert resolved == cli.resolve()


def test_matching_vscode_processes_filters_for_isolated_user_data_dir(monkeypatch):
    user_data_dir = "/tmp/harness/user-data"

    def fake_run(argv, capture_output, text, check):
        assert argv == ["ps", "axww", "-o", "pid=", "-o", "command="]
        return SimpleNamespace(
            stdout=(
                f" 4100 /Applications/Visual Studio Code.app/Contents/MacOS/Code "
                f"--user-data-dir {user_data_dir} --extensions-dir /tmp/ext\n"
                " 4101 /Applications/Visual Studio Code.app/Contents/MacOS/Code "
                "--user-data-dir /Users/oleh/Library/Application Support/Code\n"
                f" 4102 helper --user-data-dir={user_data_dir} --type=renderer\n"
            ),
            returncode=0,
        )

    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

    matches = MODULE.matching_vscode_processes(user_data_dir)

    assert [item["pid"] for item in matches] == [4100, 4102]


def test_extension_sources_for_suite_are_scoped(monkeypatch, tmp_path):
    local_one = tmp_path / "wizard-erasmus"
    local_two = tmp_path / "wizard-harness-control"
    openai = tmp_path / "openai.chatgpt-1.2.3"
    claude = tmp_path / "anthropic.claude-code-9.8.7"
    for path in (local_one, local_two, openai, claude):
        path.mkdir()
    monkeypatch.setattr(MODULE, "LOCAL_EXTENSIONS", [local_one, local_two])
    monkeypatch.setattr(
        MODULE,
        "latest_matching_extension",
        lambda pattern: openai if pattern == MODULE.OPENAI_EXTENSION_GLOB else claude,
    )

    wizard_sources = MODULE.extension_sources_for_suite("wizard")
    codex_sources = MODULE.extension_sources_for_suite("codex")
    claude_sources = MODULE.extension_sources_for_suite("claude")
    team_app_sources = MODULE.extension_sources_for_suite("team-app")

    assert wizard_sources == [local_one, local_two]
    assert codex_sources == [local_one, local_two, openai]
    assert claude_sources == [local_one, local_two, claude]
    assert team_app_sources == [local_one, local_two]


def test_prepare_local_extensions_for_staging_compiles_local_typescript_extensions(monkeypatch, tmp_path):
    local_extension = tmp_path / "wizard-erasmus"
    local_extension.mkdir()
    (local_extension / "package.json").write_text(json.dumps({
        "scripts": {
            "compile": "tsc -p ./",
        },
    }), encoding="utf-8")
    other_extension = tmp_path / "wizard-harness-control"
    other_extension.mkdir()
    (other_extension / "package.json").write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setattr(MODULE, "LOCAL_EXTENSIONS", [local_extension, other_extension])
    monkeypatch.setattr(MODULE.shutil, "which", lambda name: "/opt/homebrew/bin/npm" if name == "npm" else None)
    calls = []

    def fake_run(argv, cwd, check, capture_output, text):
        calls.append((tuple(argv), cwd, check, capture_output, text))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

    MODULE.prepare_local_extensions_for_staging([local_extension, other_extension])

    assert calls == [
        (("/opt/homebrew/bin/npm", "run", "compile"), str(local_extension), True, True, True),
    ]


def test_suite_requests_for_returns_expected_steps():
    wizard_steps = MODULE.suite_requests_for("wizard")
    assert [action for action, _ in wizard_steps] == [
        "openWizardShell",
        "launchWizardRuntime",
        "refreshWizardShell",
        "startWizardSession",
        "waitForWizardCondition",
        "inspectWizardState",
        "sendWizardFollowUp",
        "selectWizardFirstWorkerAgent",
        "sendWizardTerminalText",
        "waitForWizardCondition",
        "inspectWizardState",
        "setWizardTerminalTrace",
        "forceWizardOversight",
        "runWizardHealthSweep",
        "flushWizardSnapshot",
        "inspectWizardState",
        "closeWizardRuntime",
        "restoreLatestWizardSession",
        "waitForWizardCondition",
        "inspectWizardState",
        "sendWizardFollowUp",
        "sendWizardTerminalText",
        "inspectWizardState",
        "inspectWizardShellPresentation",
        "executeCommand",
        "executeCommand",
        "inspectWizardSessionTree",
        "executeCommand",
        "inspectWizardSessionTree",
        "executeCommand",
        "invokeWizardTreePrimaryAction",
        "invokeWizardTreePrimaryAction",
        "invokeWizardTreePrimaryAction",
        "getWindowState",
    ]
    assert json.loads(wizard_steps[3][1])["prompt"]
    assert json.loads(wizard_steps[4][1])["condition"] == "workers_ready"
    assert json.loads(wizard_steps[6][1])["prompt"]
    assert wizard_steps[7][1] == ""
    assert json.loads(wizard_steps[8][1])["text"] == "status from selected worker"
    assert json.loads(wizard_steps[9][1])["condition"] == "worker_progress_ready"
    assert json.loads(wizard_steps[11][1])["enabled"] is True
    assert wizard_steps[17][0] == "restoreLatestWizardSession"
    assert json.loads(wizard_steps[18][1])["condition"] == "restore_ready"
    assert json.loads(wizard_steps[20][1])["prompt"]
    assert json.loads(wizard_steps[21][1])["text"] == "status after restore"
    actions = [action for action, _ in wizard_steps]
    first_tree = actions.index("inspectWizardSessionTree")
    assert json.loads(wizard_steps[first_tree - 2][1])["command"] == "wizard-erasmus.openSelectedAgentTerminal"
    assert json.loads(wizard_steps[first_tree - 1][1])["command"] == "wizard-erasmus.inspectAgentTerminal"
    assert actions[first_tree + 1] == "executeCommand"
    assert actions[first_tree + 2] == "inspectWizardSessionTree"
    assert actions[first_tree + 3] == "executeCommand"
    assert json.loads(wizard_steps[first_tree + 1][1])["command"] == "wizard-erasmus.showAttentionAgents"
    assert json.loads(wizard_steps[first_tree + 3][1])["command"] == "wizard-erasmus.showAllAgents"
    assert json.loads(wizard_steps[-4][1])["contextValue"] == "wizard-agent"
    assert json.loads(wizard_steps[-3][1])["contextValue"] == "wizard-active-instance"
    assert json.loads(wizard_steps[-2][1])["contextValue"] == "wizard-restore"
    assert [action for action, _ in MODULE.suite_requests_for("codex")] == ["openCodexSidebar", "newCodexChat", "getWindowState"]
    assert [action for action, _ in MODULE.suite_requests_for("claude")] == ["openClaudeSidebar", "newClaudeConversation", "focusClaude", "getWindowState"]
    assert [action for action, _ in MODULE.suite_requests_for("team-app")] == ["snapshot", "inspect"]


def test_suite_requests_for_can_seed_a_codex_first_wizard_profile():
    wizard_steps = MODULE.suite_requests_for("wizard", {
        "wizard_launcher": "codex",
        "wizard_model": "gpt-5.4",
        "wizard_reasoning_effort": "high",
    })

    assert wizard_steps[3][0] == "setWizardStartupProfile"
    assert json.loads(wizard_steps[3][1]) == {
        "launcherPreset": "codex",
        "command": "codex",
        "model": "gpt-5.4",
        "reasoningEffort": "high",
        "dangerousMode": True,
    }
    assert wizard_steps[4][0] == "startWizardSession"


def test_command_launch_records_processes_and_control_state(monkeypatch, tmp_path):
    run_root = tmp_path / "wizard-run"
    (run_root / "logs").mkdir(parents=True)
    state = {
        "run_root": str(run_root),
        "workspace_file": str(run_root / "workspace" / "session.code-workspace"),
        "user_data_dir": str(run_root / "user-data"),
        "extensions_dir": str(run_root / "extensions"),
        "vscode_cli": "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
    }
    (run_root / "workspace").mkdir()
    (run_root / "user-data").mkdir()
    (run_root / "extensions").mkdir()
    MODULE.write_json(run_root / "state.json", state)

    class DummyProcess:
        def __init__(self, pid):
            self.pid = pid

    monkeypatch.setattr(
        MODULE.subprocess,
        "Popen",
        lambda *args, **kwargs: DummyProcess(4242),
    )
    monkeypatch.setattr(
        MODULE,
        "wait_for_launch_state",
        lambda run_root_arg, state_arg, timeout: {
            "processes": [{"pid": 5001, "command": "Code --user-data-dir /tmp"}],
            "control_state": {"status": "ready"},
            "control_ready": True,
        },
    )

    rc = MODULE.command_launch(SimpleNamespace(run_root=str(run_root), timeout=0.5))

    saved = MODULE.load_state(run_root)
    assert rc == 0
    assert saved["launch_pid"] == 4242
    assert saved["launch_control_ready"] is True
    assert saved["launch_control_state"]["status"] == "ready"
    assert saved["launch_detected_processes"][0]["pid"] == 5001
    assert saved["launch_command"][0] == state["vscode_cli"]
    assert Path(saved["launch_stdout_path"]).exists()
    assert Path(saved["launch_stderr_path"]).exists()


def test_command_launch_dispatches_team_app_lane(monkeypatch, tmp_path):
    run_root = tmp_path / "team-app-run"
    run_root.mkdir(parents=True)
    MODULE.write_json(run_root / "state.json", {
        "suite": "team-app",
    })

    class DummyProcess:
        def __init__(self, pid):
            self.pid = pid

    monkeypatch.setattr(
        MODULE,
        "launch_team_app",
        lambda run_root_arg, state_arg, timeout: (
            DummyProcess(5150),
            {
                "launch_command": ["/tmp/wizard_team_app"],
                "detected_processes": [{"pid": 5150, "command": "/tmp/wizard_team_app"}],
                "control_ready": True,
                "launch_snapshot": {"status": "ok"},
                "stdout_log": str(run_root / "logs" / "launch.stdout.log"),
                "stderr_log": str(run_root / "logs" / "launch.stderr.log"),
            },
        ),
    )

    rc = MODULE.command_launch(SimpleNamespace(run_root=str(run_root), timeout=1.0))

    saved = MODULE.load_state(run_root)
    assert rc == 0
    assert saved["launch_pid"] == 5150
    assert saved["launch_control_state"]["status"] == "ok"
    assert saved["launch_detected_processes"][0]["pid"] == 5150


def test_command_run_suite_executes_ping_then_suite_actions(monkeypatch, tmp_path):
    run_root = tmp_path / "wizard-run"
    run_root.mkdir(parents=True)
    MODULE.write_json(run_root / "state.json", {
        "suite": "codex",
        "last_request_seq": 0,
    })

    calls = []

    def fake_send_request(run_root_arg, request_path, response_path, next_seq, action, args_json, timeout):
        calls.append((next_seq, action, args_json))
        return {
            "status": "ok",
            "seq": next_seq,
            "action": action,
        }

    monkeypatch.setattr(MODULE, "_send_request", fake_send_request)

    rc = MODULE.command_run_suite(SimpleNamespace(run_root=str(run_root), timeout=1.0))

    saved = MODULE.load_state(run_root)
    assert rc == 0
    assert calls == [
        (1, "ping", ""),
        (2, "openCodexSidebar", ""),
        (3, "newCodexChat", ""),
        (4, "getWindowState", ""),
    ]
    assert saved["last_request_seq"] == 4


def test_wait_for_wizard_condition_polls_until_workers_are_ready(monkeypatch, tmp_path):
    run_root = tmp_path / "wizard-run"
    run_root.mkdir(parents=True)
    request_path = run_root / "control" / "request.json"
    response_path = run_root / "control" / "responses.jsonl"
    attempts = []

    def fake_send_request(run_root_arg, request_path_arg, response_path_arg, next_seq, action, args_json, timeout):
        attempts.append((next_seq, action, args_json))
        payload = {
            "status": "ok",
            "seq": next_seq,
            "action": action,
            "payload": {
                "executed": "wizard-erasmus.inspectState",
                "result": {
                    "state": {
                        "connected": True,
                        "sessionTitle": "Runtime Session",
                        "agents": [],
                        "recentRestoreSessions": [],
                    },
                    "runtimeDiagnostics": {
                        "processRegistryIds": [],
                    },
                },
            },
        }
        if len(attempts) >= 2:
            payload["payload"]["result"]["state"]["agents"] = [
                {"id": "worker-1"},
                {"id": "worker-2"},
                {"id": "worker-3"},
            ]
            payload["payload"]["result"]["runtimeDiagnostics"]["processRegistryIds"] = [
                "worker-1",
                "worker-2",
                "worker-3",
            ]
        return payload

    monkeypatch.setattr(MODULE, "_send_request", fake_send_request)
    monkeypatch.setattr(MODULE.time, "sleep", lambda _: None)

    next_seq, result = MODULE._wait_for_wizard_condition(
        run_root,
        request_path,
        response_path,
        4,
        2.0,
        "workers_ready",
    )

    assert next_seq == 6
    assert result["status"] == "ok"
    assert result["payload"]["condition"] == "workers_ready"
    assert result["payload"]["result"]["workerIds"] == ["worker-1", "worker-2", "worker-3"]
    assert [call[1] for call in attempts] == ["inspectWizardState", "inspectWizardState"]


def test_command_run_suite_handles_wizard_wait_steps(monkeypatch, tmp_path):
    run_root = tmp_path / "wizard-run"
    run_root.mkdir(parents=True)
    MODULE.write_json(run_root / "state.json", {
        "suite": "wizard",
        "last_request_seq": 0,
    })

    calls = []

    def fake_send_request(run_root_arg, request_path, response_path, next_seq, action, args_json, timeout):
        calls.append((next_seq, action, args_json))
        return {
            "status": "ok",
            "seq": next_seq,
            "action": action,
            "payload": {"executed": action, "result": {}},
        }

    def fake_wait(run_root_arg, request_path, response_path, next_seq, timeout, condition):
        calls.append((next_seq + 1, "waitForWizardCondition", condition))
        return next_seq + 1, {
            "status": "ok",
            "seq": next_seq + 1,
            "action": "waitForWizardCondition",
            "payload": {
                "executed": "wizard-wait-condition",
                "condition": condition,
                "result": {},
            },
        }

    monkeypatch.setattr(MODULE, "_send_request", fake_send_request)
    monkeypatch.setattr(MODULE, "_wait_for_wizard_condition", fake_wait)
    monkeypatch.setattr(MODULE, "validate_suite_results", lambda run_root_arg, suite, results: {"ok": True})

    rc = MODULE.command_run_suite(SimpleNamespace(run_root=str(run_root), timeout=1.0))

    saved = MODULE.load_state(run_root)
    assert rc == 0
    assert calls[0] == (1, "ping", "")
    assert any(call[1] == "waitForWizardCondition" and call[2] == "workers_ready" for call in calls)
    assert any(call[1] == "waitForWizardCondition" and call[2] == "worker_progress_ready" for call in calls)
    assert any(call[1] == "waitForWizardCondition" and call[2] == "restore_ready" for call in calls)
    assert saved["last_request_seq"] == len(calls)


def test_validate_suite_results_accepts_harness_local_wizard_instance(tmp_path):
    run_root = tmp_path / "wizard-run"
    team_app_root = run_root / "team-app"
    harness_instance = team_app_root / "_wizard_ext_abc" / "transient"
    harness_instance.mkdir(parents=True)

    validation = MODULE.validate_suite_results(run_root, "wizard", [
        {
            "action": "startWizardSession",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.beginSessionWithPrompt",
                "result": {
                    "accepted": True,
                    "action": "start-session",
                },
            },
        },
        {
            "action": "waitForWizardCondition",
            "status": "ok",
            "payload": {
                "executed": "wizard-wait-condition",
                "condition": "workers_ready",
                "result": {
                    "workerIds": ["worker-1", "worker-2", "worker-3"],
                },
            },
        },
        {
            "action": "sendWizardFollowUp",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.beginFollowUpWithPrompt",
                "result": {
                    "accepted": True,
                    "action": "send-follow-up",
                },
            },
        },
        {
            "action": "sendWizardFollowUp",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.beginFollowUpWithPrompt",
                "result": {
                    "accepted": True,
                    "action": "send-follow-up",
                },
            },
        },
        {
            "action": "selectWizardFirstWorkerAgent",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.selectTerminalAgent",
                "agentId": "worker-1",
                "backend": "local-process",
                "result": None,
            },
        },
        {
            "action": "waitForWizardCondition",
            "status": "ok",
            "payload": {
                "executed": "wizard-wait-condition",
                "condition": "worker_progress_ready",
                "result": {
                    "terminalProgressSeen": True,
                    "terminalTextCount": 1,
                },
            },
        },
        {
            "action": "inspectWizardState",
            "payload": {
                "executed": "wizard-erasmus.inspectState",
                "result": {
                        "state": {
                            "runtimeMode": "extension",
                            "terminalShowLowSignal": True,
                            "selectedTerminalAgentId": "worker-1",
                            "recentRestoreSessions": [
                                {
                                    "statePath": str(team_app_root / "embedded-sessions" / "session.json"),
                                },
                            ],
                            "activeInstances": [
                                {
                                    "artifact_dir": str(harness_instance),
                                "cmd_path": str(harness_instance / "cmd.json"),
                                "resp_path": str(harness_instance / "resp.jsonl"),
                                "events_path": str(harness_instance / "events.jsonl"),
                                "run_artifact_dir": str(team_app_root / "_wizard_ext_abc" / "runs"),
                            },
                        ],
                        "recentRestoreCount": 1,
                        "agents": [
                            {
                                "id": "wizard-main",
                                "backend": "stored-state",
                                "approvalState": "",
                            },
                            {
                                "id": "worker-1",
                                "backend": "local-process",
                                "approvalState": "running locally",
                            },
                            {
                                "id": "worker-2",
                                "backend": "local-process",
                                "approvalState": "running locally",
                            },
                            {
                                "id": "worker-3",
                                "backend": "local-process",
                                "approvalState": "running locally",
                            },
                        ],
                    },
                    "runtimeDiagnostics": {
                        "processRegistryIds": ["worker-1", "worker-2", "worker-3"],
                        "persistedSessionPaths": [str(team_app_root / "embedded-sessions" / "session.json")],
                    },
                    "terminals_by_agent": {
                        "worker-1": "Reading additional input from stdin...\n\nexec\n/bin/zsh -lc \"sed -n '1,120p' src/team_app/team_types.h\"\nsucceeded in 0ms:",
                    },
                    "inspect": {
                        "terminals_by_agent": {
                            "worker-1": "Reading additional input from stdin...\n\nexec\n/bin/zsh -lc \"sed -n '1,120p' src/team_app/team_types.h\"\nsucceeded in 0ms:",
                        },
                    },
                },
            },
        },
        {
            "action": "forceWizardOversight",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.forceOversight",
                "result": None,
            },
        },
        {
            "action": "runWizardHealthSweep",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.runRuntimeHealthSweep",
                "result": None,
            },
        },
        {
            "action": "closeWizardRuntime",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.closeInstance",
                "result": {
                    "connected": False,
                    "statusLine": "The in-editor Wizard runtime is paused.",
                    "runtimeMode": "extension",
                },
            },
        },
        {
            "action": "restoreLatestWizardSession",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.restoreLatestSession",
                "result": {
                    "connected": True,
                    "sessionTitle": "Runtime Session",
                    "runtimeMode": "extension",
                },
            },
        },
        {
            "action": "waitForWizardCondition",
            "status": "ok",
            "payload": {
                "executed": "wizard-wait-condition",
                "condition": "restore_ready",
                "result": {
                    "recentRestoreCount": 1,
                },
            },
        },
        {
            "action": "flushWizardSnapshot",
            "status": "ok",
            "payload": {
                "executed": "wizard-erasmus.flushRuntimeSnapshot",
                "result": None,
            },
        },
        {
            "action": "inspectWizardShellPresentation",
            "payload": {
                "executed": "wizard-erasmus.inspectShellPresentation",
                "result": {
                    "viewResolved": True,
                    "renderedHtmlLength": 3200,
                    "renderedHtmlSummary": {
                        "hasHeroSection": True,
                        "hasRuntimeToolbar": True,
                        "hasRuntimeGuidanceSection": True,
                        "hasStartupDefaultsSection": True,
                        "hasStartupLauncherHelp": True,
                        "hasPromptSection": True,
                        "hasChatSection": True,
                        "hasSummarySection": True,
                        "hasHealthRecoverySection": True,
                        "hasRecoveryQueueDetail": True,
                        "hasLiveProgressSection": True,
                        "hasTerminalSection": True,
                        "hasPrimaryLaunchControl": True,
                        "hasSecondaryLaunchControl": True,
                        "hasTerminalSelectorControl": True,
                        "hasLiveLaneCards": True,
                        "liveLaneCardCount": 3,
                        "hasLiveLaneFocusControls": True,
                        "liveLaneTerminalShortcutCount": 3,
                        "showsLiveLaneAssignments": True,
                        "showsRuntimeModeLabel": True,
                        "showsGuidanceStatusSnippet": True,
                        "showsGuidanceNextActionSnippet": True,
                        "showsGuidanceRecoverySnippet": True,
                        "showsSelectedTerminalAgent": True,
                        "showsLatestChatSnippet": True,
                        "showsSummarySnippet": True,
                        "showsLiveProgressSnippet": True,
                        "showsTerminalSnippet": True,
                        "showsSelectedAgentAssignmentSnippet": False,
                        "showsSelectedAgentReviewSnippet": False,
                        "contentEvidenceCount": 3,
                    },
                        "presentation": {
                            "sessionTitle": "Runtime Session",
                            "runtimeModeLabel": "in-editor extension runtime",
                            "prefersInEditorShell": True,
                            "primaryLaunchLabel": "Start In-Editor Runtime",
                            "secondaryLaunchLabel": "Attach Local Session",
                            "hasRuntimeGuidance": True,
                            "guidanceSeverity": "watch",
                            "guidanceStatusSnippet": "worker-1 paused: waiting for connectivity before retrying.",
                            "guidanceNextActionSnippet": "No action is needed right now; this lane will auto-retry when the network recovers.",
                            "guidanceRecoverySnippet": "Recovery is automatic unless the same lane fails repeatedly.",
                            "selectedAgentTitle": "worker 1",
                            "hasStartupPanel": True,
                            "startupLauncherPreset": "codex",
                            "hasTerminalSelector": True,
                            "terminalSelectableCount": 2,
                            "hasChatPanel": True,
                            "chatHasContent": True,
                            "chatPlaceholderVisible": False,
                            "hasSummaryPanel": True,
                            "summaryHasContent": True,
                            "summaryPlaceholderVisible": False,
                            "hasLiveProgressPanel": True,
                            "liveLaneCount": 3,
                            "hasTerminalPanel": True,
                            "terminalHasContent": True,
                            "terminalPlaceholderVisible": False,
                            "recentRestoreCount": 1,
                        },
                    },
                },
        },
        {
            "action": "executeCommand",
            "payload": {
                "executed": "wizard-erasmus.inspectAgentTerminal",
                "result": {
                    "open": True,
                    "visible": True,
                    "agentId": "worker-1",
                    "title": "Agent Terminal: worker 1",
                    "mode": "local-live",
                    "canSendInput": True,
                    "canStop": True,
                    "canRestart": True,
                    "canRefresh": True,
                    "canToggleTrace": True,
                    "traceVisible": True,
                    "outputLength": 120,
                    "lineCount": 6,
                },
            },
        },
        {
            "action": "inspectWizardSessionTree",
            "payload": {
                "executed": "wizard-erasmus.inspectSessionTree",
                "result": {
                    "rootItems": [
                        {
                            "label": "Runtime Session",
                            "description": "running · extension",
                            "contextValue": "wizard-session-root",
                            "tooltip": "Runtime status: Connected",
                            "command": "wizard-erasmus.openMainView",
                            "commandTitle": "Open In-Editor Runtime Shell",
                            "commandArguments": [],
                            "depth": 0,
                            "childCount": 0,
                        },
                    ],
                    "session": {
                        "label": "Runtime Session",
                        "description": "running · extension",
                        "contextValue": "wizard-session-root",
                        "tooltip": "Runtime status: Connected",
                        "command": "wizard-erasmus.openMainView",
                        "commandTitle": "Open In-Editor Runtime Shell",
                        "commandArguments": [],
                        "depth": 0,
                        "childCount": 0,
                    },
                    "activeInstances": [
                        {
                            "label": "instance-1",
                            "description": "extension · running",
                            "contextValue": "wizard-active-instance",
                            "tooltip": "/tmp/cmd.json",
                            "command": "wizard-erasmus.attachActiveInstance",
                            "commandTitle": "Attach Active Instance",
                            "commandArguments": ["instance-1"],
                            "depth": 0,
                            "childCount": 0,
                        },
                    ],
                    "agents": [
                        {
                            "label": "Erasmus",
                            "description": "running",
                            "contextValue": "wizard-agent",
                            "tooltip": "",
                            "command": "wizard-erasmus.focusAgent",
                            "commandTitle": "Focus Agent",
                            "commandArguments": ["erasmus"],
                            "depth": 0,
                            "childCount": 1,
                        },
                        {
                            "label": "worker 1",
                            "description": "blocked · needs attention",
                            "contextValue": "wizard-agent",
                            "tooltip": "Needs review",
                            "command": "wizard-erasmus.focusAgent",
                            "commandTitle": "Focus Agent",
                            "commandArguments": ["worker-1"],
                            "depth": 1,
                            "childCount": 0,
                        },
                    ],
                    "restores": [
                        {
                            "label": "Runtime Session",
                            "description": "saved",
                            "contextValue": "wizard-restore",
                            "tooltip": "/tmp/restore.json",
                            "command": "wizard-erasmus.restoreSessionFromEntry",
                            "commandTitle": "Restore Session",
                            "commandArguments": ["/tmp/restore.json"],
                            "depth": 0,
                            "childCount": 0,
                        },
                    ],
                },
            },
        },
        {
            "action": "invokeWizardTreePrimaryAction",
            "status": "ok",
            "payload": {
                "executed": "wizard-tree-primary-action",
                "sourceContextValue": "wizard-agent",
                "sourceLabel": "Erasmus",
                "sourceCommand": "wizard-erasmus.focusAgent",
                "sourceCommandArguments": ["erasmus"],
                "result": None,
            },
        },
        {
            "action": "invokeWizardTreePrimaryAction",
            "status": "ok",
            "payload": {
                "executed": "wizard-tree-primary-action",
                "sourceContextValue": "wizard-active-instance",
                "sourceLabel": "instance-1",
                "sourceCommand": "wizard-erasmus.attachActiveInstance",
                "sourceCommandArguments": ["instance-1"],
                "result": None,
            },
        },
        {
            "action": "invokeWizardTreePrimaryAction",
            "status": "ok",
            "payload": {
                "executed": "wizard-tree-primary-action",
                "sourceContextValue": "wizard-restore",
                "sourceLabel": "Runtime Session",
                "sourceCommand": "wizard-erasmus.restoreSessionFromEntry",
                "sourceCommandArguments": ["/tmp/restore.json"],
                "result": None,
            },
        },
    ])

    assert validation["ok"] is True
    assert validation["workers_wait_ok"] is True
    assert validation["restore_wait_ok"] is True
    assert validation["runtime_mode_ok"] is True
    assert validation["terminal_trace_enabled"] is True
    assert validation["selected_terminal_ok"] is True
    assert validation["start_session_ok"] is True
    assert validation["follow_up_ok"] is True
    assert validation["select_first_worker_ok"] is True
    assert validation["local_worker_count"] == 3
    assert validation["running_local_workers_ok"] is True
    assert validation["worker_process_registry_ok"] is True
    assert validation["worker_processes_match_state"] is True
    assert validation["persisted_snapshot_ok"] is True
    assert validation["shell_view_resolved"] is True
    assert validation["startup_panel_ok"] is True
    assert validation["startup_launcher_present"] is True
    assert validation["startup_launcher_codex_ok"] is True
    assert validation["in_editor_launch_labels_ok"] is True
    assert validation["terminal_selector_ok"] is True
    assert validation["rendered_html_summary_ok"] is True
    assert validation["live_lane_cards_ok"] is True
    assert validation["live_lane_assignments_ok"] is True
    assert validation["live_lane_focus_controls_ok"] is True
    assert validation["rendered_terminal_selector_ok"] is True
    assert validation["rendered_content_evidence_ok"] is True
    assert validation["rendered_terminal_lane_ok"] is True
    assert validation["agent_terminal_open_ok"] is True
    assert validation["agent_terminal_visible_ok"] is True
    assert validation["agent_terminal_mode_ok"] is True
    assert validation["agent_terminal_agent_ok"] is True
    assert validation["agent_terminal_controls_ok"] is True
    assert validation["stdin_wait_banner_seen"] is True
    assert validation["terminal_progress_seen"] is True
    assert validation["stdin_wait_banner_ok"] is True
    assert validation["meaningful_shell_content"] is True
    assert validation["tree_root_ok"] is True
    assert validation["tree_agents_ok"] is True
    assert validation["tree_active_instances_ok"] is True
    assert validation["tree_session_summary_ok"] is True
    assert validation["tree_session_matches_shell"] is True
    assert validation["tree_active_count_matches_shell"] is True
    assert validation["tree_selected_agent_visible"] is True
    assert validation["tree_agent_action_ok"] is True
    assert validation["tree_instance_action_ok"] is True
    assert validation["tree_restores_ok"] is True
    assert validation["tree_restore_action_ok"] is True
    assert validation["restored_session_visible"] is True
    assert validation["harness_local_instance"] is True
    assert validation["runtime_actions_ok"] is True
    assert validation["close_runtime_state_ok"] is True
    assert validation["restore_runtime_state_ok"] is True
    assert validation["intentional_shutdown_noise_ok"] is True


def test_validate_suite_results_rejects_nonlocal_wizard_instance(tmp_path):
    run_root = tmp_path / "wizard-run"

    validation = MODULE.validate_suite_results(run_root, "wizard", [
        {
            "action": "inspectWizardState",
            "payload": {
                "executed": "wizard-erasmus.inspectState",
                "result": {
                    "state": {
                        "runtimeMode": "standalone",
                        "terminalShowLowSignal": False,
                        "selectedTerminalAgentId": "",
                        "recentResultSummary": "worker-1 error",
                        "lastActivityEvent": "worker_failed",
                        "activeInstances": [
                            {
                                "artifact_dir": "/tmp/wizard_team_app/transient/foreign",
                                "cmd_path": "/tmp/wizard_team_app/transient/foreign/cmd.json",
                                "resp_path": "/tmp/wizard_team_app/transient/foreign/resp.jsonl",
                                "events_path": "/tmp/wizard_team_app/transient/foreign/events.jsonl",
                                "run_artifact_dir": "/tmp/wizard_team_app/runs/foreign",
                            },
                        ],
                    },
                },
            },
        },
        {
            "action": "inspectWizardShellPresentation",
            "payload": {
                "executed": "wizard-erasmus.inspectShellPresentation",
                "result": {
                    "viewResolved": False,
                    "renderedHtmlLength": 0,
                    "renderedHtmlSummary": {
                        "hasHeroSection": False,
                        "hasRuntimeToolbar": False,
                        "hasRuntimeGuidanceSection": False,
                        "hasStartupDefaultsSection": False,
                        "hasStartupLauncherHelp": False,
                        "hasPromptSection": False,
                        "hasChatSection": False,
                        "hasSummarySection": False,
                        "hasHealthRecoverySection": False,
                        "hasRecoveryQueueDetail": False,
                        "hasTerminalSection": False,
                        "hasPrimaryLaunchControl": False,
                        "hasSecondaryLaunchControl": False,
                        "hasTerminalSelectorControl": False,
                        "showsRuntimeModeLabel": False,
                        "showsGuidanceStatusSnippet": False,
                        "showsGuidanceNextActionSnippet": False,
                        "showsGuidanceRecoverySnippet": False,
                        "showsSelectedTerminalAgent": False,
                        "showsLatestChatSnippet": False,
                        "showsSummarySnippet": False,
                        "showsTerminalSnippet": False,
                        "showsSelectedAgentAssignmentSnippet": False,
                        "showsSelectedAgentReviewSnippet": False,
                        "contentEvidenceCount": 0,
                    },
                    "presentation": {
                        "sessionTitle": "",
                        "runtimeModeLabel": "standalone",
                        "prefersInEditorShell": False,
                        "primaryLaunchLabel": "Start Runtime",
                        "secondaryLaunchLabel": "Start Additional Runtime",
                        "hasRuntimeGuidance": False,
                        "guidanceSeverity": "",
                        "guidanceStatusSnippet": "",
                        "guidanceNextActionSnippet": "",
                        "guidanceRecoverySnippet": "",
                        "selectedAgentTitle": "",
                        "hasStartupPanel": False,
                        "startupLauncherPreset": "",
                        "hasTerminalSelector": False,
                        "terminalSelectableCount": 0,
                        "hasChatPanel": True,
                        "chatHasContent": False,
                        "chatPlaceholderVisible": True,
                        "hasSummaryPanel": True,
                        "summaryHasContent": False,
                        "summaryPlaceholderVisible": True,
                        "hasTerminalPanel": True,
                        "terminalHasContent": False,
                        "terminalPlaceholderVisible": True,
                    },
                },
            },
        },
        {
            "action": "inspectWizardSessionTree",
            "payload": {
                "executed": "wizard-erasmus.inspectSessionTree",
                "result": {
                    "rootItems": [],
                    "session": None,
                    "activeInstances": [],
                    "agents": [],
                    "restores": [],
                },
            },
        },
        {
            "action": "executeCommand",
            "payload": {
                "executed": "wizard-erasmus.inspectAgentTerminal",
                "result": {
                    "open": False,
                    "visible": False,
                    "agentId": "",
                    "title": "",
                    "mode": "",
                    "canSendInput": False,
                    "canStop": False,
                    "canRestart": False,
                    "canRefresh": False,
                    "canToggleTrace": False,
                    "traceVisible": False,
                    "outputLength": 0,
                    "lineCount": 0,
                },
            },
        },
    ])

    assert validation["ok"] is False
    assert validation["terminal_trace_enabled"] is False
    assert validation["selected_terminal_ok"] is False
    assert validation["shell_view_resolved"] is False
    assert validation["harness_local_instance"] is False
    assert validation["in_editor_launch_labels_ok"] is True
    assert validation["rendered_html_summary_ok"] is False
    assert validation["live_lane_focus_controls_ok"] is False
    assert validation["rendered_terminal_selector_ok"] is True
    assert validation["rendered_content_evidence_ok"] is False
    assert validation["rendered_terminal_lane_ok"] is True
    assert validation["agent_terminal_open_ok"] is False
    assert validation["agent_terminal_visible_ok"] is False
    assert validation["agent_terminal_mode_ok"] is False
    assert validation["agent_terminal_agent_ok"] is True
    assert validation["agent_terminal_controls_ok"] is False
    assert validation["tree_root_ok"] is False
    assert validation["tree_agents_ok"] is False
    assert validation["tree_active_instances_ok"] is False
    assert validation["tree_session_summary_ok"] is False
    assert validation["tree_session_matches_shell"] is False
    assert validation["tree_active_count_matches_shell"] is False
    assert validation["tree_selected_agent_visible"] is True
    assert validation["tree_agent_action_ok"] is False
    assert validation["tree_instance_action_ok"] is False
    assert validation["runtime_actions_ok"] is False
    assert validation["close_runtime_state_ok"] is False
    assert validation["restore_runtime_state_ok"] is False
    assert validation["intentional_shutdown_noise_ok"] is False


def test_command_smoke_control_team_app_uses_snapshot_and_inspect(monkeypatch, tmp_path):
    run_root = tmp_path / "team-app-run"
    run_root.mkdir(parents=True)
    MODULE.write_json(run_root / "state.json", {
        "suite": "team-app",
        "last_request_seq": 0,
    })

    calls = []

    def fake_send(state, seq, action, args_json, timeout):
        calls.append((seq, action, args_json))
        return {"status": "ok", "seq": seq, "action": action}

    monkeypatch.setattr(MODULE, "send_team_app_request", fake_send)

    rc = MODULE.command_smoke_control(SimpleNamespace(run_root=str(run_root), timeout=1.0))

    saved = MODULE.load_state(run_root)
    assert rc == 0
    assert calls == [
        (1, "snapshot", ""),
        (2, "inspect", ""),
    ]
    assert saved["last_request_seq"] == 2


def test_command_run_suite_team_app_skips_ping(monkeypatch, tmp_path):
    run_root = tmp_path / "team-app-run"
    run_root.mkdir(parents=True)
    MODULE.write_json(run_root / "state.json", {
        "suite": "team-app",
        "last_request_seq": 0,
    })

    calls = []

    def fake_send(state, seq, action, args_json, timeout):
        calls.append((seq, action, args_json))
        return {"status": "ok", "seq": seq, "action": action}

    monkeypatch.setattr(MODULE, "send_team_app_request", fake_send)

    rc = MODULE.command_run_suite(SimpleNamespace(run_root=str(run_root), timeout=1.0))

    saved = MODULE.load_state(run_root)
    assert rc == 0
    assert calls == [
        (1, "snapshot", ""),
        (2, "inspect", ""),
    ]
    assert saved["last_request_seq"] == 2


def test_command_teardown_terminates_matching_processes(monkeypatch, tmp_path):
    run_root = tmp_path / "wizard-run"
    run_root.mkdir(parents=True)
    MODULE.write_json(run_root / "state.json", {
        "user_data_dir": "/tmp/harness/user-data",
    })
    calls = {"count": 0}

    def fake_matching(user_data_dir):
        calls["count"] += 1
        if calls["count"] == 1:
            return [
                {"pid": 6100, "command": "Code --user-data-dir /tmp/harness/user-data"},
                {"pid": 6101, "command": "Code Helper --user-data-dir /tmp/harness/user-data"},
            ]
        return []

    monkeypatch.setattr(MODULE, "matching_vscode_processes", fake_matching)
    killed = []
    monkeypatch.setattr(MODULE.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    monkeypatch.setattr(MODULE.time, "sleep", lambda _seconds: None)

    rc = MODULE.command_teardown(SimpleNamespace(run_root=str(run_root)))

    assert rc == 0
    assert [pid for pid, _sig in killed] == [6101, 6100]
    assert not run_root.exists()
