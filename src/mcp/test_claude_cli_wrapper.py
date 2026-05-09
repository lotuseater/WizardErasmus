from __future__ import annotations

import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest

import claude_cli_wrapper as wrapper
import claude_route_hints as route_hints


@pytest.fixture(autouse=True)
def isolated_self_loop_markers(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_LOOP_SELF_HOSTED_HOME", str(tmp_path / "loop-markers"))


def test_apply_profile_compact_adds_prompt_cache_flag():
    args, env_updates = wrapper.apply_profile("compact", ["--print", "hello"])
    assert "--exclude-dynamic-system-prompt-sections" in args
    assert env_updates["WIZARD_CLAUDE_PROFILE"] == "compact"


def test_apply_profile_minimal_adds_bare_and_prompt_cache_flag():
    args, _ = wrapper.apply_profile("minimal", ["--print", "hello"])
    assert "--exclude-dynamic-system-prompt-sections" in args
    assert "--bare" in args


def test_parse_args_strips_wrapper_profile_flag():
    profile, forwarded = wrapper._parse_args(["--profile", "long-session", "--print", "hello"])
    assert profile == "long-session"
    assert forwarded == ["--print", "hello"]


def test_handle_diag_unknown_shape_returns_negative():
    assert wrapper._handle_diag(["--print", "hello"]) == -1


def test_latest_sidecar_finds_most_recent(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    old = tmp_path / "wizard_sidecars" / "projects" / "a" / "latest.json"
    new = tmp_path / "wizard_sidecars" / "projects" / "b" / "latest.json"
    old.parent.mkdir(parents=True, exist_ok=True)
    new.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("{}", encoding="utf-8")
    new.write_text("{}", encoding="utf-8")
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (1_000_100, 1_000_100))
    assert wrapper._latest_sidecar() == new


def test_resolve_real_claude_executable_uses_override(monkeypatch, tmp_path):
    real = tmp_path / "claude-real.exe"
    real.write_text("", encoding="utf-8")
    monkeypatch.setenv("WIZARD_CLAUDE_REAL_EXE", str(real))
    assert wrapper.resolve_real_claude_executable() == real


def test_classify_route_marks_commit_summary_as_safe_cheap():
    payload = wrapper.classify_route("draft a commit message from this diff summary")
    assert payload["class"] == "safe-cheap"


def test_apply_routing_adds_haiku_and_low_effort_for_safe_cheap(monkeypatch):
    monkeypatch.delenv("WIZARD_CLAUDE_SAFE_MODEL", raising=False)
    args, payload = wrapper.apply_routing(["--print", "summarize this test output"])
    assert payload is not None
    assert payload["class"] == "safe-cheap"
    assert "--model" in args
    assert "haiku" in args
    assert "--effort" in args
    assert "low" in args


def test_apply_routing_leaves_deep_prompt_on_default_model():
    args, payload = wrapper.apply_routing(["--print", "debug the architecture-level root cause across modules"])
    assert payload is not None
    assert payload["class"] == "deep"
    assert "--model" not in args


def test_handle_diag_routing_prints_json():
    import io
    import json
    from unittest.mock import patch

    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = wrapper._handle_diag(["diag", "routing", "draft", "a", "commit", "message"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["class"] == "safe-cheap"


def test_classify_route_uses_family_store_for_tools_inventory():
    payload = wrapper.classify_route("What MCP tools do you have with memory in the name?")
    assert payload["family_id"] == "tools_inventory"
    assert payload["class"] == "safe-cheap"


def test_handle_diag_task_families_prints_json():
    import io
    from unittest.mock import patch

    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = wrapper._handle_diag(["diag", "task-families"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["families"]


def test_apply_routing_uses_valid_hook_hint(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    route_hints.save_route_hint(
        {
            "suggested_class": "safe-cheap",
            "suggested_family": "commit_push",
            "confidence": 0.95,
            "reason_codes": ["exact"],
            "match_kind": "exact",
            "promotion_source": "codex-proxy-validated",
            "prompt_hash": route_hints.prompt_hash("please commit and push"),
        }
    )
    args, payload = wrapper.apply_routing(["--print", "please commit and push"])
    assert payload is not None
    assert payload["decision_source"] == "hook-hint"
    assert payload["hint_used"] is True
    assert "haiku" in args


def test_apply_routing_ignores_expired_hook_hint(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    route_hints.save_route_hint(
        {
            "suggested_class": "safe-cheap",
            "suggested_family": "commit_push",
            "confidence": 0.95,
            "expires_at": time.time() - 5,
            "prompt_hash": route_hints.prompt_hash("please commit and push"),
        }
    )
    _, payload = wrapper.apply_routing(["--print", "please commit and push"])
    assert payload is not None
    assert payload["decision_source"] != "hook-hint"
    assert payload["hint_status"] == "expired"


def test_apply_routing_respects_explicit_model_over_hint(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    route_hints.save_route_hint(
        {
            "suggested_class": "safe-cheap",
            "suggested_family": "commit_push",
            "confidence": 0.95,
            "prompt_hash": route_hints.prompt_hash("please commit and push"),
        }
    )
    args, payload = wrapper.apply_routing(["--model", "opus", "--print", "please commit and push"])
    assert payload is not None
    assert payload["decision_source"] == "explicit-cli"
    assert args.count("--model") == 1
    assert "haiku" not in args


def test_classify_route_deep_intent_overrides_safe_cheap_family():
    payload = wrapper.classify_route("debug the root cause and commit push the fix")
    assert payload["class"] == "deep"
    assert payload["reasons"] == ["deep-intent-guard"]


def test_handle_diag_hints_prints_json(monkeypatch, tmp_path):
    import io
    from unittest.mock import patch

    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    route_hints.save_route_hint(
        {
            "suggested_class": "safe-cheap",
            "suggested_family": "commit_push",
            "confidence": 0.95,
        }
    )
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = wrapper._handle_diag(["diag", "hints"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["valid"] is True


def test_handle_diag_skills_prints_json(monkeypatch, tmp_path):
    import io
    from unittest.mock import patch

    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = wrapper._handle_diag(["diag", "skills", "inspect", "cache", "misses"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["hint"]["skill_candidate"] == "cache-telemetry-audit"
    assert payload["valid"] is True
    assert payload["reason"] == "generated"
    assert payload["used_generated_hint"] is True
    assert payload["generated_for_prompt"]["skill_candidate"] == "cache-telemetry-audit"


def test_handle_diag_skills_replaces_stale_hint_with_generated(monkeypatch, tmp_path):
    import io
    from unittest.mock import patch
    import skill_route_hints

    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    skill_route_hints.save_skill_hint(
        "claude",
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
        rc = wrapper._handle_diag(["diag", "skills", "inspect", "cache", "misses"])
    payload = json.loads(stdout.getvalue())

    assert rc == 0
    assert payload["reason"] == "generated"
    assert payload["used_generated_hint"] is True
    assert payload["hint"]["skill_candidate"] == "cache-telemetry-audit"


def test_handle_diag_chains_prints_json(monkeypatch, tmp_path):
    import io
    from unittest.mock import patch
    from claude_chain_packets import save_chain_packet

    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    save_chain_packet({"kind": "diff_summary_packet", "summary": "git diff --stat"}, cwd=os.getcwd())
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = wrapper._handle_diag(["diag", "chains"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["latest"]["kind"] == "diff_summary_packet"


def test_main_registers_managed_terminal_session(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    real = tmp_path / "claude-real.exe"
    real.write_text("", encoding="utf-8")
    monkeypatch.setattr(wrapper, "resolve_real_claude_executable", lambda: real)
    calls: list[tuple[str, dict]] = []

    class FakeCompleted:
        returncode = 0

    def fake_run(cmd, env=None):
        calls.append(("run", {"cmd": list(cmd), "env": dict(env or {})}))
        return FakeCompleted()

    with patch.object(wrapper.subprocess, "run", fake_run):
        rc = wrapper.main(["--print", "hello"])

    assert rc == 0
    managed = wrapper.managed_terminal.list_sessions("claude")
    assert managed
    latest = managed[0]
    assert latest["state"] == "exited"
    assert latest["command_name"] == str(real)
    assert calls[0][1]["env"]["WIZARD_MANAGED_TERMINAL_SESSION_ID"] == latest["session_id"]
    assert calls[0][1]["env"]["WIZARD_MANAGED_TERMINAL_PROVIDER"] == "claude"


def test_diagnose_sessions_includes_managed_terminals(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / "claude"))
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    wrapper.managed_terminal.create_session(
        provider="claude",
        command_name="claude",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Claude Terminal",
        transport="cli-wrapper",
        capabilities=["read_text"],
        semantic_adapter="claude",
    )

    payload = wrapper.diagnose_sessions()

    assert "managed_terminals" in payload
    assert payload["managed_terminals"]


def test_loop_modifier_dispatches_to_idle_watch_loop(monkeypatch):
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, command_name=None, **_kwargs):
        captured["loop_args"] = list(loop_args)
        captured["child_args"] = list(child_args)
        captured["command_name"] = command_name
        return 0

    monkeypatch.setattr(wrapper, "_run_wrapper_loop", fake_run_loop)
    monkeypatch.setattr(wrapper, "resolve_real_claude_executable", lambda: pytest.fail("loop must not resolve real Claude"))

    rc = wrapper.main(["resume", "loop", "--period", "60"])

    assert rc == 0
    assert "--period" in captured["loop_args"] and "60" in captured["loop_args"]
    assert "--provider" in captured["loop_args"]
    assert captured["loop_args"][captured["loop_args"].index("--provider") + 1] == "claude"
    assert "--no-bootstrap" in captured["loop_args"]
    assert captured["child_args"] == ["resume"]
    assert captured["command_name"] == "claude"


def test_loop_modifier_refuses_self_hosted_env(monkeypatch, capsys):
    monkeypatch.setenv("WIZARD_LOOP_SELF_HOSTED", "1")

    def fake_run_loop(*_args, **_kwargs):
        raise AssertionError("run loop must not be called when self-hosted")

    monkeypatch.setattr(wrapper, "_run_wrapper_loop", fake_run_loop)

    rc = wrapper.main(["loop", "--mode", "dummy"])

    assert rc == 2
    assert "infinite relaunch" in capsys.readouterr().err


def test_loop_modifier_ignores_unrelated_self_hosted_marker(monkeypatch):
    from ai_wrappers import self_loop_attach

    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, command_name=None, **_kwargs):
        captured["loop_args"] = list(loop_args)
        return 0

    self_loop_attach.write_marker("other-live-session", target_hwnd=1)
    monkeypatch.setattr(wrapper, "_run_wrapper_loop", fake_run_loop)

    rc = wrapper.main(["loop", "--mode", "dummy"])

    assert rc == 0
    assert "--provider" in captured["loop_args"]


# --- V2 routing behavior (WIZARD_CLAUDE_ROUTE_V2=1) -------------------------
# Added 2026-04-24. Fast-Lane families: orchestration-cheap (Sonnet),
# cheap-candidate also gets --model haiku (production only sets effort).

def test_v2_off_orchestration_prompt_stays_standard(monkeypatch):
    monkeypatch.delenv("WIZARD_CLAUDE_ROUTE_V2", raising=False)
    prompt = "You are Wizard Erasmus. Provide a plan."
    assert wrapper.classify_route(prompt)["class"] != "orchestration-cheap"


def test_v2_on_orchestration_prompt_routes_to_sonnet(monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_ROUTE_V2", "1")
    monkeypatch.delenv("WIZARD_CLAUDE_ORCH_MODEL", raising=False)
    prompt = "You are Wizard Erasmus, leading the team. Provide a concrete plan."
    settings = wrapper.choose_route_settings(prompt)
    assert settings["route"]["class"] == "orchestration-cheap"
    assert settings["model"] == "sonnet"
    assert settings["effort"] == ""


def test_v2_on_orchestration_model_env_override(monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_ROUTE_V2", "1")
    monkeypatch.setenv("WIZARD_CLAUDE_ORCH_MODEL", "haiku")
    settings = wrapper.choose_route_settings("You are Wizard Erasmus.")
    assert settings["model"] == "haiku"


def test_v2_on_continuation_also_sets_haiku(monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_ROUTE_V2", "1")
    monkeypatch.delenv("WIZARD_CLAUDE_CHEAP_CANDIDATE_MODEL", raising=False)
    settings = wrapper.choose_route_settings("please continue")
    assert settings["route"]["class"] == "cheap-candidate"
    assert settings["model"] == "haiku"
    assert settings["effort"] == "low"


def test_v2_off_continuation_keeps_effort_only(monkeypatch):
    monkeypatch.delenv("WIZARD_CLAUDE_ROUTE_V2", raising=False)
    settings = wrapper.choose_route_settings("please continue")
    assert settings["route"]["class"] == "cheap-candidate"
    assert settings["model"] == ""
    assert settings["effort"] == "low"


def test_v2_on_continuation_model_env_override(monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_ROUTE_V2", "1")
    monkeypatch.setenv("WIZARD_CLAUDE_CHEAP_CANDIDATE_MODEL", "sonnet")
    settings = wrapper.choose_route_settings("please continue")
    assert settings["model"] == "sonnet"


def test_v2_on_deep_still_wins_over_orchestration(monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_ROUTE_V2", "1")
    # Deep keywords (debug) must win even when the prompt has an
    # orchestrator opening.
    prompt = "You are Wizard Erasmus. Please debug the scheduler race."
    assert wrapper.classify_route(prompt)["class"] == "deep"


# ---------------------------------------------------------------------------
# _maybe_inject_preflight — added 2026-05-09 with the structural smart-tool
# campaign. Verifies that --print prompts get an <orchestrator-preflight>
# block prepended, that the env kill-switches work, and that idempotency
# (re-injection skip) holds.
# ---------------------------------------------------------------------------


def _patch_build_preflight(monkeypatch, return_value="<orchestrator-preflight>\nTEST BLOCK\n</orchestrator-preflight>"):
    """Replace the lazy-imported build_preflight with a deterministic stub."""
    import sys as _sys

    class _Stub:
        @staticmethod
        def build_preflight(cwd, prompt, deadline):
            return return_value

    _sys.modules["claude_print_with_preflight"] = _Stub
    monkeypatch.setattr(_sys, "modules", _sys.modules)


def test_inject_preflight_prepends_block_for_print(monkeypatch):
    _patch_build_preflight(monkeypatch)
    args = ["--print", "Survey the team_app/ directory for cohesion clusters"]
    out = wrapper._maybe_inject_preflight(args)
    assert out[0] == "--print"
    assert "<orchestrator-preflight>" in out[1]
    assert "TEST BLOCK" in out[1]
    assert "Survey the team_app" in out[1]


def test_inject_preflight_disable_env(monkeypatch):
    _patch_build_preflight(monkeypatch)
    monkeypatch.setenv("WIZARD_PREFLIGHT_DISABLE", "1")
    args = ["--print", "Survey the team_app/ directory for cohesion clusters"]
    out = wrapper._maybe_inject_preflight(args)
    assert out == args


def test_inject_preflight_route_v2_off_kill_switch(monkeypatch):
    _patch_build_preflight(monkeypatch)
    monkeypatch.setenv("WIZARD_CLAUDE_ROUTE_V2", "0")
    args = ["--print", "Survey the team_app/ directory for cohesion clusters"]
    out = wrapper._maybe_inject_preflight(args)
    assert out == args


def test_inject_preflight_skips_when_no_print_flag(monkeypatch):
    _patch_build_preflight(monkeypatch)
    args = ["--continue", "Some interactive resume — no print here"]
    out = wrapper._maybe_inject_preflight(args)
    assert out == args


def test_inject_preflight_skips_when_print_has_no_positional_prompt(monkeypatch):
    _patch_build_preflight(monkeypatch)
    args = ["--print", "--output-format", "stream-json"]
    out = wrapper._maybe_inject_preflight(args)
    assert out == args


def test_inject_preflight_idempotent_when_block_already_present(monkeypatch):
    _patch_build_preflight(monkeypatch, return_value="<orchestrator-preflight>\nFRESH\n</orchestrator-preflight>")
    pre_existing = "<orchestrator-preflight>\nALREADY HERE\n</orchestrator-preflight>\nUser task"
    args = ["--print", pre_existing]
    out = wrapper._maybe_inject_preflight(args)
    # The "ALREADY HERE" block must remain (no double-injection).
    assert out == args
    assert "ALREADY HERE" in out[1]
    assert "FRESH" not in out[1]


def test_inject_preflight_skips_when_prompt_starts_with_dash(monkeypatch):
    _patch_build_preflight(monkeypatch)
    # Looks like a flag positionally; treat as no-prompt.
    args = ["--print", "-x"]
    out = wrapper._maybe_inject_preflight(args)
    assert out == args


def test_inject_preflight_returns_unchanged_when_block_empty(monkeypatch):
    _patch_build_preflight(monkeypatch, return_value="")  # build returns no block
    args = ["--print", "Trivial prompt that the build helper opted out of"]
    out = wrapper._maybe_inject_preflight(args)
    assert out == args


def test_inject_preflight_prefers_first_print_when_p_short_form(monkeypatch):
    _patch_build_preflight(monkeypatch)
    args = ["-p", "Short-form -p flag still gets preflight"]
    out = wrapper._maybe_inject_preflight(args)
    assert out[0] == "-p"
    assert "TEST BLOCK" in out[1]
    assert "Short-form -p flag still gets preflight" in out[1]
