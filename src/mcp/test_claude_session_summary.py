from __future__ import annotations

import json
from pathlib import Path

import claude_session_summary as css


def test_encode_project_cwd_windows_shape():
    assert css.encode_project_cwd(r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus") == (
        "c--Users-Oleh-Documents-GitHub-Wizard-Erasmus"
    )


def test_summarize_transcript_collects_tokens_tools_and_prompt(tmp_path):
    transcript = tmp_path / "session-1.jsonl"
    lines = [
        {
            "message": {
                "role": "user",
                "content": [{"type": "text", "text": "please review recent commits"}],
            }
        },
        {
            "message": {
                "role": "assistant",
                "model": "claude-opus-4-7",
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 50,
                    "cache_read_input_tokens": 300,
                    "cache_creation_input_tokens": 200,
                },
                "content": [
                    {"type": "text", "text": "I will inspect the recent commits."},
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": r"C:\repo\src\main.py"},
                    },
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"command": "git status --short"},
                    },
                ],
            }
        },
    ]
    transcript.write_text("\n".join(json.dumps(item) for item in lines) + "\n", encoding="utf-8")

    summary = css.summarize_transcript(transcript)

    assert summary["user_messages"] == 1
    assert summary["assistant_messages"] == 1
    assert summary["tool_uses"] == 2
    assert summary["cache_read_input_tokens"] == 300
    assert summary["cache_creation_input_tokens"] == 200
    assert summary["last_user_prompt"] == "please review recent commits"
    assert summary["top_tools"][0]["name"] == "Read"
    assert summary["top_read_files"][0]["name"] == r"C:\repo\src\main.py"
    assert summary["top_bash_commands"][0]["name"] == "git"


def test_save_and_load_latest_project_summary(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path))
    summary = {
        "session_id": "sess-123",
        "updated_at": "2026-04-23T10:00:00+0300",
        "user_messages": 1,
        "assistant_messages": 1,
        "tool_uses": 0,
        "input_tokens": 10,
        "output_tokens": 10,
        "cache_read_input_tokens": 90,
        "cache_creation_input_tokens": 0,
        "cache_read_ratio": 0.9,
        "last_user_prompt": "continue with the fix",
        "last_assistant_text": "done",
        "top_tools": [],
        "top_read_files": [],
        "top_bash_commands": [],
        "models": [],
    }

    written = css.save_summary(summary, cwd=r"C:\Repo\Project")
    assert Path(written["session"]).is_file()
    assert Path(written["project"]).is_file()

    loaded = css.load_latest_project_summary(r"C:\Repo\Project")
    assert loaded is not None
    assert loaded["session_id"] == "sess-123"
    assert "Recent compact summary" in loaded["compact_context"]
