#!/usr/bin/env python3
"""PreToolUse cache short-circuit hook.

Reads a Claude Code PreToolUse event on stdin. For cacheable tools (Read, Grep,
Glob, whitelisted Bash commands, MCP project_detect, symbol resolution), checks
the global cache. On hit, emits a
hookSpecificOutput that denies the tool call but provides the cached content as
additionalContext so Claude continues with the known-good output instead of
re-running the tool.

Fail-open: any exception => {"decision":"allow"}. A broken cache must never
block tool use.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# Import tool_cache from the sibling mcp/ package.
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
try:
    import tool_cache  # type: ignore
except Exception:
    tool_cache = None  # fail-open

# --- Bash whitelist ---------------------------------------------------------
# Commands safe to cache for a short TTL. Match is prefix-based on the
# first non-whitespace word.
_BASH_WHITELIST = (
    "git status",
    "git log",
    "git show",
    "git diff",
    "git branch",
    "git stash list",
    "git worktree list",
    "git remote -v",
    "ls ",
    "dir ",
    "pwd",
    "pwd\n",
    "python --version",
    "python3 --version",
    "cmake --version",
    "cmake -L",
    "node --version",
    "npm --version",
    "pytest --collect-only",
    "ctest -N",
    "cat /etc/os-release",
    "whoami",
    "hostname",
    "date",
)

_BASH_WHITELIST_EXACT = {"pwd", "whoami", "hostname", "date", "python --version",
                         "python3 --version", "cmake --version", "node --version",
                         "npm --version"}

# Characters that disqualify any Bash command (side effects / unpredictable).
_BASH_DANGEROUS_SUBSTR = (">", "|", "&&", "||", ";", "&",
                           "rm ", "mv ", "cp ", "touch ", "sed -i", "echo > ")

# MCP tools with deterministic, short-lived outputs worth caching.
_MCP_CACHEABLE = {
    "mcp__wizard__project_detect",
    "mcp__plugin_serena_serena__find_symbol",
    "mcp__plugin_serena_serena__get_symbols_overview",
}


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
    if tool_name == "mcp__wizard__project_detect":
        return str(tool_input.get("project_path") or "?")
    if tool_name.startswith("mcp__plugin_serena_serena__"):
        name = tool_input.get("name_path") or tool_input.get("symbol_name") or ""
        path = tool_input.get("relative_path") or ""
        return f"{name}" + (f" in {path}" if path else "")
    return ""


def _emit_allow() -> None:
    # Claude Code's PreToolUse schema rejects {"decision":"allow"} (not a valid
    # enum value). The documented way to signal "don't intervene" is to emit
    # nothing and exit 0 — the runtime then falls through to normal permission
    # handling. Using hookSpecificOutput with permissionDecision:"allow" would
    # also work, but it forces an allow past user rules, which is stronger than
    # we want for a cache-miss. Stay silent on miss.
    return


def _emit_cache_hit(event_name: str, reason: str, context_text: str) -> None:
    payload = {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
            "additionalContext": context_text,
        }
    }
    print(json.dumps(payload))


def _file_deps_for(tool_name: str, tool_input: dict) -> list[str]:
    if tool_name == "Read":
        p = tool_input.get("file_path")
        return [p] if p else []
    if tool_name == "Glob":
        return []
    if tool_name == "Grep":
        p = tool_input.get("path")
        if p and os.path.isfile(p):
            return [p]
        return []
    if tool_name == "Bash":
        return []
    if tool_name in _MCP_CACHEABLE:
        return []
    return []


def _should_cache(tool_name: str, tool_input: dict) -> bool:
    if tool_name == "Read":
        return bool(tool_input.get("file_path"))
    if tool_name == "Grep":
        return bool(tool_input.get("pattern"))
    if tool_name == "Glob":
        return bool(tool_input.get("pattern"))
    if tool_name == "Bash":
        return _classify_bash(tool_input.get("command", ""))
    if tool_name in _MCP_CACHEABLE:
        return True
    return False


def _excerpt(text: str, max_chars: int = 4000) -> str:
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    head = max_chars - 200
    return text[:head] + f"\n[... truncated {len(text) - max_chars} chars; full content in prior tool result ...]"


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        _emit_allow()
        return

    if tool_cache is None:
        _emit_allow()
        return

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {}) or {}

    try:
        if not _should_cache(tool_name, tool_input):
            _emit_allow()
            return

        key = tool_cache.canonical_key(tool_name, tool_input)
        hit = tool_cache.get(key)
        if hit is None:
            _log(f"[cache-miss] {tool_name} {_describe_input(tool_name, tool_input)}")
            _emit_allow()
            return

        # Build a concise reason + additionalContext explaining this is a cache
        # shortcut, not a policy block. The model should understand: the content
        # IS available; use it; don't treat this as denied access.
        age_s = max(0.0, hit.last_hit_at - hit.created_at)
        _log(
            f"[cache-hit] {tool_name} {_describe_input(tool_name, tool_input)}"
            f" age={int(age_s)}s size={hit.bytes_out}B hits={hit.hit_count}"
        )
        reason = (
            f"Cached tool result reused (tool_cache). This {tool_name} call "
            f"was memoized {int(age_s)}s ago against identical inputs and "
            f"current file_deps mtimes. To conserve tokens and latency, use "
            f"the prior result instead of re-invoking. If you believe the "
            f"underlying state changed, call with different arguments or "
            f"invoke mcp__wizard__cache_clear."
        )
        context = _excerpt(hit.output_text, max_chars=4000)
        _emit_cache_hit("PreToolUse", reason, context)
    except Exception:
        _emit_allow()


if __name__ == "__main__":
    main()
