#!/usr/bin/env python3
"""PostToolUse hook — surprise-gated episodic memory writer.

The matcher for smart_test / smart_build / error_diagnosis errors has
existed for a while (see error_recall_hook which posts to the bus). What
was missing is the *writer*: when Claude hits an error that has never
been recorded, nothing actually stores the episode. Titans (arXiv
2501.00663) and the Episodic-Memory-Missing-Piece paper (arXiv
2502.06975) both argue that this is the single most impactful gap:
(a) write on surprise only, (b) persist with when/where/why relations
so later recall can ground in context.

This hook closes both gaps:
  - Extract an error signature from tool output.
  - Call wizard_db.recall_memories for similar past episodes.
  - If none are sufficiently similar (Jaccard token overlap < 0.60),
    call wizard_db.save_memory with memory_type='episodic', plus
    explicit when/where/why fields folded into the content body so the
    contextual-relation triplet is permanently recoverable.
  - If a similar episode exists, skip. This avoids flooding the corpus
    with near-duplicates (the failure mode Titans highlights).

Fail-open: any exception exits silently. A broken writer must never
disrupt tool execution.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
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

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

SURPRISE_THRESHOLD = float(os.environ.get("WIZARD_SURPRISE_THRESHOLD", "0.60"))
RECALL_LIMIT = int(os.environ.get("WIZARD_SURPRISE_RECALL_LIMIT", "3"))
WATCHED_TOOLS = frozenset({
    "Bash",
    "mcp__wizard__smart_test",
    "mcp__wizard__smart_build",
    "mcp__wizard__error_diagnosis",
})

ERROR_KEYWORDS = (
    "error:", "traceback", "exception", "fatal", "segfault",
    "undefined reference", "cannot find", "not found", "permission denied",
    "failed with exit", "build failed", "test failed", "compilation terminated",
    "syntaxerror", "typeerror", "valueerror", "keyerror", "attributeerror",
    "modulenotfounderror", "importerror", "assertionerror", "runtimeerror",
    "panicked at", "fatal error",
)

SKIP_KEYWORDS = (
    "no error", "0 errors", "error_count=0", "--output-on-failure",
)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_STOP = frozenset({
    "the", "and", "for", "with", "from", "this", "that", "not",
    "error", "failed", "fail", "test", "build", "line", "file",
    "none", "true", "false", "call", "called", "stack",
})


def _tokens(text: str) -> frozenset[str]:
    if not text:
        return frozenset()
    return frozenset(
        t.lower() for t in _TOKEN_RE.findall(text)
        if t.lower() not in _STOP and len(t) >= 3
    )


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    uni = len(a | b)
    return inter / uni if uni else 0.0


def _extract_signature(text: str) -> str:
    if not text:
        return ""
    lower = text.lower()
    if any(sk in lower for sk in SKIP_KEYWORDS) and not any(kw in lower for kw in ERROR_KEYWORDS):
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
    best = re.sub(r"^\s*[A-Za-z]:[^\s]+:\d+[:\s]*", "", best)
    best = re.sub(r"\s+", " ", best).strip()
    return best[:240]


def _extract_output(event: dict) -> str:
    r = event.get("tool_response")
    if r is None:
        r = event.get("toolResponse") or event.get("tool_output") or ""
    if isinstance(r, str):
        return r
    if isinstance(r, dict):
        for key in ("content", "output", "text", "stdout"):
            v = r.get(key)
            if isinstance(v, str):
                return v
            if isinstance(v, list):
                out = []
                for item in v:
                    if isinstance(item, dict):
                        t = item.get("text") or item.get("content")
                        if isinstance(t, str):
                            out.append(t)
                    elif isinstance(item, str):
                        out.append(item)
                if out:
                    return "\n".join(out)
        try:
            return json.dumps(r, ensure_ascii=False)
        except Exception:
            return ""
    return str(r) if r else ""


def _should_process(tool_name: str, tool_input: dict, tool_output: str) -> bool:
    if tool_name not in WATCHED_TOOLS:
        return False
    if not tool_output:
        return False
    lower = tool_output.lower()
    if not any(kw in lower for kw in ERROR_KEYWORDS):
        return False
    if tool_name == "Bash":
        cmd = (tool_input.get("command") or "") if isinstance(tool_input, dict) else ""
        cl = cmd.lower()
        if cl.startswith(("grep", "rg ", "rg.exe")) or " grep " in cl or " rg " in cl:
            return False
        if " --help" in cl or cl.endswith(" --help"):
            return False
    return True


def _recall(signature: str):
    try:
        import wizard_db  # type: ignore
    except Exception:
        return []
    try:
        results = wizard_db.recall_memories(
            query=signature,
            memory_type="episodic",
            max_results=RECALL_LIMIT,
        )
    except Exception:
        return []
    if isinstance(results, dict):
        items = results.get("memories") or results.get("results") or []
    elif isinstance(results, list):
        items = results
    else:
        items = []
    return items or []


def _is_surprising(signature: str, recalled) -> bool:
    """Return True if no recalled memory overlaps the signature enough.

    We match against the title only (which is "Error: " + signature) rather
    than content, because content carries when/where/why metadata whose
    tokens dilute the overlap below any useful threshold.
    """
    if not recalled:
        return True
    sig_tokens = _tokens(signature)
    if not sig_tokens:
        return False  # Nothing to anchor — don't write noise.
    best = 0.0
    for m in recalled:
        title = m.get("title") or ""
        toks = _tokens(title)
        j = _jaccard(sig_tokens, toks)
        if j > best:
            best = j
    return best < SURPRISE_THRESHOLD


def _session_id() -> str:
    for key in ("CLAUDE_SESSION_ID", "CODEX_SESSION_ID", "WIZARD_AGENT_SESSION"):
        v = os.environ.get(key)
        if v:
            return v[:64]
    return "unknown"


def _project_scope() -> str:
    cwd = (
        os.environ.get("CLAUDE_PROJECT_DIR")
        or os.environ.get("CODEX_PROJECT_DIR")
        or os.getcwd()
    )
    return Path(cwd).name or "unknown"


def _save(signature: str, tool_name: str, output: str) -> bool:
    try:
        import wizard_db  # type: ignore
    except Exception:
        return False
    try:
        when = time.strftime("%Y-%m-%dT%H:%M:%S")
        where = _project_scope()
        why = tool_name
        title = ("Error: " + signature)[:120]
        # Content body keeps the full signature and folds in the contextual
        # relation triplet (when/where/why) at the top so a future recall
        # reconstructs grounding without additional lookups.
        content = (
            f"when: {when}\n"
            f"where: {where}\n"
            f"why: triggered by {why}\n"
            f"session: {_session_id()}\n\n"
            f"Error signature:\n{signature}\n\n"
            f"Tail of tool output (clipped):\n{output[-800:]}"
        )
        kw = _tokens(signature)
        keywords = ",".join(sorted(kw)[:12])
        wizard_db.save_memory(
            memory_type="episodic",
            title=title,
            content=content,
            category="auto_error",
            keywords=keywords,
            confidence=0.6,
            project_scope=where,
            source="error_memory_hook",
            visibility="global",
        )
        return True
    except Exception:
        return False


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name") or event.get("toolName") or ""
    tool_input = event.get("tool_input") or event.get("toolInput") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    output = _extract_output(event)
    output = output[:4000] if output else ""

    if not _should_process(tool_name, tool_input, output):
        sys.exit(0)

    signature = _extract_signature(output)
    if not signature:
        sys.exit(0)

    try:
        recalled = _recall(signature)
        if _is_surprising(signature, recalled):
            _save(signature, tool_name, output)
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
