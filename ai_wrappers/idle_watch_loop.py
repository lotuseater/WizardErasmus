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
import hashlib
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
# Claude floor: continuation prompts under 120 s thrash the Anthropic
# 5-min prompt-cache TTL and saturate the rate limit without producing
# useful work. Even if a launcher passes ``--period 5`` the loop will
# floor at this value when ``--provider claude``. Override via the env
# var ``WIZARD_LOOP_CLAUDE_MIN_PERIOD`` (set to ``0`` to disable; useful
# for unit tests that need short ticks). Read dynamically inside
# ``resolve_period`` so monkeypatched tests don't need module reloads.
CLAUDE_MIN_PERIOD_DEFAULT: float = 120.0


def _claude_min_period() -> float:
    raw = os.environ.get("WIZARD_LOOP_CLAUDE_MIN_PERIOD")
    if raw is None or raw == "":
        return CLAUDE_MIN_PERIOD_DEFAULT
    try:
        return float(raw)
    except (TypeError, ValueError):
        return CLAUDE_MIN_PERIOD_DEFAULT


# Backwards-compatible module-level alias for tests that import the name.
CLAUDE_MIN_PERIOD: float = CLAUDE_MIN_PERIOD_DEFAULT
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
# How often the chunked sleeper wakes to check the wake channel.
# 5 s when subscribed to a wizard-pwsh signal pipe (cheap one-shot read);
# 60 s when only the sentinel-file fallback is available.
WAKE_CHECK_PERIOD_PIPE: float = 5.0
WAKE_CHECK_PERIOD_FILE: float = 60.0
# Per-session wake-signal topic. Suffix the session_id so multiple loops
# sharing one parent wizard pwsh don't trigger each other.
WAKE_SIGNAL_TOPIC_PREFIX: str = "wizard.loop.wake"
# Default delay for the post-wake retry after _recover_rate_limit (Fix 4).
DEFAULT_POST_WAKE_RETRY_DELAY: float = 300.0
# Default named Windows Terminal target for explicit `--wt-window` launches.
# Normal loop launches from inside Windows Terminal prefer `-w 0` so the
# controlled session lands beside the controller as a sibling tab.
DEFAULT_LOOP_WT_WINDOW: str = "wizard-loops"
# Plan-mode entry keystrokes per provider. Sent before the optional
# --prompt initial text so the first user message lands in plan mode.
PROVIDER_PLAN_MODE_ENTER_KEYS: dict[str, str] = {
    "claude": "shift+{TAB}",
    "codex": "",
    "gemini": "",
}
PROVIDER_PLAN_MODE_PREFIX: dict[str, str] = {
    "claude": "",
    "codex": "/plan",
    "gemini": "",
}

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
    "--prompt": 1,
    "--no-plan-mode-prompt": 0,
    "--prompt-idle-timeout": 1,
    "--rate-limit-retry-margin": 1,
    "--rate-limit-fallback-period": 1,
    "--new-window": 0,
    "--same-window": 0,
    "--wt-window": 1,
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
_PLAN_ACCEPT_OPTION = re.compile(
    r"\byes\b[^\n]*(?:implement\s+this\s+plan|switch\s+to\s+default)",
    re.IGNORECASE,
)
_PLAN_DECLINE_OPTION = re.compile(
    r"\bno\b[^\n]*(?:stay\s+in\s+plan\s+mode|continue\s+planning)",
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
_CODEX_RESUME_PICKER_MENU_MARKER = re.compile(
    r"\b(?:"
    r"Fast\s+(?:resume|fork)\s+picker:\s+\d+\s+session\(s\)"
    r"|(?:choose|select)\s+a\s+(?:previous\s+)?(?:conversation|session)\s+to\s+resume"
    r"|(?:session\s+restore\s+selection|restore\s+session|previous\s+sessions)"
    r"|Loading\s+older\s+sessions"
    r"|enter\s+to\s+resume\s+.*esc\s+to\s+start\s+new"
    r"|tab\s+to\s+toggle\s+sort"
    r"|(?:up|down|browse|↑|↓).{0,24}browse"
    r")",
    re.IGNORECASE | re.DOTALL,
)
# Claude Code's resume picker — see ai_wrappers/terminal_semantics.py
# `_CLAUDE_RESUME_PICKER_MARKER` for the user-reported bug. Mirror it
# here so default_menu_detector skips numbered-option auto-answer on
# Claude resume pickers too.
_CLAUDE_RESUME_PICKER_MENU_MARKER = re.compile(
    r"\bResume\s+(?:Previous\s+)?Conversation\b"
    r"|\bSelect\s+a\s+(?:previous\s+)?conversation\s+to\s+resume\b"
    r"|\b(?:claude|conversations?)\s+to\s+resume\b",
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
_ALWAYS_ALLOW_LABEL = re.compile(
    r"(?:\balways\s+allow\b|\bbypass\s+permissions\b)",
    re.IGNORECASE,
)
_DONT_ASK_AGAIN_LABEL = re.compile(r"\b(?:yes[^\n]*don't\s+ask\s+again|don't\s+ask\s+again)\b", re.IGNORECASE)
_ALLOW_SESSION_LABEL = re.compile(
    r"\b(?:allow\s+for\s+this\s+session|allow\s+all\s+edits\s+during\s+this\s+session)\b",
    re.IGNORECASE,
)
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
        match = re.match(r"^\s*(?:[?›>❯]\s*){0,3}(\d+)\.\s+(.+?)\s*$", raw_line)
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
    if _CODEX_RESUME_PICKER_MENU_MARKER.search(snapshot):
        return None
    if _CLAUDE_RESUME_PICKER_MENU_MARKER.search(snapshot):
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

    # Generic numbered-options fallback. Restrict to the active prompt
    # region so a numbered list inside an agent response (e.g. a Claude
    # post-commit summary like "1. Refactored …\n2. Removed …") does not
    # masquerade as a real selection menu and trigger the auto-answerer.
    # Marker-based menu kinds above already match on full snapshot text
    # because their phrases ("trust the contents …", "Allow …", etc.) only
    # appear in actual menu prompts.
    region = current_prompt_region(snapshot) or snapshot
    numbers = [int(m.group(1)) for m in _NUMBERED_OPTION.finditer(region)]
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


_RIGHT_MARGIN_ARTIFACT = re.compile(r"[ \t]{8,}\S{1,3}$")
_RIGHT_EDGE_PRIVATE_USE_ARTIFACT = re.compile(r"[\ue000-\uf8ff]+\s*$")
_ACTIVE_STATUS_TIMER = re.compile(
    r"^(\s*[•◦]\s+(?:Working|Running)\s*)\([^)]*esc to interrupt[^)]*\)(.*)$",
    re.IGNORECASE,
)
# Claude's TUI footer animates each tick (context %, elapsed time, mode hints).
# Without normalization, every read flips ``_same_effective_snapshot`` to False
# and the loop never recognizes silence → ``go on`` never fires (2026-05-03).
# Collapse the dynamic substrings to constant placeholders so the rest of the
# snapshot drives change detection.
_CLAUDE_FOOTER_LINE = re.compile(
    r"(?:\?\s*for\s+shortcuts"
    r"|⏎\s*to\s+send"
    r"|esc\s+to\s+cancel"
    r"|auto\s+mode\s+on"
    r"|auto[-\s]?accept\s+(?:edits\s+)?on"
    r"|bypass\s+permissions\s+on"
    r"|shift\+tab\s+to\s+cycle"
    r"|✱\s*\d+%\s*context"
    r"|\(\s*\d+%\s*context\s*\)"
    r")",
    re.IGNORECASE,
)
_CLAUDE_CONTEXT_PERCENT = re.compile(r"✱?\s*\d+\s*%\s*context", re.IGNORECASE)
_CLAUDE_ELAPSED_TIMER = re.compile(
    r"\(?\s*\d+\s*[smh]\s*(?:·|\|)?\s*esc\s+to\s+(?:interrupt|cancel)\s*\)?",
    re.IGNORECASE,
)
_PROMPT_SUGGESTION_TEXT = re.compile(
    r"^(?:use\s+/skills\s+to\s+list\s+available\s+skills"
    r"|run\s+/review\s+on\s+my\s+current\s+changes"
    r"|summari[sz]e\s+recent\s+commits)\s*$",
    re.IGNORECASE,
)
_STATUS_FOOTER_LINE = re.compile(
    r"^(?:gpt-\S+(?:\s|$)"
    r"|tab\s+to\s+queue\s+message\b(?:.*\breset\b)?"
    r"|.*\b\d+%\s+tokens\b(?:.*\breset\b)?)",
    re.IGNORECASE,
)


def _strip_right_edge_artifact(line: str) -> str:
    stripped = _RIGHT_MARGIN_ARTIFACT.sub("", line.rstrip()).rstrip()
    stripped = _RIGHT_EDGE_PRIVATE_USE_ARTIFACT.sub("", stripped).rstrip()
    while len(stripped) >= 100 and stripped and ord(stripped[-1]) > 127:
        stripped = stripped[:-1].rstrip()
    return stripped


def _normalize_active_status_for_change_detection(line: str) -> str:
    match = _ACTIVE_STATUS_TIMER.match(line)
    if not match:
        return line
    return f"{match.group(1)}(active status){match.group(2)}".rstrip()


def _normalize_claude_footer_for_change_detection(line: str) -> str:
    if _CLAUDE_FOOTER_LINE.search(line):
        return "(claude footer)"
    return line


def _normalize_claude_dynamic_fragments(line: str) -> str:
    line = _CLAUDE_CONTEXT_PERCENT.sub("(context)", line)
    line = _CLAUDE_ELAPSED_TIMER.sub("(elapsed)", line)
    return line


def _normalize_prompt_ui_noise(line: str) -> str:
    stripped = line.strip()
    if not stripped:
        return ""
    if _STATUS_FOOTER_LINE.search(stripped):
        return ""
    if re.match(r"^[›>❯]\s+(.+?)\s*$", stripped):
        value = re.sub(r"^[›>❯]\s*", "", stripped).strip()
        if _PROMPT_SUGGESTION_TEXT.match(value):
            return ""
    return line


# Active-status detector. Matches:
#   - Codex spinner bullets: ``• Working`` / ``◦ Running``
#   - Parenthesized active-status with elapsed timer:
#     ``(15s · esc to interrupt)``, ``(2m · esc to cancel)``
# Deliberately does NOT match the bare phrase ``esc to interrupt`` when it
# appears in Claude's static mode-hint footer
# (``⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt · ctrl+t to
# hide tasks``). That footer is shown whenever a task list is visible, even
# when Claude is idle — the older loose regex falsely flagged idle Claude
# tabs as "busy" and made ``_inject_nudge`` abort the typing of "go on"
# (2026-05-03 live verification).
_ACTIVE_STATUS_PATTERN = (
    r"(?:^|\n)\s*[•◦·]\s+(?:Working|Running|Architecting|Thinking)\b"
    r"|\([^()]*\besc\s+to\s+(?:interrupt|cancel)\b[^()]*\)"
)


def _snapshot_has_active_status(snapshot: str) -> bool:
    region = current_prompt_region(snapshot)
    return bool(re.search(_ACTIVE_STATUS_PATTERN, region, re.IGNORECASE))


def _normalize_snapshot_for_change_detection(snapshot: str) -> str:
    """Return a stable snapshot signature for non-menu change detection.

    Wizard PowerShell/native console reads can expose right-edge cell residue
    as stray glyphs after a wide padding run. Those artifacts vary between
    reads even while the active Codex prompt is unchanged; treating them as
    progress keeps the loop in ``changed`` forever and prevents ``go on``.
    """
    normalized: list[str] = []
    for raw_line in (snapshot or "").splitlines():
        line = _strip_right_edge_artifact(raw_line)
        line = _normalize_active_status_for_change_detection(line)
        line = _normalize_claude_footer_for_change_detection(line)
        line = _normalize_claude_dynamic_fragments(line)
        line = _normalize_prompt_ui_noise(line)
        if not line:
            continue
        normalized.append(line)
    return "\n".join(normalized).strip()


def _highlighted_option_number(snapshot: str) -> Optional[int]:
    for raw_line in snapshot.splitlines():
        match = re.match(r"^\s*(?:[?›>❯]\s*)+(\d+)\.\s+\S", raw_line)
        if match:
            return int(match.group(1))
    return None


def _strip_claude_box_borders(line: str) -> str:
    """Squeeze Claude's bordering ``│``/``|`` so ``│ > foo │`` matches the
    same prompt-row patterns as Codex's plain ``> foo`` form. Also collapses
    the OCR-stripped variant where DAB has already removed the borders but
    left padding whitespace where they used to sit.
    """
    stripped = re.sub(r"^\s*[│|]\s*", "", line)
    stripped = re.sub(r"\s*[│|]\s*$", "", stripped)
    return stripped


def active_prompt_text(snapshot: str) -> str:
    """Return text already queued at the active prompt, if visible."""
    text = current_prompt_region(snapshot)
    for line in reversed(text.splitlines()):
        line = _strip_right_edge_artifact(line)
        line = _strip_claude_box_borders(line)
        match = re.match(r"^\s*[›>]\s+(.+?)\s*$", line)
        if match:
            value = match.group(1).strip()
            if re.match(r"^\d+\.\s+\S", value):
                return ""
            if _PROMPT_SUGGESTION_TEXT.match(value):
                return ""
            return value
        if re.match(r"^\s*[›>]\s*$", line):
            return ""
    return ""


def effective_active_prompt_text(snapshot: str) -> str:
    """Return text already queued at the active prompt, if visible."""
    return active_prompt_text(snapshot)


def _has_prompt_suggestion(snapshot: str) -> bool:
    region = current_prompt_region(snapshot)
    for raw_line in region.splitlines():
        line = _strip_claude_box_borders(_strip_right_edge_artifact(raw_line)).strip()
        match = re.match(r"^[›>❯]\s+(.+?)\s*$", line)
        if match and _PROMPT_SUGGESTION_TEXT.match(match.group(1).strip()):
            return True
    return False


def _looks_like_fresh_codex_welcome_suggestion(snapshot: str) -> bool:
    text = snapshot or ""
    return (
        bool(re.search(r"\bOpenAI\s+Codex\b", text, re.IGNORECASE))
        and "Tip:" in text
        and _has_prompt_suggestion(text)
    )


def _has_visible_empty_prompt(snapshot: str) -> bool:
    region = current_prompt_region(snapshot)
    if not region:
        return False
    # Codex renders the active ``>`` as the LAST non-empty line of the tail.
    # Claude's input box (whether borders survived or were OCR-stripped) sits
    # at the TOP of the cut region, with the footer below. Walking every
    # non-empty line and accepting the first ``>``-only match covers both.
    for raw_line in region.splitlines():
        line = _strip_right_edge_artifact(raw_line).strip()
        if not line:
            continue
        normalized = _strip_claude_box_borders(line).strip()
        if re.match(r"^[›>]\s*$", normalized):
            return True
        match = re.match(r"^[›>❯]\s+(.+?)\s*$", normalized)
        if match and _PROMPT_SUGGESTION_TEXT.match(match.group(1).strip()):
            return True
    return False


def _is_loop_owned_prompt_text(value: str, nudge: str) -> bool:
    return _WS.sub(" ", (value or "").strip()).casefold() == _WS.sub(" ", (nudge or "").strip()).casefold()


def _loop_owned_prompt_line_count(snapshot: str, nudge: str) -> int:
    region = current_prompt_region(snapshot)
    prompt_index = max(region.rfind("\n›"), region.rfind("›"))
    prompt_tail = region[prompt_index:] if prompt_index >= 0 else region
    count = 0
    for raw_line in prompt_tail.splitlines():
        line = _strip_right_edge_artifact(raw_line).strip()
        if not line:
            continue
        if line.startswith(("gpt-", "tab to queue message")):
            continue
        line = re.sub(r"^[›>]\s*", "", line).strip()
        if _is_loop_owned_prompt_text(line, nudge):
            count += 1
    return count


def _has_repeated_loop_owned_prompt_text(snapshot: str, nudge: str) -> bool:
    return _loop_owned_prompt_line_count(snapshot, nudge) > 1


_RESET_CLAUSE_MARKER = re.compile(r"\bresets?\b(?P<body>.{0,160})", re.IGNORECASE | re.DOTALL)
# Codex's limit message uses "try again at HH:MM" instead of "resets HH:MM",
# so a parallel clause marker captures the body without forcing the parser
# to fall back to the whole snapshot — see anti-pattern in
# ai_wrappers/idle_watch_loop.py docstring and 2026-04-28 investigation.
_RETRY_AT_CLAUSE_MARKER = re.compile(
    r"\btry\s+again\s+at\b(?P<body>.{0,160})", re.IGNORECASE | re.DOTALL
)
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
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


def _select_rate_limit_body(snapshot: str) -> str:
    """Pick the search body for rate-limit parsing.

    Order of preference: a `"resets …"` clause, then a Codex-style
    `"try again at …"` clause, then the snapshot's last 200 characters.
    Whichever wins, URLs are stripped before date/time scanning so URL
    digits like `gpt-5-5/` don't get misread as `5-5` dates (this caused
    7-day false sleeps on Codex sessions, 2026-04-28 audit).
    """
    text = snapshot or ""
    clause = _RESET_CLAUSE_MARKER.search(text)
    if clause:
        body = clause.group("body")
    else:
        retry_clause = _RETRY_AT_CLAUSE_MARKER.search(text)
        if retry_clause:
            body = retry_clause.group("body")
        else:
            body = text[-200:]
    return _URL_PATTERN.sub(" ", body)


def parse_rate_limit_retry_delay(
    snapshot: str,
    *,
    now: Optional[datetime] = None,
    default_delay: float = DEFAULT_PERIOD,
    margin: float = DEFAULT_RATE_LIMIT_RETRY_MARGIN,
) -> float:
    """Return seconds to wait before retrying a visible CLI rate-limit reset."""
    body = _select_rate_limit_body(snapshot)
    match = _RESET_TIME_MARKER.search(body)
    if not match:
        # Saved previews can truncate "resets" mid-word ("ets 9:10am") so
        # neither clause-marker fires and the last-200 fallback misses the
        # time. Retry once on the URL-stripped whole snapshot before
        # bailing to default_delay — URL stripping already protects against
        # the `gpt-5-5/` false-match that prompted the body-narrowing in
        # the first place.
        widened = _URL_PATTERN.sub(" ", snapshot or "")
        match = _RESET_TIME_MARKER.search(widened)
        if match:
            body = widened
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
            # Weekly windows are unambiguous — bump to next occurrence.
            reset += timedelta(days=7)
        else:
            # Time-only reset that's already past today → the rolling-window
            # limit has almost certainly replenished. Returning 0.0 makes
            # the loop wake immediately and try the nudge instead of
            # sleeping a full 24h. The recovery code re-checks the
            # snapshot afterward, so a stale message is self-correcting.
            return 0.0
    return max(0.0, (reset - current).total_seconds() + float(margin))


def _wake_sentinel_root() -> Path:
    """Directory used for the file-based wake fallback."""
    base = os.environ.get("WIZARD_LOOP_WAKE_DIR", "").strip()
    if base:
        return Path(base)
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        return Path(local_app) / "WizardLoopWake"
    return Path.home() / ".wizard" / "loop_wake"


def wake_sentinel_path(session_id: str) -> Path:
    """File path the loop polls and the `--wake` CLI touches as fallback."""
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in (session_id or "")).strip("-") or "default"
    return _wake_sentinel_root() / f"{safe}.touch"


def wake_signal_topic(session_id: str) -> str:
    """Per-session wake-signal topic."""
    suffix = (session_id or "").strip() or "default"
    return f"{WAKE_SIGNAL_TOPIC_PREFIX}.{suffix}"


def _import_wizard_pwsh_client():
    """Lazy import so unit tests on non-Windows / no-pywin32 hosts still load.

    Returns ``(WizardPwshClient, WizardPwshError)`` or ``(None, None)``.
    """
    try:
        from ai_wrappers.wizard_pwsh_client import (  # type: ignore
            WizardPwshClient,
            WizardPwshError,
        )
    except Exception:
        return None, None
    return WizardPwshClient, WizardPwshError


def _resolve_wake_pipe_name(session_id: str = "") -> str:
    """Return the wizard pwsh control pipe name for wake delivery.

    Order: explicit env var, recorded sidecar pipe for the session, the
    inherited ``WIZARD_PWSH_CONTROL_PIPE`` of *this* process. Empty string
    when no signal-bus channel is available — caller falls back to the
    sentinel file.
    """
    explicit = (os.environ.get("WIZARD_LOOP_WAKE_PIPE") or "").strip()
    if explicit:
        return explicit
    if session_id:
        try:
            session = managed_terminal.load_session(session_id)
        except Exception:
            session = None
        if session:
            recorded = str(session.get("loop_driver_pwsh_pipe") or "").strip()
            if recorded:
                return recorded
    return (os.environ.get("WIZARD_PWSH_CONTROL_PIPE") or "").strip()


def publish_wake_signal(session_id: str) -> dict[str, object]:
    """External-side wake: publish to the loop's signal topic if a pipe is
    known, otherwise touch the sentinel file. Returns a small status dict.

    Used by ``python -m ai_wrappers.idle_watch_loop --wake <sid>`` and any
    skill or in-process caller that wants to nudge a sleeping loop.
    """
    pipe = _resolve_wake_pipe_name(session_id)
    topic = wake_signal_topic(session_id)
    if pipe and os.name == "nt":
        client_cls, _err_cls = _import_wizard_pwsh_client()
        if client_cls is not None:
            try:
                client = client_cls(pipe_name=pipe)
                resp = client.publish_signal(topic, {"session_id": session_id, "at": time.time()})
                return {"ok": True, "channel": "signal", "pipe": pipe, "topic": topic, "response": resp}
            except Exception as exc:
                # Fall through to sentinel.
                last_err = repr(exc)
        else:
            last_err = "wizard_pwsh_client unavailable"
    else:
        last_err = "no pipe recorded"
    sentinel = wake_sentinel_path(session_id)
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_text(str(time.time()), encoding="utf-8")
    return {"ok": True, "channel": "sentinel", "path": str(sentinel), "fallback_reason": last_err}


def _list_wizard_pwsh_sessions() -> list[dict]:
    """Return live wizard pwsh sessions as plain dicts ({pid,pipe,cwd,...}).

    Wraps `wizard_pwsh_client.list_sessions()` with safe import + iteration
    so callers never see ImportError on non-Windows test hosts.
    """
    try:
        from ai_wrappers.wizard_pwsh_client import list_sessions
    except Exception:
        return []
    out: list[dict] = []
    try:
        for info in list_sessions():
            out.append({
                "pid": int(getattr(info, "pid", 0) or 0),
                "pipe_name": str(getattr(info, "pipe_name", "") or ""),
                "cwd": str(getattr(info, "cwd", "") or ""),
                "executable": str(getattr(info, "executable", "") or ""),
                "started_at": str(getattr(info, "started_at", "") or ""),
                "updated_at": str(getattr(info, "updated_at", "") or ""),
                "session_path": str(getattr(info, "session_path", "") or ""),
                "is_alive": bool(getattr(info, "is_alive", False)),
                "protocol": int(getattr(info, "protocol", 0) or 0),
            })
    except Exception:
        return out
    return out


def _wait_for_wizard_pwsh_pipe(
    pipe_name: str,
    *,
    session_id: str = "",
    timeout: float = 35.0,
    poll_interval: float = 0.5,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Optional[int]:
    """Wait until the exact target wizard-pwsh pipe is live."""
    wanted = str(pipe_name or "").strip()
    if not wanted:
        return None
    deadline = clock() + max(0.0, timeout)
    # Also bound by attempts so unit tests with a fake non-advancing clock and
    # no-op sleep cannot hang forever.
    attempts = max(1, int(max(0.0, timeout) / max(0.001, poll_interval)) + 1)
    for attempt in range(attempts):
        for info in _list_wizard_pwsh_sessions():
            if not info.get("is_alive"):
                continue
            if str(info.get("pipe_name") or "") != wanted:
                continue
            pid = int(info.get("pid") or 0)
            if pid > 0:
                executable = str(info.get("executable") or "").strip()
                if executable and not _is_wizard_pwsh_executable(executable):
                    if session_id:
                        try:
                            managed_terminal.update_session(
                                session_id,
                                state="launch_failed",
                                loop_target_pwsh_pipe=wanted,
                                shell_executable=executable,
                                shell_is_wizard_pwsh=False,
                                launch_error="Exact target pipe belongs to non-Wizard PowerShell",
                            )
                        except Exception:
                            pass
                    return None
                if session_id:
                    try:
                        updates: dict[str, object] = {
                            "process_pid": pid,
                            "loop_target_pwsh_pid": pid,
                            "loop_target_pwsh_pipe": wanted,
                        }
                        if executable:
                            updates["shell_executable"] = executable
                            updates["shell_is_wizard_pwsh"] = _is_wizard_pwsh_executable(executable)
                        managed_terminal.update_session(session_id, **updates)
                    except Exception:
                        pass
                return pid
        if clock() >= deadline or attempt == attempts - 1:
            return None
        sleep_fn(poll_interval)
    return None


def discover_target_pwsh_pid(
    *,
    session_id: str = "",
    cwd: str = "",
    started_after: Optional[float] = None,
    sessions_provider: Callable[[], list[dict]] = _list_wizard_pwsh_sessions,
) -> int:
    """Find the wizard pwsh PID hosting the loop's spawned tab.

    Strategy: prefer a sidecar-recorded ``loop_target_pwsh_pid``; otherwise
    pick the newest live wizard pwsh whose `cwd` matches the spawn cwd
    (and started no earlier than ``started_after`` if supplied).
    """
    sessions: Optional[list[dict]] = None

    def live_sessions() -> list[dict]:
        nonlocal sessions
        if sessions is None:
            try:
                sessions = list(sessions_provider())
            except Exception:
                sessions = []
        return sessions

    def live_pid(pid: int) -> bool:
        if pid <= 0:
            return False
        rows = live_sessions()
        if rows:
            return any(
                int(info.get("pid") or 0) == pid and bool(info.get("is_alive"))
                for info in rows
            )
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    if session_id:
        try:
            sidecar = managed_terminal.load_session(session_id)
        except Exception:
            sidecar = None
        if sidecar:
            recorded = int(sidecar.get("loop_target_pwsh_pid") or 0)
            recorded_pipe = str(sidecar.get("loop_target_pwsh_pipe") or "").strip()
            if started_after is None:
                try:
                    started_after = float(sidecar.get("created_at") or 0.0) or None
                except (TypeError, ValueError):
                    started_after = None
            if recorded_pipe:
                for info in live_sessions():
                    if not info.get("is_alive"):
                        continue
                    if str(info.get("pipe_name") or "") == recorded_pipe:
                        pid = int(info.get("pid") or 0)
                        if pid:
                            return pid
                # An exact sidecar pipe is an identity contract. If it is not
                # live, do not fall back to another shell in the same cwd; that
                # can type into an unrelated Codex tab after a failed spawn.
                return 0
            if recorded and live_pid(recorded):
                return recorded
            if not cwd:
                cwd = str(sidecar.get("cwd") or "")
    if not cwd:
        return 0
    target_cwd = os.path.normcase(os.path.abspath(cwd))
    candidates: list[dict] = []
    for info in live_sessions():
        if not info.get("is_alive"):
            continue
        if started_after is not None:
            started_at = str(info.get("started_at") or "").strip()
            age = _parse_iso_timestamp_to_age_seconds(started_at)
            if age is not None:
                started_epoch = time.time() - age
                if started_epoch + 0.001 < float(started_after):
                    continue
        info_cwd = info.get("cwd") or ""
        if not info_cwd:
            continue
        if os.path.normcase(os.path.abspath(info_cwd)) != target_cwd:
            continue
        candidates.append(info)
    if not candidates:
        return 0
    # Newest first.
    candidates.sort(key=lambda d: str(d.get("started_at") or ""), reverse=True)
    return int(candidates[0].get("pid") or 0)


def _parse_iso_timestamp_to_age_seconds(iso_text: str, *, now_fn: Callable[[], float] = time.time) -> Optional[float]:
    """Return seconds-since-now for an ISO8601 timestamp; None on parse failure.

    Tolerates both the .NET `o` format (`2026-04-28T14:30:45.1234567+03:00`)
    and the basic `2026-04-28T14:30:45Z` shape. Negative deltas (clock skew
    / future timestamps) are clamped to 0.
    """
    text = (iso_text or "").strip()
    if not text:
        return None
    # Truncate sub-second precision below 6 digits so fromisoformat accepts it.
    if "." in text:
        head, _, tail = text.partition(".")
        # tail looks like "1234567+03:00" — split off the timezone.
        for marker in ("+", "-", "Z"):
            idx = tail.find(marker)
            if idx >= 0 and idx > 0:
                frac, tz = tail[:idx], tail[idx:]
                tail = frac[:6] + tz
                break
        text = f"{head}.{tail}"
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # Treat as UTC if naive — safer than assuming local.
        parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
    delta = now_fn() - parsed.timestamp()
    return max(0.0, float(delta))


def _build_pwsh_freshness_probe(
    pwsh_pid: int,
    *,
    client_factory: Optional[Callable[[int], object]] = None,
    now_fn: Callable[[], float] = time.time,
) -> Optional[Callable[[Optional[str]], Optional[float]]]:
    """Return a probe that reports seconds since last pwsh activity.

    The probe takes an optional current-buffer hash (so it can also report
    "0.0" when the console buffer changed since the previous call, even
    if pwsh's runspace history didn't move). Returns:

    - 0.0   → activity detected since last probe (history++ or buffer
              hash differs)
    - None  → no agent activity detected since the previous probe
    - None  → no activity, no client, pipe error, or unusable status.

    Used by the silent-tick path to suppress over-frequent "go on" when
    pwsh tells us the agent is actually doing work even though OCR
    snapshots stay flat.
    """
    if pwsh_pid <= 0:
        return None
    if client_factory is None:
        client_cls, _err = _import_wizard_pwsh_client()
        if client_cls is None:
            return None
        client_factory = lambda pid: client_cls(pid=pid)  # type: ignore[misc]
    try:
        client = client_factory(pwsh_pid)
    except Exception:
        return None

    state = {"history": None, "buffer_hash": None}

    def probe(current_buffer_hash: Optional[str] = None) -> Optional[float]:
        try:
            ext = client.status_extended()
        except Exception:
            return None
        if not isinstance(ext, dict):
            return None
        history_raw = ext.get("historyCount")
        try:
            history = int(history_raw) if history_raw is not None else None
        except (TypeError, ValueError):
            history = None
        history_changed = (
            state["history"] is not None
            and history is not None
            and history != state["history"]
        )
        state["history"] = history
        buffer_changed = (
            current_buffer_hash is not None
            and state["buffer_hash"] is not None
            and current_buffer_hash != state["buffer_hash"]
        )
        if current_buffer_hash is not None:
            state["buffer_hash"] = current_buffer_hash
        if history_changed or buffer_changed:
            return 0.0
        # Deliberately ignore status.extended.lastRequestAt here. The loop
        # itself reads/statuses the target pipe, so that timestamp mostly
        # measures controller activity, not Codex/Claude work.
        return None

    return probe


def _build_wizard_pwsh_observer(
    pwsh_pid: int,
    *,
    max_lines: int = 200,
    client_factory: Optional[Callable[[int], object]] = None,
) -> Optional[Callable[[], str]]:
    """Return an observer that reads the wizard pwsh's console buffer.

    Reads the live buffer via the control pipe's ``read`` verb instead of
    OCR. Eliminates the OCR-sample-lag class of bug where the snapshot
    appears unchanged despite real terminal activity (which then trips
    the silence detector and fires "go on" too often). Returns None when
    the wizard pwsh client cannot be loaded; caller falls back to DAB.
    """
    if pwsh_pid <= 0:
        return None
    if client_factory is None:
        client_cls, _err = _import_wizard_pwsh_client()
        if client_cls is None:
            return None
        client_factory = lambda pid: client_cls(pid=pid)  # type: ignore[misc]
    try:
        client = client_factory(pwsh_pid)
    except Exception:
        return None

    def _text_from_response(resp: object) -> str:
        if not isinstance(resp, dict):
            return ""
        text = resp.get("text")
        if isinstance(text, str) and text:
            return text
        lines = resp.get("lines")
        if isinstance(lines, list):
            rendered: list[str] = []
            for line in lines:
                if isinstance(line, dict):
                    rendered.append(str(line.get("text") or ""))
                else:
                    rendered.append(str(line))
            return "\n".join(rendered)
        return ""

    def observe() -> str:
        if hasattr(client, "read_structured"):
            try:
                structured = client.read_structured(max_lines=max_lines)
            except Exception:
                structured = None
            text = _text_from_response(structured)
            if text:
                return text
        try:
            resp = client.read(max_lines=max_lines)
        except Exception:
            return ""
        # The pwsh `read` verb returns either {"text": "..."} or
        # {"lines": [...]} depending on server version; tolerate both.
        return _text_from_response(resp)

    return observe


def _build_wizard_pwsh_injector(
    pwsh_pid: int,
    *,
    client_factory: Optional[Callable[[int], object]] = None,
    post_submit_sleep: Callable[[float], None] = time.sleep,
) -> Optional[Callable[[str], bool]]:
    """Return a callable that writes to a wizard pwsh's console buffer.

    The returned function takes a string and returns True on successful
    delivery, False on failure. Returns None when the wizard pwsh client
    cannot be loaded (no pywin32, non-Windows). The caller layers this on
    top of the DAB injector so DAB stays the fallback.
    """
    if pwsh_pid <= 0:
        return None
    if client_factory is None:
        client_cls, _err = _import_wizard_pwsh_client()
        if client_cls is None:
            return None
        client_factory = lambda pid: client_cls(pid=pid)  # type: ignore[misc]
    try:
        client = client_factory(pwsh_pid)
    except Exception:
        return None

    def _read_text() -> str:
        try:
            read_structured = getattr(client, "read_structured", None)
            if callable(read_structured):
                resp = read_structured(max_lines=120)
                if isinstance(resp, dict) and resp.get("status") == "error":
                    resp = client.read(max_lines=120)
            else:
                resp = client.read(max_lines=120)
        except Exception:
            return ""
        if not isinstance(resp, dict):
            return ""
        text = resp.get("text")
        if isinstance(text, str):
            return text
        lines = resp.get("lines")
        if isinstance(lines, list):
            rendered: list[str] = []
            for line in lines:
                if isinstance(line, dict):
                    rendered.append(str(line.get("text") or ""))
                else:
                    rendered.append(str(line))
            return "\n".join(rendered)
        return ""

    def _pending_prompt_still_contains(payload: str) -> bool:
        if not payload.strip():
            return False
        snapshot = _read_text()
        if not snapshot:
            return False
        return _snapshot_prompt_contains(snapshot, payload)

    def _snapshot_prompt_contains(snapshot: str, payload: str) -> bool:
        active = effective_active_prompt_text(snapshot)
        return bool(active and payload.strip() in active)

    def _prompt_visible(snapshot: str) -> bool:
        region = current_prompt_region(snapshot)
        return bool(re.search(r"(?:^|\n)\s*[›>](?:\s+\S|\s*$)", region))

    def _write_ok(resp: object) -> bool:
        return isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")

    def _submit_prompt() -> bool:
        # The wizard-pwsh submit verb emits the Enter key events expected by
        # TUIs. A raw "\r" can become prompt text/newline and leave "go on"
        # visibly queued.
        try:
            resp = client.write("", submit=True)
        except Exception:
            return False
        if _write_ok(resp):
            return True
        try:
            return _write_ok(client.write("\r", submit=False))
        except Exception:
            return False

    def _verify_submitted_or_submit_queued(payload: str) -> bool:
        for _ in range(8):
            snapshot = _read_text()
            if not snapshot:
                post_submit_sleep(0.15)
                continue
            if _snapshot_prompt_contains(snapshot, payload):
                if _has_repeated_loop_owned_prompt_text(snapshot, payload):
                    try:
                        _write_ok(client.write("\x15", submit=False))
                    except Exception:
                        pass
                    return False
                if _snapshot_has_active_status(snapshot):
                    # The text is queued while the agent still looks busy.
                    # Do not clear it and do not fall back to DAB; the loop
                    # will submit the queued prompt once the active marker is
                    # stale enough.
                    return True
                if not _submit_prompt():
                    return False
                for _ in range(8):
                    post_submit_sleep(0.15)
                    if not _pending_prompt_still_contains(payload):
                        return True
                return False
            if not _prompt_visible(snapshot):
                return True
            post_submit_sleep(0.15)
        return False

    def deliver(text: str) -> bool:
        if not text:
            return True
        try:
            # Let the wizard-pwsh control verb synthesize submission. Passing
            # text that already ends in a newline can leave normal Codex TUI
            # prompts queued instead of submitted in recent builds.
            payload = text.rstrip("\r\n")
            resp = client.write(payload, submit=True)
            ok = isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")
            if ok:
                post_submit_sleep(0.15)
                ok = _verify_submitted_or_submit_queued(payload)
            return bool(ok)
        except Exception:
            return False

    return deliver


def _build_wizard_pwsh_key_sender(
    pwsh_pid: int,
    *,
    client_factory: Optional[Callable[[int], object]] = None,
) -> Optional[Callable[[str], bool]]:
    """Return a limited focus-free key sender for simple prompt controls.

    The wizard-pwsh `write` verb accepts characters, not arbitrary virtual
    keys. That is enough for the loop's most important non-text actions:
    Ctrl+U prompt clear, Enter submit, and Ctrl+C interrupt. Arrow/menu
    navigation still falls back to DAB.
    """
    if pwsh_pid <= 0:
        return None
    if client_factory is None:
        client_cls, _err = _import_wizard_pwsh_client()
        if client_cls is None:
            return None
        client_factory = lambda pid: client_cls(pid=pid)  # type: ignore[misc]
    try:
        client = client_factory(pwsh_pid)
    except Exception:
        return None

    def _active_prompt_text() -> str:
        try:
            resp = client.read(max_lines=20)
        except Exception:
            return ""
        if not isinstance(resp, dict):
            return ""
        text = resp.get("text")
        if not isinstance(text, str):
            lines = resp.get("lines")
            if isinstance(lines, list):
                text = "\n".join(str(line) for line in lines)
            else:
                text = ""
        return effective_active_prompt_text(text)

    def send(keys: str) -> bool:
        normalized = (keys or "").strip().lower()
        send_keys = getattr(client, "send_keys", None)
        if callable(send_keys) and normalized in {
            "{enter}", "enter", "ctrl+u", "^u", "^c", "ctrl+c",
            "{down}", "down", "{up}", "up", "shift+{tab}", "shift+tab",
            "{backspace}", "backspace", "{escape}", "{esc}", "escape", "esc",
        }:
            try:
                resp = send_keys(keys)
            except Exception:
                resp = None
            ok = isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")
            if ok:
                if normalized in {"{enter}", "enter", "ctrl+u", "^u"}:
                    time.sleep(0.15)
                return True
        if normalized in {"{enter}", "enter"}:
            before_prompt = _active_prompt_text()
            try:
                resp = client.write("", submit=True)
            except Exception:
                return False
            ok = isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")
            if not ok:
                try:
                    resp = client.write("\r", submit=False)
                except Exception:
                    return False
                ok = isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")
            if not ok:
                return False
            for _ in range(8):
                time.sleep(0.15)
                if _active_prompt_text().strip() != before_prompt.strip():
                    return True
            return False
        verify_prompt_change = False
        if normalized in {"ctrl+u", "^u"}:
            payload = "\x15"
            verify_prompt_change = True
        elif normalized in {"^c", "ctrl+c"}:
            payload = "\x03"
        elif normalized in {"{down}", "down"}:
            payload = "\x1b[B"
        elif normalized in {"{up}", "up"}:
            payload = "\x1b[A"
        elif normalized in {"shift+{tab}", "shift+tab"}:
            payload = "\x1b[Z"
        else:
            return False
        before_prompt = _active_prompt_text() if verify_prompt_change else ""
        try:
            resp = client.write(payload, submit=False)
        except Exception:
            return False
        ok = isinstance(resp, dict) and resp.get("status") in (None, "ok", "success")
        if not ok or not verify_prompt_change:
            return ok
        time.sleep(0.15)
        after_prompt = _active_prompt_text()
        return after_prompt.strip() != before_prompt.strip()

    return send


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


def _plan_menu_target_number(snapshot: str, *, accept: bool) -> int:
    """Return the option number for accepting or revising a plan menu.

    Codex has used both a 2-option plan prompt and a 3-option prompt where
    "No, stay in Plan mode" moved to option 3. Select by option text so the
    first-pass improvement request does not accidentally choose "clear
    context and implement".
    """
    options = _parse_numbered_options(snapshot)
    if accept:
        for number, text in options:
            if _PLAN_ACCEPT_OPTION.search(text):
                return number
        return 1
    for number, text in options:
        if _PLAN_DECLINE_OPTION.search(text):
            return number
    if options:
        return options[-1][0]
    return 2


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
    session_id: str = ""  # used for wake-signal subscription + sentinel path
    wake_pipe_name: str = ""  # explicit override for the wake-signal pipe
    # Per-session idle/busy signal directory. The Claude Stop hook writes
    # idle.json here (UserPromptSubmit writes busy.json). When set, the
    # tick consults the most-recent file mtime instead of regex-matching
    # the rendered TUI for idle detection. Empty string = TUI fallback.
    idle_signal_dir: str = ""
    post_wake_retry_delay: float = DEFAULT_POST_WAKE_RETRY_DELAY  # Fix 4
    # Revision 3: optional freshness probe (status.extended-backed). When
    # set, the silent-tick path consults it before nudging — if pwsh says
    # the runspace OR console buffer changed in the last `period`
    # seconds, the nudge is suppressed and silence_start is reset.
    freshness_probe: Optional[Callable[[Optional[str]], Optional[float]]] = None
    # Telemetry sink — when set, IdleWatchLoop.tick publishes
    # wizard.loop.tick.complete and rate-limit transitions through it.
    signal_emit: Optional[Callable[[str, dict], None]] = None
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
    rate_limit_probed: bool = False  # Fix 3: one-shot probe before first sleep
    post_wake_retry_at: Optional[float] = None  # Fix 4: 5-min retry deadline
    post_wake_baseline: Optional[str] = None  # snapshot at wake to compare for progress
    _wake_last_seq: int = 0  # signal-bus cursor for early wake
    nudge_cooldown_until: float = 0.0

    def _record(self, kind: str) -> None:
        self.last_event = kind
        self.history.append((self.clock(), kind))

    def _emit(self, topic: str, data: dict) -> None:
        """Best-effort telemetry emit through the configured signal sink.

        Failures are silent — telemetry is observability sugar, not load-
        bearing. When `signal_emit` is None (no wizard pwsh pipe wired),
        nothing happens.
        """
        if self.signal_emit is None:
            return
        try:
            payload = dict(data)
        except Exception:
            payload = {"raw": str(data)}
        if self.session_id and "session_id" not in payload:
            payload["session_id"] = self.session_id
        try:
            self.signal_emit(topic, payload)
        except Exception:
            pass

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
            return (
                _normalize_snapshot_for_change_detection(current)
                == _normalize_snapshot_for_change_detection(baseline)
            )
        baseline_decision = self.menu_detector(baseline)
        current_decision = self.menu_detector(current)
        if baseline_decision is None or current_decision is None:
            return (
                _normalize_snapshot_for_change_detection(current)
                == _normalize_snapshot_for_change_detection(baseline)
            )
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
            current_signature = menu_snapshot_signature(current_snapshot, decision)
            decline_first_pass = (
                self.plan_menu_answer_count == 0
                or current_signature == self._declined_plan_snapshot
            )
            if decline_first_pass:
                target_number = _plan_menu_target_number(current_snapshot, accept=False)
                override = PLAN_FIRST_PASS_OVERRIDE
                self.plan_menu_answer_count = 1
                # Remember what we declined so a different revised plan can
                # be accepted immediately, while a redelivery of the same
                # snapshot triggers another improvement request after timeout.
                self._declined_plan_snapshot = current_signature
            else:
                target_number = _plan_menu_target_number(current_snapshot, accept=True)
                override = None
                self.plan_menu_answer_count = 0
                self._declined_plan_snapshot = None
            navigation = _menu_navigation_keys(
                current_snapshot,
                MenuDecision(
                    kind="plan",
                    down_presses=max(0, target_number - 1),
                    answer_label="accept" if override is None else "revise",
                    target_number=target_number,
                ),
            )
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
        prompt_text = effective_active_prompt_text(latest_snapshot)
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

    def _build_wake_client(self):
        """Build (and cache) a wizard-pwsh client for the wake topic, or None.

        Caches on the instance so we don't reimport pywin32 every sleep tick.
        Returns the client or None when no signal-bus channel is reachable
        (non-Windows host, no pipe in env or sidecar, missing pywin32).
        """
        if getattr(self, "_wake_client_cached_for", None) == (self.wake_pipe_name, self.session_id):
            return self._wake_client_cache  # type: ignore[attr-defined]
        pipe = self.wake_pipe_name or _resolve_wake_pipe_name(self.session_id)
        client = None
        if pipe and os.name == "nt":
            client_cls, _err = _import_wizard_pwsh_client()
            if client_cls is not None:
                try:
                    client = client_cls(pipe_name=pipe)
                except Exception:
                    client = None
        self._wake_client_cache = client  # type: ignore[attr-defined]
        self._wake_client_cached_for = (self.wake_pipe_name, self.session_id)  # type: ignore[attr-defined]
        return client

    def _interruptible_sleep(self, delay: float) -> bool:
        """Sleep up to ``delay`` seconds; return True if woken externally.

        Wakes via:
        - the wizard PowerShell signal bus (preferred when a pipe is
          available — checked every WAKE_CHECK_PERIOD_PIPE seconds), or
        - a sentinel file at ``wake_sentinel_path(session_id)``
          (always checked, even when the signal client is up — covers
          callers without pipe access).
        """
        if delay <= 0.0:
            return False
        deadline = self.clock() + delay
        client = self._build_wake_client()
        topic = wake_signal_topic(self.session_id) if self.session_id else ""
        sentinel = wake_sentinel_path(self.session_id) if self.session_id else None
        check_period = WAKE_CHECK_PERIOD_PIPE if client is not None else WAKE_CHECK_PERIOD_FILE
        while self.clock() < deadline:
            chunk = min(check_period, deadline - self.clock())
            self.sleep_fn(chunk)
            if client is not None and topic:
                try:
                    resp = client.read_signal(topic, since=self._wake_last_seq)
                    events = resp.get("events") if isinstance(resp, dict) else None
                    if events:
                        last_event = events[-1] if isinstance(events, list) else None
                        if isinstance(last_event, dict):
                            self._wake_last_seq = int(last_event.get("seq", self._wake_last_seq) or self._wake_last_seq)
                        self._status("Wake signal received; resuming early")
                        return True
                except Exception:
                    pass  # transient pipe error; keep sleeping
            if sentinel is not None and sentinel.is_file():
                try:
                    sentinel.unlink()
                except OSError:
                    pass
                self._status("Wake sentinel touched; resuming early")
                return True
        return False

    def _recover_rate_limit(self, snapshot: str) -> None:
        delay = parse_rate_limit_retry_delay(
            snapshot,
            default_delay=self.rate_limit_fallback_period,
            margin=self.rate_limit_retry_margin,
        )
        self._status(f"Rate limit visible; sleep {delay:.0f}s before retry")
        self._emit("wizard.loop.rate_limited", {
            "parsed_delay_s": float(delay),
            "at": time.time(),
        })
        woken = self._interruptible_sleep(delay)
        if woken:
            self._status("Sleep interrupted by wake channel")
        self._status(f"Type {self.nudge!r}")
        self.injector(self.nudge)
        self.nudge_count += 1
        # Fix 4: arm the post-wake retry. If the agent doesn't visibly
        # respond within post_wake_retry_delay seconds, send the nudge
        # again — covers cases where the limit was actually still in
        # effect, the delivery channel dropped the keystroke, or the
        # agent missed the input on focus change.
        self.post_wake_retry_at = self.clock() + max(0.0, self.post_wake_retry_delay)
        self.post_wake_baseline = self.observer()
        self._emit("wizard.loop.rate_limit.cleared", {
            "woken_externally": bool(woken),
            "at": time.time(),
        })

    def effective_poll_period(self) -> float:
        """Short poll cadence when a menu detector is wired up, else period.

        The menu auto-answer must fire within ~``menu_timeout`` s of a menu
        appearing even when ``period`` is 5 min — so we poll at the smaller
        cadence whenever ``menu_detector`` is active.
        """
        if self.menu_detector is not None:
            return min(self.period, self.menu_poll_period)
        return self.period

    def _looks_like_idle_prompt(self, snapshot: str, *, allow_stable_active_status: bool = False) -> bool:
        prompt_text = effective_active_prompt_text(snapshot)
        if not prompt_text and not _has_visible_empty_prompt(snapshot):
            return False
        region = current_prompt_region(snapshot)
        if (
            not allow_stable_active_status
            and re.search(_ACTIVE_STATUS_PATTERN, region, re.IGNORECASE)
        ):
            return False
        prompt_index = max(region.rfind("\n›"), region.rfind("›"))
        prompt_tail = region[prompt_index:] if prompt_index >= 0 else region
        if (
            not allow_stable_active_status
            and re.search(_ACTIVE_STATUS_PATTERN, prompt_tail, re.IGNORECASE)
        ):
            return False
        return True

    def _mark_nudge_attempt(self, delivery: str) -> None:
        self.nudge_count += 1
        self.nudge_cooldown_until = max(
            self.nudge_cooldown_until,
            self.clock() + max(0.0, float(self.period or 0.0)),
        )
        self._emit("wizard.loop.nudge_sent", {
            "delivery": delivery,
            "nudge": self.nudge,
            "cooldown_until": float(self.nudge_cooldown_until),
            "at": time.time(),
        })

    def _nudge_cooldown_active(self, snapshot: str) -> bool:
        if self.clock() >= self.nudge_cooldown_until:
            return False
        prompt_text = effective_active_prompt_text(snapshot)
        if prompt_text and _is_loop_owned_prompt_text(prompt_text, self.nudge):
            return False
        return True

    def _inject_nudge(self, *, submit_stale_active: bool = False) -> bool:
        snapshot = self.observer()
        prompt_text = effective_active_prompt_text(snapshot)
        if self._nudge_cooldown_active(snapshot):
            self._status(f"Skip {self.nudge!r}; nudge cooldown active")
            self._emit("wizard.loop.nudge_suppressed", {
                "reason": "cooldown",
                "cooldown_until": float(self.nudge_cooldown_until),
                "at": time.time(),
            })
            self._record("nudge_cooldown_wait")
            return False
        if prompt_text and _is_loop_owned_prompt_text(prompt_text, self.nudge):
            if _has_repeated_loop_owned_prompt_text(snapshot, self.nudge):
                if self.prompt_clear_keys:
                    self._status("Clear repeated queued loop nudge")
                    self._send_keys(self.prompt_clear_keys)
                prompt_text = ""
            elif _snapshot_has_active_status(snapshot) and not submit_stale_active:
                self._status(f"Keep queued {self.nudge!r}; active work still visible")
                self._emit("wizard.loop.nudge_pending", {
                    "reason": "active_status",
                    "nudge": self.nudge,
                    "at": time.time(),
                })
                self._record("active_work_queued_nudge_pending")
                return False
        if prompt_text and _is_loop_owned_prompt_text(prompt_text, self.nudge):
            self._status(f"Type {self.nudge!r} by submitting queued prompt")
            self._send_keys("{ENTER}")
            self._mark_nudge_attempt("submit_queued_prompt")
            return True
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
        self._mark_nudge_attempt("injector")
        return True

    def tick(self) -> str:
        """Run one sleep→observe→decide cycle and return the event kind.

        Wraps the legacy `_tick_impl` so we can emit the
        `wizard.loop.tick.complete` telemetry signal exactly once per
        tick regardless of which return path fires inside the
        decision tree. Behavior of the legacy impl is unchanged.
        """
        tick_start = self.clock()
        event = self._tick_impl()
        try:
            duration_ms = int(max(0.0, self.clock() - tick_start) * 1000)
        except Exception:
            duration_ms = 0
        self._emit("wizard.loop.tick.complete", {
            "event_kind": event,
            "duration_ms": duration_ms,
            "nudge_count": int(self.nudge_count),
            "menu_answer_count": int(self.menu_answer_count),
        })
        return event

    def _tick_impl(self) -> str:
        first_observation = self.baseline is None
        if self.baseline is None:
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            initial_age = max(0.0, float(self.initial_silence_age or 0.0))
            if (
                self._looks_like_idle_prompt(self.baseline, allow_stable_active_status=True)
                and not self._looks_like_idle_prompt(self.baseline)
            ):
                initial_age = 0.0
            self.silence_start = self.clock() - initial_age
            self._record("baseline")

        initial_check_age = max(0.0, float(self.initial_silence_age or 0.0))
        if (
            self.baseline is not None
            and self._looks_like_idle_prompt(self.baseline, allow_stable_active_status=True)
            and not self._looks_like_idle_prompt(self.baseline)
        ):
            initial_check_age = 0.0
        initial_check_threshold = min(
            self.effective_poll_period(),
            max(0.0, float(self.prompt_idle_timeout or 0.0)),
        )
        poll_delay = self.effective_poll_period()
        if self.baseline is not None and self._looks_like_idle_prompt(self.baseline, allow_stable_active_status=True):
            prompt_delay = max(0.0, float(self.prompt_idle_timeout or 0.0))
            if prompt_delay > 0.0:
                poll_delay = min(poll_delay, prompt_delay)

        if first_observation and initial_check_age >= initial_check_threshold:
            current = self.baseline
        else:
            self.sleep_fn(poll_delay)
            current = self.observer()
        terminal_state = classify_terminal_state(current, self.menu_detector, self.provider)
        # Fix 4: post-wake retry — even before the rate_limit check, if a
        # prior recovery armed a 5-min retry and the snapshot hasn't budged
        # since wake, send the nudge again. This catches both delivery
        # failures and stale-limit cases where the first nudge wasn't
        # absorbed.
        if (
            self.post_wake_retry_at is not None
            and self.clock() >= self.post_wake_retry_at
        ):
            if current == (self.post_wake_baseline or ""):
                self._status(f"Post-wake retry: type {self.nudge!r} again")
                self.injector(self.nudge)
                self.nudge_count += 1
            self.post_wake_retry_at = None
            self.post_wake_baseline = None
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            self.silence_start = self.clock()
            self._record("post_wake_retry")
            return "post_wake_retry"
        if terminal_state == "rate_limited":
            # Fix 3: probe with one nudge before believing the limit text
            # on first detection per attach. Restored sessions and old
            # scrollback often have stale "limit reached" messages whose
            # window already cleared. Send one nudge, watch briefly, only
            # commit to the long sleep if the snapshot doesn't move.
            if not self.rate_limit_probed:
                self.rate_limit_probed = True
                self._status(f"Rate-limit probe: type {self.nudge!r} once before sleep")
                self.injector(self.nudge)
                self.nudge_count += 1
                latest = self._wait_for_snapshot_change(
                    current,
                    timeout=min(self.prompt_idle_timeout or 30.0, 30.0),
                    poll_period=1.0,
                )
                if latest != current:
                    # Probe succeeded — limit text was stale.
                    self.baseline = latest
                    self._refresh_menu_tracking(self.baseline)
                    self.silence_start = self.clock()
                    self._record("rate_limit_probe_cleared")
                    return "rate_limit_probe_cleared"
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
            # A genuine interrupt-recovery counts as progress; clear the
            # rate-limit probe gate so a future limit hit gets a fresh
            # probe pass.
            self.rate_limit_probed = False
            self._record("interrupted_recovered")
            return "interrupted_recovered"
        if terminal_state == "process_exited":
            self.baseline = current
            self._refresh_menu_tracking(current)
            self.plan_mode_first_seen = None
            self.silence_start = self.clock()
            self._emit("wizard.loop.process_exited", {
                "at": time.time(),
            })
            self._record("process_exited_wait")
            return "process_exited_wait"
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
        if terminal_state == "question" and self.menu_detector is not None:
            self._refresh_menu_tracking(current)
            decision = self._menu_answer_due()
            if decision is not None:
                self._apply_menu_decision(decision, current)
                self.baseline = self.observer()
                self._refresh_menu_tracking(self.baseline)
                self.silence_start = self.clock()
                self._record("menu_answered")
                return "menu_answered"
            self.baseline = current
            self.silence_start = self.clock()
            self._record("menu_waiting")
            return "menu_waiting"
        # Authoritative idle signal from Claude's Stop/UserPromptSubmit hooks
        # MUST be consulted BEFORE the snapshot-changed check below — Claude's
        # animated footer (✱ N% context, elapsed timer) ticks every read, so
        # _same_effective_snapshot returned False every tick and the loop
        # never reached the prompt-idle fast path. The hook signal answers
        # "did Claude actually finish?" definitively. Skip for special states
        # (picker, trust prompt, etc.) where injecting "go on" is wrong even
        # if Stop fired earlier in the conversation.
        if terminal_state not in {
            "resume_picker", "no_resume_targets", "trust_prompt",
            "approval_prompt", "no_codex", "no_claude", "rate_limited",
        }:
            signal_event = self._consume_idle_signal()
            if signal_event is not None:
                return signal_event
        if not self._same_effective_snapshot(current):
            self.baseline = current
            self._refresh_menu_tracking(current)
            self.plan_mode_first_seen = None
            self.silence_start = self.clock()
            # Snapshot changed — agent is making progress; clear the
            # rate-limit probe gate so a future limit hit gets a fresh
            # probe + sleep cycle.
            self.rate_limit_probed = False
            self._record("changed")
            return "changed"

        if terminal_state == "no_codex":
            self.baseline = current
            self._refresh_menu_tracking(current)
            self.plan_mode_first_seen = None
            self.silence_start = self.clock()
            self._record("no_codex_wait")
            return "no_codex_wait"
        if terminal_state == "no_resume_targets":
            # Fix 6: agent was launched in --resume but no saved sessions
            # exist. Without intervention the loop spins forever in the
            # picker. Send Ctrl+C once to exit; on the next tick the
            # tab will be at a plain pwsh prompt (`no_codex`) or restart
            # claude/codex from a fresh state.
            self._status("No resume targets visible; sending Ctrl+C to exit picker")
            self._send_keys("^c")
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            self.silence_start = self.clock()
            self._record("no_resume_targets_exit")
            return "no_resume_targets_exit"
        if terminal_state == "resume_picker":
            self.baseline = current
            self._refresh_menu_tracking(current)
            self.plan_mode_first_seen = None
            self.silence_start = self.clock()
            self._emit("wizard.loop.resume_picker_held", {
                "at": time.time(),
            })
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

        # Hook signal already consulted above (before the snapshot-changed
        # check). Fall through to the regex-based TUI prompt-idle path —
        # this is the legacy fallback for sessions where the Stop hook
        # hasn't fired yet (first response of a fresh tab) or for non-loop
        # sessions where WIZARD_LOOP_SIGNAL_DIR is unset.

        # Fall back to TUI-based prompt-idle detection. An unchanged
        # ready prompt is a stronger
        # idle signal than generic silence, so do not wait the full
        # production period before continuing a resumed session that has
        # returned to input.
        if self.silence_start is None:
            self.silence_start = self.clock()
        silence_duration = self.clock() - self.silence_start
        idle_prompt_timeout = min(self.period, max(0.0, self.prompt_idle_timeout))
        stable_active_prompt_timeout = max(idle_prompt_timeout, self.period)
        idle_prompt_visible = self._looks_like_idle_prompt(current)
        stable_active_prompt_visible = False
        if (
            not idle_prompt_visible
            and silence_duration >= stable_active_prompt_timeout
            and self.baseline is not None
            and self._same_effective_snapshot(current)
        ):
            # A dead Codex run can leave an old "Working/Running ... esc to
            # interrupt" line above a real input prompt. Treat that as stale
            # only after the whole effective prompt region has stopped moving.
            stable_active_prompt_visible = self._looks_like_idle_prompt(
                current,
                allow_stable_active_status=True,
            )
        if (
            (idle_prompt_visible and silence_duration >= idle_prompt_timeout)
            or (stable_active_prompt_visible and silence_duration >= stable_active_prompt_timeout)
        ):
            if not stable_active_prompt_visible and self._freshness_says_recent_activity(current):
                self.silence_start = self.clock()
                self._record("activity_detected_via_pwsh")
                return "activity_detected_via_pwsh"
            nudge_sent = self._inject_nudge(submit_stale_active=stable_active_prompt_visible)
            self.baseline = self.observer()
            self._refresh_menu_tracking(self.baseline)
            self.silence_start = self.clock()
            if nudge_sent:
                self._record("prompt_idle_injected")
                return "prompt_idle_injected"
            return self.last_event
        if silence_duration < self.period:
            self._record("silent_wait")
            return "silent_wait"

        if self._freshness_says_recent_activity(current):
            # pwsh's status.extended says the runspace OR console buffer
            # changed in the last `period` seconds → suppress the nudge,
            # treat this as a "changed" event for the silence timer.
            self.silence_start = self.clock()
            self._record("activity_detected_via_pwsh")
            return "activity_detected_via_pwsh"
        nudge_sent = self._inject_nudge()
        # Refresh the baseline so our own typing does not register as new
        # output on the next tick.
        self.baseline = self.observer()
        self._refresh_menu_tracking(self.baseline)
        self.silence_start = self.clock()
        if nudge_sent:
            self._record("injected")
            return "injected"
        return self.last_event

    def _consume_idle_signal(self) -> Optional[str]:
        """Check the per-session idle/busy hook signal.

        Returns the event-name string (matching the existing tick taxonomy)
        when the signal answers definitively, or None to fall back to TUI
        prompt-idle classification. The signal is authoritative when present:
        - busy.json newer than idle.json → never nudge, reset silence
        - idle.json newer AND age >= prompt_idle_timeout → inject "go on"
        - idle.json newer but too fresh → record waiting state, no nudge

        When the signal directory is unset or no hook has fired yet, return
        None and let the caller use the regex-based TUI path.
        """
        if not self.idle_signal_dir:
            return None
        signal = _read_loop_idle_signal(self.idle_signal_dir)
        if signal is None:
            return None
        state, mtime = signal
        if state == "busy":
            self.silence_start = self.clock()
            self._record("hook_busy")
            return "hook_busy"
        # state == "idle"
        idle_age = max(0.0, time.time() - mtime)
        if idle_age < max(0.0, float(self.prompt_idle_timeout or 0.0)):
            self._record("hook_idle_waiting")
            return "hook_idle_waiting"
        nudge_sent = self._inject_nudge()
        try:
            self.baseline = self.observer()
        except Exception:
            pass
        self._refresh_menu_tracking(self.baseline or "")
        self.silence_start = self.clock()
        if nudge_sent:
            self._record("hook_idle_injected")
            return "hook_idle_injected"
        return self.last_event

    def _freshness_says_recent_activity(self, current_snapshot: str) -> bool:
        """Consult the wizard pwsh freshness probe; return True when pwsh
        reports activity within `period` seconds. False when no probe is
        wired or when pwsh says the runspace has been idle longer.
        """
        if self.freshness_probe is None:
            return False
        if self._looks_like_idle_prompt(current_snapshot):
            # A visible idle agent prompt is stronger evidence than the
            # wizard-pwsh control pipe's lastRequestAt timestamp. Control
            # reads/status probes can be recent while the agent itself is
            # stale and waiting for input.
            return False
        # Hash a normalized suffix so spinner timers, status footers, and
        # right-edge residue do not look like real agent progress.
        tail = _normalize_snapshot_for_change_detection(current_snapshot or "")[-4096:]
        try:
            import hashlib
            buffer_hash = hashlib.md5(tail.encode("utf-8", errors="replace")).hexdigest()
        except Exception:
            buffer_hash = None
        try:
            age = self.freshness_probe(buffer_hash)
        except Exception:
            return False
        if age is None:
            return False
        recent = age < self.period
        if recent:
            self._emit("wizard.loop.idle_suppressed", {
                "age_s": float(age),
                "period_s": float(self.period),
                "at": time.time(),
            })
        return recent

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


def resolve_period(cli_period: float, provider: str = "codex") -> float:
    """Clamp ``--period`` for provider safety and the Team App watchdog.

    Claude floor: even if a launcher passes ``-Period 5``, ``provider=claude``
    raises the floor to ``CLAUDE_MIN_PERIOD`` (default 120 s, override via
    ``WIZARD_LOOP_CLAUDE_MIN_PERIOD``). Continuation prompts below this
    thrash the Anthropic 5-minute prompt-cache TTL and burn rate limit
    without producing useful work.

    When ``WIZARD_TEAM_APP_MANAGED=1``, the Team App's stall-recovery thread
    will kill Codex after ``kStalledRunRecoveryIdleMs = 120 s``. We cap at
    ``TEAM_APP_MAX_PERIOD = 90 s`` so the nudge always fires first. The
    Team-App cap takes precedence over the Claude floor when both apply
    (clamp first to floor, then to ceiling).
    """
    if str(provider).casefold() == "claude":
        floor = _claude_min_period()
        if floor > 0:
            cli_period = max(cli_period, floor)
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


def _loop_control_pipe_name(session_id: str) -> str:
    """Deterministic wizard-pwsh pipe name for a managed loop session."""
    safe = "".join(
        ch if ch.isalnum() or ch in {"-", "_"} else "-"
        for ch in str(session_id or "").strip()
    ).strip("-")
    return f"wizard-loop-{safe or 'session'}"


def _loop_signal_dir(session_id: str) -> str:
    """Per-session directory for the idle/busy hook signal files.

    The Claude ``Stop``/``UserPromptSubmit`` hooks write ``idle.json`` and
    ``busy.json`` here so the IdleWatchLoop can detect idle state from the
    most recent mtime instead of regex-classifying the rendered TUI.
    """
    safe = "".join(
        ch if ch.isalnum() or ch in {"-", "_"} else "-"
        for ch in str(session_id or "").strip()
    ).strip("-") or "session"
    base = os.environ.get("LOCALAPPDATA", "").strip()
    if base:
        return os.path.join(base, "WizardLoops", safe)
    return os.path.join(os.path.expanduser("~"), ".wizard", "loops", safe)


def _read_loop_idle_signal(signal_dir: str) -> tuple[str, float] | None:
    """Return ('idle'|'busy', mtime) based on which hook fired most recently.

    Returns None if the signal directory has neither file yet — the loop then
    falls back to TUI-based prompt-idle detection so a fresh session that
    hasn't hit a Stop event yet still works.
    """
    if not signal_dir:
        return None
    try:
        idle_path = os.path.join(signal_dir, "idle.json")
        busy_path = os.path.join(signal_dir, "busy.json")
        idle_m = os.path.getmtime(idle_path) if os.path.exists(idle_path) else 0.0
        busy_m = os.path.getmtime(busy_path) if os.path.exists(busy_path) else 0.0
    except OSError:
        return None
    if idle_m == 0.0 and busy_m == 0.0:
        return None
    if idle_m >= busy_m:
        return ("idle", idle_m)
    return ("busy", busy_m)


def _wizard_tab_color(provider: str, session_id: str, title: str) -> str:
    seed = f"{provider or ''}\n{session_id or ''}\n{title or ''}".encode("utf-8")
    digest = hashlib.sha256(seed).digest()
    hue = int.from_bytes(digest[:2], "little") % 360
    saturation = 0.58 + ((digest[2] % 18) / 100.0)
    lightness = 0.38 + ((digest[3] % 14) / 100.0)

    chroma = (1.0 - abs((2.0 * lightness) - 1.0)) * saturation
    h_prime = hue / 60.0
    x = chroma * (1.0 - abs((h_prime % 2.0) - 1.0))
    if h_prime < 1.0:
        red1, green1, blue1 = chroma, x, 0.0
    elif h_prime < 2.0:
        red1, green1, blue1 = x, chroma, 0.0
    elif h_prime < 3.0:
        red1, green1, blue1 = 0.0, chroma, x
    elif h_prime < 4.0:
        red1, green1, blue1 = 0.0, x, chroma
    elif h_prime < 5.0:
        red1, green1, blue1 = x, 0.0, chroma
    else:
        red1, green1, blue1 = chroma, 0.0, x
    match = lightness - (chroma / 2.0)
    red = round((red1 + match) * 255)
    green = round((green1 + match) * 255)
    blue = round((blue1 + match) * 255)
    return f"#{red:02X}{green:02X}{blue:02X}"


def _powershell_encoded_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _wizard_pwsh_candidate_paths() -> list[Path]:
    candidates: list[Path] = []
    explicit = os.environ.get("WIZARD_PWSH_EXE", "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    userprofile = os.environ.get("USERPROFILE", "")
    if userprofile:
        home = Path(userprofile)
        candidates.extend(
            [
                home
                / "Documents"
                / "GitHub"
                / "PowerShell"
                / "src"
                / "powershell-win-core"
                / "bin"
                / "Release"
                / "net11.0"
                / "win7-x64"
                / "publish"
                / "pwsh.exe",
                home
                / "Documents"
                / "GitHub"
                / "PowerShell"
                / "src"
                / "powershell-win-core"
                / "bin"
                / "Debug"
                / "net11.0"
                / "win7-x64"
                / "publish"
                / "pwsh.exe",
                home / "bin" / "pwsh.exe",
            ]
        )
    return candidates


def _wizard_pwsh_has_managed_terminal_features(path_text: str) -> bool:
    """Check the published Wizard module next to pwsh.exe for required tab features."""
    try:
        module_script = (
            Path(path_text).expanduser().resolve().parent
            / "Modules"
            / "Microsoft.PowerShell.Wizard"
            / "Start-WizardManagedTerminal.ps1"
        )
    except (OSError, ValueError):
        return True
    if not module_script.is_file():
        return True
    try:
        text = module_script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    return (
        "WtTabColor" in text and
        "PSModuleAnalysisCachePath" in text and
        "--tabColor" in text
    )


def _is_wizard_pwsh_executable(path_text: str) -> bool:
    raw = str(path_text or "").strip()
    if not raw:
        return False
    try:
        normalized = os.path.normcase(os.path.normpath(str(Path(raw).expanduser())))
    except (OSError, ValueError):
        normalized = os.path.normcase(os.path.normpath(raw))
    userprofile = os.environ.get("USERPROFILE", "")
    if userprofile:
        user_bin = os.path.normcase(os.path.normpath(str(Path(userprofile) / "bin" / "pwsh.exe")))
        if normalized == user_bin:
            return True
    marker = os.path.normcase(os.path.normpath(r"Documents\GitHub\PowerShell"))
    return marker in normalized and normalized.endswith(os.path.normcase(os.path.normpath(r"pwsh.exe")))


def _default_wizard_pwsh_exe() -> str:
    explicit = os.environ.get("WIZARD_PWSH_EXE", "").strip()
    explicit_path = Path(explicit).expanduser() if explicit else None
    if explicit_path is not None:
        explicit_text = str(explicit_path)
        try:
            explicit_exists = explicit_path.is_file()
        except OSError:
            explicit_exists = False
        if _is_wizard_pwsh_executable(explicit_text) or not explicit_exists:
            return explicit_text

    for candidate in _wizard_pwsh_candidate_paths():
        if explicit_path is not None and candidate == explicit_path:
            continue
        candidate_text = str(candidate)
        if (
            candidate.is_file() and
            _is_wizard_pwsh_executable(candidate_text) and
            _wizard_pwsh_has_managed_terminal_features(candidate_text)
        ):
            return candidate_text
    return ""


def _pwsh_command_with_control_env(pwsh_exe: str, launch_script: str) -> list[str]:
    return [pwsh_exe, "-NoLogo", "-EncodedCommand", _powershell_encoded_command(launch_script)]


def _cmd_env_wrapper(command: Sequence[str]) -> list[str]:
    command_text = subprocess.list2cmdline(list(command))
    return ["cmd.exe", "/d", "/c", f"set WIZARD_PWSH_CONTROL=1&& {command_text}"]


def resolve_wt_exe() -> Optional[str]:
    """Locate Windows Terminal's `wt.exe`. Returns None when unavailable.

    Tested on Windows only — non-nt platforms always return None so the
    legacy CREATE_NEW_CONSOLE path remains the fallback. On Windows the
    Store-installed Windows Terminal lives under
    ``%LOCALAPPDATA%\\Microsoft\\WindowsApps\\wt.exe``; PATH usually
    already includes that directory, but the explicit fallback guards
    against shells that strip WindowsApps from PATH (e.g. Git Bash on
    older configurations).
    """
    if os.name != "nt":
        return None
    explicit = os.environ.get("WIZARD_WT_EXE", "").strip()
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        return None
    import shutil as _shutil
    found = _shutil.which("wt.exe") or _shutil.which("wt")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidate = Path(local_app) / "Microsoft" / "WindowsApps" / "wt.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _resolve_wt_window_name(loop_args: Sequence[str]) -> str:
    """Pick the wt.exe `-w` target for new-tab spawns.

    Precedence: `--wt-window <name>` arg, then WIZARD_LOOP_WT_WINDOW env,
    then DEFAULT_LOOP_WT_WINDOW. A named window means subsequent loops join
    the same window as additional tabs (anti-pattern #5).
    """
    explicit = _loop_option_value(loop_args, "--wt-window")
    if explicit:
        return explicit
    env_value = (os.environ.get("WIZARD_LOOP_WT_WINDOW") or "").strip()
    if env_value:
        return env_value
    return DEFAULT_LOOP_WT_WINDOW


def _loop_uses_wt_tabs(loop_args: Sequence[str]) -> bool:
    """Return whether wrapper-level loop launch should use WT tabs.

    This covers explicit named-window tabs. The normal in-Windows-Terminal
    default is handled by _loop_uses_current_wt_window(), which targets `-w 0`
    and then writes through the exact wizard-pwsh pipe instead of relying on a
    tab-level HWND.
    """
    if _loop_option_value(loop_args, "--wt-window") is not None:
        return True
    raw = (os.environ.get("WIZARD_LOOP_USE_WT_TABS") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _console_window_class_name() -> str:
    if os.name != "nt":
        return ""
    try:
        import ctypes

        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if not hwnd:
            return ""
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(hwnd, buf, len(buf))
        return str(buf.value or "")
    except Exception:
        return ""


def _running_inside_windows_terminal_tab() -> bool:
    """Return True only for a real Windows Terminal-hosted console tab.

    A standalone PowerShell launched from Windows Terminal can inherit
    WT_SESSION, but `wt -w 0` from that process targets the parent/current WT
    window, not the standalone console. Windows Terminal-hosted shells expose a
    PseudoConsoleWindow; conhost/new-console shells do not.
    """
    if os.name != "nt":
        return False
    if not os.environ.get("WT_SESSION"):
        return False
    return _console_window_class_name() == "PseudoConsoleWindow"


def _loop_uses_current_wt_window(loop_args: Sequence[str]) -> bool:
    """Return whether launch should target the controller's WT window."""
    if os.name != "nt":
        return False
    if _loop_has_flag(loop_args, "--new-window"):
        return False
    if _loop_option_value(loop_args, "--wt-window") is not None:
        return False
    raw = (os.environ.get("WIZARD_LOOP_USE_CURRENT_WT") or "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    return _running_inside_windows_terminal_tab()


def _build_wt_new_tab_command(
    *,
    pwsh_exe: str,
    launch_script: str,
    title: str,
    cwd: str,
    wt_window: str,
    wt_exe: str,
    tab_color: str = "",
) -> list[str]:
    """Construct `wt.exe -w <window> new-tab -d <cwd> --title T pwsh ...`.

    Uses a named wt window so re-runs land as new tabs in the same window
    instead of creating fresh terminal windows for every loop. The pwsh
    invocation reuses the same encoded-command transport as the legacy
    new-console path so WIZARD_PWSH_CONTROL bootstrap is identical.
    """
    inner = _pwsh_command_with_control_env(pwsh_exe, launch_script)
    return [
        wt_exe,
        "-w",
        wt_window,
        "new-tab",
        "-d",
        cwd or os.getcwd(),
        "--title",
        title,
        *(
            ["--tabColor", tab_color]
            if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(tab_color or ""))
            else []
        ),
        *inner,
    ]


def _build_loop_controller_rehost_command(
    *,
    command_name: str,
    child_args: Sequence[str],
    loop_args: Sequence[str],
    cwd: str,
    wt_window: str,
    wt_exe: str,
    pwsh_exe: str,
    title: str,
) -> list[str]:
    argv = [str(command_name), *[str(arg) for arg in child_args], "loop", *[str(arg) for arg in loop_args]]
    quoted_args = ", ".join(_powershell_single_quote(arg) for arg in argv[1:])
    invoke = f"& {_powershell_single_quote(argv[0])}"
    if quoted_args:
        invoke += f" @({quoted_args})"
    script = "; ".join([
        "$env:WIZARD_LOOP_REHOSTED = '1'",
        "$env:WIZARD_LOOP_USE_CURRENT_WT = '1'",
        "$env:WIZARD_PWSH_CONTROL = '1'",
        "Remove-Item -LiteralPath Env:WIZARD_PWSH_CONTROL_PIPE -ErrorAction SilentlyContinue",
        f"Set-Location -LiteralPath {_powershell_single_quote(cwd or os.getcwd())}",
        invoke,
    ])
    return [
        wt_exe,
        "-w",
        wt_window,
        "new-tab",
        "-d",
        cwd or os.getcwd(),
        "--title",
        title,
        "--tabColor",
        _wizard_tab_color("controller", wt_window, title),
        pwsh_exe,
        "-NoLogo",
        "-NoExit",
        "-EncodedCommand",
        _powershell_encoded_command(script),
    ]


def _should_rehost_loop_controller(loop_args: Sequence[str]) -> bool:
    if os.name != "nt":
        return False
    if os.environ.get("WIZARD_LOOP_REHOSTED") == "1":
        return False
    if _loop_has_flag(loop_args, "--new-window"):
        return False
    return not _running_inside_windows_terminal_tab()


def _rehost_loop_controller_in_wt(
    *,
    command_name: str,
    child_args: Sequence[str],
    loop_args: Sequence[str],
    env: Optional[dict[str, str]],
    wt_window: str,
    wt_exe: str,
    popen_factory: Optional[Callable[..., subprocess.Popen]] = None,
) -> bool:
    launch_env = dict(os.environ)
    if env:
        launch_env.update(env)
    launch_env["WIZARD_LOOP_REHOSTED"] = "1"
    launch_env["WIZARD_LOOP_USE_CURRENT_WT"] = "1"
    launch_env.setdefault("WIZARD_PWSH_CONTROL", "1")
    launch_env.pop("WIZARD_PWSH_CONTROL_PIPE", None)
    command = _build_loop_controller_rehost_command(
        command_name=command_name,
        child_args=child_args,
        loop_args=loop_args,
        cwd=os.getcwd(),
        wt_window=wt_window,
        wt_exe=wt_exe,
        pwsh_exe=_default_wizard_pwsh_exe(),
        title=f"{_loop_title_prefix(_provider_from_loop_args(loop_args, command_name))} Controller",
    )
    try:
        launcher = popen_factory or subprocess.Popen
        launcher(command, env=launch_env)
        return True
    except Exception as exc:
        emit_loop_status(f"Unable to rehost loop controller in Windows Terminal: {exc!r}")
        return False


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


def _opens_manual_resume_picker(child_args: Sequence[str]) -> bool:
    """Return True when argv opens a resume picker that needs user choice."""
    args = [str(item) for item in child_args]
    for index, token in enumerate(args):
        if token == "resume":
            if index + 1 >= len(args):
                return True
            target = args[index + 1]
            return target == "loop" or target.startswith("-")
        if token in {"--resume", "-r"}:
            if index + 1 >= len(args):
                return True
            target = args[index + 1]
            return target.startswith("-")
    return False


def _permissions_bootstrap_detector(snapshot: str) -> Optional[MenuDecision]:
    decision = default_menu_detector(snapshot)
    if decision is None:
        return None
    if decision.kind in {"trust", "sandbox_setup", "permission", "permissions_profile"}:
        return decision
    return None


def _cmdlet_spawn_enabled() -> bool:
    """Default-on gate for `Start-WizardManagedTerminal` shell-out.

    Returns True unless `WIZARD_USE_MANAGED_TERMINAL_CMDLET=0` is set
    explicitly. Normal runtime callers fail closed on cmdlet failure so
    loops do not silently fall back to a stock shell.
    """
    if os.name != "nt":
        return False  # cmdlet ships only on Windows
    raw = (os.environ.get("WIZARD_USE_MANAGED_TERMINAL_CMDLET") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return True


def _spawn_via_cmdlet(
    *,
    provider: str,
    child_args: Sequence[str],
    session_id: str,
    title: str,
    cwd: str,
    wt_window: str,
    new_window: bool,
    extra_env: dict[str, str],
    current_window: bool = False,
) -> Optional[dict[str, object]]:
    """Shell out to `Start-WizardManagedTerminal` for the spawn.

    Returns the parsed cmdlet result on success, None on any failure
    (cmdlet missing, pwsh not on PATH, JSON parse error, non-zero
    exit). Normal runtime callers treat None as a hard launch failure
    instead of silently falling back to a stock shell.
    """
    pwsh_exe = _default_wizard_pwsh_exe()
    if not pwsh_exe:
        return None
    extra_env = dict(extra_env or {})
    analysis_cache = (
        extra_env.get("PSModuleAnalysisCachePath") or
        os.environ.get("PSModuleAnalysisCachePath") or
        ""
    ).strip()
    if analysis_cache:
        extra_env.setdefault("PSModuleAnalysisCachePath", analysis_cache)
        try:
            Path(analysis_cache).parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    quoted_args = ", ".join(_powershell_single_quote(arg) for arg in child_args)
    args_expr = f"@({quoted_args})" if quoted_args else "@()"
    parts = [
        "Start-WizardManagedTerminal",
        f"-Provider {_powershell_single_quote(provider)}",
        f"-ChildArgs {args_expr}",
        f"-SessionId {_powershell_single_quote(session_id)}",
        f"-Title {_powershell_single_quote(title)}",
        f"-Cwd {_powershell_single_quote(cwd)}",
        f"-PwshExe {_powershell_single_quote(pwsh_exe)}",
    ]
    if new_window:
        parts.append("-NewWindow")
    elif current_window:
        parts.append("-CurrentWindow")
    else:
        parts.append(f"-WtWindow {_powershell_single_quote(wt_window)}")
    if extra_env:
        env_pairs = "; ".join(
            f"{_powershell_single_quote(k)} = {_powershell_single_quote(v)}"
            for k, v in extra_env.items()
        )
        parts.append(f"-Env @{{{env_pairs}}}")
    invoke = " ".join(parts) + " | ConvertTo-Json -Compress -Depth 6"
    run_env = dict(os.environ)
    if analysis_cache:
        run_env.setdefault("PSModuleAnalysisCachePath", analysis_cache)
    try:
        spawn_timeout = float(os.environ.get("WIZARD_MANAGED_TERMINAL_SPAWN_TIMEOUT", "60") or "60")
    except ValueError:
        spawn_timeout = 60.0
    try:
        completed = subprocess.run(
            [pwsh_exe, "-NoLogo", "-NoProfile", "-Command", invoke],
            capture_output=True,
            text=True,
            env=run_env,
            timeout=spawn_timeout,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None
    if completed.returncode != 0:
        return None
    raw = (completed.stdout or "").strip()
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _launch_pwsh_for_loop(
    child_args: Sequence[str],
    *,
    env: Optional[dict[str, str]] = None,
    command_name: str = DEFAULT_LAUNCH_COMMAND,
    provider: str = "codex",
    title: Optional[str] = None,
    visible_terminal: bool = False,
    popen_factory: Optional[Callable[..., subprocess.Popen]] = None,
    new_window: bool = False,
    current_window: bool = False,
    wt_window: str = DEFAULT_LOOP_WT_WINDOW,
    wt_exe_resolver: Optional[Callable[[], Optional[str]]] = None,
) -> dict[str, object]:
    """Launch a fresh pwsh+agent session, preferring a Windows Terminal tab.

    When launched from Windows Terminal the wrapper targets `wt.exe -w 0
    new-tab`, placing the controlled session beside the loop controller. Named
    WT windows remain available through ``--wt-window``. Caller can force the
    legacy single-window CREATE_NEW_CONSOLE path with ``new_window=True`` (or
    the loop CLI's ``--new-window`` flag), and non-Windows platforms always use
    the legacy path.
    """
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
    pwsh_exe = _default_wizard_pwsh_exe()
    # Default path 2026-04-29: shell out to `Start-WizardManagedTerminal`
    # in the wizard PowerShell module. This is the preferred controlled-
    # session launcher because the target shell owns a native control pipe
    # from process startup. Kill-switch: `WIZARD_USE_MANAGED_TERMINAL_CMDLET=0`.
    # On cmdlet failure we fail closed in the normal runtime path. A fallback
    # through stock shells or cmd.exe can create a tab that looks alive but
    # cannot receive exact wizard-pwsh delivery.
    if popen_factory is None and _cmdlet_spawn_enabled():
        cmdlet_env = {
            str(key): str(value)
            for key, value in (env or {}).items()
            if os.environ.get(str(key)) != str(value)
        }
        if os.name == "nt":
            cmdlet_env["WIZARD_PWSH_CONTROL"] = "1"
            cmdlet_env["WIZARD_PWSH_CONTROL_PIPE"] = _loop_control_pipe_name(str(session["session_id"]))
        # Per-session idle/busy signal: claude_loop_idle_hook reads
        # WIZARD_LOOP_SESSION_ID/SIGNAL_DIR and writes idle.json/busy.json
        # on Stop/UserPromptSubmit. The IdleWatchLoop polls those mtimes
        # instead of regex-matching the rendered TUI.
        cmdlet_env["WIZARD_LOOP_SESSION_ID"] = str(session["session_id"])
        cmdlet_env["WIZARD_LOOP_SIGNAL_DIR"] = _loop_signal_dir(str(session["session_id"]))
        cmdlet_result = _spawn_via_cmdlet(
            provider=provider,
            child_args=list(child_args),
            session_id=str(session["session_id"]),
            title=launch_title,
            cwd=os.getcwd(),
            wt_window=wt_window,
            new_window=new_window,
            extra_env=cmdlet_env,
            current_window=current_window,
        )
        if cmdlet_result is not None:
            cmdlet_pid = int(cmdlet_result.get("Pid") or cmdlet_result.get("pid") or 0)
            cmdlet_channel = str(cmdlet_result.get("Channel") or cmdlet_result.get("channel") or "")
            cmdlet_window = str(cmdlet_result.get("WtWindow") or cmdlet_result.get("wtWindow") or "")
            cmdlet_hwnd = cmdlet_result.get("Hwnd") or cmdlet_result.get("hwnd") or cmdlet_result.get("WindowHwnd")
            cmdlet_pipe = str(cmdlet_result.get("Pipe") or cmdlet_result.get("pipe") or "").strip()
            cmdlet_display_host = str(
                cmdlet_result.get("TerminalDisplayHost") or
                cmdlet_result.get("terminalDisplayHost") or
                cmdlet_result.get("DisplayHost") or
                cmdlet_result.get("displayHost") or
                ""
            ).strip()
            cmdlet_wt_exe = str(cmdlet_result.get("WtExe") or cmdlet_result.get("wtExe") or "").strip()
            cmdlet_wt_window_target = str(
                cmdlet_result.get("WtWindowTarget") or
                cmdlet_result.get("wtWindowTarget") or
                cmdlet_window
            ).strip()
            cmdlet_wt_tab_title = str(
                cmdlet_result.get("WtTabTitle") or
                cmdlet_result.get("wtTabTitle") or
                launch_title
            ).strip()
            cmdlet_wt_tab_color = str(
                cmdlet_result.get("WtTabColor") or
                cmdlet_result.get("wtTabColor") or
                ""
            ).strip()
            cmdlet_wt_commandline = str(
                cmdlet_result.get("WtCommandLine") or
                cmdlet_result.get("wtCommandLine") or
                ""
            ).strip()
            cmdlet_shell_executable = str(
                cmdlet_result.get("ShellExecutable") or
                cmdlet_result.get("shellExecutable") or
                cmdlet_result.get("PwshExe") or
                cmdlet_result.get("pwshExe") or
                pwsh_exe
            ).strip()
            cmdlet_analysis_cache = str(
                cmdlet_result.get("PSModuleAnalysisCachePath") or
                cmdlet_result.get("psModuleAnalysisCachePath") or
                cmdlet_result.get("AnalysisCachePath") or
                cmdlet_result.get("analysisCachePath") or
                ""
            ).strip()
            cmdlet_analysis_cache_source = str(
                cmdlet_result.get("PSModuleAnalysisCachePathSource") or
                cmdlet_result.get("psModuleAnalysisCachePathSource") or
                cmdlet_result.get("AnalysisCacheSource") or
                cmdlet_result.get("analysisCacheSource") or
                ""
            ).strip()
            cmdlet_analysis_cache_isolated = cmdlet_result.get(
                "AnalysisCacheIsolated",
                cmdlet_result.get("analysisCacheIsolated"),
            )
            if not cmdlet_display_host and str(cmdlet_channel).startswith("wt_"):
                cmdlet_display_host = "windows_terminal"
            session_updates: dict[str, object] = {
                "process_pid": cmdlet_pid,
                "state": "launch_requested",
                "spawn_mode": cmdlet_channel or "wt_new_tab",
                "wt_window_id": cmdlet_window,
                "spawn_via": "start_wizard_managed_terminal",
                "same_window": bool(current_window),
                "shell_executable": cmdlet_shell_executable,
                "shell_is_wizard_pwsh": _is_wizard_pwsh_executable(cmdlet_shell_executable),
            }
            if cmdlet_display_host:
                session_updates["terminal_display_host"] = cmdlet_display_host
            if cmdlet_shell_executable:
                session_updates["pwsh_exe"] = cmdlet_shell_executable
            if cmdlet_display_host == "windows_terminal":
                session_updates["wt_window_target"] = cmdlet_wt_window_target
                session_updates["wt_tab_title"] = cmdlet_wt_tab_title
                if cmdlet_wt_tab_color:
                    session_updates["wt_tab_color"] = cmdlet_wt_tab_color
                if cmdlet_wt_exe:
                    session_updates["wt_exe"] = cmdlet_wt_exe
                if cmdlet_wt_commandline:
                    session_updates["wt_commandline"] = cmdlet_wt_commandline
            if cmdlet_analysis_cache:
                session_updates["powershell_analysis_cache_path"] = cmdlet_analysis_cache
            if cmdlet_analysis_cache_source:
                session_updates["powershell_analysis_cache_source"] = cmdlet_analysis_cache_source
            if cmdlet_analysis_cache_isolated is not None:
                if isinstance(cmdlet_analysis_cache_isolated, str):
                    session_updates["analysis_cache_isolated"] = (
                        cmdlet_analysis_cache_isolated.strip().lower()
                        in {"1", "true", "yes", "on"}
                    )
                else:
                    session_updates["analysis_cache_isolated"] = bool(cmdlet_analysis_cache_isolated)
            if os.name == "nt":
                session_updates["loop_target_pwsh_pipe"] = cmdlet_pipe or cmdlet_env.get("WIZARD_PWSH_CONTROL_PIPE", "")
            if cmdlet_hwnd is not None:
                session_updates["hwnd"] = int(cmdlet_hwnd)
            updated = managed_terminal.update_session(
                str(session["session_id"]),
                **session_updates,
            )
            if isinstance(updated, dict):
                merged = dict(session)
                merged.update(updated)
                return merged
            return session
        managed_terminal.update_session(
            str(session["session_id"]),
            state="launch_failed",
            spawn_via="start_wizard_managed_terminal",
            launch_error="Start-WizardManagedTerminal failed; refusing legacy stock-shell fallback",
            same_window=bool(current_window),
        )
        raise RuntimeError("Start-WizardManagedTerminal failed; refusing legacy stock-shell fallback")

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
        # A loop driver may itself run inside a wizard-controlled pwsh and
        # inherit that shell's pipe. The spawned target must get a fresh pipe
        # tied to its managed session, otherwise observer/delivery calls read
        # and write the parent loop instead of the new Codex/Claude window.
        launch_env["WIZARD_PWSH_CONTROL_PIPE"] = _loop_control_pipe_name(str(session["session_id"]))
    # Per-session idle/busy signal — see _loop_signal_dir docstring + the
    # claude Stop/UserPromptSubmit hooks registered in ~/.claude/settings.json.
    launch_env["WIZARD_LOOP_SESSION_ID"] = str(session["session_id"])
    launch_env["WIZARD_LOOP_SIGNAL_DIR"] = _loop_signal_dir(str(session["session_id"]))
    popen_kwargs = {"env": launch_env}
    if os.name == "nt" and not pwsh_exe:
        managed_terminal.update_session(
            str(session["session_id"]),
            state="launch_failed",
            launch_error="Wizard PowerShell executable not found",
            same_window=bool(current_window),
        )
        raise RuntimeError("Wizard PowerShell executable not found")
    if os.name == "nt" and popen_factory is None and not _is_wizard_pwsh_executable(pwsh_exe):
        managed_terminal.update_session(
            str(session["session_id"]),
            state="launch_failed",
            launch_error=f"Refusing non-Wizard PowerShell executable: {pwsh_exe}",
            shell_executable=pwsh_exe,
            shell_is_wizard_pwsh=False,
            same_window=bool(current_window),
        )
        raise RuntimeError(f"Refusing non-Wizard PowerShell executable: {pwsh_exe}")
    wt_exe = (wt_exe_resolver or resolve_wt_exe)() if not new_window else None
    spawn_mode = "new_console"
    spawned_wt_window = ""
    if os.name == "nt" and not new_window and wt_exe:
        wt_window_target = "0" if current_window else wt_window
        wt_tab_color = _wizard_tab_color(provider, str(session["session_id"]), launch_title)
        command = _build_wt_new_tab_command(
            pwsh_exe=pwsh_exe,
            launch_script=launch_script,
            title=launch_title,
            cwd=os.getcwd(),
            wt_window=wt_window_target,
            wt_exe=wt_exe,
            tab_color=wt_tab_color,
        )
        spawn_mode = "wt_current_tab" if current_window else "wt_new_tab"
        spawned_wt_window = wt_window_target
        # wt.exe is fire-and-forget; its own pid is the launcher, the real
        # pwsh child runs under the WindowsTerminal.exe process tree.
    elif os.name == "nt" and visible_terminal:
        if hasattr(subprocess, "CREATE_NEW_CONSOLE"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        command = _pwsh_command_with_control_env(pwsh_exe, launch_script)
    else:
        if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_CONSOLE"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        command = _pwsh_command_with_control_env(pwsh_exe, launch_script) if os.name == "nt" else [pwsh_exe, "-NoLogo", "-Command", launch_script]
        if os.name == "nt":
            popen_kwargs.setdefault("creationflags", getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    proc = launcher(command, **popen_kwargs)
    session_updates = {
        "process_pid": int(getattr(proc, "pid", 0) or 0),
        "state": "launch_requested",
        "spawn_mode": spawn_mode,
        "wt_window_id": spawned_wt_window,
        "loop_target_pwsh_pipe": launch_env.get("WIZARD_PWSH_CONTROL_PIPE", ""),
        "same_window": bool(current_window),
        "shell_executable": pwsh_exe,
        "shell_is_wizard_pwsh": _is_wizard_pwsh_executable(pwsh_exe),
    }
    if os.name == "nt" and not new_window and wt_exe and spawn_mode.startswith("wt_"):
        session_updates.update({
            "terminal_display_host": "windows_terminal",
            "wt_exe": str(wt_exe),
            "wt_window_target": spawned_wt_window,
            "wt_tab_title": launch_title,
            "wt_tab_color": wt_tab_color,
            "wt_commandline": subprocess.list2cmdline([str(item) for item in command]),
            "spawn_via": "windows_terminal",
        })
    updated = managed_terminal.update_session(
        str(session["session_id"]),
        **session_updates,
    )
    if isinstance(updated, dict):
        merged = dict(session)
        merged.update(updated)
        return merged
    return session


def wait_for_window_hwnd(
    title: str,
    *,
    fallback_titles: Sequence[str] = (),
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

    lookup_titles = [title]
    for fallback in fallback_titles:
        fallback_text = str(fallback or "").strip()
        if fallback_text and fallback_text not in lookup_titles:
            lookup_titles.append(fallback_text)
    title_regexes = ["^" + re.escape(item) + "$" for item in lookup_titles]
    deadline = clock() + timeout
    last_results: dict[str, object] = {}
    while True:
        for lookup_title, title_regex in zip(lookup_titles, title_regexes):
            result = finder(title_regex)
            last_results[lookup_title] = result
            hwnd = result.get("hwnd")
            if hwnd is None:
                matches = result.get("matches") or []
                if matches:
                    hwnd = matches[0].get("hwnd")
            if hwnd is not None:
                return int(hwnd)
        if clock() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for PowerShell window {title!r}"
                f" (checked {lookup_titles!r}): {last_results!r}"
            )
        sleep_fn(poll_interval)


def _visible_windows_terminal_windows() -> list[dict[str, object]]:
    """Return visible Windows Terminal top-level windows on Windows."""
    if os.name != "nt":
        return []
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    windows: list[dict[str, object]] = []

    def _callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            class_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buf, 256)
            class_name = class_buf.value
            if class_name == "CASCADIA_HOSTING_WINDOW_CLASS":
                title_buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, title_buf, 512)
                windows.append({"hwnd": int(hwnd), "title": title_buf.value})
        except Exception:
            return True
        return True

    try:
        user32.EnumWindows(enum_proc_type(_callback), 0)
    except Exception:
        return []
    return windows


def _visible_windows_terminal_hwnds() -> list[int]:
    return [int(item["hwnd"]) for item in _visible_windows_terminal_windows()]


def _foreground_windows_terminal_hwnd() -> Optional[int]:
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        hwnd = int(user32.GetForegroundWindow())
        if not hwnd:
            return None
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        if class_buf.value != "CASCADIA_HOSTING_WINDOW_CLASS":
            return None
        return hwnd
    except Exception:
        return None


def _fallback_wt_tab_hwnd(
    session: dict[str, object],
    *,
    before_hwnds: Optional[set[int]] = None,
) -> Optional[int]:
    if str(session.get("spawn_mode") or "") != "wt_new_tab":
        return None
    windows = _visible_windows_terminal_windows()
    title = str(session.get("window_title") or "").casefold()
    if not title:
        return None
    title_matches = [
        item for item in windows
        if title in str(item.get("title") or "").casefold()
    ]
    if title_matches:
        return int(title_matches[0]["hwnd"])
    if before_hwnds is not None:
        new_windows = [
            item for item in windows
            if int(item.get("hwnd") or 0) not in before_hwnds
        ]
        if len(new_windows) == 1:
            return int(new_windows[0]["hwnd"])
    return None


def _fallback_new_window_hwnd(
    *,
    before_hwnds: set[int],
    provider: str,
) -> Optional[int]:
    """Return a newly visible terminal HWND for new-console spawns.

    On Windows 11, launching `pwsh` can be routed through Windows Terminal
    even when we requested a separate console. Codex may retitle the window
    before the exact launch title is observable, so compare top-level
    terminal HWNDs captured before and after spawn. This is only used for
    new-window/new-console launches; shared WT tabs stay explicit because
    they do not create a distinct HWND.
    """
    provider_text = str(provider or "").casefold()
    candidates = [
        item for item in _visible_windows_terminal_windows()
        if int(item.get("hwnd") or 0) not in before_hwnds
    ]
    if not candidates:
        return None
    title_matches = [
        item for item in candidates
        if provider_text and provider_text in str(item.get("title") or "").casefold()
    ]
    selected = title_matches[0] if title_matches else candidates[0]
    hwnd = int(selected.get("hwnd") or 0)
    return hwnd or None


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
        if state == "no_resume_targets":
            return "no_resume_targets"
        if state == "resume_picker":
            return "resume_picker"
        if state == "process_exited":
            return "process_exited"
        if state in {"trust_prompt", "permissions_prompt", "approval_prompt", "generic_question"}:
            return "question"
        if state == "no_claude":
            return "no_codex"
        if state == "plan_mode":
            if effective_active_prompt_text(snapshot) and _snapshot_has_active_status(snapshot):
                return "codex"
            return "plan_mode"
        if state == "rate_limited":
            return "rate_limited"
        # claude_ready or any other recognized "ready" state
        if menu_detector is not None and menu_detector(snapshot) is not None:
            return "question"
        return "codex"
    state = classify_codex_terminal_state(snapshot)
    if state == "no_resume_targets":
        return "no_resume_targets"
    if state == "resume_picker":
        return "resume_picker"
    if state in {"sandbox_setup", "trust_prompt", "permissions_prompt", "plan_prompt", "generic_question"}:
        return "question"
    if state == "interrupted":
        return "interrupted"
    if state == "process_exited":
        return "process_exited"
    if state == "plan_mode":
        if effective_active_prompt_text(snapshot) and _snapshot_has_active_status(snapshot):
            return "codex"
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
    wrapper_child_args = list(child_args)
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
    wt_window = _resolve_wt_window_name(normalized_loop_args)
    wt_exe = resolve_wt_exe()
    if (
        popen_factory is None
        and wt_exe is not None
        and _should_rehost_loop_controller(normalized_loop_args)
    ):
        emit_loop_status(
            f"Rehosting loop controller in Windows Terminal window {wt_window!r}; "
            "controlled session will open as a sibling tab."
        )
        if _rehost_loop_controller_in_wt(
            command_name=command_name,
            child_args=wrapper_child_args,
            loop_args=normalized_loop_args,
            env=env,
            wt_window=wt_window,
            wt_exe=wt_exe,
        ):
            return 0

    if provider == "codex":
        ensure_project_trust(os.getcwd())
    normalized_child_args = _child_args_with_loop_defaults(normalized_child_args, provider=provider)

    current_wt_window = _loop_uses_current_wt_window(normalized_loop_args)
    same_window_requested = (
        _loop_has_flag(normalized_loop_args, "--same-window")
        and not _loop_has_flag(normalized_loop_args, "--new-window")
    )
    same_window_via_wizard_console = same_window_requested and not current_wt_window
    use_wt_tabs = (
        current_wt_window
        or _loop_uses_wt_tabs(normalized_loop_args)
    )
    new_window = _loop_has_flag(normalized_loop_args, "--new-window") or not use_wt_tabs
    pre_spawn_terminal_hwnds = set(_visible_windows_terminal_hwnds()) if os.name == "nt" else set()
    controller_hwnd = _foreground_windows_terminal_hwnd() if current_wt_window else None
    if not new_window and resolve_wt_exe() is not None:
        if current_wt_window:
            emit_loop_status("Spawning loop tab in the current Windows Terminal window.")
        else:
            emit_loop_status(
                f"Spawning loop tab in Windows Terminal window {wt_window!r} "
                f"(explicit --wt-window opted into named tabs)."
            )
    elif new_window:
        if same_window_via_wizard_console:
            emit_loop_status(
                "--same-window requested outside a controller Windows Terminal session; "
                "using a Wizard PowerShell controlled console instead of attaching to an unrelated foreground terminal."
            )
        else:
            emit_loop_status("Spawning loop in a Wizard PowerShell controlled console.")
    else:
        emit_loop_status(
            "wt.exe not found; falling back to a new console window. "
            "Set WIZARD_WT_EXE to override or install Windows Terminal."
        )
    session = _launch_pwsh_for_loop(
        normalized_child_args,
        env=env,
        command_name=command_name,
        provider=provider,
        visible_terminal=provider == "claude",
        popen_factory=popen_factory,
        new_window=new_window,
        current_window=current_wt_window,
        wt_window=wt_window,
    )
    title = str(session["window_title"])
    target_pipe = str(session.get("loop_target_pwsh_pipe") or "").strip()
    if target_pipe and popen_factory is None:
        target_pid = _wait_for_wizard_pwsh_pipe(
            target_pipe,
            session_id=str(session["session_id"]),
            sleep_fn=sleep_fn,
            clock=clock,
        )
        if target_pid:
            emit_loop_status(f"Attached exact wizard-pwsh target pipe {target_pipe!r} (pid={target_pid}).")
    session_hwnd = session.get("hwnd") or session.get("Hwnd") or session.get("window_hwnd")
    if session_hwnd is not None:
        hwnd = int(session_hwnd)
    elif current_wt_window and controller_hwnd:
        hwnd = int(controller_hwnd)
    else:
        fallback_titles: list[str] = []
        if str(session.get("spawn_mode") or "") in {"wt_new_tab", "wt_current_tab"}:
            wt_window = str(session.get("wt_window_id") or "").strip()
            if wt_window and wt_window != "0":
                fallback_titles.append(wt_window)
        try:
            hwnd = wait_for_window_hwnd(
                title,
                fallback_titles=fallback_titles,
                find_window=find_window,
                sleep_fn=sleep_fn,
                clock=clock,
            )
        except RuntimeError:
            if current_wt_window:
                visible_wt = _visible_windows_terminal_windows()
                fallback_hwnd = controller_hwnd or (
                    int(visible_wt[0]["hwnd"]) if visible_wt else None
                )
            else:
                fallback_hwnd = (
                    _fallback_new_window_hwnd(
                        before_hwnds=pre_spawn_terminal_hwnds,
                        provider=provider,
                    )
                    if str(session.get("spawn_mode") or "") == "new_console"
                    else _fallback_wt_tab_hwnd(
                        session,
                        before_hwnds=pre_spawn_terminal_hwnds,
                    )
                )
            if fallback_hwnd is None:
                raise
            hwnd = fallback_hwnd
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
    # Drop spawn-only flags before handing off to run_cli; they shape how
    # the pwsh tab was created, not how the attached loop behaves.
    attach_loop_args = [
        arg for arg in normalized_loop_args
        if arg not in {"--new-window", "--same-window"}
    ]
    attach_loop_args = _strip_loop_option(attach_loop_args, "--wt-window")
    fresh_new_session = not wrapper_child_args
    if fresh_new_session and _loop_option_value(attach_loop_args, "--prompt") is None:
        attach_loop_args.extend([
            "--prompt",
            _loop_option_value(attach_loop_args, "--text") or DEFAULT_NUDGE,
        ])
    manual_resume_picker = _opens_manual_resume_picker(normalized_child_args)
    if manual_resume_picker:
        emit_loop_status("Bare resume picker detected; holding initial nudge until manual selection.")
    attach_args = [*attach_loop_args]
    if not manual_resume_picker:
        attach_args.append("--initial-nudge")
    attach_args.extend([
        "--mode",
        "dab",
        "--hwnd",
        str(hwnd),
        "--session-id",
        str(session["session_id"]),
    ])
    return run_cli(attach_args)


def _strip_loop_option(args: Sequence[str], flag: str) -> list[str]:
    """Remove ``flag`` and its single value from a loop-arg list (immutable)."""
    out: list[str] = []
    items = list(args)
    skip_next = False
    for token in items:
        if skip_next:
            skip_next = False
            continue
        if token == flag:
            skip_next = True
            continue
        out.append(token)
    return out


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
    p.add_argument("--prompt", type=str, default="",
                   help="Initial text to send into the agent session as the "
                        "first user message. Used by `codex loop --prompt …` "
                        "and `claude loop --prompt …` to seed a fresh "
                        "conversation. Sent in plan mode by default — use "
                        "--no-plan-mode-prompt to send it as a regular "
                        "non-plan message.")
    p.add_argument("--no-plan-mode-prompt", action="store_true",
                   help="Skip the provider plan-mode entry keystroke before "
                        "typing --prompt. Default: enter plan mode first.")
    p.add_argument("--new-window", action="store_true",
                    help="Force the loop to spawn the controlled session in "
                         "its own console window instead of a same-window "
                         "Windows Terminal tab. Honored only at launch time; ignored when "
                         "the loop is attached to an existing session.")
    p.add_argument("--same-window", action="store_true",
                   help="Force the controlled session to open as a sibling tab "
                        "in the current Windows Terminal window when the loop "
                        "controller is itself running in Windows Terminal. "
                        "Outside WT, uses a Wizard PowerShell controlled console.")
    p.add_argument("--wt-window", type=str, default=DEFAULT_LOOP_WT_WINDOW,
                   help=f"Windows Terminal window name to spawn loop tabs in "
                        f"(default {DEFAULT_LOOP_WT_WINDOW!r}). All loops in "
                        f"this window land as new tabs of one wt instance.")
    p.add_argument("--wake", type=str, default="",
                   help="Wake a sleeping loop driver by session id. Publishes "
                        "the wizard.loop.wake.<sid> signal on the recorded "
                        "wizard pwsh pipe; falls back to a sentinel file at "
                        "%%LOCALAPPDATA%%\\WizardLoopWake\\<sid>.touch when no "
                        "pipe is available. Cuts a multi-hour mis-sleep to "
                        "the next wake-poll boundary (5-60s).")
    p.add_argument("--post-wake-retry-delay", type=float,
                   default=DEFAULT_POST_WAKE_RETRY_DELAY,
                   help=f"Seconds after a rate-limit wake to fire a follow-up "
                        f"nudge if the agent didn't visibly respond "
                        f"(default {int(DEFAULT_POST_WAKE_RETRY_DELAY)}). "
                        f"Set 0 to disable.")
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
    initial_prompt: str = "",
    initial_prompt_in_plan_mode: bool = True,
) -> bool:
    """Send the first message into a freshly-attached session.

    When ``initial_prompt`` is set (from the loop's ``--prompt`` arg), it is
    typed instead of ``nudge`` and — by default — preceded by the provider's
    plan-mode entry keystroke so the conversation opens in plan mode.
    """
    def status(message: str) -> None:
        if status_fn is not None:
            status_fn(message)

    snapshot = observer()
    if classify_terminal_state(snapshot, menu_detector, provider) != "codex":
        status("Initial nudge skipped: target is not ready")
        return False
    seed_text = (initial_prompt or "").strip()
    type_text = seed_text or nudge
    use_provider_plan_mode = bool(seed_text) and initial_prompt_in_plan_mode
    prompt_text = effective_active_prompt_text(snapshot)
    if not seed_text and _looks_like_fresh_codex_welcome_suggestion(snapshot):
        status("Initial nudge skipped: fresh Codex welcome suggestion is visible")
        return False
    if (
        not seed_text
        and prompt_text
        and _is_loop_owned_prompt_text(prompt_text, nudge)
    ):
        status(f"Type {nudge!r} by submitting queued prompt")
        if press_keys is not None:
            press_keys("{ENTER}")
        else:
            injector("{ENTER}")
        return True
    if prompt_text and prompt_clear_keys and press_keys is not None:
        status("Initial prompt text visible; leave it for idle-timeout handling")
        return False
    effective_plan_keys = plan_mode_enter_keys
    effective_plan_prefix = plan_mode_prefix
    if use_provider_plan_mode and not effective_plan_keys and not effective_plan_prefix:
        effective_plan_keys = PROVIDER_PLAN_MODE_ENTER_KEYS.get(str(provider).casefold(), "")
        effective_plan_prefix = PROVIDER_PLAN_MODE_PREFIX.get(str(provider).casefold(), "")
    if effective_plan_keys and press_keys is not None:
        status("Switch mode before continuing")
        press_keys(effective_plan_keys)
        if menu_type_gap:
            sleep_fn(menu_type_gap)
    if effective_plan_prefix:
        status(f"Type plan command: {effective_plan_prefix!r}")
        injector(effective_plan_prefix)
        if menu_type_gap:
            sleep_fn(menu_type_gap)
    if seed_text:
        status(f"Type initial prompt ({len(seed_text)} chars)")
    else:
        status(f"Type {type_text!r}")
    injector(type_text)
    return True


def run_cli(argv: Sequence[str]) -> int:
    args = _build_arg_parser().parse_args(list(argv))

    # --wake <sid>: short-circuit; do not start a loop driver. Publishes
    # the wizard.loop.wake.<sid> signal (or touches the sentinel file as
    # fallback) and exits. Used to nudge a sleeping loop driver from any
    # outside shell or skill.
    if args.wake:
        result = publish_wake_signal(args.wake)
        emit_loop_status(f"Wake {args.wake!r}: {json.dumps(result, default=str)}")
        return 0

    period = resolve_period(args.period, provider=args.provider)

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

    # Fix 5 + 18: layer wizard-pwsh `client.write()` and `client.read()`
    # over the DAB injector/observer for tabs whose pwsh shell is the
    # wizard host. `client.write()` (WriteConsoleInput) delivers without
    # stealing focus — bypasses the DAB no-focus failure mode entirely.
    # `client.read()` returns the live console buffer — bypasses OCR
    # sampling lag that was tripping silent_wait → injected even when the
    # agent was actively producing output ("go on too often" bug,
    # 2026-04-28). Falls back to DAB when no wizard pwsh PID can be
    # discovered or when the pwsh call fails.
    # Build a best-effort signal-emit sink that publishes through the
    # loop driver's parent wizard pwsh pipe (recorded earlier when the
    # session_id was registered). Falls silent when no pipe is reachable.
    signal_emit: Optional[Callable[[str, dict], None]] = None
    driver_pipe = (os.environ.get("WIZARD_PWSH_CONTROL_PIPE") or "").strip()
    if driver_pipe:
        client_cls, _err = _import_wizard_pwsh_client()
        if client_cls is not None:
            try:
                _telemetry_client = client_cls(pipe_name=driver_pipe)

                def _emit_via_driver_pipe(topic: str, data: dict) -> None:
                    try:
                        _telemetry_client.publish_signal(topic, data)
                    except Exception:
                        pass

                signal_emit = _emit_via_driver_pipe
            except Exception:
                signal_emit = None

    freshness_probe: Optional[Callable[[Optional[str]], Optional[float]]] = None
    if args.mode == "dab" and args.session_id:
        target_pwsh_pipe = ""
        recorded_target_pwsh_pid = 0
        try:
            sidecar = managed_terminal.load_session(str(args.session_id))
            if sidecar:
                target_pwsh_pipe = str(sidecar.get("loop_target_pwsh_pipe") or "").strip()
                recorded_target_pwsh_pid = int(sidecar.get("loop_target_pwsh_pid") or 0)
        except Exception:
            target_pwsh_pipe = ""
            recorded_target_pwsh_pid = 0
        target_pwsh_pid = recorded_target_pwsh_pid
        if target_pwsh_pid or target_pwsh_pipe:
            if signal_emit is not None:
                signal_emit("wizard.loop.attached", {
                    "session_id": args.session_id,
                    "target_pwsh_pid": int(target_pwsh_pid),
                    "target_pwsh_pipe": target_pwsh_pipe,
                    "at": time.time(),
                })
            pipe_client_factory = None
            if target_pwsh_pipe:
                client_cls, _err = _import_wizard_pwsh_client()
                if client_cls is not None:
                    pipe_client_factory = lambda _pid, _cls=client_cls, _pipe=target_pwsh_pipe: _cls(pipe_name=_pipe)  # type: ignore[misc]
            target_pwsh_identity = target_pwsh_pid or recorded_target_pwsh_pid or 1
            freshness_probe = _build_pwsh_freshness_probe(
                target_pwsh_identity,
                client_factory=pipe_client_factory,
            )
            if freshness_probe is not None:
                emit_loop_status(
                    f"Wizard-pwsh freshness probe enabled (target pid={target_pwsh_pid or recorded_target_pwsh_pid or 'unknown'}, pipe={target_pwsh_pipe or 'default'}); "
                    f"silent-tick nudges suppressed when pwsh reports recent activity."
                )
            pwsh_observe = _build_wizard_pwsh_observer(
                target_pwsh_identity,
                client_factory=pipe_client_factory,
            )
            if pwsh_observe is not None:
                dab_observe = observer

                def layered_observe() -> str:
                    text = pwsh_observe()
                    if text:
                        return text
                    return dab_observe()

                observer = layered_observe
                emit_loop_status(
                    f"Wizard-pwsh observer enabled (target pid={target_pwsh_pid or recorded_target_pwsh_pid or 'unknown'}, pipe={target_pwsh_pipe or 'default'}); "
                    f"DAB OCR stays as fallback."
                )
            pwsh_inject = _build_wizard_pwsh_injector(
                target_pwsh_identity,
                client_factory=pipe_client_factory,
            )
            pwsh_keys = _build_wizard_pwsh_key_sender(
                target_pwsh_identity,
                client_factory=pipe_client_factory,
            )
            if pwsh_inject is not None:
                emit_loop_status(
                    f"Wizard-pwsh delivery enabled (target pid={target_pwsh_pid or recorded_target_pwsh_pid or 'unknown'}, pipe={target_pwsh_pipe or 'default'}); "
                    f"DAB stays as fallback."
                )
                dab_inject = injector
                # Persist on sidecar for visibility.
                try:
                    updates = {}
                    if target_pwsh_pid:
                        updates["loop_target_pwsh_pid"] = target_pwsh_pid
                    if target_pwsh_pipe:
                        updates["loop_target_pwsh_pipe"] = target_pwsh_pipe
                    if updates:
                        managed_terminal.update_session(args.session_id, **updates)
                except Exception:
                    pass

                def layered_inject(text: str) -> None:
                    # Defensive: DAB key sequences like "{ENTER}" must not
                    # be sent through the line-write channel. Detect the
                    # `{XXX}` shape and route those to DAB.
                    stripped = (text or "").strip()
                    is_key_seq = (
                        stripped.startswith("{") and stripped.endswith("}")
                        and "}" in stripped[:-1] is False
                        and len(stripped) > 2
                    )
                    if is_key_seq or "{ENTER}" in text or "{DOWN}" in text or "{UP}" in text or "{TAB}" in text:
                        dab_inject(text)
                        return
                    if pwsh_inject(text):
                        try:
                            managed_terminal.update_session(
                                args.session_id,
                                last_delivery_mode="pwsh_console_write",
                                last_no_focus_failure="",
                            )
                        except Exception:
                            pass
                        return
                    # pwsh write failed; fall back to DAB and keep the
                    # original failure-recording behaviour.
                    if signal_emit is not None:
                        signal_emit("wizard.loop.delivery_failed", {
                            "session_id": args.session_id,
                            "source": "pwsh_console_write",
                            "fallback": "dab",
                            "at": time.time(),
                        })
                    dab_inject(text)

                injector = layered_inject
            if pwsh_keys is not None and press_keys is not None:
                dab_press_keys = press_keys

                def layered_press_keys(keys: str) -> None:
                    if pwsh_keys(keys):
                        try:
                            managed_terminal.update_session(
                                args.session_id,
                                last_delivery_mode="pwsh_console_write",
                                last_no_focus_failure="",
                            )
                        except Exception:
                            pass
                        return
                    dab_press_keys(keys)

                press_keys = layered_press_keys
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
    # Record this loop driver's parent wizard pwsh pipe on the sidecar so
    # `python -m ai_wrappers.idle_watch_loop --wake <sid>` from another
    # shell can publish the wake signal directly. Best-effort: silently
    # skip when env not present or sidecar update fails.
    if args.session_id:
        driver_pipe = (os.environ.get("WIZARD_PWSH_CONTROL_PIPE") or "").strip()
        if driver_pipe:
            try:
                managed_terminal.update_session(
                    args.session_id,
                    loop_driver_pwsh_pipe=driver_pipe,
                    loop_driver_pid=os.getpid(),
                )
            except Exception:
                pass
    initial_prompt_text = (args.prompt or "").strip()
    if args.initial_nudge or initial_prompt_text:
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
            initial_prompt=initial_prompt_text,
            initial_prompt_in_plan_mode=not args.no_plan_mode_prompt,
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
        session_id=args.session_id or "",
        post_wake_retry_delay=args.post_wake_retry_delay,
        freshness_probe=freshness_probe,
        signal_emit=signal_emit,
        idle_signal_dir=(
            os.environ.get("WIZARD_LOOP_SIGNAL_DIR", "").strip()
            or (_loop_signal_dir(args.session_id) if args.session_id else "")
        ),
    )
    loop.run(max_ticks=args.max_ticks, max_seconds=args.max_seconds)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(run_cli(sys.argv[1:]))
