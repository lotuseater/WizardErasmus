from __future__ import annotations

import argparse
import importlib.util
import shutil
import unittest
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "wizard_tool_rollout.py"
SPEC = importlib.util.spec_from_file_location("wizard_tool_rollout", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
wizard_tool_rollout = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wizard_tool_rollout)


def _write_skill(skill_dir: Path, *, include_agents: bool = False, stale_agents: bool = False):
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text(
        "---\n"
        f"name: {skill_dir.name}\n"
        "description: Example skill for rollout testing.\n"
        "---\n\n"
        "# Example Skill\n\n"
        "Use this when the workflow is repetitive.\n",
        encoding="utf-8",
    )
    if include_agents:
        agents_dir = skill_dir / "agents"
        agents_dir.mkdir(parents=True, exist_ok=True)
        skill_hash = wizard_tool_rollout._skill_md_hash(skill_dir)
        if stale_agents:
            skill_hash = "0" * 64
        (agents_dir / "openai.yaml").write_text(
            f"# skill_md_sha256: {skill_hash}\n"
            f"display_name: {skill_dir.name.title()}\n"
            "short_description: Example rollout validation skill\n"
            "default_prompt: Use this skill for the example workflow\n",
            encoding="utf-8",
        )


class SkillPackRolloutTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / ".codex-test-temp" / "skill-pack" / uuid.uuid4().hex
        self.root.mkdir(parents=True, exist_ok=True)
        self.repo_skills = self.root / "repo-skills"
        self.global_skills = self.root / "global-skills"
        self.state_path = self.root / "state" / "wizard-skill-pack.json"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _args(self, **kwargs) -> argparse.Namespace:
        payload = {
            "repo_skills_dir": str(self.repo_skills),
            "global_skills_dir": str(self.global_skills),
            "state_path": str(self.state_path),
            "skill_set": "",
        }
        payload.update(kwargs)
        return argparse.Namespace(**payload)

    def test_verify_skill_pack_passes_with_valid_agents_metadata(self):
        _write_skill(self.repo_skills / "conversation-forensics", include_agents=True)
        result = wizard_tool_rollout.verify_skill_pack(self._args())
        self.assertEqual(result, 0)

    def test_verify_skill_pack_fails_on_stale_agents_metadata(self):
        _write_skill(
            self.repo_skills / "conversation-forensics",
            include_agents=True,
            stale_agents=True,
        )
        with self.assertRaisesRegex(RuntimeError, "verification failed"):
            wizard_tool_rollout.verify_skill_pack(self._args())

    def test_install_and_rollback_skill_pack(self):
        _write_skill(self.repo_skills / "conversation-forensics", include_agents=True)
        _write_skill(self.repo_skills / "resume-interrupted-work")
        _write_skill(self.global_skills / "conversation-forensics")
        original_global_hash = wizard_tool_rollout._skill_tree_hash(
            self.global_skills / "conversation-forensics"
        )

        install_result = wizard_tool_rollout.install_skill_pack(self._args())
        self.assertEqual(install_result, 0)
        self.assertTrue(self.state_path.exists())
        self.assertTrue((self.global_skills / "resume-interrupted-work" / "SKILL.md").exists())
        installed_hash = wizard_tool_rollout._skill_tree_hash(
            self.global_skills / "conversation-forensics"
        )
        self.assertNotEqual(original_global_hash, installed_hash)

        rollback_result = wizard_tool_rollout.rollback_skill_pack(self._args())
        self.assertEqual(rollback_result, 0)
        self.assertFalse(self.state_path.exists())
        restored_hash = wizard_tool_rollout._skill_tree_hash(
            self.global_skills / "conversation-forensics"
        )
        self.assertEqual(original_global_hash, restored_hash)
        self.assertFalse((self.global_skills / "resume-interrupted-work").exists())

    def test_compare_skill_pack_reports_match_missing_and_drift(self):
        _write_skill(self.repo_skills / "conversation-forensics")
        _write_skill(self.repo_skills / "resume-interrupted-work")
        _write_skill(self.global_skills / "conversation-forensics")
        _write_skill(self.global_skills / "extra-skill")
        (self.global_skills / "conversation-forensics" / "SKILL.md").write_text(
            "---\nname: conversation-forensics\ndescription: Drifted copy.\n---\n",
            encoding="utf-8",
        )

        summary = wizard_tool_rollout._compare_skill_pack(
            self.repo_skills, self.global_skills
        )
        statuses = {entry["name"]: entry["status"] for entry in summary["entries"]}
        self.assertEqual(statuses["conversation-forensics"], "drift")
        self.assertEqual(statuses["resume-interrupted-work"], "missing")
        self.assertIn("extra-skill", summary["extra_global"])

    def test_repo_skill_pack_validates_real_repo_skills(self):
        repo_skill_dirs = wizard_tool_rollout._resolve_skill_dirs(ROOT / "skills")
        self.assertTrue(repo_skill_dirs)
        self.assertIn("visual-app-inspector", {skill_dir.name for skill_dir in repo_skill_dirs})

        errors: list[str] = []
        for skill_dir in repo_skill_dirs:
            errors.extend(wizard_tool_rollout._validate_skill_dir(skill_dir))

        self.assertEqual(errors, [])

    def test_install_real_repo_skill_pack_into_temp_global_dir(self):
        repo_skill_dirs = wizard_tool_rollout._resolve_skill_dirs(ROOT / "skills")
        self.assertTrue(repo_skill_dirs)

        result = wizard_tool_rollout.install_skill_pack(
            argparse.Namespace(
                repo_skills_dir=str(ROOT / "skills"),
                global_skills_dir=str(self.global_skills),
                state_path=str(self.state_path),
            )
        )

        self.assertEqual(result, 0)
        self.assertTrue((self.global_skills / "visual-app-inspector" / "SKILL.md").exists())

        summary = wizard_tool_rollout._compare_skill_pack(ROOT / "skills", self.global_skills)
        self.assertEqual(summary["missing_count"], 0)
        self.assertEqual(summary["drift_count"], 0)

    def test_selected_skill_dirs_respects_named_skill_set(self):
        original_path = wizard_tool_rollout.SKILL_SETS_PATH
        skill_sets = self.root / "skill_sets.json"
        skill_sets.write_text(
            '{"sample-stage":["conversation-forensics","resume-interrupted-work"]}\n',
            encoding="utf-8",
        )
        wizard_tool_rollout.SKILL_SETS_PATH = skill_sets
        try:
            _write_skill(self.repo_skills / "conversation-forensics")
            _write_skill(self.repo_skills / "resume-interrupted-work")
            _write_skill(self.repo_skills / "verified-delivery")
            selected = wizard_tool_rollout._selected_skill_dirs(
                self.repo_skills,
                skill_set="sample-stage",
            )
        finally:
            wizard_tool_rollout.SKILL_SETS_PATH = original_path
        self.assertEqual([path.name for path in selected], [
            "conversation-forensics",
            "resume-interrupted-work",
        ])

    def test_install_skill_pack_uses_skill_set_specific_state_file(self):
        original_path = wizard_tool_rollout.SKILL_SETS_PATH
        original_state_dir = wizard_tool_rollout.SKILL_PACK_STATE_DIR
        skill_sets = self.root / "skill_sets.json"
        skill_sets.write_text(
            '{"sample-stage":["conversation-forensics"]}\n',
            encoding="utf-8",
        )
        wizard_tool_rollout.SKILL_SETS_PATH = skill_sets
        wizard_tool_rollout.SKILL_PACK_STATE_DIR = self.root / "state"
        try:
            _write_skill(self.repo_skills / "conversation-forensics", include_agents=True)
            _write_skill(self.repo_skills / "resume-interrupted-work")
            result = wizard_tool_rollout.install_skill_pack(
                self._args(skill_set="sample-stage", state_path="")
            )
            expected_state = self.root / "state" / "wizard-skill-pack-sample-stage.json"
        finally:
            wizard_tool_rollout.SKILL_SETS_PATH = original_path
            wizard_tool_rollout.SKILL_PACK_STATE_DIR = original_state_dir
        self.assertEqual(result, 0)
        self.assertTrue(expected_state.exists())
        self.assertTrue((self.global_skills / "conversation-forensics" / "SKILL.md").exists())
        self.assertFalse((self.global_skills / "resume-interrupted-work").exists())

    def test_loads_repo_skill_sets_manifest(self):
        original_path = wizard_tool_rollout.SKILL_SETS_PATH
        skill_sets = self.root / "skill_sets.json"
        skill_sets.write_text(
            "{"
            "\"memory-cache-stage1\":[\"memory-hygiene-audit\",\"cache-telemetry-audit\"],"
            "\"wizard-capabilities-stage1\":[\"visual-app-inspector\",\"rollout-operator\"]"
            "}\n",
            encoding="utf-8",
        )
        wizard_tool_rollout.SKILL_SETS_PATH = skill_sets
        try:
            loaded = wizard_tool_rollout._load_skill_sets()
        finally:
            wizard_tool_rollout.SKILL_SETS_PATH = original_path

        self.assertIn("memory-cache-stage1", loaded)
        self.assertEqual(
            loaded["wizard-capabilities-stage1"],
            ["visual-app-inspector", "rollout-operator"],
        )


if __name__ == "__main__":
    unittest.main()
