"""
Tests for ``src/mcp/codex_memory_importer.py``.

Covers:
* Episodic / procedural / semantic extraction from a 2-entry fake Codex log.
* PII scrubbing (ANTHROPIC_API_KEY, OPENAI_API_KEY, GH_TOKEN, sk-... tokens).
* Malformed-line tolerance.
* Dedup against ``wizard_db.find_duplicate_memory`` + mempalace hook.
* Hints regeneration is idempotent (rerun produces the same counts).
* CLI ``--dry-run`` does not write memories.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

# Make sure we pick up the local copy of the modules.
_THIS = Path(__file__).resolve().parent
if str(_THIS) not in sys.path:
    sys.path.insert(0, str(_THIS))

import codex_memory_importer as cmi
import wizard_db


# ──────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────

def _write_codex_session(path: Path, entries: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for role, text in entries:
            json.dump({
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": role,
                    "content": [{"type": "input_text", "text": text}],
                },
            }, handle)
            handle.write("\n")


def _write_team_app_run(path: Path, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for event in events:
            json.dump(event, handle)
            handle.write("\n")


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """Isolate wizard_db into a per-test SQLite file + patch default path."""
    db_file = tmp_path / "wizard_state.db"
    monkeypatch.setenv("WIZARD_DB", str(db_file))
    # wizard_db reads the module-level default at import time, so patch that too
    monkeypatch.setattr(wizard_db, "DEFAULT_DB_PATH", str(db_file))
    # Initialize the schema so find_duplicate_memory / save_memory see the table.
    wizard_db.init_db(str(db_file))
    return str(db_file)


# ──────────────────────────────────────────────────────────────────
# Extraction
# ──────────────────────────────────────────────────────────────────

def test_two_entry_fixture_yields_procedural_and_semantic(tmp_path):
    """A 2-entry log (lesson + remember-that) yields one procedural and one semantic."""
    log = tmp_path / "codex_session.jsonl"
    _write_codex_session(log, [
        ("assistant",
         "Lesson learned: always run ctest --test-dir build --output-on-failure "
         "before pushing C++ changes."),
        ("assistant",
         "Remember that src/mcp/wizard_db.py is the canonical memory store."),
    ])

    result = cmi.import_codex_history(
        source_paths=[log],
        apply_changes=False,  # dry run
        min_score=0.0,
        hints_path=tmp_path / "hints.json",
    )
    assert result["mode"] == "dry-run"
    assert result["messages_scanned"] == 2
    assert result["candidate_count"] >= 2
    types = {c["memory_type"] for c in result["candidates"]}
    assert "procedural" in types
    assert "semantic" in types


def test_episodic_error_trigger_detected(tmp_path):
    log = tmp_path / "codex.jsonl"
    _write_codex_session(log, [
        ("assistant",
         "Traceback (most recent call last): File x.py, line 42 ZeroDivisionError: "
         "division by zero while computing confidence decibels."),
    ])
    result = cmi.import_codex_history(
        source_paths=[log], apply_changes=False,
        min_score=0.0, hints_path=tmp_path / "hints.json",
    )
    kinds = {c["memory_type"] for c in result["candidates"]}
    assert "episodic" in kinds


# ──────────────────────────────────────────────────────────────────
# PII scrubbing
# ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "raw",
    [
        ("Remember that OPENAI_API_KEY=sk-proj-abcdef1234567890abcdef is set "
         "in the bridge service startup script."),
        ("Remember that ANTHROPIC_API_KEY=sk-ant-abcdef-123456 should be "
         "rotated every 7 days by the operator."),
        ("Remember that GH_TOKEN=ghp_abcdef1234567890abcdef1234567890abcd "
         "expires soon and blocks CI if absent."),
        ("Remember that Bearer sk-live-abcdef1234567890 was observed in "
         "production logs during the 2026 incident."),
    ],
)
def test_pii_scrubbed_before_storage(tmp_path, raw):
    log = tmp_path / "codex.jsonl"
    _write_codex_session(log, [("assistant", raw)])
    result = cmi.import_codex_history(
        source_paths=[log], apply_changes=False,
        min_score=0.0, hints_path=tmp_path / "hints.json",
    )
    assert result["candidate_count"] >= 1
    for candidate in result["candidates"]:
        # Every token from the raw input must have been redacted.
        content = candidate["content"]
        assert "sk-proj" not in content
        assert "sk-ant" not in content
        assert "sk-live" not in content
        assert "ghp_" not in content
        assert "OPENAI_API_KEY=" not in content.upper()
        assert "ANTHROPIC_API_KEY=" not in content.upper()
        assert "GH_TOKEN=" not in content.upper()
        assert "[REDACTED]" in content


# ──────────────────────────────────────────────────────────────────
# Malformed line tolerance
# ──────────────────────────────────────────────────────────────────

def test_malformed_lines_skipped_and_counted(tmp_path):
    log = tmp_path / "broken.jsonl"
    log.write_text(
        '{"message":{"role":"assistant","content":[{"type":"text","text":'
        '"Remember that CMake presets are canonical."}]}}\n'
        "{this-is-not-json}\n"
        "   \n"  # whitespace-only OK
        "{\"oops\": true,\n"  # truncated JSON
        '{"message":{"role":"user","content":[{"type":"text","text":'
        '"note that src/mcp/wizard_db.py is the hot file."}]}}\n',
        encoding="utf-8",
    )
    result = cmi.import_codex_history(
        source_paths=[log], apply_changes=False,
        min_score=0.0, hints_path=tmp_path / "hints.json",
    )
    assert result["messages_scanned"] == 2
    assert result["skipped"].get("malformed_lines", 0) >= 2


# ──────────────────────────────────────────────────────────────────
# Dedup
# ──────────────────────────────────────────────────────────────────

def test_dedup_uses_wizard_db(tmp_path, tmp_db):
    log = tmp_path / "codex.jsonl"
    _write_codex_session(log, [
        ("assistant", "Lesson learned: run pytest -q before push."),
        ("assistant", "Lesson learned: run pytest -q before push."),  # exact dup
    ])
    first = cmi.import_codex_history(
        source_paths=[log], apply_changes=True,
        min_score=0.0, hints_path=tmp_path / "hints.json",
    )
    # After in-run dedup there should be exactly one unique memory written.
    assert len(first["imported_ids"]) == 1

    # Rerun — should hit wizard_db dedup and import zero new memories.
    second = cmi.import_codex_history(
        source_paths=[log], apply_changes=True,
        min_score=0.0, hints_path=tmp_path / "hints.json",
    )
    assert len(second["imported_ids"]) == 0
    assert len(second["duplicates"]) >= 1


def test_mempalace_check_is_invoked(tmp_path, tmp_db):
    log = tmp_path / "codex.jsonl"
    _write_codex_session(log, [
        ("assistant", "Lesson learned: set NOMINMAX before Windows.h on MSVC."),
    ])
    calls: list[tuple[str, str, str]] = []

    def fake_mempalace(title, content, memory_type):
        calls.append((title, content, memory_type))
        # Pretend mempalace already has it; no memory should be written.
        return True

    result = cmi.import_codex_history(
        source_paths=[log], apply_changes=True,
        min_score=0.0, hints_path=tmp_path / "hints.json",
        mempalace_check=fake_mempalace,
    )
    assert result["imported_ids"] == []
    assert len(calls) == 1
    assert "NOMINMAX" in calls[0][1]


# ──────────────────────────────────────────────────────────────────
# Hint regeneration idempotence
# ──────────────────────────────────────────────────────────────────

def test_hints_regeneration_is_idempotent(tmp_path):
    log = tmp_path / "codex.jsonl"
    _write_codex_session(log, [
        ("assistant",
         "Remember that src/mcp/wizard_db.py is hot. Run rg -n 'save_memory' "
         "src/mcp/wizard_db.py to find it quickly."),
        ("assistant",
         "Note that git status is the first command to run each turn."),
    ])
    hints_path = tmp_path / "hints.json"
    first = cmi.refresh_cache_hints(
        source_paths=[log], hints_path=hints_path,
    )
    first_snapshot = {
        "top_read_paths": first["top_read_paths"],
        "top_bash_commands": first["top_bash_commands"],
        "top_relative_paths": first["top_relative_paths"],
        "warm_files": first["warm_files"],
        "warm_tools": first["warm_tools"],
    }

    second = cmi.refresh_cache_hints(
        source_paths=[log], hints_path=hints_path,
    )
    second_snapshot = {
        "top_read_paths": second["top_read_paths"],
        "top_bash_commands": second["top_bash_commands"],
        "top_relative_paths": second["top_relative_paths"],
        "warm_files": second["warm_files"],
        "warm_tools": second["warm_tools"],
    }

    assert first_snapshot == second_snapshot
    # generated_at MUST tick forward so consumers can detect freshness.
    assert first["generated_at"] <= second["generated_at"]
    # Warm files/tools should contain at least one entry we fed in.
    assert "src/mcp/wizard_db.py" in first_snapshot["warm_files"]
    assert "git status" in first_snapshot["warm_tools"]


# ──────────────────────────────────────────────────────────────────
# Team-App run ingestion
# ──────────────────────────────────────────────────────────────────

def test_team_app_run_detail_events_are_ingested(tmp_path):
    log = tmp_path / "team_app_run_20260401_000000_000_pid123__auto_codex_resume_22704_f26883c0.jsonl"
    _write_team_app_run(log, [
        {"event": "run_start", "phase": "idle", "pid": 1, "ts": 1},
        {"event": "phase_change", "phase": "planning",
         "detail": "Lesson learned: redirect Codex worker after 2 blank responses."},
    ])
    result = cmi.import_codex_history(
        source_paths=[log], apply_changes=False,
        min_score=0.0, hints_path=tmp_path / "hints.json",
    )
    assert result["messages_scanned"] == 1
    kinds = {c["memory_type"] for c in result["candidates"]}
    assert "procedural" in kinds


# ──────────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────────

def test_cli_dry_run_does_not_write_memories(tmp_path, tmp_db, capsys):
    log = tmp_path / "codex.jsonl"
    _write_codex_session(log, [
        ("assistant", "Lesson learned: always run ctest after rebuild."),
    ])
    rc = cmi.main([
        "--source-dir", str(log),
        "--hints-path", str(tmp_path / "hints.json"),
        "--min-score", "0",
        "--dry-run",
    ])
    assert rc == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["mode"] == "dry-run"
    # No memories written.
    with wizard_db.get_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM structured_memory WHERE source = ?",
            (cmi.MEMORY_SOURCE,),
        ).fetchone()
        assert row[0] == 0


def test_cli_apply_writes_memories(tmp_path, tmp_db, capsys):
    log = tmp_path / "codex.jsonl"
    _write_codex_session(log, [
        ("assistant", "Lesson learned: run smart_test before committing C++ fixes."),
    ])
    rc = cmi.main([
        "--source-dir", str(log),
        "--hints-path", str(tmp_path / "hints.json"),
        "--min-score", "0",
        "--apply",
    ])
    assert rc == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["mode"] == "apply"
    assert len(summary["imported_ids"]) == 1
    with wizard_db.get_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*), MAX(source) FROM structured_memory WHERE source = ?",
            (cmi.MEMORY_SOURCE,),
        ).fetchone()
        assert row[0] == 1
        assert row[1] == cmi.MEMORY_SOURCE


# ──────────────────────────────────────────────────────────────────
# Unit: helper invariants
# ──────────────────────────────────────────────────────────────────

def test_scrub_is_idempotent():
    raw = "key OPENAI_API_KEY=sk-abcdef12345678 done ghp_abcdef1234567890abcdef1234567890abcd."
    once = cmi._scrub(raw)
    twice = cmi._scrub(once)
    assert once == twice
    assert "sk-abcdef" not in once
    assert "ghp_" not in once


def test_scoring_prefers_longer_actionable_snippets():
    short = cmi._score_candidate("ok", "lesson", "procedural")
    longer = cmi._score_candidate(
        "run ctest --test-dir build --output-on-failure before pushing",
        "lesson", "procedural",
    )
    assert longer > short
