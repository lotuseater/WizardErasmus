#!/usr/bin/env python3
"""Minimal MCP server for testing Claude Code connection."""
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
    headers = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            log("EOF on stdin")
            sys.exit(0)
        line = line.decode("utf-8").strip()
        log(f"Header line: {repr(line)}")
        if not line:
            break
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()

    content_length = int(headers.get("content-length", 0))
    if content_length == 0:
        return {}
    body = sys.stdin.buffer.read(content_length)
    log(f"Body: {body[:200]}")
    return json.loads(body.decode("utf-8"))

def write_message(msg):
    body = json.dumps(msg).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("utf-8")
    sys.stdout.buffer.write(header + body)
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
