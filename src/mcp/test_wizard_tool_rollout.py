import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "wizard_tool_rollout.py"
SPEC = importlib.util.spec_from_file_location("wizard_tool_rollout", SCRIPT_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("wizard_tool_rollout", MODULE)
SPEC.loader.exec_module(MODULE)

READ_MOSTLY_BASELINE = (
    "kb_status,search_symbols,smart_context,recall_lessons,"
    "get_project_notes,recall_procedure,cognitive_pulse,prepare_context,"
    "error_diagnosis,tool_usage_stats,project_detect,codex_history_report,"
    "memory_hygiene_report,cache_hotspots,cache_stats,"
    "first_moves_predict,first_moves_logic_advice,first_moves_stats"
)


def test_create_pack_generates_filtered_candidate(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    base_mcp = tmp_path / "base.mcp.json"
    base_mcp.write_text(json.dumps({
        "mcpServers": {
            "serena": {"command": "serena", "args": ["start-mcp-server"]},
            "wizard": {"command": "python", "args": ["src/mcp/wizard_mcp_server.py"]},
            "wizard-codex": {"command": "python", "args": ["src/mcp/codex_bridge_server.py"]},
        }
    }), encoding="utf-8")

    output_dir = tmp_path / "pack"
    rc = MODULE.main([
        "create-pack",
        "--enable-step", "kb_status",
        "--base-mcp", str(base_mcp),
        "--output-dir", str(output_dir),
    ])

    assert rc == 0

    baseline = json.loads((output_dir / "baseline.mcp.json").read_text(encoding="utf-8"))
    candidate = json.loads((output_dir / "candidate.mcp.json").read_text(encoding="utf-8"))
    wrapper_env = json.loads((output_dir / "candidate.codex-wrapper.env.json").read_text(encoding="utf-8"))
    output_dir = output_dir.resolve()
    rollout_config = output_dir / "wizard.rollout.config.yaml"
    candidate_launcher = output_dir / MODULE._platform_wrapper_launcher_name("candidate")
    rollback_launcher = output_dir / "rollback-codex-wrapper.cmd"
    vscode_settings = json.loads((output_dir / "candidate.vscode-user-settings.json").read_text(encoding="utf-8"))

    assert "wizard" not in baseline["mcpServers"]
    assert "wizard-codex" not in baseline["mcpServers"]
    assert "wizard-codex-rollout" in candidate["mcpServers"]
    assert candidate["mcpServers"]["wizard-codex-rollout"]["env"]["WIZARD_CODEX_ALLOWED_TOOLS"] == "kb_status"
    assert candidate["mcpServers"]["wizard-codex-rollout"]["env"]["WIZARD_CODEX_CONFIG"] == str(rollout_config)
    assert wrapper_env["WIZARD_CODEX_CONFIG"] == str(rollout_config)
    assert wrapper_env["WIZARD_CODEX_DISABLE_PREFLIGHT"] == "1"
    assert rollout_config.exists()
    assert candidate_launcher.exists()
    assert "codex_wrapper_launcher.py" in candidate_launcher.read_text(encoding="utf-8")
    assert rollback_launcher.exists()
    assert "rollback.codex-wrapper.env.json" in rollback_launcher.read_text(encoding="utf-8")
    assert vscode_settings["chatgpt.cliExecutable"] == str(candidate_launcher)
    config_text = rollout_config.read_text(encoding="utf-8")
    assert json.dumps(str(MODULE.REPO_ROOT))[1:-1] in config_text


def test_create_pack_enables_caveat_stop_hook_only_for_candidate(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    output_dir = tmp_path / "pack"
    rc = MODULE.main([
        "create-pack",
        "--baseline-enabled", f"{READ_MOSTLY_BASELINE},codex_preflight",
        "--enable-step", "codex_caveat_stop_hook",
        "--output-dir", str(output_dir),
    ])
    assert rc == 0

    baseline_env = json.loads((output_dir / "baseline.codex-wrapper.env.json").read_text(encoding="utf-8"))
    candidate_env = json.loads((output_dir / "candidate.codex-wrapper.env.json").read_text(encoding="utf-8"))

    assert "WIZARD_CODEX_STOP_HOOKS" not in baseline_env
    assert candidate_env["WIZARD_CODEX_STOP_HOOKS"] == "caveat_hedge"
    assert candidate_env["WIZARD_CODEX_WRAPPER_MODE"] == "development"
    assert candidate_env["WIZARD_CODEX_HOOK_AUDIT"].endswith("wizard-stop-hooks.audit.log")


def test_create_pack_enables_multiple_stop_hooks(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    output_dir = tmp_path / "pack"
    rc = MODULE.main([
        "create-pack",
        "--baseline-enabled", f"{READ_MOSTLY_BASELINE},codex_preflight,codex_caveat_stop_hook",
        "--enable-step", "codex_premature_stop_hook",
        "--output-dir", str(output_dir),
    ])
    assert rc == 0

    candidate_env = json.loads((output_dir / "candidate.codex-wrapper.env.json").read_text(encoding="utf-8"))
    assert candidate_env["WIZARD_CODEX_STOP_HOOKS"] == "caveat_hedge,premature_stop"


def test_create_pack_enables_not_green_stop_hook(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    output_dir = tmp_path / "pack"
    rc = MODULE.main([
        "create-pack",
        "--baseline-enabled", f"{READ_MOSTLY_BASELINE},codex_preflight,codex_caveat_stop_hook,codex_premature_stop_hook",
        "--enable-step", "codex_not_green_stop_hook",
        "--output-dir", str(output_dir),
    ])
    assert rc == 0

    candidate_env = json.loads((output_dir / "candidate.codex-wrapper.env.json").read_text(encoding="utf-8"))
    assert candidate_env["WIZARD_CODEX_STOP_HOOKS"] == "caveat_hedge,premature_stop,not_green"


def test_apply_and_rollback_visual_pilot(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    repo_mcp = tmp_path / "repo.mcp.json"
    repo_mcp.write_text(json.dumps({
        "mcpServers": {
            "wizard": {"command": "python", "args": ["src/mcp/wizard_mcp_server.py"]},
        }
    }), encoding="utf-8")
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({
        "window.zoomLevel": 1,
    }), encoding="utf-8")
    output_dir = tmp_path / "pack"

    rc = MODULE.main([
        "create-pack",
        "--baseline-enabled", READ_MOSTLY_BASELINE,
        "--enable-step", "codex_preflight",
        "--base-mcp", str(repo_mcp),
        "--output-dir", str(output_dir),
    ])
    assert rc == 0

    output_dir = output_dir.resolve()
    rc = MODULE.main([
        "apply-visual-pilot",
        "--pack-dir", str(output_dir),
        "--repo-mcp", str(repo_mcp),
        "--settings-path", str(settings_path),
    ])
    assert rc == 0

    applied_mcp = json.loads(repo_mcp.read_text(encoding="utf-8"))
    applied_settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert "wizard-codex-rollout" in applied_mcp["mcpServers"]
    assert applied_settings["window.zoomLevel"] == 1
    assert applied_settings["chatgpt.cliExecutable"] == str(
        output_dir / MODULE._platform_wrapper_launcher_name("candidate")
    )
    pilot_state = json.loads((output_dir / "live_visual_pilot_state.json").read_text(encoding="utf-8"))
    assert "applied_at" in pilot_state

    rc = MODULE.main([
        "rollback-visual-pilot",
        "--pack-dir", str(output_dir),
    ])
    assert rc == 0

    rolled_back_mcp = json.loads(repo_mcp.read_text(encoding="utf-8"))
    rolled_back_settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert "wizard" in rolled_back_mcp["mcpServers"]
    assert rolled_back_settings == {"window.zoomLevel": 1}
    assert not (output_dir / "live_visual_pilot_state.json").exists()


def test_install_and_rollback_system_wrapper(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    output_dir = tmp_path / "pack"
    rc = MODULE.main([
        "create-pack",
        "--baseline-enabled", f"{READ_MOSTLY_BASELINE},codex_preflight",
        "--enable-step", "codex_caveat_stop_hook",
        "--output-dir", str(output_dir),
    ])
    assert rc == 0

    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({"window.zoomLevel": 1}), encoding="utf-8")
    wrapper_dir = tmp_path / "system-wrapper"
    real_codex = tmp_path / "codex.cmd"
    real_codex.write_text("@echo off\r\necho real codex\r\n", encoding="utf-8")
    user_path_state = {"value": r"C:\Windows\System32;C:\Users\Oleh\.dotnet\tools"}

    monkeypatch.setattr(MODULE, "_read_user_path_from_registry", lambda: user_path_state["value"])
    monkeypatch.setattr(MODULE, "_write_user_path_to_registry", lambda value: user_path_state.__setitem__("value", value))

    rc = MODULE.main([
        "install-system-wrapper",
        "--pack-dir", str(output_dir),
        "--wrapper-dir", str(wrapper_dir),
        "--settings-path", str(settings_path),
        "--real-codex", str(real_codex),
    ])
    assert rc == 0
    assert (wrapper_dir / "codex.cmd").exists()
    assert (wrapper_dir / "codex.ps1").exists()
    assert (wrapper_dir / "codex-agent.cmd").exists()
    assert (wrapper_dir / "codex-agent.ps1").exists()
    installed_settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert installed_settings["chatgpt.cliExecutable"] == str(wrapper_dir / "codex.cmd")
    assert user_path_state["value"].split(os.pathsep)[0] == str(wrapper_dir.resolve())

    env_payload = json.loads((wrapper_dir / "system.codex-wrapper.env.json").read_text(encoding="utf-8"))
    assert env_payload["WIZARD_CODEX_REAL_EXE"] == str(real_codex.resolve())
    assert env_payload["WIZARD_CODEX_WRAPPER_MODE"] == "system"
    assert env_payload["WIZARD_CODEX_DISABLE_PREFLIGHT"] == "1"
    assert "--agent-bridge" in (wrapper_dir / "codex-agent.cmd").read_text(encoding="utf-8")
    assert "--agent-bridge" in (wrapper_dir / "codex-agent.ps1").read_text(encoding="utf-8")

    rc = MODULE.main([
        "rollback-system-wrapper",
        "--wrapper-dir", str(wrapper_dir),
    ])
    assert rc == 0
    rolled_back_settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert rolled_back_settings == {"window.zoomLevel": 1}
    assert user_path_state["value"] == r"C:\Windows\System32;C:\Users\Oleh\.dotnet\tools"
    assert not (wrapper_dir / "codex-agent.cmd").exists()
    assert not (wrapper_dir / "codex-agent.ps1").exists()
    assert not (wrapper_dir / "codex.ps1").exists()


def test_fresh_shell_codex_probe_parses_wrapper_first(monkeypatch, tmp_path):
    wrapper_dir = tmp_path / "system-wrapper"
    wrapper_dir.mkdir()

    monkeypatch.setattr(MODULE, "_read_machine_path_from_registry", lambda: r"C:\Windows\System32")
    monkeypatch.setattr(MODULE, "_read_user_path_from_registry", lambda: str(wrapper_dir) + os.pathsep + r"C:\Users\Oleh\.dotnet\tools")

    def fake_run(argv, capture_output, text, env, check):
        assert argv[0:3] == ["cmd.exe", "/d", "/c"]
        assert env["PATH"].startswith(r"C:\Windows\System32" + os.pathsep + str(wrapper_dir))
        return SimpleNamespace(
            returncode=0,
            stdout=(
                f"{wrapper_dir}\\codex.cmd\n"
                "C:\\Users\\Oleh\\.dotnet\\tools\\codex.cmd\n"
                "---\n"
                "alive\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

    probe = MODULE._fresh_shell_codex_probe(wrapper_dir)

    assert probe["returncode"] == 0
    assert probe["wrapper_first"] is True
    assert probe["first_parent"] == str(wrapper_dir.resolve())
    assert probe["command_output"] == ["alive"]


def test_verify_system_wrapper_fails_when_wrapper_not_first(monkeypatch, tmp_path):
    wrapper_dir = tmp_path / "system-wrapper"
    wrapper_dir.mkdir()
    state_path = wrapper_dir / "system_wrapper_state.json"
    state_path.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(
        MODULE,
        "_fresh_shell_codex_probe",
        lambda wrapper_dir, prompt="Reply with exactly: alive": {
            "returncode": 0,
            "paths": [r"C:\Users\Oleh\.dotnet\tools\codex.cmd"],
            "wrapper_first": False,
            "command_output": ["alive"],
            "stderr": "",
        },
    )

    with pytest.raises(RuntimeError, match="fresh-shell codex verification failed"):
        MODULE.main([
            "verify-system-wrapper",
            "--wrapper-dir", str(wrapper_dir),
        ])


def test_summarize_codex_log_detects_post_apply_spawn_and_errors(tmp_path):
    log_path = tmp_path / "Codex.log"
    log_path.write_text(
        "\n".join([
            "2026-04-11 00:59:58.000 [error] [CodexMcpConnection] cli: message=\"rmcp::transport::async_rw: Error reading from stream: serde error data did not match any variant of untagged enum JsonRpcMessage\"",
            "2026-04-11 01:00:00.000 [info] [CodexMcpConnection] Spawning codex app-server",
            "2026-04-11 01:00:01.000 [error] [CodexMcpConnection] cli: message=\"plugins::manifest: ignoring interface.defaultPrompt\"",
            "2026-04-11 01:00:02.000 [error] [CodexMcpConnection] cli: message=\"rmcp::transport::async_rw: Error reading from stream: serde error data did not match any variant of untagged enum JsonRpcMessage\"",
            "2026-04-11 01:00:03.000 [error] MCP server failed: Failed to fetch tools: boom",
        ]) + "\n",
        encoding="utf-8",
    )

    summary = MODULE._summarize_codex_log(
        log_path,
        MODULE.datetime.strptime("2026-04-11 00:59:59", "%Y-%m-%d %H:%M:%S"),
    )

    assert summary["latest_spawn"] == "2026-04-11 01:00:00"
    assert summary["latest_post_apply_spawn"] == "2026-04-11 01:00:00"
    assert summary["post_apply_spawn"] is True
    assert summary["parse_error_count"] == 2
    assert summary["post_apply_parse_error_count"] == 1
    assert summary["plugin_warning_count"] == 1
    assert summary["post_apply_plugin_warning_count"] == 1
    assert summary["failed_fetch_tools"]
    assert summary["post_apply_failed_fetch_tools"]


def test_summarize_codex_logs_combines_rotated_files(tmp_path):
    older = tmp_path / "Codex.1.log"
    older.write_text(
        "\n".join([
            "2026-04-11 01:00:00.000 [info] [CodexMcpConnection] Spawning codex app-server",
            "2026-04-11 01:00:01.000 [error] [CodexMcpConnection] cli: message=\"plugins::manifest: ignoring interface.defaultPrompt\"",
        ]) + "\n",
        encoding="utf-8",
    )
    newer = tmp_path / "Codex.log"
    newer.write_text(
        "2026-04-11 01:00:02.000 [error] MCP server failed: Failed to fetch tools: boom\n",
        encoding="utf-8",
    )

    summary = MODULE._summarize_codex_logs(
        [older, newer],
        MODULE.datetime.strptime("2026-04-11 00:59:59", "%Y-%m-%d %H:%M:%S"),
    )

    assert summary is not None
    assert summary["log_count"] == 2
    assert summary["latest_post_apply_spawn"] == "2026-04-11 01:00:00"
    assert summary["post_apply_plugin_warning_count"] == 1
    assert summary["post_apply_failed_fetch_tools"]


def test_latest_vscode_log_dir_with_codex_ignores_newer_empty_sessions(tmp_path):
    older = tmp_path / "20260410T224750" / "window2" / "exthost" / "openai.chatgpt"
    older.mkdir(parents=True)
    (older / "Codex.log").write_text("2026-04-10 22:47:51.872 [info] [CodexMcpConnection] Spawning codex app-server\n", encoding="utf-8")
    newer = tmp_path / "20260411T031718"
    newer.mkdir()

    assert MODULE._latest_vscode_log_dir(tmp_path).name == "20260411T031718"
    assert MODULE._latest_vscode_log_dir_with_codex(tmp_path).name == "20260410T224750"


def test_active_codex_app_server_reports_wrapper_env(monkeypatch):
    def fake_run(argv, capture_output, text, check):
        if argv == ["ps", "axww", "-o", "pid=", "-o", "command="]:
            return SimpleNamespace(
                stdout=(
                    " 4141 /Users/oleh/.vscode/extensions/openai.chatgpt/bin/macos-aarch64/"
                    "codex app-server --analytics-default-enabled PATH=/tmp\n"
                    " 4142 /bin/bash /tmp/candidate-codex-wrapper.sh app-server "
                    "--analytics-default-enabled WIZARD_CODEX_CONFIG=/tmp/wizard.yaml "
                    "WIZARD_CODEX_BINARY=/tmp/wizard\n"
                ),
                returncode=0,
            )
        raise AssertionError(f"unexpected subprocess call: {argv}")

    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

    info = MODULE._active_codex_app_server()

    assert info is not None
    assert info["pid"] == 4142
    assert info["uses_wrapper_path"] is True
    assert info["has_wizard_wrapper_env"] is True
    assert info["uses_stock_extension_binary"] is False


def test_active_codex_process_tree_reports_wrapper_parent_proof(monkeypatch):
    def fake_run(argv, capture_output, text, check):
        if argv == ["ps", "axww", "-o", "pid=", "-o", "ppid=", "-o", "command="]:
            return SimpleNamespace(
                stdout=(
                    " 41565 41507 /opt/homebrew/bin/python "
                    "/Users/oleh/Documents/GitHub/Wizard_Erasmus/src/mcp/codex_cli_wrapper.py "
                    "app-server --analytics-default-enabled\n"
                    " 41572 41565 /Users/oleh/.vscode/extensions/openai.chatgpt/bin/macos-aarch64/"
                    "codex app-server --analytics-default-enabled\n"
                ),
                returncode=0,
            )
        raise AssertionError(f"unexpected subprocess call: {argv}")

    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

    tree = MODULE._active_codex_process_tree()

    assert tree is not None
    assert tree["wrapper_parent_proof"] is True
    assert tree["wrapped_app_servers"][0]["wrapper_pid"] == 41565
    assert tree["wrapped_app_servers"][0]["app_server_pid"] == 41572


def test_create_pack_readme_mentions_shared_safe_filtered_tiers(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    ladder = json.loads(MODULE.LADDER_PATH.read_text(encoding="utf-8"))
    ladder["safe_filtered_default_tools"] = ["kb_status", "search_symbols"]
    ladder["safe_filtered_promotion_candidate_tools"] = ["kb_status", "tool_usage_stats"]
    custom_ladder = tmp_path / "ladder.json"
    custom_ladder.write_text(json.dumps(ladder), encoding="utf-8")
    monkeypatch.setattr(MODULE, "LADDER_PATH", custom_ladder)

    output_dir = tmp_path / "pack"
    rc = MODULE.main([
        "create-pack",
        "--enable-step", "kb_status",
        "--output-dir", str(output_dir),
    ])

    assert rc == 0
    readme = (output_dir / "README.md").read_text(encoding="utf-8")
    assert "current Team App `SafeFiltered` default: `kb_status, search_symbols`" in readme
    assert "broader read-mostly tier verified earlier in rollout work: `kb_status, tool_usage_stats`" in readme
    assert "read-mostly rather than strictly read-only" in readme


def test_create_pack_enables_preflight_only_for_hook_step(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    output_dir = tmp_path / "hook-pack"
    rc = MODULE.main([
        "create-pack",
        "--baseline-enabled", READ_MOSTLY_BASELINE,
        "--enable-step", "codex_preflight",
        "--output-dir", str(output_dir),
    ])

    assert rc == 0

    baseline_env = json.loads((output_dir / "baseline.codex-wrapper.env.json").read_text(encoding="utf-8"))
    candidate_env = json.loads((output_dir / "candidate.codex-wrapper.env.json").read_text(encoding="utf-8"))

    assert baseline_env["WIZARD_CODEX_DISABLE_PREFLIGHT"] == "1"
    assert "WIZARD_CODEX_DISABLE_PREFLIGHT" not in candidate_env
    assert "WIZARD_CODEX_CONFIG" in candidate_env


def test_create_visual_pack_generates_cumulative_candidate(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    base_mcp = tmp_path / "base.mcp.json"
    base_mcp.write_text(json.dumps({
        "mcpServers": {
            "wizard": {"command": "python", "args": ["src/mcp/wizard_mcp_server.py"]},
        }
    }), encoding="utf-8")

    output_dir = tmp_path / "visual-pack"
    rc = MODULE.main([
        "create-visual-pack",
        "--stage", "visual-inspection-stage2",
        "--base-mcp", str(base_mcp),
        "--output-dir", str(output_dir),
    ])

    assert rc == 0
    metadata = json.loads((output_dir / "visual-stage.json").read_text(encoding="utf-8"))
    candidate = json.loads((output_dir / "candidate.mcp.json").read_text(encoding="utf-8"))
    baseline = json.loads((output_dir / "baseline.mcp.json").read_text(encoding="utf-8"))

    candidate_tools = candidate["mcpServers"]["wizard-codex-rollout"]["env"]["WIZARD_CODEX_ALLOWED_TOOLS"].split(",")
    baseline_tools = baseline["mcpServers"]["wizard-codex-rollout"]["env"]["WIZARD_CODEX_ALLOWED_TOOLS"].split(",")

    assert metadata["baseline_stage_id"] == "visual-inspection-stage1"
    assert "dab_find_window" in baseline_tools
    assert "dab_navigate" not in baseline_tools
    assert "dab_navigate" in candidate_tools
    assert "dab_click" not in candidate_tools
    assert "dab_send_keys" not in candidate_tools
    assert "visual stage pack" in (output_dir / "README.md").read_text(encoding="utf-8").lower()


def test_install_and_rollback_visual_pack(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    repo_mcp = tmp_path / "repo.mcp.json"
    repo_mcp.write_text(json.dumps({
        "mcpServers": {
            "wizard": {"command": "python", "args": ["src/mcp/wizard_mcp_server.py"]},
        }
    }), encoding="utf-8")

    pack_dir = tmp_path / "visual-stage1"
    rc = MODULE.main([
        "create-visual-pack",
        "--stage", "visual-inspection-stage1",
        "--base-mcp", str(repo_mcp),
        "--output-dir", str(pack_dir),
    ])
    assert rc == 0

    rc = MODULE.main([
        "install-visual-pack",
        "--stage", "visual-inspection-stage1",
        "--pack-dir", str(pack_dir),
        "--repo-mcp", str(repo_mcp),
    ])
    assert rc == 0

    applied = json.loads(repo_mcp.read_text(encoding="utf-8"))
    assert "wizard-codex-rollout" in applied["mcpServers"]
    assert (pack_dir / "live_visual_stage_state.json").exists()

    rc = MODULE.main([
        "inspect-visual-pack",
        "--stage", "visual-inspection-stage1",
        "--pack-dir", str(pack_dir),
    ])
    assert rc == 0

    rc = MODULE.main([
        "rollback-visual-pack",
        "--stage", "visual-inspection-stage1",
        "--pack-dir", str(pack_dir),
    ])
    assert rc == 0

    rolled_back = json.loads(repo_mcp.read_text(encoding="utf-8"))
    assert "wizard" in rolled_back["mcpServers"]
    assert not (pack_dir / "live_visual_stage_state.json").exists()


def test_install_visual_pack_requires_previous_stage(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)
    monkeypatch.setattr(
        MODULE,
        "_default_visual_stage_pack_dir",
        lambda stage_id: tmp_path / "visual-root" / stage_id,
    )

    repo_mcp = tmp_path / "repo.mcp.json"
    repo_mcp.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    pack_dir = tmp_path / "visual-stage2"
    rc = MODULE.main([
        "create-visual-pack",
        "--stage", "visual-inspection-stage2",
        "--base-mcp", str(repo_mcp),
        "--output-dir", str(pack_dir),
    ])
    assert rc == 0

    with pytest.raises(RuntimeError, match="requires installed stage visual-inspection-stage1 first"):
        MODULE.main([
            "install-visual-pack",
            "--stage", "visual-inspection-stage2",
            "--pack-dir", str(pack_dir),
            "--repo-mcp", str(repo_mcp),
        ])


def test_verify_visual_stage_requires_target_for_stage2(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(MODULE, "resolve_wizard_binary_path", lambda: binary)

    class DummyBridgeClient:
        def __init__(self, allowed_tools, repo_root, config_path):
            self.allowed_tools = allowed_tools

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        def request(self, method, params=None):
            if method == "initialize":
                return {"result": {"protocolVersion": "test"}}
            if method == "tools/list":
                return {"result": {"tools": [{"name": name} for name in self.allowed_tools]}}
            if method == "tools/call":
                name = (params or {}).get("name")
                if name in {"dab_click", "dab_send_keys", "git_status"}:
                    return {"result": {"isError": True}}
                return {"result": {"isError": False, "content": []}}
            raise AssertionError(f"unexpected method: {method}")

    monkeypatch.setattr(MODULE, "BridgeClient", DummyBridgeClient)

    with pytest.raises(RuntimeError, match="visual-inspection-stage2 verification requires --hwnd or --window-title-regex"):
        MODULE.main([
            "verify-visual-stage",
            "--stage", "visual-inspection-stage2",
            "--active-stage", "visual-inspection-stage1",
            "--project-root", str(tmp_path),
        ])


def test_create_sandbox_writes_expected_files(tmp_path):
    sandbox = tmp_path / "Wizard_Tool_Sandbox"

    rc = MODULE.main([
        "create-sandbox",
        "--path", str(sandbox),
    ])

    assert rc == 0
    assert (sandbox / "README.md").exists()
    assert (sandbox / "CMakeLists.txt").exists()
    assert (sandbox / "src" / "main.cpp").exists()
    assert (sandbox / "tools" / "helper.py").exists()


def test_verify_visual_pilot_uses_candidate_launcher(tmp_path):
    if os.name == "nt":
        pytest.skip("visual pilot wrapper integration is exercised separately from portable Tier 0 on Windows")

    binary = MODULE.resolve_wizard_binary_path()
    if not binary.exists():
        pytest.skip("real Wizard binary is required for the visual pilot integration test")

    output_dir = tmp_path / "visual-pack"
    rc = MODULE.main([
        "create-pack",
        "--baseline-enabled", "kb_status,search_symbols,smart_context,recall_lessons",
        "--enable-step", "codex_preflight",
        "--output-dir", str(output_dir),
    ])
    assert rc == 0

    rc = MODULE.main([
        "verify-visual-pilot",
        "--launcher", str(output_dir / MODULE._platform_wrapper_launcher_name("candidate")),
        "--env-json", str(output_dir / "candidate.codex-wrapper.env.json"),
        "--cwd", str(MODULE.REPO_ROOT),
    ])

    assert rc == 0


def test_portable_tier0_entrypoint_is_wizard_free(monkeypatch, tmp_path):
    repo = tmp_path / "ExternalRepo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "README.md").write_text("# External Repo\n" + ("text " * 80), encoding="utf-8")
    (repo / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.20)\nproject(ExternalRepo)\n",
        encoding="utf-8",
    )
    pack = tmp_path / "tier0-pack"

    monkeypatch.setattr(
        MODULE,
        "resolve_wizard_binary_path",
        lambda: (_ for _ in ()).throw(AssertionError("portable Tier 0 must not resolve Wizard binary")),
    )
    monkeypatch.setattr(
        MODULE,
        "_codex_preflight_module",
        lambda: (_ for _ in ()).throw(AssertionError("portable Tier 0 must not import codex_preflight")),
    )

    rc = MODULE.main([
        "portable-tier0",
        "verify",
        "--output-dir", str(pack),
        "--target-repo", str(repo),
        "--workspace-root", str(repo),
    ])

    assert rc == 0
    proof = json.loads((pack / "verification_result.json").read_text(encoding="utf-8"))
    assert proof["verified"] is True
    assert proof["target_repo"] == str(repo.resolve())
    assert proof["contract"]["mode"] == "portable_tier0"
    assert proof["contract"]["judgment_basis"] == "generated_artifacts_and_nonwizard_fixture"
    assert "wizard_binary_resolution" in proof["contract"]["forbidden_dependencies"]
    assert proof["checks"]["surface_check_passed"] is True
    assert proof["checks"]["pinned_workspace_enforcement"] is True
    assert proof["checks"]["fail_open_advisory_hooks"] is True
    assert proof["checks"]["surface_leakage"] is False
