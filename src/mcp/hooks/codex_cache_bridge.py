"""Codex tool-cache bridge.

Codex does not expose Claude Code's PreToolUse/PostToolUse hook contract, so we
cannot drop in the same two-script setup used for Claude. Instead this module
exposes two plain functions that callers (right now: `codex_bridge_server`,
later: any other in-process Codex interceptor) invoke directly:

    pretool_lookup(event)  -> Optional[dict]   # Codex tools/call result on hit
    posttool_store(event, output, success)     # populate cache on success

Both functions accept events in the shape Codex itself uses:

    {
        "tool_name": "shell_command" | "mcp__..." | "Read" | ...,
        "arguments": {"command": "Get-Content -Path src/main.cpp", ...}
                   | {"file_path": "..."}
                   | JSON-string ("{\"command\":\"rg pattern\"}"),
    }

The event extractor in `cache_config._extract_tool_event_fields` already
normalizes Codex's JSON-string `arguments` into a dict, so both Codex-native
and Claude-native schemas flow through unchanged.

Key-parity design: Codex's `shell_command` events are translated through
`cache_config._shell_to_canonical` before keying, so `Get-Content -Path X`
from Codex collides with Claude's `Read(file_path=X)` in the same
`~/.codex/cache/tool_cache.sqlite`. This is the entire reason the two
agents share a cache file — they'd otherwise duplicate identical results.

Every stored entry is tagged `source_agent="codex"` so the user can run
`cache_stats --agent=codex` to see Codex-specific savings.

Fail-open: all exceptions are swallowed. A broken cache bridge must never
prevent Codex from running a tool.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

_HERE = Path(__file__).resolve().parent
_MCP_DIR = _HERE.parent
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    import tool_cache  # type: ignore
except Exception:
    tool_cache = None  # fail-open

from cache_config import (  # type: ignore
    _MCP_CACHEABLE,
    _cache_miss_tag,
    _classify_bash,
    _describe_input,
    _extract_tool_event_fields,
    _log,
    _project_dir_from_env,
    _shell_to_canonical,
    _ttl_for,
)

# Codex collapses Read/Grep/Glob/Bash into one `shell_command` call. Recognize
# every name we've seen so the canonical translator can run. Include the raw
# `shell`/`bash` aliases some Codex wrappers use too.
_SHELL_NAMES = frozenset({
    "shell_command", "shell", "bash", "exec", "execute",
    "ShellCommand", "Shell", "Bash",
})

# Minimum output size before we bother caching. Tiny Reads cost more to key
# than they save on the hit side.
_MIN_CACHEABLE_BYTES = 64


# ---------------------------------------------------------------------------
# Canonicalization — map Codex shapes to Claude-equivalent (tool, args)
# ---------------------------------------------------------------------------

def _canonicalize_event(tool_name: str, tool_input: dict) -> tuple[str, dict]:
    """Return the (tool_name, args) pair used for cache keying.

    For Codex's `shell_command`, try `_shell_to_canonical`. On match we emit
    Claude's canonical `(Read, {file_path})` / `(Grep, {pattern, path})` /
    `(Glob, {pattern})` shape so the sha256 key collides with Claude's.
    On no-match, we fall back to Bash with the verbatim command — that still
    caches, it just won't cross-hit with a Claude `Read(...)`.
    """
    if tool_name in _SHELL_NAMES:
        command = str(tool_input.get("command") or "")
        canon = _shell_to_canonical(command) if command else None
        if canon is not None:
            return canon
        # Preserve the literal shell so _classify_bash can whitelist it.
        return ("Bash", {"command": command})
    return (tool_name, dict(tool_input))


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


def _file_deps(tool_name: str, tool_input: dict) -> list[str]:
    if tool_name == "Read":
        p = tool_input.get("file_path")
        return [p] if p else []
    if tool_name == "Grep":
        p = tool_input.get("path")
        if p and os.path.isfile(p):
            return [p]
    return []


def _excerpt(text: str, max_chars: int = 4000) -> str:
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    head = max_chars - 200
    return text[:head] + (
        f"\n[... truncated {len(text) - max_chars} chars; "
        f"full content in prior tool result ...]"
    )


def _read_cache_text(output_text: str) -> tuple[str | None, str]:
    """Extract raw file content from a cached Read payload.

    Claude's Read hook stores a JSON envelope; older cache rows and some tests
    may still store the raw text directly. Return ``(file_path, content)`` when
    possible and gracefully fall back to the raw string when the payload is not
    an envelope.
    """
    try:
        payload = json.loads(output_text)
    except Exception:
        return None, output_text
    if not isinstance(payload, dict):
        return None, output_text
    file_obj = payload.get("file")
    if not isinstance(file_obj, dict):
        return None, output_text
    content = file_obj.get("content")
    if not isinstance(content, str):
        return None, output_text
    file_path = file_obj.get("filePath")
    return (str(file_path) if isinstance(file_path, str) else None, content)


def _wrap_read_output(tool_input: dict, output_text: str) -> str:
    """Store Codex Read results in Claude's envelope shape.

    Using one payload shape lets Claude's slice cache reuse Codex whole-file
    reads and prevents cross-agent entries from drifting into incompatible
    formats.
    """
    file_path, existing = _read_cache_text(output_text)
    if file_path is not None:
        return output_text
    path = str(tool_input.get("file_path") or "")
    envelope = {
        "type": "text",
        "file": {"filePath": path, "content": existing},
    }
    return json.dumps(envelope, ensure_ascii=False)


def _slice_read_text(full_output: str, offset: int, limit: int | None) -> str | None:
    """Return the requested line slice from a cached whole-file Read payload."""
    _path, content = _read_cache_text(full_output)
    if not isinstance(content, str):
        return None
    lines = content.splitlines(keepends=True)
    start = max(0, int(offset or 1) - 1)
    if limit is not None and int(limit) > 0:
        end = start + int(limit)
    else:
        end = len(lines)
    return "".join(lines[start:end])


def _maybe_read_slice_hit(tool_input: dict):
    """Mirror Claude's slice reuse for Codex Read-shaped shell commands."""
    if tool_cache is None:
        return None
    path = tool_input.get("file_path")
    if not path:
        return None
    offset = tool_input.get("offset")
    limit = tool_input.get("limit")
    if offset in (None, 0, 1) and limit in (None, 0):
        return None
    full_key = tool_cache.canonical_key("Read", {"file_path": path})
    hit = tool_cache.probe(full_key, tool_name_hint="Read")
    if hit is None:
        return None
    sliced = _slice_read_text(hit.output_text, offset or 1, limit)
    if sliced is None:
        return None
    hit = tool_cache.record_hit(hit)
    return {"hit": hit, "text": sliced}


