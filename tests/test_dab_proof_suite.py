import importlib.util
import json
import sys
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "dab_proof_suite.py"
SPEC = importlib.util.spec_from_file_location("dab_proof_suite", SCRIPT_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("dab_proof_suite", MODULE)
SPEC.loader.exec_module(MODULE)


SCRATCH_ROOT = Path(__file__).resolve().parents[1] / "artifacts" / "test-dab-proof-suite-scratch"


def _scratch_dir(name: str) -> Path:
    path = SCRATCH_ROOT / name
    if path.exists():
        import shutil

        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_scenarios_include_browser_and_windows_apps():
    assert "browser" in MODULE.SCENARIOS
    assert "gmail" in MODULE.SCENARIOS
    assert "notepadpp" in MODULE.SCENARIOS
    assert "calculator" in MODULE.SCENARIOS
    assert "paint" in MODULE.SCENARIOS
    assert "terminal" in MODULE.SCENARIOS
    assert "team_app_powershell" in MODULE.SCENARIOS
    assert "explorer" in MODULE.SCENARIOS
    assert "vscode" in MODULE.SCENARIOS
    assert "instagram_publish" in MODULE.SCENARIOS
    assert "serial_to_google_doc" in MODULE.SCENARIOS
    assert "slavatask" in MODULE.SCENARIOS
    assert "apple_hedgehog" in MODULE.SCENARIOS
    assert "Chrome" in MODULE.SCENARIOS["browser"]["window_regex"]
    assert "Edge" in MODULE.SCENARIOS["browser"]["window_regex"]
    assert "inner-harness" in MODULE.SUITES
    assert "social" in MODULE.SUITES
    assert "gmail" in MODULE.SUITES["social"]


def test_browser_launch_command_prefers_edge_for_cdp_proof(monkeypatch):
    edge_paths = {
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    }

    monkeypatch.setattr(MODULE.shutil, "which", lambda name: None)
    original_exists = MODULE.Path.exists

    def fake_exists(path_obj):
        if str(path_obj) in edge_paths:
            return True
        return original_exists(path_obj)

    monkeypatch.setattr(MODULE.Path, "exists", fake_exists)

    command = MODULE._browser_launch_command(MODULE.Path("C:/tmp/browser-proof"))

    assert command[0] in edge_paths
    assert any(arg == "--new-window" for arg in command)
    assert any(arg.startswith("--remote-debugging-port=") for arg in command)
    assert any(arg.startswith("--user-data-dir=") for arg in command)
    assert command[-1].startswith("file:///")
    assert "browser_proof.html" in command[-1]


def test_chrome_launch_command_uses_default_profile_for_gmail(monkeypatch):
    chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

    monkeypatch.setattr(MODULE.shutil, "which", lambda name: None)
    original_exists = MODULE.Path.exists

    def fake_exists(path_obj):
        if str(path_obj) == chrome_path:
            return True
        return original_exists(path_obj)

    monkeypatch.setattr(MODULE.Path, "exists", fake_exists)

    command = MODULE._chrome_launch_command(MODULE.DEFAULT_GMAIL_URL)

    assert command[0] == chrome_path
    assert f"--profile-directory={MODULE.DEFAULT_CHROME_PROFILE_DIR}" in command
    assert not any(arg.startswith("--user-data-dir=") for arg in command)
    assert MODULE.DEFAULT_GMAIL_URL in command


def test_wrapper_browser_prompt_includes_local_fixture_url():
    prompt = MODULE._wrapper_prompt_for_scenario("browser")

    assert "file:///" in prompt
    assert "Primary Action" in prompt
    assert "browser_proof.html" in prompt


def test_browser_scenario_uses_named_shortcuts():
    browser = MODULE.SCENARIOS["browser"]
    assert browser["combo_shortcut"] == "select_all"
    assert browser["post_shortcut"] == "browser_refresh"
    assert browser["devtools_shortcut"] == "browser_devtools"
    assert browser["history_shortcuts"] == ["browser_back", "browser_forward"]
    assert browser["cdp_port"] == MODULE.DEFAULT_BROWSER_CDP_PORT


def test_browser_dev_checks_include_cdp_discovery(monkeypatch):
    result = MODULE.ScenarioResult(scenario_id="browser", title="Browser", mode="direct-tools")
    report_dir = _scratch_dir("browser-dev-checks") / "report"
    report_dir.mkdir(parents=True, exist_ok=True)
    python_calls = []

    monkeypatch.setattr(MODULE, "_wait_for_cdp", lambda port, timeout_s=15.0: {"status": "ok", "count": 1})
    def fake_record_step(*args, **kwargs):
        result.steps.append(
            MODULE.StepResult(
                name=args[2],
                tool=args[3],
                arguments=args[4],
                ok=True,
                summary="status=ok",
                ocr_text="STATE: READY",
            )
        )
        return {"success": True, "structured_data": {"status": "ok", "text": "STATE: READY"}}

    monkeypatch.setattr(MODULE, "_record_step", fake_record_step)

    def fake_record_python_step(*args, **kwargs):
        python_calls.append(list(args[3]))
        return {"status": "ok", "text": "STATE: READY", "snippet": "<main>", "count": 5, "returncode": 0}

    monkeypatch.setattr(MODULE, "_record_dab_python_step", fake_record_python_step)
    monkeypatch.setattr(MODULE.time, "sleep", lambda *_: None)

    MODULE._run_browser_dev_checks(result, report_dir, 123)

    command_names = [call[0] for call in python_calls]
    assert "cdp_eval" in command_names
    assert "cdp_elements" in command_names
    assert "cdp_page_text" in command_names
    assert "cdp_html" in command_names
    assert "cdp_click" in command_names
    assert "cdp_text" in command_names


def test_calculator_scenario_exercises_advanced_shortcuts():
    calculator = MODULE.SCENARIOS["calculator"]
    assert calculator["advanced_shortcuts"] == [
        "calculator_scientific",
        "calculator_programmer",
        "calculator_date",
        "calculator_standard",
    ]


def test_calculator_advanced_checks_follow_scenario_shortcut_list(monkeypatch):
    result = MODULE.ScenarioResult(scenario_id="calculator", title="Calculator", mode="direct-tools")
    report_dir = _scratch_dir("calculator-advanced") / "report"
    calls = []

    def fake_record_step(result_obj, report_dir_obj, name, tool, arguments, **kwargs):
        calls.append((name, tool, arguments))
        result_obj.steps.append(
            MODULE.StepResult(
                name=name,
                tool=tool,
                arguments=arguments,
                ok=True,
                summary="status=ok",
                structured={"text": name},
            )
        )
        return {"success": True, "structured_data": {"text": name}}

    monkeypatch.setattr(MODULE, "_record_step", fake_record_step)

    MODULE._run_calculator_advanced_checks(result, report_dir, 123)

    shortcuts = [
        arguments["shortcut"]
        for _name, tool, arguments in calls
        if tool == "dab_shortcut"
    ]
    assert shortcuts == MODULE.SCENARIOS["calculator"]["advanced_shortcuts"]


def test_wrapper_prompts_cover_notepadpp_paint_and_vscode():
    notepadpp_prompt = MODULE._wrapper_prompt_for_scenario("notepadpp")
    calculator_prompt = MODULE._wrapper_prompt_for_scenario("calculator")
    paint_prompt = MODULE._wrapper_prompt_for_scenario("paint")
    vscode_prompt = MODULE._wrapper_prompt_for_scenario("vscode")
    team_app_ps_prompt = MODULE._wrapper_prompt_for_scenario("team_app_powershell")

    assert "Notepad++" in notepadpp_prompt
    assert "replacement smoke" in notepadpp_prompt
    assert "Scientific mode" in calculator_prompt
    assert "Paint" in paint_prompt
    assert "draw a simple robot" in paint_prompt
    assert "VS Code" in vscode_prompt
    assert "Team App PowerShell fallback" in team_app_ps_prompt


def test_vscode_live_proof_uses_disposable_workspace_and_deep_helper_sequence(monkeypatch):
    result = MODULE.ScenarioResult(scenario_id="vscode", title="VS Code", mode="direct-tools")
    report_dir = _scratch_dir("vscode-live") / "report"
    helper_calls = []

    def fake_vscode_helper(command, *args, timeout=120):
        helper_calls.append((command, args))
        if command == "find_vscode":
            return {"returncode": 0, "json": {"matches": []}}
        if command == "open_project":
            return {"returncode": 0, "json": {"status": "ok", "hwnd": 456, "title": "workspace - Visual Studio Code"}}
        if command == "ocr_terminal":
            return {"returncode": 0, "json": {"status": "ok", "text": "WIZARD_VSCODE_DAB_PROOF"}}
        return {"returncode": 0, "json": {"status": "ok"}}

    def fake_record_step(result_obj, report_dir_obj, name, tool, arguments, **kwargs):
        result_obj.steps.append(
            MODULE.StepResult(
                name=name,
                tool=tool,
                arguments=arguments,
                ok=True,
                summary="status=ok",
            )
        )
        return {"success": True, "structured_data": {"status": "ok"}}

    monkeypatch.setattr(MODULE, "_run_vscode_helper", fake_vscode_helper)
    monkeypatch.setattr(MODULE, "_record_step", fake_record_step)
    monkeypatch.setattr(MODULE, "_capture_screenshot", lambda *args, **kwargs: "vscode/screenshot.png")
    monkeypatch.setattr(MODULE, "_standardize_window", lambda *args, **kwargs: None)
    monkeypatch.setattr(MODULE, "_ensure_closed_note", lambda result_obj, hwnd, **kwargs: result_obj.notes.append("window_closed=yes"))
    monkeypatch.setattr(MODULE.time, "sleep", lambda *_: None)

    completed = MODULE._run_vscode_live(result, report_dir)

    command_names = [command for command, _args in helper_calls]
    assert completed.status == "passed"
    assert completed.target_hwnd == 456
    assert "open_project" in command_names
    assert "quick_open" in command_names
    assert "find_text" in command_names
    assert "command_palette" in command_names
    assert "terminal_run" in command_names
    assert "ocr_terminal" in command_names
    assert "toggle_sidebar" in command_names
    assert "split_editor" in command_names
    assert "next_tab" in command_names
    assert "prev_tab" in command_names
    assert "close_tab" in command_names
    assert "close_window" in command_names
    assert (report_dir / "vscode" / "workspace" / "wizard_vscode_proof.txt").exists()


def test_wrapper_prompt_for_gmail_changes_when_self_email_is_set(monkeypatch):
    monkeypatch.setattr(MODULE, "_gmail_self_email", lambda: "")
    prompt_without_email = MODULE._wrapper_prompt_for_scenario("gmail")
    assert "Gmail" in prompt_without_email
    assert "compose, search, and inbox shortcuts" in prompt_without_email

    monkeypatch.setattr(MODULE, "_gmail_self_email", lambda: "me@example.com")
    prompt_with_email = MODULE._wrapper_prompt_for_scenario("gmail")
    assert "me@example.com" in prompt_with_email
    assert "send it with Gmail shortcuts" in prompt_with_email


def test_wrapper_dab_steps_detects_dab_command_execution():
    stdout_text = "\n".join(
        [
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "command_execution",
                        "command": "\"C:\\\\Program Files\\\\PowerShell\\\\7\\\\pwsh.exe\" -Command \"python src\\\\automation\\\\python\\\\dab.py ocr 123\"",
                        "aggregated_output": json.dumps({"status": "ok", "text": "STATE: READY"}),
                        "exit_code": 0,
                    },
                }
            ),
            json.dumps({"type": "turn.completed"}),
        ]
    )

    steps = MODULE._wrapper_dab_steps(stdout_text)

    assert len(steps) == 1
    assert steps[0].tool == "wrapper_command_execution"
    assert steps[0].ok is True
    assert steps[0].ocr_text == "STATE: READY"


