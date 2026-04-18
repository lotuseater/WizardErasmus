"""Integration tests for the Codex tool-cache bridge.

These tests drive the bridge shim directly with Codex-shaped events, using a
temp cache dir so no developer-local tool_cache.sqlite is touched. They cover:

  1. pretool_lookup returns None on first call, a hit envelope on second call.
  2. Cross-agent key parity — a Codex `Get-Content -Path X` hits the key that
     a prior Claude `Read(file_path=X)` wrote (and vice-versa).
  3. Bridge integration in `codex_bridge_server._handle_tools_call` — the
     second identical `tools/call` short-circuits and never runs the binary.
  4. posttool_store honors the success flag — error responses don't poison
     the cache.
  5. JSON-string `arguments` (Codex's function_call shape) flow through
     unchanged via `_extract_tool_event_fields`.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "hooks"))


@pytest.fixture()
def isolated_cache(tmp_path, monkeypatch):
    """Point tool_cache at a fresh sqlite under tmp_path.

    Re-imports tool_cache and codex_cache_bridge inside the isolated dir so
    module-level CACHE_DIR / DB_PATH constants bind to the temp location.
    Yields (tool_cache, codex_cache_bridge) after wiring both to the temp dir.
    """
    mod_names = ("tool_cache", "cache_config", "codex_cache_bridge")
    previous_modules = {name: sys.modules.get(name) for name in mod_names}
    monkeypatch.setenv("WIZARD_TOOL_CACHE_DIR", str(tmp_path / "cache"))
    # Force a clean reimport so CACHE_DIR / DB_PATH pick up the env var.
    for mod in mod_names:
        sys.modules.pop(mod, None)
    try:
        import tool_cache  # type: ignore
        import cache_config  # type: ignore  # noqa: F401 (ensures it's loadable)
        import codex_cache_bridge  # type: ignore
        # Safety: assert the cache really points at our tmp dir, not the
        # developer's ~/.codex/cache. If WIZARD_TOOL_CACHE_DIR leaked, we'd
        # silently pollute the real cache.
        assert str(tmp_path) in str(tool_cache.DB_PATH), tool_cache.DB_PATH
        yield tool_cache, codex_cache_bridge
    finally:
        # Restore module registry so later tests keep their original module
        # identity and cache handles. This avoids order-dependent cross-file
        # failures when other tests hold module-level `import tool_cache as tc`.
        for mod in mod_names:
            sys.modules.pop(mod, None)
        for mod, original in previous_modules.items():
            if original is not None:
                sys.modules[mod] = original


def _codex_shell_event(command: str) -> dict:
    """Codex's function_call shape: arguments is a JSON string, not dict."""
    return {
        "tool_name": "shell_command",
        "arguments": json.dumps({"command": command, "workdir": "."}),
    }


# ---------------------------------------------------------------------------
# 1. Basic round-trip: two identical shell_command Reads — second hits cache
# ---------------------------------------------------------------------------

def test_second_read_hits_cache(isolated_cache, tmp_path):
    tool_cache, bridge = isolated_cache
    f = tmp_path / "target.cpp"
    f.write_text("// C++ source\n" + ("x" * 200))

    event = _codex_shell_event(f"Get-Content -Path {f}")

    # First call — miss.
    miss = bridge.pretool_lookup(event)
    assert miss is None

    # Simulate the binary returning a file body; bridge stores it.
    payload_text = "// C++ source\n" + ("x" * 200)
    bridge.posttool_store(event, output=payload_text, success=True)

    # Second call — same event shape — MUST hit and return the cached content.
    hit = bridge.pretool_lookup(event)
    assert hit is not None, "second identical Get-Content must hit cache"
    assert hit["isError"] is False
    assert hit["_cache_hit"] is True
    assert hit["_cache_source_agent"] == "codex"
    body = hit["content"][0]["text"]
    assert body == payload_text or body.startswith(payload_text[:200])


# ---------------------------------------------------------------------------
# 2. Cross-agent parity: Codex hits Claude's stored Read and vice-versa
# ---------------------------------------------------------------------------

