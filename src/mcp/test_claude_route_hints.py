from __future__ import annotations

import time

import claude_route_hints as hints


def test_save_and_load_route_hint(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    payload = {
        "suggested_class": "safe-cheap",
        "suggested_family": "commit_push",
        "confidence": 0.91,
        "prompt_hash": hints.prompt_hash("commit, push"),
    }
    written = hints.save_route_hint(payload, cwd=r"C:\Repo", session_id="sess-1")
    assert "session" in written
    loaded = hints.load_latest_route_hint(cwd=r"C:\Repo", session_id="sess-1")
    assert loaded is not None
    assert loaded["suggested_family"] == "commit_push"


def test_hint_is_invalid_when_expired(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    payload = {
        "suggested_class": "safe-cheap",
        "suggested_family": "commit_push",
        "confidence": 0.91,
        "expires_at": time.time() - 10,
    }
    hints.save_route_hint(payload, cwd=r"C:\Repo", session_id="sess-1")
    loaded = hints.load_latest_route_hint(cwd=r"C:\Repo", session_id="sess-1")
    valid, reason = hints.hint_is_valid(loaded, cwd=r"C:\Repo", session_id="sess-1")
    assert not valid
    assert reason == "expired"


def test_hint_is_invalid_for_cwd_mismatch(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    payload = {
        "suggested_class": "safe-cheap",
        "suggested_family": "commit_push",
        "confidence": 0.91,
    }
    hints.save_route_hint(payload, cwd=r"C:\RepoA", session_id="sess-1")
    loaded = hints.load_latest_route_hint(cwd=r"C:\RepoA", session_id="sess-1")
    valid, reason = hints.hint_is_valid(loaded, cwd=r"C:\RepoB", session_id="sess-1")
    assert not valid
    assert reason == "cwd-mismatch"
