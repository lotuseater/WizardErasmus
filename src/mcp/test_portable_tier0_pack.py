import importlib.util
import json
from pathlib import Path

import pytest


SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "portable_tier0_pack.py"
SPEC = importlib.util.spec_from_file_location("portable_tier0_pack", SCRIPT_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
VERIFY_ARTIFACT = "verification_result.json"


def _make_nonwizard_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "ExternalRepo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "README.md").write_text("# External Repo\n" + ("text " * 80), encoding="utf-8")
    (repo / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\nproject(ExternalRepo)\n", encoding="utf-8")
    return repo


def test_create_pack_has_wizard_free_surface(tmp_path):
    repo = _make_nonwizard_repo(tmp_path)
    pack = tmp_path / "tier0-pack"

    rc = MODULE.main([
        "create",
        "--output-dir", str(pack),
        "--workspace-root", str(repo),
    ])

    assert rc == 0
    assert (pack / "hooks.json").exists()
    assert (pack / "settings.fragment.json").exists()
    assert (pack / "workspace_roots.json").exists()
    assert (pack / "hooks" / "workspace_guard_hook.py").exists()
    assert (pack / "verify_build_tree.py").exists()

    MODULE._surface_check(pack)

    cache_config = (pack / "hooks" / "cache_config.py").read_text(encoding="utf-8")
    assert "_PORTABLE_CACHEABLE = set()" in cache_config


def test_verify_pack_against_nonwizard_repo(tmp_path):
    repo = _make_nonwizard_repo(tmp_path)
    pack = tmp_path / "tier0-pack"

    rc = MODULE.main([
        "verify",
        "--output-dir", str(pack),
        "--target-repo", str(repo),
        "--workspace-root", str(repo),
    ])

    assert rc == 0
    roots = json.loads((pack / "workspace_roots.json").read_text(encoding="utf-8"))
    assert roots["workspace_roots"] == [str(repo.resolve())]
    proof = json.loads((pack / VERIFY_ARTIFACT).read_text(encoding="utf-8"))
    assert proof["verified"] is True
    assert proof["target_repo"] == str(repo.resolve())
    assert proof["contract"]["mode"] == "portable_tier0"
    assert proof["contract"]["judgment_basis"] == "generated_artifacts_and_nonwizard_fixture"
    assert "wizard_binary_resolution" in proof["contract"]["forbidden_dependencies"]
    assert proof["checks"]["surface_check_passed"] is True
    assert proof["checks"]["pinned_workspace_enforcement"] is True
    assert proof["checks"]["fail_open_advisory_hooks"] is True
    assert proof["checks"]["surface_leakage"] is False
    MODULE._surface_check(pack)
