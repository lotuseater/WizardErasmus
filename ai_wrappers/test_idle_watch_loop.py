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
import ai_wrappers.wizard_pwsh_layered as layered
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
    PLAN_FIRST_PASS_OVERRIDE,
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

PLAN_PROMPT_THREE_OPTION_SNAPSHOT = """\
  Implement this plan?

  Plan: add feature X with approach A, covering tests T1 and T2.

› 1. Yes, implement this plan          Switch to Default and start coding.
  2. Yes, clear context and implement  Fresh thread. Context: 53% used.
  3. No, stay in Plan mode             Continue planning with the model.
"""

PLAN_PROMPT_THREE_OPTION_V2_SNAPSHOT = """\
  Implement this plan?

  Plan: REVISED — add feature X with approach A', covering tests T1, T2, T3,
  and including error-handling around Y.

› 1. Yes, implement this plan          Switch to Default and start coding.
  2. Yes, clear context and implement  Fresh thread. Context: 54% used.
  3. No, stay in Plan mode             Continue planning with the model.
"""

GENERIC_PROMPT_SNAPSHOT = """\
  Pick a deployment target:

› 1. Staging
  2. Production (canary only)
  3. Cancel, I'll decide later
"""

CODEX_WELCOME_SUGGESTION_SNAPSHOT = """\
╭──────────────────────────────────────────────────────────╮
│ >_ OpenAI Codex (v0.125.0-alpha.3)                       │
│                                                          │
│ model:       gpt-5.5   /model to change                  │
│ directory:   ~\\AppData\\Local\\Temp\\wizard-loop-live-tests │
│ permissions: YOLO mode                                   │
╰──────────────────────────────────────────────────────────╯

  Tip: GPT-5.5 is now available in Codex. It's our strongest agentic coding model yet,
  codebases, check assumptions with tools, and keep going until the work is done.

  Learn more: https://openai.com/index/introducing-gpt-5-5/

› Run /review on my current changes

  gpt-5.5 default · ~\\AppData\\Local\\Temp\\wizard-loop-live-tests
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

PERMISSION_ALLOW_ALL_EDITS_SESSION_SNAPSHOT = """\
  Do you want to create COMMIT_CONNECT_PS
?   ❯ 1. Yes
     2. Yes, allow all edits during this session (shift+tab)
     3. No
"""

CLAUDE_PLAN_EXECUTE_BYPASS_PERMISSIONS_SNAPSHOT = """\
  Claude has written up a plan and is ready to execute. Would you like to proceed?

❯ 1. Yes, and bypass permissions
  2. Yes
  3. No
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

LIVE_CODEX_RESUME_PICKER_SNAPSHOT = """\
Loading older sessions ...

Session restore selection

› 1. Improve loop controller | 2026-04-29T13:42:15Z | C:\\Repo | local
  2. PowerShell tab work     | 2026-04-29T13:15:00Z | C:\\Repo | local

enter to resume     esc to start new     ctrl + c to quit     tab to toggle sort     ↑/↓ to browse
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


def test_ready_prompt_ignores_full_width_private_use_residue():
    prompt_a = """\
  condition, and a warning not to send credentials or sensitive data. It does not add real payout credentials or pretend\ufe40
  Also updated /C:/Users/Oleh/Documents/GitHub/AutoEarn/docs/service-sprint-outreach-playbook.md and /C:/Users/Oleh/    \uf7d0

› Run /review on my current changes                                                                                     \uf7d0

  gpt-5.5 xhigh · ~\\Documents\\GitHub\\AutoEarn                                                                           \uf7d0
"""
    prompt_b = prompt_a.replace("\uf7d0", "\uf760").replace("\ufe40", "\u7676")
    loop, clock, injections = _make_loop(
        snapshots=[prompt_a, prompt_b, prompt_a, prompt_b, prompt_a] * 4,
        period=DEFAULT_PERIOD,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=60.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
    )

    loop.run(max_ticks=4)

    assert clock.now == 60.0
    assert loop.last_event == "prompt_idle_injected"
    assert [text for _, text in injections] == ["go on"]


def test_ready_prompt_ignores_drifting_blank_residue_rows():
    prompt_a = """\
• Continued by adding lead prioritization to the sales workflow.                                                        癶

› Use /skills to list available skills                                                                                  㒀


  gpt-5.5 xhigh · ~\\Documents\\GitHub\\AutoEarn                                                                           㒀
"""
    prompt_b = """\
• Continued by adding lead prioritization to the sales workflow.                                                        \x1e


› Use /skills to list available skills                                                                                  傸

  gpt-5.5 xhigh · ~\\Documents\\GitHub\\AutoEarn                                                                           傸
"""
    loop, clock, injections = _make_loop(
        snapshots=[prompt_a, prompt_b, prompt_a, prompt_b, prompt_a] * 4,
        period=DEFAULT_PERIOD,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=60.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
    )

    loop.run(max_ticks=4)

    assert clock.now == 60.0
    assert loop.last_event == "prompt_idle_injected"
    assert [text for _, text in injections] == ["go on"]


def test_ready_prompt_ignores_running_word_above_prompt():
    prompt = """\
• Continued the private-input flow by copying templates into ignored local files and running the pipeline.
  Verification passed:
  - python scripts/check_launch_readiness.py --mode public-launch

› Write tests for @filename

  gpt-5.5 default · ~\\Documents\\GitHub\\AutoEarn
"""
    loop, clock, injections = _make_loop(
        snapshots=[prompt] * 6,
        period=DEFAULT_PERIOD,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=60.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
    )

    loop.run(max_ticks=4)

    assert clock.now == 60.0
    assert loop.last_event == "prompt_idle_injected"
    assert [text for _, text in injections] == ["ctrl+u", "go on"]


def test_working_status_timer_drift_does_not_block_stale_prompt_nudge():
    snapshot_a = """\
• Running python scripts/check_service_sprint_sales_pipeline.py

◦ Working (47s • esc to interrupt)

› Write tests for @filename

  gpt-5.5 default · ~\\Documents\\GitHub\\AutoEarn
"""
    snapshot_b = snapshot_a.replace("47s", "1m 47s")
    loop, clock, injections = _make_loop(
        snapshots=[snapshot_a, snapshot_b, snapshot_a, snapshot_b, snapshot_a] * 3,
        period=60.0,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=10.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
    )

    loop.run(max_ticks=6)

    assert clock.now == 60.0
    assert loop.last_event == "prompt_idle_injected"
    assert [text for _, text in injections] == ["ctrl+u", "go on"]


def test_prompt_tip_is_not_treated_as_user_text():
    snapshot = """\
◦ Working (2m 53s • esc to interrupt)

› Use /skills to list available skills

  gpt-5.5 xhigh · ~\\Documents\\GitHub\\open_ai\\codex
"""
    loop, clock, injections = _make_loop(
        snapshots=[snapshot] * 8,
        period=60.0,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=10.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
    )

    loop.run(max_ticks=6)

    assert clock.now == 60.0
    assert loop.last_event == "prompt_idle_injected"
    assert [text for _, text in injections] == ["go on"]


def test_reset_output_is_not_dropped_as_footer_noise():
    before = """\
Previous output

›

  gpt-5.5 xhigh · ~\\Documents\\GitHub\\AutoEarn
"""
    after = """\
Previous output
error: git reset failed

›

  gpt-5.5 xhigh · ~\\Documents\\GitHub\\AutoEarn
"""

    assert (
        iwl._normalize_snapshot_for_change_detection(after)
        != iwl._normalize_snapshot_for_change_detection(before)
    )
    assert "git reset failed" in iwl._normalize_snapshot_for_change_detection(after)


def test_reset_footer_hint_is_still_dropped_as_status_noise():
    snapshot = """\
Previous output

›

  tab to queue message · reset
"""

    assert iwl._normalize_snapshot_for_change_detection(snapshot) == "Previous output\n›"


def test_queued_go_on_during_active_work_waits_then_submits_once():
    keys: list[str] = []
    snapshot = """\
• Running python scripts/check_service_sprint_sales_pipeline.py

◦ Working (47s • esc to interrupt)

› go on

  tab to queue message · Plan mode
"""
    loop, clock, injections = _make_loop(
        snapshots=[snapshot] * 20,
        period=60.0,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=10.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
        press_keys=keys.append,
    )

    loop.run(max_ticks=6)

    assert clock.now == 60.0
    assert loop.last_event == "prompt_idle_injected"
    assert keys == ["{ENTER}"]
    assert injections == []
    assert loop.nudge_count == 1


def test_nudge_cooldown_prevents_prompt_idle_spam():
    snapshot = "Codex ready\nType your message\n› "
    loop, clock, injections = _make_loop(
        snapshots=[snapshot] * 30,
        period=300.0,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=60.0,
    )

    loop.run(max_ticks=8)

    assert clock.now == 120.0
    assert [text for _, text in injections] == ["go on"]
    assert loop.last_event == "nudge_cooldown_wait"


def test_stale_working_status_above_prompt_allows_full_period_nudge():
    snapshot = """\
• Running python scripts/check_service_sprint_sales_pipeline.py

◦ Working (47s • esc to interrupt)

› Write tests for @filename

  gpt-5.5 default · ~\\Documents\\GitHub\\AutoEarn
"""
    loop, clock, injections = _make_loop(
        snapshots=[snapshot] * 6,
        period=60.0,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=10.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
    )

    loop.run(max_ticks=6)

    assert clock.now == 60.0
    assert loop.last_event == "prompt_idle_injected"
    assert [text for _, text in injections] == ["ctrl+u", "go on"]


def test_initial_silence_age_does_not_immediately_nudge_active_status_prompt():
    snapshot = """\
◦ Working (5m 32s • esc to interrupt)

› Write tests for @filename

  gpt-5.5 default · ~\\Documents\\GitHub\\AutoEarn
"""
    loop, clock, injections = _make_loop(
        snapshots=[snapshot] * 6,
        period=60.0,
        menu_detector=default_menu_detector,
        prompt_idle_timeout=10.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
        initial_silence_age=600.0,
    )

    loop.run(max_ticks=1)

    assert clock.now == 10.0
    assert loop.last_event == "silent_wait"
    assert injections == []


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


def test_right_margin_glyph_drift_does_not_reset_stale_prompt_timer():
    """Right-edge console residue must not look like agent progress."""
    prompt_a = "Codex ready\n› Summarize recent commits" + (" " * 94) + "癶"
    prompt_b = "Codex ready\n› Summarize recent commits" + (" " * 94) + "\u001e"
    snapshots = [prompt_a, prompt_b, prompt_a, prompt_b, prompt_a]
    state = {"i": 0}

    def observer():
        i = state["i"]
        state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    keys: list[str] = []
    injections: list[str] = []
    fc = FakeClock()
    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=injections.append,
        press_keys=keys.append,
        nudge="go on",
        period=5.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="codex",
        prompt_idle_timeout=10.0,
    )

    loop.run(max_ticks=1)

    assert loop.last_event == "prompt_idle_injected"
    assert keys == []
    assert injections == ["go on"]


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


def test_resolve_period_floors_for_claude(monkeypatch):
    """Claude floor protects against launchers passing tiny periods that
    would otherwise hammer the Anthropic API faster than the 5-min cache TTL.
    """
    from ai_wrappers.idle_watch_loop import CLAUDE_MIN_PERIOD
    monkeypatch.delenv("WIZARD_TEAM_APP_MANAGED", raising=False)
    # Below floor → raised to floor.
    assert resolve_period(5.0, provider="claude") == CLAUDE_MIN_PERIOD
    # At/above floor → unchanged.
    assert resolve_period(CLAUDE_MIN_PERIOD, provider="claude") == CLAUDE_MIN_PERIOD
    assert resolve_period(600.0, provider="claude") == 600.0
    # Codex (and unknown providers) bypass the floor entirely.
    assert resolve_period(5.0, provider="codex") == 5.0
    assert resolve_period(5.0) == 5.0  # default provider


def test_resolve_period_team_app_overrides_claude_floor(monkeypatch):
    """Team-App watchdog ceiling (90 s) wins over Claude floor (120 s) so
    the agent isn't killed by the stall-recovery thread before the nudge
    fires. The Team App is opt-in, so this only matters when the env flag
    is set.
    """
    monkeypatch.setenv("WIZARD_TEAM_APP_MANAGED", "1")
    # Claude floor would push to 120 s, Team-App cap then clamps to 90 s.
    assert resolve_period(5.0, provider="claude") == TEAM_APP_MAX_PERIOD
    assert resolve_period(300.0, provider="claude") == TEAM_APP_MAX_PERIOD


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
        observer=_sequence_observer(["› please inspect the failing import path"] * 20),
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


def test_prompt_text_tip_is_ignored_after_idle_timeout():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    loop = IdleWatchLoop(
        observer=_sequence_observer(["Codex ready\n› Summarize recent commits"] * 20),
        injector=lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        period=300.0,
        plan_mode_prefix="/plan",
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
        prompt_idle_timeout=60.0,
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    loop.run(max_ticks=1)

    assert clock.now == 60.5
    assert keypresses == []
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


def test_nudge_submits_loop_owned_prompt_text_after_stale_active_work():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    snapshot = """\
◦ Working (47s • esc to interrupt)

› go on
"""
    loop = IdleWatchLoop(
        observer=_sequence_observer([snapshot] * 20),
        injector=lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        period=60.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
        prompt_idle_timeout=10.0,
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    loop.run(max_ticks=6)

    assert keypresses == ["{ENTER}"]
    assert injections == []
    assert loop.last_event == "prompt_idle_injected"


def test_nudge_clears_repeated_loop_owned_prompt_text_before_retrying():
    clock = FakeClock()
    injections: list[str] = []
    keypresses: list[str] = []
    snapshot = """\
› go on
  go on
  go on
