import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codex_wrapper_launcher


def test_load_wrapper_env_valid(tmp_path):
    env_file = tmp_path / "env.json"
    env_file.write_text(json.dumps({"FOO": "bar", "BAZ": "qux"}))
    result = codex_wrapper_launcher.load_wrapper_env(env_file)
    assert result == {"FOO": "bar", "BAZ": "qux"}


def test_load_wrapper_env_empty_object(tmp_path):
    env_file = tmp_path / "env.json"
    env_file.write_text("{}")
    assert codex_wrapper_launcher.load_wrapper_env(env_file) == {}


def test_load_wrapper_env_rejects_non_object(tmp_path):
    env_file = tmp_path / "env.json"
    env_file.write_text(json.dumps(["a", "b"]))
    with pytest.raises(ValueError, match="must be an object"):
        codex_wrapper_launcher.load_wrapper_env(env_file)


def test_load_wrapper_env_rejects_invalid_json(tmp_path):
    env_file = tmp_path / "env.json"
    env_file.write_text("not json")
    with pytest.raises(json.JSONDecodeError):
        codex_wrapper_launcher.load_wrapper_env(env_file)


def test_load_wrapper_env_requires_string_values(tmp_path):
    env_path = tmp_path / "wrapper.json"
    env_path.write_text(json.dumps({"WIZARD_CODEX_CONFIG": "/tmp/config", "BAD": 7}), encoding="utf-8")

    try:
        codex_wrapper_launcher.load_wrapper_env(env_path)
    except ValueError as exc:
        assert "string" in str(exc)
    else:
        raise AssertionError("expected ValueError for non-string wrapper env value")


def test_main_execs_wrapper_with_loaded_env(monkeypatch, tmp_path):
    env_path = tmp_path / "wrapper.json"
    env_path.write_text(
        json.dumps({
            "WIZARD_CODEX_BINARY": "/tmp/wizard",
            "WIZARD_CODEX_CONFIG": "/tmp/config.yaml",
        }),
        encoding="utf-8",
    )

    captured = {}

    def fake_run(command, env, check):
        captured["command"] = command
        captured["env"] = env
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(codex_wrapper_launcher.subprocess, "run", fake_run)

    rc = codex_wrapper_launcher.main([
        "--env-json", str(env_path),
        "--python", "python3",
        "--",
        "exec",
        "Reply with exactly: alive",
    ])

    assert rc == 0
    assert captured["command"][0] == "python3"
    assert Path(captured["command"][1]) == codex_wrapper_launcher.WRAPPER_PATH
    assert captured["command"][2:] == ["exec", "Reply with exactly: alive"]
    assert captured["env"]["WIZARD_CODEX_BINARY"] == "/tmp/wizard"
    assert captured["env"]["WIZARD_CODEX_CONFIG"] == "/tmp/config.yaml"
    assert captured["env"]["PATH"] == os.environ["PATH"]


def test_main_preserves_loop_modifier_args(monkeypatch, tmp_path):
    env_path = tmp_path / "wrapper.json"
    env_path.write_text(json.dumps({"WIZARD_CODEX_CONFIG": "/tmp/config.yaml"}), encoding="utf-8")

    captured = {}

    def fake_run(command, env, check):
        captured["command"] = command
        captured["env"] = env
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(codex_wrapper_launcher.subprocess, "run", fake_run)

    rc = codex_wrapper_launcher.main([
        "--env-json", str(env_path),
        "--python", "python3",
        "--",
        "loop",
        "resume",
    ])

    assert rc == 0
    assert captured["command"][0] == "python3"
    assert Path(captured["command"][1]) == codex_wrapper_launcher.WRAPPER_PATH
    assert captured["command"][2:] == ["loop", "resume"]


def test_main_scrubs_managed_target_env_for_loop_controller(monkeypatch, tmp_path):
    env_path = tmp_path / "wrapper.json"
    env_path.write_text(json.dumps({"WIZARD_CODEX_CONFIG": "/tmp/config.yaml"}), encoding="utf-8")
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_SESSION_ID", "codex-old")
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_PROVIDER", "codex")
    monkeypatch.setenv("WIZARD_PWSH_CONTROL_PIPE", "wizard-loop-codex-old")
    monkeypatch.setenv("WIZARD_PWSH_CONTROL", "1")
    captured = {}

    def fake_run(command, env, check):
        captured["command"] = command
        captured["env"] = env
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(codex_wrapper_launcher.subprocess, "run", fake_run)

    rc = codex_wrapper_launcher.main([
        "--env-json", str(env_path),
        "--python", "python3",
        "--",
        "loop",
        "resume",
    ])

    assert rc == 0
    assert "WIZARD_MANAGED_TERMINAL_SESSION_ID" not in captured["env"]
    assert "WIZARD_MANAGED_TERMINAL_PROVIDER" not in captured["env"]
    assert "WIZARD_PWSH_CONTROL_PIPE" not in captured["env"]
    assert captured["env"]["WIZARD_PWSH_CONTROL"] == "1"


