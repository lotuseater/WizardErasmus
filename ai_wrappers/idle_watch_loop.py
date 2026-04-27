"""Idle watch loop state machine for the Codex wrapper's ``loop`` subcommand.

Semantics (see ``ai_wrappers/NOTES.md``):

- Sleep for ``period`` seconds (constant, 5 min in production).
- Take a snapshot from ``observer()``.
- If the snapshot differs from the baseline → refresh baseline, continue.
- Else → call ``injector(nudge)``, refresh the baseline.

Short periods (2 s / 5 s / 10 s / 30 s) exist only as **test values**:
we verify the mechanism works at fast cadences before trusting the
production 5-minute cadence.

The class is DI-friendly: ``clock``, ``sleep_fn``, ``observer``, ``injector``
are all pluggable so unit tests can run without wall-clock sleeps and the
real CLI can plug in DAB-backed callables.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Callable, List, Optional, Sequence, Tuple

from ai_wrappers import managed_terminal
from ai_wrappers.terminal_semantics import (
    classify_claude_terminal_state,
    classify_codex_terminal_state,
    classify_gemini_terminal_state,
    current_prompt_region,
)

DEFAULT_PERIOD: float = 300.0  # 5 minutes — production default.
# Kept as a tuple for documentation (these are the manual-matrix test
# values, not a runtime escalation ladder).
TEST_PERIODS: Tuple[float, ...] = (2.0, 5.0, 10.0, 30.0)
DEFAULT_NUDGE: str = "go on"
DEFAULT_MENU_TIMEOUT: float = 60.0
DEFAULT_PLAN_MODE_STUCK_TIMEOUT: float = 60.0
DEFAULT_PLAN_MODE_EXIT_KEYS: str = "shift+{TAB}"
DEFAULT_PLAN_MODE_ENTER_KEYS: str = ""
DEFAULT_PROMPT_IDLE_TIMEOUT: float = 60.0
DEFAULT_RATE_LIMIT_RETRY_MARGIN: float = 30.0
DEFAULT_RATE_LIMIT_FALLBACK_PERIOD: float = 1800.0
# How often we re-check the terminal while a menu detector is active.
# Decoupled from ``period`` so the menu answer still fires close to the
# 60 s mark even when the silence-nudge period is 5 min. 15 s is a
# compromise between OCR frequency and precision of the 60 s menu answer:
# the answer lands at t=60 … t=75 in the worst case, still clearly
# "about a minute".
DEFAULT_MENU_POLL_PERIOD: float = 15.0
GENERIC_MENU_OVERRIDE: str = (
    "think on your own what is best in longer perspective and do it"
)
# First time we see an "Implement this plan?" prompt we deliberately say NO
# and ask Codex to improve the plan first. On the second plan prompt (the
# revised plan) we say YES.
PLAN_FIRST_PASS_OVERRIDE: str = (
    "No,think how to improve the plan and do. "
    "Don't forget about tests and reviewing your changes in the end, "
    "improving if needed"
)

# Under the Team App, the stall-recovery watchdog at
# src/team_app/team_workflow_controller.cpp:35-42 kills agents idle for
# more than kStalledRunRecoveryIdleMs = 120 s. When the env var is set we
# clamp the loop period below that so the watchdog never races us.
TEAM_APP_MAX_PERIOD: float = 90.0
ES_CONTINUOUS: int = 0x80000000
ES_SYSTEM_REQUIRED: int = 0x00000001

# Silence nudges should continue the active work. Plan mode remains available
# through --plan-mode-prefix, but it is opt-in so loops do not trap resumed
# implementation sessions in read-only Plan mode.
DEFAULT_PLAN_MODE_PREFIX: str = ""
DEFAULT_PROMPT_CLEAR_KEYS: str = "ctrl+u"
DEFAULT_PERMISSIONS_BOOTSTRAP: str = "/permissions"
DEFAULT_LAUNCH_COMMAND: str = "codex"
DEFAULT_LAUNCH_TITLE_PREFIX: str = "Codex Loop"
DEFAULT_LAUNCH_WAIT_TIMEOUT: float = 20.0
DEFAULT_BOOTSTRAP_WAIT_TIMEOUT: float = 20.0
DEFAULT_BOOTSTRAP_POLL_PERIOD: float = 0.5
SLEEP_GUARD_STATUS_PERIOD: float = 600.0

_LOOP_OPTION_ARITY: dict[str, int] = {
    "--period": 1,
    "--text": 1,
    "--window": 1,
    "--hwnd": 1,
    "--session-id": 1,
    "--mode": 1,
    "--max-ticks": 1,
    "--flip-after": 1,
    "--menu-timeout": 1,
    "--menu-poll-period": 1,
    "--no-menu-detect": 0,
    "--menu-dummy": 1,
    "--max-seconds": 1,
    "--plan-mode-prefix": 1,
    "--plan-mode-enter-keys": 1,
    "--prompt-clear-keys": 1,
    "--no-plan-mode-switch": 0,
    "--initial-nudge": 0,
    "--no-bootstrap": 0,
    "--with-bootstrap": 0,
    "--provider": 1,
    "--prompt-idle-timeout": 1,
    "--rate-limit-retry-margin": 1,
    "--rate-limit-fallback-period": 1,
    "--help": 0,
    "-h": 0,
}


# ── menu detection ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class MenuDecision:
    """What to do when a pending menu has timed out.

    The loop navigates the menu with arrow keys + Enter (Codex's TUI does
    not honour direct number-key selection; typing ``"2"`` merely types a
    character and Enter still confirms the currently-highlighted option).

    ``down_presses`` is the number of ``{DOWN}`` keys before the confirming
    ``{ENTER}``. ``override_text`` is typed after confirmation — useful for
    "No, stay in Plan mode" where Codex then prompts for feedback.
    """

    kind: str                          # "plan", "generic", "permission", ...
    down_presses: int                  # arrow-down count before Enter
    override_text: Optional[str] = None
    # Kept for display/logging; not used for key injection any more.
    answer_label: str = ""
    target_number: Optional[int] = None


_PLAN_MARKER = re.compile(r"implement\s+this\s+plan\??", re.IGNORECASE)
_PLAN_YES = re.compile(
    r"1\.\s*yes[^\n]*(?:implement|plan|switch\s+to\s+default)",
    re.IGNORECASE,
)
_NUMBERED_OPTION = re.compile(
    r"(?:^|\n)[^\n]{0,6}?(\d+)\.\s+\S",
    re.MULTILINE,
)
_FAST_RESUME_PICKER_MARKER = re.compile(
    r"\bFast\s+(?:resume|fork)\s+picker:\s+\d+\s+session\(s\)",
    re.IGNORECASE,
)
_OPTION_LINE = re.compile(r"^\s*[>›]?\s*\d+\.\s+\S", re.IGNORECASE)
_MENU_NOISE_LINE = re.compile(
    r"^(?:[>›]?\s*)?(?:field\s+\d+/\d+|calling|project:)",
    re.IGNORECASE,
)
_WS = re.compile(r"\s+")
_PERMISSION_PROMPT_MARKER = re.compile(
    r"(?:permissions?\b|allow\b|outside\s+the\s+sandbox|would\s+you\s+like\s+to\s+run|don't\s+ask\s+again|always\s+allow)",
    re.IGNORECASE,
)
_FULL_OPTION = re.compile(r"\bfull\b", re.IGNORECASE)
_ALWAYS_ALLOW_LABEL = re.compile(r"\balways\s+allow\b", re.IGNORECASE)
_DONT_ASK_AGAIN_LABEL = re.compile(r"\b(?:yes[^\n]*don't\s+ask\s+again|don't\s+ask\s+again)\b", re.IGNORECASE)
_ALLOW_SESSION_LABEL = re.compile(r"\ballow\s+for\s+this\s+session\b", re.IGNORECASE)
_POSITIVE_ALLOW_LABEL = re.compile(r"\b(?:allow(?:\s+once)?|yes|proceed)\b", re.IGNORECASE)
# Trust-prompt marker. Originally only matched Codex phrasing
# ("trust the contents of this project|folder|directory"). Broadened on 2026-04-27 to
# also catch:
#   - Claude Code TUI: "Do you trust the files in this folder?"
#   - Claude Code Web/Desktop: "Trust this workspace?"
#   - Generic "trust ... files|workspace" phrasings.
# The prior narrow regex caused the auto-answerer to fall through to the generic
# "highest-numbered option" branch on Claude Code trust prompts, which selected
# "No, exit" (option 2) and silently closed the freshly relaunched tab. Two new
# windows opened by `terminal_session_handoff(loop=true)` were both terminated this way.
_TRUST_PROMPT_MARKER = re.compile(
    r"\btrust\b[^\n]{0,80}\b(?:project|folder|directory|files|workspace|workspaces)\b",
    re.IGNORECASE,
)
_TRUST_OPTION_LABEL = re.compile(r"\b(?:trust|yes|proceed)\b", re.IGNORECASE)
_SANDBOX_SETUP_PROMPT_MARKER = re.compile(
    r"set up the codex agent sandbox",
    re.IGNORECASE,
)
_DEFAULT_SANDBOX_LABEL = re.compile(
    r"\bset up default sandbox\b",
    re.IGNORECASE,
)
_PLAIN_POWERSHELL_PROMPT = re.compile(
    r"(?:^|\n)\s*(?:PS [^\n>]+>|PowerShell \d|\s*Copyright \(C\))",
    re.IGNORECASE,
)
_CODEX_READY_MARKER = re.compile(
    r"(?:codex|type your message|implement this plan|permissions mode|would you like to run the following command|approval|always allow|trust\s+(?:the\s+contents\s+of\s+)?(?:this\s+)?(?:project|folder|directory)|set up the codex agent sandbox)",
    re.IGNORECASE,
)


def _parse_numbered_options(snapshot: str) -> list[tuple[int, str]]:
    options: list[tuple[int, str]] = []
    for raw_line in snapshot.splitlines():
        match = re.match(r"^\s*[>›]?\s*(\d+)\.\s+(.+?)\s*$", raw_line)
        if match:
            options.append((int(match.group(1)), match.group(2).strip()))
    return options


def _permission_menu_decision(snapshot: str) -> Optional[MenuDecision]:
    options = _parse_numbered_options(snapshot)
    if not options:
        return None
    looks_like_permission_prompt = bool(_PERMISSION_PROMPT_MARKER.search(snapshot))

    def choose(pattern: re.Pattern[str], *, kind: str, label: str) -> Optional[MenuDecision]:
        for number, text in options:
            if pattern.search(text):
                return MenuDecision(
                    kind=kind,
                    down_presses=max(0, number - 1),
                    answer_label=label,
                    target_number=number,
                )
        return None

    decision = choose(_FULL_OPTION, kind="permissions_profile", label="full")
    if decision is not None:
        return decision
    if not looks_like_permission_prompt:
        return None
    decision = choose(_ALWAYS_ALLOW_LABEL, kind="permission", label="always_allow")
    if decision is not None:
        return decision
    decision = choose(_DONT_ASK_AGAIN_LABEL, kind="permission", label="dont_ask_again")
    if decision is not None:
        return decision
    decision = choose(_ALLOW_SESSION_LABEL, kind="permission", label="allow_session")
    if decision is not None:
        return decision
    return choose(_POSITIVE_ALLOW_LABEL, kind="permission", label="allow")


def _trust_menu_decision(snapshot: str) -> Optional[MenuDecision]:
    if not _TRUST_PROMPT_MARKER.search(snapshot):
        return None
    for number, text in _parse_numbered_options(snapshot):
        if _TRUST_OPTION_LABEL.search(text) and "don't" not in text.lower():
            return MenuDecision(
                kind="trust",
                down_presses=max(0, number - 1),
                answer_label="trust",
                target_number=number,
            )
    return None


def _sandbox_setup_menu_decision(snapshot: str) -> Optional[MenuDecision]:
    if not _SANDBOX_SETUP_PROMPT_MARKER.search(snapshot):
        return None
    for number, text in _parse_numbered_options(snapshot):
        if _DEFAULT_SANDBOX_LABEL.search(text):
            return MenuDecision(
                kind="sandbox_setup",
                down_presses=max(0, number - 1),
                answer_label="default_sandbox",
                target_number=number,
            )
    return None


def default_menu_detector(snapshot: str) -> Optional[MenuDecision]:
    """Heuristic detector for Codex-style prompt menus.

    Priority:
      1. "Implement this plan?" with a numbered Yes option → pick "1".
      2. Any 2+ numbered options rendered as ``[› ]N. <text>`` → pick the
         highest-numbered option and follow it with the generic override.

    Returns ``None`` when no menu is detected.
    """
    if not snapshot:
        return None
    if _FAST_RESUME_PICKER_MARKER.search(snapshot):
        return None

    if _PLAN_MARKER.search(snapshot) and _PLAN_YES.search(snapshot):
        # The loop itself decides whether it's the first-pass (down to "No")
        # or second-pass (accept default "Yes") based on its own counter.
        return MenuDecision(kind="plan", down_presses=0, answer_label="plan")

    trust_decision = _trust_menu_decision(snapshot)
    if trust_decision is not None:
        return trust_decision

    sandbox_setup_decision = _sandbox_setup_menu_decision(snapshot)
    if sandbox_setup_decision is not None:
        return sandbox_setup_decision

    permission_decision = _permission_menu_decision(snapshot)
    if permission_decision is not None:
        return permission_decision

    numbers = [int(m.group(1)) for m in _NUMBERED_OPTION.finditer(snapshot)]
    if len(numbers) >= 2:
        ordered = sorted(set(numbers))
        if ordered[0] == 1 and ordered[-1] <= 9 and ordered == list(range(1, ordered[-1] + 1)):
            last = ordered[-1]
            # Last option: press down (last - 1) times from the default first.
            return MenuDecision(
                kind="generic",
                down_presses=last - 1,
                override_text=GENERIC_MENU_OVERRIDE,
                answer_label=str(last),
                target_number=last,
            )
    return None


def _normalize_menu_line(line: str) -> str:
    line = line.strip()
    line = re.sub(r"^[>›\s]+", "", line)
    line = _WS.sub(" ", line)
    return line.lower()


def menu_snapshot_signature(snapshot: str, decision: MenuDecision) -> str:
    """Return a stable menu fingerprint resilient to unrelated OCR noise.

    Whole-terminal OCR often changes between polls because of spinner glyphs,
    transcript updates, or status lines unrelated to the pending question.
    The loop only needs to know whether *the menu itself* changed.
    """
    lines = [line.strip() for line in snapshot.splitlines() if line.strip()]
    if not lines:
        return decision.kind

    option_indexes = [idx for idx, line in enumerate(lines) if _OPTION_LINE.match(line)]
    if not option_indexes:
        return _normalize_menu_line(snapshot)

    first_option = option_indexes[0]
    last_option = option_indexes[-1]
    header_lines = [
        _normalize_menu_line(line)
        for line in lines[max(0, first_option - 4) : first_option]
        if not _MENU_NOISE_LINE.match(line)
    ]
    header_lines = header_lines[-2:]

    if decision.kind == "plan":
        detail_lines = [
            _normalize_menu_line(line)
            for line in lines[:first_option]
            if _PLAN_MARKER.search(line) or line.lower().startswith("plan:")
        ]
        return "\n".join(["plan", *detail_lines, *header_lines]) or "plan"

    option_numbers = []
    for line in lines[first_option : last_option + 1]:
        match = _OPTION_LINE.match(line)
        if match:
            option_numbers.append(_normalize_menu_line(line).split(".", 1)[0])
    return "\n".join([
        "generic",
        *(header_lines or [decision.answer_label or decision.kind]),
        ",".join(option_numbers),
    ])


def _highlighted_option_number(snapshot: str) -> Optional[int]:
    for raw_line in snapshot.splitlines():
        match = re.match(r"^\s*[>›]\s*(\d+)\.\s+\S", raw_line)
        if match:
            return int(match.group(1))
    return None


def active_prompt_text(snapshot: str) -> str:
    """Return text already queued at the active prompt, if visible."""
    text = current_prompt_region(snapshot)
    for line in reversed(text.splitlines()):
        match = re.match(r"^\s*[›>]\s+(.+?)\s*$", line)
        if match:
            value = match.group(1).strip()
            if re.match(r"^\d+\.\s+\S", value):
                return ""
            return value
        if re.match(r"^\s*[›>]\s*$", line):
            return ""
    return ""


def _is_loop_owned_prompt_text(value: str, nudge: str) -> bool:
    return _WS.sub(" ", (value or "").strip()).casefold() == _WS.sub(" ", (nudge or "").strip()).casefold()


_RESET_CLAUSE_MARKER = re.compile(r"\bresets?\b(?P<body>.{0,160})", re.IGNORECASE | re.DOTALL)
_RESET_TIME_MARKER = re.compile(
    r"(?<![-/\d])(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>a\.?m\.?|p\.?m\.?)\b"
    r"|(?<![-/\d])(?P<hour24>\d{1,2}):(?P<minute24>\d{2})(?![-/\d])",
    re.IGNORECASE,
)
_RESET_TZ_MARKER = re.compile(r"\((?P<tz>[A-Za-z_]+/[A-Za-z0-9_+\-]+)\)")
_RESET_ISO_DATE_MARKER = re.compile(
    r"\b(?P<year>\d{4})[-/](?P<month>\d{1,2})[-/](?P<day>\d{1,2})\b"
)
_RESET_NUMERIC_DATE_MARKER = re.compile(
    r"\b(?P<month>\d{1,2})[-/](?P<day>\d{1,2})(?:[-/](?P<year>\d{2,4}))?\b"
)
_MONTHS = {
    name: index
    for index, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}
_WEEKDAYS = {
    name: index
    for index, names in enumerate(
        (
            ("mon", "monday"),
            ("tue", "tues", "tuesday"),
            ("wed", "wednesday"),
            ("thu", "thur", "thurs", "thursday"),
            ("fri", "friday"),
            ("sat", "saturday"),
            ("sun", "sunday"),
        )
    )
    for name in names
}
_MONTH_DATE_MARKER = re.compile(
    r"\b(?:(?P<month_name>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(?P<year>\d{4}))?|(?P<day2>\d{1,2})(?:st|nd|rd|th)?\s+(?P<month_name2>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:\.?)(?:,?\s+(?P<year2>\d{4}))?)\b",
    re.IGNORECASE,
)
_WEEKDAY_MARKER = re.compile(
    r"\b(?P<weekday>mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:r|rs|rsday|rday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b",
    re.IGNORECASE,
)
_RELATIVE_RESET_MARKER = re.compile(
    r"\b(?:in|after)\s+(?:(?P<hours>\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours))?\s*(?:(?P<minutes>\d+(?:\.\d+)?)\s*(?:m|min|mins|minute|minutes))?\b",
    re.IGNORECASE,
)


def _normalize_reset_year(year_text: str | None, current_year: int) -> int:
    if not year_text:
        return current_year
    year = int(year_text)
    if year < 100:
        year += 2000
    return year


def _parse_reset_date(body: str, current: datetime) -> Optional[tuple[int, int, int]]:
    match = _RESET_ISO_DATE_MARKER.search(body)
    if match:
        return int(match.group("year")), int(match.group("month")), int(match.group("day"))
    match = _MONTH_DATE_MARKER.search(body)
    if match:
        month_name = (match.group("month_name") or match.group("month_name2") or "").casefold()
        month = _MONTHS.get(month_name[:3], 0)
        day = int(match.group("day") or match.group("day2"))
        year = _normalize_reset_year(match.group("year") or match.group("year2"), current.year)
        if month:
            return year, month, day
    match = _RESET_NUMERIC_DATE_MARKER.search(body)
    if match:
        month = int(match.group("month"))
        day = int(match.group("day"))
        year = _normalize_reset_year(match.group("year"), current.year)
        return year, month, day
    return None


def _parse_reset_weekday(body: str, current: datetime) -> Optional[datetime]:
    match = _WEEKDAY_MARKER.search(body)
    if not match:
        return None
    target = _WEEKDAYS.get(match.group("weekday").casefold()[:3])
    if target is None:
        return None
    days_ahead = (target - current.weekday()) % 7
    return current + timedelta(days=days_ahead)


def _parse_relative_reset_delay(body: str, margin: float) -> Optional[float]:
    for match in _RELATIVE_RESET_MARKER.finditer(body):
        hours_text = match.group("hours")
        minutes_text = match.group("minutes")
        if not hours_text and not minutes_text:
            continue
        hours = float(hours_text or 0.0)
        minutes = float(minutes_text or 0.0)
        return max(0.0, hours * 3600.0 + minutes * 60.0 + float(margin))
    return None


def parse_rate_limit_retry_delay(
    snapshot: str,
    *,
    now: Optional[datetime] = None,
    default_delay: float = DEFAULT_PERIOD,
    margin: float = DEFAULT_RATE_LIMIT_RETRY_MARGIN,
) -> float:
    """Return seconds to wait before retrying a visible CLI rate-limit reset."""
    clause = _RESET_CLAUSE_MARKER.search(snapshot or "")
    body = clause.group("body") if clause else (snapshot or "")
    match = _RESET_TIME_MARKER.search(body)
    if not match:
        relative_delay = _parse_relative_reset_delay(body, margin)
        if relative_delay is not None:
            return relative_delay
        return max(0.0, float(default_delay))
    tz_match = _RESET_TZ_MARKER.search(body)
    tz_name = (tz_match.group("tz") if tz_match else "").strip()
    tz = None
    if tz_name:
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = None
    current = now or datetime.now(tz)
    if tz is not None and current.tzinfo is None:
        current = current.replace(tzinfo=tz)
    elif tz is not None:
        current = current.astimezone(tz)
    hour_text = match.group("hour") or match.group("hour24")
    minute_text = match.group("minute") or match.group("minute24") or "0"
    hour = int(hour_text)
    minute = int(minute_text)
    ampm = (match.group("ampm") or "").replace(".", "").casefold()
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return max(0.0, float(default_delay))
    date_part = _parse_reset_date(body[: match.start()] + " " + body[match.end() :], current)
    weekday_part = _parse_reset_weekday(body[: match.start()] + " " + body[match.end() :], current)
    try:
        if date_part:
            year, month, day = date_part
            reset = current.replace(
                year=year,
                month=month,
                day=day,
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )
        elif weekday_part:
            reset = weekday_part.replace(hour=hour, minute=minute, second=0, microsecond=0)
        else:
            reset = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        return max(0.0, float(default_delay))
    if reset <= current:
        if date_part:
            reset += timedelta(days=365)
        elif weekday_part:
            reset += timedelta(days=7)
        else:
            reset += timedelta(days=1)
    return max(0.0, (reset - current).total_seconds() + float(margin))


def _menu_navigation_keys(snapshot: str, decision: MenuDecision) -> list[str]:
    if decision.target_number is None:
        return ["{DOWN}"] * decision.down_presses
    current = _highlighted_option_number(snapshot)
    if current is None:
        current = 1
    diff = decision.target_number - current
    if diff > 0:
        return ["{DOWN}"] * diff
    if diff < 0:
        return ["{UP}"] * (-diff)
    return []


@dataclass
class IdleWatchLoop:
    observer: Callable[[], str]
    injector: Callable[[str], None]
    press_keys: Optional[Callable[[str], None]] = None
    nudge: str = DEFAULT_NUDGE
    period: float = DEFAULT_PERIOD
    clock: Callable[[], float] = time.monotonic
    sleep_fn: Callable[[float], None] = time.sleep
    menu_detector: Optional[Callable[[str], Optional[MenuDecision]]] = None
    menu_timeout: float = DEFAULT_MENU_TIMEOUT
    menu_poll_period: float = DEFAULT_MENU_POLL_PERIOD
    menu_type_gap: float = 0.5  # pause between arrow-Enter and the override text
    plan_mode_prefix: str = DEFAULT_PLAN_MODE_PREFIX
    plan_mode_enter_keys: str = DEFAULT_PLAN_MODE_ENTER_KEYS
    prompt_clear_keys: str = DEFAULT_PROMPT_CLEAR_KEYS
    plan_mode_stuck_timeout: float = DEFAULT_PLAN_MODE_STUCK_TIMEOUT
    plan_mode_exit_keys: str = DEFAULT_PLAN_MODE_EXIT_KEYS
    prompt_idle_timeout: float = DEFAULT_PROMPT_IDLE_TIMEOUT
    rate_limit_retry_margin: float = DEFAULT_RATE_LIMIT_RETRY_MARGIN
    rate_limit_fallback_period: float = DEFAULT_RATE_LIMIT_FALLBACK_PERIOD
    initial_silence_age: float = 0.0
    provider: str = "codex"  # which classifier to use ("codex" | "claude")
    status_fn: Optional[Callable[[str], None]] = None
    baseline: Optional[str] = None
    nudge_count: int = 0
    menu_answer_count: int = 0
    plan_menu_answer_count: int = 0
    menu_first_seen: Optional[float] = None
    _menu_snapshot: Optional[str] = None
    _declined_plan_snapshot: Optional[str] = None
    plan_mode_first_seen: Optional[float] = None
    silence_start: Optional[float] = None
    last_event: str = "none"
    history: List[Tuple[float, str]] = field(default_factory=list)

    def _record(self, kind: str) -> None:
        self.last_event = kind
        self.history.append((self.clock(), kind))

    def _status(self, message: str) -> None:
        if self.status_fn is not None:
            self.status_fn(message)

    def _refresh_menu_tracking(self, snapshot: str) -> None:
        """Start or clear the menu-pending timer based on a fresh snapshot."""
        if self.menu_detector is None:
            return
        decision = self.menu_detector(snapshot)
        if decision is None:
            self.menu_first_seen = None
            self._menu_snapshot = None
            return
        signature = menu_snapshot_signature(snapshot, decision)
        if signature != self._menu_snapshot:
            self.menu_first_seen = self.clock()
            self._menu_snapshot = signature

    def _menu_answer_due(self) -> Optional[MenuDecision]:
        if self.menu_detector is None or self.menu_first_seen is None:
            return None
        decision = self.menu_detector(self.baseline or "")
        if decision is None:
            return None
        # Second-pass plan: accept immediately IF the plan content actually
        # changed since we declined the first one (i.e. Codex produced a
        # revised plan in response to our improvement request). If the same
        # declined plan re-appears, fall through to the normal timeout so
        # we can retry the decline — our first-pass may not have registered.
        if (
            decision.kind == "plan"
            and self.plan_menu_answer_count == 1
            and self._menu_snapshot is not None
            and self._menu_snapshot != self._declined_plan_snapshot
        ):
            return decision
        if (self.clock() - self.menu_first_seen) < self.menu_timeout:
            return None
        return decision

    def _same_effective_snapshot(self, current: str) -> bool:
        baseline = self.baseline
        if baseline is None or current == baseline:
            return baseline is not None
        if self.menu_detector is None:
            return False
        baseline_decision = self.menu_detector(baseline)
        current_decision = self.menu_detector(current)
        if baseline_decision is None or current_decision is None:
            return False
        return (
            menu_snapshot_signature(baseline, baseline_decision)
            == menu_snapshot_signature(current, current_decision)
        )

    def _send_keys(self, keys: str) -> None:
        """Send keystrokes like ``{DOWN}`` / ``{ENTER}`` via ``press_keys``
        if available, otherwise fall back to calling ``injector`` with the
        literal key string (useful for unit tests that track all outputs
        through a single sink)."""
        if self.press_keys is not None:
            self.press_keys(keys)
        else:
            self.injector(keys)

    def _wait_for_snapshot_change(
        self,
        previous_snapshot: str,
        *,
        timeout: float = 2.0,
        poll_period: float = 0.1,
    ) -> str:
        deadline = self.clock() + timeout
        latest = previous_snapshot
        while self.clock() < deadline:
            self.sleep_fn(poll_period)
            latest = self.observer()
            if latest != previous_snapshot:
                return latest
        return latest

    def _apply_menu_decision(self, decision: MenuDecision, snapshot: Optional[str] = None) -> None:
        current_snapshot = snapshot or (self.baseline or "")
        self._status(
            f"Answer question: {decision.kind}"
            + (f" -> {decision.answer_label}" if decision.answer_label else "")
        )
        if decision.kind == "plan":
            down_presses = 0            # "Yes" is already highlighted
            override = None
            self.plan_menu_answer_count = 0
            self._declined_plan_snapshot = None
            navigation = ["{DOWN}"] * down_presses
        else:
            override = decision.override_text
            navigation = _menu_navigation_keys(current_snapshot, decision)

        for key in navigation:
            self._send_keys(key)
        self._send_keys("{ENTER}")
        if override:
            latest_snapshot = self._wait_for_snapshot_change(current_snapshot)
            if latest_snapshot:
                self.baseline = latest_snapshot
            self.sleep_fn(self.menu_type_gap)
            self._status(f"Type override text: {override!r}")
            self.injector(override)
        self.menu_answer_count += 1
        self.menu_first_seen = None
        self._menu_snapshot = None

    def _recover_stuck_plan_mode(self, snapshot: str) -> None:
        latest_snapshot = snapshot
        if self.plan_mode_exit_keys:
            self._status("Switch out of Plan mode")
            for _ in range(3):
                self._send_keys(self.plan_mode_exit_keys)
                latest_snapshot = self._wait_for_snapshot_change(latest_snapshot)
                if latest_snapshot:
                    self.baseline = latest_snapshot
                if classify_terminal_state(latest_snapshot, self.menu_detector, self.provider) != "plan_mode":
                    break
                if self.menu_type_gap:
                    self.sleep_fn(self.menu_type_gap)
        if classify_terminal_state(latest_snapshot, self.menu_detector, self.provider) == "plan_mode":
            self.plan_mode_first_seen = self.clock()
            return
        if self.menu_type_gap:
            self.sleep_fn(self.menu_type_gap)
        prompt_text = active_prompt_text(latest_snapshot)
        if prompt_text and not _is_loop_owned_prompt_text(prompt_text, self.nudge) and self.prompt_clear_keys:
            self._status("Clear stale prompt text")
            self._send_keys(self.prompt_clear_keys)
            if self.menu_type_gap:
                self.sleep_fn(self.menu_type_gap)
        elif prompt_text and _is_loop_owned_prompt_text(prompt_text, self.nudge):
            self._status(f"Type {self.nudge!r} by submitting queued prompt")
            self._send_keys("{ENTER}")
            self.nudge_count += 1
            self.plan_mode_first_seen = None
            return
        self._status(f"Type {self.nudge!r}")
        self.injector(self.nudge)
        self.nudge_count += 1
        self.plan_mode_first_seen = None

    def _recover_rate_limit(self, snapshot: str) -> None:
        delay = parse_rate_limit_retry_delay(
            snapshot,
            default_delay=self.rate_limit_fallback_period,
            margin=self.rate_limit_retry_margin,
        )
        self._status(f"Rate limit visible; sleep {delay:.0f}s before retry")
        self.sleep_fn(delay)
        self._status(f"Type {self.nudge!r}")
        self.injector(self.nudge)
        self.nudge_count += 1

    def effective_poll_period(self) -> float:
        """Short poll cadence when a menu detector is wired up, else period.

        The menu auto-answer must fire within ~``menu_timeout`` s of a menu
        appearing even when ``period`` is 5 min — so we poll at the smaller
        cadence whenever ``menu_detector`` is active.
        """
        if self.menu_detector is not None:
            return min(self.period, self.menu_poll_period)
        return self.period

    def _looks_like_idle_prompt(self, snapshot: str) -> bool:
        text = current_prompt_region(snapshot)
        if not re.search(r"(?:^|\n)\s*›\s+\S", text):
            return False
        if re.search(r"(?:^|\n)\s*[•◦]\s+Working\b|esc to interrupt|Running\b", text, re.IGNORECASE):
            return False
        return True

    def _inject_nudge(self) -> None:
        prompt_text = active_prompt_text(self.observer())
        if prompt_text and _is_loop_owned_prompt_text(prompt_text, self.nudge):
            self._status(f"Type {self.nudge!r} by submitting queued prompt")
            self._send_keys("{ENTER}")
            self.nudge_count += 1
            return
        if prompt_text and self.prompt_clear_keys:
            self._status("Clear stale prompt text")
            self._send_keys(self.prompt_clear_keys)
        if self.plan_mode_enter_keys:
            self._status("Switch mode before continuing")
            self._send_keys(self.plan_mode_enter_keys)
            if self.menu_type_gap:
                self.sleep_fn(self.menu_type_gap)
        if self.plan_mode_prefix:
            self._status(f"Type plan command: {self.plan_mode_prefix!r}")
            self.injector(self.plan_mode_prefix)
            if self.menu_type_gap:
                self.sleep_fn(self.menu_type_gap)
        self._status(f"Type {self.nudge!r}")
        self.injector(self.nudge)
        self.nudge_count += 1

    def tick(self) -> str:
        """Run one sleep→observe→decide cycle and return the event kind."""
        first_observation = self.baseline is None
        if self.baseline is None:
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            self.silence_start = self.clock() - max(0.0, float(self.initial_silence_age or 0.0))
            self._record("baseline")

        initial_check_age = max(0.0, float(self.initial_silence_age or 0.0))
        initial_check_threshold = min(
            self.effective_poll_period(),
            max(0.0, float(self.prompt_idle_timeout or 0.0)),
        )
        if first_observation and initial_check_age >= initial_check_threshold:
            current = self.baseline
        else:
            self.sleep_fn(self.effective_poll_period())
            current = self.observer()
        terminal_state = classify_terminal_state(current, self.menu_detector, self.provider)
        if terminal_state == "rate_limited":
            self._recover_rate_limit(current)
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            self.silence_start = self.clock()
            self._record("rate_limit_wait")
            return "rate_limit_wait"
        if terminal_state == "interrupted":
            self._inject_nudge()
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            self.silence_start = self.clock()
            self._record("interrupted_recovered")
            return "interrupted_recovered"
        if terminal_state == "plan_mode":
            if self.plan_mode_first_seen is None:
                self.plan_mode_first_seen = self.clock()
            if (self.clock() - self.plan_mode_first_seen) >= self.plan_mode_stuck_timeout:
                self._recover_stuck_plan_mode(current)
                self.baseline = self.observer()
                self._refresh_menu_tracking(self.baseline)
                self.silence_start = self.clock()
                self._record("plan_mode_recovered")
                return "plan_mode_recovered"
            self.baseline = current
            self._refresh_menu_tracking(current)
            self._record("plan_mode_wait")
            return "plan_mode_wait"
        if not self._same_effective_snapshot(current):
            self.baseline = current
            self._refresh_menu_tracking(current)
            self.plan_mode_first_seen = None
            self.silence_start = self.clock()
            self._record("changed")
            return "changed"

        if terminal_state == "no_codex":
            self.baseline = current
            self._refresh_menu_tracking(current)
            self.plan_mode_first_seen = None
            self.silence_start = self.clock()
            self._record("no_codex_wait")
            return "no_codex_wait"
        if terminal_state == "resume_picker":
            self.baseline = current
            self._refresh_menu_tracking(current)
            self.plan_mode_first_seen = None
            self.silence_start = self.clock()
            self._record("resume_picker_wait")
            return "resume_picker_wait"
        self.plan_mode_first_seen = None

        decision = self._menu_answer_due()
        if decision is not None:
            self._apply_menu_decision(decision, self.baseline or current)
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            self.silence_start = self.clock()
            self._record("menu_answered")
            return "menu_answered"

        if self.menu_first_seen is not None:
            # Menu still pending, wait before nudging (the nudge would
            # pollute a prompt Codex is showing to the user).
            self._record("menu_waiting")
            return "menu_waiting"

        # No menu. An unchanged ready prompt is a stronger idle signal than
        # generic silence, so do not wait the full production period before
        # continuing a resumed session that has returned to input.
        if self.silence_start is None:
            self.silence_start = self.clock()
        silence_duration = self.clock() - self.silence_start
        idle_prompt_timeout = min(self.period, max(0.0, self.prompt_idle_timeout))
        if self._looks_like_idle_prompt(current) and silence_duration >= idle_prompt_timeout:
            self._inject_nudge()
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            self.silence_start = self.clock()
            self._record("prompt_idle_injected")
            return "prompt_idle_injected"
        if silence_duration < self.period:
            self._record("silent_wait")
            return "silent_wait"

        self._inject_nudge()
        # Refresh the baseline so our own typing does not register as new
        # output on the next tick.
        self.baseline = self.observer()
        self._refresh_menu_tracking(self.baseline)
        self.silence_start = self.clock()
        self._record("injected")
        return "injected"

    def run(
        self,
        max_ticks: Optional[int] = None,
        max_seconds: Optional[float] = None,
        stop_fn: Optional[Callable[[], bool]] = None,
    ) -> int:
        """Drive ticks until one of the bounds fires.

        Stops when any of these becomes true:
          - ``max_ticks`` ticks have executed,
          - ``max_seconds`` of simulated time has elapsed since start, or
          - ``stop_fn()`` returns True.

        With ``max_seconds`` we refuse to *start* a tick whose period would
        exceed the remaining budget (plus a 0.1 s tolerance for wall-clock
        drift), so a 5 s test budget with a 2 s period fits exactly two ticks.
        """
        sleep_guard = SystemSleepGuard(clock=self.clock, status_fn=self.status_fn)
        with sleep_guard:
            start = self.clock()
            executed = 0
            while True:
                if max_ticks is not None and executed >= max_ticks:
                    return executed
                if stop_fn is not None and stop_fn():
                    return executed
                if max_seconds is not None:
                    elapsed = self.clock() - start
                    if elapsed >= max_seconds:
                        return executed
                    if elapsed + self.effective_poll_period() > max_seconds + 0.1:
                        return executed
                sleep_guard.refresh()
                self.tick()
                executed += 1


class SystemSleepGuard:
    """Prevent Windows idle system sleep while the loop is running.

    This intentionally omits ES_DISPLAY_REQUIRED so the screen may still turn
    off. Lid-close sleep is controlled by Windows power policy and is not
    overridden by SetThreadExecutionState.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        status_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.clock = clock
        self.status_fn = status_fn
        self.active = False
        self.last_status_at: Optional[float] = None
        self.last_refresh_at: Optional[float] = None

    def __enter__(self) -> "SystemSleepGuard":
        self.refresh(force=True)
        return self

    def refresh(self, *, force: bool = False) -> None:
        if os.name != "nt":
            return
        now = self.clock()
        refresh_due = force or self.last_refresh_at is None or (now - self.last_refresh_at) >= SLEEP_GUARD_STATUS_PERIOD
        if not refresh_due:
            return
        should_report = force or self.last_status_at is None or (now - self.last_status_at) >= SLEEP_GUARD_STATUS_PERIOD
        try:
            result = ctypes.windll.kernel32.SetThreadExecutionState(  # type: ignore[attr-defined]
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED
            )
        except Exception:
            return
        self.active = bool(result)
        if self.active:
            self.last_refresh_at = now
        if self.active and should_report and self.status_fn is not None:
            self.status_fn("Prevent system sleep while loop is running")
            self.last_status_at = now

    def __exit__(self, exc_type, exc, tb) -> None:
        if not self.active or os.name != "nt":
            return
        try:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)  # type: ignore[attr-defined]
        except Exception:
            pass