"""
    loop = IdleWatchLoop(
        observer=_sequence_observer([snapshot] * 20),
        injector=lambda text: injections.append(text),
        press_keys=lambda keys: keypresses.append(keys),
        period=1.0,
        prompt_clear_keys=DEFAULT_PROMPT_CLEAR_KEYS,
        clock=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    loop.run(max_ticks=1)

    assert keypresses == ["ctrl+u"]
    assert injections == ["go on"]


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


def test_default_menu_detector_prefers_allow_all_edits_session_option():
    decision = default_menu_detector(PERMISSION_ALLOW_ALL_EDITS_SESSION_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "permission"
    assert decision.answer_label == "allow_session"
    assert decision.down_presses == 1
    assert decision.target_number == 2


def test_default_menu_detector_prefers_bypass_permissions_option():
    decision = default_menu_detector(CLAUDE_PLAN_EXECUTE_BYPASS_PERMISSIONS_SNAPSHOT)
    assert decision is not None
    assert decision.kind == "permission"
    assert decision.answer_label == "always_allow"
    assert decision.down_presses == 0
    assert decision.target_number == 1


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
    assert classify_terminal_state("[process exited with code 0]\nPS C:\\repo> ") == "process_exited"
    assert classify_terminal_state(TRUST_PROJECT_SNAPSHOT) == "question"
    assert classify_terminal_state(TRUST_DIRECTORY_CONTENTS_SNAPSHOT) == "question"
    assert classify_terminal_state(PLAN_MODE_SNAPSHOT) == "plan_mode"
    assert classify_terminal_state(FAST_RESUME_PICKER_SNAPSHOT) == "resume_picker"
    assert classify_terminal_state(LIVE_CODEX_RESUME_PICKER_SNAPSHOT) == "resume_picker"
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
    assert default_menu_detector(LIVE_CODEX_RESUME_PICKER_SNAPSHOT) is None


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


def test_first_plan_prompt_says_no_and_asks_for_improvement():
    loop, clock, injections = _make_loop(
        snapshots=[PLAN_PROMPT_SNAPSHOT] * 200,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    assert texts == ["{DOWN}", "{ENTER}", PLAN_FIRST_PASS_OVERRIDE]
    assert loop.plan_menu_answer_count == 1
    assert DEFAULT_NUDGE not in texts


def test_three_option_plan_prompt_selects_no_stay_in_plan_mode():
    loop, _, injections = _make_loop(
        snapshots=[PLAN_PROMPT_THREE_OPTION_SNAPSHOT] * 200,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    assert texts == ["{DOWN}", "{DOWN}", "{ENTER}", PLAN_FIRST_PASS_OVERRIDE]
    assert loop.plan_menu_answer_count == 1
    assert DEFAULT_NUDGE not in texts


def test_changed_plan_prompt_says_yes_without_override_after_first_decline():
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
    assert texts[:3] == ["{DOWN}", "{ENTER}", PLAN_FIRST_PASS_OVERRIDE]
    assert texts[3:] == ["{ENTER}"]
    assert loop.plan_menu_answer_count == 0  # reset after accept


def test_three_option_changed_plan_accepts_option_one_after_first_decline():
    snapshots = [PLAN_PROMPT_THREE_OPTION_SNAPSHOT] * 14 + [PLAN_PROMPT_THREE_OPTION_V2_SNAPSHOT] * 200
    loop, _, injections = _make_loop(
        snapshots=snapshots,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=90.0)
    texts = [t for _, t in injections]
    assert texts[:4] == ["{DOWN}", "{DOWN}", "{ENTER}", PLAN_FIRST_PASS_OVERRIDE]
    assert texts[4:] == ["{ENTER}"]
    assert loop.plan_menu_answer_count == 0


def test_third_plan_question_starts_the_two_pass_flow_over():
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
    assert texts[:3] == ["{DOWN}", "{ENTER}", PLAN_FIRST_PASS_OVERRIDE]
    assert "{ENTER}" in texts[3:]
    idx_v2_accept = texts.index("{ENTER}", 3)
    assert texts[idx_v2_accept + 1 : idx_v2_accept + 4] == [
        "{DOWN}", "{ENTER}", PLAN_FIRST_PASS_OVERRIDE,
    ]
    assert loop.plan_menu_answer_count == 1


def test_menu_retries_if_menu_still_present_after_another_timeout():
    loop, _, injections = _make_loop(
        snapshots=[PLAN_PROMPT_SNAPSHOT] * 200,
        period=5.0,
        menu_detector=default_menu_detector,
        menu_timeout=60.0,
    )
    loop.run(max_seconds=125.0)
    texts = [t for _, t in injections]
    assert texts == [
        "{DOWN}", "{ENTER}", PLAN_FIRST_PASS_OVERRIDE,
        "{DOWN}", "{ENTER}", PLAN_FIRST_PASS_OVERRIDE,
    ]
    assert loop.menu_answer_count == 2
    assert loop.plan_menu_answer_count == 1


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
    assert presses == ["{DOWN}", "{ENTER}"]
    assert injections == [PLAN_FIRST_PASS_OVERRIDE]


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
    # Skip the new "probe before sleep" gate (Fix 3) so this test stays
    # focused on the sleep+retry path. The probe path is covered
    # separately in test_rate_limit_probe_*.
    loop.rate_limit_probed = True
    loop.run(max_ticks=1)
    # Loop wakes the menu-poll cadence (15 s), then performs the chunked
    # rate-limit sleep — 1800 s broken into 60 s slices for early-wake
    # signal polling (Fix 7 chunked sleep).
    assert clock.sleep_calls[0] == 15.0
    rate_limit_sleeps = clock.sleep_calls[1:]
    assert sum(rate_limit_sleeps) == pytest.approx(1800.0)
    assert all(slice_s <= 60.0 for slice_s in rate_limit_sleeps)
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
    loop.rate_limit_probed = True  # focus on recovery path; see test above

    loop.run(max_ticks=1)

    assert clock.sleep_calls[0] == 15.0
    rate_limit_sleeps = clock.sleep_calls[1:]
    assert sum(rate_limit_sleeps) == pytest.approx(1800.0)
    assert all(slice_s <= 60.0 for slice_s in rate_limit_sleeps)
    assert [text for _, text in injections] == [DEFAULT_NUDGE]
    assert loop.last_event == "rate_limit_wait"
    # Status messages: SystemSleepGuard banner, then the rate-limit
    # announcement, then the post-sleep nudge announcement. The exact
    # final-line wording can shift if Fix 4 adds a post-wake retry
    # status line later, so assert the key markers instead of an exact
    # equality.
    assert statuses[0] == "Prevent system sleep while loop is running"
    assert any(s.startswith("Rate limit visible; sleep ") for s in statuses)
    assert "Type 'go on'" in statuses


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


def test_process_exited_snapshot_blocks_injection_and_emits_signal():
    emits: list[tuple[str, dict]] = []
    loop, _, injections = _make_loop(
        snapshots=["[process exited with code 0]\nPS C:\\repo> "] * 20,
        period=2.0,
        plan_mode_prefix="/plan",
    )
    loop.signal_emit = lambda topic, data: emits.append((topic, data))
    loop.run(max_ticks=2)
    assert injections == []
    assert loop.last_event == "process_exited_wait"
    assert "wizard.loop.process_exited" in [topic for topic, _ in emits]


# ── CLI dummy mode ─────────────────────────────────────────────────────

@pytest.fixture
def no_real_sleep(monkeypatch):
    """Replace time.sleep inside the module so CLI tests do not block.

    Also strip Wizard loop env vars that the parent process may have set
    (``WIZARD_LOOP_SIGNAL_DIR``, ``WIZARD_LOOP_SESSION_ID``,
    ``WIZARD_PWSH_CONTROL_PIPE``). Without this, dummy-mode tests run
    inside a managed-loop Claude session pick up the parent's idle/busy
    hook signal directory and hit the hook-driven idle path instead of
    the regex/dummy path the tests are exercising — observed 2026-05-04
    on a Wizard-managed Claude Code session.
    """
    import ai_wrappers.idle_watch_loop as iwl
    monkeypatch.setattr(iwl.time, "sleep", lambda _s: None)
    for var in (
        "WIZARD_LOOP_SIGNAL_DIR",
        "WIZARD_LOOP_SESSION_ID",
        "WIZARD_PWSH_CONTROL_PIPE",
    ):
        monkeypatch.delenv(var, raising=False)
    # Disable the Claude period floor so tests using ``--period 1`` (or
    # similar tiny values) still fire the configured number of ticks.
    # In production the floor stops launchers from hammering the Anthropic
    # API; in tests it would just silence them. Tests that explicitly want
    # to verify the floor set the env var directly (see
    # ``test_resolve_period_floors_for_claude``).
    monkeypatch.setenv("WIZARD_LOOP_CLAUDE_MIN_PERIOD", "0")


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
        ["--period", "60", "--new-window"],
        child_args=["resume", "sess-explicit"],
        env={"WIZARD_LOOP_TEST": "1"},
        popen_factory=FakePopen,
        find_window=fake_find_window,
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    assert launched["cmd"][:3] == [r"C:\Tools\pwsh.exe", "-NoLogo", "-EncodedCommand"]
    assert "cmd.exe" not in [str(part).lower() for part in launched["cmd"]]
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
    monkeypatch.setenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", "0")
    monkeypatch.setenv("WIZARD_LOOP_USE_CURRENT_WT", "0")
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
        ["--provider", "claude", "--no-bootstrap", "--new-window"],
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
    monkeypatch.setenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", "0")
    monkeypatch.setenv("WIZARD_LOOP_USE_CURRENT_WT", "0")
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
    assert "--initial-nudge" not in run_cli_calls["args"]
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
    monkeypatch.setenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", "0")
    monkeypatch.setenv("WIZARD_LOOP_USE_CURRENT_WT", "0")
    monkeypatch.setattr(iwl, "wait_for_window_hwnd", lambda *args, **kwargs: 777)
    monkeypatch.setattr(iwl.managed_terminal, "create_session", lambda **kwargs: {"session_id": "sess-1", "window_title": kwargs["window_title"]})
    monkeypatch.setattr(iwl.managed_terminal, "update_session", lambda session_id, **updates: {"session_id": session_id, **updates})
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *args, **kwargs: (lambda: "terminal", lambda _text: None, lambda _keys: None))

    rc = run_wrapper_loop([], child_args=["resume"], popen_factory=FakePopen, sleep_fn=lambda _s: None, clock=lambda: 0.0)

    assert rc == 0
    script = _decoded_encoded_command(launched["cmd"])
    assert "& codex @('--ask-for-approval', 'never', '--sandbox', 'danger-full-access', 'resume')" in script
    assert "sess-current" not in script
    assert "--initial-nudge" not in run_cli_calls["args"]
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


def test_opens_manual_resume_picker_only_for_unresolved_resume_targets():
    assert iwl._opens_manual_resume_picker(["resume"]) is True
    assert iwl._opens_manual_resume_picker(["--sandbox", "danger-full-access", "resume"]) is True
    assert iwl._opens_manual_resume_picker(["resume", "--latest"]) is True
    assert iwl._opens_manual_resume_picker(["--resume"]) is True
    assert iwl._opens_manual_resume_picker(["-r"]) is True

    assert iwl._opens_manual_resume_picker(["resume", "019d-target"]) is False
    assert iwl._opens_manual_resume_picker(["--resume", "019d-target"]) is False
    assert iwl._opens_manual_resume_picker(["-r", "019d-target"]) is False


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


def test_maybe_send_initial_nudge_ignores_prompt_tip():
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
    assert keypresses == []
    assert injections == ["/plan", "go on"]


def test_maybe_send_initial_nudge_waits_on_codex_welcome_suggestion():
    injections: list[str] = []
    keypresses: list[str] = []

    sent = maybe_send_initial_nudge(
        lambda: CODEX_WELCOME_SUGGESTION_SNAPSHOT,
        injections.append,
        press_keys=keypresses.append,
        nudge="go on",
        plan_mode_prefix="/plan",
        sleep_fn=lambda _seconds: None,
    )

    assert sent is False
    assert keypresses == []
    assert injections == []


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


# ── --prompt + --new-window + wt-tab spawn ─────────────────────────────


def test_split_loop_modifier_args_recognizes_prompt_option():
    present, loop_args, child_args = split_loop_modifier_args(
        ["loop", "--prompt", "study repo for tokens", "--period", "60"]
    )
    assert present is True
    assert loop_args == ["--prompt", "study repo for tokens", "--period", "60"]
    assert child_args == []


def test_split_loop_modifier_args_recognizes_new_window_and_wt_window():
    present, loop_args, child_args = split_loop_modifier_args(
        ["resume", "loop", "--new-window", "--same-window", "--wt-window", "alt-loops"]
    )
    assert present is True
    assert loop_args == ["--new-window", "--same-window", "--wt-window", "alt-loops"]
    assert child_args == ["resume"]


def test_split_loop_modifier_args_supports_loop_resume_forms():
    present, loop_args, child_args = split_loop_modifier_args(["loop", "resume"])
    assert present is True
    assert loop_args == []
    assert child_args == ["resume"]

    present, loop_args, child_args = split_loop_modifier_args(["loop", "resume", "old-session"])
    assert present is True
    assert loop_args == []
    assert child_args == ["resume", "old-session"]


def test_run_cli_accepts_prompt_arg(no_real_sleep, monkeypatch):
    """`run_cli` must accept --prompt and surface it on the parsed args."""
    captured = {}
    import ai_wrappers.idle_watch_loop as iwl

    real_loop_cls = iwl.IdleWatchLoop

    class SpyLoop(real_loop_cls):
        def __init__(self, *a, **kw):
            captured["nudge"] = kw.get("nudge")
            super().__init__(*a, **kw)

        def run(self, *a, **kw):
            return 0

    def spy_initial_nudge(*args, **kwargs):
        captured["initial_prompt"] = kwargs.get("initial_prompt", "")
        captured["initial_in_plan"] = kwargs.get("initial_prompt_in_plan_mode")
        return True

    monkeypatch.setattr(iwl, "IdleWatchLoop", SpyLoop)
    monkeypatch.setattr(iwl, "maybe_send_initial_nudge", spy_initial_nudge)
    rc = run_cli([
        "--mode", "dummy", "--max-ticks", "0",
        "--prompt", "study repo for tokens",
    ])
    assert rc == 0
    assert captured["initial_prompt"] == "study repo for tokens"
    assert captured["initial_in_plan"] is True


def test_run_cli_no_plan_mode_prompt_disables_plan_entry(no_real_sleep, monkeypatch):
    captured = {}
    import ai_wrappers.idle_watch_loop as iwl

    real_loop_cls = iwl.IdleWatchLoop

    class SpyLoop(real_loop_cls):
        def run(self, *a, **kw):
            return 0

    def spy_initial_nudge(*args, **kwargs):
        captured["initial_in_plan"] = kwargs.get("initial_prompt_in_plan_mode")
        return True

    monkeypatch.setattr(iwl, "IdleWatchLoop", SpyLoop)
    monkeypatch.setattr(iwl, "maybe_send_initial_nudge", spy_initial_nudge)
    rc = run_cli([
        "--mode", "dummy", "--max-ticks", "0",
        "--prompt", "improve PowerShell tabs",
        "--no-plan-mode-prompt",
    ])
    assert rc == 0
    assert captured["initial_in_plan"] is False


def test_loop_uses_current_wt_window_only_for_real_wt_tab(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_LOOP_USE_CURRENT_WT", raising=False)
    monkeypatch.setenv("WT_SESSION", "controller-tab")
    monkeypatch.setattr(iwl, "_console_window_class_name", lambda: "PseudoConsoleWindow")
    assert iwl._loop_uses_current_wt_window([]) is True
    assert iwl._loop_uses_current_wt_window(["--new-window"]) is False
    assert iwl._loop_uses_current_wt_window(["--wt-window", "wizard-loops"]) is False

    monkeypatch.setattr(iwl, "_console_window_class_name", lambda: "ConsoleWindowClass")
    assert iwl._loop_uses_current_wt_window([]) is False
    assert iwl._loop_uses_current_wt_window(["--new-window"]) is False
    assert iwl._loop_uses_current_wt_window(["--wt-window", "wizard-loops"]) is False
    assert iwl._loop_uses_current_wt_window(["--same-window"]) is False

    monkeypatch.delenv("WT_SESSION", raising=False)
    assert iwl._loop_uses_current_wt_window([]) is False
    assert iwl._loop_uses_current_wt_window(["--same-window"]) is False
    monkeypatch.setenv("WIZARD_LOOP_USE_CURRENT_WT", "1")
    assert iwl._loop_uses_current_wt_window([]) is True


def test_loop_uses_current_wt_window_honors_env_opt_out(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.setenv("WT_SESSION", "controller-tab")
    monkeypatch.setenv("WIZARD_LOOP_USE_CURRENT_WT", "0")
    assert iwl._loop_uses_current_wt_window([]) is False


def test_maybe_send_initial_nudge_uses_prompt_in_plan_mode():
    """--prompt should enter Claude plan mode (shift+TAB) before typing the
    seed text; the default 'go on' nudge must be replaced."""
    typed: list[str] = []
    keys: list[str] = []
    sent = maybe_send_initial_nudge(
        observer=lambda: "› ",  # idle Claude prompt
        injector=typed.append,
        press_keys=keys.append,
        nudge="go on",
        plan_mode_prefix="",
        plan_mode_enter_keys="",  # rely on provider default
        prompt_clear_keys="",
        provider="claude",
        menu_detector=None,
        sleep_fn=lambda _s: None,
        menu_type_gap=0.0,
        initial_prompt="implement loop tab spawning",
        initial_prompt_in_plan_mode=True,
    )
    assert sent is True
    assert "shift+{TAB}" in keys, (
        "Claude provider must enter plan mode via shift+TAB before the prompt"
    )
    assert typed == ["implement loop tab spawning"]
    assert "go on" not in typed


def test_maybe_send_initial_nudge_codex_uses_slash_plan_prefix():
    typed: list[str] = []
    keys: list[str] = []
    sent = maybe_send_initial_nudge(
        observer=lambda: "› ",
        injector=typed.append,
        press_keys=keys.append,
        nudge="go on",
        plan_mode_prefix="",
        plan_mode_enter_keys="",
        prompt_clear_keys="",
        provider="codex",
        menu_detector=None,
        sleep_fn=lambda _s: None,
        menu_type_gap=0.0,
        initial_prompt="study repo for tokens",
        initial_prompt_in_plan_mode=True,
    )
    assert sent is True
    assert keys == [], "Codex has no plan-mode keystroke; only the /plan prefix"
    assert typed == ["/plan", "study repo for tokens"]


def test_maybe_send_initial_nudge_no_plan_mode_prompt_skips_plan_entry():
    typed: list[str] = []
    keys: list[str] = []
    sent = maybe_send_initial_nudge(
        observer=lambda: "› ",
        injector=typed.append,
        press_keys=keys.append,
        nudge="go on",
        plan_mode_prefix="",
        plan_mode_enter_keys="",
        prompt_clear_keys="",
        provider="claude",
        menu_detector=None,
        sleep_fn=lambda _s: None,
        menu_type_gap=0.0,
        initial_prompt="continue work on token-saving repo loader",
        initial_prompt_in_plan_mode=False,
    )
    assert sent is True
    assert keys == [], "no_plan_mode_prompt must skip the plan-mode entry key"
    assert typed == ["continue work on token-saving repo loader"]


def test_maybe_send_initial_nudge_falls_back_to_nudge_when_no_prompt():
    typed: list[str] = []
    sent = maybe_send_initial_nudge(
        observer=lambda: "› ",
        injector=typed.append,
        nudge="go on",
        plan_mode_prefix="",
        plan_mode_enter_keys="",
        prompt_clear_keys="",
        provider="codex",
        menu_detector=None,
        sleep_fn=lambda _s: None,
        menu_type_gap=0.0,
    )
    assert sent is True
    assert typed == ["go on"]


def test_run_wrapper_loop_propagates_prompt_to_attach_args(monkeypatch):
    captured: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            captured["cmd"] = list(cmd)
            self.pid = 4242

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-prompt-1", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: None)  # force legacy path

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap", "--prompt", "study tokens"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 9001},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert rc == 0
    argv = captured["argv"]
    assert "--prompt" in argv
    assert argv[argv.index("--prompt") + 1] == "study tokens"
    # Spawn-only flags must NOT leak into attach args
    assert "--new-window" not in argv
    assert "--wt-window" not in argv


def test_run_wrapper_loop_fresh_no_prompt_seeds_plan_mode_go_on(monkeypatch):
    captured: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            captured["cmd"] = list(cmd)
            self.pid = 4244

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-fresh-plan", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: None)

    rc = run_wrapper_loop(
        ["--provider", "codex", "--no-bootstrap"],
        child_args=[],
        command_name="codex",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 9003},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    argv = captured["argv"]
    assert "--prompt" in argv
    assert argv[argv.index("--prompt") + 1] == DEFAULT_NUDGE


def test_run_wrapper_loop_resume_picker_does_not_seed_fresh_prompt(monkeypatch):
    captured: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            captured["cmd"] = list(cmd)
            self.pid = 4245

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-resume-picker", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: None)

    rc = run_wrapper_loop(
        ["--provider", "codex", "--no-bootstrap"],
        child_args=["resume"],
        command_name="codex",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 9004},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    assert "--prompt" not in captured["argv"]


def test_run_wrapper_loop_strips_spawn_only_flags_from_attach_args(monkeypatch):
    captured: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            captured["cmd"] = list(cmd)
            self.pid = 4243

    def fake_run_cli(argv):
        captured["argv"] = list(argv)
        return 0

    monkeypatch.setattr(iwl, "run_cli", fake_run_cli)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-spawn", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap", "--new-window", "--wt-window", "alt"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 9002},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert rc == 0
    argv = captured["argv"]
    assert "--new-window" not in argv
    assert "--wt-window" not in argv
    assert "alt" not in argv


def test_run_wrapper_loop_default_uses_new_console_even_when_wt_available(monkeypatch):
    """Default wrapper loop launch uses a separate visible console."""
    launched: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            launched["env"] = dict(env or {})
            launched["creationflags"] = creationflags
            self.pid = 7777

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-tab", "window_title": kw["window_title"], "provider": kw["provider"]},
    )

    session_updates: list = []

    def fake_update_session(session_id, **updates):
        session_updates.append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}

    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    # Pretend wt.exe is on PATH at a known location.
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: r"C:\tools\wt.exe")
    monkeypatch.setenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", "0")
    monkeypatch.setenv("WIZARD_LOOP_USE_CURRENT_WT", "0")
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setenv("WIZARD_PWSH_CONTROL_PIPE", "wizard-loop-parent-driver")
    monkeypatch.delenv("WIZARD_LOOP_WT_WINDOW", raising=False)

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 4250},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert rc == 0
    cmd = launched["cmd"]
    assert cmd[0] != r"C:\tools\wt.exe"
    assert "new-tab" not in cmd
    assert r"C:\Tools\pwsh.exe" in cmd
    assert "-EncodedCommand" in cmd
    spawn_modes = [up for _sid, up in session_updates if up.get("spawn_mode")]
    assert spawn_modes, "spawn_mode must be persisted on the managed-terminal record"
    assert spawn_modes[0]["spawn_mode"] == "new_console"
    assert spawn_modes[0]["wt_window_id"] == ""
    assert launched["env"]["WIZARD_PWSH_CONTROL"] == "1"
    assert (
        launched["env"]["WIZARD_PWSH_CONTROL_PIPE"]
        == "wizard-loop-sess-tab"
    )
    assert spawn_modes[0]["loop_target_pwsh_pipe"] == "wizard-loop-sess-tab"


def test_run_wrapper_loop_rehosts_controller_before_launching_target(monkeypatch):
    captured: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, **_kwargs):
            captured["cmd"] = list(cmd)
            captured["env"] = dict(env or {})
            self.pid = 7788

    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_LOOP_REHOSTED", raising=False)
    monkeypatch.delenv("WT_SESSION", raising=False)
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: r"C:\tools\wt.exe")
    monkeypatch.setattr(iwl.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: (_ for _ in ()).throw(AssertionError("rehost parent should not launch target")))
    monkeypatch.setattr(iwl, "run_cli", lambda _argv: (_ for _ in ()).throw(AssertionError("rehost parent should not attach")))

    rc = run_wrapper_loop(
        ["--period", "20", "--prompt-idle-timeout", "5"],
        child_args=["resume"],
        command_name="codex",
    )

    assert rc == 0
    assert captured["cmd"][:4] == [r"C:\tools\wt.exe", "-w", "wizard-loops", "new-tab"]
    assert captured["cmd"][captured["cmd"].index("--title") + 1] == "Codex Loop Controller"
    assert "--tabColor" in captured["cmd"]
    encoded_index = captured["cmd"].index("-EncodedCommand")
    script = base64.b64decode(captured["cmd"][encoded_index + 1]).decode("utf-16le")
    assert "$env:WIZARD_LOOP_REHOSTED = '1'" in script
    assert "$env:WIZARD_LOOP_USE_CURRENT_WT = '1'" in script
    assert "$env:WIZARD_PWSH_CONTROL = '1'" in script
    assert "Remove-Item -LiteralPath Env:WIZARD_PWSH_CONTROL_PIPE" in script
    assert "Set-Location -LiteralPath '" + str(Path.cwd()).replace("'", "''") + "'" in script
    assert "& 'codex' @('resume', 'loop', '--period', '20', '--prompt-idle-timeout', '5')" in script
    assert captured["env"]["WIZARD_LOOP_REHOSTED"] == "1"
    assert captured["env"]["WIZARD_LOOP_USE_CURRENT_WT"] == "1"
    assert "WIZARD_PWSH_CONTROL_PIPE" not in captured["env"]


def test_run_wrapper_loop_uses_current_wt_window_when_requested(monkeypatch):
    launched: dict = {}
    session_updates: list = []
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            launched["env"] = dict(env or {})
            launched["creationflags"] = creationflags
            self.pid = 7779

    def fake_update_session(session_id, **updates):
        session_updates.append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}

    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.setenv("WT_SESSION", "controller-tab")
    monkeypatch.setattr(iwl, "_console_window_class_name", lambda: "PseudoConsoleWindow")
    monkeypatch.delenv("WIZARD_LOOP_USE_CURRENT_WT", raising=False)
    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", "0")
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-current-wt", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    monkeypatch.setattr(iwl, "_foreground_windows_terminal_hwnd", lambda: 4266)
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: r"C:\tools\wt.exe")
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap", "--same-window"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "matches": []},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    cmd = launched["cmd"]
    assert cmd[0] == r"C:\tools\wt.exe"
    assert cmd[1:4] == ["-w", "0", "new-tab"]
    spawn_modes = [up for _sid, up in session_updates if up.get("spawn_mode")]
    assert spawn_modes
    assert spawn_modes[0]["spawn_mode"] == "wt_current_tab"
    assert spawn_modes[0]["wt_window_id"] == "0"
    assert spawn_modes[0]["same_window"] is True
    assert launched["env"]["WIZARD_PWSH_CONTROL_PIPE"] == "wizard-loop-sess-current-wt"


def test_run_wrapper_loop_same_window_outside_wt_uses_new_console_not_foreground(monkeypatch):
    launched: dict = {}
    session_updates: list = []
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            launched["env"] = dict(env or {})
            launched["creationflags"] = creationflags
            self.pid = 7781

    def fake_update_session(session_id, **updates):
        session_updates.append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}

    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WT_SESSION", raising=False)
    monkeypatch.delenv("WIZARD_LOOP_USE_CURRENT_WT", raising=False)
    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-safe-same", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    monkeypatch.setattr(iwl, "_foreground_windows_terminal_hwnd", lambda: (_ for _ in ()).throw(AssertionError("foreground WT must not be used")))
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: r"C:\tools\wt.exe")
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap", "--same-window"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 4258},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    cmd = launched["cmd"]
    assert cmd[0] != r"C:\tools\wt.exe"
    assert "new-tab" not in cmd
    spawn_modes = [up for _sid, up in session_updates if up.get("spawn_mode")]
    assert spawn_modes
    assert spawn_modes[0]["spawn_mode"] == "new_console"
    assert spawn_modes[0]["wt_window_id"] == ""
    assert spawn_modes[0]["same_window"] is False


def test_run_wrapper_loop_wt_window_opt_in_accepts_shared_wt_window_title(monkeypatch):
    """WT tabs remain opt-in for callers that explicitly request them."""
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            self.pid = 7777

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-wt-fallback", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: r"C:\tools\wt.exe")
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")

    seen_patterns: list[str] = []

    def fake_find_window(pattern: str) -> dict:
        seen_patterns.append(pattern)
        if pattern == "^wizard\\-loops$":
            return {"status": "ok", "hwnd": 4254}
        return {"status": "ok", "matches": []}

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap", "--wt-window", "wizard-loops"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=fake_find_window,
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0
    assert any(pattern == "^wizard\\-loops$" for pattern in seen_patterns)


def test_run_wrapper_loop_uses_cmdlet_hwnd_when_available(monkeypatch):
    import ai_wrappers.idle_watch_loop as iwl

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-hwnd", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(
        iwl,
        "_spawn_via_cmdlet",
        lambda **kw: {"Pid": 7777, "Channel": "wt_new_tab", "WtWindow": "wizard-loops", "Hwnd": 4260},
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))

    def fail_find_window(_pattern: str) -> dict:
        raise AssertionError("cmdlet-provided hwnd should bypass DAB title lookup")

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap", "--wt-window", "wizard-loops"],
        child_args=[],
        command_name="claude",
        find_window=fail_find_window,
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert rc == 0


def test_run_wrapper_loop_refuses_ambiguous_visible_wt_fallback(monkeypatch):
    import ai_wrappers.idle_watch_loop as iwl

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    # Bypass the controller-rehost guard so this test exercises the
    # spawn-and-attach codepath under verification regardless of whether the
    # test runner happens to be inside a WT pseudoconsole.
    monkeypatch.setattr(iwl, "_should_rehost_loop_controller", lambda _args: False)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-visible-wt", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(
        iwl,
        "_spawn_via_cmdlet",
        lambda **kw: {"Pid": 7777, "Channel": "wt_new_tab", "WtWindow": "wizard-loops"},
    )
    monkeypatch.setattr(iwl, "wait_for_window_hwnd", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("not found")))
    monkeypatch.setattr(iwl, "_visible_windows_terminal_windows", lambda: [{"hwnd": 4262, "title": "codex"}])
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)

    captured: dict = {}

    def fake_build_dab_triple(_window, hwnd=None, **_kwargs):
        captured["hwnd"] = hwnd
        return (lambda: "ready", lambda _t: None, lambda _k: None)

    monkeypatch.setattr(iwl, "_build_dab_triple", fake_build_dab_triple)

    with pytest.raises(RuntimeError):
        run_wrapper_loop(
            ["--provider", "claude", "--no-bootstrap", "--wt-window", "wizard-loops"],
            child_args=[],
            command_name="claude",
            sleep_fn=lambda _s: None,
            clock=lambda: 0.0,
        )

    assert "hwnd" not in captured


def test_run_wrapper_loop_new_window_flag_falls_back_to_console(monkeypatch):
    """`--new-window` opts back into the legacy CREATE_NEW_CONSOLE path even
    when wt.exe is available."""
    launched: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            launched["creationflags"] = creationflags
            self.pid = 7778

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-newwin", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: r"C:\tools\wt.exe")
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap", "--new-window"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 4251},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert rc == 0
    cmd = launched["cmd"]
    assert "wt.exe" not in cmd[0].lower(), "--new-window must skip the wt.exe tab path"
    assert "new-tab" not in cmd
    # Legacy path uses pwsh.exe -EncodedCommand directly
    assert any("EncodedCommand" in part for part in cmd)


def test_run_wrapper_loop_wt_window_arg_overrides_default(monkeypatch):
    launched: dict = {}
    import ai_wrappers.idle_watch_loop as iwl

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            launched["cmd"] = list(cmd)
            self.pid = 7779

    monkeypatch.setattr(iwl, "run_cli", lambda argv: 0)
    monkeypatch.setattr(iwl, "ensure_project_trust", lambda _p: True)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-wt-arg", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **updates: {"session_id": session_id, **updates},
    )
    monkeypatch.setattr(iwl, "bootstrap_loop_session", lambda *a, **k: True)
    monkeypatch.setattr(iwl, "_build_dab_triple", lambda *a, **k: (lambda: "ready", lambda _t: None, lambda _k: None))
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: r"C:\tools\wt.exe")
    monkeypatch.delenv("WIZARD_LOOP_WT_WINDOW", raising=False)

    rc = run_wrapper_loop(
        ["--provider", "claude", "--no-bootstrap", "--wt-window", "side-loops"],
        child_args=[],
        command_name="claude",
        popen_factory=FakePopen,
        find_window=lambda _r: {"status": "ok", "hwnd": 4252},
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert rc == 0
    cmd = launched["cmd"]
    assert cmd[1:3] == ["-w", "side-loops"]


def test_resolve_wt_exe_returns_none_off_windows(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "posix", raising=False)
    assert iwl.resolve_wt_exe() is None


def test_resolve_wt_exe_honors_explicit_env(tmp_path, monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    fake = tmp_path / "wt.exe"
    fake.write_text("stub")
    monkeypatch.setenv("WIZARD_WT_EXE", str(fake))
    assert iwl.resolve_wt_exe() == str(fake)


def test_resolve_wt_exe_returns_none_when_explicit_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.setenv("WIZARD_WT_EXE", str(tmp_path / "missing.exe"))
    assert iwl.resolve_wt_exe() is None


def test_build_wt_new_tab_command_contains_required_segments():
    cmd = iwl._build_wt_new_tab_command(
        pwsh_exe=r"C:\Tools\pwsh.exe",
        launch_script="$Host.UI.RawUI.WindowTitle = 'Codex Loop 42'; & codex",
        title="Codex Loop 42",
        cwd=r"C:\repo",
        wt_window="wizard-loops",
        wt_exe=r"C:\tools\wt.exe",
        tab_color="#123ABC",
    )
    assert cmd[0] == r"C:\tools\wt.exe"
    assert cmd[1:3] == ["-w", "wizard-loops"]
    assert cmd[3] == "new-tab"
    assert "-d" in cmd and cmd[cmd.index("-d") + 1] == r"C:\repo"
    assert "--title" in cmd and cmd[cmd.index("--title") + 1] == "Codex Loop 42"
    assert "--tabColor" in cmd and cmd[cmd.index("--tabColor") + 1] == "#123ABC"
    assert r"C:\Tools\pwsh.exe" in cmd
    assert "-EncodedCommand" in cmd


def test_wizard_tab_color_is_stable_and_varies_by_session():
    first = iwl._wizard_tab_color("codex", "session-1", "Codex Loop")
    second = iwl._wizard_tab_color("codex", "session-1", "Codex Loop")
    other = iwl._wizard_tab_color("codex", "session-2", "Codex Loop")
    nearby = {
        iwl._wizard_tab_color("codex", f"session-{index}", "Codex Loop")
        for index in range(1, 13)
    }

    assert first == second
    assert first.startswith("#") and len(first) == 7
    assert other.startswith("#") and len(other) == 7
    assert first != other
    assert len(nearby) == 12


def test_default_wizard_pwsh_skips_publish_without_managed_terminal_features(tmp_path, monkeypatch):
    stale = tmp_path / "Release" / "pwsh.exe"
    fresh = tmp_path / "Debug" / "pwsh.exe"
    stale.parent.mkdir(parents=True)
    fresh.parent.mkdir(parents=True)
    stale.write_text("stub", encoding="utf-8")
    fresh.write_text("stub", encoding="utf-8")
    stale_module = stale.parent / "Modules" / "Microsoft.PowerShell.Wizard" / "Start-WizardManagedTerminal.ps1"
    fresh_module = fresh.parent / "Modules" / "Microsoft.PowerShell.Wizard" / "Start-WizardManagedTerminal.ps1"
    stale_module.parent.mkdir(parents=True)
    fresh_module.parent.mkdir(parents=True)
    stale_module.write_text("function Start-WizardManagedTerminal {}", encoding="utf-8")
    fresh_module.write_text(
        "WtTabColor`nPSModuleAnalysisCachePath`n--tabColor`n",
        encoding="utf-8",
    )

    monkeypatch.delenv("WIZARD_PWSH_EXE", raising=False)
    monkeypatch.setattr(iwl, "_wizard_pwsh_candidate_paths", lambda: [stale, fresh])
    monkeypatch.setattr(iwl, "_is_wizard_pwsh_executable", lambda _path: True)

    assert iwl._default_wizard_pwsh_exe() == str(fresh)


def test_default_wizard_pwsh_keeps_explicit_override_even_if_publish_is_stale(tmp_path, monkeypatch):
    explicit = tmp_path / "Release" / "pwsh.exe"
    explicit.parent.mkdir(parents=True)
    explicit.write_text("stub", encoding="utf-8")
    module = explicit.parent / "Modules" / "Microsoft.PowerShell.Wizard" / "Start-WizardManagedTerminal.ps1"
    module.parent.mkdir(parents=True)
    module.write_text("function Start-WizardManagedTerminal {}", encoding="utf-8")

    monkeypatch.setenv("WIZARD_PWSH_EXE", str(explicit))
    monkeypatch.setattr(iwl, "_is_wizard_pwsh_executable", lambda _path: True)

    assert iwl._default_wizard_pwsh_exe() == str(explicit)


def test_loop_control_pipe_name_sanitizes_session_id():
    assert (
        iwl._loop_control_pipe_name("codex/loop 1:tab")
        == "wizard-loop-codex-loop-1-tab"
    )


def test_wait_for_wizard_pwsh_pipe_matches_exact_live_pipe(monkeypatch):
    updates: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        iwl,
        "_list_wizard_pwsh_sessions",
        lambda: [
            {"pid": 1111, "pipe_name": "wizard-loop-other", "is_alive": True},
            {"pid": 2222, "pipe_name": "wizard-loop-target", "is_alive": True},
        ],
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **payload: updates.append((session_id, dict(payload))) or payload,
    )

    pid = iwl._wait_for_wizard_pwsh_pipe(
        "wizard-loop-target",
        session_id="sess-pipe-target",
        timeout=1.0,
        poll_interval=0.5,
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert pid == 2222
    assert updates == [
        (
            "sess-pipe-target",
            {
                "process_pid": 2222,
                "loop_target_pwsh_pid": 2222,
                "loop_target_pwsh_pipe": "wizard-loop-target",
            },
        )
    ]


def test_wait_for_wizard_pwsh_pipe_is_attempt_bounded_with_static_clock(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(iwl, "_list_wizard_pwsh_sessions", lambda: [])

    pid = iwl._wait_for_wizard_pwsh_pipe(
        "wizard-loop-missing",
        timeout=1.0,
        poll_interval=0.5,
        sleep_fn=sleeps.append,
        clock=lambda: 0.0,
    )

    assert pid is None
    assert sleeps == [0.5, 0.5]


def test_wait_for_wizard_pwsh_pipe_rejects_non_wizard_shell(monkeypatch):
    updates: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        iwl,
        "_list_wizard_pwsh_sessions",
        lambda: [
            {
                "pid": 3333,
                "pipe_name": "wizard-loop-target",
                "is_alive": True,
                "executable": r"C:\Program Files\PowerShell\7\pwsh.exe",
            }
        ],
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **payload: updates.append((session_id, dict(payload))) or payload,
    )

    pid = iwl._wait_for_wizard_pwsh_pipe(
        "wizard-loop-target",
        session_id="sess-non-wizard",
        timeout=1.0,
        poll_interval=0.5,
        sleep_fn=lambda _s: None,
        clock=lambda: 0.0,
    )

    assert pid is None
    assert updates[-1][1]["state"] == "launch_failed"
    assert updates[-1][1]["shell_is_wizard_pwsh"] is False


# ── 2026-04-28 fixes: parser, wake channel, probe, retry, no-resume ────


def test_parse_rate_limit_strips_urls_before_date_match():
    """Codex's `try again at 10:02 PM` after a URL like `gpt-5-5/` must NOT
    pull `5-5` from the URL as a numeric date. Pre-fix: 7.4-day sleep."""
    snapshot = (
        "Learn more: https://chatgpt.com/codex/introducing-gpt-5-5/\n\n"
        "■ You've hit your usage limit. Visit https://chatgpt.com/codex/settings/usage "
        "to purchase more credits or try again at\n10:02 PM.\n"
    )
    now = datetime(2026, 4, 28, 12, 0, tzinfo=ZoneInfo("Europe/Kiev"))
    delay = iwl.parse_rate_limit_retry_delay(snapshot, now=now, margin=0.0)
    # Should target ~10:02 PM today (10h02m from 12:00), not next May 5.
    # Pre-fix value was 642 376 s (7.4 days); the URL-strip + retry-at
    # marker bring it down to ~36 120 s.
    assert 0.0 <= delay < 11 * 3600.0, f"got {delay}s ({delay/3600:.2f}h)"


def test_parse_rate_limit_codex_try_again_at_marker():
    """`try again at HH:MM` clause-marker must capture the time even when
    the snapshot lacks the word `reset`."""
    now = datetime(2026, 4, 28, 12, 0, tzinfo=ZoneInfo("Europe/Kiev"))
    delay = iwl.parse_rate_limit_retry_delay(
        "Visit https://example.com/foo for help — try again at 18:45.",
        now=now,
        margin=0.0,
    )
    # Target 18:45 today = ~6h45m from 12:00.
    assert 24000.0 <= delay <= 25000.0, f"got {delay}s"


def test_parse_rate_limit_past_today_returns_zero():
    """When the parsed reset time is already past *today* and there is no
    explicit date or weekday, the parser should return 0 so the loop can
    wake immediately and probe whether the rolling-window limit cleared."""
    now = datetime(2026, 4, 28, 12, 0, tzinfo=ZoneInfo("Europe/Kiev"))
    delay = iwl.parse_rate_limit_retry_delay(
        "ets 9:10am (Europe/Kiev)\n     /upgrade to increase your usage limit.",
        now=now,
        margin=30.0,
    )
    assert delay == 0.0, f"expected 0 (past-today wake-immediately), got {delay}"


def test_parse_rate_limit_past_weekday_still_adds_seven_days():
    """Weekly windows with past weekday must still bump +7 days — explicit
    weekly resets are unambiguous and *must* wait for the next occurrence."""
    # Weekday Monday, current is also Monday at 12:00 Kyiv → reset Mon 09:10
    # is past today; loop must sleep ~7 days.
    now = datetime(2026, 4, 27, 12, 0, tzinfo=ZoneInfo("Europe/Kiev"))  # Monday
    delay = iwl.parse_rate_limit_retry_delay(
        "Weekly limit reached · resets Mon 9:10am (Europe/Kiev)",
        now=now,
        margin=0.0,
    )
    # Reset of "next Mon 9:10" — 6 days 21h10m, plus the same-day Mon already past.
    assert 6 * 86400 < delay < 8 * 86400, f"got {delay}s ({delay/3600:.1f}h)"


def test_interruptible_sleep_returns_when_sentinel_appears(tmp_path, monkeypatch):
    """Touching the wake sentinel mid-sleep returns True and unlinks it."""
    monkeypatch.setattr(iwl, "_wake_sentinel_root", lambda: tmp_path)
    sentinel = iwl.wake_sentinel_path("sess-wake-1")
    fc = FakeClock()

    loop = iwl.IdleWatchLoop(
        observer=lambda: "x",
        injector=lambda _t: None,
        nudge="go on",
        period=300.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        session_id="sess-wake-1",
    )
    # Pre-create the sentinel so the very first poll sees it.
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_text("touched", encoding="utf-8")

    woken = loop._interruptible_sleep(600.0)
    assert woken is True
    assert not sentinel.exists(), "sentinel must be unlinked after wake"
    assert fc.sleep_calls and fc.sleep_calls[0] <= 60.0, "first chunk must be <= file-poll period"


def test_interruptible_sleep_runs_full_delay_without_wake(tmp_path, monkeypatch):
    monkeypatch.setattr(iwl, "_wake_sentinel_root", lambda: tmp_path)
    fc = FakeClock()
    loop = iwl.IdleWatchLoop(
        observer=lambda: "x",
        injector=lambda _t: None,
        nudge="go on",
        period=300.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        session_id="sess-wake-2",
    )
    woken = loop._interruptible_sleep(180.0)
    assert woken is False
    assert sum(fc.sleep_calls) == pytest.approx(180.0)
    assert all(s <= 60.0 for s in fc.sleep_calls)


def test_publish_wake_signal_falls_back_to_sentinel(tmp_path, monkeypatch):
    """Without a known pipe, publish_wake_signal must touch the sentinel."""
    monkeypatch.setattr(iwl, "_wake_sentinel_root", lambda: tmp_path)
    monkeypatch.delenv("WIZARD_LOOP_WAKE_PIPE", raising=False)
    monkeypatch.delenv("WIZARD_PWSH_CONTROL_PIPE", raising=False)
    monkeypatch.setattr(iwl, "_resolve_wake_pipe_name", lambda sid="": "")

    result = iwl.publish_wake_signal("sess-pub-1")
    assert result["ok"] is True
    assert result["channel"] == "sentinel"
    assert iwl.wake_sentinel_path("sess-pub-1").is_file()


def test_run_cli_wake_subcommand_returns_zero(monkeypatch, capsys):
    """`run_cli(['--wake', sid])` short-circuits and never builds a loop."""
    captured = {}
    monkeypatch.setattr(iwl, "publish_wake_signal", lambda sid: captured.setdefault("sid", sid) or {"ok": True, "channel": "sentinel"})
    rc = iwl.run_cli(["--wake", "sess-cli-wake"])
    assert rc == 0
    assert captured["sid"] == "sess-cli-wake"


def test_tick_first_rate_limit_probes_with_nudge_before_sleep():
    """First time the loop sees rate_limited, it must inject nudge + watch
    for snapshot change before committing to the long sleep (Fix 3)."""
    snapshots = ["You've hit your limit · resets 9:10am (Europe/Kiev)",
                 "You've hit your limit · resets 9:10am (Europe/Kiev)",
                 "AGENT WORKING NOW"]  # snapshot changes after probe nudge
    state = {"i": 0}

    def observer():
        i = state["i"]
        state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    injections: list[str] = []
    fc = FakeClock()
    emits: list[tuple[str, dict]] = []
    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=injections.append,
        nudge="go on",
        period=300.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        menu_detector=iwl.default_menu_detector,
        provider="claude",
        rate_limit_retry_margin=0.0,
        # initial_silence_age >= effective_poll_period skips the first
        # tick's sleep+observe and uses the baseline as `current` so the
        # probe gate sees the rate-limit state on the very first tick.
        initial_silence_age=60.0,
    )
    loop.run(max_ticks=1)
    assert "go on" in injections, "probe nudge must fire on first rate_limit"
    assert loop.last_event in {"rate_limit_probe_cleared", "changed"}, loop.last_event
    # Critically: the long _recover_rate_limit sleep must NOT have happened.
    assert sum(fc.sleep_calls) < 600.0


def test_tick_post_wake_retry_fires_when_no_progress():
    """If the post-wake nudge produced no snapshot change within
    post_wake_retry_delay seconds, the loop sends nudge again (Fix 4)."""
    snapshots = ["IDLE-PROMPT"] * 50  # never changes
    fc = FakeClock()
    state = {"i": 0}

    def observer():
        state["i"] += 1
        return snapshots[min(state["i"], len(snapshots) - 1)]

    injections: list[str] = []
    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=injections.append,
        nudge="go on",
        period=300.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="codex",
        post_wake_retry_delay=300.0,
    )
    # Manually arm the post-wake retry deadline.
    loop.post_wake_retry_at = 0.0
    loop.post_wake_baseline = "IDLE-PROMPT"
    loop.baseline = "IDLE-PROMPT"
    fc.now = 100.0  # past the deadline (0.0)
    event = loop.tick()
    assert event == "post_wake_retry"
    assert "go on" in injections


def test_tick_no_resume_targets_sends_ctrl_c():
    """When the loop sees `No conversations found to resume`, send Ctrl+C
    to escape the picker (Fix 6)."""
    snapshot = (
        "No conversations found to resume.\n"
        "Press Ctrl+C to exit and start a new conversation.\n"
    )
    keys: list[str] = []
    injections: list[str] = []
    fc = FakeClock()
    loop = iwl.IdleWatchLoop(
        observer=lambda: snapshot,
        injector=injections.append,
        press_keys=keys.append,
        nudge="go on",
        period=300.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="claude",
    )
    event = loop.tick()
    assert event == "no_resume_targets_exit"
    assert "^c" in keys, f"expected Ctrl+C in keys, got {keys}"
    assert "go on" not in injections, "must not nudge while in picker"


def test_claude_resume_picker_classifies_as_resume_picker():
    """Claude's `Resume Previous Conversation` picker must classify as
    resume_picker so the loop's initial-nudge skips it (Fix 17)."""
    from ai_wrappers.terminal_semantics import classify_claude_terminal_state
    snapshot = (
        "  Resume Previous Conversation\n"
        "  ────────────────────────\n"
        "❯ 1. Session about loops (5h ago)\n"
        "  2. Older session (1d ago)\n"
    )
    assert classify_claude_terminal_state(snapshot) == "resume_picker"
    # Loop's unified state machine must surface it as resume_picker too.
    state = iwl.classify_terminal_state(snapshot, iwl.default_menu_detector, "claude")
    assert state == "resume_picker"


