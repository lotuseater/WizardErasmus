#!/usr/bin/env python3
"""UserPromptSubmit hook (CANDIDATE — not live): inject the winning delegation-economy
guidance (Variant B "checklist") into substantive prompts.

Background
----------
From the claude_delegation_hook_2026_06_19 benchmark: Variant B ("checklist"), a 6-step
DECOMPOSE->ESTIMATE->PLAN->DELEGATE>K->COORDINATE->INTEGRATE procedure, won the
delegate-tasks evaluation. This hook injects it verbatim, but ONLY when the prompt looks
non-trivial — the benchmark also showed vB causes over-ceremony on tiny prompts (a ~3k
CSS fix produced a module-breaking SyntaxError; a short chat got a redundant full plan).
The fix is a code-side size gate: the hook decides, NOT the model.

Gate heuristic
--------------
Primary: prompt length >= min_prompt_chars (default 280).
Secondary (multi-part signals, used only to log; primary gate is the sole injector):
  - Multiple non-empty lines (>= 2)
  - Bullet/enumeration markers
  - Multiple file/path tokens
Inject ONLY if primary gate passes; otherwise emit nothing (exit 0, no output).

State file (CANDIDATE default = this output dir, NOT ~/.claude)
--------------------------------------------------------------
  {
    "status": "active" | "disabled",
    "k": 20000,
    "min_prompt_chars": 280
  }
Missing / unreadable -> defaults (active, k=20000, min_prompt_chars=280).
status disabled -> emit nothing.

K is formatted into the injection text at runtime so changing k in the state file
produces a correctly updated injection with zero code change.

Fail-open
---------
ANY unhandled exception -> print nothing, exit 0. A hook must NEVER block a prompt.

This is a reviewable artifact. Wire it live only after manual validation.
Full wiring spec: delegation_hook.README.md in the same directory.
"""
import json
import os
import re
import sys

# ---------------------------------------------------------------------------
# State file: default to the directory this script lives in (CANDIDATE path).
# The live version would point to ~/.claude/delegation-hook-state.json.
# ---------------------------------------------------------------------------
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(_SCRIPT_DIR, "delegation-hook-state.json")
FIRE_LOG = os.path.join(_SCRIPT_DIR, ".delegation-hook-fired.log")

_DEFAULT_STATUS = "active"
_DEFAULT_K = 20000
_DEFAULT_MIN_CHARS = 280

# ---------------------------------------------------------------------------
# Injection texts — verbatim from 04_chosen_variants.md §1 and §2.
# {k} is substituted at runtime from the state file's "k" field.
# ---------------------------------------------------------------------------
DELEGATION_HEADER = (
    "[delegation-economy: decompose -> mini-plan with per-subtask token estimates -> "
    "delegate big independent subtasks (>=K) to fresh workers, keep small/coupled/finalize "
    "work inline, stay a lean coordinator. Apply to substantive work; SKIP on trivial or "
    "conversational turns.]"
)

DELEGATION_CHECKLIST_TEMPLATE = (
    "- Delegation checklist (big tasks only; one-liners/chat -> skip, no plan): "
    "(1) DECOMPOSE the task into subtasks; "
    "(2) ESTIMATE each subtask's token cost in one line; "
    "(3) PLAN -- a 3-6 step mini-plan stating, per subtask, delegate-or-inline + why; "
    "(4) DELEGATE>K -- hand any subtask whose estimate >= K={k} tokens AND that is "
    "independent to a FRESH subagent; keep smaller/tightly-coupled ones and all "
    "git/finalize/exact-lookup steps inline; when unsure a cheaper model matches the "
    "quality, give the worker your best model and effort; "
    "(5) COORDINATE -- stay a lean planner/reviewer, don't do a worker's heavy reading "
    "in root, one fresh worker per unrelated slice; "
    "(6) INTEGRATE -- review each worker's result, then assemble + verify."
)


# ---------------------------------------------------------------------------
# Gate helpers
# ---------------------------------------------------------------------------

def _is_nontrivial(prompt: str, min_chars: int) -> tuple[bool, dict]:
    """Return (inject: bool, signals: dict) for the gate decision.

    Primary gate: len(prompt.strip()) >= min_chars.
    Secondary signals are collected for logging but do NOT override the primary gate.
    """
    stripped = prompt.strip()
    primary = len(stripped) >= min_chars

    # Secondary signals (informational)
    non_empty_lines = [ln for ln in stripped.splitlines() if ln.strip()]
    has_multi_lines = len(non_empty_lines) >= 2
    has_bullets = bool(re.search(r"^\s*[-*\d+]\s", stripped, re.MULTILINE))
    path_tokens = re.findall(r"\b[\w./\\-]+[./\\][\w./\\-]+\b", stripped)
    has_paths = len(path_tokens) >= 2
    has_and_clauses = stripped.lower().count(" and ") >= 2

    signals = {
        "char_len": len(stripped),
        "min_chars": min_chars,
        "primary_gate": primary,
        "multi_lines": has_multi_lines,
        "has_bullets": has_bullets,
        "has_paths": has_paths,
        "has_and_clauses": has_and_clauses,
    }
    return primary, signals


# ---------------------------------------------------------------------------
# Audit log (fail-safe, never raises)
# ---------------------------------------------------------------------------

def _log(status: str, k: int, min_chars: int, injected: bool, signals: dict) -> None:
    try:
        import datetime
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        sid = (
            os.environ.get("CLAUDE_SESSION_ID", "")
            or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
        )
        with open(FIRE_LOG, "a", encoding="utf-8") as f:
            f.write(
                f"{ts}\tstatus={status}\tk={k}\tmin_chars={min_chars}"
                f"\tinjected={injected}\tchar_len={signals.get('char_len','?')}"
                f"\tpid={os.getpid()}\tsid={sid}\n"
            )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    # Read state (fail-open to defaults)
    status = _DEFAULT_STATUS
    k = _DEFAULT_K
    min_chars = _DEFAULT_MIN_CHARS

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        status = str(state.get("status", status)).lower()
        raw_k = state.get("k", k)
        k = int(raw_k) if str(raw_k).isdigit() or isinstance(raw_k, int) else k
        raw_min = state.get("min_prompt_chars", min_chars)
        min_chars = int(raw_min) if str(raw_min).isdigit() or isinstance(raw_min, int) else min_chars
    except Exception:
        pass  # fail-open to defaults

    disabled = status in ("disabled", "off", "0", "false", "no")
    if disabled:
        _log(status, k, min_chars, False, {})
        return

    # Read the prompt from stdin (UserPromptSubmit JSON payload)
    prompt = ""
    try:
        raw_stdin = sys.stdin.read()
        if raw_stdin.strip():
            payload = json.loads(raw_stdin)
            # Claude Code UserPromptSubmit: top-level "prompt" key
            prompt = str(payload.get("prompt", ""))
    except Exception:
        pass  # stdin unreadable or not JSON: gate will see empty string -> no inject

    # Gate decision
    inject, signals = _is_nontrivial(prompt, min_chars)
    _log(status, k, min_chars, inject, signals)

    if not inject:
        return  # short/trivial prompt: emit nothing

    # Build and emit the injection
    checklist = DELEGATION_CHECKLIST_TEMPLATE.format(k=k)
    sys.stdout.write(DELEGATION_HEADER + "\n" + checklist + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass  # absolute fail-open: never block a prompt
    sys.exit(0)
