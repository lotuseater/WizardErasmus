#!/usr/bin/env python3
"""Minimal MCP server for testing Claude Code connection.

Uses bare JSON lines protocol (not Content-Length framing),
matching what Claude Code actually sends/receives.
"""
import json
import sys
import os

# Log to file so we can see if Claude Code even launches us
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_debug.log")

def log(msg):
    with open(LOG, "a") as f:
        f.write(f"{msg}\n")
        f.flush()

log("=== MCP server starting ===")
log(f"Python: {sys.executable}")
log(f"Args: {sys.argv}")
log(f"CWD: {os.getcwd()}")

def read_message():
    """Read a JSON-RPC message from stdin as a bare JSON line.
    Also supports Content-Length framing as fallback."""
    line = sys.stdin.buffer.readline()
    if not line:
        log("EOF on stdin")
        sys.exit(0)
    text = line.decode("utf-8").strip()
    log(f"Received: {repr(text[:200])}")
    if not text:
        return {}

    # Try bare JSON first (what Claude Code actually sends)
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

    # Fall back to Content-Length framing
    headers = {}
    if ":" in text and not text.startswith("{"):
        key, value = text.split(":", 1)
        headers[key.strip().lower()] = value.strip()

    while True:
        hdr_line = sys.stdin.buffer.readline()
        if not hdr_line:
            log("EOF on stdin during headers")
            sys.exit(0)
        hdr_text = hdr_line.decode("utf-8").strip()
        if not hdr_text:
            break
        if ":" in hdr_text:
            key, value = hdr_text.split(":", 1)
            headers[key.strip().lower()] = value.strip()

    content_length = int(headers.get("content-length", 0))
    if content_length == 0:
        return {}
    body = sys.stdin.buffer.read(content_length)
    log(f"Body: {body[:200]}")
    return json.loads(body.decode("utf-8"))

def write_message(msg):
    """Write a JSON-RPC message to stdout as a bare JSON line."""
    line = json.dumps(msg) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.buffer.flush()
    log(f"Sent: {json.dumps(msg)[:200]}")

log("Entering main loop")

while True:
    try:
        msg = read_message()
        if not msg:
            continue

        method = msg.get("method", "")
        request_id = msg.get("id")
        log(f"Method: {method}, ID: {request_id}")

        if method == "initialize":
            write_message({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "minimal-test", "version": "0.1.0"}
                }
            })
        elif method == "notifications/initialized":
            log("Got initialized notification")
        elif method == "tools/list":
            write_message({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "tools": [{
                        "name": "test_ping",
                        "description": "Test tool that returns pong",
                        "inputSchema": {"type": "object", "properties": {}}
                    }]
                }
            })
        elif method == "tools/call":
            write_message({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [{"type": "text", "text": "pong!"}]
                }
            })
        elif method == "ping":
            write_message({"jsonrpc": "2.0", "id": request_id, "result": {}})
        else:
            log(f"Unknown method: {method}")
            if request_id is not None:
                write_message({
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Unknown: {method}"}
                })
    except KeyboardInterrupt:
        break
    except Exception as e:
        log(f"ERROR: {e}")
