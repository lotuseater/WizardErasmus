# Engineering Decisions

## 2026-03-25: Language choice
- C++23 for core engine and security governor (compiled, not scriptable)
- Python kept for DAB automation bridge (ctypes/Win32 bindings already proven)
- Security boundary in compiled C++ prevents prompt injection bypass

## 2026-03-25: Security model
- Hard blocks compiled into binary, not configurable
- Every tool call goes through Security Governor before execution
- Categories blocked: mail, social messages, purchases, passwords
- Allowlist model: wizard can only do what's explicitly permitted

## 2026-03-25: Communication
- Single channel (MagicHat) instead of OpenClaw's 27+ channels
- MagicHat Protocol (MHP) over WebSocket/TLS with E2E encryption
- Pre-shared key pairing via QR code

## 2026-03-25: Security enhancements from research
Sources: Microsoft OpenClaw safety blog, OWASP AI Agent Security Cheat Sheet, Northflank sandboxing guide
- Add rate limiting per session (cap tool calls to prevent denial-of-wallet)
- Add credential redaction: scan tool outputs for password/key patterns before returning to Claude
- Add token budget tracking and alerts
- Risk-based action classification: low (reads) -> auto-approve, high (external writes) -> ask user
- Consider microVM isolation for DAB subprocess in future (Firecracker/gVisor)
- MagicHat: Perfect Forward Secrecy already in design via ephemeral DH
- MagicHat: Consider Briar-like LAN/mesh fallback for offline scenarios

## 2026-03-29: Fenrus standing role in agent teams
- Wizard Erasmus and Fenrus are treated as the two directors of each team when the CLI is available
- Wizard keeps the lead voice, about 60%, and remains the primary subtask allocator
- Default behavior is to auto-provision Fenrus on team creation, while preserving graceful fallback when the launcher is missing
- Plan approval is intentionally a short Wizard↔Fenrus exchange with strict round and bullet limits
- Fenrus has explicit authority to challenge weak plans, redirect or stop workers, require stronger verification, or take over a fix and then report the correction back to the worker
- Wizard and Fenrus are expected to audit each other periodically and say directly when one of them is missing a risk or pushing the wrong approach


## 2026-04-16: Codex local-history cache artifact
- Persist Codex-only cache hints to `data/codex_cache_hints.json` as an artifact generated from local `~/.codex/*` histories.
- Normalize command families to reduce cache key drift (`rg` -> `rg -n`, `Get-Content` -> `get-content -path`, `Get-ChildItem` -> `get-childitem`).
- Whitelist only read-only Codex shell patterns for cache reuse; keep pipe/redirection/compound-command blocks as non-cacheable.

## 2026-04-16: Codex cache/memory parity with Claude
- Cache/env resolution is agent-neutral: Codex and Claude both resolve project scope and user-level cache directories without breaking existing Claude defaults.
- Safety policy is unchanged: cache only deterministic read-only outputs; keep dangerous-command exclusions and fail-open hook behavior.
- History import now includes Codex local roots (`~/.codex/sessions`, `~/.codex/archived_sessions`, `~/.codex/history.jsonl`) to mine reusable high-signal memory candidates.
- Importer emits repeated file/tool hints as cache-warming candidates to reduce token/latency on common lookup paths.

## 2026-04-24: Prefer UIA text over OCR for Codex terminal sessions
- For live Codex sessions hosted in Windows Terminal, DAB should prefer the terminal's UIA-exposed visible buffer text over OCR when reading screen content.
- OCR remains the fallback path for windows that do not expose a stable readable text surface.
- This decision is specifically intended to make loop supervision and menu detection more reliable for plan prompts and permission prompts.

## 2026-04-24: Managed terminal sessions are the preferred bridge contract for wrapper-launched terminals
- Wrapper-launched Codex terminals should register managed session metadata (`session_id`, `window_title`, `hwnd`, capabilities, transport) in the Wizard sidecar area.
- Higher-level terminal control should target those managed sessions first through shared bridge helpers rather than re-resolving random windows each time.
- UIA-first text capture stays the preferred read path; write delivery remains background-first with focused SendInput fallback until a stronger session-owned write channel exists.
- Claude wrapper/hook terminal-control work should extend the same contract and hinting surfaces instead of creating a separate incompatible path.

## 2026-04-24: Wrapper-launched Codex loop should preseed repo trust before live startup
- If the current repo is already intended to be trusted, the loop wrapper should repair or add the matching `[projects.'\\\\?\\...']` entry in `~/.codex/config.toml` before launching the real Codex terminal.
- This avoids hanging no-focus loop runs on the startup directory-trust prompt, which is less reliable to dismiss through terminal-level background key injection than through config repair.
- Live no-focus validation should capture both UIA text snapshots and screenshots from the real launched window.

## 2026-04-24: Keep agent context surfaces small and specialized
- Use short navigation indexes such as `docs/repo_navigation_index.md` and `docs/mcp_navigation_index.md` as the first grounding surface before broad repo exploration.
- Keep `memory/MEMORY.md` limited to durable project facts and `memory/DECISIONS.md` limited to chosen policies or tradeoffs.
- Move transient rollout notes, one-off research, and implementation details into focused docs instead of expanding always-read root guidance or memory files.
