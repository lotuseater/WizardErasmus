import importlib.util
import json
import shutil
import sys
import uuid
from pathlib import Path
from subprocess import CompletedProcess


MODULE_PATH = Path(__file__).resolve().parent / "codex_bridge_server.py"
SPEC = importlib.util.spec_from_file_location("codex_bridge_server", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("codex_bridge_server", MODULE)
SPEC.loader.exec_module(MODULE)


class _TempScratch:
    def __enter__(self) -> Path:
        self.path = (Path.cwd() / "artifacts" / "test-bridge-scratch" / f"case-{uuid.uuid4().hex}").resolve()
        self.path.mkdir(parents=True, exist_ok=True)
        return self.path

    def __exit__(self, exc_type, exc, tb) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


def test_append_tool_trace_writes_jsonl(monkeypatch):
    with _TempScratch() as tmp_path:
        trace_path = tmp_path / "tool_trace.jsonl"
        monkeypatch.setenv("WIZARD_CODEX_TOOL_TRACE", str(trace_path))

        MODULE._append_tool_trace(
            tool_name="dab_visual_scan",
            arguments={"hwnd": 123},
            success=True,
            summary="status=ok",
            source="binary",
        )

        payload = json.loads(trace_path.read_text(encoding="utf-8").splitlines()[0])
        assert payload["tool_name"] == "dab_visual_scan"
        assert payload["arguments"] == {"hwnd": 123}
        assert payload["is_error"] is False
        assert payload["source"] == "binary"


def test_run_binary_attempts_build_when_binary_missing(monkeypatch):
    with _TempScratch() as tmp_path:
        build_dir = tmp_path / "build"
        build_dir.mkdir()
        binary = build_dir / "wizard_erasmus.exe"
        config = tmp_path / "config.yaml"
        config.write_text("test: true\n", encoding="utf-8")

        monkeypatch.setattr(MODULE, "_binary_path", lambda: binary)
        monkeypatch.setattr(MODULE, "_config_path", lambda: config)
        monkeypatch.setattr(MODULE, "_build_attempted_for", set())

        calls: list[list[str]] = []

        def fake_run(command, **kwargs):
            calls.append(command)
            if command[:2] == ["cmake", "--build"]:
                binary.write_text("built", encoding="utf-8")
                return CompletedProcess(command, 0, stdout="built", stderr="")
            return CompletedProcess(command, 0, stdout=json.dumps({"success": True, "tools": []}), stderr="")

        monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

        payload = MODULE._run_binary(["--list-tools", "--tool-profile", "codex"])

        assert payload["success"] is True
        assert calls[0][:3] == ["cmake", "--preset", "default"]
        assert calls[1][:2] == ["cmake", "--build"]
        assert str(build_dir) in calls[1]
        assert "--list-tools" in calls[2]


def test_attempt_build_configures_default_preset_when_build_dir_missing(monkeypatch):
    with _TempScratch() as tmp_path:
        binary = tmp_path / "build" / "wizard_erasmus.exe"
        monkeypatch.setattr(MODULE, "REPO_ROOT", tmp_path)

        calls: list[list[str]] = []

        def fake_run(command, **kwargs):
            calls.append(command)
            if command[:3] == ["cmake", "--preset", "default"]:
                (tmp_path / "build").mkdir(parents=True, exist_ok=True)
                return CompletedProcess(command, 0, stdout="configured", stderr="")
            if command[:2] == ["cmake", "--build"]:
                binary.write_text("built", encoding="utf-8")
                return CompletedProcess(command, 0, stdout="built", stderr="")
            return CompletedProcess(command, 0, stdout="{}", stderr="")

        monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

        error = MODULE._attempt_build_for_binary(binary)

        assert error is None
        assert calls[0][:3] == ["cmake", "--preset", "default"]
        assert calls[1][:2] == ["cmake", "--build"]
        assert binary.exists()
