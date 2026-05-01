"""Unit tests for ai_wrappers.self_loop_attach.

Cover:
- marker file lifecycle (write, detect, remove)
- stale-PID eviction (a marker for a dead PID is treated as absent)
- malformed marker eviction
- active-list filters out stale markers
- attach() writes the marker before invoking the loop CLI and removes it after
- both wrapper copies refuse `loop` when a fresh marker exists
- both wrapper copies allow `loop` after the marker is stale-evicted
"""
from __future__ import annotations

import json
import os

import pytest

from ai_wrappers import self_loop_attach


@pytest.fixture(autouse=True)
def _isolated_marker_dir(tmp_path, monkeypatch):
    """Sandbox marker dir per test so we never touch ~/.wizard."""
    monkeypatch.setenv("WIZARD_LOOP_SELF_HOSTED_HOME", str(tmp_path / "marks"))
    monkeypatch.setattr(self_loop_attach, "_pid_is_alive", lambda pid: int(pid) == os.getpid())
    yield


def test_write_and_detect_marker():
    self_loop_attach.write_marker("sess-1", target_hwnd=4242)
    assert self_loop_attach.is_loop_self_hosted("sess-1") is True
    # different session id is independent
    assert self_loop_attach.is_loop_self_hosted("sess-2") is False


def test_remove_marker_clears_self_hosted_flag():
    self_loop_attach.write_marker("sess-1", target_hwnd=1)
    assert self_loop_attach.is_loop_self_hosted("sess-1") is True
    assert self_loop_attach.remove_marker("sess-1") is True
    assert self_loop_attach.is_loop_self_hosted("sess-1") is False
    # second remove is a no-op (returns False, but does not raise)
    assert self_loop_attach.remove_marker("sess-1") is False


def test_stale_pid_marker_is_treated_as_absent_and_evicted(tmp_path):
    """A marker whose loop_pid is no longer alive must be silently removed
    so an orphaned crashed loop does not block future legitimate dispatch."""
    self_loop_attach.write_marker("sess-stale", target_hwnd=10, loop_pid=999_999_999)
    marker_path = self_loop_attach._marker_path("sess-stale")
    assert marker_path.is_file()
    assert self_loop_attach.is_loop_self_hosted("sess-stale") is False
    assert not marker_path.is_file(), "stale marker must be auto-evicted"


def test_malformed_marker_is_evicted(tmp_path):
    marker_path = self_loop_attach._marker_path("sess-junk")
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_path.write_text("not json", encoding="utf-8")
    assert self_loop_attach.is_loop_self_hosted("sess-junk") is False
    assert not marker_path.is_file()


def test_list_active_filters_stale_and_keeps_alive():
    self_loop_attach.write_marker("sess-alive", target_hwnd=1, loop_pid=os.getpid())
    self_loop_attach.write_marker("sess-dead", target_hwnd=2, loop_pid=999_999_999)
    active = self_loop_attach.list_active_self_hosted_sessions()
    ids = {entry["session_id"] for entry in active}
    assert "sess-alive" in ids
    assert "sess-dead" not in ids


def test_attach_writes_marker_invokes_loop_and_cleans_up(monkeypatch):
    invoked: dict = {}

    def fake_run_loop(argv):
        invoked["argv"] = list(argv)
        # During the loop, the marker should exist
        assert self_loop_attach.is_loop_self_hosted("sess-attach") is True
        return 0

    monkeypatch.setattr(self_loop_attach, "_run_loop_cli", fake_run_loop)

    rc = self_loop_attach.attach(
        session_id="sess-attach",
        target_hwnd=1234,
        extra_loop_args=["--period", "60"],
    )
    assert rc == 0
    assert "--hwnd" in invoked["argv"] and "1234" in invoked["argv"]
    assert "--session-id" in invoked["argv"] and "sess-attach" in invoked["argv"]
    assert "--period" in invoked["argv"] and "60" in invoked["argv"]
    # After the loop returns, the marker must be cleaned up
    assert self_loop_attach.is_loop_self_hosted("sess-attach") is False


