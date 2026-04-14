"""Cross-project cache verification — proves the cache is shared across
all Claude Code sessions regardless of CWD/project."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tool_cache as tc


def test_cross_project_read_hit(tmp_path: Path):
    shared = tmp_path / "shared.txt"
    shared.write_text("hello cross-project world")

    key_a = tc.canonical_key("Read", {"file_path": str(shared)})
    tc.put(
        key_a,
        "Read",
        json.dumps({"file_path": str(shared)}, sort_keys=True),
        "PROJECT_A_CACHED_OUTPUT",
        file_deps=[str(shared)],
        project_dir="C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus",
    )

    key_b = tc.canonical_key("Read", {"file_path": str(shared)})
    assert key_a == key_b, "key derivation must be CWD-independent"
    hit = tc.get(key_b)
    assert hit is not None and hit.output_text == "PROJECT_A_CACHED_OUTPUT"


def test_path_normalization_collides_windows_variants():
    k1 = tc.canonical_key("Read", {"file_path": r"C:\Users\Oleh\foo.txt"})
    k2 = tc.canonical_key("Read", {"file_path": "c:/users/oleh/foo.txt"})
    k3 = tc.canonical_key("Read", {"file_path": "C:/Users/Oleh/foo.txt"})
    assert k1 == k2 == k3


def test_mtime_drift_evicts(tmp_path: Path):
    f = tmp_path / "drift.txt"
    f.write_text("v1")
    key = tc.canonical_key("Read", {"file_path": str(f)})
    tc.put(key, "Read", "{}", "v1-out", file_deps=[str(f)],
           project_dir=str(tmp_path))
    assert tc.get(key) is not None
    time.sleep(0.05)
    f.write_text("v2-mutated")
    assert tc.get(key) is None


def test_invalidate_by_path(tmp_path: Path):
    f = tmp_path / "x.txt"
    f.write_text("data")
    key = tc.canonical_key("Read", {"file_path": str(f)})
    tc.put(key, "Read", "{}", "out", file_deps=[str(f)],
           project_dir="C:/proj_x")
    assert tc.get(key) is not None
    n = tc.invalidate_by_path(str(f))
    assert n == 1
    assert tc.get(key) is None


def test_invalidate_by_project_scoped(tmp_path: Path):
    f = tmp_path / "y.txt"
    f.write_text("data")
    read_k = tc.canonical_key("Read", {"file_path": str(f)})
    grep_k = tc.canonical_key("Grep", {"pattern": "foo", "path": str(tmp_path)})
    proj = "C:/proj_scope_test"
    tc.put(read_k, "Read", "{}", "R", file_deps=[str(f)], project_dir=proj)
    tc.put(grep_k, "Grep", "{}", "G", project_dir=proj)
    purged = tc.invalidate_by_project(proj)
    assert purged == 1, f"expected 1 (Grep), got {purged}"
    assert tc.get(read_k) is not None, "Read should not be project-purged"
    assert tc.get(grep_k) is None, "Grep should be project-purged"
    tc.invalidate_by_path(str(f))


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