def test_main_keeps_managed_target_env_for_plain_resume(monkeypatch, tmp_path):
    env_path = tmp_path / "wrapper.json"
    env_path.write_text(json.dumps({"WIZARD_CODEX_CONFIG": "/tmp/config.yaml"}), encoding="utf-8")
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_SESSION_ID", "codex-current")
    monkeypatch.setenv("WIZARD_PWSH_CONTROL_PIPE", "wizard-loop-codex-current")
    captured = {}

    def fake_run(command, env, check):
        captured["command"] = command
        captured["env"] = env
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(codex_wrapper_launcher.subprocess, "run", fake_run)

    rc = codex_wrapper_launcher.main([
        "--env-json", str(env_path),
        "--python", "python3",
        "--",
        "resume",
    ])

    assert rc == 0
    assert captured["env"]["WIZARD_MANAGED_TERMINAL_SESSION_ID"] == "codex-current"
    assert captured["env"]["WIZARD_PWSH_CONTROL_PIPE"] == "wizard-loop-codex-current"


def test_main_execs_agent_bridge_with_loaded_env(monkeypatch, tmp_path):
    env_path = tmp_path / "wrapper.json"
    env_path.write_text(json.dumps({"WIZARD_CODEX_CONFIG": "/tmp/config.yaml"}), encoding="utf-8")

    captured = {}

    def fake_run(command, env, check):
        captured["command"] = command
        captured["env"] = env
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(codex_wrapper_launcher.subprocess, "run", fake_run)

    rc = codex_wrapper_launcher.main([
        "--env-json", str(env_path),
        "--python", "python3",
        "--agent-bridge",
        "--",
        "--automation-prefix",
        "demo",
    ])

    assert rc == 0
    assert captured["command"][0] == "python3"
    assert Path(captured["command"][1]) == codex_wrapper_launcher.AGENT_BRIDGE_PATH
    assert captured["command"][2:] == ["--automation-prefix", "demo"]
    assert captured["env"]["WIZARD_CODEX_CONFIG"] == "/tmp/config.yaml"


def test_build_exec_command_basic():
    cmd = codex_wrapper_launcher.build_exec_command("/usr/bin/python3", ["app-server"])
    assert cmd[0] == "/usr/bin/python3"
    assert cmd[1] == str(codex_wrapper_launcher.WRAPPER_PATH)
    assert cmd[2] == "app-server"


def test_build_exec_command_no_args():
    cmd = codex_wrapper_launcher.build_exec_command("python", [])
    assert len(cmd) == 2


def test_build_exec_command_multiple_args():
    cmd = codex_wrapper_launcher.build_exec_command("python", ["--verbose", "--port", "8080"])
    assert cmd[2:] == ["--verbose", "--port", "8080"]


def test_build_exec_command_agent_bridge():
    cmd = codex_wrapper_launcher.build_exec_command("python", ["--automation-prefix", "demo"], agent_bridge=True)
    assert Path(cmd[1]) == codex_wrapper_launcher.AGENT_BRIDGE_PATH
    assert cmd[2:] == ["--automation-prefix", "demo"]


def test_main_preserves_existing_env(monkeypatch, tmp_path):
    env_file = tmp_path / "env.json"
    env_file.write_text(json.dumps({"NEW_VAR": "new"}))

    monkeypatch.setenv("WIZARD_TEST_EXISTING", "yes")

    def fake_run(command, env, check):
        assert env["WIZARD_TEST_EXISTING"] == "yes"
        assert env["NEW_VAR"] == "new"
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(codex_wrapper_launcher.subprocess, "run", fake_run)

    assert codex_wrapper_launcher.main(["--env-json", str(env_file)]) == 0


def test_main_missing_env_json_errors():
    with pytest.raises(SystemExit):
        codex_wrapper_launcher.main([])
