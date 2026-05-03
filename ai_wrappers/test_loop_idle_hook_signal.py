"""Tests for the hook-driven idle/busy signal path in IdleWatchLoop.

The loop driver no longer needs to regex-match the rendered TUI to know
whether Claude is idle. A ``Stop`` hook script (``wizard_loop_idle_hook.py
idle``) writes ``idle.json`` whenever the agent finishes a response, and a
``UserPromptSubmit`` hook (``wizard_loop_idle_hook.py busy``) writes
``busy.json`` whenever a new prompt arrives. The IdleWatchLoop's tick now
consults the most recent file's mtime; the regex layer is a fallback.

These tests exercise the signal path with manually-managed mtimes — no real
Claude process required.
"""
from __future__ import annotations

import json
import os
import time

import pytest

from ai_wrappers import idle_watch_loop as iwl
from ai_wrappers.test_idle_watch_loop import FakeClock


def _write_signal(directory: str, name: str, mtime: float) -> str:
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{name}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"timestamp": mtime, "event": name}, fh)
    os.utime(path, (mtime, mtime))
    return path


# ---------------------------------------------------------------------------
# Unit tests for the helper functions.
# ---------------------------------------------------------------------------


def test_read_loop_idle_signal_returns_none_for_unset_dir():
    assert iwl._read_loop_idle_signal("") is None


def test_read_loop_idle_signal_returns_none_when_files_missing(tmp_path):
    assert iwl._read_loop_idle_signal(str(tmp_path)) is None


def test_read_loop_idle_signal_returns_idle_when_only_idle_present(tmp_path):
    mtime = time.time() - 30.0
    _write_signal(str(tmp_path), "idle", mtime)
    state, observed = iwl._read_loop_idle_signal(str(tmp_path))
    assert state == "idle"
    assert abs(observed - mtime) < 1.0


def test_read_loop_idle_signal_returns_busy_when_busy_newer(tmp_path):
    _write_signal(str(tmp_path), "idle", time.time() - 60.0)
    busy_mtime = time.time() - 5.0
    _write_signal(str(tmp_path), "busy", busy_mtime)
    state, observed = iwl._read_loop_idle_signal(str(tmp_path))
    assert state == "busy"
    assert abs(observed - busy_mtime) < 1.0


def test_read_loop_idle_signal_idle_when_idle_newer(tmp_path):
    _write_signal(str(tmp_path), "busy", time.time() - 60.0)
    idle_mtime = time.time() - 5.0
    _write_signal(str(tmp_path), "idle", idle_mtime)
    state, _ = iwl._read_loop_idle_signal(str(tmp_path))
    assert state == "idle"


# ---------------------------------------------------------------------------
# End-to-end loop drive: signal alone (no TUI prompt) must trigger nudge.
# ---------------------------------------------------------------------------


def _make_loop(signal_dir: str, *, snapshot: str = "  random non-prompt text\n", prompt_idle_timeout: float = 10.0):
    fc = FakeClock()
    injections: list[str] = []
    loop = iwl.IdleWatchLoop(
        observer=lambda: snapshot,
        injector=injections.append,
        press_keys=lambda _k: None,
        nudge="go on",
        period=60.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="claude",
        menu_detector=iwl.default_menu_detector,
        prompt_idle_timeout=prompt_idle_timeout,
        idle_signal_dir=signal_dir,
    )
    return loop, injections


def test_hook_signal_overrides_animated_snapshot_change(tmp_path):
    """Regression for the live bug observed 2026-05-03: when Claude's animated
    footer (✱ N% context, elapsed timer) ticks every read, the loop's
    ``_same_effective_snapshot`` returned False every tick and fired the
    ``changed`` early-return BEFORE the hook signal check, so the hook-driven
    fast path never engaged. The fix moved the signal check above the
    snapshot-changed check; this test pins it.
    """
    # idle.json mtime is now-30s, prompt_idle_timeout=10s → should nudge.
    _write_signal(str(tmp_path), "idle", time.time() - 30.0)
    fc = FakeClock()
    injections: list[str] = []
    snapshots = iter([
        # Each observation returns a different string so _same_effective_snapshot
        # returns False on every tick (mimicking Claude's animated footer).
        f"line {i}\n  ❯ \n  ✱ {i}% context ({i*7}s)\n"
        for i in range(50)
    ])
    loop = iwl.IdleWatchLoop(
        observer=lambda: next(snapshots),
        injector=injections.append,
        press_keys=lambda _k: None,
        nudge="go on",
        period=60.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="claude",
        menu_detector=iwl.default_menu_detector,
        prompt_idle_timeout=10.0,
        idle_signal_dir=str(tmp_path),
    )
    loop.run(max_seconds=15.0)
    assert "go on" in injections, (
        "Hook says Claude has been idle 30s and prompt_idle_timeout is 10s, "
        "yet the snapshot keeps animating each tick. The hook signal must "
        "override the snapshot-changed check or the loop will never nudge. "
        f"injections={injections!r} last_event={loop.last_event!r}"
    )
    assert loop.last_event == "hook_idle_injected"


