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

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE))
try:
    import tool_cache  # type: ignore
except ImportError:
    tool_cache = None  # fail-open
from cache_config import (  # type: ignore
    _MCP_CACHEABLE, _classify_bash, _describe_input, _extract_tool_event_fields, _log,
)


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


def _slice_read_output(full_output: str, offset: int, limit: int | None) -> str | None:
    """Return a sliced Read output derived from a cached whole-file entry.

    Claude Code's Read tool emits a JSON envelope shaped like
    ``{"type":"text","file":{"filePath":"...","content":"<raw>"}}`` — the
    content is the raw file text (no line-number prefix). ``offset`` is
    1-based; ``limit`` is optional. Returns ``None`` if the envelope is not
    the expected shape so the caller can fall through to a real tool call
    rather than serve garbage.
    """
    try:
        env = json.loads(full_output)
    except Exception:
        return None
    if not isinstance(env, dict):
        return None
    file_obj = env.get("file")
    if not isinstance(file_obj, dict):
        return None
    content = file_obj.get("content")
    if not isinstance(content, str):
        return None
    lines = content.splitlines(keepends=True)
    start = max(0, int(offset or 1) - 1)
    if limit is not None and int(limit) > 0:
        end = start + int(limit)
    else:
        end = len(lines)
    sliced = "".join(lines[start:end])
    new_env = dict(env)
    new_file = dict(file_obj)
    new_file["content"] = sliced
    new_env["file"] = new_file
    return json.dumps(new_env, ensure_ascii=False)


def _maybe_read_slice_hit(tool_input: dict):
    """If this is a partial Read and the whole-file entry is cached, return
    a synthesized CacheHit for the sliced content. Else ``None``.
    """
    if tool_cache is None:
        return None
    path = tool_input.get("file_path")
    if not path:
        return None
    offset = tool_input.get("offset")
    limit = tool_input.get("limit")
    if offset in (None, 0, 1) and limit in (None, 0):
        # Already a whole-file read — caller handles the normal lookup path.
        return None
    full_key = tool_cache.canonical_key("Read", {"file_path": path})
    hit = tool_cache.probe(full_key, tool_name_hint="Read")
    if hit is None:
        return None
    sliced_text = _slice_read_output(hit.output_text, offset or 1, limit)
    if sliced_text is None:
        return None
    hit = tool_cache.record_hit(hit)
    synth = tool_cache.CacheHit(
        key=hit.key,
        tool_name="Read",
        output_text=sliced_text,
        bytes_out=len(sliced_text.encode("utf-8", errors="ignore")),
        hit_count=hit.hit_count,
        created_at=hit.created_at,
        last_hit_at=hit.last_hit_at,
        source_agent=hit.source_agent,
    )
    return synth


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        _emit_allow()
        return

    if tool_cache is None:
        _emit_allow()
        return

    tool_name, tool_input = _extract_tool_event_fields(event)

    try:
        if not _should_cache(tool_name, tool_input):
            try:
                # C1 (cache_hit_rate_audit_2026_04_20.md): attach a safe tag
                # so `cache_miss_reasons` telemetry shows WHICH commands are
                # being blocked. Tag is the first token of the Bash command
                # (e.g. "ctest", "gh") — no paths or user data leak.
                tag = None
                if tool_name == "Bash":
                    cmd = (tool_input.get("command") or "").strip()
                    if cmd:
                        # First token after any leading `cd ... && ` dance.
                        from cache_config import _normalize_bash_for_cache
                        norm = _normalize_bash_for_cache(cmd) or cmd
                        first = norm.split(None, 1)[0] if norm else ""
                        # Strip noise like quotes / semicolons; cap at 24 chars.
                        tag = first.strip('"\';`').lower()[:24] or None
                tool_cache.record_miss_reason(tool_name, "disabled_for_tool", tag=tag)
            except Exception:
                pass
            _emit_allow()
            return

        key = tool_cache.canonical_key(tool_name, tool_input)
        hit = tool_cache.get(key, tool_name_hint=tool_name)
        if hit is None:
            # T1.3: partial Read slice-satisfaction. Before giving up, check
            # whether a whole-file cache of the same path is available; if so,
            # slice it in-process. Claude_Cache_Audit identified this as the
            # single biggest local-cache gap — slice keys are currently 1-of-21
            # on real hit rate because every {offset,limit} pair is a different
            # key.
            if tool_name == "Read":
                slice_hit = _maybe_read_slice_hit(tool_input)
                if slice_hit is not None:
                    age_s = max(0.0, slice_hit.last_hit_at - slice_hit.created_at)
                    _log(
                        f"[cache-hit-slice] Read {_describe_input('Read', tool_input)}"
                        f" age={int(age_s)}s sliced_size={slice_hit.bytes_out}B"
                    )
                    reason = (
                        f"Cached tool result reused (tool_cache slice). The "
                        f"whole file was cached {int(age_s)}s ago and its "
                        f"mtime is unchanged; the requested offset/limit slice "
                        f"was computed in-process. If you believe the "
                        f"underlying file changed, call with different "
                        f"arguments or invoke mcp__wizard__cache_clear."
                    )
                    context = _excerpt(slice_hit.output_text, max_chars=4000)
                    _emit_cache_hit("PreToolUse", reason, context)
                    return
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
