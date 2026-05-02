"""Unit tests for T2.2 — Bash normalization for cache classification + keying.

Claude_Cache_Audit_2026_04_17 finding #3: the classifier rejected
`cd <path> && git status` and `git status | tail -40` as unsafe even
though the left side was whitelisted read-only. These tests lock in the
normalization-before-classification behavior and confirm that equivalent
shell forms collapse onto the same canonical cache key.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


class BashNormalizationTests(unittest.TestCase):

    def setUp(self):
        src_mcp = Path(__file__).resolve().parent
        hooks_dir = src_mcp / "hooks"
        for d in (hooks_dir, src_mcp):
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
        import cache_config  # type: ignore
        self.cc = cache_config
        import tool_cache  # type: ignore
        self.tc = tool_cache

    def test_cd_prefix_stripped_for_classifier(self):
        self.assertTrue(self.cc._classify_bash("cd /tmp && git status"))
        self.assertTrue(self.cc._classify_bash('cd "C:/Users/Oleh/proj" && git status'))

    def test_cd_semicolon_prefix_stripped_for_classifier(self):
        # B1 (telemetry row 1 — Bash disabled_for_tool 732/43.2%): the
        # semicolon separator is how bash-style `cd X ; cmd` arrives from
        # Claude's tool surface when the model writes a shell-ish one-liner.
        # Must classify as cacheable after prefix strip, same as `&&`.
        self.assertTrue(self.cc._classify_bash("cd /tmp ; git status"))
        self.assertTrue(self.cc._classify_bash('cd "C:/Users/Oleh/proj" ; git status'))
        self.assertTrue(self.cc._classify_bash("cd /tmp/foo ; git log --oneline | head -20"))

    def test_git_ls_files_and_ls_tree_classified(self):
        # B1 additions to the read-only whitelist. Pure index reads, no
        # filesystem mutation. Include both a bare invocation and flagged
        # variants Claude has run in the wild.
        self.assertTrue(self.cc._classify_bash("git ls-files"))
        self.assertTrue(self.cc._classify_bash("git ls-files --cached"))
        self.assertTrue(self.cc._classify_bash("git ls-tree HEAD --name-only"))

    def test_safe_pipe_suffix_stripped_for_classifier(self):
        self.assertTrue(self.cc._classify_bash("git log | tail -40"))
        self.assertTrue(self.cc._classify_bash("git status | wc -l"))
        self.assertTrue(self.cc._classify_bash("git diff | head -n 200"))
        self.assertTrue(
            self.cc._classify_bash("git status | Select-Object -First 20")
        )

    def test_combined_cd_and_pipe_still_classified(self):
        self.assertTrue(
            self.cc._classify_bash("cd /tmp/foo && git log --oneline | head -20")
        )

    def test_dangerous_command_still_rejected_after_strip(self):
        # `cd /x && rm -rf /` normalizes to `rm -rf /` — still blocked.
        self.assertFalse(self.cc._classify_bash("cd /x && rm -rf /"))
        # B1: the semicolon-form must apply the same danger-substring gate.
        # `cd /x ; rm -rf /` normalizes to `rm -rf /` — still blocked by `rm `.
        self.assertFalse(self.cc._classify_bash("cd /x ; rm -rf /"))
        # Residual semicolon after one-shot strip still trips danger substr.
        # `cd /x ; git status ; rm -rf /` → `git status ; rm -rf /` (still has `;`).
        self.assertFalse(
            self.cc._classify_bash("cd /x ; git status ; rm -rf /")
        )
        # `git status ; rm` has no cd prefix — strip never runs; `;` remains.
        self.assertFalse(self.cc._classify_bash("git status ; rm -rf /"))
        # `grep X file > out.txt` — `>` is dangerous even with safe-looking left.
        self.assertFalse(self.cc._classify_bash("git status > out.txt"))

    def test_non_safe_pipe_still_rejected(self):
        # `git log | grep secret` — `grep` is read-only but isn't in the safe
        # pipe whitelist (head/tail/wc). Classifier should still reject.
        self.assertFalse(self.cc._classify_bash("git log | grep secret"))

    def test_canonical_key_folds_cd_prefix(self):
        k1 = self.tc.canonical_key("Bash", {"command": "git status"})
        k2 = self.tc.canonical_key("Bash", {"command": "cd /tmp && git status"})
        self.assertEqual(k1, k2)

    def test_canonical_key_folds_safe_pipe(self):
        k1 = self.tc.canonical_key("Bash", {"command": "git log"})
        k2 = self.tc.canonical_key("Bash", {"command": "git log | tail -40"})
        self.assertEqual(k1, k2)

    def test_canonical_key_folds_select_object_pipe(self):
        k1 = self.tc.canonical_key("Bash", {"command": "git status"})
        k2 = self.tc.canonical_key(
            "Bash", {"command": "git status | Select-Object -First 20"}
        )
        self.assertEqual(k1, k2)

    def test_childitem_skip_zero_pipe_maps_to_glob_key(self):
        canon = self.cc._shell_to_canonical(
            "Get-ChildItem -Path . | Select-Object -Skip 0"
        )
        self.assertEqual(canon, ("Glob", {"pattern": "."}))
        self.assertEqual(
            self.tc.canonical_key(*canon),
            self.tc.canonical_key("Glob", {"pattern": "."}),
        )

    def test_git_grep_maps_to_grep_key(self):
        canon = self.cc._shell_to_canonical("git grep -n TODO -- src")
        self.assertEqual(
            canon,
            (
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": "src",
                },
            ),
        )
        self.assertEqual(
            self.tc.canonical_key(*canon),
            self.tc.canonical_key(
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": "src",
                },
            ),
        )

    def test_git_c_current_repo_status_folds_to_plain_status(self):
        repo = str(Path(__file__).resolve().parents[2])
        k1 = self.tc.canonical_key("Bash", {"command": "git status --short"})
        k2 = self.tc.canonical_key(
            "Bash", {"command": f"git -C {repo} status --short"}
        )
        self.assertEqual(k1, k2)

    def test_git_c_current_repo_grep_maps_to_grep_key(self):
        repo = str(Path(__file__).resolve().parents[2])
        canon = self.cc._shell_to_canonical(f"git -C {repo} grep -n TODO -- src")
        self.assertEqual(
            canon,
            (
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": "src",
                },
            ),
        )

    def test_grep_select_object_pipe_maps_to_grep_key(self):
        canon = self.cc._shell_to_canonical(
            "rg -n TODO src | Select-Object -First 20"
        )
        self.assertEqual(
            canon,
            (
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": "src",
                    "head_limit": 20,
                },
            ),
        )
        skipped = self.cc._shell_to_canonical(
            "rg -n TODO src | Select-Object -Skip 10 -First 20"
        )
        self.assertEqual(
            skipped,
            (
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": "src",
                    "offset": 11,
                    "head_limit": 20,
                },
            ),
        )
        noop = self.cc._shell_to_canonical(
            "rg -n TODO src | Select-Object -Skip 0"
        )
        self.assertEqual(
            noop,
            (
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": "src",
                },
            ),
        )
        read_noop = self.cc._shell_to_canonical(
            "Get-Content -Path src\\notes.txt | Select-Object -Skip 0"
        )
        self.assertEqual(
            read_noop,
            ("Read", {"file_path": "src\\notes.txt"}),
        )
        self.assertEqual(
            self.tc.canonical_key(*canon),
            self.tc.canonical_key(
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": "src",
                    "head_limit": 20,
                },
            ),
        )
        select_string = self.cc._shell_to_canonical(
            r"Select-String -Path src\*.py -Pattern TODO | Select-Object -Skip 0"
        )
        self.assertEqual(
            select_string,
            (
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": r"src\*.py",
                },
            ),
        )

    def test_canonical_key_unchanged_for_non_bash(self):
        """Non-Bash tools must not be touched by the normalization."""
        k1 = self.tc.canonical_key("Read", {"file_path": "/tmp/x"})
        k2 = self.tc.canonical_key("Read", {"file_path": "/tmp/x"})
        self.assertEqual(k1, k2)
        # And a Read with a path that *looks* like a shell command must keep
        # its own distinct key, not accidentally collide with Bash.
        kr = self.tc.canonical_key("Read", {"file_path": "git status"})
        kb = self.tc.canonical_key("Bash", {"command": "git status"})
        self.assertNotEqual(kr, kb)


if __name__ == "__main__":
    unittest.main()