# ---------------------------------------------------------------------------
# Public API — pretool / posttool
# ---------------------------------------------------------------------------

def pretool_lookup(event: dict) -> Optional[dict]:
    """Cache-check a Codex tool event before Codex actually runs the tool.

    Returns a Codex-shaped tools/call result dict on cache hit:

        {
            "content": [{"type": "text", "text": "<cached output>"}],
            "isError": False,
            "_cache_hit": True,              # bridge-internal flag for logging
            "_cache_age_s": int,             # for diagnostics
            "_cache_key": "<sha256>",        # for diagnostics
        }

    Returns None on miss / non-cacheable / fail-open. Callers should treat
    None as "proceed with the actual tool call".
    """
    if tool_cache is None:
        return None
    try:
        raw_tool_name, raw_input = _extract_tool_event_fields(event)
        if not raw_tool_name:
            return None
        tool_name, tool_input = _canonicalize_event(raw_tool_name, raw_input)
        if not _should_cache(tool_name, tool_input):
            try:
                tool_cache.record_miss_reason(
                    tool_name,
                    "disabled_for_tool",
                    tag=_cache_miss_tag(tool_name, tool_input, disabled=True),
                )
            except Exception:
                pass
            return None
        key = tool_cache.canonical_key(tool_name, tool_input)
        # B2 (telemetry row 3 — unknown no_entry 181/10.7%): the Codex
        # pretool bridge was the only production get() path not
        # passing tool_name_hint, so every Codex miss recorded with
        # tool_name='unknown'. Attribute by the canonicalized tool so
        # the miss_reason_stats breakdown matches real traffic.
        hit = tool_cache.get(
            key,
            tool_name_hint=tool_name,
            miss_tag=_cache_miss_tag(tool_name, tool_input),
        )
        if hit is None:
            if tool_name == "Read":
                slice_hit = _maybe_read_slice_hit(tool_input)
                if slice_hit is not None:
                    hit = slice_hit["hit"]
                    body = slice_hit["text"]
                    age_s = max(0, int(hit.last_hit_at - hit.created_at))
                    _log(
                        f"[cache-hit-slice] codex Read "
                        f"{_describe_input('Read', tool_input)} "
                        f"age={age_s}s sliced_size={len(body.encode('utf-8'))}B "
                        f"source={hit.source_agent}"
                    )
                    return {
                        "content": [{"type": "text", "text": _excerpt(body, max_chars=4000)}],
                        "isError": False,
                        "_cache_hit": True,
                        "_cache_age_s": age_s,
                        "_cache_key": hit.key,
                        "_cache_source_agent": hit.source_agent,
                    }
            _log(
                f"[cache-miss] codex {tool_name} "
                f"{_describe_input(tool_name, tool_input)}"
            )
            return None
        age_s = max(0, int(hit.last_hit_at - hit.created_at))
        _log(
            f"[cache-hit] codex {tool_name} "
            f"{_describe_input(tool_name, tool_input)} "
            f"age={age_s}s size={hit.bytes_out}B hits={hit.hit_count} "
            f"source={hit.source_agent}"
        )
        body = hit.output_text
        if tool_name == "Read":
            _path, body = _read_cache_text(hit.output_text)
        return {
            "content": [
                {
                    "type": "text",
                    "text": _excerpt(body, max_chars=4000),
                }
            ],
            "isError": False,
            "_cache_hit": True,
            "_cache_age_s": age_s,
            "_cache_key": key,
            "_cache_source_agent": hit.source_agent,
        }
    except Exception:
        return None


