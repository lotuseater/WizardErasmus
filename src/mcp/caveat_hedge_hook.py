#!/usr/bin/env python3
"""
Caveat-hedge Guard — Stop hook
=================================
BLOCKS Claude from ending a turn with hedge/caveat language that pushes
verification onto the user instead of driving the real user flow to
completion itself.

The user explicitly flagged this pattern on 2026-04-20:
  "Each time you print something like 'caveat' or if your next, if user
   next reproduce the problem again --- actually you need to do that
   all yourself: try usual user flow and see if all is fine, if needed,
   fix, improve."

The anti-pattern being blocked:
  - Claude ships an "instrumented likely fix" and writes a trailing
    "If your next run still gets stuck, the new log will tell us...".
  - Instead, Claude should reproduce the symptom itself against the
    new binary, observe, and iterate. Trailing "if X still happens"
    sentences are the telltale sign that verification was punted.

What this hook does:
  - Reads the last assistant message from the session transcript.
  - Scans only its TAIL (last ~1500 chars) for hedge phrases.
  - If any is found, emits a blocking message so Claude keeps working.

This is intentionally conservative — only specific sentence patterns
fire, so legitimate up-front uncertainty disclosures ("the build is
slow, I haven't run the full suite yet — continuing now") are fine.

Install: add under hooks.Stop in ~/.claude/settings.json with matcher "".
"""

from __future__ import annotations

import json
import os
import re
import sys


# Tail window — only check the bottom of the last assistant message.
# Hedges are end-of-turn sign-offs; mid-message uses are usually fine.
TAIL_CHARS = 1500

# Pattern -> human-readable reason. Patterns are case-insensitive substrings.
# Keep them SPECIFIC. False positives are worse than false negatives here —
# a bogus block wastes a turn and the user has to override.
HEDGE_PATTERNS: list[tuple[str, str]] = [
    # "If your next ... still fails" — the canonical anti-pattern the user cited.
    (r"if your next\b", "trailing 'if your next ...' hedge"),
    (r"if (it|this|the symptom|the issue) still\b", "trailing 'if it still ...' hedge"),
    (r"if you reproduce\b", "trailing 'if you reproduce ...' hedge"),
    (r"if the symptom (persists|returns|comes back)", "trailing 'if the symptom persists' hedge"),
    (r"if this (doesn't|does not) work\b", "trailing 'if this doesn't work' hedge"),
    (r"if it (doesn't|does not) work\b", "trailing 'if it doesn't work' hedge"),
    # "Caveat: I haven't verified" style — explicit self-labelled hedge.
    (r"\bcaveat i (want to|would like to) be honest\b", "'caveat I want to be honest' preface"),
    # Match "caveat:" or "caveat —" (em dash) only. Don't match compound
    # nouns like "caveat-hedge" where the hyphen is part of a word, and
    # don't match a bare dash — "caveat - something" is too ambiguous.
    (r"\bcaveat\s*:", "'caveat:' preface pushing verification to user"),
    (r"\bcaveat\s+—", "'caveat —' preface pushing verification to user"),
    (r"i haven't (end[- ]to[- ]end )?verified\b", "'I haven't verified' end-of-turn hedge"),
    (r"i have not (end[- ]to[- ]end )?verified\b", "'I have not verified' end-of-turn hedge"),
    (r"haven't actually (tested|reproduced|verified|run)\b", "'haven't actually tested' hedge"),
    # "Should work but...", "likely fixes" — weak claims that the assistant
    # could have strengthened by actually running the flow.
    (r"this should (fix|resolve|work|unstick) (it|the|the bug|the issue)\b",
     "'this should fix it' without verification"),
    (r"should (work|be fixed|be resolved) (now|at this point)\b",
     "'should work now' without verification"),
    (r"\blikely fixes\b", "'likely fixes' without verification"),
    # Deferring verification to the user.
    (r"please (restart|relaunch) (the )?(gui|app|team app).*(try|retry) ",
     "asking user to re-run instead of re-running self"),
    (r"please (try|repro|reproduce) (again|once more)",
     "asking user to retry instead of retrying self"),
    (r"can you (restart|try|retry|rerun|reproduce)\b",
     "asking user to retry instead of retrying self"),
    (r"(please )?kindly (try|rerun|reproduce|restart)\b",
     "asking user to retry instead of retrying self"),
    # "The new logging will tell us" — deferring observation to a future run.
    (r"the new (log|logging|instrumentation) (will|should) (tell|show|reveal)",
     "deferring diagnosis to user's next run"),
    (r"next (repro|run|time) will (tell|show|reveal)",
     "deferring diagnosis to user's next run"),
    # Softer residual-gap phrasing that still punts the next concrete action.
    (r"\bone residual (issue|gap|problem) remains\b",
     "'one residual issue remains' punts the next concrete step"),
    (r"\bone remaining (issue|gap|problem) remains?\b",
     "'one remaining issue remains' punts the next concrete step"),
    (r"\bthe remaining (issue|gap|problem) (is|remains)\b",
     "'the remaining gap is' punts the next concrete step"),
    (r"\b(still|remaining)\s+(needs|need)\s+(concrete\s+)?follow[- ]up\b",
     "'still needs follow-up' punts the next concrete step"),
    (r"\b(residual|remaining)\s+(issue|gap|problem)\s+(still\s+)?needs\b",
     "'remaining gap still needs …' punts the next concrete step"),
    (r"\b(one|the)\s+remaining\s+(behavioral|product|automation)\s+gap\b",
     "'remaining ... gap' punts the next concrete step"),
    # Generic "next step is ..." trailers often punt the next real action.
    (r"\bnext step (is|would be|will be)\b",
     "'next step is …' trailer punts the next concrete action"),
    (r"\bnext step(s)? (now|here) (is|are)\b",
     "'next steps are …' trailer punts the next concrete action"),
    (r"\bnext highest[- ]value step (is|would be|will be)\b",
     "'next highest-value step is …' trailer punts the next concrete action"),
    (r"\bthe next (thing|move|step) i would (do|take)\b",
     "'the next step I would take …' trailer punts the next concrete action"),
    (r"\b(step|step now|step here) (is|would be|will be)\s+(straightforward|simple|clear)\b",
     "'step is straightforward' trailer punts the next concrete action"),
    (r"\bif you want,\s+i('ll| will| can)\s+(continue|do|take|handle|implement|fix|add|wire|expand|look|proceed)\b",
     "'if you want, I'll …' trailer punts the next concrete action"),
]


