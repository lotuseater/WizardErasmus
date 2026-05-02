"""Reproduces the user-reported bug: after a Claude commit, the loop
never sends 'go on' even though the prompt is idle for the full silence
period.

Root cause: Claude's input box uses Unicode box-drawing corners
(``╭───╮`` / ``╰───╯``). ``current_prompt_region`` originally split only
on plain horizontal rules (``─``/``-``), so it scanned the entire
post-commit response — including any numbered summary bullets like
``1. Refactored…`` — and classified the screen as ``generic_question``.
The loop then auto-answered with the GENERIC_MENU_OVERRIDE text instead
of injecting ``go on``.

Codex was unaffected because Codex separates response content from the
input prompt with a plain ``─`` rule that the original regex matched.
"""
from __future__ import annotations

from ai_wrappers import idle_watch_loop as iwl
from ai_wrappers.terminal_semantics import (
    classify_claude_terminal_state,
    current_prompt_region,
)
from ai_wrappers.test_idle_watch_loop import FakeClock


# Real Claude Code input box: top edge starts with ╭ then ─ chars then ╮.
# Bottom edge starts with ╰. The visible content above is normal response
# text (often containing numbered bullets after a commit).
CLAUDE_POST_COMMIT_SNAPSHOT = (
    "✻ I've committed the change. Summary:\n"
    "\n"
    "  1. Refactored format_legacy_details to native C++\n"
    "  2. Removed the dead cpp_bridge shim\n"
    "  3. All tests pass (MAE=0.77413656)\n"
    "\n"
    "You can review with `git log -1 --stat`.\n"
    "\n"
    "╭" + "─" * 39 + "╮\n"
    "│ >                                     │\n"
    "╰" + "─" * 39 + "╯\n"
    "  ? for shortcuts                      ⏎ to send · esc to cancel\n"
)


def test_post_commit_summary_is_classified_idle_not_question():
    state = classify_claude_terminal_state(CLAUDE_POST_COMMIT_SNAPSHOT)
    assert state == "claude_ready", (
        f"Expected idle-ready state but classifier returned {state!r}; "
        "this means the loop will treat the post-commit summary as a "
        "question and never fire the 'go on' nudge."
    )


def test_current_prompt_region_excludes_text_above_claude_input_box():
    region = current_prompt_region(CLAUDE_POST_COMMIT_SNAPSHOT)
    assert "Refactored" not in region, (
        f"Response content above the ╭───╮ input box must be excluded from "
        f"the active prompt region. Got: {region!r}"
    )
    assert "│ >" in region or ">" in region, (
        f"Region must still contain the actual input prompt. Got: {region!r}"
    )


def test_post_commit_loop_eventually_sends_nudge():
    """End-to-end: drive the loop with the post-commit snapshot for the
    full silence period and assert that 'go on' is injected at least once."""
    fc = FakeClock()
    snapshot = CLAUDE_POST_COMMIT_SNAPSHOT
    injections: list[str] = []
    keys: list[str] = []
    loop = iwl.IdleWatchLoop(
        observer=lambda: snapshot,
        injector=injections.append,
        press_keys=keys.append,
        nudge="go on",
        period=60.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="claude",
        menu_detector=iwl.default_menu_detector,
        prompt_idle_timeout=10.0,
    )
    loop.run(max_seconds=180.0)
    assert "go on" in injections, (
        f"Loop ran for 3 periods on a stale Claude prompt and never "
        f"sent the nudge. injections={injections!r}, last_event={loop.last_event!r}"
    )
