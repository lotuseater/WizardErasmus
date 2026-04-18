import codex_bridge_server as bridge
import wizard_binary


def test_filter_tools_respects_allowed_env(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_ALLOWED_TOOLS", "kb_status, smart_context")

    filtered = bridge._filter_tools([
        {"name": "kb_status"},
        {"name": "search_symbols"},
        {"name": "smart_context"},
    ])

    assert [tool["name"] for tool in filtered] == ["kb_status", "smart_context"]


def test_load_tools_applies_filter(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_ALLOWED_TOOLS", "kb_status")
    monkeypatch.setattr(bridge, "_tool_cache", None)
    monkeypatch.setattr(bridge, "_run_binary", lambda args: {
        "tools": [
            {"name": "kb_status", "description": "status", "input_schema": {}},
            {"name": "search_symbols", "description": "symbols", "input_schema": {}},
        ]
    })

    tools = bridge._load_tools()

    assert [tool["name"] for tool in tools] == ["kb_status"]


def test_load_tools_normalizes_object_schema_without_properties(monkeypatch):
    monkeypatch.delenv("WIZARD_CODEX_ALLOWED_TOOLS", raising=False)
    monkeypatch.setattr(bridge, "_tool_cache", None)
    monkeypatch.setattr(bridge, "_run_binary", lambda args: {
        "tools": [
            {
                "name": "kb_status",
                "description": "status",
                "input_schema": {"type": "object", "properties": None},
            },
        ]
    })

    tools = bridge._load_tools()

    assert tools[0]["inputSchema"] == {"type": "object", "properties": {}}


def test_handle_tools_call_rejects_unlisted_tool(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_ALLOWED_TOOLS", "kb_status")
    responses = []
    monkeypatch.setattr(bridge, "_respond", lambda request_id, result: responses.append((request_id, result)))

    bridge._handle_tools_call("7", {"name": "search_symbols", "arguments": {}})

    assert responses
    assert responses[0][0] == "7"
    assert responses[0][1]["isError"] is True
    assert "tool_not_enabled_for_rollout_step" in responses[0][1]["content"][0]["text"]


def test_resolve_binary_path_prefers_existing_candidate(monkeypatch, tmp_path):
    monkeypatch.delenv("WIZARD_CODEX_BINARY", raising=False)
    expected = tmp_path / "build-host" / ("wizard_erasmus.exe" if wizard_binary.os.name == "nt" else "wizard_erasmus")
    expected.parent.mkdir(parents=True)
    expected.write_text("", encoding="utf-8")

    resolved = wizard_binary.resolve_binary_path(repo_root=tmp_path)

    assert resolved == expected


def test_resolve_config_path_prefers_env(monkeypatch, tmp_path):
    expected = tmp_path / "rollout.yaml"
    monkeypatch.setenv("WIZARD_CODEX_CONFIG", str(expected))

    resolved = wizard_binary.resolve_config_path(repo_root=tmp_path)

    assert resolved == expected


def test_run_binary_passes_config_flag(monkeypatch, tmp_path):
    binary = tmp_path / "build-host" / "wizard_erasmus"
    config = tmp_path / "wizard.rollout.config.yaml"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    config.write_text("workspaces: []\n", encoding="utf-8")

    monkeypatch.setenv("WIZARD_CODEX_BINARY", str(binary))
    monkeypatch.setenv("WIZARD_CODEX_CONFIG", str(config))

    captured = {}

    class _Proc:
        returncode = 0
        stdout = '{"success": true, "tools": []}'
        stderr = ""

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return _Proc()

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)

    payload = bridge._run_binary(["--list-tools", "--tool-profile", "codex"])

    assert payload["success"] is True
    assert captured["command"][:3] == [str(binary), "--config", str(config)]


def test_main_ignores_initialized_notification(monkeypatch):
    messages = iter([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
    ])
    responses = []

    def fake_read_message():
        try:
            return next(messages)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr(bridge, "_read_message", fake_read_message)
    monkeypatch.setattr(bridge, "_write_message", lambda message: responses.append(message))

    bridge.main()

    assert responses == [{
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "wizard-codex-bridge", "version": "1.0.0"},
        },
    }]