def resolve_period(cli_period: float) -> float:
    """Clamp ``--period`` when running under the Team App watchdog.

    When ``WIZARD_TEAM_APP_MANAGED=1``, the Team App's stall-recovery thread
    will kill Codex after ``kStalledRunRecoveryIdleMs = 120 s``. We cap at
    ``TEAM_APP_MAX_PERIOD = 90 s`` so the nudge always fires first.
    """
    if os.environ.get("WIZARD_TEAM_APP_MANAGED") == "1":
        return min(cli_period, TEAM_APP_MAX_PERIOD)
    return cli_period


def split_loop_modifier_args(argv: Sequence[str]) -> tuple[bool, list[str], list[str]]:
    """Split wrapper argv into loop-control args and child Codex args.

    ``loop`` can appear before or after the child command. Recognized loop
    flags are peeled off into ``loop_args``; everything else is treated as
    the child Codex argv. Example:

    - ``["loop", "resume"]`` -> ``(["resume"], [])``
    - ``["resume", "loop", "--period", "60"]`` -> child ``["resume"]``,
      loop ``["--period", "60"]``
    """
    loop_present = False
    loop_args: list[str] = []
    child_args: list[str] = []
    index = 0
    items = list(argv)
    while index < len(items):
        token = items[index]
        if token == "loop":
            loop_present = True
            index += 1
            continue
        arity = _LOOP_OPTION_ARITY.get(token)
        if arity is None:
            child_args.append(token)
            index += 1
            continue
        loop_args.append(token)
        if arity:
            if index + arity >= len(items):
                raise SystemExit(f"{token} requires a value")
            loop_args.extend(items[index + 1 : index + 1 + arity])
        index += 1 + arity
    return loop_present, loop_args, child_args


