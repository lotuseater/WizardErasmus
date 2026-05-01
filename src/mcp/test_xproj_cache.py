"""Cross-project cache verification — proves the cache is shared across
all Claude Code sessions regardless of CWD/project, AND that Codex and
Claude agents collide on the same sha256 key so both benefit from each
other's stored results."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "hooks"))
import tool_cache as tc

# Import cache_config for the shell -> Claude-canonical translator. Tests
# that probe cross-agent behavior drive it directly so we're exercising the
# same function the Codex bridge uses in-flight.
try:
    from hooks import cache_config as cc  # type: ignore
except Exception:  # pragma: no cover — fallback for different import paths
    import cache_config as cc  # type: ignore


def test_cross_project_read_hit(tmp_path: Path):
    shared = tmp_path / "shared.txt"
    shared.write_text("hello cross-project world")

    key_a = tc.canonical_key("Read", {"file_path": str(shared)})
    tc.put(
        key_a,
        "Read",
        json.dumps({"file_path": str(shared)}, sort_keys=True),
        "PROJECT_A_CACHED_OUTPUT",
        file_deps=[str(shared)],
        project_dir="C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus",
    )

    key_b = tc.canonical_key("Read", {"file_path": str(shared)})
    assert key_a == key_b, "key derivation must be CWD-independent"
    hit = tc.get(key_b)
    assert hit is not None and hit.output_text == "PROJECT_A_CACHED_OUTPUT"


def test_path_normalization_collides_windows_variants():
    k1 = tc.canonical_key("Read", {"file_path": r"C:\Users\Oleh\foo.txt"})
    k2 = tc.canonical_key("Read", {"file_path": "c:/users/oleh/foo.txt"})
    k3 = tc.canonical_key("Read", {"file_path": "C:/Users/Oleh/foo.txt"})
    assert k1 == k2 == k3


def test_mtime_drift_evicts(tmp_path: Path):
    f = tmp_path / "drift.txt"
    f.write_text("v1")
    key = tc.canonical_key("Read", {"file_path": str(f)})
    tc.put(key, "Read", "{}", "v1-out", file_deps=[str(f)],
           project_dir=str(tmp_path))
    assert tc.get(key) is not None
    time.sleep(0.05)
    f.write_text("v2-mutated")
    assert tc.get(key) is None


def test_invalidate_by_path(tmp_path: Path):
    f = tmp_path / "x.txt"
    f.write_text("data")
    key = tc.canonical_key("Read", {"file_path": str(f)})
    tc.put(key, "Read", "{}", "out", file_deps=[str(f)],
           project_dir="C:/proj_x")
    assert tc.get(key) is not None
    n = tc.invalidate_by_path(str(f))
    assert n == 1
    assert tc.get(key) is None


def test_invalidate_by_project_scoped(tmp_path: Path):
    f = tmp_path / "y.txt"
    f.write_text("data")
    read_k = tc.canonical_key("Read", {"file_path": str(f)})
    grep_k = tc.canonical_key("Grep", {"pattern": "foo", "path": str(tmp_path)})
    proj = "C:/proj_scope_test"
    tc.put(read_k, "Read", "{}", "R", file_deps=[str(f)], project_dir=proj)
    tc.put(grep_k, "Grep", "{}", "G", project_dir=proj)
    purged = tc.invalidate_by_project(proj)
    assert purged == 1, f"expected 1 (Grep), got {purged}"
    assert tc.get(read_k) is not None, "Read should not be project-purged"
    assert tc.get(grep_k) is None, "Grep should be project-purged"
    tc.invalidate_by_path(str(f))


# ---------------------------------------------------------------------------
# Cross-agent parity: Codex `shell_command` keys collide with Claude `Read`
# ---------------------------------------------------------------------------

def test_cross_agent_read_key_parity():
    """A Codex `Get-Content -Path X` must hash to the same key as Claude's
    `Read(file_path=X)`. This is what lets the two agents share a cache file."""
    codex_canon = cc._shell_to_canonical("Get-Content -Path src/main.cpp")
    assert codex_canon == ("Read", {"file_path": "src/main.cpp"})
    claude_key = tc.canonical_key("Read", {"file_path": "src/main.cpp"})
    codex_key = tc.canonical_key(*codex_canon)
    assert claude_key == codex_key


def test_gc_alias_maps_to_read_key_parity():
    """PowerShell's `gc` alias should share the same Read key as
    `Get-Content` so alias choice does not split the cache."""
    codex_canon = cc._shell_to_canonical("gc -Path src/main.cpp")
    assert codex_canon == ("Read", {"file_path": "src/main.cpp"})
    claude_key = tc.canonical_key("Read", {"file_path": "src/main.cpp"})
    codex_key = tc.canonical_key(*codex_canon)
    assert claude_key == codex_key


def test_get_content_totalcount_maps_to_read_slice():
    """PowerShell's bounded Get-Content form must preserve slice semantics.

    Collapsing `-TotalCount` onto the whole-file Read key would let a
    truncated Codex read poison Claude's full-file cache entry.
    """
    codex_canon = cc._shell_to_canonical("Get-Content -Path src/main.cpp -TotalCount 20")
    assert codex_canon == ("Read", {"file_path": "src/main.cpp", "limit": 20})
    whole = tc.canonical_key("Read", {"file_path": "src/main.cpp"})
    sliced = tc.canonical_key(*codex_canon)
    assert whole != sliced


def test_get_content_select_object_skip_first_maps_to_read_slice():
    """`Get-Content ... | Select-Object -Skip/-First` is the common Codex
    Windows read-slice shape and should collide with Claude's Read slice."""
    codex_canon = cc._shell_to_canonical(
        "Get-Content -Path src/main.cpp | Select-Object -Skip 9 -First 5"
    )
    assert codex_canon == (
        "Read",
        {"file_path": "src/main.cpp", "offset": 10, "limit": 5},
    )
    claude_key = tc.canonical_key(
        "Read", {"file_path": "src/main.cpp", "offset": 10, "limit": 5}
    )
    codex_key = tc.canonical_key(*codex_canon)
    assert claude_key == codex_key


