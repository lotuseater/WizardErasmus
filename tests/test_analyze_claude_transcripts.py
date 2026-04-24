"""Smoke tests for scripts/analyze_claude_transcripts.py.

Covers the classifier (the one surface with real logic beyond file walking) and
the aggregation path against a synthetic JSONL fragment.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "analyze_claude_transcripts",
    REPO_ROOT / "scripts" / "analyze_claude_transcripts.py",
)
assert _SPEC and _SPEC.loader
analyzer = importlib.util.module_from_spec(_SPEC)
sys.modules["analyze_claude_transcripts"] = analyzer
_SPEC.loader.exec_module(analyzer)


def test_classifier_hits_orchestrator_before_keyword_family():
    # Orchestrator template mentions "commit" deep inside but should not
    # land in commit_message — otherwise the audit is misleading.
    prompt = (
        "You are Wizard Erasmus, leading a small software team in Team App. "
        "Create a concrete plan. Do not commit until Fenrus reviews."
    )
    assert analyzer.classify_prompt(prompt) == "team_app_orchestration"


def test_classifier_recognizes_continuation():
    assert analyzer.classify_prompt("please continue") == "continuation"
    assert analyzer.classify_prompt("go on") == "continuation"


def test_classifier_recognizes_commit_message():
    assert analyzer.classify_prompt("generate a commit message") == "commit_message"


def test_classifier_unknown_is_unclassified_not_empty():
    # Empty text → 'empty'; non-empty but unmatched → 'unclassified'.
    assert analyzer.classify_prompt("") == "empty"
    assert analyzer.classify_prompt("xyzzy plugh") == "unclassified"


def test_aggregate_on_synthetic_jsonl(tmp_path: Path):
    session_root = tmp_path / "projects" / "proj-a"
    session_root.mkdir(parents=True)
    jsonl = session_root / "session.jsonl"

    user_uuid = "user-1"
    assistant_uuid = "assist-1"
    lines = [
        {
            "type": "user",
            "uuid": user_uuid,
            "parentUuid": "",
            "sessionId": "sess-a",
            "message": {"role": "user", "content": "please continue with the fix"},
        },
        {
            "type": "assistant",
            "uuid": assistant_uuid,
            "parentUuid": user_uuid,
            "sessionId": "sess-a",
            "message": {
                "model": "claude-opus-4-6",
                "role": "assistant",
                "content": [{"type": "text", "text": "ok"}],
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 20,
                    "cache_read_input_tokens": 500,
                    "cache_creation_input_tokens": 0,
                },
            },
        },
    ]
    jsonl.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")

    families, totals = analyzer.aggregate(tmp_path / "projects")
    assert totals["turns_seen"] == 1
    assert totals["input_tokens"] == 10
    assert totals["output_tokens"] == 20
    assert "continuation" in families
    assert families["continuation"].turns == 1
    assert families["continuation"].total_observed == 30


def test_synthetic_model_turns_are_skipped(tmp_path: Path):
    session_root = tmp_path / "projects" / "proj-b"
    session_root.mkdir(parents=True)
    jsonl = session_root / "session.jsonl"
    lines = [
        {
            "type": "assistant",
            "uuid": "a",
            "parentUuid": "",
            "sessionId": "sess-b",
            "message": {
                "model": "<synthetic>",
                "role": "assistant",
                "content": [],
                "usage": {"input_tokens": 999, "output_tokens": 999},
            },
        }
    ]
    jsonl.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")

    _, totals = analyzer.aggregate(tmp_path / "projects")
    assert totals["turns_seen"] == 0
    assert totals["input_tokens"] == 0
