from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import codex_workflow_audit  # noqa: E402
import tool_cache  # noqa: E402
import wizard_db  # noqa: E402


class CodexWorkflowAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wiz_audit_"))
        self.history_path = self.tmp / "history.jsonl"
        self.sessions_dir = self.tmp / "sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.tmp / "wizard.db"
        os.environ["WIZARD_DB"] = str(self.db_path)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)
        os.environ.pop("WIZARD_DB", None)

    def _write_history(self, prompts: list[str]) -> None:
        with self.history_path.open("w", encoding="utf-8") as handle:
            for idx, prompt in enumerate(prompts):
                handle.write(json.dumps({"session_id": str(idx), "text": prompt}) + "\n")

    def _write_session(self, name: str, messages: list[dict[str, str]]) -> None:
        path = self.sessions_dir / name
        with path.open("w", encoding="utf-8") as handle:
            for item in messages:
                handle.write(json.dumps(item) + "\n")

    def test_codex_history_report_counts_prompt_families_and_hot_hints(self):
        self._write_history([
            "go on please",
            "commit and push please",
            r"please inspect C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\src\mcp\wizard_db.py",
            r"MagicHat runtime failed and the GUI screenshot is wrong",
        ])
        self._write_session("one.jsonl", [
            {"type": "event_msg", "payload": {"type": "user_message", "message": "please read src/mcp/wizard_db.py and run git status"}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]}},
        ])
        report = codex_workflow_audit.codex_history_report(
            history_path=str(self.history_path),
            sessions_dir=str(self.sessions_dir),
            session_sample_limit=5,
            top_n=5,
        )
        self.assertEqual(report["history_entries"], 4)
        self.assertGreaterEqual(report["prompt_family_counts"]["continue_prompts"], 1)
        self.assertGreaterEqual(report["prompt_family_counts"]["commit_push"], 1)
        self.assertEqual(report["sampled_session_files"], 1)
        hot_commands = {row["command"] for row in report["top_hot_commands"]}
        self.assertIn("git status", hot_commands)

    def test_memory_hygiene_report_combines_db_and_index(self):
        wizard_db.init_db(str(self.db_path))
        wizard_db.save_memory(
            memory_type="semantic",
            title="Alpha",
            content="Useful durable memory content",
            db_path=str(self.db_path),
        )
        wizard_db.save_memory(
            memory_type="episodic",
            title="Beta",
            content="A one-off failure memory",
            db_path=str(self.db_path),
        )
        memory_dir = self.tmp / "memory"
        memory_dir.mkdir(parents=True, exist_ok=True)
        (memory_dir / "alpha.md").write_text("alpha\n", encoding="utf-8")
        (memory_dir / "orphan.md").write_text("orphan\n", encoding="utf-8")
        index = memory_dir / "MEMORY.md"
        index.write_text("- [Alpha](alpha.md)\n- [Missing](missing.md)\n", encoding="utf-8")

        report = codex_workflow_audit.memory_hygiene_report(
            db_path=str(self.db_path),
            index_path=str(index),
        )
        self.assertEqual(report["total_memories"], 2)
        self.assertEqual(report["episodic_memories"], 1)
        self.assertIn("missing.md", report["sync_memory_index"]["missing_files"])
        self.assertIn("orphan.md", report["sync_memory_index"]["orphan_files"])

    def test_cache_hotspots_uses_cache_stats_and_miss_reasons(self):
        key = tool_cache.canonical_key("Read", {"file_path": str(self.tmp / "x.txt")})
        tool_cache.put(key, "Read", '{"file_path":"x.txt"}', "hello", file_deps=None)
        tool_cache.record_miss_reason("Bash", "disabled_for_tool", tag="size_gate")
        report = codex_workflow_audit.cache_hotspots(since_days=30, include_test=True)
        self.assertIn("stats", report)
        self.assertIn("miss_reasons", report)
        self.assertIn("by_reason", report["miss_reasons"])


if __name__ == "__main__":
    unittest.main()
