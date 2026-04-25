import importlib.util
import sys
import shutil
import uuid
from pathlib import Path
from subprocess import CompletedProcess


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "rebuild_team_app.py"
SPEC = importlib.util.spec_from_file_location("rebuild_team_app", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("rebuild_team_app", MODULE)
SPEC.loader.exec_module(MODULE)


class _TempRepo:
    def __enter__(self) -> str:
        self.path = str((Path.cwd() / "artifacts" / "test-rebuild-scratch" / f"repo-{uuid.uuid4().hex}").resolve())
        Path(self.path).mkdir(parents=True, exist_ok=True)
        return self.path

    def __exit__(self, exc_type, exc, tb) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


def _temp_repo() -> _TempRepo:
    return _TempRepo()


def test_is_broken_build_tree_when_cache_exists_without_generator_outputs():
    with _temp_repo() as temp_dir:
        repo_root = Path(temp_dir)
        build_dir = repo_root / "build"
        build_dir.mkdir(parents=True, exist_ok=True)
        (build_dir / "CMakeCache.txt").write_text("cache", encoding="utf-8")
        (build_dir / "CMakeFiles").mkdir(exist_ok=True)

        assert MODULE.is_broken_build_tree(build_dir) is True


def test_is_not_broken_build_tree_when_ninja_file_exists():
    with _temp_repo() as temp_dir:
        repo_root = Path(temp_dir)
        build_dir = repo_root / "build"
        build_dir.mkdir(parents=True, exist_ok=True)
        (build_dir / "CMakeCache.txt").write_text("cache", encoding="utf-8")
        (build_dir / "build.ninja").write_text("rule all\n", encoding="utf-8")

        assert MODULE.is_broken_build_tree(build_dir) is False


def test_run_build_cleans_broken_tree_and_retries(monkeypatch):
    with _temp_repo() as temp_dir:
        repo_root = Path(temp_dir)
        (repo_root / "CMakePresets.json").write_text("{}", encoding="utf-8")
        log_path = repo_root / "build" / "rebuild_team_app.log"
        build_dir = repo_root / "build"

        calls: list[list[str]] = []
        build_attempt = {"count": 0}

        def fake_run(command, cwd=None, stdout=None, stderr=None, check=False):
            calls.append(command)
            if command[:3] == ["cmake", "--preset", "default"]:
                build_dir.mkdir(parents=True, exist_ok=True)
                (build_dir / "CMakeCache.txt").write_text("cache", encoding="utf-8")
                (build_dir / "CMakeFiles").mkdir(exist_ok=True)
                if build_attempt["count"] > 0:
                    (build_dir / "build.ninja").write_text("rule all\n", encoding="utf-8")
                return CompletedProcess(command, 0, stdout="", stderr="")
            if command[:4] == ["cmake", "--build", "build", "--target"]:
                if build_attempt["count"] == 0:
                    build_attempt["count"] += 1
                    if stdout is not None:
                        stdout.write("CMAKE_MAKE_PROGRAM is not set\n")
                        stdout.flush()
                    return CompletedProcess(command, 1, stdout="", stderr="")
                return CompletedProcess(command, 0, stdout="", stderr="")
            raise AssertionError(f"Unexpected command: {command}")

        monkeypatch.setattr(MODULE.subprocess, "run", fake_run)

        result = MODULE.run_build(repo_root, log_path)

        assert result == 0
        assert build_attempt["count"] == 1
        assert any(command[:3] == ["cmake", "--preset", "default"] for command in calls)
        assert any(command[:4] == ["cmake", "--build", "build", "--target"] for command in calls)
        assert (build_dir / "build.ninja").exists()
