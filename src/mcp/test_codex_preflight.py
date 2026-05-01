import json
import sys
from pathlib import Path

import pytest

import codex_preflight


@pytest.fixture(autouse=True)
def _disable_real_project_cache(monkeypatch):
    monkeypatch.setattr(codex_preflight, "tool_cache", None)
    yield
    tc = sys.modules.get("tool_cache")
    try:
        getattr(getattr(tc, "_LOCAL", None), "conn").close()
    except Exception:
        pass
    sys.modules.pop("tool_cache", None)


def _real_supervision_prompt(project_path):
    return f"""You are Erasmus supervising a live Wizard Team App run.
Current phase: validation.
This is a supervision-only turn. Do not do the work yourself. Do not edit files,
do not run builds/tests, and do not write code in this turn. Use only the
transcripts and the smallest necessary read-only checks.

Project path: {project_path}
Work inside this directory. Use relative file paths from there.
"""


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


def test_preflight_injects_first_moves_for_whole_repo_study(monkeypatch, tmp_path):
    calls = []
    fake_hook = _FakeHookUtils()
    (tmp_path / "CLAUDE.md").write_text("project instructions", encoding="utf-8")
    (tmp_path / "README.md").write_text("readme", encoding="utf-8")

    def fake_run(binary, tool_name, arguments):
        calls.append(tool_name)
        if tool_name in ("mcp__wizard__cache_warm", "cache_warm"):
            return {"touched": len(arguments.get("paths", [])), "missing": 0}
        if tool_name == "cognitive_pulse":
            return {
                "summary": "quiet pulse",
                "needs_prepare_context": False,
                "prepare_reason": "quiet",
                "signals": [],
                "actions": [],
                "suggested_task_description": "study the project",
                "suggested_domain": "general",
            }
        raise AssertionError(tool_name)

    monkeypatch.setattr(codex_preflight, "_run_governed_tool", fake_run)
    monkeypatch.setattr(codex_preflight, "_import_hook_utils", lambda: fake_hook)

    result = codex_preflight.codex_preflight(
        prompt="study the project",
        cwd=str(tmp_path),
        session_id="preflight-first-moves",
        binary_path=__file__,
    )

    assert result["prepare_context_ran"] is False
    assert result["should_inject_preflight"] is True
    assert result["first_moves"]
    assert "First Moves:" in result["preflight_block"]
    assert "CLAUDE.md" in result["preflight_block"]
    assert calls.count("cognitive_pulse") == 1


def test_preflight_warms_shared_project_cache(monkeypatch, tmp_path):
    fake_hook = _FakeHookUtils()
    cache_dir = tmp_path / "tool-cache"
    monkeypatch.setenv("WIZARD_TOOL_CACHE_DIR", str(cache_dir))
    sys.modules.pop("tool_cache", None)
    import tool_cache  # type: ignore

    project = tmp_path / "GitHub" / "DemoProject"
    project.mkdir(parents=True)
    (project / ".git").mkdir()
    (project / ".git" / "config").write_text(
        "[remote \"origin\"]\n\turl = https://github.com/example/demo.git\n",
        encoding="utf-8",
    )
    (project / "AGENTS.md").write_text("agent rules", encoding="utf-8")
    (project / "README.md").write_text("readme", encoding="utf-8")

    def fake_run(binary, tool_name, arguments):
        if tool_name in ("mcp__wizard__cache_warm", "cache_warm"):
            return {"touched": len(arguments.get("paths", [])), "missing": 0}
        if tool_name == "cognitive_pulse":
            return {
                "summary": "quiet pulse",
                "needs_prepare_context": False,
                "prepare_reason": "quiet",
                "signals": [],
                "actions": [],
                "suggested_task_description": "study the project",
                "suggested_domain": "general",
            }
        raise AssertionError(tool_name)

    monkeypatch.setattr(codex_preflight, "tool_cache", tool_cache)
    monkeypatch.setattr(codex_preflight, "_run_governed_tool", fake_run)
    monkeypatch.setattr(codex_preflight, "_import_hook_utils", lambda: fake_hook)

    result = codex_preflight.codex_preflight(
        prompt="study the project",
        cwd=str(project),
        session_id="preflight-project-cache",
        binary_path=__file__,
    )
    second = codex_preflight.codex_preflight(
        prompt="study the project",
        cwd=str(project),
        session_id="preflight-project-cache",
        binary_path=__file__,
    )

    warm = result["project_cache_warm"]
    assert warm["status"] == "ok"
    assert warm["first_warm"] is True
    assert warm["stored"] >= 2
    assert second["cache_hit"] is True
    projects = tool_cache.project_cache_projects()
    assert projects[0]["display_name"] == "DemoProject"
    assert projects[0]["last_agent"] == "codex"
    assert projects[0]["warm_count"] == 1


