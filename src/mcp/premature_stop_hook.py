#!/usr/bin/env python3
"""
Premature Stop Guard — Stop hook
==================================
BLOCKS Claude from stopping when:
1. Last message contains permission-asking patterns (tail only)
2. Last message shows incomplete work
3. User just prodded ("please go on") and Claude stopped again quickly
4. User asked for multi-step work but Claude only did part of it
5. Claude wrote a big "done!" summary but the user's request scope is larger

Key insight: Claude often finishes ONE phase of work, writes a nice summary
("## What was created", "Here's what was done"), and stops — thinking it's
done. But the user's original request had multiple phases. The summary
tricks a naive hook into thinking it's a valid stop. This hook checks
the user's request scope against what was delivered.

Install: Add to ~/.claude/settings.json under hooks.Stop
Matcher: "" (all stops)
"""

import json
import os
import re
import sys
import time
# UTF-8 stdout — Windows default cp1251 can't encode em-dashes etc.
# Without this, `print()` raises UnicodeEncodeError → bare-except swallows
# it → the hook silently emits NOTHING. See commit eb5f0cd for context.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

# Permission-asking patterns that indicate premature stopping.
# Checked ONLY in the last ~400 chars (the "tail").
PERMISSION_PATTERNS = [
    "would you like me to",
    "shall i ",
    "should i ",
    "do you want me to",
    "want me to continue",
    "want me to proceed",
    "ready for me to",
    "if you'd like me to",
    "if you want me to",
]

# Patterns that suggest Claude finished a subtask but more work remains
# (also checked in tail only)
INCOMPLETE_PATTERNS = [
    "that's the first",
    "that covers the first",
    "next, we need",
    "next step is",
    "now we need to",
    "still need to",
    "left to do",
]

# Completion-summary patterns — Claude thinks it's done.
# These are NOT automatic passes. They trigger a scope check instead.
SUMMARY_PATTERNS = [
    "all done",
    "everything is complete",
    "all changes have been",
    "all tasks complete",
    "that completes",
    "finished all",
    "completed all",
    "summary of all changes",
    "here's what was done",
    "here is what was done",
    "here's what i created",
    "here is what i created",
    "here's what's now in place",
    "what was created",
    "## summary",
    "## what was created",
    "## what changed",
]

# True end-of-conversation signals — user is asking what's next (task done)
# These ARE automatic passes because they indicate the user's request
# has been fully addressed and Claude is asking for new direction.
TRUE_STOP_PATTERNS = [
    "what would you like",
    "how would you like",
    "is there anything else",
    "let me know if you have any questions",
    "let me know if there's anything",
]

# User prod patterns — user had to push Claude to continue.
# ONLY patterns that clearly mean "you stopped and I want you to keep going".
# NOT agreement phrases like "yes please" or "of course" — those are
# responses to questions, not frustration at premature stopping.
USER_PROD_PATTERNS = [
    "please go on", "please continue", "keep going",
    "please proceed", "don't stop", "without asking",
    "without pauses", "work on your own", "why did you stop",
    "you stopped", "finish it",
]

# Weaker prod patterns — agreement/confirmation that may or may not
# indicate frustration. Only used for detection, not for blocking.
SOFT_PROD_PATTERNS = [
    "go ahead", "go on", "yes do it", "yes, do it",
    "just do it", "yes please", "of course", "obviously",
]


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    if not isinstance(event, dict):
        sys.exit(0)

    direct_assistant = str(event.get("assistant_text", "") or "")
    direct_last_user = str(event.get("last_user", "") or "")
    direct_earlier_user = str(event.get("earlier_user", "") or "")

    WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
    if WIZARD_DIR not in sys.path:
        sys.path.insert(0, WIZARD_DIR)
    from hook_utils import get_event_cwd, find_session_jsonl

    cwd = get_event_cwd(event)
    if not cwd:
        cwd = os.environ.get("CLAUDE_CWD", "")

    # Get recent conversation context
    if direct_assistant:
        last_assistant = direct_assistant
        last_user = direct_last_user
        earlier_user = direct_earlier_user
    else:
        last_assistant, last_user, earlier_user = _get_conversation_context(cwd)
    if not last_assistant:
        sys.exit(0)

    text_lower = last_assistant.lower()
    tail = text_lower[-400:]

    # --- True stop: Claude asking for new direction ---
    for p in TRUE_STOP_PATTERNS:
        if p in tail:
            sys.exit(0)

    # --- Permission-asking in tail ---
    found_permission = _find_patterns(tail, PERMISSION_PATTERNS)

    # --- Incomplete work in tail ---
    found_incomplete = _find_patterns(tail, INCOMPLETE_PATTERNS)

    # --- Silent stop / scope mismatch ---
    found_silent = _detect_silent_stop(last_assistant, last_user, earlier_user)

    # --- Summary detection: Claude wrote a completion summary ---
    has_summary = any(p in text_lower for p in SUMMARY_PATTERNS)
    found_scope = ""
    if has_summary:
        found_scope = _check_scope_mismatch(
            last_assistant, last_user, earlier_user
        )
        if not found_scope:
            # Summary present and scope looks OK — allow stop
            sys.exit(0)

    # No issues found at all — allow stop
    if not found_permission and not found_incomplete and not found_silent and not found_scope:
        sys.exit(0)

    # --- Decide: hard block vs soft nudge ---
    # Hard blocks: permission-asking, incomplete markers, user just prodded
    # Soft nudge: scope mismatch on summaries (Claude genuinely did work,
    # just maybe not all of it — nudge rather than block)

    if found_permission or found_incomplete or found_silent:
        # HARD BLOCK
        parts = []
        if found_permission:
            parts.append(
                f"STOP BLOCKED: You asked permission instead of acting "
                f"(detected: \"{found_permission}\"). "
                f"PROCEED AUTONOMOUSLY — just do it."
            )
        if found_incomplete:
            parts.append(
                f"STOP BLOCKED: Incomplete work detected "
                f"(detected: \"{found_incomplete}\"). "
                f"Continue with the remaining work."
            )
        if found_silent:
            parts.append(f"STOP BLOCKED: {found_silent}")
        output = {"decision": "block", "reason": " ".join(parts)}
        print(json.dumps(output))
        sys.exit(0)

    if found_scope:
        # SOFT NUDGE: allow the stop but inject a continuation prompt.
        # This handles the case where Claude did real work and wrote a
        # summary, but the user's request scope might be larger.
        # Instead of blocking (which would be frustrating if Claude IS
        # actually done), we nudge: "continue if there's more to do."
        nudge = (
            "Please continue in the same direction if there is still "
            "work to do. If everything the user asked for is truly "
            "complete, you may stop."
        )
        output = {"decision": "block", "reason": nudge}
        print(json.dumps(output))
        sys.exit(0)


