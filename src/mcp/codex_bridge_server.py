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
import time
from pathlib import Path
from typing import Any

from wizard_binary import REPO_ROOT, default_binary_candidates, resolve_binary_path, resolve_config_path

_tool_cache: list[dict[str, Any]] | None = None
_build_attempted_for: set[str] = set()
_MANDATORY_CODEX_TOOLS = {
    "first_moves_predict",
    "first_moves_stats",
    "first_moves_logic_advice",
}

# Codex tool-cache bridge (mirror of Claude's PreTool/PostTool hooks).
# The bridge lives under hooks/ and is safe to import — it fails open if the
# tool_cache module itself is unavailable.
try:
    _HOOKS_DIR = Path(__file__).resolve().parent / "hooks"
    if str(_HOOKS_DIR) not in sys.path:
        sys.path.insert(0, str(_HOOKS_DIR))
    import codex_cache_bridge  # type: ignore
except Exception:  # pragma: no cover — bridge is best-effort
    codex_cache_bridge = None


def _binary_path():
    return resolve_binary_path("WIZARD_CODEX_BINARY", REPO_ROOT)


def _config_path():
    return resolve_config_path("WIZARD_CODEX_CONFIG", REPO_ROOT)


def _allowed_tools() -> set[str] | None:
    raw = os.environ.get("WIZARD_CODEX_ALLOWED_TOOLS", "").strip()
    if not raw:
        return None
    allowed = {tool.strip() for tool in raw.split(",") if tool.strip()}
    allowed.update(_MANDATORY_CODEX_TOOLS)
    return allowed or None


