"""Parity smoke test for the staged claude_cli_wrapper copy.

Verifies the narrow-except edits on the staged copy preserve:
- module import + attribute surface
- circuit-breaker fail-open on malformed JSON
- diagnose_sessions fail-open on malformed sidecar JSON
- classify_route / apply_profile parity vs canonical
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
COPY_PATH = Path(__file__).with_name("claude_cli_wrapper_copy.py")
SRC_MCP = REPO_ROOT / "src" / "mcp"


@pytest.fixture(autouse=True)
def isolated_self_loop_markers(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_LOOP_SELF_HOSTED_HOME", str(tmp_path / "loop-markers"))


def _load_copy():
    if str(SRC_MCP) not in sys.path:
        sys.path.insert(0, str(SRC_MCP))
    spec = importlib.util.spec_from_file_location(
        "claude_cli_wrapper_copy_under_test", COPY_PATH
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_copy_imports_with_full_surface():
    mod = _load_copy()
    for name in (
        "apply_profile",
        "apply_routing",
        "classify_route",
        "resolve_real_claude_executable",
        "_gemini_health",
    ):
        assert hasattr(mod, name), f"staged copy is missing {name}"


def test_gemini_health_survives_malformed_circuit(tmp_path, monkeypatch):
    mod = _load_copy()
    home = tmp_path
    monkeypatch.setenv("CLAUDE_HOME", str(home))
    (home).mkdir(parents=True, exist_ok=True)
    (home / "google_accounts.json").write_text("{}", encoding="utf-8")
    circuit_dir = home / "wizard_sidecars"
    circuit_dir.mkdir(parents=True, exist_ok=True)
    circuit_path = circuit_dir / "gemini_circuit.json"
    circuit_path.write_text("{not valid json", encoding="utf-8")

    monkeypatch.setattr(mod, "_gemini_helper_enabled", lambda: True)
    monkeypatch.setattr(mod.shutil, "which", lambda _name: None)
    payload = mod._gemini_health()
    assert payload["circuit_open"] is False
    assert payload["enabled"] is True


def test_diagnose_sessions_skips_malformed_sidecar(tmp_path, monkeypatch):
    mod = _load_copy()
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    projects = tmp_path / "wizard_sidecars" / "projects" / "demo"
    projects.mkdir(parents=True, exist_ok=True)
    good = projects / "latest.json"
    good.write_text(json.dumps({"session_id": "ok"}), encoding="utf-8")
    bad = projects / "broken"
    bad.mkdir()
    (bad / "latest.json").write_text("not{json", encoding="utf-8")

    out = mod.diagnose_sessions()
    ids = [entry.get("session_id") for entry in out["summaries"]]
    assert "ok" in ids
    assert all(entry.get("session_id") != "broken" for entry in out["summaries"])


def test_apply_profile_compact_matches_canonical():
    mod = _load_copy()
    args, env = mod.apply_profile("compact", ["claude"])
    assert "--exclude-dynamic-system-prompt-sections" in args
    assert env == {"WIZARD_CLAUDE_PROFILE": "compact"}


def test_classify_route_commit_message_is_safe_cheap():
    mod = _load_copy()
    route = mod.classify_route("write a commit message for my diff")
    assert route["class"] in {"safe-cheap", "cheap-candidate"}


def test_loop_argv_dispatches_to_wrapper_loop(monkeypatch):
    """Claude wrapper-copy must intercept the 'loop' modifier and dispatch to
    idle_watch_loop with command_name='claude' — symmetric to the Codex copy.

    The Claude wrapper-copy also injects --no-bootstrap by default because
    the Codex-shaped permissions bootstrap (/permissions + 'Full' selection)
    does not match Claude's UX."""
    mod = _load_copy()
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, env=None, command_name=None, **_kw):
        captured["loop_args"] = list(loop_args)
        captured["child_args"] = list(child_args)
        captured["command_name"] = command_name
        return 0

    monkeypatch.setattr(mod, "_run_wrapper_loop", fake_run_loop)
    rc = mod.main(["loop", "--mode", "dummy", "--max-ticks", "1"])
    assert rc == 0
    assert "--no-bootstrap" in captured["loop_args"], (
        "Claude wrapper-copy must inject --no-bootstrap by default to skip "
        "the Codex-shaped permissions bootstrap"
    )
    # User-supplied flags survive alongside the injected default
    assert "--mode" in captured["loop_args"] and "dummy" in captured["loop_args"]
    assert captured["child_args"] == []
    assert captured["command_name"] == "claude"


