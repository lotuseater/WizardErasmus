"""smart_test_select — pick the minimal test set for changed files.

Parses `git diff --name-only` output, looks up test_map.json for
source→test mappings, and returns a ranked list of tests to run.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_DEFAULT_MAP = _DATA_DIR / "test_map.json"


def _load_test_map(map_path: str | Path | None = None) -> dict:
    path = Path(map_path) if map_path else _DEFAULT_MAP
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("mappings", data)


def _get_changed_files(project_path: str, base_ref: str = "HEAD") -> list[str]:
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", base_ref],
            capture_output=True, text=True, cwd=project_path, timeout=15,
        )
        if result.returncode != 0:
            result = subprocess.run(
                ["git", "diff", "--name-only", "--cached"],
                capture_output=True, text=True, cwd=project_path, timeout=15,
            )
        files = [f.strip() for f in result.stdout.splitlines() if f.strip()]
        if not files:
            result = subprocess.run(
                ["git", "diff", "--name-only", "HEAD~1"],
                capture_output=True, text=True, cwd=project_path, timeout=15,
            )
            files = [f.strip() for f in result.stdout.splitlines() if f.strip()]
        return files
    except Exception:
        return []


def _normalize_path(p: str) -> str:
    return p.replace("\\", "/").strip("/")


def select_tests(
    project_path: str,
    changed_files: list[str] | None = None,
    base_ref: str = "HEAD",
    map_path: str | None = None,
) -> dict:
    if changed_files is None:
        changed_files = _get_changed_files(project_path, base_ref)

    if not changed_files:
        return {
            "status": "no_changes",
            "tests": [],
            "confidence": 1.0,
            "message": "No changed files detected.",
        }

    test_map = _load_test_map(map_path)
    normalized_map = {_normalize_path(k): v for k, v in test_map.items()}

    selected: dict[str, list[str]] = {}
    unmapped: list[str] = []

    for f in changed_files:
        nf = _normalize_path(f)
        tests = normalized_map.get(nf)
        if tests:
            for t in tests:
                selected.setdefault(t, []).append(f)
        else:
            unmapped.append(f)

    # Changed test files should run themselves
    for f in changed_files:
        nf = _normalize_path(f)
        if "test" in nf.lower() and nf not in selected:
            selected[nf] = [f]

    total = len(changed_files)
    mapped = total - len(unmapped)
    confidence = mapped / total if total > 0 else 0.0

    test_list = []
    for test_path, sources in sorted(selected.items()):
        test_list.append({
            "test_file": test_path,
            "triggered_by": sources,
        })

    return {
        "status": "ok",
        "tests": test_list,
        "test_count": len(test_list),
        "changed_files": changed_files,
        "unmapped_files": unmapped,
        "confidence": round(confidence, 2),
        "message": f"{len(test_list)} tests selected for {total} changed files "
                   f"({len(unmapped)} unmapped).",
    }
