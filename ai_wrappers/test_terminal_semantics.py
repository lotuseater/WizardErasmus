from __future__ import annotations

from ai_wrappers.terminal_semantics import (
    classify_claude_terminal_state,
    classify_codex_terminal_state,
    classify_managed_terminal_state,
    current_prompt_region,
)


def test_classify_codex_terminal_state_variants():
    assert classify_codex_terminal_state("PS C:\\repo> ") == "no_codex"
    assert classify_codex_terminal_state("Conversation interrupted\n› Find and fix a bug") == "interrupted"
    assert classify_codex_terminal_state("Trust this project?\n› 1. Yes") == "trust_prompt"
    assert classify_codex_terminal_state(
        "Do you trust the contents of this directory?\n› 1. Yes, continue\n  2. No, quit"
    ) == "trust_prompt"
    assert classify_codex_terminal_state("Set up the Codex agent sandbox\n› 1. Set up default sandbox") == "sandbox_setup"
    assert classify_codex_terminal_state("Implement this plan?\n› 1. Yes, implement this plan") == "plan_prompt"
    assert classify_codex_terminal_state("Fast resume picker: 12 session(s)\n1. Old session") == "resume_picker"
    assert classify_codex_terminal_state("Permissions mode\n› 1. Ask\n  2. Auto\n  3. Full") == "permissions_prompt"
    assert classify_codex_terminal_state("You've hit your weekly limit · resets Mon 12:00am") == "rate_limited"
    assert classify_codex_terminal_state("Usage limit reached - resets 11:00 PM") == "rate_limited"
    assert classify_codex_terminal_state("Error 429: Too Many Requests") == "rate_limited"
    assert classify_codex_terminal_state("Token budget exhausted; resets in 30 minutes") == "rate_limited"
    assert classify_codex_terminal_state(
        "│ 5h limit: [░░░░░░░░░░░░░░░░░░░░] 0% left (resets 13:12) │"
    ) == "rate_limited"
    assert classify_codex_terminal_state(
        "│ Weekly limit: [████████████████████] 98% left (resets 10:02 on 16 Apr) │"
    ) == "codex_ready"
    assert classify_codex_terminal_state("maximum context length exceeded") == "codex_ready"
    assert classify_codex_terminal_state("Codex session ready\nType your message") == "codex_ready"


def test_classify_claude_terminal_state_variants():
    assert classify_claude_terminal_state("PS C:\\repo> ") == "no_claude"
    assert classify_claude_terminal_state("Trust this project?\n› 1. Yes") == "trust_prompt"
    assert classify_claude_terminal_state(
        "Do you trust the contents of this directory?\n› 1. Yes, continue\n  2. No, quit"
    ) == "trust_prompt"
    assert classify_claude_terminal_state("Would you like to approve this?\n› 1. Allow once\n  2. Always allow") == "approval_prompt"
    assert classify_claude_terminal_state("You've hit your limit · resets 3:50am (Europe/Kiev)") == "rate_limited"
    assert classify_claude_terminal_state("You've hit your weekly limit · resets Mon 12:00am") == "rate_limited"
    assert classify_claude_terminal_state("5-hour limit reached - resets 11:00 PM") == "rate_limited"
    # Anthropic banner phrasings observed 2026-05-11: bare-hour times
    # ("8 PM", "8pm"), 24-hour times ("20:00"), and the full
    # "Your limit will reset at …" sentence. All must classify as
    # rate_limited so IdleWatchLoop._recover_rate_limit fires.
    assert classify_claude_terminal_state("Your limit will reset at 8 PM") == "rate_limited"
    assert classify_claude_terminal_state("Your limit will reset at 8 PM (PT)") == "rate_limited"
    assert classify_claude_terminal_state("You've reached your usage limit. Try again at 20:00") == "rate_limited"
    assert classify_claude_terminal_state("Claude Opus\nYour limit will reset at 8pm\nType your message") == "rate_limited"
    assert classify_claude_terminal_state("Claude Code\nPlan mode\nType your message") == "plan_mode"
    assert classify_claude_terminal_state("Claude Opus ready\nType your message") == "claude_ready"


def test_classify_managed_terminal_state_dispatches_by_provider():
    assert classify_managed_terminal_state("claude", "Claude Opus ready") == "claude_ready"
    assert classify_managed_terminal_state("codex", "Codex session ready") == "codex_ready"


def test_codex_state_ignores_stale_permission_menu_in_scrollback():
    stale = "Enable full access?\n› 1. Yes\n  2. No\n" + "\n".join(f"old line {i}" for i in range(80))

    assert classify_codex_terminal_state(stale + "\n› Improve documentation in @filename") == "codex_ready"


def test_codex_state_ignores_stale_rate_limit_in_scrollback():
    stale = "You've hit your usage limit. Try again later\n" + "\n".join(f"old line {i}" for i in range(80))

    assert classify_codex_terminal_state(stale + "\n› Improve documentation in @filename") == "codex_ready"


def test_current_prompt_region_keeps_tail_only():
    text = "\n".join(f"line {i}" for i in range(60))

    region = current_prompt_region(text, max_lines=5)

    assert "line 54" not in region
    assert "line 55" in region
