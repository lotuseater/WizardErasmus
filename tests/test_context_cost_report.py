from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import context_cost_report as ccr  # noqa: E402


class ContextCostReportTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="ctx_cost_"))
        (self.tmpdir / "src").mkdir()
        (self.tmpdir / "articles").mkdir()
        (self.tmpdir / "research").mkdir()
        (self.tmpdir / "tmp_data").mkdir()

        (self.tmpdir / "src" / "main.py").write_text("print('x')\n" * 5, encoding="utf-8")
        (self.tmpdir / "src" / "giant.py").write_text("x = 1\n" * 2100, encoding="utf-8")
        (self.tmpdir / "articles" / "paper.pdf").write_bytes(b"%PDF-1.4")
        (self.tmpdir / "research" / "notes.rtf").write_text("{\\rtf1}", encoding="utf-8")
        (self.tmpdir / "tmp_data" / "scratch.txt").write_text("hello\n", encoding="utf-8")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_build_report_finds_large_files_and_noise(self):
        tracked = [
            self.tmpdir / "src" / "main.py",
            self.tmpdir / "src" / "giant.py",
            self.tmpdir / "articles" / "paper.pdf",
            self.tmpdir / "research" / "notes.rtf",
            self.tmpdir / "tmp_data" / "scratch.txt",
        ]
        report = ccr.build_report(self.tmpdir, tracked=tracked, top_n=10, mode="tracked")
        self.assertEqual(report["file_count"], 5)
        self.assertEqual(report["files_over_hard_threshold"], 1)
        self.assertEqual(report["top_by_lines"][0]["path"], "src/giant.py")
        noise_paths = {row["path"] for row in report["noise_candidates"]}
        self.assertIn("articles/paper.pdf", noise_paths)
        self.assertIn("research/notes.rtf", noise_paths)

    def test_render_markdown_mentions_sections(self):
        tracked = [self.tmpdir / "src" / "main.py"]
        report = ccr.build_report(self.tmpdir, tracked=tracked, top_n=5, mode="tracked")
        rendered = ccr.render_markdown(report)
        self.assertIn("# Context Cost Report", rendered)
        self.assertIn("## Top By Lines", rendered)
        self.assertIn("- mode: `tracked`", rendered)

    def test_compare_reports_renders_deltas(self):
        before = ccr.build_report(
            self.tmpdir,
            tracked=[self.tmpdir / "src" / "main.py", self.tmpdir / "src" / "giant.py"],
            top_n=5,
            mode="tracked",
        )
        after = ccr.build_report(
            self.tmpdir,
            tracked=[self.tmpdir / "src" / "main.py"],
            top_n=5,
            mode="effective",
        )
        compare = ccr.compare_reports(before, after)
        rendered = ccr.render_compare_markdown(compare)
        self.assertEqual(compare["delta"]["files_over_hard_threshold"], -1)
        self.assertIn("# Context Cost Comparison", rendered)
        self.assertIn("| `file_count` |", rendered)


if __name__ == "__main__":
    unittest.main()
