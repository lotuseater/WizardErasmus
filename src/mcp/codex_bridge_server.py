#!/usr/bin/env python3
"""
Minimal Codex-facing MCP bridge.

The bridge does not duplicate tool schemas. It discovers them from the governed
Wizard binary via `--list-tools --tool-profile codex` and executes tools via
`--tool ... --json-output`, so every exposed tool still passes through the C++
governor and registry path.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BINARY = REPO_ROOT / "build" / "wizard_erasmus.exe"

_tool_cache: list[dict[str, Any]] | None = None


def _binary_path() -> Path:
    return Path(os.environ.get("WIZARD_CODEX_BINARY", str(DEFAULT_BINARY)))


def _read_message() -> dict[str, Any]:
    first_line = sys.stdin.buffer.readline()
    if not first_line:
        raise EOFError
    first = first_line.decode("utf-8").strip()
    if not first:
        return {}
    if first.startswith("{"):
        return json.loads(first)

    headers = {}
    if ":" in first:
        key, value = first.split(":", 1)
        headers[key.strip().lower()] = value.strip()

    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            raise EOFError
        decoded = line.decode("utf-8").strip()
        if not decoded:
            break
        if ":" in decoded:
            key, value = decoded.split(":", 1)
            headers[key.strip().lower()] = value.strip()

    body = sys.stdin.buffer.read(int(headers.get("content-length", "0")))
    return json.loads(body.decode("utf-8")) if body else {}


def _write_message(message: dict[str, Any]):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def _respond(request_id: Any, result: dict[str, Any]):
    _write_message({"jsonrpc": "2.0", "id": request_id, "result": result})


def _respond_error(request_id: Any, code: int, message: str):
    _write_message({
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    })


def _run_binary(args: list[str]) -> dict[str, Any]:
    binary = _binary_path()
    if not binary.exists():
        raise FileNotFoundError(f"Wizard binary not found: {binary}")

    proc = subprocess.run(
        [str(binary), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    payload = json.loads(proc.stdout or "{}")
    if proc.returncode != 0 or not payload.get("success", False):
        message = payload.get("error") or proc.stderr.strip() or proc.stdout.strip()
        raise RuntimeError(message or f"Command failed: {' '.join(args)}")
    return payload


def _load_tools() -> list[dict[str, Any]]:
    global _tool_cache
    if _tool_cache is not None:
        return _tool_cache

    payload = _run_binary(["--list-tools", "--tool-profile", "codex"])
    raw_tools = payload.get("tools", [])
    tool_list = []
    for tool in raw_tools:
        tool_list.append({
            "name": tool.get("name", ""),
            "description": tool.get("description", ""),
            "inputSchema": tool.get("input_schema", {}),
        })
    _tool_cache = tool_list
    return tool_list


def _handle_initialize(request_id: Any):
    _respond(request_id, {
        "protocolVersion": "2024-11-05",
        "capabilities": {"tools": {}},
        "serverInfo": {"name": "wizard-codex-bridge", "version": "1.0.0"},
    })


def _handle_tools_list(request_id: Any):
    _respond(request_id, {"tools": _load_tools()})


def _handle_tools_call(request_id: Any, params: dict[str, Any]):
    tool_name = params.get("name", "")
    arguments = params.get("arguments", {})
    if not tool_name:
        _respond(request_id, {"content": [{"type": "text", "text": "{\"error\":\"tool name required\"}"}], "isError": True})
        return

    payload = _run_binary([
        "--tool", tool_name,
        "--input", json.dumps(arguments),
        "--json-output",
    ])

    structured = payload.get("structured_data")
    text_payload = structured if structured not in (None, {}) else {
        "content": payload.get("content", ""),
        "success": payload.get("success", True),
    }
    _respond(request_id, {
        "content": [{"type": "text", "text": json.dumps(text_payload)}],
        "isError": not payload.get("success", True),
    })


def main():
    while True:
        try:
            message = _read_message()
        except EOFError:
            break
        except Exception as exc:
            _write_message({"jsonrpc": "2.0", "error": {"code": -32700, "message": str(exc)}})
            continue

        if not message:
            continue

        request_id = message.get("id")
        method = message.get("method")
        params = message.get("params", {})

        try:
            if method == "initialize":
                _handle_initialize(request_id)
            elif method == "tools/list":
                _handle_tools_list(request_id)
            elif method == "tools/call":
                _handle_tools_call(request_id, params)
            elif method == "ping":
                _respond(request_id, {})
            else:
                _respond_error(request_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            _respond_error(request_id, -32000, str(exc))


if __name__ == "__main__":
    main()
