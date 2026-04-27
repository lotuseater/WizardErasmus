from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import benchmark_codex_token_usage as bench  # noqa: E402


class BenchmarkCodexTokenUsageTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="bench_codex_"))
        self.scenario = self.tmpdir / "scenario.md"
        self.scenario.write_text("Read-only benchmark prompt", encoding="utf-8")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_parse_jsonl_events_extracts_usage(self):
        stdout = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "thread-1"}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Done"}}),
            json.dumps({"type": "turn.completed", "usage": {"inputTokens": 100, "cachedInputTokens": 50, "outputTokens": 25}}),
        ])
        thread_id, message, usage = bench.parse_jsonl_events(stdout)
        self.assertEqual(thread_id, "thread-1")
        self.assertEqual(message, "Done")
        self.assertEqual(usage["inputTokens"], 100)

    def test_run_benchmark_captures_result(self):
        fake_stdout = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "thread-live"}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Summary"}}),
            json.dumps({"type": "turn.completed", "usage": {"inputTokens": 120, "cachedInputTokens": 80, "outputTokens": 20}}),
        ])
        with patch.object(bench.subprocess, "run") as mock_run:
            mock_run.side_effect = [
                SimpleNamespace(returncode=0, stdout=fake_stdout, stderr=""),
                SimpleNamespace(returncode=0, stdout="deadbeef\n", stderr=""),
                SimpleNamespace(returncode=0, stdout="", stderr=""),
            ]
            result = bench.run_benchmark(
                label="before_refactor",
                scenario_path=self.scenario,
                codex_command="codex",
                timeout_seconds=30,
                repo_root=ROOT,
                permission_mode="full_permissions",
                content_scope="narrow_engineering",
            )
        self.assertEqual(result["thread_id"], "thread-live")
        self.assertEqual(result["permission_mode"], "full_permissions")
        self.assertEqual(result["content_scope"], "narrow_engineering")
        self.assertEqual(result["sandbox_mode"], "danger-full-access")
        self.assertEqual(result["approval_policy"], "never")
        self.assertEqual(result["token_usage"]["input_tokens"], 120)
        self.assertEqual(result["token_usage"]["cached_input_tokens"], 80)
        self.assertEqual(result["token_usage"]["uncached_input_tokens"], 40)
        self.assertEqual(result["token_usage"]["output_tokens"], 20)
        self.assertEqual(result["token_usage"]["total_observed_tokens"], 140)

    def test_compare_rendering(self):
        report = bench.compare_results(
            {"label": "before", "benchmark_valid": True, "policy_interference_detected": False, "permission_mode": "full_permissions", "content_scope": "narrow_engineering", "scenario_sha256": "same", "token_usage": {"input_tokens": 200, "cached_input_tokens": 100, "uncached_input_tokens": 100, "output_tokens": 50, "total_observed_tokens": 250, "total_known_tokens": 350}},
            {"label": "after", "benchmark_valid": True, "policy_interference_detected": True, "permission_mode": "guarded", "content_scope": "wide", "scenario_sha256": "same", "token_usage": {"input_tokens": 150, "cached_input_tokens": 120, "uncached_input_tokens": 30, "output_tokens": 40, "total_observed_tokens": 190, "total_known_tokens": 310}},
        )
        rendered = bench.render_compare_markdown(report)
        self.assertIn("# Live Codex Token Benchmark Comparison", rendered)
        self.assertIn("| `input_tokens` | 200 | 150 | -50 |", rendered)
        self.assertIn("| `total_observed_tokens` | 250 | 190 | -60 |", rendered)
        self.assertIn("- after policy interference: `True`", rendered)
        self.assertIn("- same scenario sha256: `True`", rendered)
        self.assertIn("- before content scope: `narrow_engineering`", rendered)

    def test_detect_policy_interference(self):
        detected, signals = bench.detect_policy_interference(
            "ERROR rejected: blocked by policy\n[wizard-codex] hook block"
        )
        self.assertTrue(detected)
        self.assertTrue(signals)

    def test_classify_policy_interference_splits_stop_hook_and_command_policy(self):
        classified = bench.classify_policy_interference(
            "ERROR rejected: blocked by policy\n[wizard-codex] hook block\nstop blocked"
        )
        self.assertTrue(classified["policy_interference_detected"])
        self.assertTrue(classified["command_policy_interference_detected"])
        self.assertTrue(classified["stop_hook_interference_detected"])
        self.assertEqual(classified["policy_interference_reasons"], ["command_policy", "stop_hook"])


if __name__ == "__main__":
    unittest.main()
