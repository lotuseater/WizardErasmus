from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import safe_cmake_build  # noqa: E402


class SafeCMakeBuildTest(unittest.TestCase):
    def test_python_only_changes_do_not_request_cpp_build(self) -> None:
        self.assertEqual(
            safe_cmake_build.infer_targets(["ai_wrappers/idle_watch_loop.py"]),
            [],
        )

    def test_codex_resume_shim_change_builds_only_shim(self) -> None:
        self.assertEqual(
            safe_cmake_build.infer_targets(["src/tools/codex_resume_shim.cpp"]),
            ["codex_resume_shim"],
        )

    def test_cmake_change_uses_explicit_broad_target_set(self) -> None:
        self.assertEqual(
            safe_cmake_build.infer_targets(["CMakeLists.txt"]),
            [
                "wizard_erasmus",
                "wizard_tests",
                "wizard_team_app_console",
                "wizard_team_app",
                "codex_resume_shim",
            ],
        )

    def test_transient_parallel_failure_detection(self) -> None:
        self.assertTrue(
            safe_cmake_build.is_transient_parallel_failure(
                "fatal error C1083: Cannot open compiler generated file: "
                "'build/foo.obj': Permission denied"
            )
        )

    def test_changed_files_preserves_first_character_of_modified_paths(self) -> None:
        status = " M CMakeLists.txt\n?? src/tools/codex_resume_shim.cpp\n"

        completed = subprocess.CompletedProcess(
            ["git", "status"],
            0,
            stdout=status,
        )
        with mock.patch.object(safe_cmake_build.subprocess, "run", return_value=completed):
            self.assertEqual(
                safe_cmake_build.changed_files(),
                ["CMakeLists.txt", "src/tools/codex_resume_shim.cpp"],
            )

    def test_build_target_retries_transient_parallel_failure_single_threaded(self) -> None:
        calls: list[list[str]] = []

        def fake_run_capture(args: list[str], **_kwargs) -> subprocess.CompletedProcess[str]:
            calls.append(list(args))
            if len(calls) == 1:
                return subprocess.CompletedProcess(
                    args,
                    1,
                    stdout="Cannot open compiler generated file: Permission denied\n",
                )
            return subprocess.CompletedProcess(args, 0, stdout="")

        with mock.patch.object(safe_cmake_build, "run_capture", side_effect=fake_run_capture):
            result = safe_cmake_build.build_target("codex_resume_shim", jobs=4)

        self.assertEqual(result, 0)
        self.assertEqual(
            calls,
            [
                ["cmake", "--build", "build", "--target", "codex_resume_shim", "--", "-j4"],
                ["cmake", "--build", "build", "--target", "codex_resume_shim", "--", "-j1"],
            ],
        )

    def test_main_skips_build_when_only_python_changed(self) -> None:
        with mock.patch.object(safe_cmake_build, "changed_files", return_value=["ai_wrappers/idle_watch_loop.py"]), \
             mock.patch.object(safe_cmake_build, "ensure_configured") as ensure_configured, \
             mock.patch.object(safe_cmake_build, "build_target") as build_target:
            result = safe_cmake_build.main([])

        self.assertEqual(result, 0)
        ensure_configured.assert_not_called()
        build_target.assert_not_called()

    def test_dry_run_does_not_configure_or_build(self) -> None:
        with mock.patch.object(safe_cmake_build, "changed_files", return_value=["CMakeLists.txt"]), \
             mock.patch.object(safe_cmake_build, "ensure_configured") as ensure_configured, \
             mock.patch.object(safe_cmake_build, "build_target") as build_target:
            result = safe_cmake_build.main(["--show-plan", "--dry-run"])

        self.assertEqual(result, 0)
        ensure_configured.assert_not_called()
        build_target.assert_not_called()


if __name__ == "__main__":
    unittest.main()
