"""Unit tests for ai_wrappers.idle_watch_loop.

No wall-clock sleeps, no DAB. A FakeClock advances its ``now`` by the sleep
duration passed to ``sleep_fn``; observers are plain callables the tests
control.

Semantics (constant period): the loop sleeps for ``period`` seconds between
ticks. Short periods (2 / 5 / 10 / 30 s) exist only as test overrides; the
production default is 300 s. There is no escalation ladder.
"""

from __future__ import annotations

import base64
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import ai_wrappers.idle_watch_loop as iwl
from ai_wrappers import managed_terminal
from ai_wrappers.idle_watch_loop import (
    DEFAULT_MENU_TIMEOUT,
    DEFAULT_LAUNCH_TITLE_PREFIX,
    DEFAULT_NUDGE,
    DEFAULT_PLAN_MODE_EXIT_KEYS,
    DEFAULT_PLAN_MODE_STUCK_TIMEOUT,
    DEFAULT_PERMISSIONS_BOOTSTRAP,
    DEFAULT_PERIOD,
    DEFAULT_PROMPT_CLEAR_KEYS,
    DEFAULT_PROMPT_IDLE_TIMEOUT,
    GENERIC_MENU_OVERRIDE,
    IdleWatchLoop,
    MenuDecision,
    TEAM_APP_MAX_PERIOD,
    TEST_PERIODS,
    default_menu_detector,
    bootstrap_permissions_session,
    bootstrap_loop_session,
    classify_terminal_state,
    codex_config_path,
    codex_history_path,
    detect_active_codex_session_id,
    ensure_project_trust,
    loop_wants_direct_cli,
    menu_snapshot_signature,
    managed_session_initial_silence_age,
    maybe_send_initial_nudge,
    parse_rate_limit_retry_delay,
    resolve_period,
    run_cli,
    run_wrapper_loop,
    split_loop_modifier_args,
    supersede_duplicate_managed_loops,
)


PLAN_PROMPT_SNAPSHOT = """\
  Implement this plan?

  Plan: add feature X with approach A, covering tests T1 and T2.

› 1. Yes, implement this plan  Switch to Default and start coding.
  2. No, stay in Plan mode     Continue planning with the model.
"""

PLAN_PROMPT_V2_SNAPSHOT = """\
  Implement this plan?

  Plan: REVISED — add feature X with approach A', covering tests T1, T2, T3,
  and including error-handling around Y.

› 1. Yes, implement this plan  Switch to Default and start coding.
  2. No, stay in Plan mode     Continue planning with the model.
"""

GENERIC_PROMPT_SNAPSHOT = """\
  Pick a deployment target:

› 1. Staging
  2. Production (canary only)
  3. Cancel, I'll decide later
"""

ALWAYS_ALLOW_PROMPT_SNAPSHOT = """\
  Allow the wizard-codex MCP server to run tool

› 1. Allow once
  2. Allow for this session
  3. Always allow
  4. Cancel
"""

ALWAYS_ALLOW_PROMPT_OCR_VARIANT = """\
  Field 1/1
  Allow the wizard-codex MCP server to run tool
  project: Wizard_Erasmus

  1. Allow once
› 2. Allow for this session
  3. Always allow
  4. Cancel
"""

PERMISSION_DONT_ASK_AGAIN_SNAPSHOT = """\
  Would you like to run the following command?

› 1. Yes, proceed
  2. Yes, and don't ask again for commands that start with `npx vitest run`
  3. No, and tell Codex what to do differently
"""

PERMISSIONS_FULL_SNAPSHOT = """\
  Permissions mode

› 1. Ask
  2. Auto
  3. Full
"""

PERMISSIONS_CURRENT_DEFAULT_SNAPSHOT = """\
  Update Model Permissions

  1. Read Only
› 2. Default (current)
  3. Full Access
"""

TRUST_PROJECT_SNAPSHOT = """\
  Trust this project?

› 1. Yes, trust this project
  2. No, cancel
"""

TRUST_DIRECTORY_CONTENTS_SNAPSHOT = """\
  Do you trust the contents of this directory? Working with untrusted contents comes with higher risk of prompt injection.

› 1. Yes, continue
  2. No, quit
"""

SANDBOX_SETUP_SNAPSHOT = """\
  Set up the Codex agent sandbox to protect your files and control network access.

› 1. Set up default sandbox (requires Administrator permissions)
  2. Use non-admin sandbox (higher risk if prompt injected)
  3. Quit
"""

PLAN_MODE_SNAPSHOT = """\
╭──────────────────────────────────────────────╮
│ >_ OpenAI Codex                             │
│ Mode: Plan                                  │
╰──────────────────────────────────────────────╯

Type your message
"""

FAST_RESUME_PICKER_SNAPSHOT = """\
Fast resume picker: 2 session(s) | page 1/1
Type a number to select, `/text` to filter, `n`/`p` for pages, `q` to cancel.

1. Old parser fix | 2026-04-24T12:00:00Z | C:\\Repo | local
2. Long refactor | 2026-04-23T18:00:00Z | C:\\Repo | local

>
"""


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleep_calls: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleep_calls.append(float(seconds))
        self.now += float(seconds)


def _decoded_encoded_command(cmd: list[str]) -> str:
    if "-EncodedCommand" in cmd:
        index = cmd.index("-EncodedCommand")
        return base64.b64decode(cmd[index + 1]).decode("utf-16le")
    text = " ".join(cmd)
    match = re.search(r"-EncodedCommand\s+([A-Za-z0-9+/=]+)", text)
    assert match, f"no encoded command in {cmd!r}"
    return base64.b64decode(match.group(1)).decode("utf-16le")


def _sequence_observer(values):
    values = list(values)
    state = {"i": 0}

    def observer() -> str:
        i = state["i"]
        state["i"] = min(i + 1, len(values) - 1)
        return values[i]

    return observer


def _make_loop(
    *,
    snapshots,
    period: float = 2.0,
    nudge: str = DEFAULT_NUDGE,
    plan_mode_prefix: str = "",
    menu_detector=None,
    menu_timeout: float = DEFAULT_MENU_TIMEOUT,
    menu_type_gap: float = 0.0,
    prompt_clear_keys: str = "",
    prompt_idle_timeout: float = DEFAULT_PROMPT_IDLE_TIMEOUT,
    provider: str = "codex",
    press_keys=None,
    rate_limit_retry_margin: float = 30.0,
    initial_silence_age: float = 0.0,
    status_fn=None,
):
    clock = FakeClock()
    injections: list[tuple[float, str]] = []
    observer = _sequence_observer(snapshots)

    def injector(text: str) -> None:
        injections.append((clock.now, text))

    loop = IdleWatchLoop(
        observer=observer,
        injector=injector,
        nudge=nudge,
        period=period,
        menu_detector=menu_detector,
        menu_timeout=menu_timeout,
        menu_type_gap=menu_type_gap,
        plan_mode_prefix=plan_mode_prefix,
        prompt_clear_keys=prompt_clear_keys,
        prompt_idle_timeout=prompt_idle_timeout,
        rate_limit_retry_margin=rate_limit_retry_margin,
        initial_silence_age=initial_silence_age,
        press_keys=press_keys,
        provider=provider,
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
        status_fn=status_fn,
    )
    return loop, clock, injections


# ── contract ───────────────────────────────────────────────────────────

def test_default_period_and_nudge_match_spec():
    assert DEFAULT_PERIOD == 300.0
    assert DEFAULT_NUDGE == "go on"
    assert DEFAULT_PROMPT_CLEAR_KEYS == "ctrl+u"
    assert DEFAULT_PROMPT_IDLE_TIMEOUT == 60.0
    assert DEFAULT_PLAN_MODE_STUCK_TIMEOUT == 60.0
    assert DEFAULT_PLAN_MODE_EXIT_KEYS == "shift+{TAB}"


def test_test_periods_match_manual_matrix_values():
    assert TEST_PERIODS == (2.0, 5.0, 10.0, 30.0)


