"""Regression tests against captures of a live ``claude loop`` tab.

The earlier fixture in ``test_claude_loop_post_commit_repro.py`` only exercised
synthetic snapshots whose Unicode box-drawing characters survived intact. Real
``claude loop`` tabs reach the loop driver in two shapes:

1. **Intact** — when read via ``wizard_pwsh_client.read_structured`` the box
   corners (``╭ │ ╰``) survive byte-for-byte.
2. **Stripped** — when read via DAB/winrt OCR the same corners are removed,
   leaving only padding whitespace where the borders sat.

The 2026-05-03 user report ("claude loop, claude loop resume don't work — no
go on printed") was caused by the stripped shape: the post-commit summary above
the box leaked into the classifier as a numbered menu and the loop auto-answered
instead of nudging.

These tests pin the recovered behavior end-to-end — the loop must inject
``"go on"`` within the first ``prompt_idle_timeout`` window, not after three
full periods.
"""
from __future__ import annotations

from pathlib import Path

from ai_wrappers import idle_watch_loop as iwl
from ai_wrappers.terminal_semantics import (
    classify_claude_terminal_state,
    current_prompt_region,
)
from ai_wrappers.test_idle_watch_loop import FakeClock


_FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding="utf-8")


def _drive_loop(snapshot: str, *, max_seconds: float = 30.0) -> tuple[list[str], str | None]:
    fc = FakeClock()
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
    loop.run(max_seconds=max_seconds)
    return injections, loop.last_event


# ---------------------------------------------------------------------------
# Classification: both intact and stripped shapes must be ``claude_ready``.
# ---------------------------------------------------------------------------


def test_live_intact_idle_classified_ready():
    state = classify_claude_terminal_state(_load("claude_loop_live_intact_idle.txt"))
    assert state == "claude_ready", (
        f"Intact pwsh-buffer capture must classify as claude_ready, got {state!r}."
    )


def test_live_stripped_idle_classified_ready():
    state = classify_claude_terminal_state(_load("claude_loop_live_stripped_idle.txt"))
    assert state == "claude_ready", (
        "DAB-OCR-stripped capture must classify as claude_ready (footer-anchored "
        f"fallback in current_prompt_region must engage), got {state!r}."
    )


def test_live_post_commit_stripped_classified_ready():
    """The original user-reported failure: post-commit prose with numbered
    bullets above an OCR-stripped idle box must NOT classify as
    ``generic_question``."""
    state = classify_claude_terminal_state(_load("claude_loop_live_post_commit_stripped.txt"))
    assert state == "claude_ready", (
        f"Post-commit OCR-stripped capture must classify as claude_ready, got "
        f"{state!r}; if generic_question the loop will auto-answer instead of "
        "nudging."
    )


# ---------------------------------------------------------------------------
# Idle-prompt recognizers: empty prompt + queued text both work for intact &
# stripped.
# ---------------------------------------------------------------------------


def test_live_intact_idle_prompt_recognized():
    snap = _load("claude_loop_live_intact_idle.txt")
    assert iwl._has_visible_empty_prompt(snap), (
        "Bordered idle Claude prompt (│ > │) must be recognized as empty."
    )
    assert iwl.effective_active_prompt_text(snap) == "", (
        "Bordered idle prompt has no queued text; expected empty string."
    )


def test_live_stripped_idle_prompt_recognized():
    snap = _load("claude_loop_live_stripped_idle.txt")
    assert iwl._has_visible_empty_prompt(snap), (
        "OCR-stripped idle Claude prompt (bare > with padding) must still be "
        "recognized as empty."
    )
    assert iwl.effective_active_prompt_text(snap) == ""


