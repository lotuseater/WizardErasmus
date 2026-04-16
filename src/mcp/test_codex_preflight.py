import json
from pathlib import Path

import codex_preflight


class _FakeHookUtils:
    def __init__(self):
        self.state = {}

    def load_session_state(self, cwd, session_id):
        return dict(self.state)

    def save_session_state(self, state, cwd, session_id):
        self.state = dict(state)


def test_preflight_runs_prepare_only_when_needed(monkeypatch):
    calls = []

    def fake_run(binary, tool_name, arguments):
        calls.append(tool_name)
        if tool_name in ("mcp__wizard__cache_warm", "cache_warm"):
            return {"touched": len(arguments.get("paths", [])), "missing": 0}
        if tool_name == "cognitive_pulse":
            return {
                "summary": "pulse summary",
                "needs_prepare_context": True,
                "prepare_reason": "hard trigger(s): repeated_failure",
                "signals": ["retry detected"],
                "actions": ["prepare_context", "error_diagnosis"],
                "suggested_task_description": "fix build error",
                "suggested_domain": "build",
            }
        if tool_name == "prepare_context":
            return {
                "briefing": {
                    "relevant_memories": [{"title": "NOMINMAX", "type": "semantic", "content": "Define NOMINMAX first"}],
                    "procedures": [{"title": "Fix build order"}],
                }
            }
        if tool_name == "recall_lessons":
            return [{"title": "Lesson A", "content": "Past build fix"}]
        if tool_name == "get_project_notes":
            return [{"topic": "build", "content": "Use cmake --build build"}]
        raise AssertionError(tool_name)

    monkeypatch.setattr(codex_preflight, "_run_governed_tool", fake_run)
    monkeypatch.setattr(codex_preflight, "_import_hook_utils", lambda: _FakeHookUtils())

    result = codex_preflight.codex_preflight(
        prompt="I have the same build error again",
        cwd=str(Path.cwd()),
        session_id="preflight-prepare",
        file_hints=["src/core/engine.cpp"],
        binary_path=__file__,
    )

    assert result["prepare_context_ran"] is True
    assert calls.count("prepare_context") == 1
    assert "<codex-preflight>" in result["preflight_block"]


def test_preflight_cache_skips_repeat_tool_calls(monkeypatch):
    calls = []
    fake_hook = _FakeHookUtils()

    def fake_run(binary, tool_name, arguments):
        calls.append((tool_name, json.dumps(arguments, sort_keys=True)))
        if tool_name in ("mcp__wizard__cache_warm", "cache_warm"):
            return {"touched": len(arguments.get("paths", [])), "missing": 0}
        return {
            "summary": "pulse summary",
            "needs_prepare_context": False,
            "prepare_reason": "weighted score 1.2 stayed below threshold",
            "signals": [],
            "actions": ["smart_build"],
            "suggested_task_description": "build project",
            "suggested_domain": "build",
        }

    monkeypatch.setattr(codex_preflight, "_run_governed_tool", fake_run)
    monkeypatch.setattr(codex_preflight, "_import_hook_utils", lambda: fake_hook)

    first = codex_preflight.codex_preflight(
        prompt="build project",
        cwd=str(Path.cwd()),
        session_id="preflight-cache",
        binary_path=__file__,
    )
    second = codex_preflight.codex_preflight(
        prompt="build project",
        cwd=str(Path.cwd()),
        session_id="preflight-cache",
        binary_path=__file__,
    )

    assert first["cache_hit"] is False
    assert first["should_inject_preflight"] is False
    assert first["preflight_block"] == ""
    assert second["cache_hit"] is True
    assert second["should_inject_preflight"] is False
    assert second["preflight_block"] == ""
    pulse_calls = [name for name, _ in calls if name == "cognitive_pulse"]
    warm_calls = [name for name, _ in calls if name in ("mcp__wizard__cache_warm", "cache_warm")]
    assert len(pulse_calls) == 1
    assert len(warm_calls) == 1


def test_run_governed_tool_passes_config_flag(monkeypatch, tmp_path):
    binary = tmp_path / "wizard_erasmus"
    config = tmp_path / "wizard.rollout.config.yaml"
    binary.write_text("", encoding="utf-8")
    config.write_text("workspaces: []\n", encoding="utf-8")
    monkeypatch.setenv("WIZARD_CODEX_CONFIG", str(config))

    captured = {}

    class _Proc:
        returncode = 0
        stdout = '{"success": true, "structured_data": {"ok": true}}'
        stderr = ""

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return _Proc()

    monkeypatch.setattr(codex_preflight.subprocess, "run", fake_run)

    result = codex_preflight._run_governed_tool(binary, "cognitive_pulse", {"user_input": "hi"})

    assert result == {"ok": True}
    assert captured["command"][:3] == [str(binary), "--config", str(config)]