def _loop_has_flag(args: Sequence[str], flag: str) -> bool:
    return any(token == flag for token in args)


def _loop_option_value(args: Sequence[str], flag: str) -> Optional[str]:
    items = list(args)
    for index, token in enumerate(items):
        if token == flag and index + 1 < len(items):
            return items[index + 1]
    return None


def loop_wants_direct_cli(loop_args: Sequence[str]) -> bool:
    if _loop_has_flag(loop_args, "--help") or _loop_has_flag(loop_args, "-h"):
        return True
    if (
        _loop_has_flag(loop_args, "--window")
        or _loop_has_flag(loop_args, "--hwnd")
        or _loop_has_flag(loop_args, "--session-id")
    ):
        return True
    return _loop_option_value(loop_args, "--mode") is not None


def _loop_has_attach_target(loop_args: Sequence[str]) -> bool:
    return (
        _loop_has_flag(loop_args, "--window")
        or _loop_has_flag(loop_args, "--hwnd")
        or _loop_has_flag(loop_args, "--session-id")
    )


def _loop_args_with_default_attach_mode(loop_args: Sequence[str]) -> list[str]:
    normalized = list(loop_args)
    if _loop_has_attach_target(normalized) and _loop_option_value(normalized, "--mode") is None:
        normalized = ["--mode", "dab", *normalized]
    return normalized


