#!/usr/bin/env python3
"""Verify live Codex/Claude hook commands with synthetic events."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class HookResult:
    config: str
    event: str
    matcher: str
    command: str
    timeout: float
    elapsed_ms: int
    exit_code: int
    status: str
    stdout_bytes: int
    stderr_bytes: int
    detail: str = ""


def _default_configs() -> list[Path]:
    return [
        Path.home() / ".codex" / "hooks.json",
        Path.home() / ".claude" / "settings.json",
    ]


def _event_for(event_name: str, matcher: str) -> dict[str, Any]:
    cwd = str(REPO_ROOT)
    base: dict[str, Any] = {"hook_event_name": event_name, "cwd": cwd}
    if event_name == "UserPromptSubmit":
        return {**base, "prompt": "verify hooks"}
    if event_name == "PreToolUse":
        tool_name = "Bash" if "Bash" in matcher or not matcher else matcher.split("|", 1)[0]
        return {**base, "tool_name": tool_name, "tool_input": {"command": "git status --short"}}
    if event_name == "PostToolUse":
        tool_name = "Edit" if "Edit" in matcher else ("Bash" if "Bash" in matcher or not matcher else matcher.split("|", 1)[0])
        if tool_name in {"Edit", "Write", "MultiEdit"}:
            tool_input: dict[str, Any] = {"file_path": str(REPO_ROOT / "CMakeLists.txt")}
        else:
            tool_input = {"command": "git status --short"}
        return {
            **base,
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_response": {"stdout": "ok", "stderr": "", "exit_code": 0},
        }
    if event_name == "Stop":
        return {**base, "session_id": "verify-hooks", "transcript_path": "", "stop_hook_active": False}
    if event_name == "PreCompact":
        return {**base, "transcript_path": "", "custom_instructions": "verify hooks"}
    if event_name == "SessionStart":
        return {**base, "source": "startup"}
    return base


def iter_hook_commands(config: Path):
    try:
        payload = json.loads(config.read_text(encoding="utf-8"))
    except Exception:
        return
    hooks = payload.get("hooks", {}) if isinstance(payload, dict) else {}
    if not isinstance(hooks, dict):
        return
    for event_name, groups in hooks.items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            matcher = str(group.get("matcher") or "")
            hook_list = group.get("hooks")
            if not isinstance(hook_list, list):
                continue
            for hook in hook_list:
                if isinstance(hook, dict) and hook.get("type") == "command" and isinstance(hook.get("command"), str):
                    yield event_name, matcher, hook


def _command_args(command: str, shell: str | None) -> tuple[list[str] | str, bool]:
    if shell == "powershell":
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command], False
    return command, True


def run_hook(config: Path, event_name: str, matcher: str, hook: dict[str, Any]) -> HookResult:
    command = str(hook["command"])
    timeout = float(hook.get("timeout") or 10)
    payload = json.dumps(_event_for(event_name, matcher))
    args, use_shell = _command_args(command, hook.get("shell"))
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            args,
            input=payload,
            text=True,
            capture_output=True,
            timeout=timeout + 1.0,
            shell=use_shell,
            cwd=str(REPO_ROOT),
            check=False,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        status = "ok" if proc.returncode == 0 and elapsed_ms <= int(timeout * 1000) else "failed"
        return HookResult(
            config=str(config),
            event=event_name,
            matcher=matcher,
            command=command,
            timeout=timeout,
            elapsed_ms=elapsed_ms,
            exit_code=proc.returncode,
            status=status,
            stdout_bytes=len(proc.stdout or ""),
            stderr_bytes=len(proc.stderr or ""),
            detail=(proc.stderr or proc.stdout or "")[:500],
        )
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return HookResult(
            config=str(config),
            event=event_name,
            matcher=matcher,
            command=command,
            timeout=timeout,
            elapsed_ms=elapsed_ms,
            exit_code=124,
            status="timeout",
            stdout_bytes=len(exc.stdout or ""),
            stderr_bytes=len(exc.stderr or ""),
            detail=f"timed out after {timeout}s",
        )


def verify(configs: list[Path]) -> list[HookResult]:
    results: list[HookResult] = []
    for config in configs:
        if not config.exists():
            continue
        for event_name, matcher, hook in iter_hook_commands(config) or []:
            results.append(run_hook(config, event_name, matcher, hook))
    return results


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", default=[], help="Hook config path; repeatable.")
    parser.add_argument("--json", action="store_true", help="Print JSON results.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    configs = [Path(item).expanduser() for item in args.config] if args.config else _default_configs()
    results = verify(configs)
    if args.json:
        print(json.dumps([asdict(result) for result in results], indent=2))
    else:
        for result in results:
            print(
                f"{result.status:7} {result.elapsed_ms:5}ms "
                f"{Path(result.config).name}:{result.event}:{result.matcher or '(any)'}"
            )
            if result.status != "ok" and result.detail:
                print(f"  {result.detail}")
    return 1 if any(result.status != "ok" for result in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
