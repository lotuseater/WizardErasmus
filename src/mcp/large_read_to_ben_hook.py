#!/usr/bin/env python3
"""PreToolUse:Read hook — suggest Ben offload for large unbounded reads.

When the orchestrator calls ``Read`` without a ``limit`` argument on a file
that is larger than ``LARGE_READ_LINE_THRESHOLD`` lines, this hook attaches
an ``additionalContext`` block (hint mode) or denies the call (deny mode)
with a message recommending the equivalent task be offloaded to Ben.

Allowlist (always passes through, even on huge files):
  - ``~/.claude/ben-memory/**``       (Ben's own memory — small files but
                                       categorically allowed)
  - ``~/.claude/agents/**``           (agent prompts — Claude must see them)
  - ``~/.claude/skills/**``           (skill bodies)
  - ``~/.claude/plans/**``            (plan-mode files)
  - any ``.json`` / ``.yaml`` / ``.yml`` under ~5K lines (config)
  - calls with explicit ``limit < 200``

Modes via ``WIZARD_BEN_LARGE_READ_MODE`` env:
  off     — disable entirely
  hint    — emit additionalContext, allow the read (DEFAULT)
  deny    — emit permissionDecision=deny

Fail-open: any exception emits empty stdout (passthrough) and exits 0 so it
cannot block legitimate reads.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

LARGE_READ_LINE_THRESHOLD = 800
ALLOWED_CONFIG_LINE_CEILING = 5000

ALLOW_PATH_PREFIXES = [
    str(Path.home() / ".claude" / "ben-memory").replace("/", os.sep).lower(),
    str(Path.home() / ".claude" / "agents").replace("/", os.sep).lower(),
    str(Path.home() / ".claude" / "skills").replace("/", os.sep).lower(),
    str(Path.home() / ".claude" / "plans").replace("/", os.sep).lower(),
]

CONFIG_SUFFIXES = {".json", ".yaml", ".yml", ".toml"}


def _mode() -> str:
    val = (os.environ.get("WIZARD_BEN_LARGE_READ_MODE") or "hint").strip().lower()
    if val in ("off", "0", "false", "no", "disabled"):
        return "off"
    if val in ("deny", "force", "block"):
        return "deny"
    return "hint"


def _normalize(path_str: str) -> str:
    try:
        return str(Path(path_str)).lower()
    except Exception:
        return (path_str or "").lower()


def _is_allowlisted(file_path: str) -> bool:
    norm = _normalize(file_path)
    for prefix in ALLOW_PATH_PREFIXES:
        if norm.startswith(prefix):
            return True
    return False


def _line_count(path: Path) -> int:
    try:
        with path.open("rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


def _build_hint(file_path: str, lines: int, persisted_model: str) -> str:
    return (
        f"<ben-large-read>\n"
        f"This Read targets a {lines}-line file ({file_path}).\n"
        f"Whole-file reads at this size are a context-burn risk. Prefer Ben:\n"
        f"  Agent(subagent_type=\"ben\", model=\"{persisted_model}\", "
        f"description=\"survey {Path(file_path).name}\", "
        f"prompt=\"<survey of {file_path} — what to look for and the format you want>\")\n"
        f"\n"
        f"Ben returns a tight summary so the main thread stays focused. If you really\n"
        f"need the raw file body in this thread, pass an explicit `limit` argument or\n"
        f"set WIZARD_BEN_LARGE_READ_MODE=off in this session.\n"
        f"</ben-large-read>"
    )


def _persisted_model() -> str:
    """Best-effort read of Ben's persisted model bucket."""
    model_file = Path.home() / ".claude" / "ben-memory" / "last_model.txt"
    try:
        val = model_file.read_text(encoding="utf-8").strip().lower()
        if val in ("haiku", "sonnet", "opus"):
            return val
    except OSError:
        pass
    return "haiku"


def main() -> int:
    mode = _mode()
    if mode == "off":
        return 0

    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    if (event.get("tool_name") or "") != "Read":
        return 0

    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return 0

    file_path = tool_input.get("file_path") or tool_input.get("path") or ""
    if not file_path:
        return 0

    # Explicit limit < 200 → caller is being responsible.
    explicit_limit = tool_input.get("limit")
    try:
        if explicit_limit is not None and int(explicit_limit) < 200:
            return 0
    except (TypeError, ValueError):
        pass

    # Allowlist categorically.
    if _is_allowlisted(file_path):
        return 0

    # Resolve and check the file size.
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        return 0

    suffix = p.suffix.lower()
    line_count = _line_count(p)

    # Config files under the ceiling are allowed even if large.
    if suffix in CONFIG_SUFFIXES and line_count <= ALLOWED_CONFIG_LINE_CEILING:
        return 0

    if line_count < LARGE_READ_LINE_THRESHOLD:
        return 0

    persisted = _persisted_model()
    hint = _build_hint(file_path, line_count, persisted)

    if mode == "deny":
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": hint,
            }
        }
    else:
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": hint,
            }
        }

    try:
        print(json.dumps(payload, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
