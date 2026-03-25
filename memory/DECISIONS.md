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