def test_hook_signal_idle_old_enough_fires_nudge_within_first_period(tmp_path):
    # idle.json mtime is now-30s, prompt_idle_timeout=10s → should nudge.
    _write_signal(str(tmp_path), "idle", time.time() - 30.0)
    loop, injections = _make_loop(str(tmp_path))
    loop.run(max_seconds=15.0)
    assert "go on" in injections, (
        "Hook signal said agent is idle for 30s, prompt_idle_timeout=10s — "
        f"expected 'go on' in injections, got {injections!r} "
        f"last_event={loop.last_event!r}"
    )
    assert loop.last_event == "hook_idle_injected"


def test_hook_signal_idle_too_fresh_holds_nudge(tmp_path):
    # idle.json mtime is recent (5s ago), prompt_idle_timeout=10s → wait.
    _write_signal(str(tmp_path), "idle", time.time() - 5.0)
    loop, injections = _make_loop(str(tmp_path))
    loop.run(max_seconds=15.0)
    assert "go on" not in injections, (
        f"Hook says idle only 5s, threshold 10s; should NOT nudge yet. "
        f"injections={injections!r} last_event={loop.last_event!r}"
    )
    assert loop.last_event == "hook_idle_waiting"


def test_hook_signal_busy_overrides_old_idle(tmp_path):
    # idle.json is old, but busy.json is newer → agent processing.
    _write_signal(str(tmp_path), "idle", time.time() - 600.0)
    _write_signal(str(tmp_path), "busy", time.time() - 10.0)
    loop, injections = _make_loop(str(tmp_path))
    loop.run(max_seconds=15.0)
    assert "go on" not in injections, (
        f"Hook says agent currently busy — must not nudge. "
        f"injections={injections!r} last_event={loop.last_event!r}"
    )
    assert loop.last_event == "hook_busy"


def test_no_signal_dir_falls_back_to_tui(tmp_path):
    # idle_signal_dir empty → loop falls back to TUI parsing. Snapshot has no
    # active prompt, so no nudge fires within first period.
    loop, injections = _make_loop("")
    loop.run(max_seconds=15.0)
    # Either silent_wait or some other non-injection event; key is no nudge.
    assert "go on" not in injections


def test_hook_signal_dir_set_but_files_absent_falls_back_to_tui(tmp_path):
    # Directory exists but no hook has fired yet → return None → TUI fallback.
    loop, injections = _make_loop(str(tmp_path))
    loop.run(max_seconds=15.0)
    assert loop.last_event != "hook_idle_injected"


# ---------------------------------------------------------------------------
# Hook script behavior.
# ---------------------------------------------------------------------------


def test_hook_script_no_op_without_session_env(tmp_path, monkeypatch):
    monkeypatch.delenv("WIZARD_LOOP_SESSION_ID", raising=False)
    monkeypatch.setenv("WIZARD_LOOP_SIGNAL_DIR", str(tmp_path))
    import importlib
    hook = importlib.import_module("src.mcp.wizard_loop_idle_hook")
    rc = hook.main(["idle"])
    assert rc == 0
    # No file should have been written.
    assert not (tmp_path / "idle.json").exists()


def test_hook_script_writes_idle_json(tmp_path, monkeypatch):
    monkeypatch.setenv("WIZARD_LOOP_SESSION_ID", "test-session-abc")
    monkeypatch.setenv("WIZARD_LOOP_SIGNAL_DIR", str(tmp_path))
    import importlib
    hook = importlib.import_module("src.mcp.wizard_loop_idle_hook")
    rc = hook.main(["idle"])
    assert rc == 0
    target = tmp_path / "idle.json"
    assert target.exists()
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["session_id"] == "test-session-abc"
    assert payload["event"] == "idle"
    assert isinstance(payload["timestamp"], float)


def test_hook_script_writes_busy_json(tmp_path, monkeypatch):
    monkeypatch.setenv("WIZARD_LOOP_SESSION_ID", "abc")
    monkeypatch.setenv("WIZARD_LOOP_SIGNAL_DIR", str(tmp_path))
    import importlib
    hook = importlib.import_module("src.mcp.wizard_loop_idle_hook")
    rc = hook.main(["busy"])
    assert rc == 0
    assert (tmp_path / "busy.json").exists()
    assert not (tmp_path / "idle.json").exists()
