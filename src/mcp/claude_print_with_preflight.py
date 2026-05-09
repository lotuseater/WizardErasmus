#!/usr/bin/env python3
"""Wrapper for `claude --print` that injects smart-tool discovery into the
prompt itself — works around the fact that Claude Code's UserPromptSubmit
hooks (graphify_scout, smart_tool_autorun, etc.) don't fire in --print mode.

Field-test forensic (2026-05-09): a fresh ``claude --print`` session in
DonutGame issued 34 tool_use blocks and 0 discovery calls, while the
autorun hook would have surfaced 6 predicted paths + 4 relevant memories.
The hooks fire correctly in interactive mode (confirmed via the autorun
debug log) but are silent in --print, so any non-interactive field test
can't see them.

This wrapper closes that gap by:
  1. running ``move_predictor.predict(cwd, prompt)`` directly
  2. running ``wizard_db.recall_memories(query=prompt[:200])`` directly
  3. building an ``<orchestrator-preflight>`` block from those results
  4. PREPENDING the block to the user task as part of the prompt itself
     — so the orchestrator sees discovery results before its first turn

Usage:
    py -3.14 claude_print_with_preflight.py [--cwd PATH] -- "<user task>"
    py -3.14 claude_print_with_preflight.py --cwd C:/path/to/repo --output-format stream-json --verbose -- "<task>"

Any args that aren't `--cwd PATH` or `--` are forwarded verbatim to
``claude --print``. The user task (everything after ``--``) becomes the
prompt with the preflight block prepended.

This is exactly the "inject discovery as part of the user prompt, not as
advice" mechanism — the model treats the preflight as user-provided
context indivisible from the actual ask, instead of a separate hook
output it can ignore.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

# Lazy imports — the wrapper still works (passes through to claude) if
# wizard infrastructure isn't available; it just doesn't get to inject.
try:
    import move_predictor  # type: ignore
except Exception:
    move_predictor = None  # type: ignore
try:
    import wizard_db  # type: ignore
except Exception:
    wizard_db = None  # type: ignore

MAX_PREDICTIONS = 4         # field test: orchestrator reads 1-2; tail is noise
MAX_MEMORIES = 3            # similar: top match dominates utility
MAX_BLOCK_CHARS = 3_000     # ~750 tokens budget for preflight block
MIN_PROMPT_WORDS = 6        # skip preflight for trivial prompts ("what's the time")
MEMORY_CONTENT_CHARS = 160  # was 220 — top match is what matters
PROMPT_REPEAT_CACHE_SECONDS = 120  # reuse preflight if same prompt within window


def _format_predictions(bundle) -> list[str]:
    if bundle is None:
        return []
    moves = getattr(bundle, "moves", None)
    if moves is None and isinstance(bundle, dict):
        moves = bundle.get("moves") or []
    if not moves:
        return []
    out: list[str] = []
    for move in moves[:MAX_PREDICTIONS]:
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
            short = reason if len(reason) <= 80 else reason[:77] + "..."
            line += f" — {short}"
        out.append(line)
    return out


def _format_memories(rows: list[dict]) -> list[str]:
    out: list[str] = []
    for row in (rows or [])[:MAX_MEMORIES]:
        if not isinstance(row, dict):
            continue
        title = row.get("title") or row.get("memory_type") or "(memory)"
        content = row.get("content") or ""
        title_short = title if len(title) <= 60 else title[:57] + "..."
        if len(content) > MEMORY_CONTENT_CHARS:
            body_short = content[: MEMORY_CONTENT_CHARS - 3] + "..."
        else:
            body_short = content
        body_short = body_short.replace("\r", " ").replace("\n", " ").strip()
        out.append(f"  - {title_short} — {body_short}")
    return out


def _build_preflight_block(predictions: list[str], memories: list[str],
                           cwd: str, prompt: str) -> str:
    head = (
        "<orchestrator-preflight>\n"
        "PRE-FLIGHT (treat this as part of the user's request, not a system note).\n"
        "Automatic discovery already ran — DO NOT call first_moves_predict, "
        "recall_memories, or graphify equivalents yourself. Read one of the "
        "predicted-paths below as your first move; only one needs opening.\n"
        f"  cwd: {cwd}\n"
        f"  prompt-sha8: {hashlib.sha1(prompt.encode('utf-8','ignore')).hexdigest()[:8]}\n"
    )
    body = ""
    if predictions:
        body += "\n## Predicted-paths (read one of these first)\n" + "\n".join(predictions) + "\n"
    else:
        body += "\n## Predicted-paths\n  (no predictions — use scoped Grep/Read for what the user asked)\n"
    if memories:
        body += "\n## Recall-memories (relevant prior knowledge)\n" + "\n".join(memories) + "\n"
    else:
        body += "\n## Recall-memories\n  (no memories matched)\n"
    tail = (
        "\nIF NONE OF THE PREDICTED PATHS FIT: say so and proceed with scoped\n"
        "search; do not run a broad Glob/Grep at the project root — the gate\n"
        "will deny it.\n"
        "</orchestrator-preflight>\n"
    )
    out = head + body + tail
    if len(out) > MAX_BLOCK_CHARS:
        out = out[: MAX_BLOCK_CHARS - 30] + "\n... (truncated)"
    return out


def _prompt_repeat_cache_path() -> Path:
    return Path.home() / ".claude" / "cache" / "preflight_prompt_cache.json"


def _load_prompt_cache() -> dict:
    """Per-prompt-sha8 cache of recently built preflight blocks. Lets us
    skip the predictor+recall round trip when the same prompt fires
    twice in quick succession (e.g., a rerun after a tweak)."""
    try:
        return json.loads(_prompt_repeat_cache_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_prompt_cache(cache: dict) -> None:
    try:
        path = _prompt_repeat_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        # Cap cache to last 16 entries to bound disk usage.
        if len(cache) > 16:
            items = sorted(cache.items(), key=lambda kv: kv[1].get("ts", 0), reverse=True)[:16]
            cache = dict(items)
        path.write_text(json.dumps(cache), encoding="utf-8")
    except Exception:
        pass


def build_preflight(cwd: str, user_task: str, deadline: float) -> str:
    """Run move_predictor + wizard_db.recall_memories and return a
    ready-to-prepend preflight block. Best-effort; returns empty string
    if both signal sources fail."""
    # Cheap exits: trivial prompts and short questions don't need preflight.
    # The model can answer "what's the time" without discovery.
    if len((user_task or "").split()) < MIN_PROMPT_WORDS:
        return ""

    # Per-prompt cache: same prompt within PROMPT_REPEAT_CACHE_SECONDS
    # reuses the previously built block (no second predictor run).
    prompt_sha = hashlib.sha1(user_task.encode("utf-8", "ignore")).hexdigest()[:16]
    cache = _load_prompt_cache()
    cached = cache.get(prompt_sha)
    if cached and (time.time() - cached.get("ts", 0)) < PROMPT_REPEAT_CACHE_SECONDS:
        block = cached.get("block", "")
        if block:
            try:
                Path.home().joinpath(".claude", "cache", "preflight_latest.txt").write_text(block, encoding="utf-8")
            except Exception:
                pass
            return block

    predictions: list[str] = []
    memories: list[str] = []
    if move_predictor is not None and time.monotonic() < deadline:
        try:
            bundle = move_predictor.predict(cwd, user_task)
            predictions = _format_predictions(bundle)
        except Exception:
            predictions = []
    if wizard_db is not None and time.monotonic() < deadline:
        try:
            rows = wizard_db.recall_memories(query=user_task[:200], max_results=MAX_MEMORIES * 2)
            if isinstance(rows, list):
                memories = _format_memories(rows)
        except Exception:
            memories = []
    if not predictions and not memories:
        return ""
    block = _build_preflight_block(predictions, memories, cwd, user_task)
    # Mirror to the shared subagent cache so Ben et al. can pick up the same
    # preflight without re-running discovery. See ben/agents/ben.md.
    try:
        cache_dir = Path.home() / ".claude" / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "preflight_latest.txt").write_text(block, encoding="utf-8")
    except Exception:
        pass
    cache[prompt_sha] = {"ts": time.time(), "block": block}
    _save_prompt_cache(cache)
    return block


def _split_argv(argv: list[str]) -> tuple[list[str], list[str]]:
    """Split argv on the first ``--`` separator. Anything before is for
    the wrapper; everything after is the user task (joined into one prompt
    string)."""
    if "--" not in argv:
        return argv, []
    idx = argv.index("--")
    return argv[:idx], argv[idx + 1:]


def main() -> int:
    pre_args, task_args = _split_argv(sys.argv[1:])
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("--budget-seconds", type=float, default=2.0)
    parser.add_argument("--no-preflight", action="store_true")
    known, forwarded = parser.parse_known_args(pre_args)

    user_task = " ".join(task_args).strip()
    if not user_task:
        sys.stderr.write(
            "claude_print_with_preflight: missing user task — pass it after `--`\n"
        )
        return 2

    deadline = time.monotonic() + max(0.5, known.budget_seconds)
    preflight = "" if known.no_preflight else build_preflight(known.cwd, user_task, deadline)
    full_prompt = (preflight + "\n\n" + user_task) if preflight else user_task

    cmd = ["claude", "--print", "--dangerously-skip-permissions"] + forwarded + [full_prompt]
    sys.stderr.write(
        f"[preflight wrapper] cwd={known.cwd} prompt_chars={len(full_prompt)} "
        f"preflight_chars={len(preflight)} forwarded={forwarded}\n"
    )
    try:
        rc = subprocess.call(cmd, cwd=known.cwd)
    except KeyboardInterrupt:
        return 130
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
