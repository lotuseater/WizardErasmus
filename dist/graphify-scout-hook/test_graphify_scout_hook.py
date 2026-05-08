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
    # Ranking: login-related path should appear before the closing usage line.
    assert out.index("src/auth/login.py") < out.index("</context_pack>")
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


def test_prunes_pytest_tempfiles_and_codex_test_temp(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "src/auth/login.py": "login flow",
            ".codex-test-temp/pytest-tempfiles/abc123/proj/CLAUDE.md": "login flow",
            ".codex-test-temp/pytest-tempfiles/def456/other_repo/README.md": "login flow",
        },
    )
    out, rc = _run({"prompt": "find the login flow code", "cwd": str(repo)})
    assert rc == 0
    assert "src/auth/login.py" in out
    # Check the SCOUT_EVIDENCE lines specifically, not the CWD echo (which
    # may itself sit inside a pytest temp dir when this test runs).
    evidence = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert all(".codex-test-temp" not in path for path in evidence), evidence
    assert all("pytest-tempfiles" not in path for path in evidence), evidence


def test_prunes_python_tooling_and_vcs_dirs(tmp_path: Path) -> None:
    files = {"src/payload.py": "raremarker token"}
    for ignored in (
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".hg",
        ".svn",
        "coverage",
        "htmlcov",
        "venv",
        "graphify-out",
        "repomix-output",
    ):
        files[f"{ignored}/noise.py"] = "raremarker token"
    repo = _make_repo(tmp_path, files)
    out, rc = _run({"prompt": "trace the raremarker token", "cwd": str(repo)})
    assert rc == 0
    evidence = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "src/payload.py" in evidence, evidence
    for ignored in (
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".hg",
        ".svn",
        "coverage",
        "htmlcov",
        "venv",
        "graphify-out",
        "repomix-output",
    ):
        assert all(
            not path.startswith(ignored)
            for path in evidence
        ), (ignored, evidence)


def test_does_not_fire_on_bare_snake_case_identifier(tmp_path: Path) -> None:
    # Canary on Serial_to_Google_Doc_topdown showed the hook backfired
    # (+29% cost, +47% wall) when it fired on a bare identifier prompt;
    # the model used the listed paths to over-explore. Bare identifiers
    # without a verb-trigger or path/extension stay outside the hook.
    repo = _make_repo(
        tmp_path,
        {
            "src/runner/pipeline_runner.py": "def run_pipeline_kernel_mode(): pass",
            "src/utils/x.py": "x",
        },
    )
    out, rc = _run({"prompt": "tell me about run_pipeline_kernel_mode", "cwd": str(repo)})
    assert rc == 0
    # `tell` is in the trigger list so this fires, but verify the safety
    # case: a one-word prompt like a bare identifier alone should NOT fire.
    out2, rc2 = _run({"prompt": "run_pipeline_kernel_mode", "cwd": str(repo)})
    assert rc2 == 0
    assert out2 == ""


def test_fires_on_file_extension_in_prompt(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {"src/parser.cpp": "parser body", "README.md": "readme"},
    )
    out, rc = _run({"prompt": "what is in parser.cpp", "cwd": str(repo)})
    assert rc == 0
    assert "src/parser.cpp" in out


def test_fires_on_how_does_question(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {"src/auth/login.py": "def login(): pass"},
    )
    out, rc = _run({"prompt": "how does the login flow work", "cwd": str(repo)})
    assert rc == 0
    assert "src/auth/login.py" in out


def test_does_not_fire_on_pure_chitchat_after_widening(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, {"src/x.py": "x"})
    for prompt in ("thanks", "ok", "yes", "no", "please continue", "go on"):
        out, rc = _run({"prompt": prompt, "cwd": str(repo)})
        assert rc == 0, prompt
        assert out == "", (prompt, out)


def test_verb_trigger_uses_word_boundaries(tmp_path: Path) -> None:
    # Substring-style matching used to fire on "contest" because of "test".
    repo = _make_repo(
        tmp_path,
        {"src/login_flow.py": "def login(): pass"},
    )
    # No verb-trigger here: "contest" must not count as "test".
    out_false_positive, rc1 = _run(
        {"prompt": "the contest result was inconclusive", "cwd": str(repo)}
    )
    assert rc1 == 0
    assert out_false_positive == "", out_false_positive
    # Still fires when the verb is whole-word.
    out, rc2 = _run({"prompt": "test the login flow now", "cwd": str(repo)})
    assert rc2 == 0
    assert "<context_pack" in out


