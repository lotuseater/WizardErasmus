from __future__ import annotations

import os
from pathlib import Path

import claude_cli_wrapper as wrapper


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
    import json
    from unittest.mock import patch

    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        rc = wrapper._handle_diag(["diag", "task-families"])
    payload = json.loads(stdout.getvalue())
    assert rc == 0
    assert payload["families"]
