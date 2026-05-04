# Codex vs Claude — cache, memory, first-steps comparison (2026-05-04)

_Snapshot taken while waiting on a Codex release rebuild that activates the D4 MCP-hit fix. Identifies what each agent does that the other doesn't, and which gaps are realistically closeable on the Claude side._

## 1. Cache layer

| Aspect | Codex | Claude |
|---|---|---|
| Interceptor | Rust (`codex-rs/core/src/tools/operation_cache.rs`), spawns Python bridge subprocess per tool call | Python hooks (`pretool_cache_hook.py`, `posttool_cache_hook.py`) called by Claude Code harness |
| Storage | Shared `~/.claude/cache/tool_cache.sqlite` | Same DB |
| Key canonicalization | Rust event → Python `_canonicalize_event` → Wizard `_shell_to_canonical` (maps `Get-Content -Path X` to `Read{file_path:X}`) | Direct (`Read`/`Grep`/`Glob`/`Bash` are first-class) |
| MCP hit-serving | Just landed in commit `770ea01e7d` (D4): MCP-aware result construction in `registry.rs` | Always — `pretool_cache_hook` handles MCP envelope |
| Whitelist source | Same `cache_config.py` | Same |
| Failure mode | Bridge subprocess silently fails-open if Python missing | Hook silently fails-open if `tool_cache` import fails |

**Functionally equivalent now.** Codex used to have an asymmetry (no MCP hits) — D4 closed it.

## 2. First-steps / prompt warm-up

| Aspect | Codex | Claude |
|---|---|---|
| Auto prefetch on first prompt | ❌ none | ✅ `first_moves_hook.py` (UserPromptSubmit, fires once per session) |
| Per-repo learning | predictor exposed via `mcp__wizard__first_moves_predict` (manual call) | predictor + `prefetch_log` + `path_freq` per-repo `.first_moves.db` |
| Closed feedback loop | ❌ none | ✅ `first_moves_hit_tracker_hook.py` (PostToolUse on Read) credits paths that get re-read after prefetch; predictor down-weights dead prefetches |
| Embedding-NN | ✅ via `first_moves_predict` | ✅ same predictor + warm embedding daemon |
| Harness-loaded baseline filter | n/a (Codex doesn't auto-prefetch) | ✅ `_harness_already_loads` skips CLAUDE.md / AGENTS.md when reason is "project baseline" (commit `b44920a`) |
| Live logic advice | gated `WIZARD_FIRST_MOVES_LIVE_LOGIC` | same |

**Claude has a strictly richer first-steps system.** Codex would benefit from porting the auto-prefetch + hit-tracker, but the user's question is about Claude — and there's nothing meaningful Codex offers here that Claude doesn't already do better.

## 3. Memory / session state

| Aspect | Codex | Claude |
|---|---|---|
| Per-session transcript | `~/.codex/sessions/*.jsonl` — 8,755 files, 2.36 GB | `~/.claude/projects/<encoded>/*.jsonl` — 1,393 files, 540 MB across 34 projects |
| History summary | `~/.codex/history.jsonl` — 4,012 entries | n/a (rebuilds from JSONLs via analyzer) |
| Wizard memory | shared SQLite (Codex has no auto-recall hook) | shared SQLite + auto `cognitive_pulse_hook` per turn |
| Per-tool metadata cache | `~/.codex/cache/codex_apps_tools/*.json` (MCP app definitions) | n/a (different connector model) |
| Logs DB | `~/.codex/logs_2.sqlite` — 847 MB | n/a (Wizard hooks log to `wizard_state.db` ~100 KB) |

**Codex stores more raw session data**; Claude derives stats on demand from the JSONLs. No clear improvement target — Claude's lazy approach scales better.

## 4. Concrete Claude-side improvements identified

### Tier A — clear gaps Codex's experience exposed

1. **Add a Claude-side runtime canary** mirroring `scripts/test-operation-cache-runtime.ps1`. Runs `claude --print` twice with the same query (e.g., "read this canary file") and asserts the second invocation produces a cache hit (visible via `cache_stats` delta). Validates the entire chain (PreToolUse → SQLite → PostToolUse + first-moves prefetch) end-to-end. Currently the only verification is the per-file unit-test grid in `test_cache_hooks.py` and the weekly analyzer's aggregate hit rate, neither of which catches a regression in the hook-handler wiring itself.

2. **Periodic dead-prefetch sweeper**. `cache_stats` per-agent shows ~92 Claude entries with hit_count=0 and `source_trust='prefetch'`. With the harness filter shipped in `b44920a`, new dead entries are reduced — but the existing rows stick around until TTL or mtime change. A weekly cleanup that drops `source_trust='prefetch' AND hit_count=0 AND created_at < 7 days` reclaims small but recurring waste (~1 MB) and keeps `cache_stats` reports honest.

3. **Cooldown on `cognitive_pulse_hook`**. Codex shipped a 10-min cooldown on auto-self-review (`f92193a30d`) — the analog for Claude is `cognitive_pulse_hook` firing on every UserPromptSubmit even when the user types 3 prompts in 30 seconds. A short (e.g., 30 s) cooldown when the prompt classifies similarly to the previous turn would deduplicate redundant pulse calls. Saved as memory `reference_codex_self_review_cooldown_pattern.md`.

### Tier B — architectural lessons

4. **Borrow Codex's wrapper-env sanity check pattern** for Claude wrapper. The build-local-codex.ps1 hardening I just shipped (`abdad75351`) catches misconfigured `WIZARD_CODEX_OPERATION_CACHE` / `WIZARD_CODEX_CACHE_BRIDGE_PY` before kicking off a 30-min build. The Claude-side equivalent: `claude_cli_wrapper.py` should pre-flight the route-hint pipeline, hint-store path, and skill_route_hints bridge file existence before invoking the CLI. Saves silent runtime breakage when env vars drift.

### Tier C — non-issues

5. **Codex history-volume asymmetry** is a feature, not a bug — Codex stores everything; Claude's lazy aggregation scales better.
6. **Codex MCP app-tools cache** is a connector-specific cache for ChatGPT Apps SDK; doesn't apply to Claude's MCP model.

## 5. Recommended next concrete step

**Tier A item 1 (runtime canary).** Smallest implementation cost, biggest ongoing-confidence value — guards against regressions in the hook chain that unit tests miss. Could land alongside the codex-side `test-operation-cache-runtime.ps1` so both agents have parity in end-to-end runtime verification.

Implementation sketch:

```powershell
# scripts/test-claude-cache-runtime.ps1
# 1. Create a unique canary file under logs/
# 2. Invoke `claude --print "read $canary"` (capture the call ID + tool result)
# 3. Probe tool_cache.sqlite for source_agent='claude' AND canonical_input LIKE '%canary%'
# 4. Re-invoke; assert hit_count incremented for that row
# 5. Cleanup canary + cache row
```

Estimated effort: ~1 hour. Mirrors the existing Codex canary's clean-up-after-itself discipline.
