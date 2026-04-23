from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import task_family_history_audit


def _make_history_root() -> Path:
    root = Path(__file__).resolve().parents[2] / ".codex-test-temp" / "history-audit" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_family_report_reads_codex_text_entries():
    root = _make_history_root()
    history_path = root / "codex_history.jsonl"
    rows = [
        {"text": "commit, push"},
        {"text": "please continue - conversation was interrupted"},
        {"text": "commit, push"},
    ]
    history_path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    try:
        report = task_family_history_audit.family_report("codex", history_path=str(history_path), top_n=5)
        assert report["history_entries"] == 3
        assert report["families"][0]["family_id"] == "commit_push"
        assert report["families"][0]["count"] == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_family_report_reads_claude_display_entries():
    root = _make_history_root()
    history_path = root / "claude_history.jsonl"
    rows = [
        {"display": "What MCP tools do you have with memory in the name?"},
        {"display": "\"implement the plan.\""},
    ]
    history_path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    try:
        report = task_family_history_audit.family_report("claude", history_path=str(history_path), top_n=5)
        family_ids = [row["family_id"] for row in report["families"]]
        assert "tools_inventory" in family_ids
        assert "implement_plan" in family_ids
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_estimate_prompt_tokens_is_positive():
    assert task_family_history_audit.estimate_prompt_tokens("commit, push") > 0
