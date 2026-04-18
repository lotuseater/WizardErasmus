#!/usr/bin/env python3
"""PostToolUse hook — structural error auto-recall.

Before this hook existed, CLAUDE.md told Claude: "on any error, call
`recall_memories(query=error_text)` to check if seen before." That is
advisory — the model sees the instruction, decides whether to comply,
and usually ignores it when it is busy fixing the error.

This hook makes it structural. When a Bash/smart_build/smart_test tool
call produces output containing error keywords, it:
- extracts a compact error signature from the output
- calls wizard_db.recall_memories directly
- posts the top match onto the hook_bus targeted at cognitive_pulse
- cognitive_pulse surfaces the match on the NEXT UserPromptSubmit as a
  signal, so Claude sees "FROM error_recall: similar error X happened
  before, resolution was Y" without having to invoke any MCP tool.

Fail-open: any exception exits 0 with no output. A broken hook must
never block tool execution.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("WIZARD_HOOK", "1")

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))


ERROR_KEYWORDS = (
    "error:", "traceback", "exception", "fatal", "segfault",
    "undefined reference", "cannot find", "not found", "permission denied",
    "failed with exit", "build failed", "test failed", "compilation terminated",
    "syntaxerror", "typeerror", "valueerror", "keyerror", "attributeerror",
    "modulenotfounderror", "importerror", "assertionerror", "runtimeerror",
    "panicked at", "fatal error",
)

SKIP_KEYWORDS = (
    # Benign mentions that look like errors but aren't
    "no error", "0 errors", "error_count=0", "--output-on-failure",
)


def _extract_error_signature(text: str) -> str:
    """Pick the most informative error line from tool output."""
    if not text:
        return ""
    lower = text.lower()
    if any(sk in lower for sk in SKIP_KEYWORDS):
        if not any(kw in lower for kw in ERROR_KEYWORDS):
            return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    best = ""
    best_score = -1
    for ln in lines[-40:]:
        lw = ln.lower()
        score = sum(1 for kw in ERROR_KEYWORDS if kw in lw)
        if score > best_score and 10 < len(ln) < 300:
            best_score = score
            best = ln
    if not best and lines:
        best = lines[-1][:300]
    # Strip file:line prefixes that change between runs
    best = re.sub(r"^\s*[A-Za-z]:[^\s]+:\d+[:\s]*", "", best)
    best = re.sub(r"\s+", " ", best).strip()
    return best[:240]


def _should_process(tool_name: str, tool_input: dict, tool_output: str) -> bool:
    if not tool_output:
        return False
    lower = tool_output.lower()
    if not any(kw in lower for kw in ERROR_KEYWORDS):
        return False
    if tool_name == "Bash":
        cmd = (tool_input.get("command") or "") if isinstance(tool_input, dict) else ""
        cl = cmd.lower()
        # Skip grep/rg commands: matching the word "error" in a file isn't an error.
        if cl.startswith(("grep", "rg ", "rg.exe")) or " grep " in cl or " rg " in cl:
            return False
        if " --help" in cl or cl.endswith(" --help"):
            return False
    return True


def _recall(signature: str) -> dict | None:
    try:
        import wizard_db  # type: ignore
    except Exception:
        return None
    try:
        results = wizard_db.recall_memories(
            query=signature,
            memory_type="episodic",
            max_results=3,
        )
    except TypeError:
        # Older signature
        try:
            results = wizard_db.recall_memories(signature, "episodic", 3)
        except Exception:
            return None
    except Exception:
        return None
    if not results:
        return None
    if isinstance(results, dict):
        items = results.get("memories") or results.get("results") or []
    elif isinstance(results, list):
        items = results
    else:
        return None
    if not items:
        return None
    top = items[0]
    title = top.get("title") or top.get("summary") or top.get("content", "")[:80]
    return {"title": str(title)[:120], "count": len(items)}


def _post_to_bus(signature: str, recall: dict | None) -> None:
    try:
        from hook_utils import hook_send  # type: ignore
    except Exception:
        return
    try:
        if recall:
            summary = (
                f"Error seen before ({recall['count']} match): {recall['title']}. "
                f"Signature: {signature[:140]}"
            )
        else:
            summary = f"New error (no prior memory): {signature[:180]}"
        hook_send(
            source="error_recall",
            message_type="error_detected",
            payload={"summary": summary, "signature": signature},
            target="cognitive_pulse",
        )
    except Exception:
        pass


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    if tool_name not in ("Bash", "mcp__wizard__smart_build", "mcp__wizard__smart_test"):
        sys.exit(0)

    tool_input = event.get("tool_input") or {}
    tool_response = event.get("tool_response") or event.get("tool_output") or ""
    if isinstance(tool_response, dict):
        tool_output = json.dumps(tool_response)[:4000]
    else:
        tool_output = str(tool_response)[:4000]

    if not _should_process(tool_name, tool_input, tool_output):
        sys.exit(0)

    signature = _extract_error_signature(tool_output)
    if not signature:
        sys.exit(0)

    recall = _recall(signature)
    _post_to_bus(signature, recall)
    sys.exit(0)


if __name__ == "__main__":
    main()
