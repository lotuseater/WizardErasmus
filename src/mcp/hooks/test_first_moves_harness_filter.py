"""Unit tests for the D2 harness-loaded baseline filter in first_moves_hook.

The token_reduction_audit_2026_05_04.md cache audit found 92 Claude Read
entries with 1 hit total — dominated by `CLAUDE.md`, `AGENTS.md`,
`README.md`, `CMakeLists.txt`, `.mcp.json` prefetched as "project baseline"
moves but never re-read because the harness already injects CLAUDE.md
(Claude) / AGENTS.md (Codex) into the system prompt.

These tests lock in the surgical filter: skip prefetch ONLY when basename
matches the agent's harness-loaded set AND the predictor reason is
baseline-class. User-mentioned files and non-baseline reasons still
prefetch normally.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path


HOOKS_DIR = Path(__file__).resolve().parent
SRC_MCP = HOOKS_DIR.parent
for _p in (HOOKS_DIR, SRC_MCP):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

from first_moves_hook import _harness_already_loads  # noqa: E402


class HarnessLoadedFilterTests(unittest.TestCase):

    def test_claude_skips_claude_md_baseline(self):
        # Top of the cache_stats audit table: CLAUDE.md prefetched, 0 hits.
        self.assertTrue(
            _harness_already_loads(
                "C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/CLAUDE.md",
                "project baseline (CLAUDE.md) (+local repo history weight 0.29)",
                "claude",
            )
        )
        # Lowercase basename — Windows filesystems are case-insensitive.
        self.assertTrue(
            _harness_already_loads(
                "/repo/claude.md",
                "project baseline (CLAUDE.md)",
                "claude",
            )
        )

    def test_codex_skips_agents_md_baseline(self):
        self.assertTrue(
            _harness_already_loads(
                "/repo/AGENTS.md",
                "project baseline (AGENTS.md) (+local repo history weight 0.29)",
                "codex",
            )
        )

    def test_claude_does_not_skip_agents_md(self):
        # Claude does NOT auto-load AGENTS.md, so prefetch is still useful.
        self.assertFalse(
            _harness_already_loads(
                "/repo/AGENTS.md",
                "project baseline (AGENTS.md)",
                "claude",
            )
        )

    def test_codex_does_not_skip_claude_md(self):
        # Codex does NOT auto-load CLAUDE.md.
        self.assertFalse(
            _harness_already_loads(
                "/repo/CLAUDE.md",
                "project baseline (CLAUDE.md)",
                "codex",
            )
        )

    def test_user_mentioned_claude_md_still_prefetched(self):
        # If the user explicitly mentions the file, the predictor reason is
        # different ("user mentioned this exact file"). We must NOT filter
        # those — the user is asking us to look at it.
        self.assertFalse(
            _harness_already_loads(
                "/repo/CLAUDE.md",
                "user mentioned this exact file",
                "claude",
            )
        )

    def test_non_baseline_reason_not_filtered(self):
        # Other predictor layers (current first_moves predictor core, embedding
        # NN, repo history) should still prefetch even if basename matches.
        self.assertFalse(
            _harness_already_loads(
                "/repo/CLAUDE.md",
                "current first_moves predictor core",
                "claude",
            )
        )
        self.assertFalse(
            _harness_already_loads(
                "/repo/CLAUDE.md",
                "embedding-NN nearest historical session",
                "claude",
            )
        )

    def test_other_baselines_still_prefetched(self):
        # README.md, CMakeLists.txt, .mcp.json are NOT in the harness-loaded
        # set — the harness doesn't auto-inject them, so prefetching them is
        # legitimately useful. Filter must NOT touch them.
        self.assertFalse(
            _harness_already_loads(
                "/repo/README.md",
                "project baseline (README.md)",
                "claude",
            )
        )
        self.assertFalse(
            _harness_already_loads(
                "/repo/CMakeLists.txt",
                "project baseline (CMakeLists.txt)",
                "claude",
            )
        )

    def test_unknown_agent_filters_nothing(self):
        # Safe default: when the agent identity can't be determined, prefetch
        # everything the predictor suggested. We only skip when we KNOW the
        # harness loads the file.
        self.assertFalse(
            _harness_already_loads(
                "/repo/CLAUDE.md",
                "project baseline (CLAUDE.md)",
                "unknown",
            )
        )

    def test_empty_inputs_safe(self):
        self.assertFalse(_harness_already_loads("", "project baseline", "claude"))
        self.assertFalse(_harness_already_loads("/repo/CLAUDE.md", "", "claude"))
        self.assertFalse(_harness_already_loads("/repo/CLAUDE.md", "project baseline", ""))


if __name__ == "__main__":
    unittest.main()