def test_gc_alias_select_object_skip_first_maps_to_read_slice():
    """`gc` should preserve the same slice keying as full `Get-Content`."""
    codex_canon = cc._shell_to_canonical(
        "gc -Path src/main.cpp | Select-Object -Skip 9 -First 5"
    )
    assert codex_canon == (
        "Read",
        {"file_path": "src/main.cpp", "offset": 10, "limit": 5},
    )
    claude_key = tc.canonical_key(
        "Read", {"file_path": "src/main.cpp", "offset": 10, "limit": 5}
    )
    codex_key = tc.canonical_key(*codex_canon)
    assert claude_key == codex_key


def test_cross_agent_cat_head_tail_collide():
    """cat / head / tail all collapse to Read(file_path) so they share keys
    with Claude regardless of which unix-ish alias the shell actually used."""
    for cmd in ("cat src/main.cpp", "head -n 20 src/main.cpp", "tail src/main.cpp"):
        canon = cc._shell_to_canonical(cmd)
        assert canon is not None, cmd
        assert canon[0] == "Read", cmd
        assert canon[1]["file_path"] == "src/main.cpp", cmd
    # All three must hash identically.
    keys = {
        tc.canonical_key(*cc._shell_to_canonical(cmd))
        for cmd in ("cat src/main.cpp", "head -n 20 src/main.cpp", "tail src/main.cpp")
    }
    assert len(keys) == 1


def test_cross_agent_grep_key_parity():
    """Codex's `rg -n pattern src/` must share a key with Claude's
    `Grep(pattern='pattern', path='src/', output_mode='content')`."""
    codex_canon = cc._shell_to_canonical("rg -n pattern src/")
    assert codex_canon is not None
    tool, args = codex_canon
    assert tool == "Grep"
    assert args["pattern"] == "pattern"
    assert args["path"] == "src/"
    assert args["output_mode"] == "content"
    claude_key = tc.canonical_key(
        "Grep", {"pattern": "pattern", "path": "src/", "output_mode": "content"}
    )
    codex_key = tc.canonical_key(tool, args)
    assert claude_key == codex_key
    assert cc._shell_to_canonical("rg -n -A 2 pattern src/") is None


def test_sls_alias_maps_to_grep_key_parity():
    """PowerShell `sls` should share the same Grep key as `Select-String`."""
    codex_canon = cc._shell_to_canonical("sls -Pattern TODO -Path src/")
    assert codex_canon is not None
    tool, args = codex_canon
    assert tool == "Grep"
    assert args["pattern"] == "TODO"
    assert args["path"] == "src/"
    assert args["output_mode"] == "content"
    claude_key = tc.canonical_key(
        "Grep", {"pattern": "TODO", "path": "src/", "output_mode": "content"}
    )
    codex_key = tc.canonical_key(tool, args)
    assert claude_key == codex_key


