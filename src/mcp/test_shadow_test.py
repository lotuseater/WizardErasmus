"""Tests for scripts/shadow_test.py shadow validation runner."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SCRIPT = _PROJECT_ROOT / "scripts" / "shadow_test.py"

sys.path.insert(0, str(_SCRIPT.parent))
import shadow_test as st


_SAMPLE_CANDIDATE = {
    "pattern_id": "test_shadow_bash",
    "pattern": ["Bash", "Bash", "Bash"],
    "frequency": 63,
    "avg_success_rate": 1.0,
    "avg_token_cost": 1336.6,
    "score": 84206.0,
}


class FlattenTests(unittest.TestCase):
    def test_flat_dict(self):
        result = st._flatten({"a": 1, "b": 2})
        self.assertEqual(result, {"a": 1, "b": 2})

    def test_nested_dict(self):
        result = st._flatten({"a": {"b": 1}})
        self.assertEqual(result, {"a.b": 1})

    def test_list_values(self):
        result = st._flatten({"a": [10, 20]})
        self.assertEqual(result, {"a[0]": 10, "a[1]": 20})

    def test_deep_nesting(self):
        result = st._flatten({"a": {"b": {"c": 42}}})
        self.assertEqual(result, {"a.b.c": 42})

    def test_empty_dict(self):
        result = st._flatten({})
        self.assertEqual(result, {})


class CompareTests(unittest.TestCase):
    def test_identical_dicts_perfect_match(self):
        a = {"x": 1, "y": "hello"}
        result = st.compare(a, a.copy())
        self.assertEqual(result.match_rate, 1.0)
        self.assertEqual(result.verdict, "pass")
        self.assertEqual(len(result.mismatches), 0)

    def test_completely_different_dicts(self):
        a = {"x": 1}
        b = {"y": 2}
        result = st.compare(a, b)
        self.assertEqual(result.match_rate, 0.0)
        self.assertEqual(result.verdict, "fail")

    def test_partial_match(self):
        a = {"x": 1, "y": 2, "z": 3, "w": 4}
        b = {"x": 1, "y": 2, "z": 99, "w": 99}
        result = st.compare(a, b)
        self.assertAlmostEqual(result.match_rate, 0.5, delta=0.01)
        self.assertEqual(result.verdict, "fail")

    def test_high_partial_match(self):
        a = {"a": 1, "b": 2, "c": 3, "d": 4}
        b = {"a": 1, "b": 2, "c": 3, "d": 99}
        result = st.compare(a, b)
        self.assertEqual(result.match_rate, 0.75)
        self.assertEqual(result.verdict, "partial")

    def test_nested_comparison(self):
        a = {"outer": {"inner": 1}}
        b = {"outer": {"inner": 1}}
        result = st.compare(a, b)
        self.assertEqual(result.match_rate, 1.0)

    def test_mismatches_recorded(self):
        a = {"x": 1, "y": "a"}
        b = {"x": 1, "y": "b"}
        result = st.compare(a, b)
        self.assertEqual(len(result.mismatches), 1)
        self.assertEqual(result.mismatches[0]["field"], "y")


class RunAutomatedTests(unittest.TestCase):
    def test_returns_expected_structure(self):
        result = st.run_automated(_SAMPLE_CANDIDATE)
        self.assertEqual(result["pattern_id"], "test_shadow_bash")
        self.assertEqual(len(result["steps"]), 3)
        self.assertTrue(result["success"])
        self.assertEqual(result["step_count"], 3)

    def test_each_step_has_tool(self):
        result = st.run_automated(_SAMPLE_CANDIDATE)
        for step in result["steps"]:
            self.assertIn("tool", step)
            self.assertIn("status", step)

    def test_extract_pattern_id_from_candidate(self):
        pid = st._extract_pattern_id(_SAMPLE_CANDIDATE)
        self.assertEqual(pid, "test_shadow_bash")

    def test_extract_pattern_id_generated(self):
        raw = {"pattern": ["Bash", "Read"], "frequency": 5}
        pid = st._extract_pattern_id(raw)
        self.assertIn("bash", pid)
        self.assertIn("read", pid)


class ShadowRunTests(unittest.TestCase):
    def test_self_reference_perfect(self):
        result = st.shadow_run(_SAMPLE_CANDIDATE)
        self.assertGreater(result.match_rate, 0.8)
        self.assertEqual(result.pattern_id, "test_shadow_bash")

    def test_with_reference(self):
        ref = {"pattern_id": "test_shadow_bash", "steps": [], "success": False}
        result = st.shadow_run(_SAMPLE_CANDIDATE, reference=ref)
        self.assertLess(result.match_rate, 1.0)
        self.assertGreater(len(result.mismatches), 0)


class SaveAndLoadTests(unittest.TestCase):
    def setUp(self):
        self._orig_shadow_dir = st._SHADOW_DIR
        self._tmp = tempfile.mkdtemp(prefix="shadow_test_")
        st._SHADOW_DIR = Path(self._tmp)

    def tearDown(self):
        st._SHADOW_DIR = self._orig_shadow_dir
        for f in Path(self._tmp).iterdir():
            f.unlink()
        os.rmdir(self._tmp)

    def test_save_creates_file(self):
        result = st.shadow_run(_SAMPLE_CANDIDATE)
        path = st.save_result(result)
        self.assertTrue(path.exists())
        with open(path) as f:
            data = json.load(f)
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["pattern_id"], "test_shadow_bash")

    def test_save_appends(self):
        r1 = st.shadow_run(_SAMPLE_CANDIDATE)
        st.save_result(r1)
        r2 = st.shadow_run(_SAMPLE_CANDIDATE)
        path = st.save_result(r2)
        with open(path) as f:
            data = json.load(f)
        self.assertEqual(len(data), 2)

    def test_load_all_results(self):
        r1 = st.shadow_run(_SAMPLE_CANDIDATE)
        st.save_result(r1)
        all_results = st.load_all_results()
        self.assertIn("test_shadow_bash", all_results)

    def test_summary_report(self):
        r1 = st.shadow_run(_SAMPLE_CANDIDATE)
        st.save_result(r1)
        report = st.summary_report()
        self.assertIn("test_shadow_bash", report)
        self.assertIn("Shadow Test Results", report)

    def test_summary_report_empty(self):
        report = st.summary_report()
        self.assertIn("No shadow test results", report)


class CLITests(unittest.TestCase):
    def test_report_flag(self):
        result = subprocess.run(
            [sys.executable, str(_SCRIPT), "--report"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_candidate_run(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(_SAMPLE_CANDIDATE, f)
            f.flush()
            path = f.name
        try:
            result = subprocess.run(
                [sys.executable, str(_SCRIPT), path, "--no-save"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Match rate", result.stdout)
            self.assertIn("Verdict", result.stdout)
        finally:
            os.unlink(path)

    def test_with_reference_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(_SAMPLE_CANDIDATE, f)
            f.flush()
            cand_path = f.name

        ref = {"pattern_id": "test_shadow_bash", "steps": [], "custom": True}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(ref, f)
            f.flush()
            ref_path = f.name

        try:
            result = subprocess.run(
                [sys.executable, str(_SCRIPT), cand_path,
                 "--reference", ref_path, "--no-save"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Mismatches", result.stdout)
        finally:
            os.unlink(cand_path)
            os.unlink(ref_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
