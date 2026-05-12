"""Tests for commit_guard_hook.py — commit/push blocking without prior review."""

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from commit_guard_hook import (
    _is_commit_command,
    _has_recent_review,
    _command_segments,
    _blocked_runtime_artifact_paths,
)


@pytest.fixture(autouse=True)
def _isolate_live_transcript_fallback(tmp_path, monkeypatch):
    """_has_recent_review falls back to scanning the live Claude JSONL
    transcript at CLAUDE_CODE_CWD or os.getcwd() when no in-state review
    is found. In a test environment that scan can pick up real recent
    `mcp__wizard__analyze_git_diff` tool_uses from the developer's actual
    session, falsely reporting "recent review" when the test wants None.
    Point both at an empty tmp dir so the fallback finds nothing and
    each test exercises only what it sets up."""
    monkeypatch.setenv("CLAUDE_CODE_CWD", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    yield


class TestCommandSegments:
    def test_simple_command(self):
        assert _command_segments("git commit -m 'test'") == ["git commit -m 'test'"]

    def test_piped_commands(self):
        segs = _command_segments("git status | grep modified")
        assert len(segs) == 2

    def test_chained_commands(self):
        segs = _command_segments("git add . && git commit -m 'test'")
        assert len(segs) == 2

    def test_semicolon_separated(self):
        segs = _command_segments("echo hello; git push")
        assert len(segs) == 2


class TestIsCommitCommand:
    def test_git_commit(self):
        assert _is_commit_command("git commit -m 'fix bug'") is True

    def test_git_push(self):
        assert _is_commit_command("git push origin main") is True

    def test_git_commit_chained(self):
        assert _is_commit_command("git add . && git commit -m 'msg'") is True

    def test_git_status_not_commit(self):
        assert _is_commit_command("git status") is False

    def test_git_diff_not_commit(self):
        assert _is_commit_command("git diff --staged") is False

    def test_echo_git_commit_not_detected(self):
        assert _is_commit_command("echo 'git commit -m test'") is False

    def test_python_git_commit_not_detected(self):
        assert _is_commit_command("python -c 'git commit'") is False

    def test_git_log_not_commit(self):
        assert _is_commit_command("git log --oneline") is False

    def test_empty_command(self):
        assert _is_commit_command("") is False

    def test_git_c_commit(self):
        assert _is_commit_command("git -c commit.gpgsign=false commit -m 'test'") is True


class TestHasRecentReview:
    def test_recent_review_passes(self):
        now = time.time()
        state = {"analyze_git_diff": now - 60}
        assert _has_recent_review(state, now) is True

    def test_old_review_fails(self):
        now = time.time()
        state = {"analyze_git_diff": now - 3600}
        assert _has_recent_review(state, now) is False

    def test_no_review(self):
        assert _has_recent_review({}, time.time()) is False

    def test_git_review_alternative(self):
        now = time.time()
        state = {"git_review": now - 100}
        assert _has_recent_review(state, now) is True

    def test_both_reviews_uses_max(self):
        now = time.time()
        state = {"analyze_git_diff": now - 3600, "git_review": now - 30}
        assert _has_recent_review(state, now) is True


class TestBlockedRuntimeArtifactPaths:
    def test_detects_tracked_runtime_state_files(self):
        diff = (
            "diff --git a/data/session_state.json b/data/session_state.json\n"
            "diff --git a/data/cache_stats.json b/data/cache_stats.json\n"
        )
        hits = _blocked_runtime_artifact_paths(diff)
        assert "data/session_state.json" in hits
        assert "data/cache_stats.json" in hits

    def test_detects_runtime_artifact_directory(self):
        diff = "diff --git a/data/runtime/cache_stats.json b/data/runtime/cache_stats.json\n"
        hits = _blocked_runtime_artifact_paths(diff)
        assert hits == ["data/runtime/cache_stats.json"]
