"""Unit tests for bash_bloat_guard_hook.

Covers:
- Commands that MUST be blocked (recursive ls/find/grep/Get-ChildItem)
- Commands that MUST pass (narrow forms, rg, WIZARD_NO_LIMIT override)
- Non-Bash tools pass through
- Malformed stdin exits allow (fail-open)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


HOOK_PATH = (
    Path(__file__).resolve().parent
    / "hooks"
    / "bash_bloat_guard_hook.py"
)


def run_hook(payload: dict) -> tuple[int, dict | None]:
    r = subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=10,
    )
    try:
        out = json.loads(r.stdout) if r.stdout.strip() else None
    except json.JSONDecodeError:
        out = None
    return r.returncode, out


def bash_event(command: str) -> dict:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }


BLOCK_CASES = [
    "ls -R",
    "ls -Ral",
    "ls -laR src/",
    "  ls  -R  src ",
    "ls --recursive",
    "Get-ChildItem -Recurse",
    "Get-ChildItem src -Recurse",
    "gci -recurse",
    "dir /s",
    "dir src /s",
    "grep -r pattern .",
    "grep -R foo /",
    "find .",
    "find . ",
    "find ./",
]

ALLOW_CASES = [
    # Narrow forms
    "ls src/",
    "ls -la src/",
    "Get-ChildItem src",
    "gci src",
    "dir src",
    "find . -name '*.py'",
    "find . -type f",
    "find . -maxdepth 2",
    "find src/mcp -type f",
    "grep -r --include='*.py' pattern .",
    "rg pattern",
    "rg -n pattern src/",
    # Override marker
    "# WIZARD_NO_LIMIT\nls -R",
    "ls -R # WIZARD_NO_LIMIT",
    # Non-bloaty commands
    "git status",
    "echo hi",
    "cat README.md",
    "pwd",
]


class BloatGuardTests(unittest.TestCase):
    def test_block_cases(self):
        for cmd in BLOCK_CASES:
            with self.subTest(cmd=cmd):
                rc, out = run_hook(bash_event(cmd))
                self.assertEqual(rc, 0)
                self.assertIsNotNone(out, f"no JSON output for {cmd!r}")
                self.assertIn("hookSpecificOutput", out)
                dec = out["hookSpecificOutput"].get("permissionDecision")
                self.assertEqual(
                    dec, "deny",
                    msg=f"expected deny for {cmd!r}, got {dec}",
                )

    def test_allow_cases(self):
        for cmd in ALLOW_CASES:
            with self.subTest(cmd=cmd):
                rc, out = run_hook(bash_event(cmd))
                self.assertEqual(rc, 0)
                # Allow cases produce {"continue": True}, not hookSpecificOutput
                self.assertIsNotNone(out)
                self.assertTrue(
                    out.get("continue") is True,
                    msg=f"expected continue=True for {cmd!r}, got {out}",
                )

    def test_non_bash_pass_through(self):
        rc, out = run_hook({
            "tool_name": "Read",
            "tool_input": {"file_path": "foo.py"},
        })
        self.assertEqual(rc, 0)
        self.assertEqual(out, {"continue": True})

    def test_malformed_stdin_fail_open(self):
        r = subprocess.run(
            [sys.executable, str(HOOK_PATH)],
            input="not json at all",
            text=True,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout), {"continue": True})


if __name__ == "__main__":
    unittest.main()
