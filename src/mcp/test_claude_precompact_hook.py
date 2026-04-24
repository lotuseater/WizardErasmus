"""Tests for claude_precompact_hook — the PreCompact session summary persister."""

from __future__ import annotations

import importlib
import io
import json
import sys
from pathlib import Path

import pytest


@pytest.fixture
def hook_module(tmp_path, monkeypatch):
    """Load claude_precompact_hook with runtime artifact dir pointed at tmp_path."""
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))

    # Ensure a fresh import so our patch on runtime_artifact_path takes effect.
    for mod_name in ("claude_precompact_hook",):
        if mod_name in sys.modules:
            del sys.modules[mod_name]
    module = importlib.import_module("claude_precompact_hook")

    artifact_dir = tmp_path / "runtime"
    artifact_dir.mkdir(parents=True, exist_ok=True)

    def fake_artifact_path(name: str) -> str:
        return str(artifact_dir / name)

    monkeypatch.setattr(module, "runtime_artifact_path", fake_artifact_path)
    module._test_artifact_dir = artifact_dir  # type: ignore[attr-defined]
    return module


def _run_with_stdin(hook, stdin_text, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin_text))
    hook.main()


def test_happy_path_writes_summary_payload(hook_module, monkeypatch):
    captured_args = {}

    def fake_summary(session_id, cwd):
        captured_args["session_id"] = session_id
        captured_args["cwd"] = cwd
        return {
            "session_id": session_id or "fallback-session",
            "updated_at": "2026-04-24T00:00:00Z",
            "cache_read_ratio": 0.97,
            "tool_uses": 42,
            "sidecars": ["latest.json"],
        }

    monkeypatch.setattr(hook_module, "build_and_save_summary", fake_summary)
    event = {"cwd": "/tmp/project", "session_id": "sess-123"}
    _run_with_stdin(hook_module, json.dumps(event), monkeypatch)

    out_path = hook_module._test_artifact_dir / "claude_precompact_last.json"
    assert out_path.is_file()
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["session_id"] == "sess-123"
    assert payload["cwd"] == "/tmp/project"
    assert payload["summary"]["tool_uses"] == 42
    assert payload["sidecars"] == ["latest.json"]
    assert captured_args == {"session_id": "sess-123", "cwd": "/tmp/project"}


def test_summary_returns_none_marks_ok_false(hook_module, monkeypatch):
    monkeypatch.setattr(hook_module, "build_and_save_summary", lambda session_id, cwd: None)
    event = {"cwd": "/tmp/p", "session_id": "s"}
    _run_with_stdin(hook_module, json.dumps(event), monkeypatch)

    payload = json.loads((hook_module._test_artifact_dir / "claude_precompact_last.json").read_text())
    assert payload["ok"] is False
    assert "summary" not in payload
    assert "error" not in payload


def test_malformed_stdin_does_not_raise(hook_module, monkeypatch):
    monkeypatch.setattr(
        hook_module, "build_and_save_summary", lambda session_id, cwd: None
    )
    # non-JSON stdin: hook should fall through with empty cwd/session_id
    _run_with_stdin(hook_module, "not {valid json", monkeypatch)

    payload = json.loads(
        (hook_module._test_artifact_dir / "claude_precompact_last.json").read_text()
    )
    assert payload["ok"] is False
    # cwd / session_id fall back to whatever hook_utils chooses for empty event
    assert "cwd" in payload
    assert "session_id" in payload


def test_build_and_save_summary_exception_captured(hook_module, monkeypatch):
    def boom(session_id, cwd):
        raise RuntimeError("summary builder exploded")

    monkeypatch.setattr(hook_module, "build_and_save_summary", boom)
    event = {"cwd": "/tmp/p", "session_id": "s"}
    _run_with_stdin(hook_module, json.dumps(event), monkeypatch)

    payload = json.loads(
        (hook_module._test_artifact_dir / "claude_precompact_last.json").read_text()
    )
    assert payload["ok"] is False
    assert "summary builder exploded" in payload["error"]
    assert payload["session_id"] == "s"


def test_missing_runtime_dir_fails_open(hook_module, monkeypatch, tmp_path):
    # Point runtime_artifact_path at a non-writable path (parent does not exist
    # and cannot be created, simulated by returning root-protected path).
    def bad_path(name: str) -> str:
        return "/nonexistent/locked/" + name

    monkeypatch.setattr(hook_module, "runtime_artifact_path", bad_path)
    monkeypatch.setattr(hook_module, "build_and_save_summary", lambda session_id, cwd: None)
    event = {"cwd": "/tmp/p", "session_id": "s"}
    # Must not raise — hook is strictly fail-open
    _run_with_stdin(hook_module, json.dumps(event), monkeypatch)