def test_source_agent_tag_persists_on_get(tmp_path: Path):
    """put(source_agent='codex') must round-trip through get() intact."""
    f = tmp_path / "agent_tag.txt"
    f.write_text("payload" * 10)
    key = tc.canonical_key("Read", {"file_path": str(f)})
    tc.put(key, "Read", "{}", "codex-cached-output",
           file_deps=[str(f)], project_dir=str(tmp_path), source_agent="codex")
    hit = tc.get(key)
    assert hit is not None
    assert hit.source_agent == "codex"


def test_source_agent_tag_normalizes_unknown(tmp_path: Path):
    """Unrecognized agent strings land as 'unknown', keeping the invariant."""
    f = tmp_path / "unknown_agent.txt"
    f.write_text("payload" * 10)
    key = tc.canonical_key("Read", {"file_path": str(f)})
    tc.put(key, "Read", "{}", "out", file_deps=[str(f)],
           project_dir=str(tmp_path), source_agent="something-weird")
    hit = tc.get(key)
    assert hit is not None
    assert hit.source_agent == "unknown"


def test_stats_agent_filter_splits_counts(tmp_path: Path):
    """stats(agent=X) must scope per_tool/top_keys to that agent only."""
    f_codex = tmp_path / "codex_entry.txt"
    f_codex.write_text("c" * 100)
    f_claude = tmp_path / "claude_entry.txt"
    f_claude.write_text("d" * 100)
    key_codex = tc.canonical_key("Read", {"file_path": str(f_codex)})
    key_claude = tc.canonical_key("Read", {"file_path": str(f_claude)})
    tc.put(key_codex, "Read", "{}", "codex-out" * 10, file_deps=[str(f_codex)],
           project_dir=str(tmp_path), source_agent="codex")
    tc.put(key_claude, "Read", "{}", "claude-out" * 10, file_deps=[str(f_claude)],
           project_dir=str(tmp_path), source_agent="claude")
    all_stats = tc.stats(since_days=7)
    codex_stats = tc.stats(since_days=7, agent="codex")
    claude_stats = tc.stats(since_days=7, agent="claude")

    assert all_stats["agent_filter"] == "all"
    assert codex_stats["agent_filter"] == "codex"
    assert claude_stats["agent_filter"] == "claude"

    # top_keys under an agent filter must only report that agent
    for entry in codex_stats.get("top_keys", []):
        assert entry["agent"] == "codex"
    for entry in claude_stats.get("top_keys", []):
        assert entry["agent"] == "claude"
    # per_agent is always global and must contain both agents we just wrote
    agents_seen = {row["agent"] for row in all_stats.get("per_agent", [])}
    assert "codex" in agents_seen
    assert "claude" in agents_seen


def test_inspect_agent_mismatch_reports_reason(tmp_path: Path):
    """inspect(agent='claude') on a codex-tagged entry must return exists=False
    with a reason that distinguishes 'missing' from 'wrong agent'."""
    f = tmp_path / "inspect_agent.txt"
    f.write_text("x" * 100)
    key = tc.canonical_key("Read", {"file_path": str(f)})
    tc.put(key, "Read", json.dumps({"file_path": str(f)}), "codex payload" * 5,
           file_deps=[str(f)], project_dir=str(tmp_path), source_agent="codex")

    # Without filter, the entry exists
    r_all = tc.inspect("Read", json.dumps({"file_path": str(f)}))
    assert r_all["exists"] is True
    assert r_all["source_agent"] == "codex"

    # With the wrong agent, it reports exists=False + reason
    r_wrong = tc.inspect("Read", json.dumps({"file_path": str(f)}), agent="claude")
    assert r_wrong["exists"] is False
    assert r_wrong["agent_filter"] == "claude"
    assert r_wrong.get("stored_agent") == "codex"
    assert "mismatch" in (r_wrong.get("reason") or "").lower()

    # With the right agent it exists
    r_right = tc.inspect("Read", json.dumps({"file_path": str(f)}), agent="codex")
    assert r_right["exists"] is True


