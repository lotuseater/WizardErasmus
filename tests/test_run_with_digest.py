from __future__ import annotations

import json
import io
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_with_digest  # noqa: E402


class RunWithDigestTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="run_digest_"))

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_summarize_log_keeps_late_failure_signals(self):
        log_path = self.tmpdir / "long.log"
        log_path.write_text(
            "\n".join(
                ["starting verification"]
                + [f"neutral progress line {i}" for i in range(80)]
                + [
                    "FAILED tests/parser/test_tail.py::test_tail - AssertionError: bad token",
                    "error: unexpected token in src/parser.py",
                ]
            ),
            encoding="utf-8",
        )

        summary = run_with_digest.summarize_log(log_path)

        self.assertEqual(summary["line_count"], 83)
        self.assertEqual(summary["signal_counts"]["errors"], 2)
        self.assertEqual(summary["signal_counts"]["failures"], 1)
        self.assertTrue(any("test_tail.py" in line for line in summary["signals"]))
        self.assertIn("src/parser.py", summary["files"])
        self.assertEqual(len(summary["sha256"]), 64)

    def test_run_with_digest_writes_logs_and_returns_compact_result(self):
        result = run_with_digest.run_with_digest(
            [
                sys.executable,
                "-c",
                "import sys; print('ok'); print('error: bad tail in src/app.py', file=sys.stderr); sys.exit(3)",
            ],
            cwd=str(self.tmpdir),
            output_root=self.tmpdir / "digests",
            label="unit",
            timeout_seconds=20,
        )

        self.assertEqual(result["return_code"], 3)
        self.assertFalse(result["timed_out"])
        self.assertTrue(Path(result["stdout"]["path"]).is_file())
        self.assertTrue(Path(result["stderr"]["path"]).is_file())
        self.assertEqual(result["stdout"]["head"], ["ok"])
        self.assertEqual(result["stderr"]["signal_counts"]["errors"], 1)
        self.assertIn("src/app.py", result["stderr"]["files"])
        self.assertTrue(Path(result["digest_path"]).is_file())
        saved = json.loads(Path(result["digest_path"]).read_text(encoding="utf-8"))
        self.assertEqual(saved["return_code"], 3)

    def test_main_prints_json_without_propagating_failure_by_default(self):
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            rc = run_with_digest.main(
                [
                    "--label", "cli",
                    "--output-root", str(self.tmpdir / "cli-digests"),
                    "--",
                    sys.executable,
                    "-c",
                    "import sys; print('failed test in tests/test_cli.py', file=sys.stderr); sys.exit(5)",
                ]
            )

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["return_code"], 5)
        self.assertIn("tests/test_cli.py", payload["stderr"]["files"])

    def test_missing_command_still_returns_digest(self):
        result = run_with_digest.run_with_digest(
            ["definitely_missing_wizard_command_7bb2e1"],
            cwd=str(self.tmpdir),
            output_root=self.tmpdir / "digests",
            label="missing",
            timeout_seconds=5,
        )

        self.assertEqual(result["status"], "spawn_error")
        self.assertIn("FileNotFoundError", result["spawn_error"])
        self.assertTrue(Path(result["stderr"]["path"]).is_file())
        self.assertTrue(result["stderr"]["signals"])

    def test_pass_signal_matching_does_not_count_token_look_or_smoke(self):
        log_path = self.tmpdir / "signals.log"
        log_path.write_text(
            "\n".join(
                [
                    "token refresh still pending",
                    "look at src/auth/token_refresh.py",
                    "smoke fixture prepared",
                    "ok",
                    "pass: parser smoke",
                ]
            ),
            encoding="utf-8",
        )

        summary = run_with_digest.summarize_log(log_path)

        self.assertEqual(summary["signal_counts"]["passes"], 2)
        self.assertIn("ok", summary["signals"])
        self.assertIn("pass: parser smoke", summary["signals"])
        self.assertNotIn("token refresh still pending", summary["signals"])
        self.assertNotIn("look at src/auth/token_refresh.py", summary["signals"])
        self.assertNotIn("smoke fixture prepared", summary["signals"])

    def test_summarize_log_caps_file_mentions_across_lines(self):
        log_path = self.tmpdir / "many_files.log"
        log_path.write_text(
            "\n".join(f"error in src/module_{index}.py" for index in range(20)),
            encoding="utf-8",
        )

        summary = run_with_digest.summarize_log(log_path, max_files=8)

        self.assertEqual(len(summary["files"]), 8)
        self.assertEqual(summary["files"][-1], "src/module_7.py")

    def test_summarize_log_does_not_count_zero_result_statuses_as_failures(self):
        log_path = self.tmpdir / "green_status.log"
        log_path.write_text(
            "\n".join(
                ["pytest summary"]
                + [f"neutral progress line {i}" for i in range(20)]
                + [
                    "100 passed, 0 failed, 0 errors, 0 warnings in 12.34s",
                    "Build succeeded with no errors and no warnings",
                ]
            ),
            encoding="utf-8",
        )

        summary = run_with_digest.summarize_log(log_path)

        self.assertEqual(summary["signal_counts"]["failures"], 0)
        self.assertEqual(summary["signal_counts"]["errors"], 0)
        self.assertEqual(summary["signal_counts"]["warnings"], 0)
        self.assertGreaterEqual(summary["signal_counts"]["passes"], 1)

    def test_summarize_log_counts_nonzero_category_only(self):
        log_path = self.tmpdir / "mixed_status.log"
        log_path.write_text(
            "\n".join(
                ["pytest summary"]
                + [f"neutral progress line {i}" for i in range(20)]
                + ["1 failed, 0 errors, 0 warnings in 1.23s"]
            ),
            encoding="utf-8",
        )

        summary = run_with_digest.summarize_log(log_path)

        self.assertEqual(summary["signal_counts"]["failures"], 1)
        self.assertEqual(summary["signal_counts"]["errors"], 0)
        self.assertEqual(summary["signal_counts"]["warnings"], 0)

    def test_timeout_kills_child_process_tree(self):
        marker = self.tmpdir / "child_survived.txt"
        child_code = (
            "import pathlib, time; "
            "time.sleep(2); "
            f"pathlib.Path({str(marker)!r}).write_text('alive', encoding='utf-8')"
        )
        parent_code = (
            "import subprocess, sys, time; "
            f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
            "time.sleep(30)"
        )

        result = run_with_digest.run_with_digest(
            [sys.executable, "-c", parent_code],
            cwd=str(self.tmpdir),
            output_root=self.tmpdir / "digests",
            label="timeout-tree",
            timeout_seconds=0.5,
        )
        time.sleep(2.5)

        self.assertEqual(result["status"], "timeout")
        self.assertTrue(result["timed_out"])
        self.assertFalse(marker.exists(), "timeout cleanup left a child process running")


if __name__ == "__main__":
    unittest.main()
