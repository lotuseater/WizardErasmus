"""Tests for scripts/generate_tool.py template generator."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SCRIPT = _PROJECT_ROOT / "scripts" / "generate_tool.py"
_CANDIDATES = _PROJECT_ROOT / "data" / "promotion_candidates" / "candidates_2026-04-14.json"

sys.path.insert(0, str(_SCRIPT.parent.parent / "scripts"))
import generate_tool as gt


_SAMPLE_CANDIDATE = {
    "pattern_id": "test_triple_bash",
    "name": "triple_bash_workflow",
    "description": "Three sequential bash commands",
    "output_type": "script",
    "pattern": ["Bash", "Bash", "Bash"],
    "frequency": 63,
    "avg_success_rate": 1.0,
    "avg_token_cost": 1336.6,
    "score": 84206.0,
    "parameters": {},
}

_RAW_CANDIDATE = {
    "pattern": ["Bash", "Bash", "Bash"],
    "frequency": 63,
    "avg_success_rate": 1.0,
    "avg_token_cost": 1336.6,
    "score": 84206.0,
    "length": 3,
}


class EnrichCandidateTests(unittest.TestCase):
    def test_enrich_adds_missing_fields(self):
        enriched = gt._enrich_candidate(_RAW_CANDIDATE)
        self.assertIn("pattern_id", enriched)
        self.assertIn("name", enriched)
        self.assertIn("description", enriched)
        self.assertIn("output_type", enriched)

    def test_enrich_preserves_existing_fields(self):
        enriched = gt._enrich_candidate(_SAMPLE_CANDIDATE)
        self.assertEqual(enriched["pattern_id"], "test_triple_bash")
        self.assertEqual(enriched["name"], "triple_bash_workflow")

    def test_enrich_defaults_output_type_to_script(self):
        enriched = gt._enrich_candidate(_RAW_CANDIDATE)
        self.assertEqual(enriched["output_type"], "script")


class GenerateSkillTests(unittest.TestCase):
    def test_skill_has_frontmatter(self):
        content = gt.generate_skill(_SAMPLE_CANDIDATE)
        self.assertIn("---", content)
        self.assertIn("name:", content)
        self.assertIn("description:", content)

    def test_skill_contains_pattern(self):
        content = gt.generate_skill(_SAMPLE_CANDIDATE)
        self.assertIn("Bash -> Bash -> Bash", content)

    def test_skill_contains_frequency(self):
        content = gt.generate_skill(_SAMPLE_CANDIDATE)
        self.assertIn("63", content)

    def test_skill_is_valid_markdown(self):
        content = gt.generate_skill(_SAMPLE_CANDIDATE)
        self.assertIn("# triple_bash_workflow", content)


class GenerateHookTests(unittest.TestCase):
    def test_hook_is_valid_python(self):
        content = gt.generate_hook(_SAMPLE_CANDIDATE)
        ast.parse(content)

    def test_hook_has_main(self):
        content = gt.generate_hook(_SAMPLE_CANDIDATE)
        self.assertIn("def main()", content)

    def test_hook_references_tool(self):
        content = gt.generate_hook(_SAMPLE_CANDIDATE)
        self.assertIn("Bash", content)

    def test_hook_is_failopen(self):
        content = gt.generate_hook(_SAMPLE_CANDIDATE)
        self.assertIn("except Exception", content)

    def test_hook_reads_stdin(self):
        content = gt.generate_hook(_SAMPLE_CANDIDATE)
        self.assertIn("json.load(sys.stdin)", content)


class GenerateScriptTests(unittest.TestCase):
    def test_script_is_valid_python(self):
        content = gt.generate_script(_SAMPLE_CANDIDATE)
        ast.parse(content)

    def test_script_has_main(self):
        content = gt.generate_script(_SAMPLE_CANDIDATE)
        self.assertIn("def main()", content)

    def test_script_has_run(self):
        content = gt.generate_script(_SAMPLE_CANDIDATE)
        self.assertIn("def run(", content)

    def test_script_has_argparse(self):
        content = gt.generate_script(_SAMPLE_CANDIDATE)
        self.assertIn("argparse", content)

    def test_script_embeds_pattern(self):
        content = gt.generate_script(_SAMPLE_CANDIDATE)
        self.assertIn('"Bash"', content)


class GenerateFunctionTests(unittest.TestCase):
    def test_generate_respects_override_type(self):
        filename, content = gt.generate(_SAMPLE_CANDIDATE, output_type="hook")
        self.assertTrue(filename.endswith(".py"))
        self.assertIn("def main()", content)

    def test_generate_skill_extension(self):
        filename, content = gt.generate(_SAMPLE_CANDIDATE, output_type="skill")
        self.assertTrue(filename.endswith(".md"))

    def test_generate_script_default(self):
        filename, content = gt.generate(_RAW_CANDIDATE)
        self.assertTrue(filename.endswith(".py"))

    def test_generate_invalid_type_raises(self):
        with self.assertRaises(ValueError):
            gt.generate(_SAMPLE_CANDIDATE, output_type="invalid")


class LoadCandidatesTests(unittest.TestCase):
    def test_load_wrapped_format(self):
        if not _CANDIDATES.exists():
            self.skipTest("Candidates file not present")
        candidates = gt.load_candidates(str(_CANDIDATES))
        self.assertIsInstance(candidates, list)
        self.assertGreater(len(candidates), 0)
        self.assertIn("pattern", candidates[0])

    def test_load_bare_list(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump([_SAMPLE_CANDIDATE], f)
            f.flush()
            path = f.name
        try:
            candidates = gt.load_candidates(path)
            self.assertEqual(len(candidates), 1)
        finally:
            os.unlink(path)

    def test_load_single_candidate(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(_SAMPLE_CANDIDATE, f)
            f.flush()
            path = f.name
        try:
            candidates = gt.load_candidates(path)
            self.assertEqual(len(candidates), 1)
        finally:
            os.unlink(path)


class CLIDryRunTests(unittest.TestCase):
    def test_dry_run_prints_output(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(_SAMPLE_CANDIDATE, f)
            f.flush()
            path = f.name
        try:
            result = subprocess.run(
                [sys.executable, str(_SCRIPT), path, "--dry-run", "--type", "hook"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("def main()", result.stdout)
        finally:
            os.unlink(path)

    def test_dry_run_skill(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(_SAMPLE_CANDIDATE, f)
            f.flush()
            path = f.name
        try:
            result = subprocess.run(
                [sys.executable, str(_SCRIPT), path, "--dry-run", "--type", "skill"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("---", result.stdout)
            self.assertIn("name:", result.stdout)
        finally:
            os.unlink(path)

    def test_generate_to_output_dir(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(_SAMPLE_CANDIDATE, f)
            f.flush()
            path = f.name
        out_dir = tempfile.mkdtemp(prefix="gen_tool_test_")
        try:
            result = subprocess.run(
                [sys.executable, str(_SCRIPT), path, "--output-dir", out_dir, "--type", "script"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            generated = list(Path(out_dir).glob("*.py"))
            self.assertEqual(len(generated), 1)
            ast.parse(generated[0].read_text())
        finally:
            os.unlink(path)
            for f in Path(out_dir).iterdir():
                f.unlink()
            os.rmdir(out_dir)


if __name__ == "__main__":
    unittest.main(verbosity=2)
