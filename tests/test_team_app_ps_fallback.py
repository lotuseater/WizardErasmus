import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "team_app_ps.ps1"


def _powershell():
    for name in ("pwsh", "powershell"):
        try:
            completed = subprocess.run(
                [name, "-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"],
                text=True,
                capture_output=True,
                timeout=10,
            )
        except FileNotFoundError:
            continue
        if completed.returncode == 0:
            return name
    raise AssertionError("no PowerShell executable available")


def _selftest(*extra_args):
    completed = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            "-DryRun",
            "-SelfTest",
            *extra_args,
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    return json.loads(completed.stdout)


def test_team_app_ps_selftest_exposes_console_runtime_contract():
    payload = _selftest("-Prompt", "fake task", "-Mode", "full", "-Launcher", "codex")

    assert payload["status"] == "ok"
    assert payload["dry_run"] is True
    assert payload["prefix"].startswith("_ps_team_app_")
    assert payload["startup_profile"]["mode"] == "full"
    assert payload["startup_profile"]["launcher"] == "codex"
    assert payload["paths"]["Cmd"].endswith("_cmd.json")
    assert payload["paths"]["Resp"].endswith("_resp.jsonl")
    assert "prompt" in payload["commands"]
    assert "followup" in payload["commands"]
    assert "restore" in payload["commands"]
    assert "tree" in payload["commands"]
    assert "terminal" in payload["commands"]
    assert "set" in payload["commands"]
    assert "launcher" in payload["commands"]
    assert "fenrus" in payload["commands"]


def test_team_app_ps_dry_run_generates_visible_agent_terminal_command():
    payload = _selftest("-AttachPrefix", "_ps_team_app_test", "-NoTabs")
    tab = payload["sample_tab"]

    assert tab["terminal"] == "dry-run"
    command = tab["command"]
    assert "-File" in command
    assert str(SCRIPT) in command
    assert "-AttachPrefix" in command
    assert "_ps_team_app_test" in command
    assert "-AgentTerminal" in command
    assert "erasmus" in command


def test_team_app_ps_dry_run_uses_stable_windows_terminal_window_name():
    payload = _selftest("-AttachPrefix", "_ps_team_app_test")
    tab = payload["sample_tab"]

    assert tab["agent_id"] == "erasmus"
    assert tab["window"] == "wizard-team-app-_ps_team_app_test"


def test_team_app_ps_supports_launcher_fenrus_model_and_custom_command():
    payload = _selftest(
        "-Mode",
        "simple",
        "-Launcher",
        "custom-legacy",
        "-Fenrus",
        "claude-code",
        "-Dangerous",
        "-Command",
        "codex --model test",
        "-Model",
        "gpt-test",
        "-ReasoningEffort",
        "high",
    )

    profile = payload["startup_profile"]
    assert profile["mode"] == "simple"
    assert profile["launcher"] == "custom-legacy"
    assert profile["fenrus"] == "claude-code"
    assert profile["dangerous_mode"] is True
    assert profile["command"] == "codex --model test"
    assert profile["model"] == "gpt-test"
    assert profile["reasoning_effort"] == "high"


def test_team_app_ps_selftest_can_apply_console_style_setting_commands():
    payload = _selftest(
        "-SelfTestCommand",
        "\n".join(
            [
                "launcher gemini",
                "fenrus default",
                "set dangerous on",
                "set model gpt-5.5",
                "set reasoning high",
            ]
        ),
    )

    assert payload["startup_profile"]["launcher"] == "gemini"
    assert "fenrus" not in payload["startup_profile"]
    assert payload["startup_profile"]["dangerous_mode"] is True
    assert payload["startup_profile"]["model"] == "gpt-5.5"
    assert payload["startup_profile"]["reasoning_effort"] == "high"
    assert [row["command"] for row in payload["command_results"]] == [
        "launcher gemini",
        "fenrus default",
        "set dangerous on",
        "set model gpt-5.5",
        "set reasoning high",
    ]


def test_team_app_ps_selftest_exposes_requested_project_working_directory(tmp_path):
    payload = _selftest("-ProjectPath", str(tmp_path))

    assert Path(payload["working_directory"]).resolve() == tmp_path.resolve()