def test_wrapper_dab_steps_accepts_vscode_and_browser_ai_hand_commands():
    stdout_text = "\n".join(
        [
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "command_execution",
                        "command": "python src\\\\automation\\\\python\\\\dab_vscode.py toggle_terminal 123",
                        "aggregated_output": "{\"status\":\"ok\"}",
                        "exit_code": 0,
                    },
                }
            ),
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "command_execution",
                        "command": "node C:\\\\Users\\\\Oleh\\\\Documents\\\\GitHub\\\\Browser_AI_Hand\\\\scripts\\\\refresh_browserurl_proof.js --everyday-profile --live-publish --confirm-live-publish=POST_NOW",
                        "aggregated_output": "{\"publishOutcome\":\"publish_allowed\",\"publishClicked\":true}",
                        "exit_code": 0,
                    },
                }
            ),
        ]
    )

    steps = MODULE._wrapper_dab_steps(stdout_text)

    assert len(steps) == 2
    assert "dab_vscode.py" in steps[0].arguments["command"]
    assert "refresh_browserurl_proof.js" in steps[1].arguments["command"]


def test_render_report_mentions_auto_trigger_and_screenshots():
    result = MODULE.ScenarioResult(
        scenario_id="browser",
        title="Browser Live Proof",
        mode="wrapper-e2e",
        suite="generic",
        prompt="Open the local browser proof page.",
        auto_triggered=True,
        target_title="Wizard DAB Browser Proof",
        target_hwnd=123,
        status="passed",
        trace_path="browser/tool_trace.jsonl",
        replay_path="browser/replay.md",
        steps=[
            MODULE.StepResult(
                name="click_primary",
                tool="dab_smart_click",
                arguments={"hwnd": 123, "text": "Primary Action"},
                ok=True,
                summary="status=ok",
                screenshot="browser/click_primary.png",
                ocr_text="STATE: PRIMARY CLICKED",
            )
        ],
        notes=["wrapper_returncode=0"],
    )

    html = MODULE._render_report([result])

    assert "DAB auto-triggered" in html
    assert "browser/click_primary.png" in html
    assert "STATE: PRIMARY CLICKED" in html
    assert "browser/replay.md" in html
    assert "Action classes demonstrated" in html


