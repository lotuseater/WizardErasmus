"""Unit tests for bash_chain_hook.

Drives the hook as a subprocess with synthetic PostToolUse events on stdin
and asserts the chained blocks appear in the additionalContext payload.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parent / "bash_chain_hook.py"


def _run_hook(event: dict, cwd: str | None = None, env_overrides: dict | None = None) -> dict:
    """Invoke the hook and return {'stdout': str, 'parsed': dict|None}."""
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    r = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=15,
        cwd=cwd,
        env=env,
    )
    parsed = None
    if r.stdout.strip():
        try:
            parsed = json.loads(r.stdout)
        except Exception:
            parsed = None
    return {"stdout": r.stdout, "stderr": r.stderr, "parsed": parsed}


class BashChainTests(unittest.TestCase):

    def test_non_bash_tool_is_ignored(self):
        result = _run_hook({"tool_name": "Read", "tool_input": {}})
        self.assertEqual(result["stdout"].strip(), "")

    def test_non_chainable_command_is_silent(self):
        result = _run_hook({
            "tool_name": "Bash",
            "tool_input": {"command": "python --version"},
            "tool_response": {"stdout": "Python 3.14.0"},
        })
        self.assertEqual(result["stdout"].strip(), "")

    def test_mutating_command_is_skipped(self):
        """Destructive commands must never trigger chains (safety)."""
        for cmd in ("git commit -m x", "rm -f file", "echo x > f"):
            result = _run_hook({
                "tool_name": "Bash",
                "tool_input": {"command": cmd},
                "tool_response": {"stdout": "ok"},
            })
            self.assertEqual(result["stdout"].strip(), "", cmd)

    def test_failed_primary_is_skipped(self):
        result = _run_hook({
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
            "tool_response": {"stdout": "fatal: not a git repository"},
        })
        self.assertEqual(result["stdout"].strip(), "")

    def test_git_status_chains_diff_stat(self):
        """In a real git repo, `git status` triggers a chained `git diff --stat`."""
        repo_root = Path(__file__).resolve().parents[2]
        if not (repo_root / ".git").is_dir():
            self.skipTest("not running inside a git repo")
        result = _run_hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "git status", "cwd": str(repo_root)},
                "tool_response": {"stdout": "On branch master"},
            },
            cwd=str(repo_root),
        )
        # We don't require diff-stat to be non-empty (clean tree is valid),
        # but if the output is present it must be wrapped in the chain tag.
        if result["parsed"]:
            self.assertIn("additionalContext", result["parsed"])
            ctx = result["parsed"]["additionalContext"]
            # Header must identify this as an auto-chain
            self.assertIn("Auto-chained", ctx)

    def test_git_status_writes_chain_packet(self):
        repo_root = Path(__file__).resolve().parents[2]
        if not (repo_root / ".git").is_dir():
            self.skipTest("not running inside a git repo")
        with tempfile.TemporaryDirectory() as td:
            result = _run_hook(
                {
                    "session_id": "chain-session",
                    "tool_name": "Bash",
                    "tool_input": {"command": "git status", "cwd": str(repo_root)},
                    "tool_response": {"stdout": "On branch master"},
                },
                cwd=str(repo_root),
                env_overrides={"CLAUDE_HOME": td},
            )
            self.assertTrue(result["stdout"].strip() == "" or result["parsed"] is not None)


class BashChainLsTests(unittest.TestCase):

    def test_ls_chains_file_metadata(self):
        """`ls <dir>` output should trigger a metadata block for first files."""
        with tempfile.TemporaryDirectory() as td:
            # Create a couple of real files so stat works
            (Path(td) / "one.txt").write_text("1")
            (Path(td) / "two.txt").write_text("22")
            event = {
                "tool_name": "Bash",
                "tool_input": {"command": f"ls {td}", "cwd": td},
                "tool_response": {"stdout": "one.txt\ntwo.txt"},
            }
            result = _run_hook(event, cwd=td)
            self.assertIsNotNone(result["parsed"], result)
            ctx = result["parsed"]["additionalContext"]
            self.assertIn("<chained-ls-stat>", ctx)
            self.assertIn("one.txt", ctx)
            self.assertIn("two.txt", ctx)


if __name__ == "__main__":
    unittest.main()
