"""Shared configuration for pretool/posttool cache hooks.

Centralizes Bash whitelist, dangerous-substring detection, MCP cacheable
tool set, input description, classification, and logging so the two hooks
stay in sync without duplicating constants.
"""

from __future__ import annotations

import os
import sys

_BASH_WHITELIST = (
    "git status", "git log", "git show", "git diff", "git branch",
    "git stash list", "git worktree list", "git remote -v",
    "ls ", "dir ", "pwd", "pwd\n",
    "python --version", "python3 --version", "cmake --version", "cmake -L",
    "node --version", "npm --version",
    "pytest --collect-only", "ctest -N",
    "cat /etc/os-release", "whoami", "hostname", "date",
)

_BASH_WHITELIST_EXACT = {
    "pwd", "whoami", "hostname", "date", "python --version",
    "python3 --version", "cmake --version", "node --version",
    "npm --version",
}

_BASH_DANGEROUS_SUBSTR = (
    ">", "|", "&&", "||", ";", "&",
    "rm ", "mv ", "cp ", "touch ", "sed -i", "echo > ",
)

_MCP_CACHEABLE = {
    "mcp__wizard__project_detect",
    "mcp__plugin_serena_serena__find_symbol",
    "mcp__plugin_serena_serena__get_symbols_overview",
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


def _classify_bash(command: str) -> bool:
    """Return True if this Bash invocation is safe to memoize."""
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
    if tool_name == "mcp__wizard__project_detect":
        return str(tool_input.get("project_path") or "?")
    if tool_name.startswith("mcp__plugin_serena_serena__"):
        name = tool_input.get("name_path") or tool_input.get("symbol_name") or ""
        path = tool_input.get("relative_path") or ""
        return f"{name}" + (f" in {path}" if path else "")
    return ""