def test_preflight_injects_first_moves_for_real_supervision_prompt(monkeypatch, tmp_path):
    fake_hook = _FakeHookUtils()
    for name in ("CLAUDE.md", "AGENTS.md", "README.md", "CMakeLists.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    team = tmp_path / "src" / "team_app"
    team.mkdir(parents=True)
    (team / "app_window.cpp").write_text("x", encoding="utf-8")

    def fake_run(binary, tool_name, arguments):
        if tool_name in ("mcp__wizard__cache_warm", "cache_warm"):
            return {"touched": len(arguments.get("paths", [])), "missing": 0}
        if tool_name == "cognitive_pulse":
            return {
                "summary": "quiet pulse",
                "needs_prepare_context": False,
                "prepare_reason": "quiet",
                "signals": [],
                "actions": [],
                "suggested_task_description": "supervise validation",
                "suggested_domain": "team_app",
            }
        raise AssertionError(tool_name)

    monkeypatch.setattr(codex_preflight, "_run_governed_tool", fake_run)
    monkeypatch.setattr(codex_preflight, "_import_hook_utils", lambda: fake_hook)

    result = codex_preflight.codex_preflight(
        prompt=_real_supervision_prompt(tmp_path),
        cwd=str(tmp_path),
        session_id="preflight-real-supervision",
        binary_path=__file__,
    )

    assert result["first_moves"]
    assert result["should_inject_preflight"] is True
    assert "First Moves:" in result["preflight_block"]
    assert "CLAUDE.md" in result["preflight_block"]


def test_preflight_marks_missing_cache_warm_tool_as_skipped(monkeypatch, tmp_path):
    hints = tmp_path / "hints.json"
    warm_file = tmp_path / "CLAUDE.md"
    warm_file.write_text("project instructions", encoding="utf-8")
    hints.write_text(json.dumps({"warm_files": [str(warm_file)]}), encoding="utf-8")

    def fake_run(binary, tool_name, arguments):
        if tool_name in ("mcp__wizard__cache_warm", "cache_warm"):
            raise RuntimeError(f"{tool_name} failed: Unknown tool: {tool_name}")
        if tool_name == "cognitive_pulse":
            return {
                "summary": "quiet pulse",
                "needs_prepare_context": False,
                "prepare_reason": "quiet",
                "signals": [],
                "actions": [],
                "suggested_task_description": "build project",
                "suggested_domain": "build",
            }
        raise AssertionError(tool_name)

    monkeypatch.setattr(codex_preflight, "_cache_hints_path", lambda: hints)
    monkeypatch.setattr(codex_preflight, "_run_governed_tool", fake_run)
    monkeypatch.setattr(codex_preflight, "_import_hook_utils", lambda: _FakeHookUtils())

    result = codex_preflight.codex_preflight(
        prompt="build project",
        cwd=str(tmp_path),
        session_id="preflight-warm-missing",
        binary_path=__file__,
    )

    assert result["warm"] == {
        "status": "skipped",
        "reason": "cache_warm_tool_unavailable",
    }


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
