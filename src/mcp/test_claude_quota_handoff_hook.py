"""Unit tests for src/mcp/claude_quota_handoff_hook.py (Phase X)."""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import claude_quota_handoff_hook as hook  # noqa: E402


def _write_jsonl(path: Path, events: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event) + "\n")


def _assistant_event(*, ts_iso: str, usage: dict[str, int]) -> dict:
    return {
        "timestamp": ts_iso,
        "message": {"role": "assistant", "usage": usage},
    }


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def tmp_runtime(tmp_path, monkeypatch):
    """Redirect runtime artifacts + plan path into a temp dir for each test."""

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setattr(hook, "runtime_artifact_path",
                        lambda name: str(runtime / Path(name).name))
    plan = tmp_path / "plan.md"
    plan.write_text("# fake plan body\n", encoding="utf-8")
    monkeypatch.setattr(hook, "_DEFAULT_PLAN_PATH", plan)
    monkeypatch.delenv("WIZARD_CLAUDE_HANDOFF_PLAN_PATH", raising=False)
    monkeypatch.delenv("WIZARD_CLAUDE_HANDOFF_LAUNCHER", raising=False)
    monkeypatch.delenv("WIZARD_CLAUDE_HANDOFF_DISABLE", raising=False)
    monkeypatch.delenv("WIZARD_CLAUDE_HANDOFF_DRY_RUN", raising=False)
    monkeypatch.delenv("WIZARD_CLAUDE_5H_BUDGET", raising=False)
    monkeypatch.delenv("WIZARD_CLAUDE_5H_THRESHOLD", raising=False)
    return {"runtime": runtime, "plan": plan, "tmp_path": tmp_path}


def test_sum_window_tokens_excludes_old_messages(tmp_path):
    transcript = tmp_path / "session.jsonl"
    now = time.time()
    six_hours_ago = now - 6 * 3600
    one_hour_ago = now - 3600
    _write_jsonl(transcript, [
        _assistant_event(ts_iso=_iso(six_hours_ago),
                         usage={"input_tokens": 999_999, "output_tokens": 0,
                                "cache_creation_input_tokens": 0}),
        _assistant_event(ts_iso=_iso(one_hour_ago),
                         usage={"input_tokens": 100_000, "output_tokens": 50_000,
                                "cache_creation_input_tokens": 25_000,
                                "cache_read_input_tokens": 7_000_000}),
    ])

    usage = hook.sum_window_tokens(transcript, window_seconds=5 * 3600, now=now)

    assert usage["input_tokens"] == 100_000
    assert usage["output_tokens"] == 50_000
    assert usage["cache_creation_input_tokens"] == 25_000
    assert usage["cache_read_input_tokens"] == 7_000_000
    assert usage["counted_messages"] == 1
    # billable excludes cache_read
    assert usage["billable_total"] == 175_000


def test_sum_window_tokens_skips_user_and_missing_usage(tmp_path):
    transcript = tmp_path / "session.jsonl"
    now = time.time()
    _write_jsonl(transcript, [
        {"timestamp": _iso(now - 60),
         "message": {"role": "user", "content": "hi"}},
        {"timestamp": _iso(now - 60),
         "message": {"role": "assistant"}},
        _assistant_event(ts_iso=_iso(now - 60),
                         usage={"input_tokens": 10, "output_tokens": 20,
                                "cache_creation_input_tokens": 30}),
    ])

    usage = hook.sum_window_tokens(transcript, window_seconds=5 * 3600, now=now)
    assert usage["billable_total"] == 60
    assert usage["counted_messages"] == 1


def test_run_handoff_under_threshold_is_noop(tmp_path, tmp_runtime, monkeypatch):
    transcript = tmp_path / "session.jsonl"
    now = time.time()
    _write_jsonl(transcript, [
        _assistant_event(ts_iso=_iso(now - 60),
                         usage={"input_tokens": 50_000, "output_tokens": 10_000,
                                "cache_creation_input_tokens": 5_000}),
    ])
    monkeypatch.setattr(hook, "transcript_for_session",
                        lambda **_: transcript)
    spawned: list = []
    monkeypatch.setattr(hook, "_spawn_codex",
                        lambda *a, **k: spawned.append((a, k)) or {"spawned": True})

    result = hook.run_handoff({"session_id": "abc", "cwd": str(tmp_path)}, now=now)

    assert result["status"] == "under_threshold"
    assert spawned == []
    # No idempotency record written
    assert not (tmp_runtime["runtime"] / "claude_quota_handoff_last.json").exists()


