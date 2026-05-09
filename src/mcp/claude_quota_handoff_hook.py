#!/usr/bin/env python3
"""Claude → Codex handoff hook (Phase X).

Runs on Stop / PreCompact. When the rolling 5-hour token usage of the current
Claude Code session crosses a configurable threshold, this hook spawns a fresh
``codex`` CLI session in the project's working directory with a handoff prompt
that tells Codex exactly where Claude left off.

Never blocks the Stop / PreCompact chain. All failure paths swallow the
exception and exit 0 so the rest of the hook chain keeps running.

Configuration (env vars; all optional):
    WIZARD_CLAUDE_5H_BUDGET            tokens, default 1_000_000
    WIZARD_CLAUDE_5H_THRESHOLD         ratio 0.0-1.0, default 0.85
    WIZARD_CLAUDE_HANDOFF_DISABLE      "1" → skip
    WIZARD_CLAUDE_HANDOFF_DRY_RUN      "1" → write prompt file but don't spawn
    WIZARD_CLAUDE_HANDOFF_PLAN_PATH    override plan-file path
    WIZARD_CLAUDE_HANDOFF_LAUNCHER     override PowerShell launcher path
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterable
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

from claude_session_summary import transcript_for_session  # noqa: E402
from hook_utils import get_event_cwd, get_event_session_id, runtime_artifact_path  # noqa: E402


_DEFAULT_BUDGET = 1_000_000
_DEFAULT_THRESHOLD = 0.85
_DEFAULT_WINDOW_SECONDS = 5 * 3600
_DEFAULT_PLAN_PATH = (
    Path.home() / ".claude" / "plans" / "please-plan-how-to-linked-quasar.md"
)
_DEFAULT_LAUNCHER = (
    Path(__file__).resolve().parents[2]
    / "ai_wrappers"
    / "shortcuts"
    / "claude_to_codex_handoff.ps1"
)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_flag(name: str) -> bool:
    raw = os.environ.get(name) or ""
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_event_timestamp(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str) and raw:
        text = raw.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            from datetime import datetime
            return datetime.fromisoformat(text).timestamp()
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def sum_window_tokens(
    transcript_path: Path,
    *,
    window_seconds: int = _DEFAULT_WINDOW_SECONDS,
    now: float | None = None,
) -> dict[str, int]:
    """Return token usage for the last ``window_seconds`` of the transcript.

    Sums ``input_tokens + output_tokens + cache_creation_input_tokens`` over
    every assistant message whose timestamp falls inside the rolling window.
    ``cache_read_input_tokens`` are intentionally excluded — Anthropic's
    documented 5-hour quota counts cache *creation* but not cache *reads*.
    """

    cutoff = (now if now is not None else time.time()) - window_seconds
    input_tokens = 0
    output_tokens = 0
    cache_creation = 0
    cache_read = 0
    counted_messages = 0

    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    event = json.loads(raw_line)
                except Exception:
                    continue
                ts = _parse_event_timestamp(event.get("timestamp"))
                if ts and ts < cutoff:
                    continue
                message = event.get("message")
                if not isinstance(message, dict):
                    continue
                if message.get("role") != "assistant":
                    continue
                usage = message.get("usage")
                if not isinstance(usage, dict):
                    continue
                input_tokens += int(usage.get("input_tokens") or 0)
                output_tokens += int(usage.get("output_tokens") or 0)
                cache_creation += int(usage.get("cache_creation_input_tokens") or 0)
                cache_read += int(usage.get("cache_read_input_tokens") or 0)
                counted_messages += 1
    except OSError:
        return {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
            "counted_messages": 0,
            "billable_total": 0,
        }

    billable = input_tokens + output_tokens + cache_creation
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_creation_input_tokens": cache_creation,
        "cache_read_input_tokens": cache_read,
        "counted_messages": counted_messages,
        "billable_total": billable,
    }


def _load_idempotency() -> dict[str, Any]:
    path = Path(runtime_artifact_path("claude_quota_handoff_last.json"))
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}


def _save_idempotency(record: dict[str, Any]) -> None:
    path = Path(runtime_artifact_path("claude_quota_handoff_last.json"))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        temp.replace(path)
    except OSError:
        pass


def _git_one_shot(args: Iterable[str], cwd: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd or None,
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return (result.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def build_handoff_prompt(
    *,
    cwd: str,
    session_id: str,
    usage: dict[str, int],
    budget: int,
    threshold: float,
    plan_path: Path,
) -> str:
    plan_body = ""
    try:
        plan_body = plan_path.read_text(encoding="utf-8")
    except OSError:
        plan_body = "(plan file not found at " + str(plan_path) + ")"

    git_status = _git_one_shot(["status", "--short"], cwd)
    git_log = _git_one_shot(["log", "--oneline", "-10"], cwd)

    pct = (usage["billable_total"] / budget) if budget > 0 else 0.0
    header = (
        "# Claude → Codex handoff\n\n"
        "You are Codex. The Claude Code session that started this work is\n"
        f"about to exhaust its rolling 5-hour token quota (used "
        f"{usage['billable_total']:,} of {budget:,} = {pct:.1%}, threshold "
        f"{threshold:.0%}). Continue from the exact place Claude stopped.\n\n"
        f"- Project root: `{cwd}`\n"
        f"- Claude session id: `{session_id}`\n"
        "- ctest target: 494+/495 passing (the disabled test is excluded)\n"
        "- Verify with `git log --oneline -10` BEFORE redoing any commit work.\n"
        "- Do NOT re-extract slice files that are already on disk; the previous\n"
        "  Claude session already prepared them. See [Resumed scope] / [Step 1]\n"
        "  in the embedded plan below for the exact commit groupings.\n"
        "- The auto-handoff hook (Phase X in the plan) is what spawned you;\n"
        "  treat the hook as already-shipped and do not re-implement it.\n\n"
        "## Token usage at handoff (rolling 5h)\n\n"
        f"- input_tokens: {usage['input_tokens']:,}\n"
        f"- output_tokens: {usage['output_tokens']:,}\n"
        f"- cache_creation_input_tokens: {usage['cache_creation_input_tokens']:,}\n"
        f"- cache_read_input_tokens (excluded from billable): "
        f"{usage['cache_read_input_tokens']:,}\n"
        f"- counted assistant messages: {usage['counted_messages']}\n\n"
        "## Working tree at handoff\n\n"
        "```text\n"
        + (git_status or "(clean)") + "\n```\n\n"
        "## Recent commits\n\n"
        "```text\n"
        + (git_log or "(no commits)") + "\n```\n\n"
        "---\n\n"
        "# Embedded plan (verbatim)\n\n"
    )
    return header + plan_body


def _spawn_codex(launcher: Path, prompt_path: Path, cwd: str) -> dict[str, Any]:
    if not launcher.is_file():
        return {"spawned": False, "reason": f"launcher not found: {launcher}"}
    cmd = [
        "pwsh",
        "-NoLogo",
        "-NoProfile",
        "-File",
        str(launcher),
        "-PromptPath",
        str(prompt_path),
        "-WorkingDirectory",
        cwd or str(Path.cwd()),
    ]
    try:
        # Detached so the new pwsh window survives Claude's Stop chain.
        creation = 0
        if os.name == "nt":
            # CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS
            creation = 0x00000200 | 0x00000008
        subprocess.Popen(  # noqa: S603 - intentional detached spawn
            cmd,
            cwd=cwd or None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creation,
        )
        return {"spawned": True, "cmd": cmd}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"spawned": False, "reason": f"spawn failed: {exc}"}


def _resolve_plan_path() -> Path:
    override = os.environ.get("WIZARD_CLAUDE_HANDOFF_PLAN_PATH")
    if override:
        return Path(override)
    return _DEFAULT_PLAN_PATH


def _resolve_launcher() -> Path:
    override = os.environ.get("WIZARD_CLAUDE_HANDOFF_LAUNCHER")
    if override:
        return Path(override)
    return _DEFAULT_LAUNCHER


def run_handoff(event: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """Public entry point. Returns a JSON-serialisable result dict."""

    if _env_flag("WIZARD_CLAUDE_HANDOFF_DISABLE"):
        return {"status": "disabled"}

    cwd = get_event_cwd(event)
    session_id = get_event_session_id(event)
    budget = max(_env_int("WIZARD_CLAUDE_5H_BUDGET", _DEFAULT_BUDGET), 1)
    threshold = max(0.0, min(1.0, _env_float("WIZARD_CLAUDE_5H_THRESHOLD", _DEFAULT_THRESHOLD)))
    dry_run = _env_flag("WIZARD_CLAUDE_HANDOFF_DRY_RUN")

    transcript = transcript_for_session(session_id=session_id, cwd=cwd)
    if transcript is None:
        return {"status": "no_transcript", "session_id": session_id, "cwd": cwd}

    usage = sum_window_tokens(Path(transcript), now=now)
    pct = usage["billable_total"] / budget
    if pct < threshold:
        return {
            "status": "under_threshold",
            "billable_total": usage["billable_total"],
            "budget": budget,
            "pct": round(pct, 4),
            "threshold": threshold,
        }

    record = _load_idempotency()
    if session_id and record.get("session_id") == session_id and not dry_run:
        return {
            "status": "already_handed_off",
            "session_id": session_id,
            "previous": record,
        }

    plan_path = _resolve_plan_path()
    prompt_text = build_handoff_prompt(
        cwd=cwd,
        session_id=session_id,
        usage=usage,
        budget=budget,
        threshold=threshold,
        plan_path=plan_path,
    )

    prompt_path = Path(runtime_artifact_path("claude_to_codex_handoff_prompt.md"))
    try:
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        prompt_path.write_text(prompt_text, encoding="utf-8")
    except OSError as exc:
        return {"status": "prompt_write_failed", "error": str(exc)}

    spawn_result: dict[str, Any]
    if dry_run:
        spawn_result = {"spawned": False, "reason": "dry_run"}
    else:
        spawn_result = _spawn_codex(_resolve_launcher(), prompt_path, cwd)

    record_payload = {
        "session_id": session_id,
        "cwd": cwd,
        "billable_total": usage["billable_total"],
        "budget": budget,
        "pct": round(pct, 4),
        "threshold": threshold,
        "prompt_path": str(prompt_path),
        "spawn_result": spawn_result,
        "triggered_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "dry_run": dry_run,
    }
    _save_idempotency(record_payload)

    return {
        "status": "triggered",
        **record_payload,
    }


def main() -> None:
    try:
        try:
            event = json.load(sys.stdin)
        except Exception:
            event = {}
        result = run_handoff(event)
    except Exception as exc:  # noqa: BLE001 - hook must never block
        result = {"status": "error", "error": str(exc)}

    if result.get("status") == "triggered":
        pct = result.get("pct", 0.0)
        sys.stdout.write(
            "claude_quota_handoff: triggered "
            f"(used={result.get('billable_total', 0):,}/"
            f"budget={result.get('budget', 0):,}, pct={pct:.1%})\n"
        )
    sys.exit(0)


if __name__ == "__main__":
    main()