def _tail(text: str) -> str:
    t = (text or "").rstrip()
    if len(t) <= TAIL_CHARS:
        return t
    return t[-TAIL_CHARS:]


# Regex for content the matcher should IGNORE — quoted examples, code
# fences, inline backticks, and block quotes. Matching inside these is
# documentation of the anti-pattern, not the anti-pattern itself.
# Order matters: longer structural forms first.
_STRIP_PATTERNS = [
    re.compile(r"```[\s\S]*?```", re.MULTILINE),     # fenced code blocks
    re.compile(r"`[^`\n]*`"),                         # inline `code`
    re.compile(r'"[^"\n]{1,200}"'),                   # "double quoted"
    re.compile(r"'[^'\n]{1,200}'"),                   # 'single quoted'
    re.compile(r"[“”][^“”\n]{1,200}[“”]"),            # smart quotes
    re.compile(r"‘[^’\n]{1,200}’"),                   # smart single quotes
    re.compile(r"^\s*>\s.*$", re.MULTILINE),          # > blockquote lines
]


def _strip_quotes_and_code(text: str) -> str:
    """Remove quoted, backticked, and blockquoted content so the matcher
    does not fire on the hook's own documentation."""
    out = text
    for pat in _STRIP_PATTERNS:
        out = pat.sub("", out)
    return out


def _load_last_assistant(transcript_path: str) -> str:
    """Return the concatenated text of the most recent assistant turn."""
    if not transcript_path or not os.path.exists(transcript_path):
        return ""
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return ""

    # Walk backwards; accumulate the last assistant turn's text blocks.
    # A "turn" is a contiguous run of assistant messages before the next user.
    assistant_chunks: list[str] = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except (ValueError, TypeError):
            continue
        role = (entry.get("type") or entry.get("role") or "").lower()
        if role == "user":
            if assistant_chunks:
                break
            continue
        if role != "assistant":
            continue
        msg = entry.get("message") or entry
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, str):
            assistant_chunks.append(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    t = block.get("text")
                    if isinstance(t, str):
                        assistant_chunks.append(t)

    assistant_chunks.reverse()
    return "\n".join(assistant_chunks)


def _find_hedge(text: str) -> tuple[str, str] | None:
    """Return (matched_phrase, reason) or None."""
    tail = _tail(text)
    if not tail:
        return None
    # Ignore quoted examples and code — those are documentation, not hedges.
    scanned = _strip_quotes_and_code(tail).lower()
    for pattern, reason in HEDGE_PATTERNS:
        m = re.search(pattern, scanned)
        if m:
            return (m.group(0), reason)
    return None


def _load_payload() -> dict[str, object]:
    try:
        payload = json.load(sys.stdin)
    except (ValueError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def main() -> int:
    payload = _load_payload()
    if not payload:
        return 0

    transcript_path = str(payload.get("transcript_path", "") or "")
    assistant_text = str(payload.get("assistant_text", "") or "")

    # Allow explicit bypass via env — useful for controlled situations where
    # genuine uncertainty must be surfaced without blocking.
    if os.environ.get("WIZARD_HOOK_ALLOW_CAVEATS") == "1":
        return 0

    text = assistant_text or _load_last_assistant(transcript_path)
    if not text:
        return 0

    hit = _find_hedge(text)
    if not hit:
        return 0

    phrase, reason = hit
    msg = (
        f"STOP BLOCKED: hedge/caveat language detected — {reason} "
        f"(matched: \"{phrase}\"). The user explicitly asked you to drive "
        f"the real user flow yourself instead of shipping 'if next run still fails' "
        f"trailers. Reproduce the symptom against the current binary, observe, "
        f"and iterate until the end-to-end flow works. Then state the observed "
        f"result, not a hedge. Override once with WIZARD_HOOK_ALLOW_CAVEATS=1 "
        f"only when genuine up-front uncertainty truly cannot be resolved now."
    )
    # Exit code 2 + stderr message is the Claude Code convention for a
    # blocking Stop hook.
    sys.stderr.write(msg)
    return 2


if __name__ == "__main__":
    sys.exit(main())