def test_run_handoff_triggers_when_over_threshold(tmp_path, tmp_runtime, monkeypatch):
    transcript = tmp_path / "session.jsonl"
    now = time.time()
    _write_jsonl(transcript, [
        _assistant_event(ts_iso=_iso(now - 60),
                         usage={"input_tokens": 700_000, "output_tokens": 100_000,
                                "cache_creation_input_tokens": 200_000}),
    ])
    monkeypatch.setattr(hook, "transcript_for_session",
                        lambda **_: transcript)
    monkeypatch.setenv("WIZARD_CLAUDE_5H_BUDGET", "1000000")
    monkeypatch.setenv("WIZARD_CLAUDE_5H_THRESHOLD", "0.85")
    monkeypatch.setenv("WIZARD_CLAUDE_HANDOFF_DRY_RUN", "1")

    result = hook.run_handoff({"session_id": "abc", "cwd": str(tmp_path)}, now=now)

    assert result["status"] == "triggered"
    assert result["billable_total"] == 1_000_000
    assert result["pct"] == 1.0
    assert result["dry_run"] is True
    prompt = Path(result["prompt_path"]).read_text(encoding="utf-8")
    assert "Claude → Codex handoff" in prompt
    assert "fake plan body" in prompt
    # Idempotency file written
    record = json.loads(
        (tmp_runtime["runtime"] / "claude_quota_handoff_last.json").read_text(encoding="utf-8")
    )
    assert record["session_id"] == "abc"


def test_run_handoff_idempotency_blocks_second_trigger(tmp_path, tmp_runtime, monkeypatch):
    transcript = tmp_path / "session.jsonl"
    now = time.time()
    _write_jsonl(transcript, [
        _assistant_event(ts_iso=_iso(now - 60),
                         usage={"input_tokens": 900_000, "output_tokens": 100_000,
                                "cache_creation_input_tokens": 50_000}),
    ])
    monkeypatch.setattr(hook, "transcript_for_session",
                        lambda **_: transcript)
    monkeypatch.setenv("WIZARD_CLAUDE_5H_BUDGET", "1000000")
    monkeypatch.setenv("WIZARD_CLAUDE_5H_THRESHOLD", "0.85")
    monkeypatch.setenv("WIZARD_CLAUDE_HANDOFF_DRY_RUN", "1")

    first = hook.run_handoff({"session_id": "abc", "cwd": str(tmp_path)}, now=now)
    assert first["status"] == "triggered"

    # Second call must be blocked even though it's still over threshold
    monkeypatch.delenv("WIZARD_CLAUDE_HANDOFF_DRY_RUN", raising=False)
    spawned: list = []
    monkeypatch.setattr(hook, "_spawn_codex",
                        lambda *a, **k: spawned.append((a, k)) or {"spawned": True})

    second = hook.run_handoff({"session_id": "abc", "cwd": str(tmp_path)}, now=now)
    assert second["status"] == "already_handed_off"
    assert spawned == []


def test_run_handoff_disabled_via_env(tmp_path, tmp_runtime, monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_HANDOFF_DISABLE", "1")
    monkeypatch.setattr(hook, "transcript_for_session",
                        lambda **_: pytest.fail("transcript should not be read when disabled"))
    result = hook.run_handoff({"session_id": "abc", "cwd": str(tmp_path)})
    assert result == {"status": "disabled"}


def test_run_handoff_handles_missing_transcript(tmp_path, tmp_runtime, monkeypatch):
    monkeypatch.setattr(hook, "transcript_for_session", lambda **_: None)
    result = hook.run_handoff({"session_id": "abc", "cwd": str(tmp_path)})
    assert result["status"] == "no_transcript"


def test_build_handoff_prompt_includes_git_metadata(tmp_path, tmp_runtime, monkeypatch):
    captured: list = []

    def fake_git(args, cwd):
        captured.append((tuple(args), cwd))
        if args[0] == "status":
            return " M src/team_app/app_window.cpp"
        if args[0] == "log":
            return "abc1234 most recent commit"
        return ""

    monkeypatch.setattr(hook, "_git_one_shot", fake_git)

    plan = tmp_runtime["plan"]
    prompt = hook.build_handoff_prompt(
        cwd=str(tmp_path),
        session_id="sess-1",
        usage={"input_tokens": 1, "output_tokens": 2,
               "cache_creation_input_tokens": 3, "cache_read_input_tokens": 4,
               "counted_messages": 1, "billable_total": 6},
        budget=10,
        threshold=0.5,
        plan_path=plan,
    )
    assert "abc1234 most recent commit" in prompt
    assert "M src/team_app/app_window.cpp" in prompt
    assert "fake plan body" in prompt
    assert "60.0%" in prompt  # 6/10
    # git was queried for both status and log
    args_seen = {pair[0][0] for pair in captured}
    assert {"status", "log"}.issubset(args_seen)