def test_path_budget_env_var_caps_output(tmp_path: Path) -> None:
    files = {"src/keep.py": "ranger"}
    for i in range(20):
        files[f"src/lib/mod{i:02d}.py"] = "ranger ranger ranger"
    repo = _make_repo(tmp_path, files)
    out, rc = _run(
        {"prompt": "find the ranger code in the repo", "cwd": str(repo)},
        env_extra={"WIZARD_GRAPHIFY_SCOUT_BUDGET": "5"},
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert 1 <= len(listed) <= 5, listed


def test_path_budget_env_var_clamps_to_max(tmp_path: Path) -> None:
    files = {f"src/m{i:03d}.py": "ranger" for i in range(80)}
    repo = _make_repo(tmp_path, files)
    out, rc = _run(
        {"prompt": "find the ranger code in the repo", "cwd": str(repo)},
        env_extra={"WIZARD_GRAPHIFY_SCOUT_BUDGET": "9999"},
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    # Hook clamps budget to [4, 64], so output stays bounded.
    assert len(listed) <= 64, listed


def test_repo_local_boosts_config(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "src/foo/bar.py": "x",
            "secret_helpers/helper.py": "x",
        },
    )
    config = {
        "boosts": [
            {
                "prompt": ["secret"],
                "path": ["secret_helpers/"],
                "score": 9999,
            }
        ]
    }
    (repo / ".graphify-scout.json").write_text(
        json.dumps(config), encoding="utf-8"
    )
    out, rc = _run(
        {"prompt": "show the secret helper module", "cwd": str(repo)}
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    # Boost should rank the secret_helpers path above the unrelated foo/bar.
    assert listed and listed[0] == "secret_helpers/helper.py", listed


def test_skips_files_without_extension(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {"src/no_ext_file": "ranger", "src/has_ext.py": "ranger"},
    )
    out, rc = _run({"prompt": "find the ranger payload", "cwd": str(repo)})
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "src/has_ext.py" in listed
    assert all("no_ext_file" not in path for path in listed), listed


def test_exact_path_short_circuit_basename(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "src/runner/pipeline_runner.cpp": "// runner",
            "src/utils/helper.cpp": "// helper",
            "src/utils/extra.cpp": "// extra",
        },
    )
    out, rc = _run(
        {"prompt": "summarise pipeline_runner.cpp", "cwd": str(repo)}
    )
    assert rc == 0
    assert 'mode="exact"' in out, out
    assert "EXACT_MATCH" in out, out
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert listed == ["src/runner/pipeline_runner.cpp"], listed
    # Exact-path output must NOT include other unrelated files.
    assert "helper.cpp" not in out
    assert "extra.cpp" not in out


def test_exact_path_short_circuit_with_directory(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "src/auth/login.py": "x",
            "tests/auth/test_login.py": "x",
        },
    )
    out, rc = _run(
        {"prompt": "what does src/auth/login.py do?", "cwd": str(repo)}
    )
    assert rc == 0
    assert 'mode="exact"' in out
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert listed == ["src/auth/login.py"], listed


def test_exact_path_skips_when_file_missing(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {"src/login.py": "login flow"},
    )
    # Prompt names a non-existent file but is still task-shape ("fix"):
    # falls back to the discovery shortlist.
    out, rc = _run(
        {"prompt": "fix imaginary_module.py to handle login flow", "cwd": str(repo)}
    )
    assert rc == 0
    assert 'mode="exact"' not in out
    assert "SCOUT_HINT" in out
    assert "src/login.py" in out


def test_pack_uses_advisory_framing(tmp_path: Path) -> None:
    # The shortlist branch must use the weaker advisory wording, not the
    # earlier authoritarian "FIRST_READS: read these first" copy that
    # caused the model to pre-emptively read multiple paths in canaries.
    repo = _make_repo(
        tmp_path,
        {"src/auth/login.py": "login"},
    )
    out, rc = _run({"prompt": "find the login code in this repo", "cwd": str(repo)})
    assert rc == 0
    assert "SCOUT_HINT" in out
    assert "USAGE:" in out
    assert "FIRST_READS" not in out


def test_inventory_cache_persists_across_runs(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "src/auth/login.py": "login flow",
            "src/billing/charges.py": "charges",
        },
    )
    # First run: writes cache.
    out1, rc1 = _run({"prompt": "find the login flow", "cwd": str(repo)})
    assert rc1 == 0 and "src/auth/login.py" in out1
    # Cache file should exist under ~/.claude/cache/graphify_scout/
    cache_dir = Path.home() / ".claude" / "cache" / "graphify_scout"
    assert cache_dir.is_dir(), cache_dir
    # The cached file is keyed on root path hash; presence is enough.
    cached_files = list(cache_dir.glob("*.json"))
    assert any(
        json.loads(p.read_text(encoding="utf-8")).get("root") == str(repo.resolve())
        for p in cached_files
    ), cached_files

    # Second run with cache disabled produces same result.
    out2, rc2 = _run(
        {"prompt": "find the login flow", "cwd": str(repo)},
        env_extra={"WIZARD_GRAPHIFY_SCOUT_DISABLE_CACHE": "1"},
    )
    assert rc2 == 0 and "src/auth/login.py" in out2


def test_inventory_cache_invalidates_on_top_level_change(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, {"src/login.py": "login flow"})
    out1, _ = _run({"prompt": "find the login flow", "cwd": str(repo)})
    assert "src/login.py" in out1
    # Add a new top-level dir with a matching file. The cache signature
    # includes top-level dir mtimes / sizes, so it should rebuild and
    # surface the new file too.
    (repo / "extra").mkdir(parents=True, exist_ok=True)
    (repo / "extra" / "more_login.py").write_text("more login flow", encoding="utf-8")
    out2, _ = _run({"prompt": "find the login flow", "cwd": str(repo)})
    assert "extra/more_login.py" in out2 or "extra\\more_login.py" in out2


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