def test_codex_hits_claude_read_entry(isolated_cache, tmp_path):
    tool_cache, bridge = isolated_cache
    f = tmp_path / "shared.py"
    f.write_text("# python\n" + "y" * 300)

    # Claude writes the entry using the canonical Read shape.
    key = tool_cache.canonical_key("Read", {"file_path": str(f)})
    tool_cache.put(
        key=key,
        tool_name="Read",
        canonical_input=json.dumps({"file_path": str(f)}, sort_keys=True),
        output_text="CLAUDE_CACHED_READ",
        file_deps=[str(f)],
        project_dir=str(tmp_path),
        source_agent="claude",
    )

    # Codex invokes the same file via Get-Content. The bridge must produce the
    # same sha256 key, land on Claude's entry, and surface the cached content.
    codex_event = _codex_shell_event(f"Get-Content -Path {f}")
    hit = bridge.pretool_lookup(codex_event)

    assert hit is not None, "Codex Get-Content must collide with Claude's Read key"
    assert hit["_cache_source_agent"] == "claude"
    assert hit["content"][0]["text"].startswith("CLAUDE_CACHED_READ")


def test_claude_hits_codex_stored_entry(isolated_cache, tmp_path):
    """Mirror direction: Codex stores via shell_command, Claude-shape Read
    event then hits on the same key."""
    tool_cache, bridge = isolated_cache
    f = tmp_path / "mirror.rs"
    f.write_text("// rust\n" + "z" * 300)

    codex_event = _codex_shell_event(f"Get-Content -Path {f}")
    bridge.posttool_store(codex_event, output="CODEX_STORED_READ" + "." * 100, success=True)

    # Claude's pretool hook would receive an event with the canonical Read
    # shape; re-derive the same key and call tool_cache.get directly.
    key = tool_cache.canonical_key("Read", {"file_path": str(f)})
    hit = tool_cache.get(key)
    assert hit is not None
    assert hit.source_agent == "codex"
    assert hit.output_text.startswith("CODEX_STORED_READ")


# ---------------------------------------------------------------------------
# 3. Bridge integration via codex_bridge_server._handle_tools_call
# ---------------------------------------------------------------------------

def test_bridge_server_short_circuits_on_second_call(isolated_cache, tmp_path, monkeypatch):
    """Drives the real codex_bridge_server._handle_tools_call dispatcher.

    Patches _run_binary to count invocations and always return a cacheable
    success payload for an MCP tool. The SECOND identical tools/call must
    short-circuit via the bridge and never reach the binary.
    """
    tool_cache, bridge = isolated_cache
    import codex_bridge_server as srv
    # Re-point the server to the freshly imported bridge — the server's
    # module-level import happened before our isolation fixture ran.
    monkeypatch.setattr(srv, "codex_cache_bridge", bridge)
    # Allow any tool — no allow-list filtering for this test.
    monkeypatch.delenv("WIZARD_CODEX_ALLOWED_TOOLS", raising=False)

    call_count = {"n": 0}

    def fake_run(args):
        call_count["n"] += 1
        return {
            "success": True,
            "content": "project detect payload " * 20,
            "structured_data": {
                "project_type": "c++",
                "root": str(tmp_path),
                "filler": "x" * 100,
            },
        }

    monkeypatch.setattr(srv, "_run_binary", fake_run)

    responses: list[tuple] = []
    monkeypatch.setattr(srv, "_respond",
                        lambda req, result: responses.append((req, result)))

    # Use a cacheable MCP tool name (project_detect is in _MCP_CACHEABLE).
    params = {
        "name": "mcp__wizard__project_detect",
        "arguments": {"project_path": str(tmp_path)},
    }

    srv._handle_tools_call("req-1", params)
    srv._handle_tools_call("req-2", params)

    assert call_count["n"] == 1, (
        f"binary should run only once; second call must hit cache "
        f"(got {call_count['n']} invocations)"
    )
    assert len(responses) == 2
    # Second response must not carry bridge-internal diagnostic keys.
    second = responses[1][1]
    assert "_cache_hit" not in second
    # Both responses carry the same text payload.
    assert responses[0][1]["content"][0]["text"] == responses[1][1]["content"][0]["text"]


# ---------------------------------------------------------------------------
# 4. Failure semantics: posttool_store must not cache error responses
# ---------------------------------------------------------------------------

def test_posttool_skips_failed_calls(isolated_cache, tmp_path):
    tool_cache, bridge = isolated_cache
    f = tmp_path / "errcase.txt"
    f.write_text("hi" * 100)
    event = _codex_shell_event(f"Get-Content -Path {f}")
    bridge.posttool_store(event, output="ERROR_PAYLOAD" * 20, success=False)
    assert bridge.pretool_lookup(event) is None, (
        "error-path outputs must never populate the cache"
    )