def test_live_post_commit_stripped_prompt_recognized():
    snap = _load("claude_loop_live_post_commit_stripped.txt")
    assert iwl._has_visible_empty_prompt(snap), (
        "Post-commit screen with numbered prose above the box must still leave "
        "an empty-prompt recognizer hit so the prompt-idle fast path fires."
    )
    region = current_prompt_region(snap)
    assert "Refactored" not in region, (
        f"Numbered prose above the box must not leak into the prompt region. "
        f"Got: {region!r}"
    )


# ---------------------------------------------------------------------------
# Change detection: animated footer (context %, elapsed timer) must collapse to
# the same signature so silence accrues instead of resetting every tick.
# ---------------------------------------------------------------------------


def test_live_change_detection_normalizes_footer():
    a = _load("claude_loop_live_footer_tick_a.txt")
    b = _load("claude_loop_live_footer_tick_b.txt")
    norm_a = iwl._normalize_snapshot_for_change_detection(a)
    norm_b = iwl._normalize_snapshot_for_change_detection(b)
    assert norm_a == norm_b, (
        "Two captures that differ only in animated footer (context %, elapsed "
        "timer) must normalize to the same signature so the silence window "
        "isn't reset every read.\n"
        f"  norm_a={norm_a!r}\n  norm_b={norm_b!r}"
    )


# ---------------------------------------------------------------------------
# End-to-end loop drive: nudge must fire within the first period (fast-path
# via prompt_idle_timeout), not only after three periods.
# ---------------------------------------------------------------------------


def test_live_intact_idle_fires_go_on_within_one_period():
    injections, last_event = _drive_loop(_load("claude_loop_live_intact_idle.txt"))
    assert "go on" in injections, (
        "Intact idle Claude prompt must trigger 'go on' inside the first "
        f"period via prompt-idle fast path. injections={injections!r} "
        f"last_event={last_event!r}"
    )


def test_live_stripped_idle_fires_go_on_within_one_period():
    injections, last_event = _drive_loop(_load("claude_loop_live_stripped_idle.txt"))
    assert "go on" in injections, (
        "OCR-stripped idle Claude prompt must trigger 'go on' inside the first "
        f"period. injections={injections!r} last_event={last_event!r}"
    )


def test_live_post_commit_stripped_fires_go_on_within_one_period():
    """Tightens the assertion in test_claude_loop_post_commit_repro.py from
    'within 3 periods' to 'within the first prompt_idle window'."""
    injections, last_event = _drive_loop(
        _load("claude_loop_live_post_commit_stripped.txt"),
        max_seconds=30.0,  # less than period (60s); requires fast path
    )
    assert "go on" in injections, (
        "Post-commit OCR-stripped screen must trigger 'go on' via the "
        "prompt-idle fast path within 30s simulated time, not wait for the "
        f"unconditional period nudge. injections={injections!r} "
        f"last_event={last_event!r}"
    )


# ---------------------------------------------------------------------------
# Resume picker: must NOT classify as idle-ready, and the loop must wait
# rather than firing 'go on' into a session selector.
# ---------------------------------------------------------------------------


def test_live_resume_picker_not_classified_ready():
    snap = _load("claude_loop_live_resume_picker.txt")
    state = classify_claude_terminal_state(snap)
    assert state != "claude_ready", (
        f"Resume picker must not classify as ready (would inject 'go on' into "
        f"the picker). Got: {state!r}"
    )