def posttool_store(event: dict, output: str, success: bool = True) -> bool:
    """After a Codex tool call finishes, record the result in tool_cache.

    No-ops for:
      - tool_cache module unavailable
      - non-cacheable tool
      - tool call that did NOT succeed (we don't cache errors)
      - empty or tiny outputs (below `_MIN_CACHEABLE_BYTES`)
    Every stored entry is tagged source_agent="codex".
    """
    if tool_cache is None:
        return False
    try:
        raw_tool_name, raw_input = _extract_tool_event_fields(event)
        if not raw_tool_name:
            return False
        tool_name, tool_input = _canonicalize_event(raw_tool_name, raw_input)
        if not _should_cache(tool_name, tool_input):
            return False
        key = tool_cache.canonical_key(tool_name, tool_input)
        miss_tag = _cache_miss_tag(tool_name, tool_input)
        if not success:
            tool_cache.record_miss_reason(tool_name, "skip_error", tag=miss_tag, key=key)
            return False
        if not output:
            tool_cache.record_miss_reason(tool_name, "skip_empty", tag=miss_tag, key=key)
            return False
        if len(output) < _MIN_CACHEABLE_BYTES:
            tool_cache.record_miss_reason(tool_name, "skip_tiny", tag=miss_tag, key=key)
            return False
        stored_output = output
        if tool_name == "Read":
            stored_output = _wrap_read_output(tool_input, output)
        canonical_input = json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
        project_dir = _project_dir_from_env()
        ttl = _ttl_for(tool_name)
        bytes_out = len(stored_output.encode("utf-8"))
        allow, gate_reason = tool_cache.should_store(
            tool_name, bytes_out, project_dir=project_dir
        )
        if not allow:
            tool_cache.record_miss_reason(tool_name, "skip_size_gate", tag="size_gate", key=key)
            _log(
                f"[cache-skip-size] codex {tool_name} "
                f"{_describe_input(tool_name, tool_input)} "
                f"size={bytes_out}B reason={gate_reason}"
            )
            return False
        stored = tool_cache.put(
            key=key,
            tool_name=tool_name,
            canonical_input=canonical_input,
            output_text=stored_output,
            file_deps=_file_deps(tool_name, tool_input),
            project_dir=project_dir,
            ttl=ttl,
            source_agent="codex",
        )
        if not stored:
            return False
        tool_cache.record_miss_reason(tool_name, "stored", tag=miss_tag, key=key)
        _log(
            f"[cache-store] codex {tool_name} "
            f"{_describe_input(tool_name, tool_input)} "
            f"size={len(output)}B ttl={ttl}s"
        )
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Introspection helpers (used by the MCP bridge integration + tests)
# ---------------------------------------------------------------------------

def canonical_event_key(event: dict) -> Optional[str]:
    """Return the sha256 cache key the bridge would use for this event,
    or None if it's not cacheable. Useful for parity tests."""
    if tool_cache is None:
        return None
    try:
        raw_tool_name, raw_input = _extract_tool_event_fields(event)
        if not raw_tool_name:
            return None
        tool_name, tool_input = _canonicalize_event(raw_tool_name, raw_input)
        if not _should_cache(tool_name, tool_input):
            return None
        return tool_cache.canonical_key(tool_name, tool_input)
    except Exception:
        return None


def extract_text_output(result: Any) -> str:
    """Best-effort output extractor for Codex `tools/call` results.

    The bridge server wraps binary output as
        {"content": [{"type":"text","text": "<json-encoded payload>"}],
         "isError": bool}
    But some MCP tools return structured_data dicts directly. This helper
    returns whatever payload string is most likely to be user-meaningful so
    `posttool_store` can cache it. If the input is already a str, passes
    through unchanged.
    """
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            out = []
            for item in content:
                if isinstance(item, dict):
                    t = item.get("text") or item.get("content")
                    if isinstance(t, str):
                        out.append(t)
                elif isinstance(item, str):
                    out.append(item)
            if out:
                return "\n".join(out)
        for key in ("output", "text", "stdout", "result"):
            val = result.get(key)
            if isinstance(val, str):
                return val
        try:
            return json.dumps(result, ensure_ascii=False)
        except Exception:
            return ""
    return str(result)
