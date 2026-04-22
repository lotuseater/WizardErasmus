"""Unit tests for T3.1 — aspect-verifier chain in commit_guard_hook.

Covers:
- Secrets critic (blocking) for AWS, OpenAI, GitHub, Slack, PEM
- Test-coverage critic (non-blocking) with matching-stem and smart_test fallback
- Scope-bounded critic (non-blocking) with line/file/dir thresholds + keyword bypass
- 2/3 voting semantics

Critic functions are pure — tests construct synthetic diffs and state dicts
and invoke them directly. No subprocess / no filesystem beyond importlib.
"""

from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path


def _diff_header(path: str, added: int = 2, removed: int = 0) -> str:
    """Build a minimal `git diff --cached` header line for `path`."""
    return f"diff --git a/{path} b/{path}\nindex 0000000..1111111 100644\n--- a/{path}\n+++ b/{path}\n"


def _fake_diff(files_with_adds: dict[str, list[str]],
               removed_per_file: dict[str, list[str]] | None = None) -> str:
    """Synthesize a git-diff-like string from `{path: [added_lines]}`."""
    removed_per_file = removed_per_file or {}
    chunks = []
    for path, adds in files_with_adds.items():
        chunks.append(_diff_header(path))
        chunks.append("@@ -1,0 +1,{n} @@\n".format(n=max(1, len(adds))))
        for line in adds:
            chunks.append("+" + line + "\n")
        for line in removed_per_file.get(path, []):
            chunks.append("-" + line + "\n")
    return "".join(chunks)


class CommitGuardVerifierTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        here = Path(__file__).resolve().parent
        if str(here) not in sys.path:
            sys.path.insert(0, str(here))
        import commit_guard_hook  # type: ignore
        cls.g = commit_guard_hook

    # ---- Critic 1: secrets ----

    def test_clean_diff_all_critics_pass(self):
        diff = _fake_diff({
            "src/mcp/wizard_db.py": ["def helper():", "    return 42"],
            "src/mcp/test_wizard_db.py": ["def test_helper():", "    assert True"],
        })
        state = {"smart_test": time.time() - 10}
        result = self.g._run_verifier_chain(diff, "fix: helper returns 42", state, time.time())
        self.assertEqual(result["decision"], "allow", msg=result)

    def test_aws_access_key_is_blocking(self):
        diff = _fake_diff({
            "config.py": ["AWS_KEY = 'AKIAIOSFODNN7EXAMPLE'"],
        })
        r = self.g._verify_secrets_scan(diff)
        self.assertFalse(r["passed"])
        self.assertTrue(r["blocking"])
        self.assertIn("AWS", r["reason"])
        # And the chain surfaces deny
        chain = self.g._run_verifier_chain(diff, "cfg", {}, time.time())
        self.assertEqual(chain["decision"], "deny")

    def test_openai_sk_key_is_blocking(self):
        diff = _fake_diff({
            "secrets.py": ["TOKEN = 'sk-abcdefghijklmnopqrstuvwx12'"],
        })
        r = self.g._verify_secrets_scan(diff)
        self.assertFalse(r["passed"])
        self.assertTrue(r["blocking"])
        chain = self.g._run_verifier_chain(diff, "add token", {}, time.time())
        self.assertEqual(chain["decision"], "deny")

    def test_github_token_is_blocking(self):
        diff = _fake_diff({
            "ci.yml": ["GH_TOKEN=ghp_" + "a" * 36],
        })
        r = self.g._verify_secrets_scan(diff)
        self.assertTrue(r["blocking"])

    def test_pem_private_key_is_blocking(self):
        diff = _fake_diff({
            "keys.py": ["-----BEGIN RSA PRIVATE KEY-----"],
        })
        r = self.g._verify_secrets_scan(diff)
        self.assertTrue(r["blocking"])

    def test_secret_in_test_file_is_skipped(self):
        # Test fixtures legitimately contain example secrets — scanner must skip them.
        diff = _fake_diff({
            "src/mcp/test_creds.py": ["FIXTURE = 'AKIAIOSFODNN7EXAMPLE'"],
        })
        r = self.g._verify_secrets_scan(diff)
        self.assertTrue(r["passed"])
        self.assertFalse(r["blocking"])

    def test_secret_in_tests_dir_is_skipped(self):
        diff = _fake_diff({
            "tests/fixtures/keys.py": ["FIXTURE = 'AKIAIOSFODNN7EXAMPLE'"],
        })
        r = self.g._verify_secrets_scan(diff)
        self.assertTrue(r["passed"])

    def test_secret_only_on_added_lines(self):
        # A secret on a '-' (removed) line must not trigger blocking,
        # because the user is REMOVING the secret.
        diff = (
            _diff_header("creds.py")
            + "@@ -1,1 +1,0 @@\n"
            + "-AWS_KEY = 'AKIAIOSFODNN7EXAMPLE'\n"
        )
        r = self.g._verify_secrets_scan(diff)
        self.assertTrue(r["passed"])
        self.assertFalse(r["blocking"])

    # ---- Critic 2: test coverage ----

    def test_matching_test_file_staged_passes(self):
        diff = _fake_diff({
            "src/mcp/wizard_db.py": ["new code"],
            "src/mcp/test_wizard_db.py": ["new test"],
        })
        r = self.g._verify_test_coverage(diff, {}, time.time())
        self.assertTrue(r["passed"])

    def test_no_test_and_no_smart_test_fails(self):
        diff = _fake_diff({
            "src/mcp/wizard_db.py": ["new code"],
        })
        r = self.g._verify_test_coverage(diff, {}, time.time())
        self.assertFalse(r["passed"])
        self.assertFalse(r["blocking"])

    def test_recent_smart_test_satisfies_coverage(self):
        diff = _fake_diff({
            "src/mcp/wizard_db.py": ["new code"],
        })
        now = time.time()
        state = {"smart_test": now - 120}
        r = self.g._verify_test_coverage(diff, state, now)
        self.assertTrue(r["passed"])

    def test_stale_smart_test_does_not_satisfy_coverage(self):
        diff = _fake_diff({
            "src/mcp/wizard_db.py": ["new code"],
        })
        now = time.time()
        state = {"smart_test": now - 10_000}  # older than VERIFIER_MAX_TEST_AGE
        r = self.g._verify_test_coverage(diff, state, now)
        self.assertFalse(r["passed"])

    def test_cpp_header_matched_by_any_tests_dir_fallback(self):
        diff = _fake_diff({
            "src/team_app/app_window.h": ["new sig"],
            "tests/unit/team_app_automation_controller_test.cpp": ["new test"],
        })
        r = self.g._verify_test_coverage(diff, {}, time.time())
        self.assertTrue(r["passed"], msg=r)

    def test_docs_only_change_skips_coverage_critic(self):
        diff = _fake_diff({
            "docs/plan.md": ["new plan"],
        })
        r = self.g._verify_test_coverage(diff, {}, time.time())
        self.assertTrue(r["passed"])
        self.assertIn("no source files", r["reason"])

    # ---- Critic 3: scope ----

    def test_small_diff_within_scope(self):
        diff = _fake_diff({
            "src/mcp/x.py": ["a", "b", "c"],
        })
        r = self.g._verify_scope_bounded(diff, "fix small")
        self.assertTrue(r["passed"])

    def test_huge_diff_without_keyword_fails(self):
        adds = [f"line {i}" for i in range(600)]
        diff = _fake_diff({"src/mcp/huge.py": adds})
        r = self.g._verify_scope_bounded(diff, "fix something")
        self.assertFalse(r["passed"])
        self.assertFalse(r["blocking"])
        self.assertIn("scope", r["reason"])

    def test_huge_diff_with_refactor_keyword_passes(self):
        adds = [f"line {i}" for i in range(600)]
        diff = _fake_diff({"src/mcp/huge.py": adds})
        r = self.g._verify_scope_bounded(diff, "refactor: extract helpers across module")
        self.assertTrue(r["passed"])

    def test_many_files_fails_without_keyword(self):
        files = {f"src/mcp/f{i}.py": ["x"] for i in range(12)}
        diff = _fake_diff(files)
        r = self.g._verify_scope_bounded(diff, "routine fix")
        self.assertFalse(r["passed"])

    def test_many_top_dirs_fails_without_keyword(self):
        files = {
            "src/one.py": ["a"],
            "tests/two.py": ["b"],
            "docs/three.md": ["c"],
            "research/four.md": ["d"],
            "scripts/five.py": ["e"],
        }
        diff = _fake_diff(files)
        r = self.g._verify_scope_bounded(diff, "quick touch")
        self.assertFalse(r["passed"])

    # ---- 2/3 voting semantics ----

    def test_two_of_three_allows_with_note(self):
        # Clean diff but no test staged and no smart_test → only coverage fails,
        # secrets + scope both pass → quorum 2/3 → allow.
        diff = _fake_diff({"src/mcp/plain.py": ["only code, no test"]})
        r = self.g._run_verifier_chain(diff, "small fix", {}, time.time())
        self.assertEqual(r["decision"], "allow")
        self.assertIn("tests", r["reason"])  # mentions the non-blocking concern

    def test_only_one_of_three_passes_asks(self):
        # coverage fails (no test, no smart_test)
        # scope fails (big + no keyword)
        # secrets passes
        adds = [f"line {i}" for i in range(600)]
        diff = _fake_diff({"src/mcp/huge.py": adds})
        r = self.g._run_verifier_chain(diff, "small fix", {}, time.time())
        self.assertEqual(r["decision"], "ask")
        self.assertIn("secrets", r["reason"])  # passed list mentions secrets

    def test_blocking_critic_wins_over_quorum(self):
        # Even if 2/3 would pass, a blocking secret forces deny.
        diff = _fake_diff({
            "src/mcp/wizard_db.py": ["def f(): return 1", "AWS = 'AKIAIOSFODNN7EXAMPLE'"],
            "src/mcp/test_wizard_db.py": ["def test_f(): assert True"],
        })
        r = self.g._run_verifier_chain(diff, "fix: harmless", {}, time.time())
        self.assertEqual(r["decision"], "deny")

    def test_runtime_artifact_paths_are_blocking(self):
        diff = _fake_diff({
            "data/runtime/cache_stats.json": ['{"hits": 1}'],
            "src/mcp/test_tool_cache.py": ["def test_ok(): assert True"],
        })
        r = self.g._run_verifier_chain(diff, "fix: harmless", {}, time.time())
        self.assertEqual(r["decision"], "deny")
        self.assertIn("live runtime artifacts staged", r["reason"])

    # ---- Helper round-trips ----

    def test_extract_commit_message_m_flag(self):
        cmd = 'git commit -m "refactor: extract helpers"'
        self.assertEqual(
            self.g._extract_commit_message(cmd), "refactor: extract helpers")

    def test_extract_commit_message_heredoc(self):
        cmd = (
            "git commit -m \"$(cat <<'EOF'\n"
            "refactor: extract helpers\n\n"
            "longer body here\n"
            "EOF\n"
            ")\""
        )
        self.assertIn("refactor: extract helpers",
                      self.g._extract_commit_message(cmd))

    def test_is_test_file_detection(self):
        self.assertTrue(self.g._is_test_file("src/mcp/test_x.py"))
        self.assertTrue(self.g._is_test_file("tests/unit/foo.cpp"))
        self.assertTrue(self.g._is_test_file("src/x_test.py"))
        self.assertFalse(self.g._is_test_file("src/mcp/wizard_db.py"))


if __name__ == "__main__":
    unittest.main()