def test_live_resume_picker_then_idle_eventually_fires():
    """Drive the loop through a picker → idle-after-selection transition;
    'go on' should fire only after the idle box appears."""
    snapshots = [_load("claude_loop_live_resume_picker.txt")] * 5 + [
        _load("claude_loop_live_stripped_idle.txt")
    ] * 30
    fc = FakeClock()
    injections: list[str] = []
    keys: list[str] = []
    cursor = {"i": 0}

    def observer() -> str:
        i = cursor["i"]
        cursor["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    loop = iwl.IdleWatchLoop(
        observer=observer,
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
    loop.run(max_seconds=120.0)
    assert "go on" in injections, (
        "After moving past the resume picker into an idle Claude prompt, "
        f"'go on' must fire. injections={injections!r} last_event={loop.last_event!r}"
    )


# ---------------------------------------------------------------------------
# Static footer vs active status: ``_snapshot_has_active_status`` must NOT
# flag Claude's static mode-hint footer ``⏵⏵ auto mode on (shift+tab to
# cycle) · esc to interrupt · ctrl+t to hide tasks`` as busy. The earlier
# loose ``esc to interrupt`` regex did, which made ``_inject_nudge`` abort
# typing ``go on`` after the very first nudge — even when the hook signal
# said the agent was idle (2026-05-03 live verification on session
# claude-22876-1777795638369).
# ---------------------------------------------------------------------------


_LIVE_STATIC_FOOTER_IDLE = """  ⎿  ✔ Verify HEAD build is broken without uncommitted pwsh helper
     ✔ Build with uncommitted helper + run launch_profile_utils_test
     ◼ Commit pwsh helper + tests in isolation, leave incomplete WM_CONSOLE_RESTORE_COMPLETE work staged

───────────────────────────────────────────────────────────────────────────
❯
───────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt · ctrl+t to hide tasks
"""

_LIVE_PARENTHESIZED_BUSY = """some content
* Sauteed (15s · 23 tokens · esc to interrupt)
   ⎿  Reading file
"""


def test_static_footer_with_esc_to_interrupt_is_not_active_status():
    """Static ``⏵⏵ ... · esc to interrupt · ctrl+t to hide tasks`` footer
    must NOT register as active status. The earlier loose regex flagged it
    as busy and made the hook-driven inject abort silently."""
    assert iwl._snapshot_has_active_status(_LIVE_STATIC_FOOTER_IDLE) is False, (
        "Static mode-hint footer was misclassified as active status; "
        "_inject_nudge would abort and 'go on' would never be typed."
    )


def test_parenthesized_active_status_with_timer_is_busy():
    """Genuine parenthesized active status (timer + ``esc to interrupt``)
    must still register as busy so the loop doesn't queue a nudge mid-tool-call."""
    assert iwl._snapshot_has_active_status(_LIVE_PARENTHESIZED_BUSY) is True


def test_hook_idle_inject_actually_types_when_only_static_footer_visible(tmp_path):
    """End-to-end: with idle.json older than ``prompt_idle_timeout`` and the
    snapshot showing only the static footer (no parenthesized timer),
    ``IdleWatchLoop._consume_idle_signal`` → ``_inject_nudge`` must reach the
    injector. Pins the 2026-05-03 second-tick failure on live session."""
    import json
    import time as _time

    import os
    idle = tmp_path / "idle.json"
    busy = tmp_path / "busy.json"
    busy.write_text(json.dumps({"timestamp": _time.time() - 600, "event": "busy"}))
    idle.write_text(json.dumps({"timestamp": _time.time() - 60, "event": "idle"}))
    # idle.json must be NEWER than busy.json (so signal == idle) AND older
    # than prompt_idle_timeout (so age >= 8s triggers injection).
    os.utime(busy, (_time.time() - 600, _time.time() - 600))
    os.utime(idle, (_time.time() - 60, _time.time() - 60))

    fc = FakeClock()
    injections: list[str] = []
    loop = iwl.IdleWatchLoop(
        observer=lambda: _LIVE_STATIC_FOOTER_IDLE,
        injector=injections.append,
        press_keys=lambda k: None,
        nudge="go on",
        period=30.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="claude",
        menu_detector=iwl.default_menu_detector,
        prompt_idle_timeout=8.0,
        idle_signal_dir=str(tmp_path),
    )
    event = loop.tick()
    assert event == "hook_idle_injected", f"Expected hook_idle_injected, got {event!r}"
    assert "go on" in injections, (
        f"Hook said idle for 60s (>> 8s timeout) and snapshot had only the "
        f"static footer; 'go on' MUST be typed. injections={injections!r}"
    )