def test_clear_agent_scoped(tmp_path: Path):
    """clear(agent='codex') must delete ONLY codex-tagged entries."""
    f_codex = tmp_path / "codex_clear.txt"
    f_codex.write_text("c" * 100)
    f_claude = tmp_path / "claude_clear.txt"
    f_claude.write_text("d" * 100)
    k_codex = tc.canonical_key("Read", {"file_path": str(f_codex)})
    k_claude = tc.canonical_key("Read", {"file_path": str(f_claude)})
    tc.put(k_codex, "Read", "{}", "cx" * 50, file_deps=[str(f_codex)],
           project_dir=str(tmp_path), source_agent="codex")
    tc.put(k_claude, "Read", "{}", "cl" * 50, file_deps=[str(f_claude)],
           project_dir=str(tmp_path), source_agent="claude")
    result = tc.clear(agent="codex")
    assert result["deleted"] >= 1
    assert tc.get(k_codex) is None
    assert tc.get(k_claude) is not None
    # cleanup
    tc.clear(agent="claude")


# ---------------------------------------------------------------------------
# End-to-end: fake Codex executor exercises the full cache bridge roundtrip
# (pretool_lookup -> native tool -> posttool_store -> pretool_lookup hits).
# This is the TEAM_PLAN Worker-1 deliverable 5b.
# ---------------------------------------------------------------------------

def _fresh_fake_exec():
    """Construct a fresh FakeCodexExec, importing lazily so test discovery
    doesn't fail when the module is missing or broken during refactors."""
    # Other cache tests intentionally drop/reimport ``tool_cache`` under
    # different environment settings. Keep this integration test bound to the
    # module imported above so the fake bridge and direct assertions use the
    # same SQLite DB even when pytest runs files in a different order.
    sys.modules["tool_cache"] = tc
    for bridge_name in ("codex_cache_bridge", "hooks.codex_cache_bridge"):
        bridge_module = sys.modules.get(bridge_name)
        if bridge_module is not None:
            bridge_module.tool_cache = tc
    import fake_codex_exec  # type: ignore
    fake_codex_exec.bridge.tool_cache = tc
    return fake_codex_exec.FakeCodexExec()


def test_fake_codex_second_read_hits_cache(tmp_path: Path):
    """Full integration: a simulated Codex session reads the same file twice.
    The second `tools/call` must be served from the shared tool_cache and
    must carry the bridge's `_cache_hit` diagnostic flag."""
    exe = _fresh_fake_exec()
    target = tmp_path / "hot_file.txt"
    target.write_text("A" * 256)  # > _MIN_CACHEABLE_BYTES (64)

    event = {
        "tool_name": "Read",
        "arguments": {"file_path": str(target)},
    }
    r1 = exe.dispatch(event)
    r2 = exe.dispatch(event)

    # First call: miss -> real execution. Second call: hit -> no execution.
    assert exe.stats.events == 2
    assert exe.stats.cache_hits == 1, (
        f"second call did not hit cache. stats={exe.stats.as_dict()}")
    assert exe.stats.real_executions == 1
    assert exe.stats.store_calls == 1

    # First result is the raw file content; second carries bridge diagnostics.
    assert r1.get("_cache_hit") is None
    assert r2.get("_cache_hit") is True
    assert "A" * 64 in r2["content"][0]["text"]

    # The stored entry must be tagged source_agent="codex" so
    # cache_stats --agent=codex actually reports savings.
    from hooks import codex_cache_bridge as bridge  # type: ignore
    key = bridge.canonical_event_key(event)
    assert key is not None
    entry = tc.get(key)
    assert entry is not None
    assert entry.source_agent == "codex", (
        f"expected source_agent=codex, got {entry.source_agent}")


def test_fake_codex_shell_get_content_hits_cache(tmp_path: Path):
    """A Codex `shell_command` wrapping `Get-Content -Path X` must share a
    key with the native Read event AND round-trip through the bridge as
    a cache hit on the second call."""
    exe = _fresh_fake_exec()
    target = tmp_path / "shell_file.txt"
    target.write_text("B" * 256)

    shell_event = {
        "tool_name": "shell_command",
        "arguments": {"command": f"Get-Content -Path {target}"},
    }
    r1 = exe.dispatch(shell_event)
    r2 = exe.dispatch(shell_event)

    assert exe.stats.cache_hits == 1
    assert exe.stats.real_executions == 1
    assert r2.get("_cache_hit") is True
    assert "B" * 64 in r2["content"][0]["text"]


