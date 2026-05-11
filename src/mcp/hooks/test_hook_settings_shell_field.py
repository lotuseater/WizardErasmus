#!/usr/bin/env python3
"""Regression test for hook-entry shell-field correctness.

Incident 2026-05-11: I registered ``auto_compact_marker_hook.py`` in
``~/.claude/settings.json`` with command body ``& py -3.14 '<abs path>'``
(PowerShell idiom) but forgot the ``"shell": "powershell"`` field. Claude
Code defaulted the entry to bash, where ``&`` is a job-control operator,
so every UserPromptSubmit fired bash → syntax error → hook exit non-zero
→ Claude Code blocked the entire prompt. The user could not type a single
prompt until they manually deleted the hook file and pruned the bad
entries from settings.json.

This test scans the live ``~/.claude/settings.json`` (when present) and
asserts the structural invariant: any hook entry whose command starts
with ``&`` MUST specify ``"shell": "powershell"``. Caught this class of
bug would have prevented the incident.

The test is conditional — if the user's settings.json doesn't exist (CI
machine, fresh checkout, etc.) the test xfails silently rather than
asserting against nothing.

It also has a synthetic fixture path that exercises the same scanner
against a hand-crafted bad/good entry pair, so the test always exercises
the assertion logic regardless of host environment.
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path


_USER_SETTINGS = Path.home() / ".claude" / "settings.json"


def _iter_command_entries(cfg: dict):
    """Yield (event_name, entry_index, hook_index, hook_dict) for every
    individual hook within every event in the settings.json hooks tree."""
    for event_name, entries in (cfg.get("hooks") or {}).items():
        if not isinstance(entries, list):
            continue
        for entry_idx, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            hooks_list = entry.get("hooks")
            if not isinstance(hooks_list, list):
                continue
            for hook_idx, hook in enumerate(hooks_list):
                if not isinstance(hook, dict):
                    continue
                yield event_name, entry_idx, hook_idx, hook


def _find_shell_violations(cfg: dict) -> list[tuple[str, int, int, str]]:
    """Return list of (event, entry_idx, hook_idx, command_excerpt) for
    every hook whose command body starts with ``&`` (the PowerShell call
    operator) but lacks ``"shell": "powershell"``."""
    violations: list[tuple[str, int, int, str]] = []
    for event, e_idx, h_idx, hook in _iter_command_entries(cfg):
        cmd = (hook.get("command") or "").lstrip()
        if not cmd.startswith("&"):
            continue
        shell = (hook.get("shell") or "").lower()
        if shell != "powershell":
            excerpt = cmd[:120] + ("..." if len(cmd) > 120 else "")
            violations.append((event, e_idx, h_idx, excerpt))
    return violations


class SyntheticFixtureTests(unittest.TestCase):
    """The scanner is portable; exercise it against hand-crafted JSON so
    the test always validates the logic, regardless of host settings."""

    def test_scanner_flags_missing_shell_field(self) -> None:
        bad_cfg = {
            "hooks": {
                "UserPromptSubmit": [
                    {
                        "matcher": "*",
                        "hooks": [{
                            "type": "command",
                            "command": "& py -3.14 'C:/some/hook.py'",
                            # NO shell field — this is the bug shape.
                            "timeout": 5,
                        }],
                    },
                ],
            },
        }
        violations = _find_shell_violations(bad_cfg)
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0][0], "UserPromptSubmit")
        self.assertIn("hook.py", violations[0][3])

    def test_scanner_allows_correct_shell_field(self) -> None:
        good_cfg = {
            "hooks": {
                "UserPromptSubmit": [
                    {
                        "matcher": "*",
                        "hooks": [{
                            "type": "command",
                            "command": "& py -3.14 'C:/some/hook.py'",
                            "shell": "powershell",
                            "timeout": 5,
                        }],
                    },
                ],
            },
        }
        violations = _find_shell_violations(good_cfg)
        self.assertEqual(violations, [])

    def test_scanner_allows_non_ampersand_commands(self) -> None:
        """Commands not starting with `&` don't need the shell field —
        they're regular bash-compatible invocations."""
        cfg = {
            "hooks": {
                "UserPromptSubmit": [
                    {
                        "matcher": "*",
                        "hooks": [{
                            "type": "command",
                            "command": "python /some/hook.py",
                        }],
                    },
                ],
            },
        }
        self.assertEqual(_find_shell_violations(cfg), [])

    def test_scanner_handles_wrong_shell_value(self) -> None:
        cfg = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "Read",
                        "hooks": [{
                            "type": "command",
                            "command": "& py -3.14 'C:/x.py'",
                            "shell": "bash",   # wrong!
                        }],
                    },
                ],
            },
        }
        violations = _find_shell_violations(cfg)
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0][0], "PreToolUse")


class LiveSettingsScanTests(unittest.TestCase):
    """Scan the user's actual settings.json. Skip when file is absent so
    fresh checkouts and CI machines don't fail on an unrelated state."""

    def setUp(self) -> None:
        if not _USER_SETTINGS.exists():
            self.skipTest(f"{_USER_SETTINGS} not present on this host")

    def test_no_ampersand_command_without_powershell_shell(self) -> None:
        try:
            cfg = json.loads(_USER_SETTINGS.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self.skipTest(f"settings.json unreadable: {exc!r}")

        violations = _find_shell_violations(cfg)
        if violations:
            lines = [
                "Wizard hook entries with `&`-leading command body but "
                "missing or wrong `shell: powershell`:"
            ]
            for ev, e_idx, h_idx, excerpt in violations:
                lines.append(f"  - {ev}[{e_idx}].hooks[{h_idx}]: {excerpt}")
            lines.append("")
            lines.append(
                "This blocks every prompt on the affected event (bash treats "
                "`&` as a job-control operator → syntax error → non-zero exit "
                "→ Claude Code fails-closed on the hook). Add "
                "\"shell\": \"powershell\" to the offending entry."
            )
            self.fail("\n".join(lines))


if __name__ == "__main__":
    unittest.main()