def test_posttool_skips_tiny_output(isolated_cache, tmp_path):
    tool_cache, bridge = isolated_cache
    f = tmp_path / "tiny.txt"
    f.write_text("hi" * 100)
    event = _codex_shell_event(f"Get-Content -Path {f}")
    bridge.posttool_store(event, output="too small", success=True)
    assert bridge.pretool_lookup(event) is None, (
        "outputs below the min-cache threshold must not be cached"
    )


# ---------------------------------------------------------------------------
# 5. Codex function_call JSON-string arguments flow through unchanged
# ---------------------------------------------------------------------------

def test_json_string_arguments_are_parsed(isolated_cache, tmp_path):
    """Codex emits `arguments` as a JSON-encoded string for function_call.
    The extractor must auto-parse so the bridge hashes the same key as
    when `arguments` is passed as a dict."""
    tool_cache, bridge = isolated_cache
    f = tmp_path / "jsonstring.txt"
    f.write_text("content" * 100)
    command = f"Get-Content -Path {f}"

    event_str = {"tool_name": "shell_command",
                 "arguments": json.dumps({"command": command})}
    event_dict = {"tool_name": "shell_command",
                  "arguments": {"command": command}}

    key_str = bridge.canonical_event_key(event_str)
    key_dict = bridge.canonical_event_key(event_dict)
    assert key_str is not None
    assert key_str == key_dict, (
        "JSON-string and dict argument shapes must hash to the same key"
    )


# ---------------------------------------------------------------------------
# 6. TTL parity: Codex bridge must use shared cache_config TTLs
# ---------------------------------------------------------------------------

def test_codex_bridge_uses_shared_ttl_table(isolated_cache, tmp_path):
    """A tool present only in cache_config TTL table must persist that TTL."""
    tool_cache, bridge = isolated_cache
    event = {
        "tool_name": "mcp__wizard__get_taxonomy",
        "arguments": {"project_path": str(tmp_path)},
    }
    bridge.posttool_store(event, output="taxonomy payload " * 20, success=True)
    info = tool_cache.inspect(
        "mcp__wizard__get_taxonomy",
        json.dumps({"project_path": str(tmp_path)}),
        agent="codex",
    )
    assert info.get("exists") is True, info
    assert info.get("ttl_seconds") == 1800, info


# ---------------------------------------------------------------------------
# 7. Non-cacheable shapes are transparent (no deny, no store)
# ---------------------------------------------------------------------------

def test_unrecognized_shell_returns_none(isolated_cache):
    tool_cache, bridge = isolated_cache
    # A mutating shell command is neither whitelisted Bash nor Read-shape.
    event = _codex_shell_event("git commit -m 'stuff' && rm -rf /")
    assert bridge.pretool_lookup(event) is None
    # Posttool should also no-op for this input (Bash classifier rejects).
    bridge.posttool_store(event, output="anything" * 50, success=True)
    assert bridge.pretool_lookup(event) is None


# ---------------------------------------------------------------------------
# 8. B2 attribution: Codex bridge misses land under the canonicalized
#    tool, not 'unknown'
# ---------------------------------------------------------------------------

def test_codex_bridge_miss_attributes_to_named_tool(isolated_cache, tmp_path):
    """B2 (telemetry row 3 — unknown no_entry 181/10.7%): before this
    fix, codex_cache_bridge.pretool_lookup called tool_cache.get(key)
    with no tool_name_hint, so every Codex miss got bucketed under
    `tool_name='unknown'`. With the hint propagated, a Codex
    `Get-Content` miss must land under `Read`.
    """
    tool_cache, bridge = isolated_cache
    f = tmp_path / "attr_target.py"
    f.write_text("# attribution\n" + "q" * 300)

    event = _codex_shell_event(f"Get-Content -Path {f}")
    miss = bridge.pretool_lookup(event)
    assert miss is None  # cache is empty, so this is a genuine miss

    report = tool_cache.miss_reason_stats(since_days=1)
    # Miss must be attributed to `Read`, not `unknown`.
    assert "Read" in report["per_tool"], report
    assert report["per_tool"]["Read"].get("no_entry", 0) >= 1, report
    # And `unknown` must not have grown from this Codex call.
    assert report["per_tool"].get("unknown", {}).get("no_entry", 0) == 0, (
        f"Codex pretool_lookup must not leak into 'unknown' bucket: {report}"
    )


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