def _tool_trace_path() -> Path | None:
    raw = os.environ.get("WIZARD_CODEX_TOOL_TRACE", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _append_tool_trace(*, tool_name: str, arguments: dict[str, Any], success: bool, summary: str, source: str):
    path = _tool_trace_path()
    if path is None:
        return
    event = {
        "timestamp": time.time(),
        "tool_name": tool_name,
        "arguments": arguments,
        "is_error": not success,
        "summary": summary,
        "source": source,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _filter_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    allowed = _allowed_tools()
    if allowed is None:
        return tools
    return [tool for tool in tools if tool.get("name", "") in allowed]


def _tool_is_allowed(tool_name: str) -> bool:
    allowed = _allowed_tools()
    return allowed is None or tool_name in allowed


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
        binary_key = str(binary.resolve(strict=False))
        if binary_key not in _build_attempted_for:
            _build_attempted_for.add(binary_key)
            build_error = _attempt_build_for_binary(binary)
            if build_error is None and binary.exists():
                pass
            elif build_error:
                raise FileNotFoundError(f"Wizard binary not found: {binary}. Auto-build failed: {build_error}")
        if not binary.exists():
            raise FileNotFoundError(f"Wizard binary not found: {binary}")

    command = [str(binary), "--config", str(_config_path()), *args]
    proc = subprocess.run(
        command,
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


def _candidate_build_dirs(binary: Path) -> list[Path]:
    candidates: list[Path] = []
    seeded = [binary, *default_binary_candidates(REPO_ROOT)]
    seeded.extend(sorted(REPO_ROOT.glob("build*")))
    for candidate in seeded:
        build_dir = candidate.parent
        if candidate.is_dir():
            build_dir = candidate
        if build_dir in candidates:
            continue
        if build_dir.name.startswith("build") or (build_dir / "CMakeCache.txt").exists() or (build_dir / "CMakeFiles").exists():
            candidates.append(build_dir)
    return candidates


def _maybe_configure_default_build(binary: Path) -> str | None:
    build_dir = binary.parent
    cache_file = build_dir / "CMakeCache.txt"
    generator_markers = [
        build_dir / "build.ninja",
        build_dir / "Makefile",
        *build_dir.glob("*.sln"),
    ]
    if build_dir.name != "build":
        return None
    if build_dir.exists() and cache_file.exists() and any(marker.exists() for marker in generator_markers):
        return None
    proc = subprocess.run(
        ["cmake", "--preset", "default"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=1200,
        check=False,
    )
    if proc.returncode == 0:
        return None
    stderr = proc.stderr.strip()
    stdout = proc.stdout.strip()
    return (stderr or stdout or f"cmake --preset default returned {proc.returncode}")[:400]


def _attempt_build_for_binary(binary: Path) -> str | None:
    errors: list[str] = []
    configure_error = _maybe_configure_default_build(binary)
    if configure_error:
        errors.append(f"configure default preset: {configure_error}")
    for build_dir in _candidate_build_dirs(binary):
        if not build_dir.exists():
            errors.append(f"{build_dir}: build directory missing")
            continue
        proc = subprocess.run(
            ["cmake", "--build", str(build_dir)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=1200,
            check=False,
        )
        if proc.returncode == 0 and binary.exists():
            return None
        stderr = proc.stderr.strip()
        stdout = proc.stdout.strip()
        details = stderr or stdout or f"cmake --build returned {proc.returncode}"
        errors.append(f"{build_dir}: {details[:400]}")
        if binary.exists():
            return None
    return "; ".join(errors) if errors else "no eligible build directories found"


def _normalize_input_schema(schema: Any) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}

    normalized = dict(schema)
    if normalized.get("type") == "object" and normalized.get("properties") is None:
        normalized["properties"] = {}
    return normalized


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
            "inputSchema": _normalize_input_schema(tool.get("input_schema", {})),
        })
    _tool_cache = _filter_tools(tool_list)
    return _tool_cache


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
    if not _tool_is_allowed(tool_name):
        _respond(request_id, {
            "content": [{
                "type": "text",
                "text": json.dumps({
                    "error": "tool_not_enabled_for_rollout_step",
                    "tool": tool_name,
                }),
            }],
            "isError": True,
        })
        return

    # PreTool: short-circuit on cache hit. The bridge returns None on miss or
    # non-cacheable tools; we then fall through to the binary call. A None
    # bridge module (import failure) disables caching but never blocks.
    cache_event = {"tool_name": tool_name, "arguments": arguments}
    if codex_cache_bridge is not None:
        hit = codex_cache_bridge.pretool_lookup(cache_event)
        if hit is not None:
            # Strip bridge-internal diagnostic fields before responding — they
            # would otherwise leak into Codex's reply envelope.
            response = {
                k: v for k, v in hit.items() if not k.startswith("_")
            }
            content = response.get("content", [])
            summary = ""
            if isinstance(content, list) and content:
                first = content[0]
                if isinstance(first, dict):
                    summary = str(first.get("text", ""))[:200]
            _append_tool_trace(
                tool_name=tool_name,
                arguments=arguments if isinstance(arguments, dict) else {},
                success=not bool(response.get("isError", False)),
                summary=summary,
                source="cache_hit",
            )
            _respond(request_id, response)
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
    response_text = json.dumps(text_payload)
    success = payload.get("success", True)
    _append_tool_trace(
        tool_name=tool_name,
        arguments=arguments if isinstance(arguments, dict) else {},
        success=bool(success),
        summary=response_text[:200],
        source="binary",
    )
    _respond(request_id, {
        "content": [{"type": "text", "text": response_text}],
        "isError": not success,
    })

    # PostTool: record the result so the next identical call hits. Gated on
    # `success` so error responses never contaminate the cache.
    if codex_cache_bridge is not None:
        try:
            codex_cache_bridge.posttool_store(
                cache_event, output=response_text, success=bool(success),
            )
        except Exception:
            pass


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
            elif method == "notifications/initialized":
                continue
            elif method == "tools/list":
                _handle_tools_list(request_id)
            elif method == "tools/call":
                _handle_tools_call(request_id, params)
            elif method == "ping":
                _respond(request_id, {})
            elif request_id is not None:
                _respond_error(request_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            _respond_error(request_id, -32000, str(exc))


if __name__ == "__main__":
    main()