def test_default_menu_detector_skips_claude_resume_picker():
    """The numbered-options auto-answerer must NOT fire on Claude's
    resume picker — picking the highest-numbered session would auto-
    select the wrong conversation (Fix 17)."""
    snapshot = (
        "  Resume Previous Conversation\n"
        "❯ 1. Session A\n"
        "  2. Session B\n"
        "  3. Session C\n"
    )
    assert iwl.default_menu_detector(snapshot) is None


def test_maybe_send_initial_nudge_skips_resume_picker():
    """Initial nudge must not fire when the agent is showing a resume
    picker — the user needs time to pick (Fix 17)."""
    snapshot = (
        "  Resume Previous Conversation\n"
        "❯ 1. Session A\n"
        "  2. Session B\n"
    )
    typed: list[str] = []
    sent = iwl.maybe_send_initial_nudge(
        observer=lambda: snapshot,
        injector=typed.append,
        nudge="go on",
        provider="claude",
        menu_detector=iwl.default_menu_detector,
        sleep_fn=lambda _s: None,
    )
    assert sent is False
    assert typed == [], "no input must reach the agent during resume-pick"


def test_resolve_wt_exe_falls_back_to_localappdata(tmp_path, monkeypatch):
    """When PATH lookup fails, resolve_wt_exe must check the WindowsApps
    fallback path under %LOCALAPPDATA%."""
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_WT_EXE", raising=False)

    import shutil as _shutil
    monkeypatch.setattr(_shutil, "which", lambda _name: None)

    fake = tmp_path / "Microsoft" / "WindowsApps" / "wt.exe"
    fake.parent.mkdir(parents=True)
    fake.write_text("stub")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert iwl.resolve_wt_exe() == str(fake)