def test_fake_codex_shell_gc_alias_hits_cache(tmp_path: Path):
    """The fake executor should treat PowerShell `gc` the same as
    `Get-Content` so alias choice does not bypass the shared Read path."""
    exe = _fresh_fake_exec()
    target = tmp_path / "shell_alias_file.txt"
    target.write_text("G" * 256)

    shell_event = {
        "tool_name": "shell_command",
        "arguments": {"command": f"gc -Path {target}"},
    }
    r1 = exe.dispatch(shell_event)
    r2 = exe.dispatch(shell_event)

    assert exe.stats.cache_hits == 1
    assert exe.stats.real_executions == 1
    assert r1.get("_cache_hit") is None
    assert r2.get("_cache_hit") is True
    assert "G" * 64 in r2["content"][0]["text"]


def test_fake_codex_claude_seeded_cache_is_reused(tmp_path: Path):
    """Claude seeds the cache; the Codex fake reads it. Cross-agent parity
    means the Codex fake's first call is a HIT despite never having stored
    this key itself — this proves the two agents share the cache file."""
    target = tmp_path / "claude_seeded.txt"
    target.write_text("C" * 256)

    # Claude pre-populates (as posttool_cache_hook would).
    key = tc.canonical_key("Read", {"file_path": str(target)})
    tc.put(
        key,
        "Read",
        json.dumps({"file_path": str(target)}, sort_keys=True),
        "CLAUDE_SEEDED_PAYLOAD_" + ("X" * 256),
        file_deps=[str(target)],
        project_dir=str(tmp_path),
        source_agent="claude",
    )

    exe = _fresh_fake_exec()
    event = {"tool_name": "Read", "arguments": {"file_path": str(target)}}
    r1 = exe.dispatch(event)

    # First dispatch is already a hit — Codex re-used Claude's stored result.
    assert exe.stats.cache_hits == 1, (
        "Codex should have reused Claude's seeded entry")
    assert exe.stats.real_executions == 0
    assert r1.get("_cache_hit") is True
    assert "CLAUDE_SEEDED_PAYLOAD_" in r1["content"][0]["text"]

    # Bridge diagnostics should expose the original storing agent so the
    # user can attribute cross-agent savings.
    assert r1.get("_cache_source_agent") == "claude"


def test_fake_codex_invalidation_on_mtime_drift(tmp_path: Path):
    """After the source file changes, the bridge's freshness check must
    evict the entry — the next dispatch should MISS and re-execute."""
    exe = _fresh_fake_exec()
    target = tmp_path / "mutable.txt"
    target.write_text("v1-payload" + "X" * 256)

    event = {"tool_name": "Read", "arguments": {"file_path": str(target)}}
    exe.dispatch(event)  # seed

    time.sleep(0.05)
    target.write_text("v2-payload" + "Y" * 256)

    r_after = exe.dispatch(event)
    assert exe.stats.cache_hits == 0, "mtime drift must evict, not hit"
    assert exe.stats.real_executions == 2
    # Second execution must reflect the NEW file contents, not v1.
    assert "v2-payload" in r_after["content"][0]["text"]
    assert "v1-payload" not in r_after["content"][0]["text"]


def test_fake_codex_miss_on_tiny_output_is_not_cached(tmp_path: Path):
    """Outputs smaller than _MIN_CACHEABLE_BYTES must NOT be stored, or we
    pay the cache overhead for entries that never amortize. The bridge
    enforces the floor internally, so the *ground truth* is that no cache
    entry exists for the key after two identical calls."""
    from hooks import codex_cache_bridge as bridge  # type: ignore

    exe = _fresh_fake_exec()
    target = tmp_path / "tiny.txt"
    target.write_text("hi")  # 2 bytes << _MIN_CACHEABLE_BYTES (64)

    event = {"tool_name": "Read", "arguments": {"file_path": str(target)}}
    exe.dispatch(event)
    exe.dispatch(event)

    # Both calls missed the cache -> no short-circuit happened.
    assert exe.stats.cache_hits == 0
    assert exe.stats.real_executions == 2

    # And the cache state proves the bridge refused to store the tiny output.
    key = bridge.canonical_event_key(event)
    assert key is not None
    assert tc.get(key) is None, (
        "tiny output must not be cached despite two successful executions")


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