def _child_has_cli_option(args: Sequence[str], short_name: str, long_name: str) -> bool:
    for item in args:
        if item in {short_name, long_name}:
            return True
        if item.startswith(long_name + "="):
            return True
    return False


def _child_has_any_cli_option(args: Sequence[str], *names: str) -> bool:
    long_names = {name for name in names if name.startswith("--")}
    for item in args:
        if item in set(names):
            return True
        if any(item.startswith(long_name + "=") for long_name in long_names):
            return True
    return False


def _normalize_claude_child_args(child_args: Sequence[str]) -> list[str]:
    normalized = list(child_args)
    for index, item in enumerate(normalized):
        if item == "resume":
            normalized[index] = "--resume"
            break
        if item == "continue":
            normalized[index] = "--continue"
            break
    return normalized


def _child_args_with_loop_defaults(child_args: Sequence[str], *, provider: str = "codex") -> list[str]:
    normalized = list(child_args)
    if str(provider).casefold() == "claude":
        normalized = _normalize_claude_child_args(normalized)
        if not _child_has_any_cli_option(
            normalized,
            "--dangerously-skip-permissions",
            "--permission-mode",
            "--permissions",
        ):
            normalized = ["--dangerously-skip-permissions", *normalized]
        return normalized
    if not _child_has_cli_option(normalized, "-s", "--sandbox"):
        normalized = ["--sandbox", "danger-full-access", *normalized]
    if not _child_has_cli_option(normalized, "-a", "--ask-for-approval"):
        normalized = ["--ask-for-approval", "never", *normalized]
    return normalized