def test_discover_target_pwsh_pid_uses_sidecar_record(tmp_path, monkeypatch):
    """`discover_target_pwsh_pid` should prefer a sidecar-recorded
    live `loop_target_pwsh_pid` over cwd enumeration."""
    sid = "sess-disc-1"
    monkeypatch.setattr(iwl.managed_terminal, "load_session", lambda _s: {
        "session_id": sid, "loop_target_pwsh_pid": 12345, "cwd": str(tmp_path),
    })
    pid = iwl.discover_target_pwsh_pid(
        session_id=sid,
        sessions_provider=lambda: [
            {"pid": 12345, "pipe_name": "wizard-loop-recorded", "cwd": str(tmp_path),
             "executable": "pwsh.exe", "started_at": "2026-04-28T02:00:00", "is_alive": True},
            {"pid": 67890, "pipe_name": "wizard-loop-newer-cwd", "cwd": str(tmp_path),
             "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00", "is_alive": True},
        ],
    )
    assert pid == 12345


def test_discover_target_pwsh_pid_matches_by_cwd(monkeypatch):
    """When no sidecar pid is recorded, discover_target_pwsh_pid should
    pick the newest live wizard pwsh whose cwd matches."""
    monkeypatch.setattr(iwl.managed_terminal, "load_session", lambda _s: None)
    sessions = [
        {"pid": 1001, "pipe_name": "wizard-pwsh-1001", "cwd": r"C:\other",
         "executable": "pwsh.exe", "started_at": "2026-04-28T01:00:00", "is_alive": True},
        {"pid": 2002, "pipe_name": "wizard-pwsh-2002", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T02:00:00", "is_alive": True},
        {"pid": 3003, "pipe_name": "wizard-pwsh-3003", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00", "is_alive": True},
    ]
    pid = iwl.discover_target_pwsh_pid(
        session_id="", cwd=r"C:\Repo",
        sessions_provider=lambda: sessions,
    )
    assert pid == 3003  # newest matching


def test_discover_target_pwsh_pid_prefers_sidecar_pipe_over_cwd(monkeypatch):
    """Shared wt-tab windows can host several loops in the same cwd; the
    managed-session pipe is the exact target identity."""
    monkeypatch.setattr(iwl.managed_terminal, "load_session", lambda _s: {
        "session_id": "sess-disc-pipe",
        "loop_target_pwsh_pipe": "wizard-loop-sess-disc-pipe",
        "cwd": r"C:\Repo",
    })
    sessions = [
        {"pid": 1001, "pipe_name": "wizard-loop-other", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00", "is_alive": True},
        {"pid": 2002, "pipe_name": "wizard-loop-sess-disc-pipe", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T02:00:00", "is_alive": True},
    ]
    pid = iwl.discover_target_pwsh_pid(
        session_id="sess-disc-pipe",
        sessions_provider=lambda: sessions,
    )
    assert pid == 2002


def test_discover_target_pwsh_pid_refuses_cwd_fallback_when_sidecar_pipe_missing(monkeypatch):
    """Exact loop pipe identity prevents typing into older same-cwd Codex tabs."""
    monkeypatch.setattr(iwl.managed_terminal, "load_session", lambda _s: {
        "session_id": "sess-disc-missing-pipe",
        "loop_target_pwsh_pid": 1111,
        "loop_target_pwsh_pipe": "wizard-loop-exact-missing",
        "cwd": r"C:\Repo",
        "created_at": 1777489000.0,
    })
    sessions = [
        {"pid": 1111, "pipe_name": "wizard-loop-old-pipe", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00Z", "is_alive": True},
        {"pid": 2222, "pipe_name": "wizard-loop-newest-cwd", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-29T20:00:00Z", "is_alive": True},
    ]
    pid = iwl.discover_target_pwsh_pid(
        session_id="sess-disc-missing-pipe",
        sessions_provider=lambda: sessions,
    )
    assert pid == 0


def test_discover_target_pwsh_pid_filters_cwd_candidates_by_start_time(monkeypatch):
    monkeypatch.setattr(iwl.managed_terminal, "load_session", lambda _s: None)
    sessions = [
        {"pid": 1001, "pipe_name": "wizard-loop-old-cwd", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00Z", "is_alive": True},
        {"pid": 2002, "pipe_name": "wizard-loop-new-cwd", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-29T20:00:00Z", "is_alive": True},
    ]
    pid = iwl.discover_target_pwsh_pid(
        cwd=r"C:\Repo",
        started_after=1777480000.0,
        sessions_provider=lambda: sessions,
    )
    assert pid == 2002


def test_discover_target_pwsh_pid_ignores_dead_recorded_pid(monkeypatch):
    """A stale sidecar PID must not force delivery onto a dead wizard-pwsh.

    This is the observed failure mode for long-lived loop tabs: the loop
    recorded background DAB failures after a dead `loop_target_pwsh_pid`
    prevented the live cwd-matched wizard-pwsh from being selected.
    """
    monkeypatch.setattr(iwl.managed_terminal, "load_session", lambda _s: {
        "session_id": "sess-stale-pid",
        "loop_target_pwsh_pid": 1111,
        "cwd": r"C:\Repo",
    })
    sessions = [
        {"pid": 1111, "pipe_name": "wizard-loop-dead", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00", "is_alive": False},
        {"pid": 2222, "pipe_name": "wizard-loop-live", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T06:00:00", "is_alive": True},
    ]
    pid = iwl.discover_target_pwsh_pid(
        session_id="sess-stale-pid",
        sessions_provider=lambda: sessions,
    )
    assert pid == 2222


def test_discover_target_pwsh_pid_prefers_live_pipe_over_stale_pid(monkeypatch):
    monkeypatch.setattr(iwl.managed_terminal, "load_session", lambda _s: {
        "session_id": "sess-stale-pid-with-pipe",
        "loop_target_pwsh_pid": 1111,
        "loop_target_pwsh_pipe": "wizard-loop-exact",
        "cwd": r"C:\Repo",
    })
    sessions = [
        {"pid": 1111, "pipe_name": "wizard-loop-old", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00", "is_alive": False},
        {"pid": 3333, "pipe_name": "wizard-loop-exact", "cwd": r"C:\Other",
         "executable": "pwsh.exe", "started_at": "2026-04-28T04:00:00", "is_alive": True},
        {"pid": 2222, "pipe_name": "wizard-loop-newest-cwd", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T06:00:00", "is_alive": True},
    ]
    pid = iwl.discover_target_pwsh_pid(
        session_id="sess-stale-pid-with-pipe",
        sessions_provider=lambda: sessions,
    )
    assert pid == 3333


def test_layered_discover_target_pwsh_pid_ignores_dead_recorded_pid():
    sessions = [
        {"pid": 1111, "pipe_name": "wizard-loop-dead", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00", "is_alive": False},
        {"pid": 2222, "pipe_name": "wizard-loop-live", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T06:00:00", "is_alive": True},
    ]
    pid = layered.discover_target_pwsh_pid(
        session_id="sess-stale-pid",
        sessions_provider=lambda: sessions,
        sidecar_loader=lambda _s: {
            "session_id": "sess-stale-pid",
            "loop_target_pwsh_pid": 1111,
            "cwd": r"C:\Repo",
        },
    )
    assert pid == 2222


def test_layered_discover_target_pwsh_pid_refuses_cwd_fallback_when_pipe_missing():
    sessions = [
        {"pid": 1111, "pipe_name": "wizard-loop-old-pipe", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-28T05:00:00Z", "is_alive": True},
        {"pid": 2222, "pipe_name": "wizard-loop-newest-cwd", "cwd": r"C:\Repo",
         "executable": "pwsh.exe", "started_at": "2026-04-29T20:00:00Z", "is_alive": True},
    ]
    pid = layered.discover_target_pwsh_pid(
        session_id="sess-stale-pid-with-missing-pipe",
        sessions_provider=lambda: sessions,
        sidecar_loader=lambda _s: {
            "session_id": "sess-stale-pid-with-missing-pipe",
            "loop_target_pwsh_pid": 1111,
            "loop_target_pwsh_pipe": "wizard-loop-exact-missing",
            "cwd": r"C:\Repo",
            "created_at": 1777489000.0,
        },
    )
    assert pid == 0


def test_terminal_read_text_prefers_exact_wizard_pwsh_pipe(monkeypatch):
    import ai_wrappers._dab_bridge as dab

    base_session = {
        "session_id": "sess-read-pipe",
        "provider": "codex",
        "hwnd": 1234,
        "process_pid": 9999,
        "loop_target_pwsh_pipe": "wizard-loop-exact",
    }
    updated: dict = {}

    monkeypatch.setattr(dab.managed_terminal, "resolve_session", lambda **_kw: dict(base_session, **updated))
    monkeypatch.setattr(dab.managed_terminal, "load_session", lambda _sid: dict(base_session, **updated))

    def fake_update(_sid, **updates):
        updated.update(updates)
        return dict(base_session, **updated)

    monkeypatch.setattr(dab.managed_terminal, "update_session", fake_update)
    monkeypatch.setattr(
        dab,
        "_native_pwsh_read",
        lambda pipe: {"status": "ok", "lines": [{"text": "Codex"}, {"text": "› go on"}]} if pipe == "wizard-loop-exact" else {"status": "error"},
    )
    monkeypatch.setattr(dab, "_console_read_text", lambda _pid: (_ for _ in ()).throw(AssertionError("console fallback should not run")))
    monkeypatch.setattr(dab, "dab_read_window_text", lambda _hwnd: (_ for _ in ()).throw(AssertionError("DAB fallback should not run")))

    result = dab.terminal_read_text(session_id="sess-read-pipe")

    assert result["status"] == "ok"
    assert result["source"] == "wizard_pwsh"
    assert result["text"] == "Codex\n› go on"
    assert updated["last_text_source"] == "wizard_pwsh"


def test_build_wizard_pwsh_injector_returns_none_for_zero_pid():
    inject = iwl._build_wizard_pwsh_injector(0)
    assert inject is None


def test_build_wizard_pwsh_injector_writes_via_client_factory():
    calls: list[tuple[str, bool]] = []

    class FakeClient:
        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return {"text": "Codex\nWorking..."}

    inject = iwl._build_wizard_pwsh_injector(
        12345, client_factory=lambda _pid: FakeClient(), post_submit_sleep=lambda _s: None,
    )
    assert inject is not None
    assert inject("go on") is True
    assert calls == [("go on", True)]


def test_build_wizard_pwsh_injector_keeps_queued_nudge_during_active_work():
    calls: list[tuple[str, bool]] = []

    class FakeClient:
        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return {
                "text": "◦ Working (47s • esc to interrupt)\n\n› go on\n\n  tab to queue message"
            }

    inject = iwl._build_wizard_pwsh_injector(
        12345,
        client_factory=lambda _pid: FakeClient(),
        post_submit_sleep=lambda _s: None,
    )

    assert inject is not None
    assert inject("go on") is True
    assert calls == [("go on", True)]


def test_build_wizard_pwsh_injector_clears_repeated_queued_nudge():
    calls: list[tuple[str, bool]] = []

    class FakeClient:
        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return {"text": "› go on\n  go on\n  go on"}

    inject = iwl._build_wizard_pwsh_injector(
        12345,
        client_factory=lambda _pid: FakeClient(),
        post_submit_sleep=lambda _s: None,
    )

    assert inject is not None
    assert inject("go on") is False
    assert calls == [("go on", True), ("\x15", False)]


def test_run_cli_uses_recorded_pwsh_pipe_without_discovered_pid(monkeypatch):
    calls: list[tuple[str, bool]] = []
    dab_calls: list[str] = []
    updates: list[dict] = []
    built: dict[str, object] = {}

    class FakeClient:
        def __init__(self, *, pipe_name=None, pid=None):
            built["pipe_name"] = pipe_name
            built["pid"] = pid

        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return {"text": "Codex\nWorking..."}

    class OneShotLoop:
        def __init__(self, **kwargs):
            self.injector = kwargs["injector"]

        def run(self, *args, **kwargs):
            self.injector("go on")
            return 0

    monkeypatch.setattr(
        iwl,
        "_build_dab_triple",
        lambda *a, **k: (
            lambda: "Codex ready",
            lambda text: dab_calls.append(text),
            lambda _keys: None,
        ),
    )
    monkeypatch.setattr(
        iwl,
        "discover_target_pwsh_pid",
        lambda **_kw: (_ for _ in ()).throw(AssertionError("exact pipe should skip PID discovery")),
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "load_session",
        lambda _sid: {
            "session_id": "sess-pipe-only",
            "loop_target_pwsh_pipe": "wizard-loop-exact",
        },
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda _sid, **kw: updates.append(dict(kw)) or {"session_id": _sid, **kw},
    )
    monkeypatch.setattr(iwl, "_import_wizard_pwsh_client", lambda: (FakeClient, None))
    monkeypatch.setattr(iwl, "_build_pwsh_freshness_probe", lambda *a, **k: None)
    monkeypatch.setattr(iwl, "_build_wizard_pwsh_observer", lambda *a, **k: None)
    monkeypatch.setattr(iwl, "IdleWatchLoop", OneShotLoop)

    rc = iwl.run_cli([
        "--mode",
        "dab",
        "--hwnd",
        "123",
        "--session-id",
        "sess-pipe-only",
        "--max-ticks",
        "1",
    ])

    assert rc == 0
    assert built == {"pipe_name": "wizard-loop-exact", "pid": None}
    assert calls == [("go on", True)]
    assert dab_calls == []
    assert {"loop_target_pwsh_pipe": "wizard-loop-exact"} in updates
    assert {"last_delivery_mode": "pwsh_console_write", "last_no_focus_failure": ""} in updates


def test_run_cli_without_recorded_pwsh_handle_does_not_scan_for_pid(monkeypatch):
    dab_calls: list[str] = []

    class OneShotLoop:
        def __init__(self, **kwargs):
            self.injector = kwargs["injector"]

        def run(self, *args, **kwargs):
            self.injector("go on")
            return 0

    monkeypatch.setattr(
        iwl,
        "_build_dab_triple",
        lambda *a, **k: (
            lambda: "Codex ready",
            lambda text: dab_calls.append(text),
            lambda _keys: None,
        ),
    )
    monkeypatch.setattr(
        iwl,
        "discover_target_pwsh_pid",
        lambda **_kw: (_ for _ in ()).throw(AssertionError("loop attach must not scan for a target pid")),
    )
    monkeypatch.setattr(
        iwl.managed_terminal,
        "load_session",
        lambda _sid: {"session_id": "sess-no-handle"},
    )
    monkeypatch.setattr(iwl, "IdleWatchLoop", OneShotLoop)

    rc = iwl.run_cli([
        "--mode",
        "dab",
        "--hwnd",
        "123",
        "--session-id",
        "sess-no-handle",
        "--max-ticks",
        "1",
    ])

    assert rc == 0
    assert dab_calls == ["go on"]


def test_build_wizard_pwsh_injector_sends_enter_when_prompt_still_has_text():
    calls: list[tuple[str, bool]] = []
    reads = iter([
        {"text": "Codex\n› go on"},
        {"text": "Codex\nWorking..."},
    ])

    class FakeClient:
        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return next(reads)

    inject = iwl._build_wizard_pwsh_injector(
        12345, client_factory=lambda _pid: FakeClient(), post_submit_sleep=lambda _s: None,
    )
    assert inject is not None
    assert inject("go on") is True
    assert calls == [("go on", True), ("", True)]


def test_build_wizard_pwsh_injector_keeps_polling_mixed_working_prompt():
    calls: list[tuple[str, bool]] = []
    reads = iter([
        {"text": "Codex\n• Working (34s • esc to interrupt)\n› Summarize recent commits"},
        {"text": "Codex\n• Working (34s • esc to interrupt)\n› go on"},
        {"text": "Codex\n• Working (35s • esc to interrupt)"},
    ])

    class FakeClient:
        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return next(reads)

    inject = iwl._build_wizard_pwsh_injector(
        12345, client_factory=lambda _pid: FakeClient(), post_submit_sleep=lambda _s: None,
    )
    assert inject is not None
    assert inject("go on") is True
    assert calls == [("go on", True)]


def test_build_wizard_pwsh_injector_returns_false_when_submit_leaves_prompt_queued():
    calls: list[tuple[str, bool]] = []

    class FakeClient:
        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return {"text": "Codex\n› go on"}

    inject = iwl._build_wizard_pwsh_injector(
        12345, client_factory=lambda _pid: FakeClient(), post_submit_sleep=lambda _s: None,
    )
    assert inject is not None
    assert inject("go on") is False
    assert calls == [("go on", True), ("", True)]


def test_build_wizard_pwsh_injector_returns_false_on_write_failure():
    class FakeClient:
        def write(self, text, submit=False):
            raise RuntimeError("pipe gone")

    inject = iwl._build_wizard_pwsh_injector(12345, client_factory=lambda _: FakeClient())
    assert inject is not None
    assert inject("go on") is False


def test_build_wizard_pwsh_key_sender_maps_prompt_clear_and_enter():
    calls: list[tuple[str, bool]] = []
    reads = iter([
        {"text": "Codex\n› stale"},
        {"text": "Codex\n› "},
        {"text": "Codex\n› go on"},
        {"text": "Codex\nWorking..."},
    ])

    class FakeClient:
        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return next(reads)

    send_keys = iwl._build_wizard_pwsh_key_sender(12345, client_factory=lambda _pid: FakeClient())
    assert send_keys is not None
    assert send_keys("ctrl+u") is True
    assert send_keys("{ENTER}") is True
    assert send_keys("{DOWN}") is True
    assert send_keys("{UP}") is True
    assert calls == [("\x15", False), ("", True), ("\x1b[B", False), ("\x1b[A", False)]


def test_layered_wizard_pwsh_injector_sends_enter_when_prompt_still_has_text():
    calls: list[tuple[str, bool]] = []
    reads = iter([
        {"text": "Codex\n› go on"},
        {"text": "Codex\nWorking..."},
    ])

    class FakeClient:
        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok"}

        def read(self, max_lines=20):
            return next(reads)

    inject = layered.build_wizard_pwsh_injector(
        12345, client_factory=lambda _pid: FakeClient(), post_submit_sleep=lambda _s: None,
    )
    assert inject is not None
    assert inject("go on") is True
    assert calls == [("go on", True), ("", True)]


def test_loop_emits_tick_complete_when_signal_sink_set():
    """Every tick must publish wizard.loop.tick.complete with event_kind
    + duration_ms + session_id when signal_emit is wired."""
    fc = FakeClock()
    snapshots = ["IDLE-PROMPT"] * 10
    state = {"i": 0}
    def observer():
        i = state["i"]; state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    emits: list[tuple[str, dict]] = []
    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=lambda _t: None,
        nudge="go on",
        period=10.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="codex",
        session_id="sess-tel-1",
        signal_emit=lambda t, d: emits.append((t, dict(d))),
    )
    loop.silence_start = -100.0
    loop.baseline = "IDLE-PROMPT"
    loop.tick()
    tick_topics = [t for t, _ in emits]
    assert "wizard.loop.tick.complete" in tick_topics
    payload = next(d for t, d in emits if t == "wizard.loop.tick.complete")
    assert payload.get("session_id") == "sess-tel-1"
    assert "event_kind" in payload
    assert "duration_ms" in payload


def test_loop_emits_rate_limited_then_cleared_pair():
    """_recover_rate_limit must emit rate_limited before the sleep and
    rate_limit.cleared after the post-sleep nudge fires."""
    fc = FakeClock()
    snapshots = ["You've hit your limit · resets 9:10am (Europe/Kiev)"] * 30
    state = {"i": 0}
    def observer():
        i = state["i"]; state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    emits: list[tuple[str, dict]] = []
    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=lambda _t: None,
        nudge="go on",
        period=300.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        menu_detector=iwl.default_menu_detector,
        provider="claude",
        rate_limit_retry_margin=0.0,
        session_id="sess-tel-2",
        signal_emit=lambda t, d: emits.append((t, dict(d))),
    )
    loop.rate_limit_probed = True  # skip Fix 3 probe; go straight to recovery
    loop.run(max_ticks=1)
    topics = [t for t, _ in emits]
    assert "wizard.loop.rate_limited" in topics
    assert "wizard.loop.rate_limit.cleared" in topics
    # Order: rate_limited fires before cleared.
    assert topics.index("wizard.loop.rate_limited") < topics.index("wizard.loop.rate_limit.cleared")


def test_loop_no_signal_emit_silently_skips_telemetry():
    """When signal_emit is None, no exceptions and no telemetry overhead."""
    fc = FakeClock()
    snapshots = ["IDLE-PROMPT"] * 5
    state = {"i": 0}
    def observer():
        i = state["i"]; state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]
    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=lambda _t: None,
        nudge="go on",
        period=10.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="codex",
        # signal_emit defaults to None
    )
    loop.silence_start = -100.0
    loop.baseline = "IDLE-PROMPT"
    event = loop.tick()
    assert event == "injected"
    # No assertion failure → no telemetry attempted, no crash.


def test_parse_iso_timestamp_handles_dotnet_o_format():
    """`status.extended.lastRequestAt` uses .NET's `o` format with 7-digit
    fractional seconds and offset; Python fromisoformat needs ≤6 digits."""
    fixed_now = datetime(2026, 4, 28, 12, 0, 30, tzinfo=ZoneInfo("UTC")).timestamp()
    age = iwl._parse_iso_timestamp_to_age_seconds(
        "2026-04-28T12:00:00.1234567+00:00",
        now_fn=lambda: fixed_now,
    )
    assert age is not None
    assert 29.5 < age < 30.5  # ~30s after the recorded time


def test_parse_iso_timestamp_handles_z_suffix():
    fixed_now = datetime(2026, 4, 28, 12, 1, 0, tzinfo=ZoneInfo("UTC")).timestamp()
    age = iwl._parse_iso_timestamp_to_age_seconds(
        "2026-04-28T12:00:00Z",
        now_fn=lambda: fixed_now,
    )
    assert age == pytest.approx(60.0, abs=0.5)


def test_parse_iso_timestamp_returns_none_on_garbage():
    assert iwl._parse_iso_timestamp_to_age_seconds("not a timestamp") is None
    assert iwl._parse_iso_timestamp_to_age_seconds("") is None


def test_freshness_probe_zero_when_history_count_changes():
    """Probe reports 0.0 (recent activity) when historyCount advanced
    between calls, regardless of lastRequestAt."""
    state = {"history": 5}

    class FakeClient:
        def status_extended(self):
            return {"historyCount": state["history"], "lastRequestAt": "2020-01-01T00:00:00Z"}

    probe = iwl._build_pwsh_freshness_probe(123, client_factory=lambda _: FakeClient())
    assert probe is not None
    # First call seeds the baseline. Controller-side lastRequestAt is ignored.
    age1 = probe(None)
    assert age1 is None
    # Now advance the history; second call must report 0.0.
    state["history"] = 7
    age2 = probe(None)
    assert age2 == 0.0


def test_freshness_probe_zero_when_buffer_hash_changes():
    """Probe reports 0.0 when the caller-supplied buffer hash differs
    from the previous probe — covers agent-output changes that don't
    touch pwsh's runspace history."""
    class FakeClient:
        def status_extended(self):
            return {"historyCount": 1, "lastRequestAt": "2020-01-01T00:00:00Z"}

    probe = iwl._build_pwsh_freshness_probe(123, client_factory=lambda _: FakeClient())
    assert probe is not None
    probe("hash-A")  # seed
    age = probe("hash-B")
    assert age == 0.0


def test_freshness_probe_returns_none_on_pipe_error():
    """Probe gracefully degrades to None when status.extended raises;
    caller falls back to OCR-only logic (no over-suppression risk)."""
    class FakeClient:
        def status_extended(self):
            raise RuntimeError("pipe gone")

    probe = iwl._build_pwsh_freshness_probe(123, client_factory=lambda _: FakeClient())
    assert probe is not None
    assert probe(None) is None


def test_freshness_probe_ignores_controller_last_request_at():
    """Controller reads/status calls update lastRequestAt, so it must not
    suppress a real idle nudge when history and buffer are unchanged."""
    fixed_now = datetime(2026, 4, 28, 12, 0, 0, tzinfo=ZoneInfo("UTC")).timestamp()

    class FakeClient:
        def status_extended(self):
            return {
                "historyCount": 1,
                "lastRequestAt": "2026-04-28T11:55:00Z",  # 5 min ago
            }

    probe = iwl._build_pwsh_freshness_probe(
        123,
        client_factory=lambda _: FakeClient(),
        now_fn=lambda: fixed_now,
    )
    assert probe is not None
    probe(None)  # seed
    age = probe(None)
    assert age is None


def test_idle_loop_freshness_probe_suppresses_silent_nudge():
    """When the freshness probe says activity happened in the last
    `period` seconds, the loop's silent-tick path emits
    `activity_detected_via_pwsh` instead of `injected`."""
    fc = FakeClock()
    snapshots = ["IDLE-PROMPT"] * 50
    state = {"i": 0}

    def observer():
        i = state["i"]
        state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    injections: list[str] = []

    def fresh_probe(_buffer_hash):
        return 5.0  # 5 seconds ago — well within period=300

    emits: list[tuple[str, dict]] = []
    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=injections.append,
        nudge="go on",
        period=10.0,  # short period so silence fires fast
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="codex",
        freshness_probe=fresh_probe,
        signal_emit=lambda topic, data: emits.append((topic, data)),
    )
    # Pre-seed silence_start so we cross the period threshold immediately.
    loop.silence_start = -100.0
    loop.baseline = "IDLE-PROMPT"
    event = loop.tick()
    assert event == "activity_detected_via_pwsh"
    assert injections == [], "freshness probe should suppress nudge"
    assert "wizard.loop.idle_suppressed" in [topic for topic, _ in emits]


def test_idle_loop_visible_prompt_overrides_recent_freshness_probe():
    """A visible prompt should still get nudged even if the pwsh control
    pipe reports recent activity from controller-side reads/status calls."""
    fc = FakeClock()
    snapshots = ["Codex session ready\nType your message\n› "] * 50
    state = {"i": 0}

    def observer():
        i = state["i"]
        state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    injections: list[str] = []

    def fresh_probe(_buffer_hash):
        return 5.0

    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=injections.append,
        nudge="go on",
        period=10.0,
        prompt_idle_timeout=10.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="codex",
        freshness_probe=fresh_probe,
    )
    loop.silence_start = -100.0
    loop.baseline = snapshots[0]
    event = loop.tick()
    assert event == "prompt_idle_injected"
    assert injections == ["go on"]


def test_idle_loop_freshness_probe_allows_nudge_when_stale():
    """When the freshness probe reports activity older than `period`,
    the loop nudges as usual (no suppression)."""
    fc = FakeClock()
    snapshots = ["IDLE-PROMPT"] * 50
    state = {"i": 0}

    def observer():
        i = state["i"]
        state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    injections: list[str] = []

    def stale_probe(_buffer_hash):
        return 10_000.0  # way longer than period

    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=injections.append,
        nudge="go on",
        period=10.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="codex",
        freshness_probe=stale_probe,
    )
    loop.silence_start = -100.0
    loop.baseline = "IDLE-PROMPT"
    event = loop.tick()
    assert event == "injected"
    assert "go on" in injections


def test_idle_loop_no_freshness_probe_keeps_legacy_behavior():
    """When freshness_probe is None (non-wizard-pwsh tabs), the loop's
    silent-tick path nudges exactly as before — no suppression, no
    extra status logs."""
    fc = FakeClock()
    snapshots = ["IDLE-PROMPT"] * 50
    state = {"i": 0}

    def observer():
        i = state["i"]
        state["i"] = min(i + 1, len(snapshots) - 1)
        return snapshots[i]

    injections: list[str] = []
    loop = iwl.IdleWatchLoop(
        observer=observer,
        injector=injections.append,
        nudge="go on",
        period=10.0,
        clock=fc.monotonic,
        sleep_fn=fc.sleep,
        provider="codex",
        # freshness_probe omitted — must default to None
    )
    loop.silence_start = -100.0
    loop.baseline = "IDLE-PROMPT"
    event = loop.tick()
    assert event == "injected"
    assert "go on" in injections


def test_cmdlet_spawn_enabled_default_on(monkeypatch):
    """Cmdlet spawn defaults to on (env var unset → True)."""
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", raising=False)
    assert iwl._cmdlet_spawn_enabled() is True


def test_cmdlet_spawn_enabled_via_env_one(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.setenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", "1")
    assert iwl._cmdlet_spawn_enabled() is True


def test_cmdlet_spawn_disabled_via_env(monkeypatch):
    """Setting WIZARD_USE_MANAGED_TERMINAL_CMDLET=0 forces legacy path."""
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    for value in ("0", "false", "False", "no", "off"):
        monkeypatch.setenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", value)
        assert iwl._cmdlet_spawn_enabled() is False, f"value {value!r} should disable cmdlet"


def test_cmdlet_spawn_off_on_non_windows(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "posix", raising=False)
    monkeypatch.delenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", raising=False)
    assert iwl._cmdlet_spawn_enabled() is False


def test_launch_pwsh_uses_cmdlet_when_default(monkeypatch):
    """When no popen_factory is supplied and cmdlet spawn is enabled,
    `_launch_pwsh_for_loop` shells out via `_spawn_via_cmdlet` and
    skips the legacy in-process spawn."""
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", raising=False)

    captured: dict = {}
    def fake_create_session(**kw):
        return {"session_id": "sess-cmdlet-1", "window_title": kw["window_title"], "provider": kw["provider"]}
    def fake_update_session(session_id, **updates):
        captured.setdefault("updates", []).append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}
    def fake_cmdlet(**kw):
        captured["cmdlet_args"] = dict(kw)
        return {"Pid": 7777, "Channel": "wt_new_tab", "WtWindow": "wizard-loops",
                "TerminalDisplayHost": "windows_terminal", "WtExe": r"C:\Tools\wt.exe",
                "ShellExecutable": r"C:\Tools\pwsh.exe",
                "WtWindowTarget": "wizard-loops", "WtTabTitle": kw["title"],
                "WtTabColor": "#2563EB",
                "PSModuleAnalysisCachePath": r"C:\Cache\sess-cmdlet-1.cache",
                "PSModuleAnalysisCachePathSource": "default",
                "AnalysisCacheIsolated": True,
                "WtCommandLine": r"C:\Tools\wt.exe -w wizard-loops new-tab ...",
                "Title": kw["title"], "SessionId": kw["session_id"]}

    monkeypatch.setattr(iwl.managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr(iwl, "_spawn_via_cmdlet", fake_cmdlet)

    result = iwl._launch_pwsh_for_loop(
        ["resume"],
        provider="claude",
        command_name="claude",
    )

    assert captured["cmdlet_args"]["provider"] == "claude"
    assert captured["cmdlet_args"]["session_id"] == "sess-cmdlet-1"
    last_update = captured["updates"][-1]
    assert last_update[0] == "sess-cmdlet-1"
    assert last_update[1]["process_pid"] == 7777
    assert last_update[1]["spawn_mode"] == "wt_new_tab"
    assert last_update[1]["spawn_via"] == "start_wizard_managed_terminal"
    assert last_update[1]["terminal_display_host"] == "windows_terminal"
    assert last_update[1]["pwsh_exe"] == r"C:\Tools\pwsh.exe"
    assert last_update[1]["wt_exe"] == r"C:\Tools\wt.exe"
    assert last_update[1]["wt_window_target"] == "wizard-loops"
    assert last_update[1]["wt_tab_title"] == result["window_title"]
    assert last_update[1]["wt_tab_color"] == "#2563EB"
    assert last_update[1]["powershell_analysis_cache_path"] == r"C:\Cache\sess-cmdlet-1.cache"
    assert last_update[1]["powershell_analysis_cache_source"] == "default"
    assert last_update[1]["analysis_cache_isolated"] is True
    assert last_update[1]["wt_commandline"].startswith(r"C:\Tools\wt.exe")
    assert result["spawn_mode"] == "wt_new_tab"


def test_launch_pwsh_current_window_uses_helper_cmdlet(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", raising=False)
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")

    captured: dict = {}

    def fake_create_session(**kw):
        return {"session_id": "sess-cmdlet-current", "window_title": kw["window_title"], "provider": kw["provider"]}

    def fake_update_session(session_id, **updates):
        captured.setdefault("updates", []).append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}

    def fake_cmdlet(**kw):
        captured["cmdlet_args"] = dict(kw)
        return {
            "Pid": 8888,
            "Channel": "wt_current_tab",
            "WtWindow": "0",
            "Pipe": "wizard-loop-sess-cmdlet-current",
            "Title": kw["title"],
            "SessionId": kw["session_id"],
        }

    monkeypatch.setattr(iwl.managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr(iwl, "_spawn_via_cmdlet", fake_cmdlet)

    result = iwl._launch_pwsh_for_loop(
        ["resume"],
        provider="codex",
        command_name="codex",
        current_window=True,
    )

    assert captured["cmdlet_args"]["current_window"] is True
    assert captured["cmdlet_args"]["extra_env"]["WIZARD_PWSH_CONTROL_PIPE"] == "wizard-loop-sess-cmdlet-current"
    assert result["spawn_mode"] == "wt_current_tab"
    assert result["wt_window_id"] == "0"
    assert result["terminal_display_host"] == "windows_terminal"
    assert result["wt_window_target"] == "0"
    assert result["wt_tab_title"] == result["window_title"]
    assert result["spawn_via"] == "start_wizard_managed_terminal"
    assert result["same_window"] is True
    assert result["loop_target_pwsh_pipe"] == "wizard-loop-sess-cmdlet-current"


def test_launch_pwsh_uses_cmdlet_for_new_window(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", raising=False)

    captured: dict = {}

    def fake_create_session(**kw):
        return {"session_id": "sess-cmdlet-new", "window_title": kw["window_title"], "provider": kw["provider"]}

    def fake_update_session(session_id, **updates):
        captured.setdefault("updates", []).append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}

    def fake_cmdlet(**kw):
        captured["cmdlet_args"] = dict(kw)
        return {
            "Pid": 8890,
            "Channel": "new_console",
            "WtWindow": "",
            "Pipe": "wizard-loop-new-window",
            "Title": kw["title"],
            "SessionId": kw["session_id"],
        }

    monkeypatch.setattr(iwl.managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)
    monkeypatch.setattr(iwl, "_spawn_via_cmdlet", fake_cmdlet)

    result = iwl._launch_pwsh_for_loop(
        ["--version"],
        provider="codex",
        command_name="codex",
        new_window=True,
    )

    assert captured["cmdlet_args"]["new_window"] is True
    assert result["spawn_mode"] == "new_console"
    assert result["same_window"] is False
    assert result["loop_target_pwsh_pipe"] == "wizard-loop-new-window"


def test_spawn_via_cmdlet_passes_resolved_pwsh_exe(monkeypatch):
    captured: dict = {}

    class Completed:
        returncode = 0
        stdout = '{"Pid":7777,"Channel":"wt_new_tab","WtWindow":"wizard-loops"}'

    def fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["kwargs"] = dict(kwargs)
        return Completed()

    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setattr(iwl.subprocess, "run", fake_run)

    result = iwl._spawn_via_cmdlet(
        provider="codex",
        child_args=["resume"],
        session_id="sess-cmdlet-2",
        title="Codex Loop Test",
        cwd=r"C:\Repo",
        wt_window="wizard-loops",
        new_window=False,
        extra_env={},
    )

    assert result is not None
    invoke = captured["cmd"][-1]
    assert "-PwshExe 'C:\\Tools\\pwsh.exe'" in invoke


def test_spawn_via_cmdlet_defers_default_analysis_cache_to_cmdlet(monkeypatch, tmp_path):
    captured: dict = {}

    class Completed:
        returncode = 0
        stdout = '{"Pid":7777,"Channel":"wt_new_tab","WtWindow":"wizard-loops"}'

    def fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["kwargs"] = dict(kwargs)
        return Completed()

    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.delenv("PSModuleAnalysisCachePath", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(iwl.subprocess, "run", fake_run)

    result = iwl._spawn_via_cmdlet(
        provider="codex",
        child_args=["resume"],
        session_id="sess-cmdlet-cache",
        title="Codex Loop Test",
        cwd=r"C:\Repo",
        wt_window="wizard-loops",
        new_window=False,
        extra_env={},
    )

    assert result is not None
    assert "PSModuleAnalysisCachePath" not in captured["kwargs"]["env"]
    assert "PSModuleAnalysisCachePath" not in captured["cmd"][-1]


def test_spawn_via_cmdlet_preserves_explicit_analysis_cache(monkeypatch, tmp_path):
    captured: dict = {}

    class Completed:
        returncode = 0
        stdout = '{"Pid":7777,"Channel":"wt_new_tab","WtWindow":"wizard-loops"}'

    def fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["kwargs"] = dict(kwargs)
        return Completed()

    explicit = str(tmp_path / "explicit.cache")
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setenv("PSModuleAnalysisCachePath", explicit)
    monkeypatch.setattr(iwl.subprocess, "run", fake_run)

    result = iwl._spawn_via_cmdlet(
        provider="codex",
        child_args=["resume"],
        session_id="sess-cmdlet-cache",
        title="Codex Loop Test",
        cwd=r"C:\Repo",
        wt_window="wizard-loops",
        new_window=False,
        extra_env={},
    )

    assert result is not None
    assert captured["kwargs"]["env"]["PSModuleAnalysisCachePath"] == explicit
    assert f"'PSModuleAnalysisCachePath' = '{explicit}'" in captured["cmd"][-1]


def test_spawn_via_cmdlet_passes_current_window(monkeypatch):
    captured: dict = {}

    class Completed:
        returncode = 0
        stdout = '{"Pid":7777,"Channel":"wt_current_tab","WtWindow":"0","Pipe":"wizard-loop-current"}'

    def fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["kwargs"] = dict(kwargs)
        return Completed()

    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setattr(iwl.subprocess, "run", fake_run)

    result = iwl._spawn_via_cmdlet(
        provider="codex",
        child_args=["resume"],
        session_id="sess-cmdlet-current",
        title="Codex Loop Test",
        cwd=r"C:\Repo",
        wt_window="wizard-loops",
        new_window=False,
        extra_env={"WIZARD_PWSH_CONTROL_PIPE": "wizard-loop-current"},
        current_window=True,
    )

    assert result is not None
    invoke = captured["cmd"][-1]
    assert "-CurrentWindow" in invoke
    assert "-WtWindow" not in invoke


def test_spawn_via_cmdlet_serializes_env_keys_with_parentheses(monkeypatch):
    captured: dict = {}

    class Completed:
        returncode = 0
        stdout = '{"Pid":7777,"Channel":"wt_new_tab","WtWindow":"wizard-loops"}'

    def fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["kwargs"] = dict(kwargs)
        return Completed()

    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setattr(iwl.subprocess, "run", fake_run)

    result = iwl._spawn_via_cmdlet(
        provider="codex",
        child_args=["resume"],
        session_id="sess-cmdlet-env",
        title="Codex Loop Test",
        cwd=r"C:\Repo",
        wt_window="wizard-loops",
        new_window=False,
        extra_env={
            "COMMONPROGRAMFILES(X86)": r"C:\Program Files (x86)\Common Files",
            "WIZARD_PWSH_CONTROL_PIPE": "wizard-loop-sess-cmdlet-env",
        },
    )

    assert result is not None
    invoke = captured["cmd"][-1]
    assert "-Env @{" in invoke
    assert "'COMMONPROGRAMFILES(X86)' = 'C:\\Program Files (x86)\\Common Files'" in invoke
    assert "'WIZARD_PWSH_CONTROL_PIPE' = 'wizard-loop-sess-cmdlet-env'" in invoke


def test_launch_pwsh_custom_popen_uses_direct_wt_without_cmd_wrapper(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", raising=False)
    monkeypatch.setattr(iwl, "_spawn_via_cmdlet", lambda **_kw: None)
    monkeypatch.setattr(iwl, "resolve_wt_exe", lambda: r"C:\fake\wt.exe")
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\fake\pwsh.exe")

    captured: dict = {}
    def fake_create_session(**kw):
        return {"session_id": "sess-fallback-1", "window_title": kw["window_title"], "provider": kw["provider"]}
    def fake_update_session(session_id, **updates):
        captured.setdefault("updates", []).append((session_id, dict(updates)))
        return {"session_id": session_id, **updates}
    monkeypatch.setattr(iwl.managed_terminal, "create_session", fake_create_session)
    monkeypatch.setattr(iwl.managed_terminal, "update_session", fake_update_session)

    class FakePopen:
        def __init__(self, cmd, env=None, creationflags=0):
            captured["cmd"] = list(cmd)
            captured["env"] = dict(env or {})
            self.pid = 4242

    iwl._launch_pwsh_for_loop(
        ["resume"],
        provider="claude",
        command_name="claude",
        popen_factory=FakePopen,
    )

    assert "cmd" in captured, "custom popen test path must run the local launcher"
    assert captured["cmd"][0] == r"C:\fake\wt.exe"
    assert "cmd.exe" not in [str(part).lower() for part in captured["cmd"]]
    last_update = captured["updates"][-1][1]
    assert last_update["terminal_display_host"] == "windows_terminal"
    assert last_update["wt_exe"] == r"C:\fake\wt.exe"
    assert last_update["wt_window_target"] == "wizard-loops"
    assert last_update["wt_tab_color"].startswith("#")
    assert last_update["spawn_via"] == "windows_terminal"
    assert "--tabColor" in captured["cmd"]


def test_launch_pwsh_refuses_cmdlet_failure_in_normal_runtime(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.delenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", raising=False)
    monkeypatch.setenv("WIZARD_PWSH_EXE", r"C:\Tools\pwsh.exe")
    monkeypatch.setattr(iwl, "_spawn_via_cmdlet", lambda **_kw: None)
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-cmdlet-fail", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    updates: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **payload: updates.append((session_id, dict(payload))) or payload,
    )

    with pytest.raises(RuntimeError, match="Start-WizardManagedTerminal failed"):
        iwl._launch_pwsh_for_loop(["resume"], provider="codex", command_name="codex")

    assert updates[-1][1]["state"] == "launch_failed"


def test_launch_pwsh_refuses_non_wizard_direct_shell_in_normal_runtime(monkeypatch):
    monkeypatch.setattr(iwl.os, "name", "nt", raising=False)
    monkeypatch.setenv("WIZARD_USE_MANAGED_TERMINAL_CMDLET", "0")
    monkeypatch.setattr(iwl, "_default_wizard_pwsh_exe", lambda: r"C:\Program Files\PowerShell\7\pwsh.exe")
    monkeypatch.setattr(
        iwl.managed_terminal,
        "create_session",
        lambda **kw: {"session_id": "sess-stock-pwsh", "window_title": kw["window_title"], "provider": kw["provider"]},
    )
    updates: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        iwl.managed_terminal,
        "update_session",
        lambda session_id, **payload: updates.append((session_id, dict(payload))) or payload,
    )

    with pytest.raises(RuntimeError, match="Refusing non-Wizard PowerShell executable"):
        iwl._launch_pwsh_for_loop(["resume"], provider="codex", command_name="codex")

    assert updates[-1][1]["state"] == "launch_failed"
    assert updates[-1][1]["shell_is_wizard_pwsh"] is False


def test_build_wizard_pwsh_observer_returns_none_for_zero_pid():
    assert iwl._build_wizard_pwsh_observer(0) is None


def test_build_wizard_pwsh_observer_returns_buffer_text():
    class FakeClient:
        def read(self, max_lines=120):
            return {"text": "line one\nline two\n"}

    obs = iwl._build_wizard_pwsh_observer(12345, client_factory=lambda _: FakeClient())
    assert obs is not None
    assert obs() == "line one\nline two\n"


def test_build_wizard_pwsh_observer_prefers_structured_lines():
    class FakeClient:
        def read_structured(self, max_lines=200):
            return {
                "status": "ok",
                "semanticState": "resume_picker",
                "lines": [
                    {"lineNum": 1, "type": "output", "semantic": "resume_picker", "text": "Session restore selection"},
                    {"lineNum": 2, "type": "prompt", "semantic": "codex_ready", "text": "› 1. Previous"},
                ],
            }

        def read(self, max_lines=120):
            raise AssertionError("read fallback should not be called when structured read has text")

    obs = iwl._build_wizard_pwsh_observer(12345, client_factory=lambda _: FakeClient())
    assert obs is not None
    assert obs() == "Session restore selection\n› 1. Previous"


def test_layered_wizard_pwsh_observer_prefers_structured_lines():
    class FakeClient:
        def read_structured(self, max_lines=200):
            return {"lines": [{"text": "[process exited with code 0]"}]}

        def read(self, max_lines=120):
            raise AssertionError("read fallback should not be called")

    obs = layered.build_wizard_pwsh_observer(12345, client_factory=lambda _: FakeClient())
    assert obs is not None
    assert obs() == "[process exited with code 0]"


def test_build_wizard_pwsh_observer_handles_lines_shape():
    """Older pwsh servers may return {lines: [...]} instead of {text: ...}."""
    class FakeClient:
        def read(self, max_lines=120):
            return {"lines": ["one", "two", "three"]}

    obs = iwl._build_wizard_pwsh_observer(99, client_factory=lambda _: FakeClient())
    assert obs is not None
    assert obs() == "one\ntwo\nthree"


def test_build_wizard_pwsh_observer_returns_empty_on_failure():
    class FakeClient:
        def read(self, max_lines=120):
            raise RuntimeError("pipe gone")

    obs = iwl._build_wizard_pwsh_observer(99, client_factory=lambda _: FakeClient())
    assert obs is not None
    assert obs() == ""  # caller layers DAB observer to handle empty


def test_parser_replay_against_captured_codex_previews():
    """Real captured Codex previews from 2026-04-28 must produce sleeps
    of at most ~11 hours, not 178+ hours. Replays Fixes 1+2 against the
    actual snapshots that exposed the bugs."""
    now = datetime(2026, 4, 28, 12, 0, tzinfo=ZoneInfo("Europe/Kiev"))
    snapshots = {
        "codex-17660": (
            "Learn more: https://chatgpt.com/codex/introducing-gpt-5-5/\n\n"
            "■ You've hit your usage limit. Visit https://chatgpt.com/codex/settings/usage "
            "to purchase more credits or try again at\n10:02 PM.\n"
        ),
        "claude-24280": (
            "You've hit your session limit · resets 9:10am (Europe/Kiev) · "
            "/upgrade to keep using Claude Code"
        ),
        "claude-25328": "You've hit your limit · resets 6:10pm (Europe/Kiev)",
    }
    delays = {sid: iwl.parse_rate_limit_retry_delay(snap, now=now, margin=0.0)
              for sid, snap in snapshots.items()}
    assert delays["codex-17660"] < 12 * 3600, delays
    assert delays["claude-24280"] == 0.0, delays  # past-today → wake immediately
    assert 5.5 * 3600 < delays["claude-25328"] < 6.5 * 3600, delays
