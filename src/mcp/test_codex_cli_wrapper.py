import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import codex_cli_wrapper


def _first_text(message: dict) -> str:
    return message["params"]["input"][0]["text"]


def test_turn_start_injects_preflight_block_and_preserves_cwd(monkeypatch):
    monkeypatch.delenv("WIZARD_CODEX_DISABLE_PREFLIGHT", raising=False)
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-1", r"c:\repo")

    def fake_preflight_runner(**kwargs):
        assert kwargs["prompt"] == "fix the build"
        assert kwargs["cwd"] == r"c:\repo"
        assert kwargs["session_id"] == "thread-1"
        return {"preflight_block": "<codex-preflight>\nctx\n</codex-preflight>"}

    message = {
        "id": "3",
        "method": "turn/start",
        "params": {
            "threadId": "thread-1",
            "input": [
                {
                    "type": "text",
                    "text": "fix the build",
                    "text_elements": [
                        {"byteRange": {"start": 0, "end": 3}}
                    ],
                }
            ],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=fake_preflight_runner,
    )

    text_item = rewritten["params"]["input"][0]
    assert text_item["text"].startswith("<codex-preflight>")
    assert "<codex-auto-continue>" in text_item["text"]
    assert text_item["text"].index("<codex-preflight>") < text_item["text"].index("<codex-auto-continue>")
    assert text_item["text"].endswith("fix the build")
    assert text_item["text_elements"][0]["byteRange"]["start"] > 0


def test_turn_start_skips_quiet_preflight_block_but_keeps_auto_continue(monkeypatch):
    monkeypatch.delenv("WIZARD_CODEX_DISABLE_PREFLIGHT", raising=False)
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-quiet", "/repo")

    message = {
        "id": "3b",
        "method": "turn/start",
        "params": {
            "threadId": "thread-quiet",
            "input": [{"type": "text", "text": "show status"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {
            "should_inject_preflight": False,
            "preflight_block": "<codex-preflight>\nquiet\n</codex-preflight>",
        },
    )

    text_item = rewritten["params"]["input"][0]
    assert "<codex-preflight>" not in text_item["text"]
    assert "<codex-auto-continue>" in text_item["text"]
    assert text_item["text"].endswith("show status")


def test_turn_request_skips_slash_command():
    state = codex_cli_wrapper.ProxyState()
    message = {
        "id": "4",
        "method": "turn/start",
        "params": {
            "threadId": "thread-2",
            "input": [{"type": "text", "text": "/review"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"preflight_block": "should not run"},
    )

    assert rewritten == message


def test_turn_request_injects_continuation_block_for_go_on_prompt():
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-continue", r"c:\repo")
    message = {
        "id": "4b",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-continue",
            "input": [{"type": "text", "text": "go on, sorry"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {
            "should_inject_preflight": False,
            "preflight_block": "<codex-preflight>\nquiet\n</codex-preflight>",
        },
    )

    text_item = rewritten["params"]["input"][0]
    assert "<codex-continuation>" in text_item["text"]
    assert "<codex-auto-continue>" not in text_item["text"]
    assert text_item["text"].endswith("go on, sorry")


def test_turn_request_injects_auto_continue_for_normal_prompt():
    state = codex_cli_wrapper.ProxyState()
    message = {
        "id": "4c",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-normal",
            "input": [{"type": "text", "text": "please add tests for the parser"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {
            "should_inject_preflight": False,
            "preflight_block": "<codex-preflight>\nquiet\n</codex-preflight>",
        },
    )

    text_item = rewritten["params"]["input"][0]
    assert "<codex-auto-continue>" in text_item["text"]
    assert text_item["text"].endswith("please add tests for the parser")


def test_turn_request_orders_preflight_before_continuation(monkeypatch):
    monkeypatch.delenv("WIZARD_CODEX_DISABLE_PREFLIGHT", raising=False)
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-order", r"c:\repo")
    message = {
        "id": "4d",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-order",
            "input": [{"type": "text", "text": "continue with the refactor"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {
            "preflight_block": "<codex-preflight>\nctx\n</codex-preflight>",
        },
    )

    text = _first_text(rewritten)
    assert text.index("<codex-preflight>") < text.index("<codex-continuation>")
    assert text.endswith("continue with the refactor")


def test_turn_request_orders_preflight_before_auto_continue(monkeypatch):
    monkeypatch.delenv("WIZARD_CODEX_DISABLE_PREFLIGHT", raising=False)
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-order-auto", r"c:\repo")
    message = {
        "id": "4e",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-order-auto",
            "input": [{"type": "text", "text": "implement parser coverage"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {
            "preflight_block": "<codex-preflight>\nctx\n</codex-preflight>",
        },
    )

    text = _first_text(rewritten)
    assert text.index("<codex-preflight>") < text.index("<codex-auto-continue>")
    assert text.endswith("implement parser coverage")


def test_server_response_updates_thread_context():
    state = codex_cli_wrapper.ProxyState()
    state.remember_pending_thread_request("2", "thread/start", r"c:\repo")

    response = {
        "id": "2",
        "result": {
            "cwd": r"c:\repo",
            "thread": {
                "id": "thread-abc",
                "cwd": r"c:\repo",
            },
        },
    }

    codex_cli_wrapper._update_state_from_server_message(response, state)

    assert state.resolve_thread_cwd("thread-abc") == r"c:\repo"


def test_extract_file_hints_uses_mentions_and_local_images():
    items = [
        {"type": "mention", "path": r"c:\repo\src\main.cpp", "name": "main.cpp"},
        {"type": "localImage", "path": r"c:\repo\shot.png"},
        {"type": "local_image", "path": r"c:\repo\other-shot.png"},
        {"type": "text", "text": "hello"},
    ]

    hints = codex_cli_wrapper._extract_file_hints(items)

    assert r"c:\repo\src\main.cpp" in hints
    assert r"c:\repo\shot.png" in hints
    assert r"c:\repo\other-shot.png" in hints


def test_resolve_real_codex_executable_finds_latest_extension_binary(monkeypatch, tmp_path):
    home = tmp_path / "home"
    newer = home / ".vscode" / "extensions" / "openai.chatgpt-2.0.0-darwin-arm64" / "bin" / "macos-aarch64" / "codex"
    older = home / ".cursor" / "extensions" / "openai.chatgpt-1.0.0-darwin-arm64" / "bin" / "macos-aarch64" / "codex"
    older.parent.mkdir(parents=True, exist_ok=True)
    older.write_text("", encoding="utf-8")
    newer.parent.mkdir(parents=True, exist_ok=True)
    newer.write_text("", encoding="utf-8")

    older_time = 1_000_000
    newer_time = 1_000_100
    os.utime(older, (older_time, older_time))
    os.utime(newer, (newer_time, newer_time))
    monkeypatch.delenv("WIZARD_CODEX_REAL_EXE", raising=False)
    monkeypatch.setattr(codex_cli_wrapper.Path, "home", lambda: home)
    monkeypatch.setattr(codex_cli_wrapper.shutil, "which", lambda name: None)
    monkeypatch.setattr(codex_cli_wrapper.os, "name", "posix")

    resolved = codex_cli_wrapper.resolve_real_codex_executable()

    assert resolved == newer


def test_resolve_real_codex_executable_prefers_env_override(monkeypatch, tmp_path):
    override = tmp_path / "codex-real"
    override.write_text("", encoding="utf-8")
    monkeypatch.setenv("WIZARD_CODEX_REAL_EXE", str(override))
    monkeypatch.setattr(codex_cli_wrapper.shutil, "which", lambda name: "/tmp/ignored")

    resolved = codex_cli_wrapper.resolve_real_codex_executable()

    assert resolved == override


def test_build_windows_command_wraps_cmd_shim(monkeypatch):
    monkeypatch.setattr(codex_cli_wrapper.os, "name", "nt")

    command = codex_cli_wrapper._build_windows_command(
        Path(r"C:\Users\Oleh\.dotnet\tools\codex.cmd"),
        ["exec", "Reply with exactly: alive"],
    )

    assert command[:3] == ["cmd.exe", "/d", "/c"]
    assert "codex.cmd" in command[3]
    assert "Reply with exactly: alive" in command[3]


def test_build_windows_command_leaves_exe_direct(monkeypatch):
    monkeypatch.setattr(codex_cli_wrapper.os, "name", "nt")

    command = codex_cli_wrapper._build_windows_command(
        Path(r"C:\Tools\codex.exe"),
        ["exec", "status"],
    )

    assert command == [r"C:\Tools\codex.exe", "exec", "status"]


def test_handle_server_message_runs_stop_hook_and_auto_steers(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOKS", "caveat_hedge")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOK_MAX_AUTO_STEERS", "1")
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-stop", r"c:\repo")
    state.start_turn("thread-stop")
    sent_messages: list[dict] = []

    codex_cli_wrapper._handle_server_message(
        {
            "type": "item.completed",
            "item": {"type": "agent_message", "text": "The import flow is stable now."},
        },
        state,
        sent_messages.append,
        stop_hook_runner=lambda **_: {"returncode": 0, "stderr": "", "stdout": ""},
    )
    assert sent_messages == []

    codex_cli_wrapper._handle_server_message(
        {"type": "item.completed", "item": {"type": "agent_message", "text": "If you want, I'll expand the projection next."}},
        state,
        sent_messages.append,
        stop_hook_runner=lambda **_: {
            "returncode": 2,
            "stderr": 'STOP BLOCKED: hedge/caveat language detected (matched: "if you want, i\'ll").',
            "stdout": "",
        },
    )
    codex_cli_wrapper._handle_server_message(
        {"type": "turn.completed"},
        state,
        sent_messages.append,
        stop_hook_runner=lambda **_: {
            "returncode": 2,
            "stderr": 'STOP BLOCKED: hedge/caveat language detected (matched: "if you want, i\'ll").',
            "stdout": "",
        },
    )

    assert len(sent_messages) == 1
    assert sent_messages[0]["method"] == "turn/steer"
    assert sent_messages[0]["params"]["threadId"] == "thread-stop"
    assert "<codex-stop-hook>" in sent_messages[0]["params"]["input"][0]["text"]


def test_handle_server_message_respects_stop_hook_auto_steer_limit(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOKS", "caveat_hedge")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOK_MAX_AUTO_STEERS", "0")
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-stop", r"c:\repo")
    state.start_turn("thread-stop")
    sent_messages: list[dict] = []

    codex_cli_wrapper._handle_server_message(
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Next step is straightforward: do more work."}},
        state,
        sent_messages.append,
        stop_hook_runner=lambda **_: {
            "returncode": 2,
            "stderr": 'STOP BLOCKED: hedge/caveat language detected (matched: "next step is").',
            "stdout": "",
        },
    )
    codex_cli_wrapper._handle_server_message(
        {"type": "turn.completed"},
        state,
        sent_messages.append,
        stop_hook_runner=lambda **_: {"returncode": 0, "stderr": "", "stdout": ""},
    )

    assert sent_messages == []


def test_handle_server_message_passes_recent_prompts_to_premature_stop(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOKS", "premature_stop")
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-prompts", r"c:\repo")
    start_message = {
        "id": "17",
        "method": "turn/start",
        "params": {
            "threadId": "thread-prompts",
            "input": [{"type": "text", "text": "Implement all phases and verify them."}],
        },
    }
    codex_cli_wrapper.maybe_rewrite_client_request(
        start_message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )
    steer_message = {
        "id": "18",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-prompts",
            "input": [{"type": "text", "text": "Please do not stop after only the first phase."}],
        },
    }
    codex_cli_wrapper.maybe_rewrite_client_request(
        steer_message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )
    state.start_turn("thread-prompts")
    payloads: list[dict] = []
    sent_messages: list[dict] = []

    codex_cli_wrapper._handle_server_message(
        {"type": "item.completed", "item": {"type": "agent_message", "text": "I finished the first part only."}},
        state,
        sent_messages.append,
        stop_hook_runner=lambda **kwargs: payloads.append(kwargs["payload"]) or {
            "returncode": 0,
            "stdout": json.dumps({"decision": "block", "reason": "continue"}),
            "stderr": "",
        },
    )
    codex_cli_wrapper._handle_server_message(
        {"type": "turn.completed"},
        state,
        sent_messages.append,
        stop_hook_runner=lambda **kwargs: payloads.append(kwargs["payload"]) or {
            "returncode": 0,
            "stdout": json.dumps({"decision": "block", "reason": "continue"}),
            "stderr": "",
        },
    )

    assert payloads
    assert payloads[-1]["last_user"] == "Please do not stop after only the first phase."
    assert payloads[-1]["earlier_user"] == "Implement all phases and verify them."
    assert sent_messages and sent_messages[0]["method"] == "turn/steer"


def test_run_exec_with_stop_hooks_resumes_once(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOKS", "caveat_hedge")
    calls = []

    def fake_run(command, input=None, capture_output=None, text=None, check=None):
        calls.append({"command": command, "input": input})
        if len(calls) == 1:
            return SimpleNamespace(
                returncode=0,
                stdout="\n".join([
                    json.dumps({"type": "thread.started", "thread_id": "thread-exec"}),
                    json.dumps({"type": "turn.started"}),
                    json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Next step is straightforward: add more tests."}}),
                    json.dumps({"type": "turn.completed", "usage": {"output_tokens": 10}}),
                ]),
                stderr="",
            )
        return SimpleNamespace(
            returncode=0,
            stdout="\n".join([
                json.dumps({"type": "thread.started", "thread_id": "thread-exec"}),
                json.dumps({"type": "turn.started"}),
                json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Implemented the tests and verified them."}}),
                json.dumps({"type": "turn.completed", "usage": {"output_tokens": 12}}),
            ]),
            stderr="",
        )

    with patch("sys.stdin", io.StringIO("Reply with exactly: Next step is straightforward: add more tests.")), patch("sys.stdout", new_callable=io.StringIO) as stdout, patch.object(codex_cli_wrapper.subprocess, "run", side_effect=fake_run), patch.object(codex_cli_wrapper, "_run_stop_hooks_for_completed_turn", return_value={"phrase": "next step is", "reason": "continue"}):
        rc = codex_cli_wrapper.run_exec_with_stop_hooks(
            Path(r"C:\Tools\codex.exe"),
            ["exec", "-"],
        )
        rendered = stdout.getvalue()

    assert rc == 0
    assert "Implemented the tests and verified them." in rendered
    assert len(calls) == 2
    assert "resume" in calls[1]["command"]
