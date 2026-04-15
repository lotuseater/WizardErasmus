#!/usr/bin/env python3
"""PostToolUse cache-population hook.

After a cacheable tool runs, record (canonical_input, output_text, file_deps)
in the global tool_cache so the next identical call hits.

Fail-open: any exception is swallowed and the hook exits silently.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
try:
    import tool_cache  # type: ignore
except Exception:
    tool_cache = None


# Mirror the same whitelist and classification from pretool_cache_hook.
_BASH_WHITELIST = (
    "git status", "git log", "git show", "git diff", "git branch",
    "git stash list", "git worktree list", "git remote -v",
    "ls ", "dir ", "pwd", "pwd\n",
    "python --version", "python3 --version", "cmake --version", "cmake -L",
    "node --version", "npm --version",
    "pytest --collect-only", "ctest -N",
    "cat /etc/os-release", "whoami", "hostname", "date",
)
_BASH_WHITELIST_EXACT = {"pwd", "whoami", "hostname", "date", "python --version",
                         "python3 --version", "cmake --version", "node --version",
                         "npm --version"}
_BASH_DANGEROUS_SUBSTR = (">", "|", "&&", "||", ";", "&",
                           "rm ", "mv ", "cp ", "touch ", "sed -i", "echo > ")

_TTL_BY_TOOL = {
    "Read": 0,
    "Grep": 300,
    "Glob": 120,
    "Bash": 60,
}

_LOG_ENABLED = os.environ.get("WIZARD_CLAUDE_CACHE_LOG", "1") != "0"


def _log(msg: str) -> None:
    if not _LOG_ENABLED:
        return
    try:
        sys.stderr.write(msg.rstrip("\n") + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _describe_input(tool_name: str, tool_input: dict) -> str:
    if tool_name == "Read":
        return str(tool_input.get("file_path") or "?")
    if tool_name == "Grep":
        pat = str(tool_input.get("pattern") or "?")
        path = str(tool_input.get("path") or "")
        return f"{pat!r}" + (f" in {path}" if path else "")
    if tool_name == "Glob":
        return str(tool_input.get("pattern") or "?")
    if tool_name == "Bash":
        return (str(tool_input.get("command") or ""))[:80]
    return ""


def _classify_bash(command: str) -> bool:
    c = (command or "").strip()
    if not c:
        return False
    for bad in _BASH_DANGEROUS_SUBSTR:
        if bad in c:
            return False
    if c in _BASH_WHITELIST_EXACT:
        return True
    for prefix in _BASH_WHITELIST:
        if c.startswith(prefix):
            return True
    return False


def _should_cache(tool_name: str, tool_input: dict) -> bool:
    if tool_name == "Read":
        return bool(tool_input.get("file_path"))
    if tool_name == "Grep":
        return bool(tool_input.get("pattern"))
    if tool_name == "Glob":
        return bool(tool_input.get("pattern"))
    if tool_name == "Bash":
        return _classify_bash(tool_input.get("command", ""))
    return False


def _file_deps(tool_name: str, tool_input: dict) -> list[str]:
    if tool_name == "Read":
        p = tool_input.get("file_path")
        return [p] if p else []
    if tool_name == "Grep":
        p = tool_input.get("path")
        if p and os.path.isfile(p):
            return [p]
    return []


def _extract_output(event: dict) -> str:
    """Accept several output-shape variants Claude Code uses."""
    r = event.get("tool_response")
    if isinstance(r, str):
        return r
    if isinstance(r, dict):
        for key in ("content", "output", "text", "stdout"):
            val = r.get(key)
            if isinstance(val, str):
                return val
            if isinstance(val, list):
                out = []
                for item in val:
                    if isinstance(item, dict):
                        t = item.get("text") or item.get("content")
                        if isinstance(t, str):
                            out.append(t)
                    elif isinstance(item, str):
                        out.append(item)
                if out:
                    return "\n".join(out)
        # Fallback: json-dump the whole thing
        try:
            return json.dumps(r, ensure_ascii=False)
        except Exception:
            return ""
    # Last resort: string-coerce
    return str(r) if r else ""


def _succeeded(event: dict) -> bool:
    r = event.get("tool_response")
    if isinstance(r, dict):
        if r.get("is_error") is True:
            return False
        if r.get("error"):
            return False
    return True


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        return

    if tool_cache is None:
        return

    try:
        tool_name = event.get("tool_name", "")
        tool_input = event.get("tool_input", {}) or {}
        if not _should_cache(tool_name, tool_input):
            return
        if not _succeeded(event):
            return
        output = _extract_output(event)
        if not output:
            return
        # Skip tiny outputs — overhead not worth it.
        if len(output) < 64:
            return

        key = tool_cache.canonical_key(tool_name, tool_input)
        canonical_input = json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
        project_dir = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        ttl = _TTL_BY_TOOL.get(tool_name, 0)

        tool_cache.put(
            key=key,
            tool_name=tool_name,
            canonical_input=canonical_input,
            output_text=output,
            file_deps=_file_deps(tool_name, tool_input),
            project_dir=project_dir,
            ttl=ttl,
        )
        _log(
            f"[cache-store] {tool_name} {_describe_input(tool_name, tool_input)}"
            f" size={len(output)}B ttl={ttl}s"
        )
    except Exception:
        pass


if __name__ == "__main__":
    main()