def test_build_replay_markdown_mentions_prompt_and_first_dab():
    result = MODULE.ScenarioResult(
        scenario_id="terminal",
        title="Windows Terminal Live Proof",
        mode="wrapper-e2e",
        prompt="Inspect the visible terminal window.",
        auto_triggered=True,
    )
    stdout_text = "\n".join(
        [
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "I will inspect the live terminal."}}),
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "command_execution",
                        "command": "python src\\\\automation\\\\python\\\\dab.py ocr 123",
                        "aggregated_output": json.dumps({"structured_data": {"status": "ok", "text": "Wizard DAB Proof"}}),
                        "exit_code": 0,
                    },
                }
            ),
        ]
    )
    steps = MODULE._wrapper_dab_steps(stdout_text)

    replay = MODULE._build_replay_markdown(result, stdout_text, steps)

    assert "## Prompt" in replay
    assert "I will inspect the live terminal." in replay
    assert "dab.py ocr 123" in replay
    assert "Wizard DAB Proof" in replay


def test_action_classes_include_drag_vscode_helper_and_browser_ai_hand():
    result = MODULE.ScenarioResult(
        scenario_id="paint",
        title="Paint",
        mode="wrapper-e2e",
        steps=[
            MODULE.StepResult(name="script", tool="dab.py", arguments={"command": "cdp_eval 9224 (() => 1)()"}, ok=True, summary="ok"),
            MODULE.StepResult(name="drag", tool="dab_drag", arguments={"hwnd": 1}, ok=True, summary="ok"),
            MODULE.StepResult(name="type", tool="type_text", arguments={"hwnd": 1}, ok=True, summary="ok"),
            MODULE.StepResult(name="combo", tool="dab_shortcut", arguments={"hwnd": 1, "shortcut": "select_all"}, ok=True, summary="ok"),
            MODULE.StepResult(name="vscode", tool="wrapper_command_execution", arguments={"command": "python src\\automation\\python\\dab_vscode.py toggle_terminal 123"}, ok=True, summary="ok"),
            MODULE.StepResult(name="browser", tool="wrapper_command_execution", arguments={"command": "node ... refresh_browserurl_proof.js --live-publish"}, ok=True, summary="ok"),
        ],
    )

    classes = MODULE._action_classes(result)
    assert "browser-script" in classes
    assert "drag" in classes
    assert "type" in classes
    assert "key-combo" in classes
    assert "vscode-helper" in classes
    assert "browser-ai-hand" in classes


