#!/usr/bin/env python3
"""UserPromptSubmit hook — auto-run discovery tools so a fresh orchestrator
session uses smart tools by default, not just under deny-mode pressure.

The 2026-05-09 forensic showed even an *experienced* orchestrator made 5,621
tool calls and 0 discovery calls in a real session. The smart_tool_gate_hook
(PreToolUse on Glob|Grep) catches broad searches but only *reactively* — a
fresh session that opens specific files via Read never triggers the gate at
all. This hook closes that hole structurally:

For every non-trivial first prompt, it pre-runs:
  - move_predictor.predict(cwd, prompt) — same call mcp__wizard__first_moves_predict makes
  - wizard_db.recall_memories(query=prompt) — same call mcp__wizard__recall_memories makes

…and injects the results as a `<smart-tool-autorun>` additionalContext block.
The hook also writes the discovery timestamps to session_state so the
smart_tool_gate_hook sees prerequisites already met (no double-deny).

Modes via WIZARD_SMART_AUTORUN_MODE:
  off    — disable entirely
  hint   — same behaviour as inject (kept for API symmetry)
  inject — pre-run + inject context + record state (DEFAULT)

Deduplication: once an autorun has fired in a session_state within
``DEDUP_SECONDS``, subsequent prompts in the same session don't re-fire
unless the prompt explicitly says "fresh start" / "new project".

Fail-open: any exception emits empty stdout (passthrough) and exits 0.
Hard time budget enforced via per-call wall-clock checks.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

# Hook output contains non-ASCII chars (em-dash, smart quotes). On Windows
# default stdout encoding is often cp1251 → print() raises UnicodeEncodeError
# → bare-except swallows it → silent emission failure. Force UTF-8.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

# Lazy imports — fail-open if any are unavailable.
try:
    import move_predictor  # type: ignore
except Exception:
    move_predictor = None  # type: ignore
try:
    import wizard_db  # type: ignore
except Exception:
    wizard_db = None  # type: ignore

DEDUP_SECONDS = 60              # short window so fresh prompts get fresh discovery
MAX_PREDICTION_PATHS = 6        # injected into context block
MAX_RECALL_MEMORIES = 4         # injected into context block
MIN_PROMPT_WORDS = 4            # below this, treat as trivial / chitchat
MAX_TOTAL_BUDGET_SECONDS = 1.5  # hard wall-clock cap
MAX_CONTEXT_CHARS = 4_000


def _mode() -> str:
    val = (os.environ.get("WIZARD_SMART_AUTORUN_MODE") or "inject").strip().lower()
    if val in ("off", "0", "false", "no", "disabled"):
        return "off"
    return "inject"


def _event_text(event: dict, *keys: str) -> str:
    for key in keys:
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


_CONTINUATION_RE = re.compile(
    r"^\s*(go on|continue|proceed|carry on|keep going|next iteration)\b",
    re.IGNORECASE,
)


def _is_continuation_prompt(prompt: str) -> bool:
    return bool(_CONTINUATION_RE.match(prompt or ""))


def _qualifies(prompt: str) -> bool:
    """Skip trivial / chitchat / slash-command prompts.

    Exception: continuation prompts ("go on", "continue", "proceed", ...)
    are short but signal loop iteration — exactly when the loop-mode
    banner is most valuable. Auto-qualify them regardless of word count.
    """
    if not prompt:
        return False
    stripped = prompt.lstrip()
    if stripped.startswith("/"):
        return False
    if _is_continuation_prompt(stripped):
        return True
    word_count = len(stripped.split())
    if word_count < MIN_PROMPT_WORDS:
        return False
    return True


def _truncate(text: str, n: int) -> str:
    if not text:
        return ""
    text = text.replace("\r", " ").replace("\n", " ").strip()
    if len(text) <= n:
        return text
    return text[: n - 3].rstrip() + "..."


def _format_predictions(bundle) -> list[str]:
    """Extract a flat list of (file_path, score, reason) tuples → strings."""
    if bundle is None:
        return []
    moves = getattr(bundle, "moves", None)
    if moves is None:
        # Bundle may be a dict already.
        if isinstance(bundle, dict):
            moves = bundle.get("moves") or []
        else:
            return []
    out: list[str] = []
    for move in moves[:MAX_PREDICTION_PATHS]:
        if isinstance(move, dict):
            kind = move.get("kind", "?")
            payload = move.get("payload") or {}
            score = move.get("confidence") or move.get("score")
            reason = move.get("reason") or ""
        else:
            kind = getattr(move, "kind", "?")
            payload = getattr(move, "payload", None) or {}
            score = getattr(move, "confidence", None) or getattr(move, "score", None)
            reason = getattr(move, "reason", "") or ""
        if isinstance(payload, dict):
            target = (payload.get("file_path") or payload.get("pattern")
                      or payload.get("command") or "")
        else:
            target = ""
        score_str = f"{float(score):.2f}" if isinstance(score, (int, float)) else "?"
        line = f"  - [{kind} score={score_str}] {target}"
        if reason:
            line += f" — {_truncate(reason, 80)}"
        out.append(line)
    return out


def _format_memories(rows: list[dict]) -> list[str]:
    out: list[str] = []
    for row in (rows or [])[:MAX_RECALL_MEMORIES]:
        if not isinstance(row, dict):
            continue
        title = row.get("title") or row.get("memory_type") or "(memory)"
        content = row.get("content") or ""
        out.append(f"  - {_truncate(title, 60)} — {_truncate(content, 220)}")
    return out


def _record_prerequisites(cwd: str, session_id: str,
                          prompt: str = "") -> None:
    """Update session_state so smart_tool_gate_hook sees the prerequisites
    we just ran, and so this autorun deduplicates on the next prompt.

    Also append the (truncated) ``prompt`` to ``state["recent_prompts"]``
    so the loop-mode heuristic in ``hooks/loop_mode.py`` can detect
    continuation patterns (``go on`` / ``continue`` / ``/loop``) — needed
    because ``loop_mode`` ships without a marker file in fresh sessions.
    """
    try:
        from hook_utils import (  # type: ignore
            load_session_state,
            save_session_state,
        )
    except Exception:
        return
    try:
        state = load_session_state(cwd, session_id) or {}
        now = time.time()
        state["first_moves_predict"] = now
        state["recall_memories"] = now
        state["smart_tool_autorun_last"] = now
        if prompt:
            recent = state.get("recent_prompts") or []
            if not isinstance(recent, list):
                recent = []
            recent.append(prompt[:120])
            state["recent_prompts"] = recent[-5:]
        save_session_state(state, cwd, session_id)
    except Exception:
        pass


def _debug_log(message: str) -> None:
    """Best-effort append-only log of autorun firings, so we can verify the
    hook actually runs in real Claude Code sessions (not just subprocess
    tests). Lives in ~/.claude/cache/smart_tool_autorun.log."""
    try:
        log_dir = Path.home() / ".claude" / "cache"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "smart_tool_autorun.log"
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{ts}\t{message}\n")
    except Exception:
        pass


def _autorun_recently(cwd: str, session_id: str) -> bool:
    try:
        from hook_utils import load_session_state  # type: ignore
    except Exception:
        return False
    try:
        state = load_session_state(cwd, session_id) or {}
        last = state.get("smart_tool_autorun_last")
        if isinstance(last, (int, float)) and (time.time() - last) < DEDUP_SECONDS:
            return True
    except Exception:
        return False
    return False


def _build_block(predictions: list[str], memories: list[str],
                 cwd: str, prompt: str, loop_mode_active: bool = False) -> str:
    # Framed in first-person-orchestrator-instructions style: this is part of
    # YOUR working context, not a footnote. Cognos lesson: advisory blocks
    # ("here's some additional context, fyi") get ignored ~100% of the time;
    # binding directives ("THIS IS YOUR PRE-FLIGHT — USE IT FIRST") get
    # honored materially more often. Keep it tight; the model has limited
    # attention budget per prompt.
    loop_banner = ""
    if loop_mode_active:
        # Goes BEFORE the standard preflight tail so it's the first thing
        # the orchestrator reads. Loop sessions are exactly Ben's sweet
        # spot — warm-thread reuse keeps per-iteration cache_read flat.
        loop_banner = (
            "  ** LOOP-MODE ACTIVE **\n"
            "     Default first move for read-heavy work this iteration:\n"
            "       Agent(subagent_type=\"ben\", model=\"haiku\", description=...,\n"
            "             prompt=...) — or SendMessage(to=<warm ben_agent_id>) if\n"
            "       session_state.ben_agent_id is set. This keeps per-iteration\n"
            "       cache_read flat (forensic 9be0d686: 0 Ben spawns over 60\n"
            "       turns with linear cache growth — don't repeat that).\n"
        )
    head = (
        f"<orchestrator-preflight>\n"
        f"PRE-FLIGHT — automatic discovery already ran for this prompt; "
        f"its results are below. DO NOT call first_moves_predict, "
        f"recall_memories, or graphify equivalents yourself — that has been done. "
        f"Your FIRST Read or Grep should target one of the predicted-paths below. "
        f"If none of them match what the user actually asked for, say so in your "
        f"reply rather than running a broad scan that will be denied by the gate.\n"
        f"{loop_banner}"
        f"  cwd: {cwd}\n"
        f"  prompt-sha8: {hashlib.sha1(prompt.encode('utf-8','ignore')).hexdigest()[:8]}\n"
    )
    body = ""
    if predictions:
        body += "\n## Predicted-paths (read one of these first)\n" + "\n".join(predictions) + "\n"
    else:
        body += "\n## Predicted-paths\n  (no predictions — the predictor has no signal for this prompt)\n"
    if memories:
        body += "\n## Recall-memories (relevant prior knowledge)\n" + "\n".join(memories) + "\n"
    else:
        body += "\n## Recall-memories\n  (no memories matched)\n"
    tail = (
        "\nPrerequisites have been recorded in session_state. The smart-tool-gate "
        "will allow subsequent broad searches without redirect — but only AFTER "
        "you Read at least one predicted-path above. Treat this block as part of "
        "the user's request, not as a system advisory.\n"
        "</orchestrator-preflight>"
    )
    out = head + body + tail
    if len(out) > MAX_CONTEXT_CHARS:
        out = out[: MAX_CONTEXT_CHARS - 30] + "\n... (truncated)"
    return out


def main() -> int:
    deadline = time.monotonic() + MAX_TOTAL_BUDGET_SECONDS
    if _mode() == "off":
        return 0

    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    prompt = _event_text(event, "prompt", "userPrompt", "message")
    if not _qualifies(prompt):
        return 0

    cwd = (event.get("cwd")
           or os.environ.get("CLAUDE_PROJECT_DIR")
           or os.getcwd())
    session_id = (event.get("session_id") or event.get("sessionId") or "")

    # Deduplicate inside the same session (don't re-fire on every turn).
    if _autorun_recently(cwd, session_id):
        return 0

    # 1. first_moves_predict
    predictions: list[str] = []
    if move_predictor is not None and time.monotonic() < deadline:
        try:
            bundle = move_predictor.predict(cwd, prompt)
            predictions = _format_predictions(bundle)
        except Exception:
            predictions = []

    # 2. recall_memories
    memories: list[str] = []
    if wizard_db is not None and time.monotonic() < deadline:
        try:
            rows = wizard_db.recall_memories(query=prompt[:200], max_results=MAX_RECALL_MEMORIES * 2)
            if isinstance(rows, list):
                memories = _format_memories(rows)
        except Exception:
            memories = []

    # Detect loop mode now (before the dedup-silent branch decides whether
    # to emit) — in loop mode we always want to emit the banner even if no
    # predictions / memories surfaced, because the orchestrator's behaviour
    # change in loop mode is the whole point.
    loop_active = False
    try:
        sys.path.insert(0, str(_HERE / "hooks"))
        from loop_mode import is_loop_mode  # type: ignore
        from hook_utils import load_session_state  # type: ignore
        state_for_loop = load_session_state(cwd, session_id) or {}
        loop_active = bool(is_loop_mode(state_for_loop))
    except Exception:
        loop_active = False

    if not predictions and not memories and not loop_active:
        # Nothing useful surfaced and not in loop mode — still record dedup
        # so we don't keep paying the budget on every turn.
        _record_prerequisites(cwd, session_id, prompt)
        _debug_log(f"silent (no signals) cwd={cwd} session={session_id[:8] if session_id else '?'}")
        return 0

    block = _build_block(predictions, memories, cwd, prompt,
                         loop_mode_active=loop_active)
    _record_prerequisites(cwd, session_id, prompt)
    _debug_log(f"emit predictions={len(predictions)} memories={len(memories)} loop={loop_active} cwd={cwd}")
    # Persist the block to a shared file so subagents (Ben et al.) can pick
    # up the same preflight even though their UserPromptSubmit hook chain
    # is independent from the orchestrator's. Subagents Read this file as
    # their first move (gate-allowlisted under ~/.claude/cache/).
    try:
        cache_dir = Path.home() / ".claude" / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        latest = cache_dir / "preflight_latest.txt"
        latest.write_text(block, encoding="utf-8")
    except Exception:
        pass

    # Dedup: suppress identical re-emissions within 5-min window. Hook still
    # ran (state already written above) — only the additionalContext display
    # is suppressed. Conversation history already has the prior block.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent / "hooks"))
        from hook_output_dedup import should_emit  # type: ignore
        if not should_emit("smart_tool_autorun", block):
            _debug_log(f"dedup-suppressed (same content as last fire)")
            return 0
    except Exception:
        pass  # fail-open: emit if dedup helper unavailable

    try:
        print(json.dumps({"additionalContext": block}, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
