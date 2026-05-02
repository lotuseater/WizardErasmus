from __future__ import annotations

import re

_CODEX_PERMISSION_MARKER = re.compile(
    r"(?:permissions?\b|allow\b|outside\s+the\s+sandbox|would\s+you\s+like\s+to\s+run|don't\s+ask\s+again|always\s+allow)",
    re.IGNORECASE,
)
_CODEX_TRUST_MARKER = re.compile(
    r"\btrust\s+(?:the\s+contents\s+of\s+)?(?:this\s+)?(?:project|folder|directory)\b",
    re.IGNORECASE,
)
_CODEX_SANDBOX_MARKER = re.compile(
    r"set up the codex agent sandbox",
    re.IGNORECASE,
)
_CODEX_PLAN_MARKER = re.compile(
    r"implement\s+this\s+plan\??",
    re.IGNORECASE,
)
_CODEX_PLAN_MODE_MARKER = re.compile(
    r"(?:plan\s+mode|mode:\s*plan|currently\s+in\s+plan\s+mode)\b",
    re.IGNORECASE,
)
_CODEX_NUMBERED_OPTION = re.compile(r"(?:^|\n)\s*[>›]?\s*\d+\.\s+\S", re.MULTILINE)
_CODEX_FAST_RESUME_PICKER = re.compile(
    r"\bFast\s+(?:resume|fork)\s+picker:\s+\d+\s+session\(s\)",
    re.IGNORECASE,
)
_CODEX_RESUME_PICKER_MARKER = re.compile(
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
_CODEX_INTERRUPTED_MARKER = re.compile(
    r"\bConversation interrupted\b",
    re.IGNORECASE,
)
_CODEX_RATE_LIMIT_MARKER = re.compile(
    r"(?:"
    r"hit\s+(?:your\s+)?(?:codex\s+)?(?:usage|weekly|session|token|rate)?\s*limit"
    r"|(?:usage|weekly|session|rate)\s+limit\s+(?:reached|exceeded)"
    r"|(?:daily|weekly|monthly|5h|5-hour|five-hour)\s+limit[^\n]*(?:0%\s+left|none\s+left|no\s+(?:usage|credits?)\s+left)"
    r"|(?:token|credit|quota)\s+(?:budget\s+)?(?:limit\s+)?(?:reached|exceeded|exhausted)"
    r"|(?:ran|run)\s+out\s+of\s+(?:codex\s+)?(?:usage|limits?|credits?|quota)"
    r"|rate\s+limited|rate\s+limit(?:ed| reached| exceeded)?"
    r"|too\s+many\s+requests|(?:api\s+)?429\b|insufficient[_\s-]?quota"
    r"|billing\s+(?:hard\s+)?limit"
    r")",
    re.IGNORECASE,
)
_PROCESS_EXITED_MARKER = re.compile(
    r"\[process exited with code\s+\d+\]",
    re.IGNORECASE,
)
_CODEX_PLAIN_POWERSHELL = re.compile(
    r"(?:^|\n)\s*(?:PS [^\n>]+>|PowerShell \d|\s*Copyright \(C\))",
    re.IGNORECASE,
)
_CODEX_READY_MARKER = re.compile(
    r"(?:codex|type your message|gpt-5|approval|permissions mode|trust\s+(?:the\s+contents\s+of\s+)?(?:this\s+)?(?:project|folder|directory)|set up the codex agent sandbox)",
    re.IGNORECASE,
)

_CLAUDE_PERMISSION_MARKER = re.compile(
    r"(?:allow|always allow|don't ask again|permission|approve|approval)",
    re.IGNORECASE,
)
_CLAUDE_TRUST_MARKER = re.compile(
    r"\btrust\s+(?:the\s+contents\s+of\s+)?(?:this\s+)?(?:project|folder|directory)\b",
    re.IGNORECASE,
)
_CLAUDE_READY_MARKER = re.compile(
    r"(?:claude|sonnet|opus|type your message|enter to send|esc to cancel)",
    re.IGNORECASE,
)
_CLAUDE_PLAN_MODE_MARKER = re.compile(
    r"(?:plan\s+mode|mode:\s*plan)\b",
    re.IGNORECASE,
)
_CLAUDE_RATE_LIMIT_MARKER = re.compile(
    r"(?:hit\s+your(?:\s+\w+){0,4}\s+limit|5-hour\s+limit\s+reached|usage\s+limit|rate\s+limit|limit\s+reached|resets?\s+\d{1,2}:\d{2}\s*(?:am|pm)?)",
    re.IGNORECASE,
)
_CLAUDE_PLAIN_POWERSHELL = _CODEX_PLAIN_POWERSHELL

# Terminal state when the agent (Claude or Codex) was launched in resume
# mode but no saved sessions exist on disk. Both agents prompt the user
# to Ctrl+C out and start fresh; without external recovery the loop spins
# forever in the picker. Detected ahead of the generic resume_picker
# state so the loop can take corrective action (Fix 6, 2026-04-28 audit).
_NO_RESUME_TARGETS_MARKER = re.compile(
    r"\bNo\s+conversations?\s+found\s+to\s+resume\b"
    r"|\bno\s+saved\s+sessions?\b"
    r"|\bno\s+(?:codex|claude)\s+sessions?\s+found\b",
    re.IGNORECASE,
)
# Claude Code's resume picker — `claude --resume` opens a list of prior
# conversations for arrow-key selection. Without explicit detection the
# Claude classifier returns `claude_ready`, the loop's initial-nudge
# fires "go on" → submits the highlighted (first) entry. User reported
# 2026-04-28: "didn't have a chance to select the session I want — the
# first was selected auto in a second."
_CLAUDE_RESUME_PICKER_MARKER = re.compile(
    r"\bResume\s+(?:Previous\s+)?Conversation\b"
    r"|\bSelect\s+a\s+(?:previous\s+)?conversation\s+to\s+resume\b"
    r"|\b(?:claude|conversations?)\s+to\s+resume\b",
    re.IGNORECASE,
)

_GEMINI_READY_MARKER = re.compile(
    r"(?:gemini|type your message|enter to send|esc to cancel)",
    re.IGNORECASE,
)
_GEMINI_RATE_LIMIT_MARKER = re.compile(
    r"(?:rate\s+limit|429\b|too\s+many\s+requests|quota)",
    re.IGNORECASE,
)
_GEMINI_PERMISSION_MARKER = re.compile(
    r"(?:allow|always allow|don't ask again|permission|approve|approval)",
    re.IGNORECASE,
)
_GEMINI_PLAN_MODE_MARKER = re.compile(
    r"(?:plan\s+mode|mode:\s*plan)\b",
    re.IGNORECASE,
)


# Claude Code's input box uses Unicode box-drawing corners, e.g.
#   ╭───────────────────╮
#   │ >                 │
#   ╰───────────────────╯
# Match the TOP edge (╭ U+256D + ─ run) as a prompt-region divider so the
# numbered summary bullets a Claude commit prints above the box are excluded
# from classification — but the active input row stays inside the region so
# _looks_like_idle_prompt can still see ``│ >``. The plain ``[-─]{8,}`` rule
# below continues to handle Codex separators. Reported 2026-05-02: without
# this, the loop misclassified Claude post-commit screens as a numbered menu
# and auto-answered them instead of nudging "go on".
_PROMPT_REGION_DIVIDER = re.compile(r"^\s*╭[─-]{4,}|^\s*[-─]{8,}")


def current_prompt_region(snapshot: str, *, max_lines: int = 45) -> str:
    """Return the visible tail region most likely to contain the active prompt.

    DAB/UIA terminal text can include a large scrollback buffer. Classifying the
    whole buffer makes old permission menus look current, so semantic state must
    be based on the active tail.
    """
    lines = (snapshot or "").splitlines()
    for index in range(len(lines) - 1, -1, -1):
        if _PROMPT_REGION_DIVIDER.match(lines[index]):
            tail = "\n".join(lines[index + 1 :]).strip()
            if tail:
                return tail
    if len(lines) <= max_lines:
        return snapshot or ""
    return "\n".join(lines[-max_lines:])


def classify_codex_terminal_state(snapshot: str) -> str:
    if _CODEX_INTERRUPTED_MARKER.search(snapshot or ""):
        return "interrupted"
    text = current_prompt_region(snapshot).strip()
    if not text:
        return "no_codex"
    if _PROCESS_EXITED_MARKER.search(text):
        return "process_exited"
    if _CODEX_RATE_LIMIT_MARKER.search(text):
        return "rate_limited"
    if _CODEX_SANDBOX_MARKER.search(text):
        return "sandbox_setup"
    if _CODEX_TRUST_MARKER.search(text):
        return "trust_prompt"
    if _CODEX_PLAN_MARKER.search(text):
        return "plan_prompt"
    if _NO_RESUME_TARGETS_MARKER.search(text):
        return "no_resume_targets"
    if _CODEX_RESUME_PICKER_MARKER.search(text):
        return "resume_picker"
    if _CODEX_PERMISSION_MARKER.search(text) and _CODEX_NUMBERED_OPTION.search(text):
        return "permissions_prompt"
    if _CODEX_PLAN_MODE_MARKER.search(text) and not _CODEX_NUMBERED_OPTION.search(text):
        return "plan_mode"
    if _CODEX_NUMBERED_OPTION.search(text):
        return "generic_question"
    if _CODEX_PLAIN_POWERSHELL.search(text) and not _CODEX_READY_MARKER.search(text):
        return "no_codex"
    return "codex_ready"


def classify_claude_terminal_state(snapshot: str) -> str:
    # Resume-picker detection scans the FULL snapshot, not just the
    # current_prompt_region tail — Claude's `Resume Previous Conversation`
    # header sits above a horizontal-rule line that current_prompt_region
    # uses as the cut point. If we only checked the tail we'd see only
    # the numbered option lines and misclassify as generic_question, then
    # auto-answer with the highest-numbered session (Fix 17).
    if (snapshot or "") and _CLAUDE_RESUME_PICKER_MARKER.search(snapshot):
        if not _NO_RESUME_TARGETS_MARKER.search(snapshot):
            return "resume_picker"
    text = current_prompt_region(snapshot).strip()
    if not text:
        return "no_claude"
    if _PROCESS_EXITED_MARKER.search(text):
        return "process_exited"
    if _CLAUDE_RATE_LIMIT_MARKER.search(text):
        return "rate_limited"
    if _NO_RESUME_TARGETS_MARKER.search(text):
        return "no_resume_targets"
    if _CLAUDE_RESUME_PICKER_MARKER.search(text):
        return "resume_picker"
    if _CLAUDE_TRUST_MARKER.search(text):
        return "trust_prompt"
    if _CLAUDE_PERMISSION_MARKER.search(text) and _CODEX_NUMBERED_OPTION.search(text):
        return "approval_prompt"
    if _CLAUDE_PLAN_MODE_MARKER.search(text) and not _CODEX_NUMBERED_OPTION.search(text):
        return "plan_mode"
    if _CODEX_NUMBERED_OPTION.search(text):
        return "generic_question"
    if _CLAUDE_PLAIN_POWERSHELL.search(text) and not _CLAUDE_READY_MARKER.search(text):
        return "no_claude"
    return "claude_ready"

def classify_gemini_terminal_state(snapshot: str) -> str:
    if _GEMINI_RATE_LIMIT_MARKER.search(snapshot or ""):
        return "rate_limited"
    text = current_prompt_region(snapshot).strip()
    if not text:
        return "no_gemini"
    if _GEMINI_RATE_LIMIT_MARKER.search(text):
        return "rate_limited"
    if _GEMINI_PERMISSION_MARKER.search(text) and _CODEX_NUMBERED_OPTION.search(text):
        return "approval_prompt"
    if _GEMINI_PLAN_MODE_MARKER.search(text) and not _CODEX_NUMBERED_OPTION.search(text):
        return "plan_mode"
    if _CODEX_NUMBERED_OPTION.search(text):
        return "generic_question"
    if _CODEX_PLAIN_POWERSHELL.search(text) and not _GEMINI_READY_MARKER.search(text):
        return "no_gemini"
    return "gemini_ready"


def classify_managed_terminal_state(provider: str, snapshot: str) -> str:
    normalized = (provider or "").strip().lower()
    if normalized == "claude":
        return classify_claude_terminal_state(snapshot)
    if normalized == "gemini":
        return classify_gemini_terminal_state(snapshot)
    return classify_codex_terminal_state(snapshot)