def test_suite_argument_runs_inner_harness_set(monkeypatch):
    report_dir = _scratch_dir("inner-harness") / "report"

    def fake_harness(scenario_id, output_dir):
        return MODULE.ScenarioResult(
            scenario_id=scenario_id,
            title=MODULE.SCENARIOS[scenario_id]["title"],
            mode="direct-tools",
            suite="inner-harness",
            inner_harness_used=True,
            status="passed",
            steps=[
                MODULE.StepResult(
                    name="inner_harness_run",
                    tool="repo_harness",
                    arguments={"scenario": scenario_id},
                    ok=True,
                    summary="ok",
                )
            ],
        )

    monkeypatch.setattr(MODULE, "_run_harness_scenario", fake_harness)

    rc = MODULE.main(["--suite", "inner-harness", "--report-dir", str(report_dir)])

    assert rc == 0
    summary = json.loads((report_dir / "summary.json").read_text(encoding="utf-8"))
    assert {row["scenario_id"] for row in summary} == {"serial_to_google_doc", "slavatask", "apple_hedgehog"}


def test_slavatask_harness_uses_stable_mock_visual_grep():
    command = MODULE.SCENARIOS["slavatask"]["command"]
    assert "--grep" in command
    assert "captures the mobile workspace shell" in command
    assert "1 passed" in MODULE.SCENARIOS["slavatask"]["success_markers"]


