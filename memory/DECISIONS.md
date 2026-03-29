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
