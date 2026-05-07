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


def test_parse_wrapper_args_accepts_permission_mode():
    profile, permission_mode, content_scope, forwarded = codex_cli_wrapper._parse_wrapper_args(
        ["--wizard-profile", "compact", "--wizard-permission-mode", "guarded", "--wizard-content-scope", "wide", "exec", "-"]
    )
    assert profile == "compact"
    assert permission_mode == "guarded"
    assert content_scope == "wide"
    assert forwarded == ["exec", "-"]


def test_apply_wrapper_profile_defaults_to_full_permissions():
    env_updates = codex_cli_wrapper._apply_wrapper_profile("full", "full_permissions", "narrow_engineering")
    assert env_updates["WIZARD_CODEX_PROFILE"] == "full"
    assert env_updates["WIZARD_CODEX_PERMISSION_MODE"] == "full_permissions"
    assert env_updates["WIZARD_CODEX_CONTENT_SCOPE"] == "narrow_engineering"
    assert env_updates["WIZARD_CODEX_STOP_HOOKS"] == ""
    assert env_updates["WIZARD_CODEX_STOP_HOOK_MAX_AUTO_STEERS"] == "0"


def test_inject_permission_mode_cli_args_full_permissions(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_PERMISSION_MODE", "full_permissions")
    rewritten = codex_cli_wrapper._inject_permission_mode_cli_args(["exec", "--json", "-"])
    assert rewritten[:4] == ["--ask-for-approval", "never", "--sandbox", "danger-full-access"]


def test_enabled_stop_hooks_disabled_in_full_permissions(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_PERMISSION_MODE", "full_permissions")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOKS", "premature_stop,caveat_hedge")
    assert codex_cli_wrapper.enabled_stop_hooks() == []
    assert codex_cli_wrapper.stop_hook_max_auto_steers() == 0


def test_content_scope_block_added_for_narrow_engineering(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_CONTENT_SCOPE", "narrow_engineering")
    rewritten = codex_cli_wrapper._rewrite_prompt_with_local_summaries("inspect the restore flow", cwd=r"c:\repo")
    assert "<codex-content-scope>" in rewritten
    assert "src/" in rewritten
    assert "artifacts/" in rewritten


def test_content_scope_block_skipped_for_wide(monkeypatch):
    monkeypatch.setenv("WIZARD_CODEX_CONTENT_SCOPE", "wide")
    rewritten = codex_cli_wrapper._rewrite_prompt_with_local_summaries("inspect the restore flow", cwd=r"c:\repo")
    assert "<codex-content-scope>" not in rewritten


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


def test_turn_request_injects_saved_continuation_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-summary",
        cwd=r"c:\repo",
        last_user="Implement the parser changes and run tests.",
        earlier_user="Please continue.",
        assistant_text="Updated parser coverage and fixed the failing branch.",
        token_usage={"inputTokens": 1200, "cachedInputTokens": 800, "outputTokens": 240},
    )
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-summary", r"c:\repo")
    message = {
        "id": "4d2",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-summary",
            "input": [{"type": "text", "text": "continue with the refactor"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )

    text = _first_text(rewritten)
    assert "<codex-continuation-summary>" in text
    assert "latest assistant result: Updated parser coverage and fixed the failing branch." in text
    assert text.index("<codex-continuation-summary>") < text.index("<codex-continuation>")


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


def test_turn_request_injects_verification_summary_for_commit_prompt(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-verify",
        cwd=r"c:\repo",
        last_user="Run tests and verify the fix.",
        earlier_user="Please continue.",
        assistant_text="ctest passed and the rebuild is clean.",
        token_usage={"inputTokens": 900, "cachedInputTokens": 300, "outputTokens": 120},
    )
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-verify", r"c:\repo")
    message = {
        "id": "4e2",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-verify",
            "input": [{"type": "text", "text": "commit, push"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )

    text = _first_text(rewritten)
    assert "<codex-verification-summary>" in text
    assert "ctest passed and the rebuild is clean." in text
    assert "<codex-auto-continue>" in text


def test_turn_request_injects_live_runtime_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-runtime",
        cwd=r"c:\repo",
        last_user="Inspect the live runtime session and see why the window is stuck.",
        earlier_user="Please continue.",
        assistant_text="The live runtime session is stuck in planning and the window never repaints.",
        token_usage={"inputTokens": 700, "cachedInputTokens": 120, "outputTokens": 90},
    )
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-runtime", r"c:\repo")
    message = {
        "id": "4e3",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-runtime",
            "input": [{"type": "text", "text": "inspect the live runtime window again"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )

    text = _first_text(rewritten)
    assert "<codex-live-runtime-summary>" in text
    assert "latest assistant result: The live runtime session is stuck in planning and the window never repaints." in text


def test_turn_request_injects_output_distillation_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    long_output = "\n".join(
        [
            "Running ctest --test-dir build --output-on-failure",
            "Test #14 failed: parser regression",
            "error: expected token mismatch in parser_state.cpp",
            "warning: stale fixture reused",
            "12 tests passed, 1 tests failed out of 13",
            "Build finished with failures",
        ]
        + [f"trace line {i}" for i in range(40)]
    )
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-distill",
        cwd=r"c:\repo",
        last_user="Run tests and inspect the failing output.",
        earlier_user="Please continue.",
        assistant_text=long_output,
        token_usage={"inputTokens": 1400, "cachedInputTokens": 200, "outputTokens": 400},
    )
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-distill", r"c:\repo")
    message = {
        "id": "4e4",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-distill",
            "input": [{"type": "text", "text": "go on"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )

    text = _first_text(rewritten)
    assert "<codex-output-distillation>" in text
    assert "large output distilled:" in text
    assert "output signals:" in text
    assert "<codex-continuation>" in text


def test_output_distillation_keeps_late_failure_signals(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    long_output = "\n".join(
        ["Starting long verification log"]
        + [f"neutral progress line {i}" for i in range(120)]
        + [
            "FAILED tests/parser/test_tail.py::test_tail - AssertionError: bad token",
            "error: unexpected token in src/parser.py",
        ]
    )
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-late-distill",
        cwd=r"c:\repo",
        last_user="Run tests and inspect the failing output.",
        earlier_user="Please continue.",
        assistant_text=long_output,
    )

    summary = codex_cli_wrapper._load_latest_summary(
        "output_distillation",
        thread_id="thread-late-distill",
        cwd=r"c:\repo",
    )
    assert summary is not None
    distilled = summary["distilled_output"]
    assert distilled["signal_counts"]["errors"] == 2
    assert distilled["signal_counts"]["failures"] == 1
    assert any("test_tail.py" in signal for signal in distilled["signals"])
    assert "src/parser.py" in distilled["files"]

    block = codex_cli_wrapper._output_distillation_block(summary)
    assert "output counts: errors=2, failures=1" in block
    assert "src/parser.py" in block


def test_output_distillation_pass_signals_use_word_boundaries():
    long_output = "\n".join(
        [
            "starting output distillation",
            "token refresh still pending",
            "look at src/auth/token_refresh.py",
            "smoke fixture prepared",
            "ok",
            "pass: parser smoke",
        ]
        + [f"neutral trace line {i}" for i in range(80)]
    )

    distilled = codex_cli_wrapper._distill_output_text(long_output)

    assert distilled is not None
    assert distilled["signal_counts"]["passes"] == 2
    assert "ok" in distilled["signals"]
    assert "pass: parser smoke" in distilled["signals"]
    assert not any(signal == "token refresh still pending" for signal in distilled["signals"])
    assert not any(signal == "look at src/auth/token_refresh.py" for signal in distilled["signals"])
    assert not any(signal == "smoke fixture prepared" for signal in distilled["signals"])


def test_output_distillation_does_not_count_zero_result_statuses_as_failures():
    long_output = "\n".join(
        [
            "pytest summary",
            "100 passed, 0 failed, 0 errors, 0 warnings in 12.34s",
            "Build succeeded with no errors and no warnings",
        ]
        + [f"neutral trace line {i}" for i in range(80)]
    )

    distilled = codex_cli_wrapper._distill_output_text(long_output)

    assert distilled is not None
    assert distilled["signal_counts"]["failures"] == 0
    assert distilled["signal_counts"]["errors"] == 0
    assert distilled["signal_counts"]["warnings"] == 0
    assert distilled["signal_counts"]["passes"] >= 1


def test_output_distillation_counts_nonzero_category_only():
    long_output = "\n".join(
        [
            "pytest summary",
            "1 failed, 0 errors, 0 warnings in 1.23s",
        ]
        + [f"neutral trace line {i}" for i in range(80)]
    )

    distilled = codex_cli_wrapper._distill_output_text(long_output)

    assert distilled is not None
    assert distilled["signal_counts"]["failures"] == 1
    assert distilled["signal_counts"]["errors"] == 0
    assert distilled["signal_counts"]["warnings"] == 0


def test_turn_request_injects_chain_packets_for_commit_prompt(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    assistant_text = "\n".join(
        [
            "git diff --stat shows parser_state.cpp and tests/parser_state_test.py changed.",
            "Test #14 failed: parser regression",
            "error: expected token mismatch in parser_state.cpp",
            "Modified files: src/parser_state.cpp, tests/parser_state_test.py",
        ]
    )
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-chain",
        cwd=r"c:\repo",
        last_user="Review the diff, run tests, then commit and push.",
        earlier_user="Please continue.",
        assistant_text=assistant_text,
        token_usage={"inputTokens": 900, "cachedInputTokens": 200, "outputTokens": 180},
    )
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-chain", r"c:\repo")
    message = {
        "id": "4e4-chain",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-chain",
            "input": [{"type": "text", "text": "commit, push"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )

    text = _first_text(rewritten)
    assert "<codex-chain-packets>" in text
    assert "Recent test/build chain result" in text
    assert "Recent diff/status chain result" in text
    assert "parser_state.cpp" in text


def test_turn_request_injects_not_green_summary_for_continuation(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-not-green",
        cwd=r"c:\repo",
        last_user="Run tests and keep fixing until green.",
        earlier_user="Implement the plan.",
        assistant_text="The long visual test is still not green: worker-1 terminal stayed empty.",
    )
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-not-green", r"c:\repo")
    message = {
        "id": "4e4-not-green",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-not-green",
            "input": [{"type": "text", "text": "go on"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )

    text = _first_text(rewritten)
    assert "<codex-not-green>" in text
    assert "worker-1 terminal stayed empty" in text
    assert text.index("<codex-not-green>") < text.index("<codex-continuation>")


def test_green_verification_clears_not_green_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-clear-not-green",
        cwd=r"c:\repo",
        last_user="Run tests and keep fixing until green.",
        earlier_user="Implement the plan.",
        assistant_text="pytest failed: 1 failed, 12 passed.",
    )
    assert codex_cli_wrapper._load_latest_summary("not_green", thread_id="thread-clear-not-green", cwd=r"c:\repo")

    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-clear-not-green",
        cwd=r"c:\repo",
        last_user="Rerun pytest.",
        earlier_user="Run tests and keep fixing until green.",
        assistant_text="pytest passed. All tests passed; verification is green.",
    )

    assert codex_cli_wrapper._load_latest_summary("not_green", thread_id="thread-clear-not-green", cwd=r"c:\repo") is None


def test_turn_request_injects_resume_summary_once_after_resume(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    monkeypatch.setenv("WIZARD_CODEX_PROFILE", "compact")
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-resume",
        cwd=r"c:\repo",
        last_user="Please continue.",
        earlier_user="Implement the plan.",
        assistant_text="Completed the parser branch and left only verification.",
    )
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-resume", r"c:\repo")
    state.mark_resume_summary_pending("thread-resume")
    message = {
        "id": "4e5",
        "method": "turn/start",
        "params": {
            "threadId": "thread-resume",
            "input": [{"type": "text", "text": "go on"}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )
    text = _first_text(rewritten)
    assert "<codex-resume-summary>" in text
    assert "Completed the parser branch and left only verification." in text

    rewritten_again = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {"should_inject_preflight": False, "preflight_block": ""},
    )
    assert _first_text(rewritten_again).count("<codex-resume-summary>") == 0


def test_turn_request_injects_visual_guidance_for_live_visual_prompt():
    state = codex_cli_wrapper.ProxyState()
    message = {
        "id": "4f",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-visual",
            "input": [{"type": "text", "text": "Open Notepad, click the visible button, and tell me what changed on screen."}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {
            "should_inject_preflight": False,
            "preflight_block": "",
        },
    )

    text = _first_text(rewritten)
    assert "<codex-visual-guidance>" in text
    assert "Requested visual mode: interact" in text
    assert text.endswith("Open Notepad, click the visible button, and tell me what changed on screen.")


def test_turn_request_skips_visual_guidance_for_plain_repo_prompt():
    state = codex_cli_wrapper.ProxyState()
    message = {
        "id": "4g",
        "method": "turn/steer",
        "params": {
            "threadId": "thread-plain",
            "input": [{"type": "text", "text": "Summarize README.md in one sentence."}],
        },
    }

    rewritten = codex_cli_wrapper.maybe_rewrite_client_request(
        message,
        state,
        preflight_runner=lambda **_: {
            "should_inject_preflight": False,
            "preflight_block": "",
        },
    )

    text = _first_text(rewritten)
    assert "<codex-visual-guidance>" not in text


def test_classify_visual_prompt_detects_browser_visual_action():
    classification = codex_cli_wrapper.classify_visual_prompt(
        "Open the browser page, click the visible Primary Action button, and describe what changed on screen."
    )

    assert classification is not None
    assert classification["mode"] == "interact"
    assert "browser" in classification["apps"]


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


def test_resolve_real_codex_executable_prefers_native_over_cmd_override(monkeypatch, tmp_path):
    shim = tmp_path / "codex.cmd"
    native = tmp_path / "codex.exe"
    shim.write_text("", encoding="utf-8")
    native.write_text("", encoding="utf-8")
    monkeypatch.setattr(codex_cli_wrapper.os, "name", "nt")
    monkeypatch.setenv("WIZARD_CODEX_REAL_EXE", str(shim))
    monkeypatch.setenv("WIZARD_CODEX_STANDARD_NPM_NATIVE_EXE", str(native))

    resolved = codex_cli_wrapper.resolve_real_codex_executable()

    assert resolved == native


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
    monkeypatch.setenv("WIZARD_CODEX_PERMISSION_MODE", "guarded")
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


def test_handle_server_message_persists_continuation_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-save", r"c:\repo")
    state.set_thread_token_usage("thread-save", {"inputTokens": 50, "cachedInputTokens": 25, "outputTokens": 10})
    state.remember_prompt("thread-save", "Please continue with the parser work.")
    state.remember_prompt("thread-save", "Implement the remaining parser tests.")
    state.start_turn("thread-save")

    codex_cli_wrapper._handle_server_message(
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Implemented the remaining parser tests and verified them."}},
        state,
        lambda _: None,
        stop_hook_runner=lambda **_: {"returncode": 0, "stderr": "", "stdout": ""},
    )
    codex_cli_wrapper._handle_server_message(
        {"type": "turn.completed"},
        state,
        lambda _: None,
        stop_hook_runner=lambda **_: {"returncode": 0, "stderr": "", "stdout": ""},
    )

    summary = codex_cli_wrapper._load_latest_summary("continuation", thread_id="thread-save", cwd=r"c:\repo")
    assert summary is not None
    assert summary["assistant_excerpt"] == "Implemented the remaining parser tests and verified them."
    assert summary["token_usage"]["cachedInputTokens"] == 25


def test_handle_server_message_persists_runtime_and_output_sidecars(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    state = codex_cli_wrapper.ProxyState()
    state.set_thread_cwd("thread-runtime-save", r"c:\repo")
    state.set_thread_token_usage("thread-runtime-save", {"inputTokens": 80, "cachedInputTokens": 40, "outputTokens": 20})
    state.remember_prompt("thread-runtime-save", "inspect the live runtime session and screenshot")
    state.start_turn("thread-runtime-save")
    assistant_text = "\n".join(
        [
            "Runtime inspection started",
            "error: hidden window never repainted",
            "warning: reconnect loop still active",
        ]
        + [f"detail line {i}" for i in range(30)]
    )

    codex_cli_wrapper._handle_server_message(
        {"type": "item.completed", "item": {"type": "agent_message", "text": assistant_text}},
        state,
        lambda _: None,
        stop_hook_runner=lambda **_: {"returncode": 0, "stderr": "", "stdout": ""},
    )
    codex_cli_wrapper._handle_server_message(
        {"type": "turn.completed"},
        state,
        lambda _: None,
        stop_hook_runner=lambda **_: {"returncode": 0, "stderr": "", "stdout": ""},
    )

    runtime_summary = codex_cli_wrapper._load_latest_summary("live_runtime", thread_id="thread-runtime-save", cwd=r"c:\repo")
    output_summary = codex_cli_wrapper._load_latest_summary("output_distillation", thread_id="thread-runtime-save", cwd=r"c:\repo")
    chain_summary = codex_cli_wrapper._load_latest_summary("chain_packets", thread_id="thread-runtime-save", cwd=r"c:\repo")
    assert runtime_summary is not None
    assert output_summary is not None
    assert chain_summary is not None
    assert output_summary["distilled_output"]["line_count"] >= 30
    assert runtime_summary["token_usage"]["cachedInputTokens"] == 40
    assert "test_failure_packet" in chain_summary["chain_packets"]


def test_rewrite_exec_prompt_args_injects_verification_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-exec-summary",
        cwd=os.getcwd(),
        last_user="Run tests and verify the fix.",
        earlier_user="Please continue.",
        assistant_text="ctest passed and the rebuild is clean.",
    )

    rewritten_args, rewritten_stdin, original_prompt = codex_cli_wrapper._rewrite_exec_prompt_args(
        ["exec", "commit, push", "--json"],
        "",
    )

    assert original_prompt == "commit, push"
    assert rewritten_stdin == ""
    assert "<codex-verification-summary>" in rewritten_args[1]
    assert "<codex-auto-continue>" in rewritten_args[1]


def test_rewrite_exec_prompt_args_injects_runtime_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-exec-runtime",
        cwd=os.getcwd(),
        last_user="inspect the live runtime session and screenshot",
        earlier_user="Please continue.",
        assistant_text="The runtime window is stuck and the screenshot confirms the stale spinner.",
    )

    rewritten_args, rewritten_stdin, original_prompt = codex_cli_wrapper._rewrite_exec_prompt_args(
        ["exec", "inspect the live runtime session again", "--json"],
        "",
    )

    assert original_prompt == "inspect the live runtime session again"
    assert rewritten_stdin == ""
    assert "<codex-live-runtime-summary>" in rewritten_args[1]


def test_inject_codex_route_args_lowers_effort_for_safe_cheap_prompt(monkeypatch):
    monkeypatch.delenv("WIZARD_CODEX_SAFE_MODEL", raising=False)
    rewritten, settings = codex_cli_wrapper._inject_codex_route_args(
        ["exec", "commit, push", "--json"],
        "commit, push",
        has_summary_context=True,
    )

    assert settings["route"]["class"] == "safe-cheap"
    assert any('reasoning_effort="low"' in arg for arg in rewritten)
    assert "gpt-5.4-mini" in rewritten


def test_classify_task_route_deep_intent_overrides_safe_cheap_family():
    route = codex_cli_wrapper.classify_task_route(
        "debug the root cause and commit push the fix",
        has_summary_context=True,
    )
    assert route["class"] == "deep"
    assert route["reasons"] == ["deep-intent-guard"]


def test_classify_task_route_deep_intent_overrides_implement_plan_family():
    route = codex_cli_wrapper.classify_task_route(
        "please implement the plan deeply across hooks and wrappers",
        has_summary_context=True,
    )
    assert route["class"] == "deep"
    assert route["reasons"] == ["deep-intent-guard"]


def test_classify_task_route_uses_family_store_for_interrupted_continue():
    route = codex_cli_wrapper.classify_task_route(
        "please continue - conversation was interrupted",
        has_summary_context=False,
    )
    assert route["family_id"] == "continue_general"
    assert route["class"] == "cheap-candidate"


def test_handle_diag_task_families_prints_json():
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_diag(["diag", "task-families"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["families"]


def test_handle_sessions_reads_state_db(monkeypatch, tmp_path):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    conn = codex_cli_wrapper.sqlite3.connect(codex_home / "state_5.sqlite")
    try:
        conn.execute(
            "create table threads (id text, rollout_path text, created_at text, updated_at text, source text, "
            "model_provider text, cwd text, title text, approval_mode text, tokens_used integer, archived integer, "
            "archived_at text, git_sha text, git_branch text, git_origin_url text, cli_version text, "
            "first_user_message text, memory_mode text, model text, reasoning_effort text, created_at_ms integer, updated_at_ms integer)"
        )
        conn.execute(
            "insert into threads values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "thread-a", "", "2026-04-23T00:00:00", "2026-04-23T01:00:00", "local", "openai",
                r"c:\repo", "Repo work", "on-request", 100, 0, "", "", "", "", "", "", "", "gpt-5.2", "high", 0, 0,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_sessions(["sessions"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["sessions"][0]["thread_id"] == "thread-a"


def test_handle_diag_resume_and_compact_print_json(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-resume-diag",
        cwd=r"c:\repo",
        last_user="Please continue.",
        earlier_user="Implement the plan.",
        assistant_text="Completed the audit and the next step is verification.",
    )
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc_resume = codex_cli_wrapper._handle_diag(["diag", "resume", "thread-resume-diag"])
    resume_payload = json.loads(stdout.getvalue())
    assert rc_resume == 0
    assert resume_payload["resume_summary_count"] >= 1
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc_compact = codex_cli_wrapper._handle_diag(["diag", "compact", "thread-resume-diag"])
    compact_payload = json.loads(stdout.getvalue())
    assert rc_compact == 0
    assert compact_payload["latest_resume_summary"]["thread_id"] == "thread-resume-diag"


def test_handle_diag_routing_prints_json():
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_diag(["diag", "routing", "commit, push"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["class"] == "safe-cheap"


def test_handle_server_message_respects_stop_hook_auto_steer_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_CODEX_PERMISSION_MODE", "guarded")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOKS", "caveat_hedge")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOK_MAX_AUTO_STEERS", "0")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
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
    monkeypatch.setenv("WIZARD_CODEX_PERMISSION_MODE", "guarded")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOKS", "premature_stop")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOK_MAX_AUTO_STEERS", "1")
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


def test_run_exec_with_stop_hooks_resumes_once(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_CODEX_PERMISSION_MODE", "guarded")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOKS", "caveat_hedge")
    monkeypatch.setenv("WIZARD_CODEX_STOP_HOOK_MAX_AUTO_STEERS", "1")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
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


def test_handle_diag_continuation_prints_json(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-diag",
        cwd=r"c:\repo",
        last_user="Please continue.",
        earlier_user="Implement the plan.",
        assistant_text="Completed the repo audit and saved the summary.",
    )
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_diag(["diag", "continuation"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["summaries"][0]["thread_id"] == "thread-diag"


def test_handle_diag_runtime_prints_json(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-runtime-diag",
        cwd=r"c:\repo",
        last_user="inspect the live runtime session",
        earlier_user="Please continue.",
        assistant_text="The runtime stayed stuck on the reconnect spinner.",
    )
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_diag(["diag", "runtime"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["summaries"][0]["thread_id"] == "thread-runtime-diag"


def test_handle_diag_chains_prints_json(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-chain-diag",
        cwd=r"c:\repo",
        last_user="Review the diff, run tests, then commit and push.",
        earlier_user="Please continue.",
        assistant_text="git diff --stat shows src/parser.py changed.\nTest #2 failed: parser regression\nerror: token mismatch in src/parser.py",
    )
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_diag(["diag", "chains"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["summaries"][0]["thread_id"] == "thread-chain-diag"


def test_handle_diag_tokens_includes_not_green(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    codex_cli_wrapper._persist_turn_sidecars(
        thread_id="thread-not-green-diag",
        cwd=r"c:\repo",
        last_user="Run tests and keep fixing until green.",
        earlier_user="Implement the plan.",
        assistant_text="ctest failed: 2 failed, 20 passed.",
    )
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_diag(["diag", "tokens"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["not_green"][0]["thread_id"] == "thread-not-green-diag"


def test_handle_diag_skills_prints_json(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_diag(["diag", "skills", "inspect", "cache", "misses"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["hint"]["skill_candidate"] == "cache-telemetry-audit"
    assert payload["used_generated_hint"] is True
    assert payload["generated_for_prompt"]["skill_candidate"] == "cache-telemetry-audit"


def test_handle_diag_skills_replaces_stale_hint_with_generated(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    import skill_route_hints

    skill_route_hints.save_skill_hint(
        "codex",
        {
            "source": "test",
            "skill_candidate": "repo-triage",
            "suggested_class": "standard",
            "confidence": 0.9,
            "prompt_hash": "not-current",
        },
        cwd=os.getcwd(),
    )

    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = codex_cli_wrapper._handle_diag(["diag", "skills", "inspect", "cache", "misses"])
    payload = json.loads(stdout.getvalue())

    assert rc == 0
    assert payload["reason"] == "generated"
    assert payload["used_generated_hint"] is True
    assert payload["hint"]["skill_candidate"] == "cache-telemetry-audit"


def test_write_json_uses_unique_temp_file_names(monkeypatch, tmp_path):
    target = tmp_path / "sidecar" / "exec.json"
    opened = []
    real_open = Path.open

    def tracked_open(self, *args, **kwargs):
        opened.append(self.name)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracked_open)

    codex_cli_wrapper._write_json(target, {"ok": True})
    codex_cli_wrapper._write_json(target, {"ok": False})

    tmp_names = [name for name in opened if name.endswith(".tmp")]
    assert len(tmp_names) == 2
    assert tmp_names[0] != tmp_names[1]


def test_save_summary_tolerates_sidecar_write_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    warnings = []

    def fake_write_json(path, payload):
        raise PermissionError(f"blocked: {path}")

    monkeypatch.setattr(codex_cli_wrapper, "_write_json", fake_write_json)
    monkeypatch.setattr(codex_cli_wrapper, "_log", warnings.append)

    written = codex_cli_wrapper._save_summary(
        "routing_decision",
        {"route": "safe-cheap"},
        thread_id="exec",
        cwd=r"c:\repo",
    )

    assert written == {}
    assert warnings
    assert "failed to persist routing_decision sidecar" in warnings[0]


# ── loop modifier dispatch ─────────────────────────────────────────────

def test_loop_subcommand_dispatches_to_idle_watch_loop(monkeypatch):
    """`codex loop ...` routes to the wrapper-level loop runner and does
    NOT fall through to Codex resolution or forward_cli."""
    # Ensure the repo root is on sys.path so the lazy import inside main()
    # resolves the same ai_wrappers package the test can monkey-patch.
    import os
    import sys
    repo_root = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    )
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    import ai_wrappers.idle_watch_loop as iwl

    captured = {}

    def fake_run_loop(loop_args, *, child_args, env=None, **_kwargs):
        captured["loop_args"] = list(loop_args)
        captured["child_args"] = list(child_args)
        captured["env"] = dict(env or {})
        return 42

    monkeypatch.setattr(iwl, "run_wrapper_loop", fake_run_loop)

    def poison_resolve(*a, **kw):  # must not be called for loop argv
        raise AssertionError("resolve_real_codex_executable should not run for loop")

    monkeypatch.setattr(
        codex_cli_wrapper, "resolve_real_codex_executable", poison_resolve
    )

    rc = codex_cli_wrapper.main(["loop", "--mode", "dummy", "--max-ticks", "1"])
    assert rc == 42
    assert captured["loop_args"] == ["--mode", "dummy", "--max-ticks", "1"]
    assert captured["child_args"] == []
    assert isinstance(captured["env"], dict)


def test_resume_loop_normalizes_to_same_wrapper_runner(monkeypatch):
    import os
    import sys
    repo_root = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    )
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    import ai_wrappers.idle_watch_loop as iwl

    captured = {}

    def fake_run_loop(loop_args, *, child_args, env=None, **_kwargs):
        captured["loop_args"] = list(loop_args)
        captured["child_args"] = list(child_args)
        return 17

    monkeypatch.setattr(iwl, "run_wrapper_loop", fake_run_loop)

    def poison_resolve(*a, **kw):
        raise AssertionError("resolve_real_codex_executable should not run for loop")

    monkeypatch.setattr(
        codex_cli_wrapper, "resolve_real_codex_executable", poison_resolve
    )

    rc = codex_cli_wrapper.main(["resume", "loop", "--period", "60"])
    assert rc == 17
    assert captured["loop_args"] == ["--period", "60"]
    assert captured["child_args"] == ["resume"]


def test_loop_resume_with_explicit_id_preserves_child_args(monkeypatch):
    import os
    import sys
    repo_root = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    )
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    import ai_wrappers.idle_watch_loop as iwl

    captured = {}

    def fake_run_loop(loop_args, *, child_args, env=None, **_kwargs):
        captured["loop_args"] = list(loop_args)
        captured["child_args"] = list(child_args)
        return 23

    monkeypatch.setattr(iwl, "run_wrapper_loop", fake_run_loop)
    monkeypatch.setattr(
        codex_cli_wrapper, "resolve_real_codex_executable", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not resolve real codex"))
    )

    rc = codex_cli_wrapper.main(["loop", "resume", "sess-123", "--period", "60"])
    assert rc == 23
    assert captured["loop_args"] == ["--period", "60"]
    assert captured["child_args"] == ["resume", "sess-123"]


def test_non_loop_argv_still_resolves_codex(monkeypatch):
    """Sanity: adding the loop branch does not divert unrelated argv."""
    called = {}

    def fake_resolve():
        called["resolved"] = True
        return "codex"

    def fake_forward(real, forwarded, env_updates=None):
        called["forwarded"] = list(forwarded)
        return 0

    monkeypatch.setattr(codex_cli_wrapper, "resolve_real_codex_executable", fake_resolve)
    monkeypatch.setattr(codex_cli_wrapper, "forward_cli", fake_forward)

    rc = codex_cli_wrapper.main(["--help"])
    assert rc == 0
    assert called.get("resolved") is True
    assert called.get("forwarded") == ["--help"]


def test_forward_cli_sets_system_wrapper_bypass(monkeypatch):
    captured = {}

    def fake_run(command, check, env):
        captured["command"] = command
        captured["env"] = env
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(codex_cli_wrapper.subprocess, "run", fake_run)
    monkeypatch.setattr(codex_cli_wrapper.os, "name", "posix")

    rc = codex_cli_wrapper.forward_cli(Path("/tmp/codex"), ["--version"])

    assert rc == 0
    assert captured["command"] == ["/tmp/codex", "--version"]
    assert captured["env"]["WIZARD_CODEX_SYSTEM_WRAPPER_BYPASS"] == "1"