def test_apple_hedgehog_setup_uses_available_vcvars_path():
    command = MODULE.SCENARIOS["apple_hedgehog"]["setup_command"]
    assert str(MODULE.DEFAULT_VCVARS64) in command
    assert "cmake --preset default" in command
    assert MODULE.SCENARIOS["apple_hedgehog"]["required_path"] == "build/apple-hedgehog.exe"


def test_harness_success_markers_are_accepted_from_stderr(monkeypatch):
    report_dir = _scratch_dir("harness-stderr") / "report"

    class Completed:
        returncode = 0
        stdout = ""
        stderr = "test_03_set_text (__main__.GUIAutomationTest.test_03_set_text) ... ok\nOK\n"

    monkeypatch.setitem(
        MODULE.SCENARIOS,
        "stderr_harness",
        {
            "title": "stderr harness",
            "suite": "inner-harness",
            "kind": "harness",
            "repo_root": str(Path(__file__).resolve().parents[1]),
            "command": [sys.executable, "-c", "pass"],
            "success_markers": ["OK", "test_03_set_text"],
        },
    )
    monkeypatch.setattr(MODULE.subprocess, "run", lambda *args, **kwargs: Completed())

    result = MODULE._run_harness_scenario("stderr_harness", report_dir)

    assert result.status == "passed"
    assert result.steps[0].ok is True


def test_harness_runs_setup_when_required_binary_is_missing(monkeypatch):
    report_dir = _scratch_dir("harness-setup") / "report"
    repo_root = report_dir / "repo"
    repo_root.mkdir(parents=True)
    calls = []

    class Completed:
        def __init__(self, stdout, stderr="", returncode=0):
            self.stdout = stdout
            self.stderr = stderr
            self.returncode = returncode

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[0] == "setup":
            target = repo_root / "build" / "app.exe"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("exe", encoding="utf-8")
            return Completed("setup ok")
        return Completed("RUN OK\n")

    monkeypatch.setitem(
        MODULE.SCENARIOS,
        "setup_harness",
        {
            "title": "setup harness",
            "suite": "inner-harness",
            "kind": "harness",
            "repo_root": str(repo_root),
            "required_path": "build/app.exe",
            "setup_command": ["setup"],
            "command": ["run"],
            "success_markers": ["RUN OK"],
        },
    )
    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

    result = MODULE._run_harness_scenario("setup_harness", report_dir)

    assert result.status == "passed"
    assert [step.name for step in result.steps] == ["inner_harness_setup", "inner_harness_run"]
    assert calls == [["setup"], ["run"]]