def _resume_target_from_child_args(child_args: Sequence[str]) -> str:
    args = [str(item) for item in child_args]
    for index, token in enumerate(args):
        if token != "resume" or index + 1 >= len(args):
            continue
        target = args[index + 1]
        if target == "loop" or target.startswith("--") or target.startswith("codex-"):
            return ""
        return target
    return ""


def _terminate_process_tree(pid: int, *, session_id: str) -> bool:
    if pid <= 0 or not session_id:
        return False
    if os.name == "nt":
        quoted_session = "'" + session_id.replace("'", "''") + "'"
        script = r"""
$PidValue = __PID__
$SessionId = __SESSION__
$root = Get-CimInstance Win32_Process -Filter "ProcessId=$PidValue" -ErrorAction SilentlyContinue
if (-not $root -or ($root.CommandLine -notlike "*$SessionId*")) { exit 3 }
$pending = New-Object System.Collections.Generic.Queue[int]
$pending.Enqueue($PidValue)
$targets = New-Object System.Collections.Generic.HashSet[int]
while ($pending.Count -gt 0 -and $targets.Count -lt 64) {
    $current = [int]$pending.Dequeue()
    if (-not $targets.Add($current)) { continue }
    foreach ($child in Get-CimInstance Win32_Process -Filter "ParentProcessId=$current" -ErrorAction SilentlyContinue) {
        $pending.Enqueue([int]$child.ProcessId)
    }
}
foreach ($target in ($targets | Sort-Object -Descending)) {
    $proc = Get-Process -Id $target -ErrorAction SilentlyContinue
    if ($proc) { Stop-Process -Id $target -Force -ErrorAction SilentlyContinue }
}
""".replace("__PID__", str(int(pid))).replace("__SESSION__", quoted_session)
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=15,
        )
        return proc.returncode == 0
    try:
        os.kill(pid, 15)
    except OSError:
        return False
    return True


def supersede_duplicate_managed_loops(
    *,
    current_session_id: str,
    child_args: Sequence[str],
    terminate_process_tree: Callable[..., bool] = _terminate_process_tree,
) -> list[str]:
    resume_target = _resume_target_from_child_args(child_args)
    if not resume_target:
        return []
    superseded: list[str] = []
    for item in managed_terminal.list_sessions("codex"):
        other_id = str(item.get("session_id") or "")
        if not other_id or other_id == current_session_id:
            continue
        if str(item.get("state") or "") == "superseded":
            continue
        if _resume_target_from_child_args(item.get("child_args") or []) != resume_target:
            continue
        pid = int(item.get("process_pid") or 0)
        if terminate_process_tree(pid, session_id=other_id):
            managed_terminal.update_session(
                other_id,
                state="superseded",
                superseded_by=current_session_id,
                superseded_at=time.time(),
            )
            superseded.append(other_id)
    return superseded


def _powershell_single_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _codex_home() -> Path:
    explicit = os.environ.get("CODEX_HOME")
    if explicit:
        return Path(explicit).expanduser()
    return (Path.home() / ".codex").expanduser()


def codex_config_path() -> Path:
    return _codex_home() / "config.toml"


def codex_history_path() -> Path:
    return _codex_home() / "history.jsonl"


def detect_active_codex_session_id(
    *, history_path: Optional[Path] = None, allow_history_fallback: bool = True
) -> str:
    for env_name in (
        "CODEX_THREAD_ID",
        "CODEX_SESSION_ID",
        "WIZARD_ACTIVE_CODEX_SESSION_ID",
        "WIZARD_CODEX_SESSION_ID",
    ):
        value = str(os.environ.get(env_name) or "").strip()
        if value:
            return value

    if not allow_history_fallback:
        return ""

    path = history_path or codex_history_path()
    if not path.is_file():
        return ""
    last_id = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw in handle:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                session_id = str(payload.get("session_id") or "").strip()
                if session_id:
                    last_id = session_id
    except OSError:
        return ""
    return last_id


def _normalize_windows_project_key(path: str) -> str:
    normalized = os.path.abspath(path).replace("/", "\\")
    if os.name == "nt" and not normalized.startswith("\\\\?\\"):
        normalized = "\\\\?\\" + normalized
    return normalized


