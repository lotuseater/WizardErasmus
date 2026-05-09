#!/usr/bin/env python3
"""PreToolUse guard that denies tool execution outside allowed workspace roots.

Portable Tier 0 uses this as the only fail-closed hook. Everything else stays
advisory/fail-open, but wrong-root execution is a real safety failure.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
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
sys.path.insert(0, str(_HERE))
from cache_config import _extract_tool_event_fields  # type: ignore


def _emit_deny(reason: str) -> None:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))


def _load_roots(path: Path) -> list[Path]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("workspace roots file must be a JSON object")
    roots = payload.get("workspace_roots", [])
    if not isinstance(roots, list):
        raise ValueError("workspace_roots must be a list")
    out: list[Path] = []
    for item in roots:
        if not isinstance(item, str) or not item.strip():
            continue
        out.append(Path(item).expanduser().resolve())
    return out


def _under_any_root(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except Exception:
        return False
    for root in roots:
        try:
            resolved.relative_to(root)
            return True
        except Exception:
            continue
    return False


def _candidate_paths(tool_name: str, tool_input: dict) -> list[Path]:
    out: list[Path] = []
    for key in ("file_path", "notebook_path", "path", "workdir", "cwd", "project_path"):
        raw = tool_input.get(key)
        if isinstance(raw, str) and raw.strip():
            out.append(Path(raw).expanduser())
    if tool_name == "Bash":
        raw = tool_input.get("command")
        if isinstance(raw, str) and raw.strip():
            for part in raw.split():
                if "/" in part or "\\" in part:
                    out.append(Path(part.strip("\"'")).expanduser())
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--roots-file", required=True)
    args = parser.parse_args(argv)

    try:
        roots = _load_roots(Path(args.roots_file))
    except Exception as exc:
        _emit_deny(f"Workspace guard configuration failed: {exc}")
        return

    if not roots:
        _emit_deny("Workspace guard has no allowed roots configured.")
        return

    try:
        event = json.load(sys.stdin)
    except Exception:
        return

    tool_name, tool_input = _extract_tool_event_fields(event)
    candidates = _candidate_paths(tool_name, tool_input)
    env_project = (
        os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )
    candidates.append(Path(env_project))

    checked = [p for p in candidates if p.is_absolute() or str(p)]
    for candidate in checked:
        if not _under_any_root(candidate, roots):
            _emit_deny(
                f"Tool execution blocked: {candidate} is outside the allowed workspace roots."
            )
            return


if __name__ == "__main__":
    main()
