#!/usr/bin/env python3
"""Stop hook — guarantee an hourly self-compaction via keystroke injection.

DISABLED BY DEFAULT (2026-06-03): native auto-compact (settings.json env
``CLAUDE_CODE_AUTO_COMPACT_WINDOW=222000`` x ``CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=79``
=> ~175k tokens) now owns compaction with zero keystrokes. This keystroke path
cannot deliver in WindowsTerminal/ConPTY and only runs if explicitly re-enabled
with ``SELFCOMPACT_TIME_GATE=on`` (e.g. a VS Code integrated terminal).

Wired to the **Stop** event in ``~/.claude/settings.json``. On every Stop it
checks how long it has been since the last self-compact (stamp written by
``self_compact.ps1``). When enough wall-clock time (default 60 min) has elapsed
— and no self-compact is already in flight and we are past the anti-loop
cooldown — it launches ``~/bin/self_compact.ps1`` DETACHED to send "/compact"
into this session's terminal, guaranteeing the prompt cache is refreshed at
least once an hour even when native auto-compact never fires.

Contract:
  * Reads the hook event JSON from stdin.
  * NEVER prints to stdout (must not inject context into the Stop turn).
  * ALWAYS exits 0 — the entire body is wrapped in a swallow-everything
    try/except so this hook can never block, delay, or fail the Stop event.

It first writes the SAME marker file the auto-compact dispatcher uses
(``~/.claude/cache/auto_compact_pending.json``) so that if the injected
keystrokes miss the input box, ``auto_compact_marker_hook.py`` will still
surface a "/compact pending" notice on the next prompt as a fallback.

Thresholds via SELFCOMPACT_* env vars (lower them for testing):
  SELFCOMPACT_TIME_GATE       DEFAULT off (native auto-compact owns compaction);
                              on/1/true/yes -> re-enable keystroke self-compact
                              (only useful where SendKeys works, e.g. VS Code terminal)
  SELFCOMPACT_TIME_LIMIT_MIN  minutes of elapsed time that make a compact due (default 60)
  SELFCOMPACT_COOLDOWN_MIN    anti-loop cooldown; skip if last compact was newer (default 15)
  SELFCOMPACT_TOKEN_LIMIT     ctx-token threshold; 0 disables the token path (default 0,
                              since native auto-compact owns the token guarantee)
  SELFCOMPACT_DRYRUN          1/on/true/yes -> pass -DryRun to self_compact.ps1 so the
                              whole chain can be exercised without real keystrokes (the
                              script resolves/logs its target window but sends nothing)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Make hook_utils importable the same way the other hooks do.
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))   # src/mcp/
sys.path.insert(0, str(_HERE))           # src/mcp/hooks/

# Paths (all under ~/.claude, matching self_compact.ps1 + the dispatcher).
_HOME = Path.home()
_STAMP = _HOME / ".claude" / ".last_self_compact.txt"
_SENTINEL = _HOME / ".claude" / ".self_compact_pending"
_SCRIPT = _HOME / "bin" / "self_compact.ps1"
_MARKER = _HOME / ".claude" / "cache" / "auto_compact_pending.json"


def _env_int(name: str, default: int) -> int:
    """Read an int from env, tolerating floats / garbage -> default."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    raw = raw.strip()
    if not raw:
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


def _disabled() -> bool:
    # Default OFF (2026-06-03): native auto-compact (settings.json env
    # CLAUDE_CODE_AUTO_COMPACT_WINDOW=222000 x CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=79
    # => ~175k) now owns compaction with zero keystrokes. The keystroke path below
    # physically cannot deliver in WindowsTerminal/ConPTY, so it stays off unless a
    # session where SendKeys works (e.g. VS Code integrated terminal) opts back in
    # with SELFCOMPACT_TIME_GATE=on.
    val = (os.environ.get("SELFCOMPACT_TIME_GATE") or "off").strip().lower()
    return val in ("0", "off", "false", "no")