def test_attach_with_target_pid_creates_managed_terminal(monkeypatch):
    created: list[dict] = []
    updated: list[tuple[str, dict]] = []
    invoked: dict = {}

    def fake_create_session(**kwargs):
        created.append(kwargs)
        return {"session_id": "managed-123"}

    def fake_update_session(session_id, **kwargs):
        updated.append((session_id, kwargs))
        return {"session_id": session_id, **kwargs}

    def fake_run_loop(argv):
        invoked["argv"] = list(argv)
        assert self_loop_attach.is_loop_self_hosted("sess-pid") is True
        return 0

    monkeypatch.setattr(self_loop_attach._managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(self_loop_attach._managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr(self_loop_attach, "_run_loop_cli", fake_run_loop)

    rc = self_loop_attach.attach(
        session_id="sess-pid",
        target_hwnd=555,
        target_pid=777,
        target_provider="codex",
    )

    assert rc == 0
    assert created[0]["provider"] == "codex"
    assert updated == [
        ("managed-123", {"hwnd": 555, "process_pid": 777, "state": "self_loop_attached"}),
        ("managed-123", {"state": "self_loop_detached"}),
    ]
    assert "--session-id" in invoked["argv"] and "managed-123" in invoked["argv"]
    assert self_loop_attach.is_loop_self_hosted("sess-pid") is False


def test_blind_console_attach_uses_console_injector_without_window_observer(monkeypatch):
    created: list[dict] = []
    updated: list[tuple[str, dict]] = []
    injected: list[str] = []

    def fake_create_session(**kwargs):
        created.append(kwargs)
        return {"session_id": "managed-blind"}

    def fake_update_session(session_id, **kwargs):
        updated.append((session_id, kwargs))
        return {"session_id": session_id, **kwargs}

    def fake_injector(*_args, **_kwargs):
        return lambda text: injected.append(text)

    def fake_press(*_args, **_kwargs):
        return lambda keys: injected.append(keys)

    monkeypatch.setattr(self_loop_attach._managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(self_loop_attach._managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr("ai_wrappers._dab_bridge.build_dab_injector", fake_injector)
    monkeypatch.setattr("ai_wrappers._dab_bridge.build_dab_press_keys", fake_press)
    monkeypatch.setattr(
        "ai_wrappers._dab_bridge.terminal_read_text",
        lambda session_id: {"status": "ok", "text": "Claude ready\nType your message"},
    )

    rc = self_loop_attach.attach(
        session_id="sess-blind",
        target_hwnd=555,
        target_pid=777,
        target_provider="claude",
        extra_loop_args=["--period", "1", "--max-ticks", "1"],
        blind_console=True,
    )

    assert rc == 0
    assert created[0]["provider"] == "claude"
    assert injected == ["go on", "go on"]
    assert updated[-1] == ("managed-blind", {"state": "self_loop_detached"})


def test_blind_console_attach_reads_real_console_text_and_waits_on_claude_limit(monkeypatch):
    created: list[dict] = []
    updated: list[tuple[str, dict]] = []
    injected: list[str] = []
    sleeps: list[float] = []

    def fake_create_session(**kwargs):
        created.append(kwargs)
        return {"session_id": "managed-blind-limit"}

    def fake_update_session(session_id, **kwargs):
        updated.append((session_id, kwargs))
        return {"session_id": session_id, **kwargs}

    def fake_injector(*_args, **_kwargs):
        return lambda text: injected.append(text)

    def fake_press(*_args, **_kwargs):
        return lambda keys: injected.append(keys)

    monkeypatch.setattr(self_loop_attach._managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(self_loop_attach._managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr("ai_wrappers._dab_bridge.build_dab_injector", fake_injector)
    monkeypatch.setattr("ai_wrappers._dab_bridge.build_dab_press_keys", fake_press)
    monkeypatch.setattr(
        "ai_wrappers._dab_bridge.terminal_read_text",
        lambda session_id: {"status": "ok", "text": "You've hit your limit · resets 3:50am (Europe/Kiev)"},
    )
    monkeypatch.setattr(self_loop_attach.time, "sleep", lambda seconds: sleeps.append(seconds))

    rc = self_loop_attach.attach(
        session_id="sess-blind-limit",
        target_hwnd=555,
        target_pid=777,
        target_provider="claude",
        extra_loop_args=["--period", "1", "--max-ticks", "1", "--rate-limit-retry-margin", "0"],
        blind_console=True,
    )

    assert rc == 0
    assert created[0]["provider"] == "claude"
    # 2026-04-28 (Fix 3 + Fix 2): on the very first rate_limited tick the
    # loop now PROBES with one nudge before believing the limit text;
    # then the post-sleep recovery types nudge again. With the snapshot
    # showing a past-today reset (3:50am vs current ~14:00), the parser
    # also returns 0 (Fix 2) so no real wait — but both nudges must fire.
    assert injected == ["go on", "go on"]
    assert updated[-1] == ("managed-blind-limit", {"state": "self_loop_detached"})


def test_attach_cleans_up_marker_when_loop_raises(monkeypatch):
    def fake_run_loop(argv):
        raise RuntimeError("simulated loop failure")

    monkeypatch.setattr(self_loop_attach, "_run_loop_cli", fake_run_loop)

    with pytest.raises(RuntimeError):
        self_loop_attach.attach(session_id="sess-fail", target_hwnd=1)

    assert self_loop_attach.is_loop_self_hosted("sess-fail") is False, (
        "marker must be cleaned up even when the loop raises"
    )


def test_attach_requires_either_hwnd_or_window():
    with pytest.raises(ValueError):
        self_loop_attach.attach(session_id="sess-bad")


def test_cli_list_does_not_require_session_id(capsys):
    rc = self_loop_attach.main(["--list"])
    assert rc == 0
    assert "no active self-hosted markers" in capsys.readouterr().out


def test_cli_release_does_not_require_session_id(capsys):
    self_loop_attach.write_marker("sess-release", target_hwnd=1)
    rc = self_loop_attach.main(["--release", "sess-release"])
    assert rc == 0
    assert self_loop_attach.is_loop_self_hosted("sess-release") is False
    assert "removed: sess-release" in capsys.readouterr().out


def test_cli_forwards_target_pid_options(monkeypatch):
    captured: dict = {}

    def fake_attach(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(self_loop_attach, "attach", fake_attach)
    rc = self_loop_attach.main([
        "--session-id", "sess-cli",
        "--hwnd", "42",
        "--target-pid", "123",
        "--target-provider", "codex",
        "--",
        "--period", "60",
    ])

    assert rc == 0
    assert captured["session_id"] == "sess-cli"
    assert captured["target_hwnd"] == 42
    assert captured["target_pid"] == 123
    assert captured["target_provider"] == "codex"
    assert captured["extra_loop_args"] == ["--period", "60"]


def test_codex_wrapper_refuses_loop_when_marker_active(monkeypatch, capsys):
    """Cross-module integration: a fresh marker must block `codex loop`
    from spawning a second loop on top of the self-hosted one."""
    import ai_wrappers.codex_cli_wrapper_copy as wrapper_copy

    self_loop_attach.write_marker("sess-codex", target_hwnd=1)

    def fake_run_loop(*args, **kwargs):
        raise AssertionError("must NOT spawn loop while marker active")

    monkeypatch.setattr(wrapper_copy, "_run_wrapper_loop", fake_run_loop)
    monkeypatch.setenv("CODEX_SESSION_ID", "sess-codex")
    rc = wrapper_copy.main(["loop", "--mode", "dummy"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "infinite relaunch" in err
    assert "marker file" in err.lower() or "self-hosted" in err.lower()


def test_claude_wrapper_refuses_loop_when_marker_active(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]
    src_mcp = repo_root / "src" / "mcp"
    import sys
    if str(src_mcp) not in sys.path:
        sys.path.insert(0, str(src_mcp))
    spec = importlib.util.spec_from_file_location(
        "claude_cli_wrapper_copy_marker_test",
        Path(__file__).with_name("claude_cli_wrapper_copy.py"),
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    self_loop_attach.write_marker("sess-claude", target_hwnd=1)
    monkeypatch.setenv("CLAUDE_SESSION_ID", "sess-claude")

    def fake_run_loop(*args, **kwargs):
        raise AssertionError("must NOT spawn loop while marker active")

    monkeypatch.setattr(mod, "_run_wrapper_loop", fake_run_loop)
    rc = mod.main(["loop", "--mode", "dummy"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "infinite relaunch" in err


def test_wrapper_allows_loop_after_marker_is_stale_evicted(monkeypatch):
    """If a marker's loop_pid is dead, the marker must be evicted on probe
    and the wrapper must proceed to spawn a fresh loop."""
    import ai_wrappers.codex_cli_wrapper_copy as wrapper_copy

    self_loop_attach.write_marker("sess-stale-c", target_hwnd=1, loop_pid=999_999_999)
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, **_kwargs):
        captured["ran"] = True
        return 0

    monkeypatch.setattr(wrapper_copy, "_run_wrapper_loop", fake_run_loop)
    monkeypatch.setenv("CODEX_SESSION_ID", "sess-stale-c")
    rc = wrapper_copy.main(["loop", "--mode", "dummy"])
    assert rc == 0
    assert captured.get("ran") is True
