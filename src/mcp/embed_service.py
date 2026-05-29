#!/usr/bin/env python3
"""Warm sentence-transformers embedding daemon.

Holds the `all-MiniLM-L6-v2` model in memory and serves `embed` requests
over a localhost TCP socket. Hooks (first_moves_hook in particular) need
embedding-NN at hot-path latency — paying the 5-30s cold model load on
every PreToolUse call is unworkable, so this daemon runs once per
boot/session and amortizes the cost.

Protocol (one request per connection, JSON over a length-prefixed
frame):

    request:  {"action": "embed", "text": "<utf8>"}
    response: {"vec_b64": "<base64 of float32 little-endian>",
               "dim": 384, "ms": 1.2}

    request:  {"action": "ping"}
    response: {"pong": true, "uptime_s": 12.3, "served": 42}

    request:  {"action": "shutdown"}        (only honoured from the same user)
    response: {"shutting_down": true}

The daemon binds to 127.0.0.1 on a kernel-assigned port and writes the
port + PID + start time to `~/.claude/cache/wizard_embed_service.json`
so clients can find it. After IDLE_SHUTDOWN_SECONDS without serving a
request, it exits cleanly.

Run directly:
    python -m wizard_mcp.embed_service        # foreground, prints status
    python embed_service.py                   # foreground

Spawn detached (typical use):
    python embed_service.py --detach          # backgrounds itself

Fail-fast: if sentence-transformers can't be loaded, the daemon exits
with code 2 so a probing parent can give up immediately.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import socketserver
import struct
import sys
import threading
import time
from pathlib import Path

DISCOVERY_PATH = Path.home() / ".claude" / "cache" / "wizard_embed_service.json"
LOCK_PATH = DISCOVERY_PATH.with_suffix(".lock")  # cold-start spawn lock
BOOT_LOCK_TTL = 90                       # seconds; reclaim a stale boot lock after this
IDLE_SHUTDOWN_SECONDS = 30 * 60          # exit after 30 min of inactivity
MAX_TEXT_BYTES = 64 * 1024                # one prompt won't exceed this

# Locked-down to 127.0.0.1 to avoid LAN exposure.
LISTEN_HOST = "127.0.0.1"

_started_at = time.time()
_last_serve_at = time.time()
_served = 0
_lock = threading.Lock()
_model = None   # populated by _load_model


def _load_model():
    """Load sentence-transformers. Returns the model or raises."""
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    # Make sure WIZARD_HOOK is unset — that flag exists to suppress model
    # loading in subprocess hooks; we are explicitly the model holder.
    os.environ.pop("WIZARD_HOOK", None)
    import contextlib, io
    from sentence_transformers import SentenceTransformer
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        m = SentenceTransformer("all-MiniLM-L6-v2")
        # Tiny encode so the tokenizer is also primed.
        m.encode("warmup", normalize_embeddings=True)
    return m


def _embed(text: str) -> tuple[bytes, int, float]:
    """Encode `text` and return (raw_bytes, dim, elapsed_ms)."""
    started = time.time()
    vec = _model.encode(text, normalize_embeddings=True)
    import numpy as np
    arr = vec.astype(np.float32)
    elapsed_ms = (time.time() - started) * 1000.0
    return arr.tobytes(), int(arr.shape[0]), elapsed_ms


def _read_frame(sock: socket.socket) -> dict | None:
    """Read a length-prefixed JSON frame; returns None on EOF / short read."""
    header = sock.recv(4)
    if not header or len(header) < 4:
        return None
    (length,) = struct.unpack("!I", header)
    if length <= 0 or length > 8 * 1024 * 1024:
        return None
    buf = bytearray()
    while len(buf) < length:
        chunk = sock.recv(min(65536, length - len(buf)))
        if not chunk:
            return None
        buf.extend(chunk)
    try:
        return json.loads(buf.decode("utf-8", errors="replace"))
    except Exception:
        return None


def _write_frame(sock: socket.socket, payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sock.sendall(struct.pack("!I", len(data)) + data)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        global _last_serve_at, _served
        sock: socket.socket = self.request
        sock.settimeout(5.0)
        req = _read_frame(sock)
        if req is None or not isinstance(req, dict):
            return
        action = req.get("action") or ""
        if action == "ping":
            _write_frame(sock, {
                "pong": True,
                "uptime_s": round(time.time() - _started_at, 1),
                "served": _served,
                "idle_s": round(time.time() - _last_serve_at, 1),
            })
            return
        if action == "shutdown":
            _write_frame(sock, {"shutting_down": True})
            threading.Thread(target=lambda: (time.sleep(0.05), os._exit(0)),
                             daemon=True).start()
            return
        if action == "embed":
            text = (req.get("text") or "")[:MAX_TEXT_BYTES]
            if not text:
                _write_frame(sock, {"error": "empty_text"})
                return
            try:
                vec_bytes, dim, ms = _embed(text)
            except Exception as exc:
                _write_frame(sock, {"error": f"embed_failed: {exc!r}"})
                return
            _write_frame(sock, {
                "vec_b64": base64.b64encode(vec_bytes).decode("ascii"),
                "dim": dim,
                "ms": round(ms, 3),
            })
            with _lock:
                _last_serve_at = time.time()
                _served += 1
            return
        _write_frame(sock, {"error": f"unknown_action: {action}"})


class _ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def _publish_discovery(port: int) -> None:
    """Atomically write port + PID + start_at to the discovery file."""
    DISCOVERY_PATH.parent.mkdir(parents=True, exist_ok=True)
    info = {
        "host": LISTEN_HOST,
        "port": port,
        "pid": os.getpid(),
        "started_at": int(_started_at),
        "model": "all-MiniLM-L6-v2",
        "embedding_dim": 384,
    }
    tmp = DISCOVERY_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(info, fh)
    os.replace(tmp, DISCOVERY_PATH)


def _retract_discovery() -> None:
    try:
        DISCOVERY_PATH.unlink()
    except OSError:
        pass


def _try_signal_wait(topic: str, since: int, wait_seconds: float) -> tuple[int, bool]:
    """Best-effort wait on a wizard pwsh signal topic.

    Returns ``(new_since, woken_early)``. Falls back silently to plain
    sleep when no wizard pwsh control pipe is reachable. Lets external
    callers wake the idle watchdog by publishing to the topic — useful
    for "I just submitted an embed request, hold off on shutdown" or
    "tear it down now" patterns.
    """
    try:
        from ai_wrappers.wizard_pwsh_client import WizardPwshClient
    except Exception:
        time.sleep(wait_seconds)
        return since, False
    try:
        client = WizardPwshClient()  # auto-reads WIZARD_PWSH_CONTROL_PIPE
    except Exception:
        time.sleep(wait_seconds)
        return since, False
    deadline = time.time() + wait_seconds
    poll = 5.0
    while time.time() < deadline:
        chunk = min(poll, max(0.0, deadline - time.time()))
        time.sleep(chunk)
        try:
            resp = client.read_signal(topic, since=since)
        except Exception:
            continue
        if not isinstance(resp, dict):
            continue
        events = resp.get("events") if isinstance(resp.get("events"), list) else []
        if events:
            last = events[-1]
            if isinstance(last, dict):
                try:
                    since = int(last.get("seq", since) or since)
                except (TypeError, ValueError):
                    pass
            return since, True
    return since, False


_IDLE_WATCHDOG_TOPIC = "wizard.embed.activity"


def _idle_watchdog(server: _ThreadedServer) -> None:
    """Periodically check idle time; tear down the server when over the
    threshold. Runs in a daemon thread so process exit is clean.

    Listens for `wizard.embed.activity` signals on the parent wizard
    pwsh's pipe (when present) so external callers can poke the
    watchdog without waiting the full 60s sleep. Falls back to plain
    sleep when no pipe is reachable.
    """
    last_seq = 0
    while True:
        last_seq, _woken = _try_signal_wait(_IDLE_WATCHDOG_TOPIC, last_seq, 60.0)
        idle = time.time() - _last_serve_at
        if idle >= IDLE_SHUTDOWN_SECONDS:
            try:
                server.shutdown()
            except Exception:
                pass
            return


def serve(port: int = 0) -> None:
    """Bind, publish discovery, serve forever (or until idle shutdown)."""
    server = _ThreadedServer((LISTEN_HOST, port), _Handler)
    bound_port = server.server_address[1]
    _publish_discovery(bound_port)
    try:
        LOCK_PATH.unlink()  # release the cold-start spawn lock; we're now discoverable
    except OSError:
        pass
    print(f"wizard_embed_service listening on {LISTEN_HOST}:{bound_port} "
          f"(pid={os.getpid()})", file=sys.stderr, flush=True)
    threading.Thread(target=_idle_watchdog, args=(server,),
                     daemon=True, name="idle-watchdog").start()
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        _retract_discovery()


def _ping_existing(timeout: float = 0.3) -> int:
    """Return a live daemon's PID from the discovery file, or 0.

    Used to make detach_and_serve idempotent so per-session warmers
    (e.g. session_start_hook) don't accumulate orphaned daemons — each
    holds the MiniLM model and can grow to ~150-540 MB."""
    try:
        with DISCOVERY_PATH.open("r", encoding="utf-8") as fh:
            info = json.load(fh)
    except Exception:
        return 0
    host = info.get("host") or LISTEN_HOST
    port = int(info.get("port") or 0)
    pid = int(info.get("pid") or 0)
    if not port:
        return 0
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            data = json.dumps({"action": "ping"}).encode("utf-8")
            sock.sendall(struct.pack("!I", len(data)) + data)
            header = sock.recv(4)
            if not header or len(header) < 4:
                return 0
            (length,) = struct.unpack("!I", header)
            buf = bytearray()
            while len(buf) < length:
                chunk = sock.recv(min(65536, length - len(buf)))
                if not chunk:
                    return 0
                buf.extend(chunk)
            resp = json.loads(buf.decode("utf-8", errors="replace"))
            if isinstance(resp, dict) and resp.get("pong"):
                return pid or -1
    except Exception:
        return 0
    return 0


def detach_and_serve(port: int = 0) -> int:
    """Spawn a fully detached child running serve(). Returns the child PID
    on success, 0 on failure. Parent process returns immediately.

    Idempotent: if a live daemon is already published in the discovery
    file (responds to ping), return its PID WITHOUT spawning a second
    one. This stops per-session warmers from piling up orphaned daemons."""
    existing = _ping_existing()
    if existing:
        return existing
    # Cold-start race guard: serialize concurrent boots (many sessions opening
    # at once) so only ONE daemon loads the model. Held until the child
    # publishes discovery (released in serve()); a stale lock is reclaimed
    # after BOOT_LOCK_TTL.
    try:
        _fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            _age = time.time() - LOCK_PATH.stat().st_mtime
        except OSError:
            _age = BOOT_LOCK_TTL + 1
        if _age < BOOT_LOCK_TTL:
            return -1  # another process is already booting one; it'll be up shortly
        try:
            LOCK_PATH.unlink()
            _fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except OSError:
            return -1
    try:
        os.write(_fd, str(os.getpid()).encode("ascii"))
    finally:
        os.close(_fd)
    try:
        # On Windows: subprocess.Popen with DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP
        # On Unix: double-fork.
        import subprocess
        cmd = [sys.executable, str(Path(__file__).resolve()), "--port", str(port)]
        creationflags = 0
        if sys.platform == "win32":
            DETACHED_PROCESS = 0x00000008
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            CREATE_NO_WINDOW = 0x08000000
            creationflags = (
                DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
            )
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creationflags,
        )
        return proc.pid
    except Exception:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0,
                        help="bind port (0 = kernel-assigned, default)")
    parser.add_argument("--detach", action="store_true",
                        help="spawn detached and exit immediately")
    args = parser.parse_args(argv)

    if args.detach:
        pid = detach_and_serve(port=args.port)
        if pid > 0:
            print(f"detached (pid={pid})")
            return 0
        print("detach failed", file=sys.stderr)
        return 1

    global _model
    try:
        _model = _load_model()
    except Exception as exc:
        print(f"failed to load embedding model: {exc!r}", file=sys.stderr)
        return 2
    serve(port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
