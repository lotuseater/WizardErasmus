from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK = REPO_ROOT / "src" / "mcp" / "codex_edit_safety_hook.py"
MCP_DIR = REPO_ROOT / "src" / "mcp"
sys.path.insert(0, str(MCP_DIR))
import codex_edit_safety_hook as hook  # noqa: E402


def _event(path: Path, tool_name: str = "Edit") -> dict:
    return {
        "hook_event_name": "PostToolUse",
        "tool_name": tool_name,
        "tool_input": {"file_path": str(path)},
    }


def _run_hook(event: dict, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    proc_env = None
    if env:
        proc_env = {**env}
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        text=True,
        capture_output=True,
        timeout=10,
        env=proc_env,
        cwd=str(REPO_ROOT),
        check=False,
    )


def test_cmake_file_is_fast_noop_without_heavy_quality_import(tmp_path: Path) -> None:
    cmake = tmp_path / "CMakeLists.txt"
    cmake.write_text("cmake_minimum_required(VERSION 3.20)\n", encoding="utf-8")

    with mock.patch.object(hook, "_quality_warnings") as quality:
        assert hook.evaluate_event(_event(cmake)) is None

    quality.assert_not_called()


def test_python_syntax_error_emits_context(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("def nope(\n", encoding="utf-8")

    result = _run_hook(_event(bad))

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert "<syntax-check>" in payload["additionalContext"]
    assert "SyntaxError" in payload["additionalContext"]


def test_python_quality_warning_emits_context(tmp_path: Path) -> None:
    source = tmp_path / "module.py"
    source.write_text("try:\n    pass\nexcept:\n    pass\n", encoding="utf-8")

    result = _run_hook(_event(source))

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert "<edit-quality" in payload["additionalContext"]
    assert "bare 'except:'" in payload["additionalContext"]


def test_multiedit_python_path_is_supported(tmp_path: Path) -> None:
    source = tmp_path / "module.py"
    source.write_text("print('debug')\n", encoding="utf-8")
    event = {
        "hook_event_name": "PostToolUse",
        "tool_name": "MultiEdit",
        "tool_input": {"edits": [{"file_path": str(source)}]},
    }

    output = hook.evaluate_event(event)

    assert output is not None
    assert "print() call" in output["additionalContext"]


def test_exception_fail_opens_by_default() -> None:
    with mock.patch.object(hook, "evaluate_event", side_effect=RuntimeError("boom")):
        with mock.patch.object(sys, "stdin") as stdin:
            stdin.read.return_value = "{}"
            stdin.__iter__.side_effect = None
            with mock.patch.object(hook.json, "load", return_value={}):
                assert hook.main() == 0


def test_strict_mode_returns_nonzero_on_exception(monkeypatch) -> None:
    monkeypatch.setenv("WIZARD_HOOK_STRICT", "1")
    with mock.patch.object(hook, "evaluate_event", side_effect=RuntimeError("boom")):
        with mock.patch.object(hook.json, "load", return_value={}):
            assert hook.main() == 1