def _find_patterns(text: str, patterns: list[str]) -> str:
    """Return first matching pattern or empty string."""
    for p in patterns:
        if p in text:
            return p
    return ""


def _detect_silent_stop(asst: str, user: str, earlier_user: str) -> str:
    """Detect silent premature stops without question-asking."""
    if not user:
        return ""

    user_lower = user.lower()
    asst_lower = asst.lower()

    # If the user just prodded (strong prod), Claude must not stop quickly again
    for p in USER_PROD_PATTERNS:
        if p in user_lower:
            if len(asst) < 1200:
                return (
                    f"User just said \"{p}\" but you stopped after a short "
                    f"response ({len(asst)} chars). Keep working."
                )
            break

    # Soft prods — only block if response is very short
    for p in SOFT_PROD_PATTERNS:
        if p in user_lower:
            if len(asst) < 400:
                return (
                    f"User said \"{p}\" but you barely did anything "
                    f"({len(asst)} chars). Keep working."
                )
            break

    # If user asked for multi-step work but Claude only did part
    partial_markers = [
        "first, ", "to start, ", "starting with",
        "here's the first", "let's begin with",
        "i've done the first", "i've completed the first",
    ]
    # Use the earlier user message too (user may have given the full task
    # several messages ago, then said "go on")
    scope_text = user_lower
    if earlier_user:
        scope_text += " " + earlier_user.lower()

    multi_markers = [
        " all ", "every ", "each ", "and then ",
        "step 1", "step 2", "first ", " then ",
        "after that", "complete the", "finish the",
        "do everything",
    ]
    user_wants_multi = any(m in scope_text for m in multi_markers)

    if user_wants_multi:
        for m in partial_markers:
            if m in asst_lower:
                return (
                    f"User asked for multi-step work but you only did the "
                    f"first part (detected: \"{m}\"). Continue with the rest."
                )

    return ""


