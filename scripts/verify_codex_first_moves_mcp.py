#!/usr/bin/env python3
"""Verify the Codex `wizard-codex` MCP registration and first_moves tool path.

The canary checks the same path a fresh Codex session depends on:

1. `codex mcp get wizard-codex --json` reports a configured stdio server.
2. The bridge starts and returns `first_moves_*` from `tools/list`.
3. `first_moves_predict` succeeds for a real project root and prompt.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BRIDGE = REPO_ROOT / "src" / "mcp" / "codex_bridge_server.py"
DEFAULT_BINARY = REPO_ROOT / "build" / "wizard_erasmus.exe"
DEFAULT_CONFIG = Path.home() / ".codex" / "wizard-team-app-rollout.yaml"
DEFAULT_TRACE = Path.home() / ".codex" / "wizard-codex-tool-trace.jsonl"
REQUIRED_TOOLS = {
    "first_moves_predict",
    "first_moves_logic_advice",
    "first_moves_stats",
}


class CanaryError(RuntimeError):
    pass


def _run(command: list[str], *, cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    command = _portable_command(command)
    return subprocess.run(
        command,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _portable_command(command: list[str]) -> list[str]:
    if not command:
        return command
    executable = command[0]
    resolved = shutil.which(executable) or executable
    suffix = Path(resolved).suffix.lower()
    if os.name == "nt" and suffix == ".ps1":
        return [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            resolved,
            *command[1:],
        ]
    if os.name == "nt" and suffix in {".cmd", ".bat"}:
        return ["cmd", "/d", "/c", resolved, *command[1:]]
    return [resolved, *command[1:]]


def _load_codex_registration(codex_cli: str, cwd: Path) -> dict[str, Any] | None:
    proc = _run([codex_cli, "mcp", "get", "wizard-codex", "--json"], cwd=cwd)
    if proc.returncode != 0:
        return None
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise CanaryError(f"Codex returned invalid JSON for wizard-codex: {exc}") from exc
    if not isinstance(payload, dict):
        raise CanaryError("Codex returned a non-object wizard-codex registration")
    return payload


def _env_from_registration(registration: dict[str, Any] | None, args: argparse.Namespace) -> dict[str, str]:
    env = os.environ.copy()
    transport = (registration or {}).get("transport") or {}
    for key, value in (transport.get("env") or {}).items():
        if isinstance(key, str) and isinstance(value, str):
            env[key] = value

    env.setdefault("WIZARD_CODEX_BINARY", str(args.binary))
    env.setdefault("WIZARD_CODEX_CONFIG", str(args.config))
    env.setdefault("WIZARD_CODEX_TOOL_TRACE", str(args.trace))
    env.setdefault(
        "WIZARD_CODEX_ALLOWED_TOOLS",
        ",".join(
            [
                "kb_status",
                "search_symbols",
                "smart_context",
                "recall_lessons",
                "get_project_notes",
                "recall_procedure",
                "cognitive_pulse",
                "prepare_context",
                "error_diagnosis",
                "tool_usage_stats",
                "project_detect",
                "codex_history_report",
                "memory_hygiene_report",
                "cache_hotspots",
                "cache_stats",
                "first_moves_predict",
                "first_moves_logic_advice",
                "first_moves_stats",
            ]
        ),
    )
    return env


def _json_rpc_messages(project_root: Path, prompt: str) -> str:
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "codex-first-moves-canary", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "first_moves_predict",
                "arguments": {
                    "project_root": str(project_root),
                    "prompt": prompt,
                },
            },
        },
    ]
    return "\n".join(json.dumps(message) for message in messages) + "\n"


def _run_bridge_canary(bridge: Path, env: dict[str, str], project_root: Path, prompt: str) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, str(bridge)],
        input=_json_rpc_messages(project_root, prompt),
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if proc.returncode != 0:
        raise CanaryError(f"Bridge exited {proc.returncode}: {proc.stderr[-1200:]}")

    responses: dict[int, dict[str, Any]] = {}
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        try:
            response = json.loads(line)
        except json.JSONDecodeError as exc:
            raise CanaryError(f"Bridge returned invalid JSON line: {line[:200]}") from exc
        if isinstance(response.get("id"), int):
            responses[response["id"]] = response

    tools_response = responses.get(2, {})
    tools = tools_response.get("result", {}).get("tools", [])
    names = {tool.get("name") for tool in tools if isinstance(tool, dict)}
    missing = sorted(REQUIRED_TOOLS - names)
    if missing:
        raise CanaryError(f"Bridge tools/list is missing required tools: {', '.join(missing)}")

    call_response = responses.get(3, {})
    call_result = call_response.get("result", {})
    if call_result.get("isError"):
        raise CanaryError(f"first_moves_predict returned an MCP error: {call_result}")
    content = call_result.get("content") or []
    text = content[0].get("text", "") if content and isinstance(content[0], dict) else ""
    try:
        prediction = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CanaryError(f"first_moves_predict returned invalid JSON text: {text[:200]}") from exc
    moves = prediction.get("moves")
    if not isinstance(moves, list) or not moves:
        raise CanaryError("first_moves_predict returned no moves")

    return {
        "tool_count": len(names),
        "required_tools": sorted(REQUIRED_TOOLS),
        "intent": prediction.get("intent"),
        "confidence": prediction.get("confidence"),
        "top_moves": moves[:5],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--codex-cli", default="codex")
    parser.add_argument("--bridge", default=DEFAULT_BRIDGE, type=Path)
    parser.add_argument("--binary", default=DEFAULT_BINARY, type=Path)
    parser.add_argument("--config", default=DEFAULT_CONFIG, type=Path)
    parser.add_argument("--trace", default=DEFAULT_TRACE, type=Path)
    parser.add_argument("--allow-missing-registration", action="store_true")
    args = parser.parse_args(argv)

    if not args.project_root.exists():
        raise CanaryError(f"Project root does not exist: {args.project_root}")
    if not args.bridge.exists():
        raise CanaryError(f"Bridge script does not exist: {args.bridge}")
    if not args.binary.exists():
        raise CanaryError(f"Wizard binary does not exist: {args.binary}")
    if not args.config.exists():
        raise CanaryError(f"Rollout config does not exist: {args.config}")

    registration = _load_codex_registration(args.codex_cli, args.project_root)
    if registration is None and not args.allow_missing_registration:
        raise CanaryError("Codex has no global MCP server named wizard-codex")

    env = _env_from_registration(registration, args)
    summary = _run_bridge_canary(args.bridge, env, args.project_root, args.prompt)
    summary["codex_registration"] = "present" if registration is not None else "missing_allowed"
    summary["project_root"] = str(args.project_root)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CanaryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
