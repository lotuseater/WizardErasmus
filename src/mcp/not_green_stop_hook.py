#!/usr/bin/env python3
"""Stop hook that prevents ending a turn while verification is still not green."""

from __future__ import annotations

import json
import os
import re
import sys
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


FAILURE_PATTERNS = (
    r"\bnot\s+green\b",
    r"\bstill\s+not\s+(?:green|passing|fixed)\b",
    r"\b(?:test|tests|pytest|ctest|build|verification|check|checks)\b[^\n]{0,140}\b(?:failed|failing|failure|error|not passing)\b",
    r"\b(?:failed|failing|failure|error)\b[^\n]{0,140}\b(?:test|tests|pytest|ctest|build|verification|check|checks)\b",
    r"\b\d+\s+failed\b",
    r"\bfailed:\s+\d+\b",
    r"\b(?:pytest|ctest|test|build)[^\n]{0,140}\btraceback \(most recent call last\):",
    r"\bassertionerror\b[^\n]{0,140}\b(?:pytest|ctest|test|build)\b",
)

BLOCKER_PATTERNS = (
    r"\bexternal blocker\b",
    r"\bblocked by\b",
    r"\bmissing (?:credential|credentials|secret|secrets|token|tokens|api key|license|hardware)\b",
    r"\brequires? (?:user|manual|admin|credential|credentials|secret|secrets|approval|permission)\b",
    r"\bneed(?:s)? (?:user|manual|admin|credential|credentials|secret|secrets|approval|permission)\b",
    r"\bapproval policy\b",
    r"\bdestructive\b",
)

PASS_PATTERNS = (
    r"\ball tests passed\b",
    r"\btests passed\b",
    r"\bctest passed\b",
    r"\bpytest passed\b",
    r"\bbuild passed\b",
    r"\bchecks passed\b",
    r"\bverification (?:passed|clean|green)\b",
    r"\b0\s+failed\b",
)


def _load_payload() -> dict[str, object]:
    try:
        payload = json.load(sys.stdin)
    except (ValueError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _scan_text(text: str) -> str:
    lowered = (text or "").lower()
    if not lowered.strip():
        return ""
    if any(re.search(pattern, lowered) for pattern in BLOCKER_PATTERNS):
        return ""
    scan = re.sub(r"\b0\s+failed\b", "", lowered)
    if any(re.search(pattern, scan) for pattern in FAILURE_PATTERNS):
        for line in text.splitlines():
            collapsed = " ".join(line.strip().split())
            if not collapsed:
                continue
            lower_line = collapsed.lower()
            if any(token in lower_line for token in ("not green", "failed", "failing", "failure", "error", "traceback", "pytest", "ctest", "build")):
                return collapsed[:180]
        return "verification is not green"
    if any(re.search(pattern, lowered) for pattern in PASS_PATTERNS):
        return ""
    return ""


def main() -> int:
    if os.environ.get("WIZARD_HOOK_ALLOW_NOT_GREEN") == "1":
        return 0

    payload = _load_payload()
    assistant_text = str(payload.get("assistant_text", "") or "")
    hit = _scan_text(assistant_text)
    if not hit:
        return 0

    reason = (
        f"STOP BLOCKED: verification is not green (matched: \"{hit}\"). "
        "Continue the same task: inspect the failure, fix the repo-controlled cause, "
        "rerun the smallest relevant verification, and only finalize when green or "
        "when a concrete external blocker is named."
    )
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