def ensure_project_trust(project_path: str, *, config_path: Optional[Path] = None) -> bool:
    target = _normalize_windows_project_key(project_path)
    path = config_path or codex_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        original = path.read_text(encoding="utf-8")
    else:
        original = ""

    header = f"[projects.'{target}']"
    lines = original.splitlines()
    start = next((idx for idx, line in enumerate(lines) if line.strip() == header), None)
    changed = False
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend([header, 'trust_level = "trusted"'])
        changed = True
    else:
        end = len(lines)
        for idx in range(start + 1, len(lines)):
            if lines[idx].startswith("[") and lines[idx].endswith("]"):
                end = idx
                break
        trust_line_index = None
        for idx in range(start + 1, end):
            if lines[idx].strip().startswith("trust_level"):
                trust_line_index = idx
                break
        if trust_line_index is None:
            lines.insert(end, 'trust_level = "trusted"')
            changed = True
        elif lines[trust_line_index].strip() != 'trust_level = "trusted"':
            lines[trust_line_index] = 'trust_level = "trusted"'
            changed = True

    if changed:
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return changed


def _build_pwsh_launch_script(
    command_name: str,
    child_args: Sequence[str],
    title: str,
    *,
    session_id: str = "",
    provider: str = "codex",
) -> str:
    quoted_args = ", ".join(_powershell_single_quote(arg) for arg in child_args)
    if quoted_args:
        invoke = f"& {command_name} @({quoted_args})"
    else:
        invoke = f"& {command_name}"
    bootstrap = [
        f"$Host.UI.RawUI.WindowTitle = {_powershell_single_quote(title)}",
    ]
    if session_id:
        bootstrap.append(
            f"$env:WIZARD_MANAGED_TERMINAL_SESSION_ID = {_powershell_single_quote(session_id)}"
        )
        bootstrap.append(
            f"$env:WIZARD_MANAGED_TERMINAL_PROVIDER = {_powershell_single_quote(provider)}"
        )
    bootstrap.append(invoke)
    bootstrap.append("exit 0")
    return "; ".join(bootstrap)


def _powershell_encoded_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _default_wizard_pwsh_exe() -> str:
    explicit = os.environ.get("WIZARD_PWSH_EXE", "").strip()
    if explicit:
        return explicit
    userprofile = os.environ.get("USERPROFILE", "")
    if userprofile:
        candidate = Path(userprofile) / "bin" / "pwsh.exe"
        if candidate.is_file():
            return str(candidate)
    return "pwsh"


def _pwsh_command_with_control_env(pwsh_exe: str, launch_script: str) -> list[str]:
    return [pwsh_exe, "-NoLogo", "-EncodedCommand", _powershell_encoded_command(launch_script)]


def _cmd_env_wrapper(command: Sequence[str]) -> list[str]:
    command_text = subprocess.list2cmdline(list(command))
    return ["cmd.exe", "/d", "/c", f"set WIZARD_PWSH_CONTROL=1&& {command_text}"]


def _loop_title_prefix(provider: str = "codex") -> str:
    return "Claude Loop" if str(provider).casefold() == "claude" else DEFAULT_LAUNCH_TITLE_PREFIX


def _default_window_title(provider: str = "codex") -> str:
    return f"{_loop_title_prefix(provider)} {os.getpid()}-{int(time.time() * 1000)}"


def _provider_from_loop_args(loop_args: Sequence[str], command_name: str) -> str:
    for index, arg in enumerate(loop_args):
        if arg == "--provider" and index + 1 < len(loop_args):
            return str(loop_args[index + 1]).casefold()
    if Path(str(command_name)).name.casefold().startswith("claude"):
        return "claude"
    return "codex"


def _permissions_bootstrap_detector(snapshot: str) -> Optional[MenuDecision]:
    decision = default_menu_detector(snapshot)
    if decision is None:
        return None
    if decision.kind in {"trust", "sandbox_setup", "permission", "permissions_profile"}:
        return decision
    return None