def test_team_app_cap_matches_watchdog_headroom():
    assert TEAM_APP_MAX_PERIOD < 120.0  # kStalledRunRecoveryIdleMs


# ── constant period, no ladder ──────────────────────────────────────────

def test_every_tick_sleeps_the_same_period():
    loop, clock, _ = _make_loop(snapshots=["SILENT"] * 20, period=2.0)
    loop.run(max_ticks=5)
    assert clock.sleep_calls == [2.0, 2.0, 2.0, 2.0, 2.0]


def test_run_prevents_windows_idle_sleep_until_exit(monkeypatch):
    calls: list[int] = []
    statuses: list[str] = []

    class FakeKernel32:
        @staticmethod
        def SetThreadExecutionState(flags):
            calls.append(flags)
            return 1

    class FakeWindll:
        kernel32 = FakeKernel32()

    monkeypatch.setattr(iwl.os, "name", "nt")
    monkeypatch.setattr(iwl.ctypes, "windll", FakeWindll(), raising=False)
    loop, _, _ = _make_loop(
        snapshots=["SILENT"] * 20,
        period=2.0,
        status_fn=statuses.append,
    )

    assert loop.run(max_ticks=1) == 1
    assert calls == [
        iwl.ES_CONTINUOUS | iwl.ES_SYSTEM_REQUIRED,
        iwl.ES_CONTINUOUS,
    ]
    assert statuses == ["Prevent system sleep while loop is running", "Type 'go on'"]


def test_run_reports_sleep_guard_every_ten_minutes(monkeypatch):
    calls: list[int] = []
    statuses: list[str] = []

    class FakeKernel32:
        @staticmethod
        def SetThreadExecutionState(flags):
            calls.append(flags)
            return 1

    class FakeWindll:
        kernel32 = FakeKernel32()

    monkeypatch.setattr(iwl.os, "name", "nt")
    monkeypatch.setattr(iwl.ctypes, "windll", FakeWindll(), raising=False)
    loop, clock, _ = _make_loop(
        snapshots=["SILENT"] * 20,
        period=300.0,
        status_fn=statuses.append,
    )

    assert loop.run(max_ticks=3) == 3
    assert calls == [
        iwl.ES_CONTINUOUS | iwl.ES_SYSTEM_REQUIRED,
        iwl.ES_CONTINUOUS | iwl.ES_SYSTEM_REQUIRED,
        iwl.ES_CONTINUOUS,
    ]
    assert clock.sleep_calls == [300.0, 300.0, 300.0]
    assert statuses.count("Prevent system sleep while loop is running") == 2

def test_silent_session_injects_every_tick():
    loop, _, injections = _make_loop(snapshots=["SILENT"] * 20, period=2.0)
    loop.run(max_ticks=4)
    assert loop.nudge_count == 4
    assert [text for _, text in injections] == [DEFAULT_NUDGE] * 4


def test_initial_silence_age_skips_first_sleep_and_nudges():
    prompt = "Done.\n\n› go on\n"
    loop, clock, injections = _make_loop(
        snapshots=[prompt] * 20,
        period=300.0,
        prompt_idle_timeout=60.0,
        initial_silence_age=120.0,
    )

    loop.run(max_ticks=1)

    assert clock.sleep_calls == []
    assert [text for _, text in injections] == ["{ENTER}"]
    assert loop.last_event == "prompt_idle_injected"


def test_managed_session_initial_silence_age_uses_text_change_stamp(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop",
        transport="dab-background-first",
        capabilities=["read_text"],
    )
    managed_terminal.update_session(str(session["session_id"]), last_text_changed_at=1000.0)

    assert managed_session_initial_silence_age(str(session["session_id"]), now=1125.0) == 125.0


def test_period_can_be_the_production_default():
    loop, clock, _ = _make_loop(snapshots=["SILENT"] * 10, period=DEFAULT_PERIOD)
    loop.run(max_ticks=2)
    assert clock.sleep_calls == [300.0, 300.0]


def test_ready_prompt_uses_fast_idle_timeout_with_production_period():
    prompt = """\
Completed verification.

› Find and fix a bug in @filename

  gpt-5.5 default · ~\\Documents\\GitHub\\Wizard_Erasmus
"""
    loop, clock, injections = _make_loop(
        snapshots=[prompt] * 20,
        period=DEFAULT_PERIOD,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=60.0,
    )

    loop.run(max_ticks=4)

    assert clock.now == 60.0
    assert loop.last_event == "prompt_idle_injected"
    assert [text for _, text in injections] == ["go on"]


def test_non_prompt_silence_still_uses_full_period():
    loop, clock, injections = _make_loop(
        snapshots=["background output with no prompt"] * 20,
        period=DEFAULT_PERIOD,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=60.0,
    )

    loop.run(max_ticks=4)

    assert clock.now == 60.0
    assert loop.last_event == "silent_wait"
    assert injections == []


# ── reset when observer changes ────────────────────────────────────────

def test_changed_snapshot_skips_nudge_that_tick_and_refreshes_baseline():
    # Tick 1: baseline (call 1) = A, sleep, observe (call 2) = A, inject,
    #         prompt-check (call 3) = A, refresh (call 4) = A.
    #         Tick 2: observe (call 5) = B → changed.
    loop, clock, injections = _make_loop(
        snapshots=["A", "A", "A", "A", "B"], period=2.0,
    )
    loop.run(max_ticks=2)
    assert clock.sleep_calls == [2.0, 2.0]
    # Only tick 1 injected; tick 2 was a "changed" observation.
    assert [text for _, text in injections] == [DEFAULT_NUDGE]
    assert loop.baseline == "B"


# ── --max-seconds budget ───────────────────────────────────────────────

def test_max_seconds_budget_with_short_period():
    # 10s budget with 2s period → tick at t=2, 4, 6, 8 (next would be 10 ≥ 10).
    loop, clock, injections = _make_loop(snapshots=["SILENT"] * 50, period=2.0)
    loop.run(max_seconds=10.0)
    assert clock.now == pytest.approx(10.0)
    assert loop.nudge_count == 5  # five 2s ticks fit in exactly 10s (+0.1 tol)


def test_max_seconds_stops_before_overrunning_budget():
    # 5s budget with 10s period → cannot fit even one tick.
    loop, clock, _ = _make_loop(snapshots=["SILENT"] * 50, period=10.0)
    loop.run(max_seconds=5.0)
    assert clock.now == 0.0
    assert loop.nudge_count == 0


def test_max_seconds_matches_manual_matrix_at_2s_window():
    loop, _, injections = _make_loop(snapshots=["SILENT"] * 50, period=2.0)
    loop.run(max_seconds=2.0)
    assert len(injections) == 1


def test_max_seconds_matches_manual_matrix_at_5s_window_with_5s_period():
    loop, _, injections = _make_loop(snapshots=["SILENT"] * 50, period=5.0)
    loop.run(max_seconds=5.0)
    assert len(injections) == 1


def test_max_seconds_matches_manual_matrix_at_30s_window_with_10s_period():
    loop, _, injections = _make_loop(snapshots=["SILENT"] * 50, period=10.0)
    loop.run(max_seconds=30.0)
    assert len(injections) == 3  # t=10, 20, 30


# ── Team App clamp ─────────────────────────────────────────────────────

def test_resolve_period_clamps_under_team_app(monkeypatch):
    monkeypatch.setenv("WIZARD_TEAM_APP_MANAGED", "1")
    assert resolve_period(300.0) == TEAM_APP_MAX_PERIOD
    assert resolve_period(30.0) == 30.0  # already below cap


def test_resolve_period_standalone(monkeypatch):
    monkeypatch.delenv("WIZARD_TEAM_APP_MANAGED", raising=False)
    assert resolve_period(300.0) == 300.0


# ── custom nudge / plan-mode prefix ────────────────────────────────────

def test_custom_nudge_text_is_used():
    loop, _, injections = _make_loop(
        snapshots=["S"] * 10, period=1.0, nudge="keep going",
    )
    loop.run(max_ticks=3)
    assert [t for _, t in injections] == ["keep going"] * 3


