#!/usr/bin/env python3
"""Small CLI wrapper for ``codex_cache_bridge``.

Rust Codex cannot import the Python bridge in-process, so it calls this helper
with a JSON payload on stdin. The helper is intentionally thin and fail-open:
any unexpected problem returns a non-hit response instead of blocking a tool.
"""

from __future__ import annotations

import json
import sys
from typing import Any

try:
    import codex_cache_bridge  # type: ignore
except Exception:
    codex_cache_bridge = None


def _read_payload() -> dict[str, Any]:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_payload(payload: dict[str, Any]) -> int:
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _text_from_hit(hit: dict[str, Any]) -> str:
    if codex_cache_bridge is None:
        return ""
    return codex_cache_bridge.extract_text_output(hit)


def _is_mcp_event(event: dict[str, Any]) -> bool:
    tool_name = event.get("tool_name") or event.get("name")
    return isinstance(tool_name, str) and tool_name.startswith("mcp__")


def _pre(payload: dict[str, Any]) -> int:
    if codex_cache_bridge is None:
        return _write_payload({"hit": False})
    event = payload.get("event")
    if not isinstance(event, dict):
        event = payload
    # MCP hits are NOT served from this code path: the Rust integration
    # injects the cache text as function-tool output, but MCP tools expect a
    # CallToolResult shape. Mismatch would corrupt Codex's response. The
    # store path (`_post`) is unaffected — Claude's pretool_cache_hook
    # serves MCP hits with the correct envelope when it sees a matching call.
    if _is_mcp_event(event):
        return _write_payload({"hit": False})
    try:
        hit = codex_cache_bridge.pretool_lookup(event)
    except Exception:
        hit = None
    if not isinstance(hit, dict):
        return _write_payload({"hit": False})
    return _write_payload(
        {
            "hit": True,
            "text": _text_from_hit(hit),
            "key": hit.get("_cache_key"),
            "ageSeconds": hit.get("_cache_age_s"),
            "sourceAgent": hit.get("_cache_source_agent"),
        }
    )


def _post(payload: dict[str, Any]) -> int:
    if codex_cache_bridge is None:
        return _write_payload({"stored": False})
    event = payload.get("event")
    if not isinstance(event, dict):
        return _write_payload({"stored": False})
    # D3 (token_reduction_audit_2026_05_04.md, codex-cache-tagging-gap memory):
    # The blanket MCP exclusion previously here contradicted the
    # `cache_config._MCP_CACHEABLE` whitelist (16 deterministic MCP tools:
    # project_detect, recall_memories, smart_context, etc.). The bridge's
    # _should_cache already restricts MCP storage to that whitelist; non-cacheable
    # MCP tools are dropped there. Letting the store path through means Claude's
    # pretool_cache_hook can serve those rows on subsequent calls — closing the
    # cross-agent gap for the MCP traffic that actually dominates Codex sessions.
    output = payload.get("output")
    if not isinstance(output, str):
        output = "" if output is None else str(output)
    success = bool(payload.get("success", True))
    try:
        stored = codex_cache_bridge.posttool_store(event, output=output, success=success)
    except Exception:
        return _write_payload({"stored": False})
    return _write_payload({"stored": bool(stored)})


def main(argv: list[str]) -> int:
    action = argv[1] if len(argv) > 1 else ""
    payload = _read_payload()
    if action == "pre":
        return _pre(payload)
    if action == "post":
        return _post(payload)
    return _write_payload({"error": "expected action: pre or post"})


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
