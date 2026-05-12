#!/usr/bin/env python3
"""UserPromptSubmit hook — nudge Repomix for broad/exploratory prompts.

Fires only on high-precision triggers (explicit pack/explore/audit/repomix
phrases). Stays silent for targeted prompts so it doesn't compete with
`first_moves_hook` or `large_file_slicing_hint_hook`.

Fail-open: any exception emits empty stdout (passthrough) and exits 0.

Kill switch: set WIZARD_REPOMIX_HINT=0 to disable entirely.
"""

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


# High-precision triggers. Designed to fire on prompts where Repomix is the
# right answer and stay silent everywhere else (vs. `first_moves_predict`,
# which already covers narrow lookups, and `large_file_slicing_hint_hook`,
# which covers refactors).
TRIGGER_RE = re.compile(
    r"\b("
    r"repomix"
    r"|pack\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base)"
    r"|explore\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base|whole\s+(?:repo|codebase))"
    r"|overview\s+of\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base)"
    r"|audit\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base)"
    r"|review\s+(?:the\s+)?whole\s+(?:repo|codebase|code\s*base)"
    r"|survey\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base)"
    r"|understand\s+(?:the\s+)?(?:repo|codebase|code\s*base|whole\s+(?:repo|codebase))"
    r"|map\s+(?:out\s+)?(?:the\s+)?(?:repo|codebase|code\s*base)"
    r"|every\s+file\s+in\s+(?:the\s+)?(?:repo|codebase)"
    r")\b",
    re.IGNORECASE,
)


HINT = (
    "<repomix-narrowing>\n"
    "Broad/exploratory intent detected. Prefer Repomix over fanning out "
    "Read/Grep across the tree (~6.8× cheaper per the 2026-05-04 benchmark "
    "on this codebase):\n"
    "  1. `mcp__repomix__pack_codebase(directory=<repo>, compress=True)` "
    "— builds a single packed XML/Markdown tree.\n"
    "  2. `mcp__repomix__grep_repomix_output(pattern=...)` for keyword search.\n"
    "  3. `mcp__repomix__read_repomix_output(start_line=..., end_line=...)` "
    "to slice the pack instead of re-reading source files.\n"
    "Schemas are deferred — load first via "
    "`ToolSearch(query=\"select:mcp__repomix__pack_codebase,mcp__repomix__grep_repomix_output,mcp__repomix__read_repomix_output\")`.\n"
    "Skip this hint if the question is targeted to a known file — `first_moves_predict` is faster for that.\n"
    "</repomix-narrowing>"
)


def _event_text(event: dict, *keys: str) -> str:
    for key in keys:
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def main() -> int:
    if (os.environ.get("WIZARD_REPOMIX_HINT") or "").strip().lower() in {"0", "false", "no", "off"}:
        return 0
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0
    prompt = _event_text(event, "prompt", "userPrompt", "message")
    if not prompt or prompt.startswith("/"):
        return 0
    if not TRIGGER_RE.search(prompt):
        return 0
    # Dedup: HINT is a static constant, so consecutive trigger fires emit
    # IDENTICAL content. Each emit is ~300 chars × N repomix-trigger
    # prompts × remaining turns of cache_read. Strong dedup candidate.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent / "hooks"))
        from hook_output_dedup import should_emit  # type: ignore
        if not should_emit("repomix_route_hint", HINT):
            return 0
    except Exception:
        pass
    try:
        print(json.dumps({"additionalContext": HINT}))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
