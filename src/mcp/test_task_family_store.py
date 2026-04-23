from __future__ import annotations

import task_family_store


def test_classify_commit_push_family():
    result = task_family_store.classify_prompt("please stop, commit done work and push", provider="codex")
    assert result["family_id"] == "commit_push"
    assert result["class"] == "safe-cheap"


def test_classify_tools_inventory_family():
    result = task_family_store.classify_prompt("What MCP tools do you have with memory in the name?", provider="claude")
    assert result["family_id"] == "tools_inventory"
    assert result["class"] == "safe-cheap"


def test_classify_continue_variant_family():
    result = task_family_store.classify_prompt("please continue - conversation was interrupted", provider="codex")
    assert result["family_id"] == "continue_general"
    assert result["class"] == "cheap-candidate"


def test_classify_deep_analysis_family():
    result = task_family_store.classify_prompt("debug the architecture-level root cause across modules", provider="claude")
    assert result["family_id"] == "deep_analysis"
    assert result["class"] == "deep"


def test_classify_implement_plan_family():
    result = task_family_store.classify_prompt("implement the plan.", provider="codex")
    assert result["family_id"] == "implement_plan"
    assert result["class"] == "cheap-candidate"


def test_classify_history_recovery_family():
    result = task_family_store.classify_prompt("resume where interrupted after reboot", provider="claude")
    assert result["family_id"] == "history_recovery"
    assert result["class"] == "standard"
