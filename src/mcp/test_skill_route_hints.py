from __future__ import annotations

import time

import skill_route_hints as hints


def test_classify_skill_prompt_detects_cache_audit():
    payload = hints.classify_skill_prompt("please inspect cache misses and token savings")
    assert payload["skill"] == "cache-telemetry-audit"
    assert payload["confidence"] >= 0.55


def test_classify_skill_prompt_detects_review_findings():
    payload = hints.classify_skill_prompt("review all skills hooks wrappers changes again")
    assert payload["skill"] == "review-to-findings"
    assert payload["confidence"] >= 0.55


def test_classify_skill_prompt_detects_terminal_control_rollout():
    payload = hints.classify_skill_prompt("extend codex and claude wrapper hooks for managed terminal control")
    assert payload["skill"] == "rollout-operator"
    assert payload["confidence"] >= 0.55


def test_classify_skill_prompt_detects_recent_commit_audit():
    payload = hints.classify_skill_prompt("review previous commits on these topics")
    assert payload["skill"] == "recent-commit-audit"
    assert payload["confidence"] >= 0.55


def test_classify_skill_prompt_detects_large_file_slicing():
    payload = hints.classify_skill_prompt("run the slicing planner before this large file refactor")
    assert payload["skill"] == "large-file-slicing"
    assert payload["confidence"] >= 0.55


def test_classify_skill_prompt_does_not_match_commit_inside_commits():
    payload = hints.classify_skill_prompt("summarize previous commits briefly")
    assert payload["skill"] != "verified-delivery"


def test_save_and_load_skill_hint(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    hint = hints.build_skill_hint("claude", "sync the Claude hook pack", cwd=r"C:\Repo", session_id="s1", source="test")
    assert hint is not None
    written = hints.save_skill_hint("claude", hint, cwd=r"C:\Repo", session_id="s1")
    assert "session" in written
    loaded = hints.load_latest_skill_hint("claude", cwd=r"C:\Repo", session_id="s1")
    assert loaded is not None
    assert loaded["skill_candidate"] == "rollout-operator"
    valid, reason = hints.skill_hint_valid(loaded, cwd=r"C:\Repo", prompt="sync the Claude hook pack")
    assert valid
    assert reason == "ok"


def test_expired_skill_hint_is_invalid(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    hints.save_skill_hint(
        "codex",
        {
            "skill_candidate": "repo-triage",
            "confidence": 0.9,
            "expires_at": time.time() - 1,
        },
        cwd=r"C:\Repo",
    )
    loaded = hints.load_latest_skill_hint("codex", cwd=r"C:\Repo")
    valid, reason = hints.skill_hint_valid(loaded, cwd=r"C:\Repo")
    assert not valid
    assert reason == "expired"
