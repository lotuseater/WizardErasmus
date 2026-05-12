"""Tests for graphify_scout_hook."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent / "graphify_scout_hook.py"


def _set_mtime(path: Path, days_ago: float) -> None:
    """Pin a file's mtime relative to now so the recency adjustment in
    the hook (recent <7d → +50, stale >180d → -75) doesn't dominate the
    test signal we actually care about."""
    ts = time.time() - days_ago * 86400.0
    os.utime(path, (ts, ts))


def _run(payload: dict, env_extra: dict | None = None) -> tuple[str, int]:
    env = os.environ.copy()
    env.pop("WIZARD_GRAPHIFY_SCOUT", None)
    # Disable hook_output_dedup in tests — otherwise repeat-prompt cases
    # (test_inventory_cache_persists_across_runs etc.) get the second
    # emit suppressed by the user-state dedup cache, which is correct
    # production behaviour but breaks "fire twice, expect twice" tests.
    env["WIZARD_HOOK_DEDUP_DISABLE"] = "1"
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
    # Filter to scout-emitted paths (lines starting with "- "); the CWD
    # echo is a different line and may itself sit under a pytest tmp_path
    # that contains words like "build" or "_generated" depending on the
    # pytest config (this test would false-fail if asserted against `out`).
    evidence = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "src/main.py" in evidence, evidence
    assert all(not p.startswith("build/") for p in evidence), evidence
    assert all("node_modules" not in p for p in evidence), evidence
    assert all(not p.startswith("target/") for p in evidence), evidence
    assert all("_generated" not in p for p in evidence), evidence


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
    assert "CANDIDATE_PATHS" in out
    assert "src/login.py" in out


def test_pack_uses_advisory_framing(tmp_path: Path) -> None:
    # The shortlist branch must keep the "do not pre-read all" guidance
    # so the orchestrator opens at most one candidate path per turn —
    # the earlier "FIRST_READS: read these first" wording caused canary
    # over-reads and is still forbidden.
    repo = _make_repo(
        tmp_path,
        {"src/auth/login.py": "login"},
    )
    out, rc = _run({"prompt": "find the login code in this repo", "cwd": str(repo)})
    assert rc == 0
    assert "CANDIDATE_PATHS" in out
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


def test_default_budget_is_eight(tmp_path: Path) -> None:
    # 30 strongly-matching files; without an env var the new default cap
    # (8 paths) must take effect — down from the old 16. The shorter list
    # is the precision lever: weak partial matches that used to fill slots
    # 9-16 are now dropped before they can drown out the real hits.
    files: dict[str, str] = {}
    for i in range(30):
        files[f"src/ranger_patrol_{i:02d}.py"] = "ranger patrol code"
    repo = _make_repo(tmp_path, files)
    out, rc = _run({"prompt": "trace ranger patrol code", "cwd": str(repo)})
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert listed, out
    assert len(listed) <= 8, listed


def test_low_score_paths_dropped(tmp_path: Path) -> None:
    # Floor (MIN_EMIT_SCORE=50) drops paths whose total score reflects
    # only a single weak hit. `weak.py` scores 25 (one path-name term hit
    # via "alpha"); `trace_alpha.py` scores 50+ (two path-name hits and
    # content matches). With mtime pinned to 30 days ago the recency
    # adjustment is neutral, isolating the floor as the discriminator.
    repo = _make_repo(
        tmp_path,
        {
            "src/alpha_helper.py": "nothing useful here",
            "src/trace_alpha_helper.py": "trace alpha alpha alpha",
        },
    )
    _set_mtime(repo / "src/alpha_helper.py", 30)
    _set_mtime(repo / "src/trace_alpha_helper.py", 30)
    out, rc = _run({"prompt": "trace alpha-related behavior", "cwd": str(repo)})
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "src/trace_alpha_helper.py" in listed, listed
    assert "src/alpha_helper.py" not in listed, listed


def test_content_score_ignores_comment_matches(tmp_path: Path) -> None:
    # The same rare term appears in both files — but in `aaa.py` only
    # inside a `#` comment, in `bbb.py` in code. Comment stripping must
    # zero out aaa.py's content score so it doesn't ride coincidental
    # comment text. Path names are non-matching, so only content scoring
    # decides; mtime is pinned to neutralize the recency adjustment.
    repo = _make_repo(
        tmp_path,
        {
            "src/aaa.py": "# foobar_marker token usage trace happens here\nx = 1\n",
            "src/bbb.py": "foobar_marker = the_token_usage_trace\n",
        },
    )
    _set_mtime(repo / "src/aaa.py", 30)
    _set_mtime(repo / "src/bbb.py", 30)
    out, rc = _run(
        {"prompt": "trace the foobar_marker token usage", "cwd": str(repo)}
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "src/bbb.py" in listed, listed
    assert "src/aaa.py" not in listed, listed


def test_content_score_keeps_md_matches(tmp_path: Path) -> None:
    # Markdown is a prose format and we deliberately do NOT strip its
    # comment markers — a token mentioned inside an HTML-style comment
    # in a README is still a real signal that the file is relevant.
    repo = _make_repo(
        tmp_path,
        {
            "docs/notes.md": (
                "<!-- foobar_marker is mentioned here for trace token usage -->\n"
            ),
        },
    )
    _set_mtime(repo / "docs/notes.md", 30)
    out, rc = _run(
        {"prompt": "trace the foobar_marker token usage", "cwd": str(repo)}
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "docs/notes.md" in listed, listed


def test_recent_mtime_boosts_score(tmp_path: Path) -> None:
    # Two files with identical path-name + content scores: the recently
    # touched one wins via mtime adjustment, the year-old one falls below
    # the emit floor entirely. Verifies both directions of the recency
    # signal in a single test.
    repo = _make_repo(
        tmp_path,
        {
            "src/alpha_one.py": "alpha alpha alpha",
            "src/alpha_two.py": "alpha alpha alpha",
        },
    )
    _set_mtime(repo / "src/alpha_one.py", 2)        # recent — +50
    _set_mtime(repo / "src/alpha_two.py", 365)      # stale  — -75
    out, rc = _run(
        {"prompt": "trace alpha implementation", "cwd": str(repo)}
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "src/alpha_one.py" in listed, listed
    assert "src/alpha_two.py" not in listed, listed


def test_records_emission_to_jsonl_log(tmp_path: Path) -> None:
    # The hook should append one JSONL row per emission to a sidecar log
    # so the user can grep what was surfaced over time. Self-contained:
    # no DB, no other-module dependency. Schema is asserted positionally
    # so a future schema change is caught loudly.
    repo = _make_repo(
        tmp_path,
        {"src/auth/login.py": "def login(): pass", "README.md": "Project readme"},
    )
    _set_mtime(repo / "src/auth/login.py", 30)
    log_path = tmp_path / "emissions.log"
    out, rc = _run(
        {"prompt": "fix the login flow in auth", "cwd": str(repo)},
        env_extra={"WIZARD_GRAPHIFY_SCOUT_LOG_PATH": str(log_path)},
    )
    assert rc == 0
    assert "src/auth/login.py" in out
    assert log_path.is_file(), f"emissions log was not created at {log_path}"

    rows = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert rows, "no rows in emissions log"
    last = rows[-1]
    assert set(last.keys()) >= {"ts", "cwd", "prompt_sha8", "mode", "n", "paths"}, last
    assert last["mode"] in ("shortlist", "exact")
    assert last["n"] == len(last["paths"])
    assert any("login.py" in p for p in last["paths"]), last
    assert isinstance(last["ts"], int) and last["ts"] > 0
    assert len(last["prompt_sha8"]) == 8


def test_emission_log_appends_across_runs(tmp_path: Path) -> None:
    # Multiple emissions must accumulate as separate JSONL rows — never
    # truncate. Lets the user track precision over a session window.
    repo = _make_repo(
        tmp_path,
        {"src/auth/login.py": "login flow"},
    )
    _set_mtime(repo / "src/auth/login.py", 30)
    log_path = tmp_path / "emissions.log"
    env = {"WIZARD_GRAPHIFY_SCOUT_LOG_PATH": str(log_path)}

    for prompt in (
        "fix the login flow in auth",
        "trace the login flow in auth",
        "audit the login flow in auth",
    ):
        out, rc = _run({"prompt": prompt, "cwd": str(repo)}, env_extra=env)
        assert rc == 0
        assert "src/auth/login.py" in out

    rows = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) == 3, rows
    # Each prompt should produce a distinct prompt_sha8.
    assert len({r["prompt_sha8"] for r in rows}) == 3, rows


def test_generic_exploration_query_includes_entry_points(tmp_path: Path) -> None:
    # A broad exploration query with no specific terms should still
    # surface canonical first-reads (CLAUDE.md, README.md, pyproject.toml,
    # etc.) via the entry-point top-up inside _select_paths. Same
    # shortlist mode — no separate "explore" mode — just additional
    # candidates for the existing SCOUT_HINT pack.
    repo = _make_repo(
        tmp_path,
        {
            "CLAUDE.md": "Project orchestrator notes",
            "README.md": "# Project",
            "pyproject.toml": "[project]\nname = \"x\"",
            # Filler file that should NOT match generic exploration terms.
            "src/internal/util.py": "def helper(): pass",
        },
    )
    out, rc = _run({"prompt": "Give me a tour of this repo", "cwd": str(repo)})
    assert rc == 0
    # Stays in regular shortlist rendering: no mode= attribute, SCOUT_HINT.
    assert 'mode="explore"' not in out, out
    assert "CANDIDATE_PATHS" in out, out
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "CLAUDE.md" in listed, listed
    assert "README.md" in listed, listed
    assert "pyproject.toml" in listed, listed


def test_generic_exploration_supplements_term_matches(tmp_path: Path) -> None:
    # When the prompt has both an exploration shape AND specific terms,
    # term-matched paths win the top slots; entry-points follow to fill
    # the remaining budget. Ensures we never demote a real lexical hit
    # in favour of a structural one.
    repo = _make_repo(
        tmp_path,
        {
            "CLAUDE.md": "Project orchestrator notes",
            "README.md": "# Project",
            "src/auth/login.py": "def login(): pass",
            "src/auth/session.py": "def session(): pass",
        },
    )
    out, rc = _run(
        {"prompt": "give me a tour of this repo's auth flow", "cwd": str(repo)}
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    # auth-matching files should rank ahead of CLAUDE.md / README.md.
    auth_idx = next(i for i, p in enumerate(listed) if "src/auth" in p)
    claude_idx = next(
        (i for i, p in enumerate(listed) if p == "CLAUDE.md"),
        len(listed),
    )
    assert auth_idx < claude_idx, listed
    # Both kinds of candidates should be present together.
    assert "CLAUDE.md" in listed, listed
    assert any("src/auth" in p for p in listed), listed


def test_specific_prompt_does_not_inject_entry_points(tmp_path: Path) -> None:
    # Narrow file-extension prompts hit the exact-path short-circuit. The
    # whole point of the short-circuit is to hand the model one confirmed
    # target, not a candidate list — entry-points must not be mixed in
    # there even when CLAUDE.md / README.md exist in the repo.
    repo = _make_repo(
        tmp_path,
        {
            "CLAUDE.md": "Project orchestrator notes",
            "README.md": "# Project",
            "src/auth/login.py": "def login(): pass",
        },
    )
    out, rc = _run(
        {"prompt": "fix the login flow in src/auth/login.py", "cwd": str(repo)}
    )
    assert rc == 0
    assert 'mode="exact"' in out, out
    assert "EXACT_MATCH" in out, out
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert listed == ["src/auth/login.py"], listed
    assert "CLAUDE.md" not in listed, listed
    assert "README.md" not in listed, listed


def test_narrow_prompt_does_not_inject_entry_points(tmp_path: Path) -> None:
    # The top-up only fires for *generic exploration* phrases. A narrow
    # task-shape prompt without those phrases stays untouched even when
    # the term-matched shortlist comes back short — so we don't dilute a
    # high-confidence one-file answer with five canonical first-reads.
    repo = _make_repo(
        tmp_path,
        {
            "CLAUDE.md": "Project orchestrator notes",
            "README.md": "# Project",
            "src/auth/login_flow.py": "def login_flow(): pass",
        },
    )
    out, rc = _run(
        {"prompt": "fix the login_flow in auth", "cwd": str(repo)}
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    # The narrow prompt should NOT pull entry-points in. That's the
    # discriminator vs. generic exploration prompts.
    assert "CLAUDE.md" not in listed, listed
    assert "README.md" not in listed, listed


def test_stopwords_dont_pull_in_cpp_files_via_content(tmp_path: Path) -> None:
    # Real-session canary on Serial_to_Google_Doc_topdown: a prompt like
    # "Give me a tour of this repo" used to surface 8 c_core/*.cpp files
    # because "this" content-matched every C++ method body at the score
    # cap (24 hits × 18 = 432). The filtered _prompt_terms now drops
    # English stop-words so they can't pre-fill the budget with noise,
    # leaving room for the entry-point top-up to surface CLAUDE.md /
    # README.md / etc.
    repo = _make_repo(
        tmp_path,
        {
            "CLAUDE.md": "Project notes",
            "README.md": "# Project",
            # Decoy file containing "this" 30+ times — the kind of C++
            # method body that used to win on stopword content-matches.
            "src/decoy.cpp": "void foo() {\n" + ("    this->x();\n" * 32) + "}\n",
        },
    )
    out, rc = _run({"prompt": "Give me a tour of this repo", "cwd": str(repo)})
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    # The decoy MUST NOT win on `"this"` matches — entry-points should
    # surface for this generic-exploration prompt.
    assert "src/decoy.cpp" not in listed, listed
    assert "CLAUDE.md" in listed, listed
    assert "README.md" in listed, listed


def test_generic_exploration_only_emits_existing_entry_points(tmp_path: Path) -> None:
    # When a repo only has README.md and lacks CLAUDE.md / pyproject etc.,
    # the top-up must include only files that actually exist — never
    # reference absent files. Guards against accidentally surfacing paths
    # the model would 404 on if it tried to read them.
    repo = _make_repo(
        tmp_path,
        {"README.md": "# Project"},
    )
    out, rc = _run(
        {"prompt": "give me an overview of this repo", "cwd": str(repo)}
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert listed == ["README.md"], listed
    assert "CLAUDE.md" not in listed, listed
    assert "pyproject.toml" not in listed, listed


def test_idf_downweights_common_tokens(tmp_path: Path) -> None:
    # Real-session canary: a prompt mixing one rare token (`graphify`) with
    # several common ones (`claude`, `tokens`) used to surface a flood of
    # research/handoff docs because each cleared the floor on multi-hit
    # common-token matches. With path-vocabulary IDF, common tokens grant
    # tiny weight (~1.0) and a single common-token match alone is below
    # the floor; rare-token matches dominate. mtimes are pinned to 30 days
    # ago to neutralize the recency boost that would otherwise lift decoys
    # above the floor on top of their tiny IDF score.
    files: dict[str, str] = {}
    # 30 decoy docs that match ONE common token in path (`claude`).
    for i in range(30):
        files[f"docs/research/claude_topic_{i:02d}.md"] = (
            "irrelevant body content\n"
        )
    # One narrow file that matches the rare tokens `graphify` and `hook`.
    files["src/mcp/graphify_scout_hook.py"] = (
        "graphify scout hook implementation\n"
    )
    repo = _make_repo(tmp_path, files)
    for rel in files:
        _set_mtime(repo / rel, 30)
    out, rc = _run(
        {"prompt": "explain the graphify hook for claude tokens", "cwd": str(repo)}
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert listed, out
    # The graphify file should rank first AND be the only emitted path:
    # decoys score ~26 (one common-token hit × IDF≈1.03 × 25), well below
    # the 50 floor. Without IDF (every hit = 25), a single claude match
    # would tie the floor exactly and 30 decoys would surface.
    assert listed[0] == "src/mcp/graphify_scout_hook.py", listed
    decoy_count = sum(1 for p in listed if "claude_topic" in p)
    assert decoy_count == 0, (
        f"common-token decoys should drop below the floor with IDF; "
        f"got {decoy_count} of {len(listed)} emitted: {listed}"
    )


def test_idf_table_cached_with_inventory(tmp_path: Path) -> None:
    # The IDF table is cached alongside the inventory in the same JSON
    # blob — both share the 5-minute TTL and the top-level-mtime
    # invalidation signature. Verifying the schema directly because we
    # rely on it for cache reuse across prompts within a session.
    repo = _make_repo(
        tmp_path,
        {
            "src/auth/login.py": "def login(): pass",
            "src/auth/session.py": "def session(): pass",
            "README.md": "Project",
        },
    )
    out, rc = _run({"prompt": "fix the login flow in auth", "cwd": str(repo)})
    assert rc == 0

    cache_dir = Path.home() / ".claude" / "cache" / "graphify_scout"
    assert cache_dir.is_dir(), cache_dir
    matching = [
        p for p in cache_dir.glob("*.json")
        if json.loads(p.read_text(encoding="utf-8")).get("root")
            == str(repo.resolve())
    ]
    assert matching, list(cache_dir.glob("*.json"))
    payload = json.loads(matching[0].read_text(encoding="utf-8"))
    assert isinstance(payload.get("inventory"), list), payload
    assert isinstance(payload.get("idf"), dict), payload
    idf = payload["idf"]
    assert idf, "idf table should not be empty for a non-empty repo"
    # Every value should be a finite float in (0, _IDF_CAP].
    for token, value in idf.items():
        assert isinstance(token, str)
        assert isinstance(value, (int, float))
        assert 0.0 < value <= 4.0 + 1e-6, (token, value)


def test_idf_falls_back_when_token_unknown(tmp_path: Path) -> None:
    # OOV / typo'd / never-seen prompt tokens get IDF=1.0 (neutral) so
    # path-substring scoring still fires at the historical 25-points-per-hit
    # rate. Asserts the hook neither crashes nor silently drops on tokens
    # absent from the IDF table.
    repo = _make_repo(
        tmp_path,
        {
            "src/auth/foo_bar_xyzzy_unique.py": "the unique module body",
        },
    )
    out, rc = _run(
        {
            "prompt": "investigate the foo_bar_xyzzy_unique module",
            "cwd": str(repo),
        }
    )
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    assert "src/auth/foo_bar_xyzzy_unique.py" in listed, listed


def _write_transcript(path: Path, read_paths: list[str]) -> None:
    """Build a minimal Claude Code-style JSONL transcript whose last
    assistant turn contains Read tool_use blocks for the given paths."""
    rows = []
    rows.append(json.dumps({"type": "user", "message": {"content": [
        {"type": "text", "text": "earlier prompt"}
    ]}}))
    rows.append(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Read", "input": {"file_path": p}}
        for p in read_paths
    ]}}))
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def test_anaphora_boost_prepends_recent_reads(tmp_path: Path) -> None:
    # The hook is stateless — a follow-up prompt like "now test it"
    # would otherwise have no way to inherit the file the model just
    # Read. With transcript_path provided, the most recent assistant
    # turn's Read paths get prepended to the SCOUT_HINT pack.
    repo = _make_repo(
        tmp_path / "repo",
        {
            "src/auth/login.py": "def login(): pass",
            "src/billing/charges.py": "def charge(): pass",
            "tests/test_login.py": "def test_login(): pass",
        },
    )
    transcript = tmp_path / "session.jsonl"
    _write_transcript(transcript, ["src/auth/login.py"])
    payload = {
        "prompt": "now test it more thoroughly",
        "cwd": str(repo),
        "transcript_path": str(transcript),
    }
    env = os.environ.copy()
    env.pop("WIZARD_GRAPHIFY_SCOUT", None)
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True, text=True, env=env, timeout=15,
    )
    assert proc.returncode == 0
    listed = [
        line.strip().lstrip("- ")
        for line in proc.stdout.splitlines()
        if line.startswith("- ")
    ]
    assert listed, proc.stdout
    # The transcript-recent path should be the FIRST entry — anaphora
    # boost prepends it ahead of any term-matched candidates.
    assert listed[0] == "src/auth/login.py", listed


def test_anaphora_boost_picks_up_edit_calls(tmp_path: Path) -> None:
    # Edit / Write are stronger anaphora signals than Read — when the
    # user says "test it" / "improve the feature", the file under
    # ACTIVE MODIFICATION is more likely the referent than a file merely
    # read for context. Verify Edit-shaped tool_use blocks get extracted
    # alongside Read.
    repo = _make_repo(
        tmp_path / "repo",
        {"src/mcp/hooks/graphify_scout_hook.py": "# the feature under edit"},
    )
    transcript = tmp_path / "session.jsonl"
    rows = [
        json.dumps({"type": "user", "message": {"content": [
            {"type": "text", "text": "earlier prompt"}
        ]}}),
        json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Edit", "input": {
                "file_path": "src/mcp/hooks/graphify_scout_hook.py",
                "old_string": "x", "new_string": "y",
            }}
        ]}}),
    ]
    transcript.write_text("\n".join(rows) + "\n", encoding="utf-8")
    payload = {
        "prompt": "now test the feature on a real task",
        "cwd": str(repo),
        "transcript_path": str(transcript),
    }
    env = os.environ.copy()
    env.pop("WIZARD_GRAPHIFY_SCOUT", None)
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True, text=True, env=env, timeout=15,
    )
    assert proc.returncode == 0
    listed = [
        line.strip().lstrip("- ")
        for line in proc.stdout.splitlines()
        if line.startswith("- ")
    ]
    # The recently-edited file should be slot 1 — anaphora boost picks
    # it up via the Edit tool_use block.
    assert listed and listed[0] == "src/mcp/hooks/graphify_scout_hook.py", listed


def test_anaphora_boost_no_transcript_path(tmp_path: Path) -> None:
    # When transcript_path is absent (e.g. `claude -p` runs without
    # session persistence), the hook must continue to work normally —
    # the boost just doesn't fire. No crash, no missing pack.
    repo = _make_repo(
        tmp_path,
        {"src/auth/login.py": "def login(): pass"},
    )
    out, rc = _run({"prompt": "fix the login flow in auth", "cwd": str(repo)})
    assert rc == 0
    assert "src/auth/login.py" in out


def test_anaphora_boost_transcript_with_no_reads(tmp_path: Path) -> None:
    # A transcript whose last assistant turn contains only non-Read
    # tool_use blocks (Bash, Edit, etc.) yields no anaphora boost — the
    # pack is identical to what term matching would produce on its own.
    repo = _make_repo(
        tmp_path / "repo",
        {"src/auth/login.py": "def login(): pass"},
    )
    transcript = tmp_path / "session.jsonl"
    rows = [
        json.dumps({"type": "user", "message": {"content": [{"type": "text", "text": "x"}]}}),
        json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}
        ]}}),
    ]
    transcript.write_text("\n".join(rows) + "\n", encoding="utf-8")
    payload = {
        "prompt": "fix the login flow in auth",
        "cwd": str(repo),
        "transcript_path": str(transcript),
    }
    env = os.environ.copy()
    env.pop("WIZARD_GRAPHIFY_SCOUT", None)
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True, text=True, env=env, timeout=15,
    )
    assert proc.returncode == 0
    assert "src/auth/login.py" in proc.stdout


def test_path_match_is_whole_word_not_substring(tmp_path: Path) -> None:
    # Real-session canary: a prompt like "improve repo exploration" used to
    # surface c_core/*report*.cpp files because the path-substring matcher
    # credited "repo" → "report". Whole-word component matching kills that
    # false positive — components are split on [/\._-] and the prompt token
    # must equal a component, not appear inside one.
    repo = _make_repo(
        tmp_path,
        {
            "src/repo/index.py": "real repo dir content\n",
            "src/c_core_report_facades.cpp": "// audit report facades, no repo here\n",
        },
    )
    _set_mtime(repo / "src/repo/index.py", 30)
    _set_mtime(repo / "src/c_core_report_facades.cpp", 30)
    out, rc = _run({"prompt": "explore the repo for audit", "cwd": str(repo)})
    assert rc == 0
    listed = [
        line.strip().lstrip("- ")
        for line in out.splitlines()
        if line.startswith("- ")
    ]
    # The genuine "repo" component path should win; the c_core_report file
    # should NOT be credited for the "repo" prompt token via substring.
    assert "src/repo/index.py" in listed, listed
    assert "src/c_core_report_facades.cpp" not in listed, listed


def _run_pretooluse(
    tool_name: str,
    repo: Path,
    home: Path,
    env_extra: dict | None = None,
) -> tuple[str, int]:
    """Fire the hook with a PreToolUse-shaped payload. Returns (stdout, rc).
    Routes the per-cwd quota cache to ``home`` so each test gets isolated
    counter state."""
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": {},
        "cwd": str(repo),
    }
    env = os.environ.copy()
    env.pop("WIZARD_GRAPHIFY_SCOUT", None)
    env["USERPROFILE"] = str(home)
    env["HOMEDRIVE"] = ""
    env["HOMEPATH"] = str(home)
    env["HOME"] = str(home)
    # Dedup respects this kill-switch — tests that fire the hook N times
    # with identical content (quota tests, "always emits" tests) need
    # every call to emit. Production dedup is verified separately.
    env["WIZARD_HOOK_DEDUP_DISABLE"] = "1"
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


def test_pretooluse_agent_always_emits(tmp_path: Path) -> None:
    # Agent / Explore subagent dispatches are expensive (~70k tokens) so
    # the hint fires on every call regardless of frequency. Verify the
    # JSON shape matches Claude Code's PreToolUse contract.
    repo = _make_repo(tmp_path / "repo", {
        "CLAUDE.md": "Project notes",
        "AGENTS.md": "Agent notes",
        "README.md": "# Project",
    })
    home = tmp_path / "home"
    home.mkdir()
    for _ in range(5):
        out, rc = _run_pretooluse("Agent", repo, home)
        assert rc == 0
        assert out.strip(), f"expected non-empty hint on every Agent call: {out!r}"
        payload = json.loads(out)
        assert payload["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
        ctx = payload["hookSpecificOutput"]["additionalContext"]
        assert "CLAUDE.md" in ctx
        assert "README.md" in ctx


def test_pretooluse_glob_within_quota(tmp_path: Path) -> None:
    # First 3 Glob calls per (cwd, hour) get a hint; the 4th onward does
    # not. Glob analysis on 602 sessions showed median=2 calls/session,
    # so the first 3 cover the bulk of opening-exploration cases.
    repo = _make_repo(tmp_path / "repo", {
        "CLAUDE.md": "Project notes",
        "README.md": "# Project",
    })
    home = tmp_path / "home"
    home.mkdir()
    emitted = []
    for i in range(5):
        out, rc = _run_pretooluse("Glob", repo, home)
        assert rc == 0
        emitted.append(bool(out.strip()))
    assert emitted[:3] == [True, True, True], emitted
    assert emitted[3:] == [False, False], emitted


def test_pretooluse_grep_quota_independent_from_glob(tmp_path: Path) -> None:
    # Grep is heavily iterative (median 7 calls/session, p90=26). Its
    # quota is independent of Glob's so a session can get up to 3 Glob
    # hints AND 3 Grep hints in the same hour.
    repo = _make_repo(tmp_path / "repo", {
        "CLAUDE.md": "Project notes",
        "README.md": "# Project",
    })
    home = tmp_path / "home"
    home.mkdir()
    # Exhaust Glob quota.
    for _ in range(3):
        out, rc = _run_pretooluse("Glob", repo, home)
        assert rc == 0 and out.strip()
    # Glob is now silent.
    out, rc = _run_pretooluse("Glob", repo, home)
    assert rc == 0 and not out.strip()
    # Grep quota is fresh.
    out, rc = _run_pretooluse("Grep", repo, home)
    assert rc == 0 and out.strip(), out


def test_pretooluse_unrelated_tool_passthrough(tmp_path: Path) -> None:
    # Tools other than Glob/Grep/Agent/Task are not exploration intent —
    # the hook must pass through silently so it doesn't add latency or
    # context to Read, Edit, Bash, etc.
    repo = _make_repo(tmp_path / "repo", {
        "CLAUDE.md": "x",
        "README.md": "# y",
    })
    home = tmp_path / "home"
    home.mkdir()
    for tool in ("Read", "Edit", "Bash", "Write", "TodoWrite"):
        out, rc = _run_pretooluse(tool, repo, home)
        assert rc == 0
        assert out.strip() == "", (tool, out)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
