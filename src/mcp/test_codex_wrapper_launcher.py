import json
import os

import codex_wrapper_launcher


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

    def fake_execvpe(executable, command, env):
        captured["executable"] = executable
        captured["command"] = command
        captured["env"] = env
        raise SystemExit(0)

    monkeypatch.setattr(codex_wrapper_launcher.os, "execvpe", fake_execvpe)

    try:
        codex_wrapper_launcher.main([
            "--env-json", str(env_path),
            "--python", "python3",
            "--",
            "exec",
            "Reply with exactly: alive",
        ])
    except SystemExit as exc:
        assert exc.code == 0
    else:
        raise AssertionError("expected fake execvpe to terminate main")

    assert captured["executable"] == "python3"
    assert captured["command"][1].endswith("src/mcp/codex_cli_wrapper.py")
    assert captured["command"][2:] == ["exec", "Reply with exactly: alive"]
    assert captured["env"]["WIZARD_CODEX_BINARY"] == "/tmp/wizard"
    assert captured["env"]["WIZARD_CODEX_CONFIG"] == "/tmp/config.yaml"
    assert captured["env"]["PATH"] == os.environ["PATH"]
