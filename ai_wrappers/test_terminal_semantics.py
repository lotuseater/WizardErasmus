from __future__ import annotations

from ai_wrappers.terminal_semantics import (
    classify_claude_terminal_state,
    classify_codex_terminal_state,
    classify_managed_terminal_state,
)


def test_classify_codex_terminal_state_variants():
    assert classify_codex_terminal_state("PS C:\\repo> ") == "no_codex"
    assert classify_codex_terminal_state("Trust this project?\n› 1. Yes") == "trust_prompt"
    assert classify_codex_terminal_state(
        "Do you trust the contents of this directory?\n› 1. Yes, continue\n  2. No, quit"
    ) == "trust_prompt"
    assert classify_codex_terminal_state("Set up the Codex agent sandbox\n› 1. Set up default sandbox") == "sandbox_setup"
    assert classify_codex_terminal_state("Implement this plan?\n› 1. Yes, implement this plan") == "plan_prompt"
    assert classify_codex_terminal_state("Fast resume picker: 12 session(s)\n1. Old session") == "resume_picker"
    assert classify_codex_terminal_state("Permissions mode\n› 1. Ask\n  2. Auto\n  3. Full") == "permissions_prompt"
    assert classify_codex_terminal_state("Codex session ready\nType your message") == "codex_ready"


def test_classify_claude_terminal_state_variants():
    assert classify_claude_terminal_state("PS C:\\repo> ") == "no_claude"
    assert classify_claude_terminal_state("Trust this project?\n› 1. Yes") == "trust_prompt"
    assert classify_claude_terminal_state(
        "Do you trust the contents of this directory?\n› 1. Yes, continue\n  2. No, quit"
    ) == "trust_prompt"
    assert classify_claude_terminal_state("Would you like to approve this?\n› 1. Allow once\n  2. Always allow") == "approval_prompt"
    assert classify_claude_terminal_state("Claude Opus ready\nType your message") == "claude_ready"


def test_classify_managed_terminal_state_dispatches_by_provider():
    assert classify_managed_terminal_state("claude", "Claude Opus ready") == "claude_ready"
    assert classify_managed_terminal_state("codex", "Codex session ready") == "codex_ready"
