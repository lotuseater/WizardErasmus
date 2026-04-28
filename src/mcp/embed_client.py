"""Client for the warm embedding daemon (`embed_service.py`).

Designed for use inside hot hooks: tries to connect, returns None on any
failure (no daemon, stale discovery file, network error, slow daemon)
so the caller can fall back to non-embedding heuristics. NEVER raises.

Optional auto-spawn: pass `auto_spawn=True` to `embed_query` to detach
a fresh daemon if one isn't running. Spawn is fire-and-forget — the
current call still returns None, but a *subsequent* call (within
seconds for a warm cache, ~10-30s for a cold model load) will succeed.

API:
    embed_query(text, *, timeout=0.5, auto_spawn=True) -> bytes | None
    is_alive() -> dict | None        # ping result, or None
    ensure_started() -> bool         # spawn if missing; True if (now) running
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import sys
import time
from pathlib import Path

DISCOVERY_PATH = Path.home() / ".claude" / "cache" / "wizard_embed_service.json"
DEFAULT_TIMEOUT = 0.5  # seconds for connect + roundtrip

_HERE = Path(__file__).resolve().parent


def _read_discovery() -> dict | None:
    try:
        with DISCOVERY_PATH.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _send_request(host: str, port: int, payload: dict, timeout: float) -> dict | None:
    """Open a fresh connection, send one length-prefixed JSON frame,
    read the response frame, return the parsed dict or None on any error."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            sock.sendall(struct.pack("!I", len(data)) + data)
            header = sock.recv(4)
            if not header or len(header) < 4:
                return None
            (length,) = struct.unpack("!I", header)
            if length <= 0 or length > 32 * 1024 * 1024:
                return None
            buf = bytearray()
            while len(buf) < length:
                chunk = sock.recv(min(65536, length - len(buf)))
                if not chunk:
                    return None
                buf.extend(chunk)
            return json.loads(buf.decode("utf-8", errors="replace"))
    except Exception:
        return None


def is_alive(timeout: float = 0.3) -> dict | None:
    """Return the daemon's ping payload, or None if unreachable."""
    info = _read_discovery()
    if not info:
        return None
    host = info.get("host") or "127.0.0.1"
    port = int(info.get("port") or 0)
    if not port:
        return None
    return _send_request(host, port, {"action": "ping"}, timeout=timeout)


def ensure_started(*, force: bool = False) -> bool:
    """Spawn a detached daemon if not already running. Returns True iff
    the discovery file points at a *responsive* daemon AT CALL RETURN.

    Cheap path: if the existing daemon answers ping, do nothing. Else,
    detach-spawn and (briefly) poll for responsiveness so the next caller
    has a meaningful chance of finding it. The first call after a cold
    spawn will likely still need to fall back, but we eat the latency
    once instead of every hook firing in parallel.
    """
    if not force:
        existing = is_alive(timeout=0.3)
        if existing:
            return True
    # Stale discovery file or daemon missing — clean up and respawn.
    try:
        DISCOVERY_PATH.unlink()
    except OSError:
        pass
    try:
        from embed_service import detach_and_serve  # type: ignore
    except Exception:
        sys.path.insert(0, str(_HERE))
        try:
            from embed_service import detach_and_serve  # type: ignore
        except Exception:
            return False
    pid = detach_and_serve(port=0)
    if not pid:
        return False
    # Brief poll: 5s total, every 250ms. We don't block longer because the
    # cold model load can take 30s and that's beyond any sane hook budget.
    for _ in range(20):
        time.sleep(0.25)
        if is_alive(timeout=0.2):
            return True
    return False


def embed_query(text: str,
                *, timeout: float = DEFAULT_TIMEOUT,
                auto_spawn: bool = True) -> bytes | None:
    """Embed `text` via the warm daemon. Returns the float32 vector as
    raw bytes (length 384*4 = 1536) or None on any failure.

    `auto_spawn=True` means: if the daemon isn't running, kick off a
    detached spawn and return None for THIS call. The next call, after
    the daemon is warm, will succeed.
    """
    if not text or not text.strip():
        return None
    info = _read_discovery()
    if info:
        host = info.get("host") or "127.0.0.1"
        port = int(info.get("port") or 0)
        if port:
            resp = _send_request(host, port, {"action": "embed", "text": text},
                                 timeout=timeout)
            if resp and isinstance(resp.get("vec_b64"), str):
                try:
                    return base64.b64decode(resp["vec_b64"])
                except Exception:
                    return None
    # Daemon not reachable. Optionally kick off a spawn for next time.
    if auto_spawn:
        try:
            ensure_started()
        except Exception:
            pass
    return None


def _cli(argv: list[str]) -> int:
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ping")
    e = sub.add_parser("embed")
    e.add_argument("text")
    sub.add_parser("ensure-started")
    sub.add_parser("shutdown")
    args = p.parse_args(argv)

    if args.cmd == "ping":
        info = is_alive()
        print(json.dumps(info or {"alive": False}, indent=2))
        return 0 if info else 1
    if args.cmd == "embed":
        vec = embed_query(args.text, auto_spawn=False)
        if vec is None:
            print("(no embedding — daemon not running?)", file=sys.stderr)
            return 1
        print(f"got {len(vec)} bytes ({len(vec)//4}-dim float32)")
        return 0
    if args.cmd == "ensure-started":
        ok = ensure_started()
        print("running" if ok else "spawn failed / model load slow")
        return 0 if ok else 1
    if args.cmd == "shutdown":
        info = _read_discovery()
        if not info:
            print("no daemon running")
            return 0
        resp = _send_request(info["host"], int(info["port"]),
                             {"action": "shutdown"}, timeout=2.0)
        print(json.dumps(resp or {"ok": False}))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
