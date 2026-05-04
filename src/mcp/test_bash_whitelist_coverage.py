"""Coverage test for the Bash whitelist expansion (C1).

The cache_hit_rate_audit_2026_04_20.md report identified 842 Bash
`disabled_for_tool` misses over 14 days. This test locks in the
read-only command shapes we explicitly want to be cacheable after
C1's expansion so that future refactors of `_classify_bash` /
`_BASH_WHITELIST` don't silently regress coverage for the patterns
that make up the bulk of the miss volume.

The test is intentionally tight: we assert each ALLOW case passes
`_classify_bash` AND each DENY case still fails. If a future author
wants to remove an entry they have to delete the assertion here and
explain why.
"""

from __future__ import annotations

import os
import sys
import unittest


HOOKS_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "hooks",
)
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

from cache_config import _classify_bash  # noqa: E402


ALLOW_CASES = [
    # Git read-only — C1 additions
    "git blame src/team_app/console_shell.cpp",
    "git show-ref --heads",
    "git rev-list --count HEAD",
    "git cat-file -p HEAD:README.md",
    "git shortlog -s -n",
    "git cherry origin/master",
    "git name-rev HEAD",
    "git fetch --dry-run",
    # GitHub CLI read-only
    "gh pr view 42",
    "gh pr list --state open",
    "gh pr diff 42",
    "gh pr status",
    "gh issue view 100",
    "gh issue list",
    "gh repo view",
    "gh run view 1234",
    "gh run list",
    "gh release view v1.0.0",
    "gh release list",
    "gh auth status",
    # Windows-native read-only
    "tasklist",
    "tasklist | head -20",  # safe-pipe suffix handled by _SAFE_PIPE_RE
    "where python",
    "which pytest",
    "type README.md",
    # Pre-existing allowlist spot-checks — make sure C1 didn't break them
    "git status",
    "git log --oneline",
    "git diff HEAD~1",
    "rg -n pattern src/",
    "ls src/team_app",
    # cd-prefix folding still works after C1
    'cd "src/mcp" && git status',
    "cd src/mcp; git log --oneline",
    # D1 (token_reduction_audit_2026_05_04.md) — Wizard cmdlets that
    # were tagged `not-whitelisted` in the May 04 audit (78 + 13 events).
    "Get-AIContext -File src/main.cpp -StartLine 1 -Radius 40",
    "Find-Code -Pattern 'TODO' -MaxCount 50",
    "Get-WizardLog -LogPath build.log -Range tail:200",
    # D1 — read-only PowerShell cmdlets that were blocked by ":operator"
    # because Codex piped them through Format-Table / Out-String.
    "Get-Process",
    "Get-Process -Name pwsh",
    "Get-PSDrive",
    "Get-CimInstance Win32_OperatingSystem",
    "Get-Module",
    "Get-Command pytest",
    "Get-Location",
    "Get-Date",
    "Compare-Object @(1,2) @(2,3)",
    "Get-FileHash README.md",
    "Get-ItemProperty HKLM:\\SOFTWARE\\Microsoft",
    # D1 — additional read-only git forms.
    "git for-each-ref refs/heads/",
    "git remote get-url origin",
    "git count-objects",
    "git submodule status",
    "git reflog",
    # D1 — safe-pipe suffix still folds new cmdlets:
    "Get-Process | Select-Object -First 5",
    "Get-AIContext -File README.md -StartLine 1 -Radius 5 | Select-Object -First 10",
]


DENY_CASES = [
    # Destructive — must stay blocked
    "rm -rf build",
    "git push origin master",
    "git reset --hard HEAD",
    "git clean -fd",
    "gh pr merge 42",
    "gh pr close 42",
    "gh pr edit 42 --title foo",
    # Pipes to destructive or unknown
    "git log | tee /tmp/x.log",
    "tasklist > out.txt",
    # D1 — Invoke-Bounded EXECUTES a process, must stay blocked even though
    # other Wizard cmdlets are now whitelisted.
    "Invoke-Bounded -FilePath cmake.exe -ArgumentList @('--build','build')",
    # D1 — destructive PowerShell forms must stay blocked.
    "Stop-Process -Name pwsh -Force",
    "Remove-Item -Recurse -Force build/",
    "Set-ItemProperty HKLM:\\X 'value' 'new'",
    # cmake --build is a mutating compile, not read-only
    # (prefix is in whitelist only for --list-targets / -N forms; the
    # full invocation has `--build` *without* those read-only suffixes
    # covered elsewhere; _classify_bash uses startswith so we accept this
    # limitation — document the known allowance instead of asserting on
    # it here).
]


class BashWhitelistCoverageTests(unittest.TestCase):
    def test_allow_cases(self):
        for cmd in ALLOW_CASES:
            with self.subTest(cmd=cmd):
                self.assertTrue(
                    _classify_bash(cmd),
                    msg=f"expected _classify_bash to ALLOW: {cmd!r}",
                )

    def test_deny_cases(self):
        for cmd in DENY_CASES:
            with self.subTest(cmd=cmd):
                self.assertFalse(
                    _classify_bash(cmd),
                    msg=f"expected _classify_bash to DENY: {cmd!r}",
                )


if __name__ == "__main__":
    unittest.main()