def _launch_pwsh_for_loop(
    child_args: Sequence[str],
    *,
    env: Optional[dict[str, str]] = None,
    command_name: str = DEFAULT_LAUNCH_COMMAND,
    provider: str = "codex",
    title: Optional[str] = None,
    visible_terminal: bool = False,
    popen_factory: Optional[Callable[..., subprocess.Popen]] = None,
) -> dict[str, object]:
    provider = str(provider or "codex").casefold()
    launch_title = title or _default_window_title(provider)
    session = managed_terminal.create_session(
        provider=provider,
        command_name=command_name,
        child_args=list(child_args),
        cwd=os.getcwd(),
        window_title=launch_title,
        transport="dab-background-first",
        capabilities=["read_text", "write_input", "send_keys", f"semantic_{provider}"],
        semantic_adapter=provider,
    )
    launch_script = _build_pwsh_launch_script(
        command_name,
        child_args,
        launch_title,
        session_id=str(session["session_id"]),
        provider=provider,
    )
    launcher = popen_factory or subprocess.Popen
    launch_env = dict(os.environ)
    if env:
        launch_env.update(env)
    if os.name == "nt":
        launch_env.setdefault("WIZARD_PWSH_CONTROL", "1")
    popen_kwargs = {"env": launch_env}
    pwsh_exe = _default_wizard_pwsh_exe()
    if os.name == "nt" and visible_terminal:
        if hasattr(subprocess, "CREATE_NEW_CONSOLE"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        command = _pwsh_command_with_control_env(pwsh_exe, launch_script)
    else:
        if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_CONSOLE"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        command = _pwsh_command_with_control_env(pwsh_exe, launch_script) if os.name == "nt" else [pwsh_exe, "-NoLogo", "-Command", launch_script]
        if os.name == "nt":
            conhost = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "system32" / "conhost.exe"
            if conhost.is_file():
                command = _cmd_env_wrapper(command)
                command = [str(conhost), *command]
                popen_kwargs.pop("creationflags", None)
    proc = launcher(command, **popen_kwargs)
    updated = managed_terminal.update_session(
        str(session["session_id"]),
        process_pid=int(getattr(proc, "pid", 0) or 0),
        state="launch_requested",
    )
    if isinstance(updated, dict):
        merged = dict(session)
        merged.update(updated)
        return merged
    return session


def wait_for_window_hwnd(
    title: str,
    *,
    timeout: float = DEFAULT_LAUNCH_WAIT_TIMEOUT,
    poll_interval: float = 0.5,
    find_window: Optional[Callable[[str], dict]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    finder = find_window
    if finder is None:
        from ai_wrappers._dab_bridge import dab_find_window

        finder = dab_find_window

    title_regex = "^" + re.escape(title) + "$"
    deadline = clock() + timeout
    while True:
        result = finder(title_regex)
        hwnd = result.get("hwnd")
        if hwnd is None:
            matches = result.get("matches") or []
            if matches:
                hwnd = matches[0].get("hwnd")
        if hwnd is not None:
            return int(hwnd)
        if clock() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for PowerShell window {title!r}: {result!r}"
            )
        sleep_fn(poll_interval)


def _apply_bootstrap_menu_decision(
    snapshot: str,
    decision: MenuDecision,
    *,
    injector: Callable[[str], None],
    press_keys: Optional[Callable[[str], None]],
    sleep_fn: Callable[[float], None],
    menu_type_gap: float = 0.5,
) -> None:
    def send_keys(keys: str) -> None:
        if press_keys is not None:
            press_keys(keys)
        else:
            injector(keys)

    for key in _menu_navigation_keys(snapshot, decision):
        send_keys(key)
    send_keys("{ENTER}")
    if decision.override_text:
        sleep_fn(menu_type_gap)
        injector(decision.override_text)


def bootstrap_permissions_session(
    observer: Callable[[], str],
    injector: Callable[[str], None],
    *,
    press_keys: Optional[Callable[[str], None]] = None,
    detector: Callable[[str], Optional[MenuDecision]] = _permissions_bootstrap_detector,
    timeout: float = DEFAULT_BOOTSTRAP_WAIT_TIMEOUT,
    poll_period: float = DEFAULT_BOOTSTRAP_POLL_PERIOD,
    command: str = DEFAULT_PERMISSIONS_BOOTSTRAP,
    clock: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    injector(command)
    deadline = clock() + timeout
    while True:
        snapshot = observer()
        decision = detector(snapshot)
        if decision is not None:
            _apply_bootstrap_menu_decision(
                snapshot,
                decision,
                injector=injector,
                press_keys=press_keys,
                sleep_fn=sleep_fn,
            )
            return True
        if clock() >= deadline:
            return False
        sleep_fn(poll_period)


def bootstrap_loop_session(
    observer: Callable[[], str],
    injector: Callable[[str], None],
    *,
    press_keys: Optional[Callable[[str], None]] = None,
    detector: Callable[[str], Optional[MenuDecision]] = _permissions_bootstrap_detector,
    timeout: float = DEFAULT_BOOTSTRAP_WAIT_TIMEOUT,
    poll_period: float = DEFAULT_BOOTSTRAP_POLL_PERIOD,
    permissions_command: str = DEFAULT_PERMISSIONS_BOOTSTRAP,
    prompt_clear_keys: str = DEFAULT_PROMPT_CLEAR_KEYS,
    clock: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    deadline = clock() + timeout
    permissions_requested = False
    while True:
        snapshot = observer()
        decision = detector(snapshot)
        if decision is not None:
            _apply_bootstrap_menu_decision(
                snapshot,
                decision,
                injector=injector,
                press_keys=press_keys,
                sleep_fn=sleep_fn,
            )
            if decision.kind == "permissions_profile":
                return True
            sleep_fn(poll_period)
            continue
        if not permissions_requested:
            permissions_requested = True
            return True
        if clock() >= deadline:
            return False
        sleep_fn(poll_period)


def wait_for_codex_session_ready(
    observer: Callable[[], str],
    *,
    timeout: float = DEFAULT_BOOTSTRAP_WAIT_TIMEOUT,
    poll_period: float = DEFAULT_BOOTSTRAP_POLL_PERIOD,
    clock: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    deadline = clock() + timeout
    while True:
        snapshot = observer()
        if snapshot.strip():
            if _CODEX_READY_MARKER.search(snapshot):
                return True
            if not _PLAIN_POWERSHELL_PROMPT.search(snapshot):
                return True
        if clock() >= deadline:
            return False
        sleep_fn(poll_period)


def classify_terminal_state(
    snapshot: str,
    menu_detector: Optional[Callable[[str], Optional[MenuDecision]]] = None,
    provider: str = "codex",
) -> str:
    """Map provider-specific prompt classification onto the loop's state machine.

    The loop uses unified state names ("codex", "no_codex", "plan_mode",
    "question", "resume_picker"). For Claude provider we translate:
    claude_ready → "codex" (i.e. ready for nudge), no_claude → "no_codex",
    claude permission/trust prompts → "question".
    """
    normalized = (provider or "codex").strip().lower()
    if normalized == "claude":
        state = classify_claude_terminal_state(snapshot)
        if state in {"trust_prompt", "permissions_prompt", "approval_prompt", "generic_question"}:
            return "question"
        if state == "no_claude":
            return "no_codex"
        if state == "plan_mode":
            return "plan_mode"
        if state == "rate_limited":
            return "rate_limited"
        # claude_ready or any other recognized "ready" state
        if menu_detector is not None and menu_detector(snapshot) is not None:
            return "question"
        return "codex"
    state = classify_codex_terminal_state(snapshot)
    if state == "resume_picker":
        return "resume_picker"
    if state in {"sandbox_setup", "trust_prompt", "permissions_prompt", "plan_prompt", "generic_question"}:
        return "question"
    if state == "interrupted":
        return "interrupted"
    if state == "plan_mode":
        return "plan_mode"
    if state == "rate_limited":
        return "rate_limited"
    if state == "no_codex":
        return "no_codex"
    if menu_detector is not None and menu_detector(snapshot) is not None:
        return "question"
    return "codex"


def run_wrapper_loop(
    loop_args: Sequence[str],
    *,
    child_args: Sequence[str],
    env: Optional[dict[str, str]] = None,
    command_name: str = DEFAULT_LAUNCH_COMMAND,
    popen_factory: Optional[Callable[..., subprocess.Popen]] = None,
    find_window: Optional[Callable[[str], dict]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Run loop either in direct attach mode or by launching a fresh pwsh.

    Wrapper-level ``codex loop`` defaults to launch-and-attach unless the
    caller explicitly supplied direct CLI targeting args like ``--window``,
    ``--hwnd``, ``--mode``, or ``--help``.
    """
    normalized_loop_args = [
        arg for arg in loop_args
        if arg != "--allow-focus-fallback"
    ]
    normalized_child_args = list(child_args)
    if loop_wants_direct_cli(normalized_loop_args):
        if normalized_child_args:
            print(
                "loop child commands cannot be combined with explicit attach/help args",
                file=sys.stderr,
            )
            return 2
        return run_cli(_loop_args_with_default_attach_mode(normalized_loop_args))

    provider = _provider_from_loop_args(normalized_loop_args, command_name)
    if provider == "codex":
        ensure_project_trust(os.getcwd())
    normalized_child_args = _child_args_with_loop_defaults(normalized_child_args, provider=provider)

    session = _launch_pwsh_for_loop(
        normalized_child_args,
        env=env,
        command_name=command_name,
        provider=provider,
        visible_terminal=provider == "claude",
        popen_factory=popen_factory,
    )
    title = str(session["window_title"])
    hwnd = wait_for_window_hwnd(
        title,
        find_window=find_window,
        sleep_fn=sleep_fn,
        clock=clock,
    )
    managed_terminal.update_session(
        str(session["session_id"]),
        hwnd=int(hwnd),
        window_title=title,
        state="attached",
    )
    supersede_duplicate_managed_loops(
        current_session_id=str(session["session_id"]),
        child_args=normalized_child_args,
    )
    skip_bootstrap = _loop_has_flag(normalized_loop_args, "--no-bootstrap")
    bootstrap_observer, bootstrap_injector, bootstrap_press_keys = _build_dab_triple(
        None,
        hwnd,
        session_id=str(session["session_id"]),
        allow_focus_fallback=False,
    )
    if skip_bootstrap:
        managed_terminal.update_session(
            str(session["session_id"]),
            state="agent_ready_no_bootstrap",
        )
    elif wait_for_codex_session_ready(
        bootstrap_observer,
        clock=clock,
        sleep_fn=sleep_fn,
    ):
        bootstrapped = bootstrap_loop_session(
            bootstrap_observer,
            bootstrap_injector,
            press_keys=bootstrap_press_keys,
            clock=clock,
            sleep_fn=sleep_fn,
        )
        managed_terminal.update_session(
            str(session["session_id"]),
            state="bootstrapped" if bootstrapped else "codex_ready",
        )
    else:
        managed_terminal.update_session(str(session["session_id"]), state="waiting_for_codex")
    attach_args = [
        *normalized_loop_args,
        "--initial-nudge",
        "--mode",
        "dab",
        "--hwnd",
        str(hwnd),
        "--session-id",
        str(session["session_id"]),
    ]
    return run_cli(attach_args)


def _build_arg_parser(prog: str = "loop") -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=prog,
        description="Idle watch loop — nudge a stalled terminal with periodic text.",
    )
    p.add_argument("--period", type=float, default=DEFAULT_PERIOD,
                   help=f"Seconds between checks (default {int(DEFAULT_PERIOD)} "
                        f"= 5 min). Typical test values: "
                        f"{', '.join(str(int(v)) for v in TEST_PERIODS)} s.")
    p.add_argument("--text", type=str, default=DEFAULT_NUDGE,
                   help=f"Text to type when idle (default {DEFAULT_NUDGE!r}).")
    p.add_argument("--window", type=str, default=None,
                   help="Target window title regex (required for --mode dab "
                        "unless --hwnd is given).")
    p.add_argument("--hwnd", type=int, default=None,
                   help="Target window handle, bypasses --window lookup.")
    p.add_argument("--session-id", type=str, default=None,
                   help="Managed terminal session id, bypasses title lookup when known.")
    p.add_argument("--mode", choices=("dummy", "dab"), default="dummy",
                   help="dummy = fake observer/injector. dab = DAB against --window.")
    p.add_argument("--max-ticks", type=int, default=None,
                   help="Stop after this many ticks (for bounded test runs).")
    p.add_argument("--flip-after", type=int, default=0,
                   help="[dummy mode] Flip the observer's snapshot once after N ticks.")
    p.add_argument("--menu-timeout", type=float, default=DEFAULT_MENU_TIMEOUT,
                   help=f"Seconds a detected menu must sit unchanged before "
                        f"we auto-answer it (default {DEFAULT_MENU_TIMEOUT}).")
    p.add_argument("--menu-poll-period", type=float, default=DEFAULT_MENU_POLL_PERIOD,
                   help=f"Poll cadence used while menu detection is active "
                        f"(default {DEFAULT_MENU_POLL_PERIOD}).")
    p.add_argument("--no-menu-detect", action="store_true",
                   help="Disable the plan/generic menu auto-answerer.")
    p.add_argument("--menu-dummy", type=str, default=None,
                   help="[dummy mode] Simulate a menu by making the observer "
                        "return this string after --flip-after calls.")
    p.add_argument("--max-seconds", type=float, default=None,
                   help="Stop after this many wall-clock seconds (for the "
                        "2/5/10/30 s manual matrix).")
    p.add_argument("--plan-mode-prefix", type=str, default=DEFAULT_PLAN_MODE_PREFIX,
                   help="Slash-command typed before each silence nudge to "
                        "switch Codex into plan mode. Empty by default; "
                        "pass '/plan' to opt in.")
    p.add_argument("--plan-mode-enter-keys", type=str, default=DEFAULT_PLAN_MODE_ENTER_KEYS,
                   help="Keys pressed before each silence nudge to enter plan mode. "
                        "Empty by default; use shift+{TAB} for Claude/Codex plan toggles.")
    p.add_argument("--prompt-clear-keys", type=str, default=DEFAULT_PROMPT_CLEAR_KEYS,
                   help=f"Keys pressed before loop-typed prompt text to clear "
                        f"stale input (default {DEFAULT_PROMPT_CLEAR_KEYS!r}). "
                        "Pass an empty string to disable.")
    p.add_argument("--no-plan-mode-switch", action="store_true",
                   help="Shortcut for --plan-mode-prefix ''.")
    p.add_argument("--initial-nudge", action="store_true",
                   help="Immediately send the nudge once an attached session is ready.")
    p.add_argument("--prompt-idle-timeout", type=float, default=DEFAULT_PROMPT_IDLE_TIMEOUT,
                   help=f"Seconds an unchanged ready prompt may sit before a fast nudge "
                        f"(default {int(DEFAULT_PROMPT_IDLE_TIMEOUT)}).")
    p.add_argument("--rate-limit-retry-margin", type=float, default=DEFAULT_RATE_LIMIT_RETRY_MARGIN,
                   help=f"Extra seconds to wait after a parsed rate-limit reset time "
                        f"(default {int(DEFAULT_RATE_LIMIT_RETRY_MARGIN)}).")
    p.add_argument("--rate-limit-fallback-period", type=float, default=DEFAULT_RATE_LIMIT_FALLBACK_PERIOD,
                   help=f"Seconds to wait before retrying a rate-limit message whose "
                        f"reset time cannot be parsed (default {int(DEFAULT_RATE_LIMIT_FALLBACK_PERIOD)}).")
    p.add_argument("--no-bootstrap", action="store_true",
                   help="Skip the Codex-flavoured permissions bootstrap "
                        "(/permissions + 'Full' selection). Use when the agent "
                        "is Claude (or any non-Codex CLI) launched with "
                        "permissions already configured externally — e.g. "
                        "Claude with --dangerously-skip-permissions.")
    p.add_argument("--provider", type=str, default="codex",
                   choices=("codex", "claude", "gemini"),
                   help="Which prompt-classifier to use. 'codex' (default) "
                        "looks for Codex-shaped prompts; 'claude' looks for "
                        "Claude Code prompts; 'gemini' looks for Gemini CLI. "
                        "Plain pwsh (no agent) will be classified as 'no_codex' "
                        "and the loop will skip nudges, regardless of provider.")
    return p


def _build_dummy_pair(flip_after: int, flip_to: Optional[str] = None):
    """Return an (observer, injector) pair for --mode dummy.

    Tracks tick count via a shared counter incremented by the observer.
    When ``flip_after > 0``, the observer starts returning ``flip_to`` (or
    ``"CODEX-RESPONDED"`` if not supplied) once it has been called
    ``flip_after`` or more times, which triggers a single ladder reset — or,
    when ``flip_to`` is a menu snippet, a menu-detection round.
    """
    state = {"calls": 0}
    replacement = flip_to or "CODEX-RESPONDED"

    def observer() -> str:
        state["calls"] += 1
        if flip_after and state["calls"] >= flip_after:
            return replacement
        return "SILENT"

    def injector(text: str) -> None:
        sys.stderr.write(f"[INJECT @ calls={state['calls']}] {text}\n")
        sys.stderr.flush()

    return observer, injector


def _build_dab_triple(
    window_regex: Optional[str],
    hwnd: Optional[int] = None,
    *,
    session_id: Optional[str] = None,
    allow_focus_fallback: bool = False,
):
    """Return an (observer, injector, press_keys) triple for --mode dab.

    Imported lazily so that unit tests and --mode dummy do not require DAB.
    Pass ``hwnd`` to bypass the title-regex lookup.
    """
    from ai_wrappers._dab_bridge import (
        build_dab_observer,
        build_dab_injector,
        build_dab_press_keys,
        terminal_read_text,
    )

    resolved = int(hwnd) if hwnd is not None else _resolve_window(window_regex or "", session_id=session_id)
    if session_id:
        def observer() -> str:
            result = terminal_read_text(session_id=str(session_id))
            if result.get("status") == "ok":
                return str(result.get("text") or "")
            return build_dab_observer(resolved)()
    else:
        observer = build_dab_observer(resolved)
    return (
        observer,
        build_dab_injector(
            resolved,
            observer=observer,
            allow_focus_fallback=allow_focus_fallback,
            session_id=str(session_id or ""),
        ),
        build_dab_press_keys(
            resolved,
            observer=observer,
            allow_focus_fallback=allow_focus_fallback,
            session_id=str(session_id or ""),
        ),
    )


def _resolve_window(window_regex: str, *, session_id: Optional[str] = None) -> int:
    if session_id:
        payload = managed_terminal.resolve_session(session_id=session_id)
        if payload is not None and payload.get("hwnd") is not None:
            return int(payload["hwnd"])
    from ai_wrappers._dab_bridge import dab_find_window

    result = dab_find_window(window_regex)
    if result.get("status") != "ok":
        raise RuntimeError(
            f"dab_find_window({window_regex!r}) failed: {result!r}"
        )
    # DAB returns either {hwnd: ...} (some versions) or {matches: [{hwnd, ...}, ...]}.
    hwnd = result.get("hwnd")
    if hwnd is None:
        matches = result.get("matches") or []
        if not matches:
            raise RuntimeError(
                f"dab_find_window({window_regex!r}) returned no match: {result!r}"
            )
        hwnd = matches[0].get("hwnd")
    if hwnd is None:
        raise RuntimeError(
            f"dab_find_window({window_regex!r}) returned no hwnd: {result!r}"
        )
    return int(hwnd)


def emit_loop_status(message: str) -> None:
    timestamp = time.strftime("%H:%M:%S")
    print(f"[loop {timestamp}] {message}", flush=True)


def describe_loop_target(
    *,
    provider: str,
    session_id: Optional[str] = None,
    hwnd: Optional[int] = None,
    window: Optional[str] = None,
    period: Optional[float] = None,
) -> str:
    parts = [f"provider={provider}"]
    if session_id:
        parts.append(f"session={session_id}")
    if hwnd is not None:
        parts.append(f"hwnd={hwnd}")
    if window:
        parts.append(f"window={window!r}")
    if period is not None:
        parts.append(f"period={period:g}s")
    return ", ".join(parts)


def managed_session_initial_silence_age(session_id: Optional[str], *, now: Optional[float] = None) -> float:
    if not session_id:
        return 0.0
    session = managed_terminal.load_session(str(session_id))
    if not session:
        return 0.0
    stamp = session.get("last_text_changed_at") or session.get("updated_at") or session.get("created_at")
    try:
        changed_at = float(stamp)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, float(time.time() if now is None else now) - changed_at)


def maybe_send_initial_nudge(
    observer: Callable[[], str],
    injector: Callable[[str], None],
    *,
    press_keys: Optional[Callable[[str], None]] = None,
    nudge: str,
    plan_mode_prefix: str = "",
    plan_mode_enter_keys: str = DEFAULT_PLAN_MODE_ENTER_KEYS,
    prompt_clear_keys: str = DEFAULT_PROMPT_CLEAR_KEYS,
    provider: str = "codex",
    menu_detector: Optional[Callable[[str], Optional[MenuDecision]]] = default_menu_detector,
    sleep_fn: Callable[[float], None] = time.sleep,
    menu_type_gap: float = 0.5,
    status_fn: Optional[Callable[[str], None]] = None,
) -> bool:
    def status(message: str) -> None:
        if status_fn is not None:
            status_fn(message)

    snapshot = observer()
    if classify_terminal_state(snapshot, menu_detector, provider) != "codex":
        status("Initial nudge skipped: target is not ready")
        return False
    prompt_text = active_prompt_text(snapshot)
    if prompt_text and _is_loop_owned_prompt_text(prompt_text, nudge):
        status(f"Type {nudge!r} by submitting queued prompt")
        if press_keys is not None:
            press_keys("{ENTER}")
        else:
            injector("{ENTER}")
        return True
    if prompt_text and prompt_clear_keys and press_keys is not None:
        status("Clear stale prompt text")
        press_keys(prompt_clear_keys)
    if plan_mode_enter_keys and press_keys is not None:
        status("Switch mode before continuing")
        press_keys(plan_mode_enter_keys)
        if menu_type_gap:
            sleep_fn(menu_type_gap)
    if plan_mode_prefix:
        status(f"Type plan command: {plan_mode_prefix!r}")
        injector(plan_mode_prefix)
        if menu_type_gap:
            sleep_fn(menu_type_gap)
    status(f"Type {nudge!r}")
    injector(nudge)
    return True


def run_cli(argv: Sequence[str]) -> int:
    args = _build_arg_parser().parse_args(list(argv))

    period = resolve_period(args.period)

    press_keys = None
    if args.mode == "dummy":
        observer, injector = _build_dummy_pair(args.flip_after, args.menu_dummy)
    else:
        if not args.window and args.hwnd is None and not args.session_id:
            print("--window, --hwnd, or --session-id is required for --mode dab", file=sys.stderr)
            return 2
        try:
            observer, injector, press_keys = _build_dab_triple(
                args.window,
                args.hwnd,
                session_id=args.session_id,
                allow_focus_fallback=False,
            )
        except Exception as exc:  # pragma: no cover - requires DAB
            print(f"[loop] DAB setup failed: {exc}", file=sys.stderr)
            return 3

    plan_prefix = "" if args.no_plan_mode_switch else args.plan_mode_prefix
    if str(args.provider).casefold() in ("claude", "gemini") and not args.no_plan_mode_switch:
        plan_prefix = ""
    menu_detector = None if args.no_menu_detect else default_menu_detector
    emit_loop_status(
        "Managing "
        + describe_loop_target(
            provider=args.provider,
            session_id=args.session_id,
            hwnd=args.hwnd,
            window=args.window,
            period=period,
        )
    )
    initial_silence_age = managed_session_initial_silence_age(args.session_id)
    if args.initial_nudge:
        maybe_send_initial_nudge(
            observer,
            injector,
            press_keys=press_keys,
            nudge=args.text,
            plan_mode_prefix=plan_prefix,
            plan_mode_enter_keys=args.plan_mode_enter_keys,
            prompt_clear_keys=args.prompt_clear_keys,
            provider=args.provider,
            menu_detector=menu_detector,
            status_fn=emit_loop_status,
        )
    if initial_silence_age >= period:
        emit_loop_status(f"Target already idle for {initial_silence_age:.0f}s; check immediately")
    loop = IdleWatchLoop(
        observer=observer,
        injector=injector,
        press_keys=press_keys,
        nudge=args.text,
        period=period,
        menu_detector=menu_detector,
        menu_timeout=args.menu_timeout,
        menu_poll_period=args.menu_poll_period,
        plan_mode_prefix=plan_prefix,
        plan_mode_enter_keys=args.plan_mode_enter_keys,
        prompt_clear_keys=args.prompt_clear_keys,
        prompt_idle_timeout=args.prompt_idle_timeout,
        rate_limit_retry_margin=args.rate_limit_retry_margin,
        rate_limit_fallback_period=args.rate_limit_fallback_period,
        initial_silence_age=initial_silence_age,
        provider=args.provider,
        status_fn=emit_loop_status,
    )
    loop.run(max_ticks=args.max_ticks, max_seconds=args.max_seconds)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(run_cli(sys.argv[1:]))