def test_plan_mode_prefix_is_typed_before_each_nudge():
    loop, _, injections = _make_loop(
        snapshots=["SILENT"] * 20, period=1.0, plan_mode_prefix="/plan",
    )
    loop.run(max_ticks=2)
    texts = [t for _, t in injections]
    assert texts == ["/plan", DEFAULT_NUDGE, "/plan", DEFAULT_NUDGE]
    assert loop.nudge_count == 2


def test_nudge_clears_stale_prompt_text_before_typing_go_on():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    loop = IdleWatchLoop(
        observer=_sequence_observer(["› Run /review on my current changes"] * 20),
        injector=lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        period=1.0,
        plan_mode_prefix="/plan",
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    loop.run(max_ticks=1)

    assert keypresses == ["ctrl+u"]
    assert injections == ["/plan", "go on"]


def test_nudge_submits_loop_owned_prompt_text_without_retyping():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    loop = IdleWatchLoop(
        observer=_sequence_observer(["› go on"] * 20),
        injector=lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        period=1.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    loop.run(max_ticks=1)

    assert keypresses == ["{ENTER}"]
    assert injections == []


def test_interrupted_session_clears_stale_prompt_and_continues_immediately():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    snapshot = "Conversation interrupted - tell the model what to do differently.\n\n› Find and fix a bug in @filename"
    loop = IdleWatchLoop(
        observer=_sequence_observer([snapshot] * 20),
        injector=lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        period=300.0,
        menu_detector=default_menu_detector,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    loop.run(max_ticks=1)

    assert keypresses == ["ctrl+u"]
    assert injections == ["go on"]
    assert loop.last_event == "interrupted_recovered"


def test_plan_mode_prefix_custom_command():
    loop, _, injections = _make_loop(
        snapshots=["SILENT"] * 20, period=1.0, plan_mode_prefix=":plan",
    )
    loop.run(max_ticks=1)
    assert [t for _, t in injections] == [":plan", DEFAULT_NUDGE]


def test_plan_mode_prefix_skipped_when_empty():
    loop, _, injections = _make_loop(snapshots=["SILENT"] * 20, period=1.0)
    loop.run(max_ticks=2)
    assert [t for _, t in injections] == [DEFAULT_NUDGE, DEFAULT_NUDGE]


# ── menu detection ─────────────────────────────────────────────────────

def test_default_menu_detector_matches_plan_prompt():
    decision = default_menu_detector(PLAN_PROMPT_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "plan"
    # down_presses is left at 0 for plan; the loop itself decides whether
    # to inject {DOWN} based on its first-pass/second-pass counter.
    assert decision.down_presses == 0


def test_default_menu_detector_matches_generic_prompt_and_attaches_override():
    decision = default_menu_detector(GENERIC_PROMPT_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "generic"
    # 3 options → press DOWN twice from the default "1".
    assert decision.down_presses == 2
    assert decision.answer_label == "3"
    assert decision.override_text == GENERIC_MENU_OVERRIDE


def test_default_menu_detector_prefers_always_allow_option():
    decision = default_menu_detector(ALWAYS_ALLOW_PROMPT_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "permission"
    assert decision.down_presses == 2
    assert decision.answer_label == "always_allow"
    assert decision.override_text is None


def test_menu_snapshot_signature_ignores_unrelated_generic_ocr_noise():
    decision = default_menu_detector(ALWAYS_ALLOW_PROMPT_SNAPSHOT)
    assert decision is not None
    variant_decision = default_menu_detector(ALWAYS_ALLOW_PROMPT_OCR_VARIANT)
    assert variant_decision is not None
    assert menu_snapshot_signature(ALWAYS_ALLOW_PROMPT_SNAPSHOT, decision) == (
        menu_snapshot_signature(ALWAYS_ALLOW_PROMPT_OCR_VARIANT, variant_decision)
    )


def test_default_menu_detector_prefers_yes_and_dont_ask_again_for_permission_prompt():
    decision = default_menu_detector(PERMISSION_DONT_ASK_AGAIN_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "permission"
    assert decision.down_presses == 1
    assert decision.override_text is None


def test_default_menu_detector_prefers_full_permissions_profile():
    decision = default_menu_detector(PERMISSIONS_FULL_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "permissions_profile"
    assert decision.down_presses == 2
    assert decision.target_number == 3
    assert decision.override_text is None


def test_default_menu_detector_prefers_trust_option_for_project_prompt():
    decision = default_menu_detector(TRUST_PROJECT_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "trust"
    assert decision.down_presses == 0
    assert decision.override_text is None


def test_default_menu_detector_prefers_yes_continue_for_directory_trust_prompt():
    decision = default_menu_detector(TRUST_DIRECTORY_CONTENTS_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "trust"
    assert decision.down_presses == 0
    assert decision.answer_label == "trust"


def test_default_menu_detector_prefers_default_sandbox_setup_option():
    decision = default_menu_detector(SANDBOX_SETUP_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "sandbox_setup"
    assert decision.down_presses == 0
    assert decision.answer_label == "default_sandbox"
    assert decision.override_text is None


def test_classify_terminal_state_distinguishes_codex_shell_and_questions():
    assert classify_terminal_state("PS C:\\repo> ") == "no_codex"
    assert classify_terminal_state(TRUST_PROJECT_SNAPSHOT) == "question"
    assert classify_terminal_state(TRUST_DIRECTORY_CONTENTS_SNAPSHOT) == "question"
    assert classify_terminal_state(PLAN_MODE_SNAPSHOT) == "plan_mode"
    assert classify_terminal_state(FAST_RESUME_PICKER_SNAPSHOT) == "resume_picker"
    assert classify_terminal_state("Codex session ready\nType your message") == "codex"


def test_classify_terminal_state_uses_claude_provider():
    assert classify_terminal_state("PS C:\\repo> ", provider="claude") == "no_codex"
    assert classify_terminal_state("Claude Sonnet ready\nType your message", provider="claude") == "codex"
    assert classify_terminal_state("Allow this action?\n1. Yes\n2. No", provider="claude") == "question"


def test_default_menu_detector_ignores_non_menu_text():
    assert default_menu_detector("") is None
    assert default_menu_detector("Just some running codex output here.") is None
    assert default_menu_detector("1. First item of a to-do list.") is None
    assert default_menu_detector(FAST_RESUME_PICKER_SNAPSHOT) is None


def test_default_menu_detector_ignores_non_contiguous_numbers():
    assert default_menu_detector("See 1. foo and 4. bar and 9. baz") is None


# ── menu-aware loop ─────────────────────────────────────────────────────

def test_menu_does_not_trigger_nudge_before_timeout():
    loop, clock, injections = _make_loop(
        snapshots=[PLAN_PROMPT_SNAPSHOT] * 20,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_ticks=10)  # 10 × 5 s = 50 s, under the 60 s menu timeout
    assert injections == []
    assert loop.nudge_count == 0
    assert loop.menu_answer_count == 0
    assert loop.menu_first_seen is not None


def test_first_plan_prompt_says_yes_and_starts_work():
    loop, clock, injections = _make_loop(
        snapshots=[PLAN_PROMPT_SNAPSHOT] * 200,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    assert texts == ["{ENTER}"]
    assert loop.plan_menu_answer_count == 0
    assert DEFAULT_NUDGE not in texts


def test_changed_plan_prompt_says_yes_without_override():
    snapshots = [PLAN_PROMPT_SNAPSHOT] * 14 + [PLAN_PROMPT_V2_SNAPSHOT] * 200
    loop, _, injections = _make_loop(
        snapshots=snapshots,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    # v1 declined at t=60. v2 arrives and gets accepted immediately (no
    # 60 s wait because v2 ≠ the declined v1). Stop before a third answer
    # could fire on v2 remaining on screen.
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    assert texts == ["{ENTER}"]
    assert loop.plan_menu_answer_count == 0  # reset after accept


def test_third_plan_question_is_accepted_after_timeout():
    plan_v3 = PLAN_PROMPT_SNAPSHOT.replace("feature X", "feature Z — separate ask")
    snapshots = (
        [PLAN_PROMPT_SNAPSHOT] * 14
        + [PLAN_PROMPT_V2_SNAPSHOT] * 14
        + [plan_v3] * 40
    )
    loop, _, injections = _make_loop(
        snapshots=snapshots,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=230.0)
    texts = [t for _, t in injections]
    assert texts == ["{ENTER}", "{ENTER}", "{ENTER}"]
    assert loop.plan_menu_answer_count == 0


def test_menu_retries_if_menu_still_present_after_another_timeout():
    loop, _, injections = _make_loop(
        snapshots=[PLAN_PROMPT_SNAPSHOT] * 200,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=125.0)
    texts = [t for _, t in injections]
    assert texts == ["{ENTER}", "{ENTER}"]
    assert loop.menu_answer_count == 2
    assert loop.plan_menu_answer_count == 0


def test_menu_auto_answers_generic_prompt_with_override_text():
    loop, _, injections = _make_loop(
        snapshots=[GENERIC_PROMPT_SNAPSHOT] * 200,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    # 3 options → DOWN, DOWN, ENTER, override.
    assert texts == ["{DOWN}", "{DOWN}", "{ENTER}", GENERIC_MENU_OVERRIDE]
    assert loop.menu_answer_count == 1


def test_menu_timer_resets_when_menu_text_changes():
    snapshots = [PLAN_PROMPT_SNAPSHOT] * 10 + [GENERIC_PROMPT_SNAPSHOT] * 200
    loop, _, injections = _make_loop(
        snapshots=snapshots,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=140.0)
    texts = [t for _, t in injections]
    # Plan answer would start with {DOWN} (first-pass) but the timer reset
    # when the snapshot switched to GENERIC, so the only answer that fires
    # is the generic one: DOWN, DOWN, ENTER, override.
    assert texts == ["{DOWN}", "{DOWN}", "{ENTER}", GENERIC_MENU_OVERRIDE]
    assert loop.menu_answer_count == 1


def test_menu_auto_answers_always_allow_prompt_with_override_text():
    loop, _, injections = _make_loop(
        snapshots=[ALWAYS_ALLOW_PROMPT_SNAPSHOT] * 200,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    assert texts == ["{DOWN}", "{DOWN}", "{ENTER}"]
    assert loop.menu_answer_count == 1


def test_menu_timeout_survives_unrelated_generic_ocr_noise():
    snapshots = [
        ALWAYS_ALLOW_PROMPT_SNAPSHOT,
        ALWAYS_ALLOW_PROMPT_OCR_VARIANT,
    ] * 100
    loop, _, injections = _make_loop(
        snapshots=snapshots,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    assert texts == ["{DOWN}", "{DOWN}", "{ENTER}"]
    assert loop.menu_answer_count == 1


def test_menu_auto_answers_permission_prompt_with_persistent_allow():
    loop, _, injections = _make_loop(
        snapshots=[PERMISSION_DONT_ASK_AGAIN_SNAPSHOT] * 200,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    assert texts == ["{DOWN}", "{ENTER}"]
    assert loop.menu_answer_count == 1


def test_bootstrap_permissions_session_sends_command_and_selects_full():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    observer = _sequence_observer(["shell", PERMISSIONS_FULL_SNAPSHOT, PERMISSIONS_FULL_SNAPSHOT])

    ok = bootstrap_permissions_session(
        observer,
        lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    assert ok is True
    assert injections == [DEFAULT_PERMISSIONS_BOOTSTRAP]
    assert keypresses == ["{DOWN}", "{DOWN}", "{ENTER}"]


def test_bootstrap_loop_session_answers_trust_then_requests_permissions_and_selects_full():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    observer = _sequence_observer(
        [
            TRUST_PROJECT_SNAPSHOT,
            "ready",
            PERMISSIONS_FULL_SNAPSHOT,
            PERMISSIONS_FULL_SNAPSHOT,
        ]
    )

    ok = bootstrap_loop_session(
        observer,
        lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    assert ok is True
    assert injections == []
    assert keypresses == ["{ENTER}"]


def test_bootstrap_loop_session_answers_directory_trust_then_requests_permissions_and_selects_full():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    observer = _sequence_observer(
        [
            TRUST_DIRECTORY_CONTENTS_SNAPSHOT,
            "ready",
            PERMISSIONS_FULL_SNAPSHOT,
            PERMISSIONS_FULL_SNAPSHOT,
        ]
    )

    ok = bootstrap_loop_session(
        observer,
        lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    assert ok is True
    assert injections == []
    assert keypresses == ["{ENTER}"]


def test_bootstrap_loop_session_answers_sandbox_setup_before_permissions():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    observer = _sequence_observer(
        [
            SANDBOX_SETUP_SNAPSHOT,
            "ready",
            PERMISSIONS_FULL_SNAPSHOT,
            PERMISSIONS_FULL_SNAPSHOT,
        ]
    )

    ok = bootstrap_loop_session(
        observer,
        lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    assert ok is True
    assert injections == []
    assert keypresses == ["{ENTER}"]


def test_bootstrap_permissions_session_uses_current_highlight_for_full_access():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    observer = _sequence_observer(
        [PERMISSIONS_CURRENT_DEFAULT_SNAPSHOT, PERMISSIONS_CURRENT_DEFAULT_SNAPSHOT]
    )

    ok = bootstrap_permissions_session(
        observer,
        lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    assert ok is True
    assert injections == [DEFAULT_PERMISSIONS_BOOTSTRAP]
    assert keypresses == ["{DOWN}", "{ENTER}"]


def test_press_keys_is_used_when_configured():
    """When a separate press_keys callable is provided, it receives
    {ENTER} for menu navigation and the injector is not used."""
    clock = FakeClock()
    injections: list[str] = []
    presses: list[str] = []
    observer = _sequence_observer([PLAN_PROMPT_SNAPSHOT] * 200)
    loop = IdleWatchLoop(
        observer=observer,
        injector=lambda t: injections.append(t),
        press_keys=lambda k: presses.append(k),
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
        menu_type_gap=0.0,
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )
    loop.run(max_seconds=90.0)
    assert presses == ["{ENTER}"]
    assert injections == []


def test_menu_detector_disabled_falls_back_to_plain_nudge():
    loop, _, injections = _make_loop(
        snapshots=[PLAN_PROMPT_SNAPSHOT] * 50,
        period=2.0,
    )
    loop.run(max_ticks=3)
    assert all(text == DEFAULT_NUDGE for _, text in injections)
    assert len(injections) == 3


def test_plan_mode_waits_for_stuck_timeout_before_recovery():
    loop, _, injections = _make_loop(
        snapshots=[PLAN_MODE_SNAPSHOT] * 20,
        period=300.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_ticks=4)
    assert injections == []
    assert loop.last_event == "plan_mode_wait"


def test_stuck_plan_mode_cycles_to_default_mode_then_go_on():
    loop, _, injections = _make_loop(
        snapshots=[PLAN_MODE_SNAPSHOT] * 6 + ["Codex ready\n› "] * 20,
        period=300.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_ticks=5)
    assert [text for _, text in injections] == ["shift+{TAB}", DEFAULT_NUDGE]
    assert loop.nudge_count == 1
    assert loop.last_event == "plan_mode_recovered"


def test_claude_plan_mode_cycles_to_default_mode_then_go_on():
    keys: list[str] = []
    loop, _, injections = _make_loop(
        snapshots=["Claude Code\nPlan mode\nType your message"] * 6 + ["Claude Code\nType your message"] * 20,
        period=300.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
        provider="claude",
        press_keys=keys.append,
    )
    loop.run(max_ticks=5)
    assert keys == ["shift+{TAB}"]
    assert [text for _, text in injections] == [DEFAULT_NUDGE]
    assert loop.last_event == "plan_mode_recovered"


def test_plan_mode_recovery_sends_go_on_in_same_tick_after_mode_change():
    snapshots = ["Codex\nPlan mode\n› go on"] * 6 + [
        "Codex\n› go on\n  default mode",
        "Codex\n› go on\n  default mode",
    ]
    keys: list[str] = []
    loop, _, injections = _make_loop(
        snapshots=snapshots,
        period=300.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
        prompt_idle_timeout=9999.0,
        press_keys=keys.append,
    )

    loop.run(max_ticks=5)

    assert keys == ["shift+{TAB}", "{ENTER}"]
    assert [text for _, text in injections] == []
    assert loop.last_event == "plan_mode_recovered"


def test_plan_mode_recovery_does_not_go_on_if_mode_did_not_change():
    keys: list[str] = []
    loop, _, injections = _make_loop(
        snapshots=["Codex\nPlan mode\n› go on"] * 20,
        period=300.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
        prompt_idle_timeout=9999.0,
        press_keys=keys.append,
    )

    loop.run(max_ticks=5)

    assert keys == ["shift+{TAB}", "shift+{TAB}", "shift+{TAB}"]
    assert injections == []
    assert loop.last_event == "plan_mode_recovered"


def test_claude_rate_limit_sleeps_until_reset_then_retries():
    loop, clock, injections = _make_loop(
        snapshots=["You've hit your limit"] * 10,
        period=300.0,
        menu_detector=default_menu_detector,
        provider="claude",
        rate_limit_retry_margin=0.0,
    )
    loop.run(max_ticks=1)
    assert clock.sleep_calls == [15.0, 1800.0]
    assert [text for _, text in injections] == [DEFAULT_NUDGE]
    assert loop.last_event == "rate_limit_wait"


def test_codex_rate_limit_sleeps_until_reset_then_retries():
    statuses: list[str] = []
    loop, clock, injections = _make_loop(
        snapshots=["You've hit your weekly limit"] * 10,
        period=300.0,
        menu_detector=default_menu_detector,
        provider="codex",
        rate_limit_retry_margin=0.0,
        status_fn=statuses.append,
    )

    loop.run(max_ticks=1)

    assert clock.sleep_calls == [15.0, 1800.0]
    assert [text for _, text in injections] == [DEFAULT_NUDGE]
    assert loop.last_event == "rate_limit_wait"
    assert statuses == [
        "Prevent system sleep while loop is running",
        "Rate limit visible; sleep 1800s before retry",
        "Type 'go on'",
    ]


def test_codex_usage_panel_only_waits_when_limit_is_exhausted():
    assert classify_terminal_state(
        "│ Weekly limit: [████████████████████] 98% left (resets 10:02 on 16 Apr) │",
        default_menu_detector,
        provider="codex",
    ) == "codex"
    assert classify_terminal_state(
        "│ 5h limit: [░░░░░░░░░░░░░░░░░░░░] 0% left (resets 13:12) │",
        default_menu_detector,
        provider="codex",
    ) == "rate_limited"


def test_parse_rate_limit_retry_delay_uses_reset_timezone():
    now = datetime(2026, 4, 27, 3, 40, tzinfo=ZoneInfo("Europe/Kiev"))
    delay = parse_rate_limit_retry_delay(
        "You've hit your limit · resets 3:50am (Europe/Kiev)",
        now=now,
        margin=30.0,
    )
    assert delay == 630.0


def test_parse_rate_limit_retry_delay_accepts_future_date_variants():
    now = datetime(2026, 4, 27, 3, 40, tzinfo=ZoneInfo("Europe/Kiev"))

    assert parse_rate_limit_retry_delay(
        "You've hit your limit · resets Apr 29, 2026 at 3:50am (Europe/Kiev)",
        now=now,
        margin=0.0,
    ) == 173400.0
    assert parse_rate_limit_retry_delay(
        "usage limit reached; resets 2026-04-28 15:05 (Europe/Kiev)",
        now=now,
        margin=0.0,
    ) == 127500.0
    assert parse_rate_limit_retry_delay(
        "You've hit your weekly limit · resets Mon 12:00am",
        now=now,
        margin=0.0,
    ) == 591600.0


def test_parse_rate_limit_retry_delay_supports_relative_reset_and_fallback():
    assert parse_rate_limit_retry_delay(
        "Usage limit reached; resets in 2 hours 15 minutes",
        default_delay=1800.0,
        margin=30.0,
    ) == 8130.0
    assert parse_rate_limit_retry_delay(
        "You've hit your limit",
        default_delay=1800.0,
        margin=30.0,
    ) == 1800.0


def test_plain_shell_snapshot_blocks_injection_until_codex_is_ready():
    loop, _, injections = _make_loop(
        snapshots=["PS C:\\repo> "] * 20,
        period=2.0,
        plan_mode_prefix="/plan",
    )
    loop.run(max_ticks=3)
    assert injections == []
    assert loop.last_event == "no_codex_wait"


def test_fast_resume_picker_blocks_injection_until_user_selects_session():
    loop, _, injections = _make_loop(
        snapshots=[FAST_RESUME_PICKER_SNAPSHOT] * 20,
        period=2.0,
        plan_mode_prefix="/plan",
        menu_detector=default_menu_detector,
    )
    loop.run(max_ticks=4)
    assert injections == []
    assert loop.last_event == "resume_picker_wait"


# ── CLI dummy mode ─────────────────────────────────────────────────────

@pytest.fixture
def no_real_sleep(monkeypatch):
    """Replace time.sleep inside the module so CLI tests do not block."""
    import ai_wrappers.idle_watch_loop as iwl
    monkeypatch.setattr(iwl.time, "sleep", lambda _s: None)


def test_run_cli_dummy_mode_runs_to_max_ticks(no_real_sleep, capsys):
    rc = run_cli(["--mode", "dummy", "--period", "1", "--max-ticks", "3",
                  "--no-plan-mode-switch"])
    assert rc == 0
    err = capsys.readouterr().err
    assert err.count("[INJECT") == 3
    assert "go on" in err


def test_run_cli_dummy_mode_default_continues_without_plan_prefix(no_real_sleep, capsys):
    rc = run_cli(["--mode", "dummy", "--period", "1", "--max-ticks", "2"])
    assert rc == 0
    err = capsys.readouterr().err
    assert err.count("[INJECT") == 2
    assert "/plan" not in err
    assert "go on" in err


def test_run_cli_dummy_mode_claude_skips_codex_plan_prefix(no_real_sleep, capsys):
    rc = run_cli(["--mode", "dummy", "--period", "1", "--max-ticks", "2", "--provider", "claude"])
    assert rc == 0
    err = capsys.readouterr().err
    assert "/plan" not in err
    assert "go on" in err


def test_run_cli_dummy_mode_respects_custom_text(no_real_sleep, capsys):
    rc = run_cli([
        "--mode", "dummy", "--period", "1", "--max-ticks", "1",
        "--text", "keep going", "--no-plan-mode-switch",
    ])
    assert rc == 0
    assert "keep going" in capsys.readouterr().err


def test_run_cli_dab_without_window_is_error(capsys):
    rc = run_cli(["--mode", "dab", "--period", "1", "--max-ticks", "1"])
    assert rc == 2
    assert "--window, --hwnd, or --session-id is required" in capsys.readouterr().err


def test_run_cli_defaults_to_five_minute_period(no_real_sleep, monkeypatch):
    """When --period is omitted, the CLI constructs the loop with 300 s."""
    captured = {}
    import ai_wrappers.idle_watch_loop as iwl
    real_loop_cls = iwl.IdleWatchLoop

    class SpyLoop(real_loop_cls):
        def __init__(self, *a, **kw):
            captured["period"] = kw.get("period")
            super().__init__(*a, **kw)

        def run(self, *a, **kw):
            return 0  # don't actually loop

    monkeypatch.setattr(iwl, "IdleWatchLoop", SpyLoop)
    rc = run_cli(["--mode", "dummy", "--max-ticks", "0"])
    assert rc == 0
    assert captured["period"] == DEFAULT_PERIOD


# ── wrapper launch helpers ─────────────────────────────────────────────

def test_split_loop_modifier_args_supports_resume_loop_form():
    present, loop_args, child_args = split_loop_modifier_args(
        ["resume", "loop", "--period", "60"]
    )
    assert present is True
    assert loop_args == ["--period", "60"]
    assert child_args == ["resume"]


def test_split_loop_modifier_args_supports_initial_nudge_flag():
    present, loop_args, child_args = split_loop_modifier_args(
        ["resume", "old-session-123", "loop", "--initial-nudge"]
    )
    assert present is True
    assert loop_args == ["--initial-nudge"]
    assert child_args == ["resume", "old-session-123"]


def test_split_loop_modifier_args_supports_bare_loop():
    present, loop_args, child_args = split_loop_modifier_args(["loop"])
    assert present is True
    assert loop_args == []
    assert child_args == []


def test_loop_wants_direct_cli_for_explicit_window():
    assert loop_wants_direct_cli(["--window", "Codex"])
    assert loop_wants_direct_cli(["--session-id", "managed-1"])
    assert loop_wants_direct_cli(["--mode", "dummy"])
    assert loop_wants_direct_cli(["--help"])
    assert not loop_wants_direct_cli(["--period", "60"])


def test_run_wrapper_loop_uses_direct_cli_for_explicit_attach(monkeypatch):
    captured = {}
    import ai_wrappers.idle_watch_loop as iwl

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)

    rc = run_wrapper_loop(["--mode", "dummy", "--max-ticks", "1"], child_args=[])
    assert rc == 0
    assert captured["argv"] == ["--mode", "dummy", "--max-ticks", "1"]


def test_run_wrapper_loop_defaults_explicit_window_to_dab_attach(monkeypatch):
    captured = {}
    import ai_wrappers.idle_watch_loop as iwl

    monkeypatch.setattr(
        iwl,
        "run_cli",
        lambda argv: (captured.__setitem__("argv", list(argv)), 0)[1],
    )

    rc = run_wrapper_loop(["--window", "Codex Loop"], child_args=[])

    assert rc == 0
    assert captured["argv"] == ["--mode", "dab", "--window", "Codex Loop"]


def test_run_wrapper_loop_defaults_managed_session_id_to_dab_attach(monkeypatch):
    captured = {}
    import ai_wrappers.idle_watch_loop as iwl

    monkeypatch.setattr(
        iwl,
        "run_cli",
        lambda argv: (captured.__setitem__("argv", list(argv)), 0)[1],
    )

    rc = run_wrapper_loop(["--session-id", "managed-1"], child_args=[])

    assert rc == 0
    assert captured["argv"] == ["--mode", "dab", "--session-id", "managed-1"]


def test_run_cli_dab_accepts_managed_session_id(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Managed",
        transport="dab-background-first",
        capabilities=["read_text", "write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=9191)
    captured = {}
    import ai_wrappers.idle_watch_loop as iwl

    class SpyLoop(iwl.IdleWatchLoop):
        def run(self, *args, **kwargs):
            captured["ran"] = True
            return 0

    monkeypatch.setattr(iwl, "IdleWatchLoop", SpyLoop)
    monkeypatch.setattr(
        iwl,
        "_build_dab_triple",
        lambda window_regex, hwnd=None, session_id=None, allow_focus_fallback=False: (
            lambda: "Codex ready",
            lambda _text: None,
            lambda _keys: None,
        ),
    )

    rc = run_cli(["--mode", "dab", "--session-id", str(session["session_id"]), "--max-ticks", "0"])

    assert rc == 0
    assert captured["ran"] is True


def test_run_wrapper_loop_rejects_child_command_with_explicit_attach(capsys):
    rc = run_wrapper_loop(["--window", "Codex"], child_args=["resume"])
    assert rc == 2
    assert "cannot be combined" in capsys.readouterr().err


def test_run_wrapper_loop_launches_pwsh_and_attaches(monkeypatch):
    launched = {}
    captured = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            launched["env"] = dict(env or {})
            launched["creationflags"] = creationflags

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    def fake_bootstrap(observer, injector, **kwargs):
        captured["bootstrap_called"] = True
        return True

    created_sessions: list[dict] = []

    def fake_create_session(**kwargs):
        payload = {
            "session_id": "sess-1",
            "window_title": kwargs["window_title"],
            "provider": kwargs["provider"],
        }
        created_sessions.append(dict(kwargs))
        return payload

    def fake_update_session(session_id, **updates):
        captured.setdefault("session_updates", []).append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setattr(iwl, "bootstrap_loop_session", fake_bootstrap)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda project_path: captured.setdefault("trust_paths", []).append(project_path) or True)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)

    def fake_find_window(regex: str):
        captured["regex"] = regex
        return {"status": "ok", "hwnd": 4242}

    def fake_build_dab_triple(window_regex, hwnd=None, session_id=None, allow_focus_fallback=False):
        captured["bootstrap_allow_focus_fallback"] = allow_focus_fallback
        return (
            lambda: "terminal",
            lambda text: captured.setdefault("bootstrap_injections", []).append(text),
            lambda keys: captured.setdefault("bootstrap_keys", []).append(keys),
        )

    monkeypatch.setattr(iwl, "_build_dab_triple", fake_build_dab_triple)

    rc = run_wrapper_loop(
        ["--period", "60"],
        child_args=["resume", "sess-explicit"],
        env={"WIZARD_LOOP_TEST": "1"},
        popen_factory=FakePopen,
        find_window=fake_find_window,
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    if launched["cmd"][0].lower().endswith("conhost.exe"):
        assert launched["cmd"][1:4] == ["cmd.exe", "/d", "/c"]
        assert "set WIZARD_PWSH_CONTROL=1&&" in launched["cmd"][4]
        assert r"C:\Tools\pwsh.exe" in launched["cmd"][4]
        assert "-NoExit" not in launched["cmd"]
    else:
        assert launched["cmd"][:3] == [r"C:\Tools\pwsh.exe", "-NoLogo", "-EncodedCommand"]
        assert "-NoExit" not in launched["cmd"]
    script = _decoded_encoded_command(launched["cmd"])
    assert "& codex @('--ask-for-approval', 'never', '--sandbox', 'danger-full-access', 'resume', 'sess-explicit')" in script
    assert DEFAULT_LAUNCH_TITLE_PREFIX in script
    assert "$env:WIZARD_MANAGED_TERMINAL_SESSION_ID = 'sess-1'" in script
    assert script.endswith("; exit 0")
    assert launched["env"]["WIZARD_LOOP_TEST"] == "1"
    assert launched["env"]["WIZARD_PWSH_CONTROL"] == "1"
    assert isinstance(launched["creationflags"], int)
    assert captured["trust_paths"] == [str(Path.cwd())]
    assert captured["argv"] == [
        "--period", "60", "--initial-nudge", "--mode", "dab", "--hwnd", "4242", "--session-id", "sess-1",
    ]
    assert "--allow-focus-fallback" not in captured["argv"], (
        "loop must be background-only; the wrapper must not inject "
        "--allow-focus-fallback"
    )
    assert captured["regex"].startswith("^")
    assert captured["bootstrap_called"] is True
    assert captured["bootstrap_allow_focus_fallback"] is False, (
        "bootstrap injector must be background-only"
    )
    assert created_sessions[0]["provider"] == "codex"
    assert ("sess-1", {"hwnd": 4242, "window_title": created_sessions[0]["window_title"], "state": "attached"}) in captured["session_updates"]


def test_run_wrapper_loop_registers_claude_provider(monkeypatch):
    launched = {}
    captured: dict = {}
    created_sessions: list[dict] = []
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            self.pid = 222

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    def fake_create_session(**kwargs):
        created_sessions.append(dict(kwargs))
        return {"session_id": "claude-loop-1", "window_title": kwargs["window_title"]}

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "Claude ready", lambda _t: None, lambda _k: None))

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap"],
        child_args=["resume", "old-claude-session"],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 4243},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    assert created_sessions[0]["provider"] == "claude"
    assert created_sessions[0]["semantic_adapter"] == "claude"
    assert created_sessions[0]["window_title"].startswith("Claude Loop ")
    script = _decoded_encoded_command(launched["cmd"])
    assert "$env:WIZARD_MANAGED_TERMINAL_PROVIDER = 'claude'" in script
    assert "& claude @('--dangerously-skip-permissions', '--resume', 'old-claude-session')" in script
    assert "--ask-for-approval" not in script
    assert "--sandbox" not in script
    assert captured["argv"][-4:] == ["--hwnd", "4243", "--session-id", "claude-loop-1"]


def test_run_wrapper_loop_launches_claude_in_visible_terminal(monkeypatch):
    launched = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            self.pid = 333

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", lambda **kw: {"session_id": "claude-loop-2", "window_title": kw["window_title"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "Claude ready", lambda _t: None, lambda _k: None))

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 4244},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    assert launched["cmd"][:3] == [r"C:\Tools\pwsh.exe", "-NoLogo", "-EncodedCommand"]
    assert "Claude Loop " in _decoded_encoded_command(launched["cmd"])


def test_run_wrapper_loop_preserves_claude_permission_override(monkeypatch):
    launched = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            self.pid = 334

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: (_ for _ in ()).throw(AssertionError("codex trust setup must not run for Claude")))
    monkeypatch.setattr(iwl.managed_terminal, "create_session", lambda **kw: {"session_id": "claude-loop-3", "window_title": kw["window_title"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "Claude ready", lambda _t: None, lambda _k: None))

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap"],
        child_args=["--permission-mode", "acceptEdits", "resume", "old-claude-session"],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 4245},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    script = _decoded_encoded_command(launched["cmd"])
    assert "--permission-mode', 'acceptEdits" in script
    assert "'--resume', 'old-claude-session'" in script
    assert "--dangerously-skip-permissions" not in script
    assert "--ask-for-approval" not in script


def test_run_wrapper_loop_claude_loop_resume_opens_resume_picker(monkeypatch):
    launched = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            self.pid = 335

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", lambda **kw: {"session_id": "claude-loop-4", "window_title": kw["window_title"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "Claude ready", lambda _t: None, lambda _k: None))

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap"],
        child_args=["resume"],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 4246},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    script = _decoded_encoded_command(launched["cmd"])
    assert "& claude @('--dangerously-skip-permissions', '--resume')" in script
    assert "'resume'" not in script


def test_run_wrapper_loop_skips_bootstrap_when_no_bootstrap_flag_present(monkeypatch):
    """When loop_args contains --no-bootstrap (e.g. claude_cli_wrapper_copy
    injects it for Claude), bootstrap_loop_session must NOT be called and the
    managed-terminal state should be 'agent_ready_no_bootstrap'."""
    captured: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            captured["cmd"] = list(cmd)

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    def fake_bootstrap(*args, **kwargs):
        raise AssertionError("bootstrap_loop_session must NOT run when --no-bootstrap is passed")

    def fake_wait_ready(*args, **kwargs):
        raise AssertionError("wait_for_codex_session_ready must NOT run when --no-bootstrap is passed")

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)
    monkeypatch.setattr(iwl, "bootstrap_loop_session", fake_bootstrap)
    monkeypatch.setattr(iwl, "wait_for_codex_session_ready", fake_wait_ready)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(iwl.managed_terminal, "create_session",
                        lambda **kw: {"session_id": "sess-nb", "window_title": kw["window_title"], "provider": kw["provider"]})

    state_updates: list = []

    def fake_update_session(session_id, **updates):
        state_updates.append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}

    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr(iwl, "_build_dab_triple",
                        lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))

    rc = run_wrapper_loop(
        ["--period", "60", "--no-bootstrap"],
        child_args=[],
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 1234},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert rc == 0
    assert any(updates.get("state") == "agent_ready_no_bootstrap" for _sid, updates in state_updates)
    assert "--no-bootstrap" in captured["argv"]


def test_run_wrapper_loop_ignores_focus_fallback_optin(monkeypatch):
    """Loop operation is no-focus only, even if stale callers pass the old flag."""
    captured: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            captured["cmd"] = list(cmd)

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(iwl.managed_terminal, "create_session",
                        lambda **kw: {"session_id": "sess-2", "window_title": kw["window_title"], "provider": kw["provider"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session",
                        lambda session_id, **updates: {"session_id": session_id, **updates})

    def fake_build_dab_triple(window_regex, hwnd=None, session_id=None, allow_focus_fallback=False):
        captured["bootstrap_allow_focus_fallback"] = allow_focus_fallback
        return (lambda: "terminal", lambda _t: None, lambda _k: None)

    monkeypatch.setattr(iwl, "_build_dab_triple", fake_build_dab_triple)

    rc = run_wrapper_loop(
        ["--period", "60", "--allow-focus-fallback"],
        child_args=["resume", "sess-x"],
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 9999},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    assert captured["bootstrap_allow_focus_fallback"] is False
    assert "--allow-focus-fallback" not in captured["argv"]


def test_supersede_duplicate_managed_loops_terminates_same_resume_target(monkeypatch):
    import ai_wrappers.idle_watch_loop as iwl

    terminated: list[tuple[int, str]] = []
    updates: list[tuple[str, dict]] = []
    sessions = [
        {
            "session_id": "old-same",
            "child_args": ["--sandbox", "danger-full-access", "resume", "019d-target"],
            "process_pid": 123,
            "state": "codex_ready",
        },
        {
            "session_id": "old-other",
            "child_args": ["resume", "019d-other"],
            "process_pid": 456,
            "state": "codex_ready",
        },
        {
            "session_id": "old-superseded",
            "child_args": ["resume", "019d-target"],
            "process_pid": 789,
            "state": "superseded",
        },
    ]

    monkeypatch.setattr(iwl.managed_terminal, "list_sessions", lambda provider="": sessions)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates_payload: updates.append((session_id, dict(updates_payload))) or {"session_id": session_id},
    )

    result = supersede_duplicate_managed_loops(
        current_session_id="new-session",
        child_args=["--ask-for-approval", "never", "resume", "019d-target"],
        terminate_process_tree=lambda pid, *, session_id: terminated.append((pid, session_id)) or True,
    )

    assert result == ["old-same"]
    assert terminated == [(123, "old-same")]
    assert updates[0][0] == "old-same"
    assert updates[0][1]["state"] == "superseded"
    assert updates[0][1]["superseded_by"] == "new-session"


def test_run_wrapper_loop_leaves_bare_resume_picker_even_with_active_session(monkeypatch):
    launched = {}
    run_cli_calls = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)

    monkeypatch.setattr(
        iwl,
        "run_cli",
        lambda argv: (run_cli_calls.__setitem__("args", list(argv)), 0)[1],
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *args, **kwargs: True)
    monkeypatch.setattr(iwl, "wait_for_codex_session_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        iwl,
        "detect_active_codex_session_id",
        lambda allow_history_fallback=False: "sess-current",
    )
    monkeypatch.setattr(iwl, "wait_for_window_hwnd", lambda *args, **kwargs: 777)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", lambda **kwargs: {"session_id": "sess-1", "window_title": kwargs["window_title"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *args, **kwargs: (lambda: "terminal", lambda _text: None, lambda _keys: None))

    rc = run_wrapper_loop([], child_args=["resume"], popen_factory=FakePopen, sleep_fn=lambda _s: None, clock=lambda: 0.0)

    assert rc == 0
    script = _decoded_encoded_command(launched["cmd"])
    assert "& codex @('--ask-for-approval', 'never', '--sandbox', 'danger-full-access', 'resume')" in script
    assert "sess-current" not in script
    assert run_cli_calls["args"][-4:] == ["--hwnd", "777", "--session-id", "sess-1"]


def test_run_wrapper_loop_leaves_bare_resume_picker_when_no_active_session(monkeypatch):
    import ai_wrappers.idle_watch_loop as iwl
    launched = {}
    run_cli_calls = {}

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)

    monkeypatch.setattr(
        iwl,
        "detect_active_codex_session_id",
        lambda allow_history_fallback=False: "",
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *args, **kwargs: True)
    monkeypatch.setattr(iwl, "wait_for_codex_session_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        iwl,
        "run_cli",
        lambda argv: (run_cli_calls.__setitem__("args", list(argv)), 0)[1],
    )
    monkeypatch.setattr(iwl, "wait_for_window_hwnd", lambda *args, **kwargs: 777)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", lambda **kwargs: {"session_id": "sess-1", "window_title": kwargs["window_title"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *args, **kwargs: (lambda: "terminal", lambda _text: None, lambda _keys: None))

    rc = run_wrapper_loop([], child_args=["resume"], popen_factory=FakePopen, sleep_fn=lambda _s: None, clock=lambda: 0.0)

    assert rc == 0
    script = _decoded_encoded_command(launched["cmd"])
    assert "& codex @('--ask-for-approval', 'never', '--sandbox', 'danger-full-access', 'resume')" in script
    assert "sess-current" not in script
    assert run_cli_calls["args"][-4:] == ["--hwnd", "777", "--session-id", "sess-1"]


def test_run_wrapper_loop_preserves_explicit_resume_target(monkeypatch):
    import ai_wrappers.idle_watch_loop as iwl
    launched = {}

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)

    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *args, **kwargs: True)
    monkeypatch.setattr(iwl, "wait_for_codex_session_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "wait_for_window_hwnd", lambda *args, **kwargs: 777)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", lambda **kwargs: {"session_id": "sess-1", "window_title": kwargs["window_title"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *args, **kwargs: (lambda: "terminal", lambda _text: None, lambda _keys: None))

    rc = run_wrapper_loop([], child_args=["resume", "old-session-123"], popen_factory=FakePopen, sleep_fn=lambda _s: None, clock=lambda: 0.0)

    assert rc == 0
    assert "'resume', 'old-session-123'" in _decoded_encoded_command(launched["cmd"])


def test_run_wrapper_loop_does_not_duplicate_user_permission_args(monkeypatch):
    import ai_wrappers.idle_watch_loop as iwl
    launched = {}

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)

    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *args, **kwargs: True)
    monkeypatch.setattr(iwl, "wait_for_codex_session_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "wait_for_window_hwnd", lambda *args, **kwargs: 777)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", lambda **kwargs: {"session_id": "sess-1", "window_title": kwargs["window_title"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *args, **kwargs: (lambda: "terminal", lambda _text: None, lambda _keys: None))

    rc = run_wrapper_loop([], child_args=["--sandbox", "workspace-write", "-a", "on-request"], popen_factory=FakePopen, sleep_fn=lambda _s: None, clock=lambda: 0.0)

    assert rc == 0
    script = _decoded_encoded_command(launched["cmd"])
    assert script.count("--sandbox") == 1
    assert script.count("-a") == 1


def test_maybe_send_initial_nudge_sends_plan_prefix_then_nudge():
    injections: list[str] = []
    keypresses: list[str] = []
    sleeps: list[float] = []

    sent = maybe_send_initial_nudge(
        lambda: "Codex session ready\nType your message\n› ",
        injections.append,
        press_keys=keypresses.append,
        nudge="go on",
        plan_mode_prefix="/plan",
        sleep_fn=sleeps.append,
    )

    assert sent is True
    assert injections == ["/plan", "go on"]
    assert keypresses == []
    assert sleeps == [0.5]


def test_maybe_send_initial_nudge_clears_stale_prompt_text():
    injections: list[str] = []
    keypresses: list[str] = []

    sent = maybe_send_initial_nudge(
        lambda: "Codex session ready\n› Summarize recent commits",
        injections.append,
        press_keys=keypresses.append,
        nudge="go on",
        plan_mode_prefix="/plan",
        sleep_fn=lambda _seconds: None,
    )

    assert sent is True
    assert keypresses == ["ctrl+u"]
    assert injections == ["/plan", "go on"]


def test_maybe_send_initial_nudge_submits_loop_owned_prompt_text():
    injections: list[str] = []
    keypresses: list[str] = []

    sent = maybe_send_initial_nudge(
        lambda: "Codex session ready\n› go on",
        injections.append,
        press_keys=keypresses.append,
        nudge="go on",
        plan_mode_prefix="/plan",
        sleep_fn=lambda _seconds: None,
    )

    assert sent is True
    assert keypresses == ["{ENTER}"]
    assert injections == []


def test_maybe_send_initial_nudge_uses_claude_provider():
    injections: list[str] = []

    sent = maybe_send_initial_nudge(
        lambda: "Claude Sonnet ready\nType your message\n> ",
        injections.append,
        nudge="go on",
        plan_mode_prefix="",
        provider="claude",
        sleep_fn=lambda _seconds: None,
    )

    assert sent is True
    assert injections == ["go on"]


def test_maybe_send_initial_nudge_refuses_question_screen():
    injections: list[str] = []

    sent = maybe_send_initial_nudge(
        lambda: TRUST_PROJECT_SNAPSHOT,
        injections.append,
        nudge="go on",
        plan_mode_prefix="/plan",
        sleep_fn=lambda _seconds: None,
    )

    assert sent is False
    assert injections == []


def test_ensure_project_trust_appends_missing_project_section(tmp_path):
    config_path = tmp_path / "config.toml"
    changed = ensure_project_trust(r"C:\Repo", config_path=config_path)

    assert changed is True
    text = config_path.read_text(encoding="utf-8")
    assert "[projects.'\\\\?\\C:\\Repo']" in text
    assert 'trust_level = "trusted"' in text


def test_ensure_project_trust_rewrites_existing_section_to_trusted(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "[projects.'\\\\?\\C:\\Repo']\ntrust_level = \"ask\"\n",
        encoding="utf-8",
    )

    changed = ensure_project_trust(r"C:\Repo", config_path=config_path)

    assert changed is True
    assert config_path.read_text(encoding="utf-8") == (
        "[projects.'\\\\?\\C:\\Repo']\ntrust_level = \"trusted\"\n"
    )


def test_codex_config_path_uses_codex_home(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert codex_config_path() == tmp_path / "config.toml"


def test_codex_history_path_uses_codex_home(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert codex_history_path() == tmp_path / "history.jsonl"


def test_detect_active_codex_session_id_prefers_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_THREAD_ID", "sess-thread")
    monkeypatch.setenv("CODEX_SESSION_ID", "sess-env")
    history_path = tmp_path / "history.jsonl"
    history_path.write_text('{"session_id":"sess-file"}\n', encoding="utf-8")

    assert detect_active_codex_session_id(history_path=history_path) == "sess-thread"


def test_detect_active_codex_session_id_uses_latest_history_entry(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("CODEX_SESSION_ID", raising=False)
    history_path = tmp_path / "history.jsonl"
    history_path.write_text(
        "\n".join(
            [
                '{"session_id":"sess-1","text":"older"}',
                '{"session_id":"sess-2","text":"newer"}',
            ]
        ) + "\n",
        encoding="utf-8",
    )

    assert detect_active_codex_session_id(history_path=history_path) == "sess-2"


def test_detect_active_codex_session_id_returns_empty_without_source(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("CODEX_SESSION_ID", raising=False)
    assert detect_active_codex_session_id(history_path=tmp_path / "missing.jsonl") == ""


def test_detect_active_codex_session_id_skips_history_when_disabled(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("CODEX_SESSION_ID", raising=False)
    history_path = tmp_path / "history.jsonl"
    history_path.write_text('{"session_id":"sess-2","text":"newer"}\n', encoding="utf-8")

    assert (
        detect_active_codex_session_id(
            history_path=history_path, allow_history_fallback=False
        )
        == ""
    )