def _read_last_dt() -> datetime | None:
    """Parse the last-self-compact stamp. Returns tz-aware UTC datetime or None."""
    try:
        text = _STAMP.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        # Naive stamp -> assume UTC so the elapsed math is comparable.
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _ctx_tokens(transcript_path: str | None, token_limit: int) -> int:
    """Sum the token usage of the LAST transcript message that reports usage.

    Returns 0 when the token path is disabled, no path is given, or anything
    goes wrong. Reads the JSONL line by line to stay robust on large files.
    """
    if token_limit <= 0 or not transcript_path:
        return 0
    try:
        last = 0
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except (ValueError, TypeError):
                    continue
                try:
                    usage = obj["message"]["usage"]
                except (KeyError, TypeError):
                    continue
                if not isinstance(usage, dict):
                    continue
                last = (
                    int(usage.get("input_tokens", 0) or 0)
                    + int(usage.get("cache_creation_input_tokens", 0) or 0)
                    + int(usage.get("cache_read_input_tokens", 0) or 0)
                )
        return last
    except Exception:
        return 0


def _write_marker(reason: str, cwd: str) -> None:
    """Best-effort write of the auto-compact marker the surfacer consumes.

    Uses the EXACT schema auto_compact_marker_hook.py reads so an injected
    keystroke that misses the input box still surfaces a fallback notice.
    """
    try:
        _MARKER.parent.mkdir(parents=True, exist_ok=True)
        now = time.time()
        payload = {
            "reason": reason,
            "turn": 0,
            "ts": now,
            "iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)),
            "channel": None,
            "delivered": False,
            "cwd": cwd,
        }
        _MARKER.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass


def _dryrun() -> bool:
    val = (os.environ.get("SELFCOMPACT_DRYRUN") or "").strip().lower()
    return val in ("1", "on", "true", "yes")


def _launch(cwd: str, leaf: str) -> None:
    """Launch self_compact.ps1 DETACHED so it outlives this hook + the turn."""
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
        subprocess, "DETACHED_PROCESS", 0
    )
    args = [
        "pwsh",
        "-NoProfile",
        "-File",
        str(_SCRIPT),
        "-Force",
        "-ProjectDir",
        cwd,
        "-TitleHint",
        leaf,
    ]
    if _dryrun():
        args.append("-DryRun")
    try:
        subprocess.Popen(
            args,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
    except Exception:
        pass


def main() -> int:
    # 1. Disabled or script missing -> no-op.
    if _disabled():
        return 0
    if not _SCRIPT.exists():
        return 0

    time_limit = _env_int("SELFCOMPACT_TIME_LIMIT_MIN", 60)
    cooldown = _env_int("SELFCOMPACT_COOLDOWN_MIN", 15)
    token_limit = _env_int("SELFCOMPACT_TOKEN_LIMIT", 0)

    # 2. Parse stdin (tolerate empty / garbage -> {}).
    try:
        event = json.load(sys.stdin)
    except Exception:
        event = {}
    if not isinstance(event, dict):
        event = {}

    # 3. Elapsed since last self-compact.
    last_dt = _read_last_dt()
    if last_dt is None:
        elapsed_min = float("inf")  # never compacted / unparseable -> due
    else:
        now_utc = datetime.now(timezone.utc)
        elapsed_min = (now_utc - last_dt).total_seconds() / 60.0

    # 4. Cooldown guard (only when we have a valid stamp).
    if last_dt is not None and elapsed_min < cooldown:
        return 0

    # 5. A self-compact is already in flight.
    if _SENTINEL.exists():
        return 0

    # 6. Is a compact due (by time or by tokens)?
    time_due = elapsed_min >= time_limit
    transcript_path = event.get("transcript_path") or event.get("transcriptPath")
    token_due = token_limit > 0 and _ctx_tokens(transcript_path, token_limit) >= token_limit
    if not (time_due or token_due):
        return 0

    # 7. Resolve cwd + window-title leaf.
    try:
        from hook_utils import get_event_cwd  # type: ignore
        cwd = get_event_cwd(event) or os.getcwd()
    except Exception:
        cwd = (event.get("cwd") if isinstance(event.get("cwd"), str) else None) or os.getcwd()
    leaf = os.path.basename(cwd.rstrip("\\/")) or cwd

    # 8. Write the fallback marker FIRST.
    reason = "time_gate" if time_due else "token_gate"
    _write_marker(reason, cwd)

    # 9. Launch the detached compactor.
    _launch(cwd, leaf)

    # 10. Always exit 0.
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        # This hook must never block or fail the Stop event.
        raise SystemExit(0)