def test_loop_argv_with_explicit_with_bootstrap_opts_back_in(monkeypatch):
    """User can override the Claude default and request the Codex-shaped
    bootstrap by passing --with-bootstrap. This is for parity testing or
    for users who run Claude without --dangerously-skip-permissions."""
    mod = _load_copy()
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, env=None, command_name=None, **_kw):
        captured["loop_args"] = list(loop_args)
        return 0

    monkeypatch.setattr(mod, "_run_wrapper_loop", fake_run_loop)
    rc = mod.main(["loop", "--with-bootstrap", "--mode", "dummy"])
    assert rc == 0
    assert "--no-bootstrap" not in captured["loop_args"], (
        "--with-bootstrap must opt out of the Claude default --no-bootstrap"
    )
    assert "--with-bootstrap" not in captured["loop_args"], (
        "--with-bootstrap is consumed by the wrapper, must not leak into idle_watch_loop"
    )


def test_resume_loop_normalizes_child_and_loop_args(monkeypatch):
    mod = _load_copy()
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, env=None, command_name=None, **_kw):
        captured["loop_args"] = list(loop_args)
        captured["child_args"] = list(child_args)
        return 0

    monkeypatch.setattr(mod, "_run_wrapper_loop", fake_run_loop)
    rc = mod.main(["resume", "loop", "--period", "60"])
    assert rc == 0
    # Claude wrapper-copy injects --no-bootstrap by default; user-supplied
    # flags survive alongside it
    assert "--period" in captured["loop_args"] and "60" in captured["loop_args"]
    assert "--no-bootstrap" in captured["loop_args"]
    assert "--provider" in captured["loop_args"]
    assert captured["loop_args"][captured["loop_args"].index("--provider") + 1] == "claude"
    assert captured["child_args"] == ["resume"]


def test_loop_preserves_user_provider_override(monkeypatch):
    mod = _load_copy()
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, env=None, command_name=None, **_kw):
        captured["loop_args"] = list(loop_args)
        return 0

    monkeypatch.setattr(mod, "_run_wrapper_loop", fake_run_loop)
    rc = mod.main(["loop", "--provider", "codex", "--mode", "dummy"])
    assert rc == 0
    assert captured["loop_args"].count("--provider") == 1
    assert captured["loop_args"][captured["loop_args"].index("--provider") + 1] == "codex"


def test_loop_ignores_unrelated_self_hosted_markers(monkeypatch):
    mod = _load_copy()
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, env=None, command_name=None, **_kw):
        captured["loop_args"] = list(loop_args)
        return 0

    from ai_wrappers import self_loop_attach

    self_loop_attach.write_marker("other-live-session", target_hwnd=1)
    monkeypatch.setattr(mod, "_run_wrapper_loop", fake_run_loop)
    rc = mod.main(["loop", "--mode", "dummy"])

    assert rc == 0
    assert "--provider" in captured["loop_args"]


def test_loop_modifier_refused_when_self_hosted_env_set(monkeypatch, capsys):
    """Anti-infinite-relaunch guard for Claude side."""
    mod = _load_copy()
    monkeypatch.setenv("WIZARD_LOOP_SELF_HOSTED", "1")

    def fake_run_loop(*args, **kwargs):
        raise AssertionError("run_wrapper_loop must NOT run when self-hosted")

    monkeypatch.setattr(mod, "_run_wrapper_loop", fake_run_loop)
    rc = mod.main(["loop", "--mode", "dummy"])
    assert rc == 2
    assert "infinite relaunch" in capsys.readouterr().err


def test_diagnose_sessions_exposes_managed_terminals(tmp_path, monkeypatch):
    mod = _load_copy()
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / "claude"))
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    mod.managed_terminal.create_session(
        provider="claude",
        command_name="claude",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Claude Terminal",
        transport="cli-wrapper",
        capabilities=["read_text"],
        semantic_adapter="claude",
    )

    out = mod.diagnose_sessions()

    assert out["managed_terminals"]
