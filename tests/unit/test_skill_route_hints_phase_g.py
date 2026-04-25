"""Phase G gate-aware behavior of classify_skill_prompt.

The three new Skills (summarize-diff, test-failure-triage, verified-commit)
are registered with `flag` keys. classify_skill_prompt must skip those
families when the env var is missing or != "1", and must surface them
when the gate is on.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_MCP = REPO_ROOT / "src" / "mcp"
if str(SRC_MCP) not in sys.path:
    sys.path.insert(0, str(SRC_MCP))

import skill_route_hints as srh  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "WIZARD_TOKEN_G_SUMMARIZE_DIFF_SKILL",
        "WIZARD_TOKEN_G_TEST_TRIAGE_SKILL",
        "WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL",
    ):
        monkeypatch.delenv(var, raising=False)


def test_summarize_diff_skipped_when_flag_off():
    result = srh.classify_skill_prompt("summarize the diff please")
    assert result["skill"] != "summarize-diff"


def test_summarize_diff_active_when_flag_on(monkeypatch):
    monkeypatch.setenv("WIZARD_TOKEN_G_SUMMARIZE_DIFF_SKILL", "1")
    result = srh.classify_skill_prompt("summarize the diff please")
    assert result["skill"] == "summarize-diff"


def test_test_failure_triage_skipped_when_flag_off():
    result = srh.classify_skill_prompt("triage this failed test")
    assert result["skill"] != "test-failure-triage"


def test_test_failure_triage_active_when_flag_on(monkeypatch):
    monkeypatch.setenv("WIZARD_TOKEN_G_TEST_TRIAGE_SKILL", "1")
    result = srh.classify_skill_prompt("triage this failed test")
    assert result["skill"] == "test-failure-triage"


def test_verified_commit_skipped_when_flag_off():
    result = srh.classify_skill_prompt("ship it — verified commit please")
    assert result["skill"] != "verified-commit"


def test_verified_commit_active_when_flag_on(monkeypatch):
    monkeypatch.setenv("WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL", "1")
    result = srh.classify_skill_prompt("ship it — verified commit please")
    assert result["skill"] == "verified-commit"


def test_existing_skills_unaffected_by_phase_g_flags():
    # debug-investigation has no flag — must keep working regardless of env.
    result = srh.classify_skill_prompt("debug this crash root cause")
    assert result["skill"] == "debug-investigation"


def test_no_flag_means_skill_is_always_active():
    # Sanity: an existing flag-less family still works.
    result = srh.classify_skill_prompt("inspect the repo for entrypoints")
    assert result["skill"] == "repo-triage"


def test_flag_off_falls_through_to_other_match(monkeypatch):
    # When the gated Skill is off and the prompt also matches a flag-less
    # Skill, the flag-less Skill should win (not "no-skill-match").
    # 'commit' is in verified-delivery's aliases AND verified-commit's,
    # but only the latter is gated.
    result = srh.classify_skill_prompt("commit this work end-to-end")
    # verified-delivery should win because verified-commit is gated off.
    assert result["skill"] == "verified-delivery"
