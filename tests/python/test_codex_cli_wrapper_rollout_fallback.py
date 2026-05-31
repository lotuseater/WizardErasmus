from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "mcp"))

import codex_cli_wrapper as wrapper  # noqa: E402


def _write_rollout(
    codex_home: Path,
    *,
    session_id: str,
    cwd: str,
    root_name: str = "sessions",
) -> Path:
    path = (
        codex_home
        / root_name
        / "2026"
        / "06"
        / "01"
        / f"rollout-2026-06-01T00-00-00-{session_id}.jsonl"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "timestamp": "2026-06-01T00:00:01Z",
                "type": "session_meta",
                "payload": {
                    "id": session_id,
                    "timestamp": "2026-06-01T00:00:00Z",
                    "cwd": cwd,
                    "cli_version": "test-version",
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def test_load_session_record_uses_rollout_when_index_misses_session(monkeypatch, tmp_path):
    codex_home = tmp_path / ".codex"
    session_id = "019e8014-3211-74d0-9f59-eea0778bd7eb"
    cwd = str(tmp_path / "worktree")
    rollout_path = _write_rollout(codex_home, session_id=session_id, cwd=cwd)
    session_index = codex_home / "session_index.jsonl"
    session_index.parent.mkdir(parents=True, exist_ok=True)
    session_index.write_text(
        json.dumps(
            {
                "id": "019e7fe6-740f-7932-bc20-e87aedf6f31f",
                "thread_name": "old indexed session",
                "updated_at": "2025-12-06T23:19:24.478Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    record = wrapper._load_session_record(session_id)

    assert record is not None
    assert record["id"] == session_id
    assert record["cwd"] == cwd
    assert record["rollout_path"] == str(rollout_path)


def test_load_session_record_falls_back_to_rollout_when_index_is_stale(monkeypatch, tmp_path):
    codex_home = tmp_path / ".codex"
    session_id = "019e8014-3211-74d0-9f59-eea0778bd7eb"
    cwd = str(tmp_path / "worktree")
    rollout_path = _write_rollout(codex_home, session_id=session_id, cwd=cwd)
    session_index = codex_home / "session_index.jsonl"
    session_index.parent.mkdir(parents=True, exist_ok=True)
    session_index.write_text(
        json.dumps(
            {
                "id": session_id,
                "thread_name": "stale index title",
                "updated_at": "2025-12-06T23:19:24.478Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    os.utime(session_index, (1_700_000_000, 1_700_000_000))
    os.utime(rollout_path, (1_800_000_000, 1_800_000_000))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    record = wrapper._load_session_record(session_id)

    assert record is not None
    assert record["title"] == ""
    assert record["cwd"] == cwd
    assert record["rollout_path"] == str(rollout_path)


def test_load_session_record_falls_back_to_archived_rollout_when_index_is_stale(
    monkeypatch,
    tmp_path,
):
    codex_home = tmp_path / ".codex"
    session_id = "019e8014-3211-74d0-9f59-eea0778bd7eb"
    cwd = str(tmp_path / "worktree")
    rollout_path = _write_rollout(
        codex_home,
        session_id=session_id,
        cwd=cwd,
        root_name="archived_sessions",
    )
    session_index = codex_home / "session_index.jsonl"
    session_index.parent.mkdir(parents=True, exist_ok=True)
    session_index.write_text(
        json.dumps(
            {
                "id": session_id,
                "thread_name": "stale index title",
                "updated_at": "2025-12-06T23:19:24.478Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    os.utime(session_index, (1_700_000_000, 1_700_000_000))
    os.utime(rollout_path, (1_800_000_000, 1_800_000_000))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    record = wrapper._load_session_record(session_id)

    assert record is not None
    assert record["title"] == ""
    assert record["cwd"] == cwd
    assert record["rollout_path"] == str(rollout_path)


def test_load_session_record_keeps_fresh_index_title(monkeypatch, tmp_path):
    codex_home = tmp_path / ".codex"
    session_id = "019e8014-3211-74d0-9f59-eea0778bd7eb"
    cwd = str(tmp_path / "worktree")
    rollout_path = _write_rollout(codex_home, session_id=session_id, cwd=cwd)
    session_index = codex_home / "session_index.jsonl"
    session_index.parent.mkdir(parents=True, exist_ok=True)
    session_index.write_text(
        json.dumps(
            {
                "id": session_id,
                "thread_name": "fresh index title",
                "updated_at": "2026-06-01T00:00:05Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    os.utime(rollout_path, (1_700_000_000, 1_700_000_000))
    os.utime(session_index, (1_800_000_000, 1_800_000_000))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    record = wrapper._load_session_record(session_id)

    assert record is not None
    assert record["title"] == "fresh index title"
    assert record["cwd"] == cwd
    assert record["rollout_path"] == str(rollout_path)


def test_latest_summary_uses_rollout_cwd_when_thread_summary_is_missing(monkeypatch, tmp_path):
    codex_home = tmp_path / ".codex"
    session_id = "019e8014-3211-74d0-9f59-eea0778bd7eb"
    cwd = str(tmp_path / "worktree")
    _write_rollout(codex_home, session_id=session_id, cwd=cwd)
    project_key = wrapper._encode_project_cwd(cwd)
    summary_path = codex_home / "wizard_sidecars" / "resume_summary" / "projects" / project_key / "latest.json"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps({"thread_id": session_id, "saved_at": "now"}), encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    summary = wrapper._load_latest_summary("resume_summary", thread_id=session_id)

    assert summary == {"thread_id": session_id, "saved_at": "now"}
