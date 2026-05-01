from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import wizard_server_lifecycle as lifecycle  # noqa: E402


class WizardServerLifecycleTest(unittest.TestCase):
    def test_filters_only_this_repo_bridge_process(self) -> None:
        repo_root = Path("C:/repo/Wizard_Erasmus")
        processes = [
            lifecycle.WizardProcess(
                pid=11,
                executable_path=repo_root / "build" / "wizard_erasmus.exe",
                command_line="",
            ),
            lifecycle.WizardProcess(
                pid=12,
                executable_path=Path("C:/other/build/wizard_erasmus.exe"),
                command_line="",
            ),
        ]

        with mock.patch.object(lifecycle, "query_wizard_processes", return_value=processes):
            self.assertEqual([p.pid for p in lifecycle.repo_bridge_processes(repo_root)], [11])

    def test_stop_terminates_matching_process_tree(self) -> None:
        repo_root = Path("C:/repo/Wizard_Erasmus")
        process = lifecycle.WizardProcess(
            pid=42,
            executable_path=repo_root / "build" / "wizard_erasmus.exe",
            command_line="",
        )

        with mock.patch.object(lifecycle, "query_wizard_processes", return_value=[process]), \
             mock.patch.object(lifecycle, "terminate_process_tree", return_value=0) as terminate:
            result = lifecycle.stop_bridge(repo_root, quiet=True)

        self.assertEqual(result, 0)
        terminate.assert_called_once_with(42, dry_run=False)

    def test_start_uses_bridge_only_server_command(self) -> None:
        repo_root = Path("C:/repo/Wizard_Erasmus")
        popen_calls: list[list[str]] = []

        def fake_is_file(path: Path) -> bool:
            return path.name in {"wizard_erasmus.exe", "default.yaml"}

        def fake_popen(args, **_kwargs):
            popen_calls.append(list(args))
            return mock.Mock()

        with mock.patch.object(lifecycle, "query_wizard_processes", return_value=[]), \
             mock.patch.object(Path, "is_file", fake_is_file), \
             mock.patch.object(lifecycle.subprocess, "Popen", side_effect=fake_popen):
            result = lifecycle.start_bridge(repo_root, quiet=True)

        self.assertEqual(result, 0)
        self.assertEqual(
            popen_calls,
            [
                [
                    str(repo_root / "build" / "wizard_erasmus.exe"),
                    "--server-only",
                    "--config",
                    str(repo_root / "config" / "default.yaml"),
                ]
            ],
        )

    def test_start_is_idempotent_when_bridge_already_running(self) -> None:
        repo_root = Path("C:/repo/Wizard_Erasmus")
        process = lifecycle.WizardProcess(
            pid=77,
            executable_path=repo_root / "build" / "wizard_erasmus.exe",
            command_line="",
        )

        with mock.patch.object(lifecycle, "query_wizard_processes", return_value=[process]), \
             mock.patch.object(lifecycle.subprocess, "Popen") as popen:
            result = lifecycle.start_bridge(repo_root, quiet=True)

        self.assertEqual(result, 0)
        popen.assert_not_called()

    def test_process_query_handles_single_json_object(self) -> None:
        completed = subprocess.CompletedProcess(
            ["powershell"],
            0,
            stdout='{"ProcessId":9,"ExecutablePath":"C:/repo/build/wizard_erasmus.exe","CommandLine":"cmd"}',
        )

        with mock.patch.object(lifecycle.subprocess, "run", return_value=completed):
            processes = lifecycle.query_wizard_processes()

        self.assertEqual(processes, [lifecycle.WizardProcess(9, Path("C:/repo/build/wizard_erasmus.exe"), "cmd")])


if __name__ == "__main__":
    unittest.main()