def _check_scope_mismatch(asst: str, user: str, earlier_user: str) -> str:
    """Check if Claude's summary covers the full scope of the user's request.

    This is the key function that catches the "big summary for small work" case:
    Claude finishes one phase, writes a nice ## Summary, and stops — but the
    user's request had more phases.

    Returns a reason string if scope mismatch found, empty string if OK.
    """
    if not user and not earlier_user:
        return ""

    # Combine user messages to get full scope
    scope_text = (user or "") + " " + (earlier_user or "")
    scope_lower = scope_text.lower()
    asst_lower = asst.lower()

    # --- Heuristic 1: User mentioned specific items/files not addressed ---
    # Count distinct action requests in user text
    user_actions = _count_user_actions(scope_lower)
    if user_actions >= 3:
        # User asked for 3+ distinct things — check if assistant addressed them
        asst_actions = _count_completed_actions(asst_lower)
        if asst_actions < user_actions - 1:
            return (
                f"User requested ~{user_actions} distinct actions but you "
                f"only completed ~{asst_actions}. Continue with the rest."
            )

    # --- Heuristic 2: User's request is long/complex but response is short ---
    # Long user request (>600 chars) with relatively short response suggests
    # only partial completion
    user_len = len(scope_text.strip())
    asst_len = len(asst.strip())
    if user_len > 600 and asst_len < user_len * 0.5:
        # But only flag if there are actual task indicators in user text
        task_words = ["create", "build", "fix", "add", "update", "change",
                      "implement", "write", "refactor", "test", "move",
                      "delete", "remove", "install", "configure", "set up"]
        task_count = sum(1 for w in task_words if w in scope_lower)
        if task_count >= 2:
            return (
                f"User's request is substantial ({user_len} chars, "
                f"{task_count} task verbs) but your response is short "
                f"({asst_len} chars). You likely only addressed part of it."
            )

    # --- Heuristic 3: User said "and" connecting multiple tasks ---
    # "fix the build AND run tests AND commit"
    and_parts = re.split(r'\band\b|\bthen\b|\balso\b|\bplus\b', scope_lower)
    if len(and_parts) >= 3:
        task_verbs = {"create", "build", "fix", "add", "update", "change",
                      "implement", "write", "refactor", "test", "move",
                      "delete", "remove", "install", "configure", "commit",
                      "push", "run", "check", "review", "deploy", "set up"}
        task_parts = [p for p in and_parts
                      if any(v in p for v in task_verbs)]
        if len(task_parts) >= 3:
            return (
                f"User asked for {len(task_parts)} connected tasks "
                f"(joined by 'and'/'then'). Make sure ALL are done."
            )

    # --- Heuristic 4: User prodded earlier → this is a continuation ---
    # If the earlier_user message was a STRONG prod ("please go on"), the
    # REAL task is even further back. Claude's summary might only cover
    # the latest chunk. Only trigger on strong prods, not soft ones like
    # "yes please" or "go ahead" which are just agreement.
    if earlier_user:
        earlier_lower = earlier_user.lower()
        for p in USER_PROD_PATTERNS:  # Strong prods only
            if p in earlier_lower:
                if len(asst) < 2000:
                    return (
                        f"User has been prodding you to continue "
                        f"(\"{p}\" in recent history). Your summary may "
                        f"only cover the latest phase. Verify ALL original "
                        f"goals are met before stopping."
                    )
                break

    return ""


def _count_user_actions(text: str) -> int:
    """Count approximate number of distinct action requests in user text."""
    # Count numbered items: "1. ", "2. ", etc.
    numbered = len(re.findall(r'\b\d+\.\s', text))
    if numbered >= 2:
        return numbered

    # Count bullet points
    bullets = len(re.findall(r'^\s*[-*]\s', text, re.MULTILINE))
    if bullets >= 2:
        return bullets

    # Count action verbs as proxy
    verbs = ["create", "build", "fix", "add", "update", "change",
             "implement", "write", "refactor", "test", "move",
             "delete", "remove", "install", "configure", "commit",
             "push", "run", "check", "review", "deploy"]
    return sum(1 for v in verbs if v in text)


def _count_completed_actions(text: str) -> int:
    """Count approximate number of completed actions in assistant text."""
    # Count completion markers
    markers = [
        "done", "complete", "fixed", "created", "added", "updated",
        "implemented", "wrote", "refactored", "tested", "moved",
        "deleted", "removed", "installed", "configured", "committed",
        "pushed", "deployed", "checked", "reviewed",
        "✓", "✅", "pass",
    ]
    return sum(1 for m in markers if m in text)


def _get_conversation_context(cwd: str) -> tuple[str, str, str]:
    """Get the last assistant message, last user message, and the user
    message before that (to capture the original scope).
    Returns (last_assistant, last_user, earlier_user)."""
    try:
        WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
        if WIZARD_DIR not in sys.path:
            sys.path.insert(0, WIZARD_DIR)
        from hook_utils import find_session_jsonl, load_jsonl_turns

        jsonl_path = find_session_jsonl(cwd)
        if not jsonl_path:
            return "", "", ""

        turns = load_jsonl_turns(jsonl_path, last_n=15)
        last_assistant = ""
        user_messages = []
        for turn in reversed(turns):
            role = turn.get("role", "")
            text = turn.get("content", "")
            if role == "assistant" and not last_assistant:
                last_assistant = text
            elif role == "user" and len(user_messages) < 3:
                # Skip very short system/interrupt messages, hook feedback,
                # and team-app peer-supervision notes (which arrive as
                # user-role messages but originate from a peer leader,
                # not the actual user — treating them as user prods causes
                # false-positive Stop blocks).
                head = text[:300]
                is_peer_note = (
                    text.startswith("Peer supervision note from")
                    or "Current phase:" in head
                    or "Peer leader state:" in head
                    or "Current supervisee state:" in head
                )
                if (len(text) > 3
                        and not text.startswith("[Request")
                        and not text.startswith("Stop hook feedback:")
                        and not is_peer_note):
                    user_messages.append(text)
            if last_assistant and len(user_messages) >= 2:
                break

        last_user = user_messages[0] if user_messages else ""
        earlier_user = user_messages[1] if len(user_messages) > 1 else ""
        return last_assistant, last_user, earlier_user
    except Exception:
        return "", "", ""


if __name__ == "__main__":
    main()
