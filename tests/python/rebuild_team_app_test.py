from __future__ import annotations

import json
import io
import shutil
import unittest
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from contextlib import redirect_stdout


REPO_ROOT = Path(__file__).resolve().parents[2]
import sys

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import rebuild_team_app  # noqa: E402


class RebuildTeamAppTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch_root = REPO_ROOT / "_pytest_scratch" / "rebuild_team_app_test"
        scratch_root.mkdir(parents=True, exist_ok=True)
        self.root = scratch_root / f"{time.time_ns()}"
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=False)
        self.repo_root = self.root / "repo"
        self.build_dir = self.repo_root / "build"
        self.runs_root = self.root / "wizard_team_app" / "runs"
        self.build_dir.mkdir(parents=True)
        self.runs_root.mkdir(parents=True)
        (self.build_dir / "wizard_team_app.exe").write_text("binary", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _write_restore_state(self, pid: int, stamp: str) -> Path:
        run_dir = self.runs_root / f"_auto_{pid}_{stamp}"
        run_dir.mkdir(parents=True)
        state_path = run_dir / "session_restore.json"
        state_path.write_text(
            json.dumps(
                {
                    "session_title": f"Session {pid}",
                    "project_path": f"C:/repo/{pid}",
                    "phase": "complete",
                }
            ),
            encoding="utf-8",
        )
        return state_path

    def test_rebuild_and_restore_closes_builds_and_restores_saved_sessions(self) -> None:
        state_a = self._write_restore_state(101, "20260417_120000")
        state_b = self._write_restore_state(202, "20260417_120500")
        closed_pids: list[int] = []
        launched: list[tuple[Path, Path, Path | None]] = []

        def fake_launch(exe_path: Path, state_path: Path, *, build_failed_log: Path | None = None):
            launched.append((exe_path, state_path, build_failed_log))
            return SimpleNamespace(pid=5000 + len(launched))

        with mock.patch.object(rebuild_team_app, "run_artifact_root", return_value=self.runs_root), \
             mock.patch.object(rebuild_team_app, "find_running_instances", return_value=[101, 202]), \
             mock.patch.object(rebuild_team_app, "close_process_gracefully", side_effect=lambda pid, timeout=8.0: closed_pids.append(pid) or True), \
             mock.patch.object(rebuild_team_app, "run_build", return_value=0), \
             mock.patch.object(rebuild_team_app, "launch_instance", side_effect=fake_launch), \
             mock.patch.object(rebuild_team_app.time, "sleep", return_value=None):
            exit_code = rebuild_team_app.rebuild_and_restore(
                self.repo_root,
                close_timeout_seconds=0.5,
                launch_delay_seconds=0.0,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(closed_pids, [101, 202])
        self.assertEqual(
            launched,
            [
                (self.build_dir / "wizard_team_app.exe", state_a, None),
                (self.build_dir / "wizard_team_app.exe", state_b, None),
            ],
        )

        manifest = json.loads((self.root / "wizard_team_app" / "saved_instances.json").read_text(encoding="utf-8"))
        self.assertEqual([entry["pid"] for entry in manifest], [101, 202])
        self.assertEqual([entry["state_path"] for entry in manifest], [str(state_a), str(state_b)])

    def test_rebuild_failure_restores_sessions_with_backup_binary(self) -> None:
        state_a = self._write_restore_state(303, "20260417_121000")
        launched: list[tuple[Path, Path, Path | None]] = []

        def fake_launch(exe_path: Path, state_path: Path, *, build_failed_log: Path | None = None):
            launched.append((exe_path, state_path, build_failed_log))
            return SimpleNamespace(pid=7000 + len(launched))

        def fake_run_build(_repo_root: Path, log_path: Path) -> int:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("link failed", encoding="utf-8")
            return 7

        with mock.patch.object(rebuild_team_app, "run_artifact_root", return_value=self.runs_root), \
             mock.patch.object(rebuild_team_app, "find_running_instances", return_value=[303]), \
             mock.patch.object(rebuild_team_app, "close_process_gracefully", return_value=True), \
             mock.patch.object(rebuild_team_app, "run_build", side_effect=fake_run_build), \
             mock.patch.object(rebuild_team_app, "launch_instance", side_effect=fake_launch), \
             mock.patch.object(rebuild_team_app.time, "sleep", return_value=None):
            exit_code = rebuild_team_app.rebuild_and_restore(
                self.repo_root,
                launch_delay_seconds=0.0,
            )

        self.assertEqual(exit_code, 7)
        self.assertEqual(len(launched), 1)
        self.assertEqual(launched[0][0], self.build_dir / "wizard_team_app.prev.exe")
        self.assertEqual(launched[0][1], state_a)
        self.assertEqual(launched[0][2], self.build_dir / "rebuild_team_app.log")

    def test_run_build_builds_console_then_gui_targets(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, **kwargs):
            calls.append(list(args))
            return SimpleNamespace(returncode=0)

        with mock.patch.object(rebuild_team_app.subprocess, "run", side_effect=fake_run):
            exit_code = rebuild_team_app.run_build(
                self.repo_root,
                self.build_dir / "rebuild_team_app.log",
                jobs=3,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(
            calls,
            [
                ["cmake", "--build", "build", "--target", "wizard_team_app_console", "--", "-j3"],
                ["cmake", "--build", "build", "--target", "wizard_team_app", "--", "-j3"],
            ],
        )

    def test_run_build_retries_parallel_permission_failure_single_threaded(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, **kwargs):
            calls.append(list(args))
            stdout = kwargs.get("stdout")
            if len(calls) == 1:
                if stdout is not None:
                    stdout.write(
                        "fatal error C1083: Cannot open compiler generated file: "
                        "'build/obj.obj': Permission denied\n"
                    )
                return SimpleNamespace(returncode=1)
            return SimpleNamespace(returncode=0)

        with mock.patch.object(rebuild_team_app.subprocess, "run", side_effect=fake_run):
            exit_code = rebuild_team_app.run_build(
                self.repo_root,
                self.build_dir / "rebuild_team_app.log",
                jobs=4,
            )

        self.assertEqual(exit_code, 0)
        self.assertIn(["cmake", "--build", "build", "--target", "wizard_team_app_console", "--", "-j4"], calls)
        self.assertIn(["cmake", "--build", "build", "--target", "wizard_team_app_console", "--", "-j1"], calls)

    def test_summarize_build_failure_detects_disk_space_and_locked_exe(self) -> None:
        log_path = self.build_dir / "rebuild_team_app.log"
        log_path.write_text(
            "LINK : fatal error LNK1168: cannot open wizard_team_app_console.exe for writing\n"
            "wizard_core.lib : fatal error LNK1180: insufficient disk space to complete link\n",
            encoding="utf-8",
        )

        summary = rebuild_team_app.summarize_build_failure(log_path)

        self.assertIn("Probable cause: linker ran out of disk space.", summary)
        self.assertIn("Probable cause: build output executable is still running or locked.", summary)

    def test_rebuild_failure_prints_failure_summary(self) -> None:
        state_a = self._write_restore_state(303, "20260417_121000")

        def fake_run_build(_repo_root: Path, log_path: Path) -> int:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(
                "LINK : fatal error LNK1180: insufficient disk space to complete link\n",
                encoding="utf-8",
            )
            return 7

        out = io.StringIO()
        with redirect_stdout(out), \
             mock.patch.object(rebuild_team_app, "run_artifact_root", return_value=self.runs_root), \
             mock.patch.object(rebuild_team_app, "find_running_instances", return_value=[303]), \
             mock.patch.object(rebuild_team_app, "close_process_gracefully", return_value=True), \
             mock.patch.object(rebuild_team_app, "run_build", side_effect=fake_run_build), \
             mock.patch.object(rebuild_team_app, "launch_instance", return_value=SimpleNamespace(pid=7001)), \
             mock.patch.object(rebuild_team_app.time, "sleep", return_value=None):
            exit_code = rebuild_team_app.rebuild_and_restore(
                self.repo_root,
                launch_delay_seconds=0.0,
            )

        self.assertEqual(exit_code, 7)
        self.assertTrue(state_a.is_file())
        output = out.getvalue()
        self.assertIn("Build failed with exit code 7.", output)
        self.assertIn("Probable cause: linker ran out of disk space.", output)


if __name__ == "__main__":
    unittest.main()