def test_suite_argument_runs_social_set(monkeypatch):
    report_dir = _scratch_dir("social") / "report"

    def fake_social(scenario_id, output_dir):
        return MODULE.ScenarioResult(
            scenario_id=scenario_id,
            title=MODULE.SCENARIOS[scenario_id]["title"],
            mode="direct-tools",
            suite="social",
            status="passed",
            steps=[
                MODULE.StepResult(
                    name="browser_ai_hand_publish",
                    tool="refresh_browserurl_proof.js",
                    arguments={"scenario": scenario_id},
                    ok=True,
                    summary="publish_allowed",
                )
            ],
        )

    monkeypatch.setattr(MODULE, "_run_instagram_publish_scenario", fake_social)
    monkeypatch.setattr(
        MODULE,
        "_run_live_scenario",
        lambda scenario_id, output_dir: MODULE.ScenarioResult(
            scenario_id=scenario_id,
            title=MODULE.SCENARIOS[scenario_id]["title"],
            mode="direct-tools",
            suite=str(MODULE.SCENARIOS[scenario_id].get("suite", "social")),
            status="passed",
            steps=[
                MODULE.StepResult(
                    name="gmail_shortcuts",
                    tool="dab_shortcut",
                    arguments={"scenario": scenario_id},
                    ok=True,
                    summary="ok",
                )
            ],
        ),
    )

    rc = MODULE.main(["--suite", "social", "--report-dir", str(report_dir)])

    assert rc == 0
    summary = json.loads((report_dir / "summary.json").read_text(encoding="utf-8"))
    assert [row["scenario_id"] for row in summary] == ["gmail", "instagram_publish"]


def test_run_writes_summary_and_report(monkeypatch):
    report_dir = _scratch_dir("run-report") / "report"

    def fake_live(scenario_id, output_dir):
        return MODULE.ScenarioResult(
            scenario_id=scenario_id,
            title=MODULE.SCENARIOS[scenario_id]["title"],
            mode="direct-tools",
            suite="generic",
            status="passed",
            steps=[
                MODULE.StepResult(
                    name="ocr",
                    tool="dab_ocr",
                    arguments={"hwnd": 1},
                    ok=True,
                    summary="status=ok",
                    ocr_text="STATE: READY",
                )
            ],
        )

    monkeypatch.setattr(MODULE, "_run_live_scenario", fake_live)

    rc = MODULE.main(["--scenario", "browser", "--report-dir", str(report_dir)])

    assert rc == 0
    summary = json.loads((report_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary[0]["scenario_id"] == "browser"
    assert (report_dir / "index.html").exists()
    assert (report_dir / "browser" / "summary.json").exists()
    assert (report_dir / "browser" / "ocr.txt").exists()


def test_generic_suite_contains_notepadpp_paint_and_vscode():
    assert "notepadpp" in MODULE.SUITES["generic"]
    assert "paint" in MODULE.SUITES["generic"]
    assert "vscode" in MODULE.SUITES["generic"]
    assert "team_app_powershell" in MODULE.SUITES["generic"]
    assert "notepad" not in MODULE.SUITES["generic"]


def test_team_app_powershell_scenario_uses_script_and_powershell_shortcut():
    scenario = MODULE.SCENARIOS["team_app_powershell"]
    launch_text = " ".join(scenario["launch"])

    assert "team_app_ps.ps1" in launch_text
    assert "-DryRun" in scenario["launch"]
    assert "-SelfTest" in scenario["launch"]
    assert scenario["send_shortcut"] == "powershell_clear"
    assert "WindowsTerminal" in scenario["process_names"]


def test_launch_command_resolution_falls_back_to_explicit_windows_paths(monkeypatch):
    monkeypatch.setattr(MODULE.shutil, "which", lambda name: None)
    original_is_file = MODULE.Path.is_file
    fallback_wt = str(MODULE.Path.home() / "AppData" / "Local" / "Microsoft" / "WindowsApps" / "wt.exe")
    fallback_ps = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"

    def fake_is_file(path_obj):
        if str(path_obj) in {fallback_wt, fallback_ps}:
            return True
        return original_is_file(path_obj)

    monkeypatch.setattr(MODULE.Path, "is_file", fake_is_file)

    resolved = MODULE._resolve_launch_command(
        ["wt.exe", "--title", "Proof", "powershell", "-NoExit", "-Command", "Write-Host ok"]
    )

    assert resolved[0].lower() == fallback_wt.lower()
    assert resolved[3].lower() == fallback_ps.lower()


def test_gmail_scenario_uses_default_profile_and_mail_domain():
    gmail = MODULE.SCENARIOS["gmail"]
    assert gmail["suite"] == "social"
    assert "mail.google.com" in gmail["allowed_domains"]
    assert gmail["process_names"] == ["msedge", "chrome"]
