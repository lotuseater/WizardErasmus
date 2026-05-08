"""Tests for graphify_scout_hook."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent / "graphify_scout_hook.py"


def _run(payload: dict, env_extra: dict | None = None) -> tuple[str, int]:
    env = os.environ.copy()
    env.pop("WIZARD_GRAPHIFY_SCOUT", None)
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )
    return proc.stdout, proc.returncode


def _make_repo(tmp: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        full = tmp / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(body, encoding="utf-8")
    return tmp


def test_emits_pack_for_task_prompt(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "src/auth/login.py": "def login(): pass",
            "src/billing/charges.py": "def charge(): pass",
            "tests/test_login.py": "def test_login(): pass",
            "README.md": "Project readme",
        },
    )
    out, rc = _run({"prompt": "fix the login flow in auth", "cwd": str(repo)})
    assert rc == 0
    assert '<context_pack variant="graphify_scout_pack"' in out
    assert "src/auth/login.py" in out
    # Ranking: login-related path should appear before unrelated billing.
    assert out.index("src/auth/login.py") < out.index("FIRST_READS")
    assert "src/billing/charges.py" not in out  # zero-score paths are pruned


def test_skip_when_no_prompt(tmp_path: Path) -> None:
    out, rc = _run({"prompt": "", "cwd": str(tmp_path)})
    assert rc == 0
    assert out == ""


def test_skip_when_prompt_is_chitchat(tmp_path: Path) -> None:
    out, rc = _run({"prompt": "thanks", "cwd": str(tmp_path)})
    assert rc == 0
    assert out == ""


def test_skip_when_existing_pack_in_prompt(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, {"src/x.py": "x"})
    out, rc = _run(
        {
            "prompt": "<context_pack>existing</context_pack>\nfix the x module",
            "cwd": str(repo),
        }
    )
    assert rc == 0
    assert out == ""


def test_disabled_via_env(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, {"src/x.py": "task content"})
    out, rc = _run(
        {"prompt": "fix the task in src/x.py", "cwd": str(repo)},
        env_extra={"WIZARD_GRAPHIFY_SCOUT": "0"},
    )
    assert rc == 0
    assert out == ""


def test_prunes_generated_dirs(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "src/main.py": "ranger handler",
            "build/generated.py": "ranger handler",
            "node_modules/lib/x.js": "ranger handler",
            "target/dbg/y.rs": "ranger handler",
            "docs/_generated_report.md": "ranger handler",
        },
    )
    out, rc = _run({"prompt": "find the ranger handler file", "cwd": str(repo)})
    assert rc == 0
    assert "src/main.py" in out
    assert "build/" not in out
    assert "node_modules" not in out
    assert "target/" not in out
    assert "_generated" not in out


def test_content_score_lifts_term_match_over_path_match(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "src/utils/helper.py": "rare_marker_token only here",
            "src/main.py": "unrelated",
            "tests/test_helper.py": "imports helper",
        },
    )
    out, rc = _run(
        {"prompt": "trace the rare_marker_token usage", "cwd": str(repo)}
    )
    assert rc == 0
    # Path-name wouldn't match; content scoring must surface helper.py.
    assert "src/utils/helper.py" in out


def test_explicit_repo_routing_prompt(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {"src/payments/api.py": "payments api", "README.md": "readme"},
    )
    out, rc = _run({"prompt": "where is the payments api defined?", "cwd": str(repo)})
    assert rc == 0
    assert "src/payments/api.py" in out


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
