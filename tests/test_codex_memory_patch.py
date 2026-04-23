from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "mcp" / "codex_memory_patch.py"
SPEC = importlib.util.spec_from_file_location("codex_memory_patch", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
codex_memory_patch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(codex_memory_patch)


class CodexMemoryPatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "codex.exe"
        self.source.write_bytes(
            b"prefix\n" + codex_memory_patch.PATCH_OLD_TEXT + b"\nsuffix\n"
        )
        self.patch_root = self.root / "patched"
        self.backup_root = self.root / "backup"

    def tearDown(self):
        self.tmp.cleanup()

    def test_prepare_requires_exactly_one_occurrence(self):
        bad = self.root / "bad.exe"
        bad.write_bytes(codex_memory_patch.PATCH_OLD_TEXT * 2)
        with self.assertRaisesRegex(RuntimeError, "expected old_text_occurrences=1"):
            codex_memory_patch.prepare_memory_write_patch(
                source_binary=str(bad),
                patch_root=str(self.patch_root),
                backup_root=str(self.backup_root),
                apply=True,
            )

    def test_prepare_writes_patched_copy_and_manifest(self):
        result = codex_memory_patch.prepare_memory_write_patch(
            source_binary=str(self.source),
            patch_root=str(self.patch_root),
            backup_root=str(self.backup_root),
            apply=True,
        )
        patched = Path(result["patched_binary"])
        self.assertTrue(patched.exists())
        blob = patched.read_bytes()
        self.assertEqual(blob.count(codex_memory_patch.PATCH_NEW_TEXT), 1)
        self.assertEqual(blob.count(codex_memory_patch.PATCH_OLD_TEXT), 0)
        manifest = self.backup_root / "patch_manifest.json"
        self.assertTrue(manifest.exists())
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        diff = Path(payload["patch_diff"])
        self.assertTrue(diff.exists())
        self.assertTrue(Path(payload["source_backup"]).exists())
        diff_text = diff.read_text(encoding="utf-8")
        self.assertIn(codex_memory_patch.PATCH_OLD_TEXT.decode("ascii"), diff_text)
        self.assertIn(codex_memory_patch.PATCH_NEW_TEXT.decode("ascii"), diff_text)
        self.assertIn("offset_hex", diff_text)

    def test_activate_updates_shim_and_wrapper_env(self):
        patched = self.patch_root / "codex.exe"
        patched.parent.mkdir(parents=True, exist_ok=True)
        patched.write_bytes(b"patched")
        shim = self.root / "codex.cmd"
        shim.write_text('@echo off\r\nset "REAL_CODEX=C:\\stock\\codex.exe"\r\n', encoding="utf-8")
        wrapper_env = self.root / "wrapper.json"
        wrapper_env.write_text(json.dumps({"WIZARD_CODEX_REAL_EXE": "C:/stock/codex.exe"}), encoding="utf-8")
        result = codex_memory_patch.activate_memory_write_patch(
            patched_binary=str(patched),
            shim_path=str(shim),
            wrapper_env_path=str(wrapper_env),
            backup_root=str(self.backup_root),
            apply=True,
        )
        self.assertIn(str(patched), shim.read_text(encoding="utf-8"))
        self.assertEqual(
            json.loads(wrapper_env.read_text(encoding="utf-8"))["WIZARD_CODEX_REAL_EXE"],
            str(patched),
        )
        self.assertTrue(Path(result["shim_backup"]).exists())
        self.assertTrue(Path(result["wrapper_backup"]).exists())

    def test_rollback_restores_backups(self):
        patched = self.patch_root / "codex.exe"
        patched.parent.mkdir(parents=True, exist_ok=True)
        patched.write_bytes(b"patched")
        shim = self.root / "codex.cmd"
        shim.write_text('@echo off\r\nset "REAL_CODEX=C:\\stock\\codex.exe"\r\n', encoding="utf-8")
        wrapper_env = self.root / "wrapper.json"
        wrapper_env.write_text(json.dumps({"WIZARD_CODEX_REAL_EXE": "C:/stock/codex.exe"}), encoding="utf-8")
        activation = codex_memory_patch.activate_memory_write_patch(
            patched_binary=str(patched),
            shim_path=str(shim),
            wrapper_env_path=str(wrapper_env),
            backup_root=str(self.backup_root),
            apply=True,
        )
        manifest_path = self.backup_root / "activation_manifest.json"
        codex_memory_patch.rollback_memory_write_patch(str(manifest_path))
        self.assertIn("C:\\stock\\codex.exe", shim.read_text(encoding="utf-8"))
        self.assertEqual(
            json.loads(wrapper_env.read_text(encoding="utf-8"))["WIZARD_CODEX_REAL_EXE"],
            "C:/stock/codex.exe",
        )


if __name__ == "__main__":
    unittest.main()
