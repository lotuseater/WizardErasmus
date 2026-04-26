#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENARIO = REPO_ROOT / "prompts" / "token_benchmark_repo_triage.md"
DEFAULT_ARTIFACT_DIR = REPO_ROOT / "artifacts" / "token_benchmarks"
COMMAND_POLICY_FRAGMENTS = (
    "rejected: blocked by policy",
)
STOP_HOOK_FRAGMENTS = (
    "hook block",
    "stop blocked",
    "wizard-codex] hook block",
)
PERMISSION_MODES = {"full_permissions", "guarded"}
CONTENT_SCOPES = {"narrow_engineering", "wide"}


def _build_windows_command(command: str) -> list[str]:
    parts = shlex.split(command, posix=False)
    if not parts:
        raise ValueError("empty command")
    resolved = shutil.which(parts[0]) or parts[0]
    if resolved.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/d", "/c", resolved, *parts[1:]]
    return [resolved, *parts[1:]]


def _git_metadata(repo_root: Path) -> dict[str, Any]:
    sha = ""
    dirty = False
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode == 0:
        sha = completed.stdout.strip()
    status = subprocess.run(
        ["git", "status", "--short"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if status.returncode == 0 and status.stdout.strip():
        dirty = True
    return {"git_sha": sha, "dirty_tree": dirty}


def parse_jsonl_events(stdout_text: str) -> tuple[str, str, dict[str, Any] | None]:
    thread_id = ""
    last_message = ""
    token_usage: dict[str, Any] | None = None
    for raw_line in stdout_text.splitlines():
        if not raw_line.strip():
            continue
        try:
            payload = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        if payload.get("type") == "thread.started":
            thread_id = str(payload.get("thread_id", "") or "")
        if payload.get("type") == "item.completed":
            item = payload.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                if isinstance(text, str):
                    last_message = text
        if payload.get("type") == "turn.completed":
            usage = payload.get("usage")
            if isinstance(usage, dict):
                token_usage = usage
    return thread_id, last_message, token_usage


def normalize_token_usage(usage: dict[str, Any] | None) -> dict[str, int]:
    usage = usage or {}
    def _num(*keys: str) -> int:
        for key in keys:
            value = usage.get(key)
            if isinstance(value, (int, float)):
                return int(value)
        return 0
    input_tokens = _num("inputTokens", "input_tokens")
    cached_input_tokens = _num("cachedInputTokens", "cached_input_tokens")
    output_tokens = _num("outputTokens", "output_tokens")
    uncached_input_tokens = max(0, input_tokens - cached_input_tokens)
    total_observed_tokens = input_tokens + output_tokens
    legacy_total_known_tokens = input_tokens + cached_input_tokens + output_tokens
    return {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_input_tokens,
        "uncached_input_tokens": uncached_input_tokens,
        "output_tokens": output_tokens,
        "total_observed_tokens": total_observed_tokens,
        "total_known_tokens": legacy_total_known_tokens,
    }


def classify_policy_interference(stderr_text: str) -> dict[str, Any]:
    lowered = stderr_text.lower()
    command_hits = [fragment for fragment in COMMAND_POLICY_FRAGMENTS if fragment in lowered]
    stop_hook_hits = [fragment for fragment in STOP_HOOK_FRAGMENTS if fragment in lowered]
    reasons: list[str] = []
    if command_hits:
        reasons.append("command_policy")
    if stop_hook_hits:
        reasons.append("stop_hook")
    combined_hits = [*command_hits]
    for hit in stop_hook_hits:
        if hit not in combined_hits:
            combined_hits.append(hit)
    return {
        "policy_interference_detected": bool(combined_hits),
        "command_policy_interference_detected": bool(command_hits),
        "stop_hook_interference_detected": bool(stop_hook_hits),
        "stderr_policy_signals": combined_hits,
        "policy_interference_reasons": reasons,
    }


def detect_policy_interference(stderr_text: str) -> tuple[bool, list[str]]:
    classified = classify_policy_interference(stderr_text)
    return bool(classified["policy_interference_detected"]), list(classified["stderr_policy_signals"])


def resolve_permission_mode(explicit: str = "") -> str:
    raw = (explicit or os.environ.get("WIZARD_CODEX_PERMISSION_MODE") or "full_permissions").strip().lower()
    if raw in PERMISSION_MODES:
        return raw
    return "full_permissions"


def resolve_content_scope(explicit: str = "") -> str:
    raw = (explicit or os.environ.get("WIZARD_CODEX_CONTENT_SCOPE") or "narrow_engineering").strip().lower()
    if raw in CONTENT_SCOPES:
        return raw
    return "narrow_engineering"


def permission_mode_settings(permission_mode: str) -> tuple[str, str]:
    if permission_mode == "guarded":
        return "workspace-write", "on-request"
    return "danger-full-access", "never"


def read_codex_config_settings() -> dict[str, str]:
    config_path = Path.home() / ".codex" / "config.toml"
    if not config_path.exists():
        return {"sandbox_mode": "", "approval_policy": "", "native_hook_profile": ""}
    try:
        parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except Exception:
        return {"sandbox_mode": "", "approval_policy": "", "native_hook_profile": ""}
    return {
        "sandbox_mode": str(parsed.get("sandbox_mode", "") or ""),
        "approval_policy": str(parsed.get("approval_policy", "") or ""),
        "native_hook_profile": str(parsed.get("native_hook_profile", "") or ""),
    }


def benchmark_valid(result: dict[str, Any]) -> bool:
    if "benchmark_valid" in result:
        return bool(result.get("benchmark_valid"))
    return int(result.get("exit_code", 1)) == 0 and bool(result.get("token_usage_raw"))


def policy_interference(result: dict[str, Any]) -> bool:
    if "policy_interference_detected" in result:
        return bool(result.get("policy_interference_detected"))
    detected, _ = detect_policy_interference(str(result.get("stderr", "")))
    return detected


def run_benchmark(
    *,
    label: str,
    scenario_path: Path,
    codex_command: str,
    timeout_seconds: int,
    repo_root: Path,
    permission_mode: str,
    content_scope: str,
) -> dict[str, Any]:
    prompt_text = scenario_path.read_text(encoding="utf-8")
    sandbox_mode, approval_policy = permission_mode_settings(permission_mode)
    invocation = _build_windows_command(codex_command) + [
        "--wizard-permission-mode",
        permission_mode,
        "--wizard-content-scope",
        content_scope,
        "exec",
        "--json",
        "-",
    ]
    started = time.time()
    completed = subprocess.run(
        invocation,
        cwd=repo_root,
        input=prompt_text,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    duration = round(time.time() - started, 3)
    thread_id, last_message, token_usage = parse_jsonl_events(completed.stdout or "")
    normalized = normalize_token_usage(token_usage)
    stderr_text = (completed.stderr or "")[:4000]
    policy = classify_policy_interference(stderr_text)
    config_settings = read_codex_config_settings()
    stop_hooks_active = permission_mode != "full_permissions" and bool(
        (os.environ.get("WIZARD_CODEX_STOP_HOOKS") or "").strip()
    )
    result = {
        "label": label,
        "scenario_path": str(scenario_path),
        "scenario_sha256": hashlib.sha256(prompt_text.encode("utf-8")).hexdigest(),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": duration,
        "cwd": str(repo_root),
        "codex_command": codex_command,
        "permission_mode": permission_mode,
        "content_scope": content_scope,
        "sandbox_mode": sandbox_mode or config_settings.get("sandbox_mode", ""),
        "approval_policy": approval_policy or config_settings.get("approval_policy", ""),
        "stop_hooks_active": stop_hooks_active,
        "wrapper_profile": str(os.environ.get("WIZARD_CODEX_PROFILE", "") or ""),
        "native_hook_profile": config_settings.get("native_hook_profile", ""),
        "thread_id": thread_id,
        "exit_code": completed.returncode,
        "benchmark_valid": completed.returncode == 0 and bool(token_usage),
        **policy,
        "token_usage_raw": token_usage,
        "token_usage": normalized,
        "assistant_summary": last_message[:2000],
        "stderr": stderr_text,
        **_git_metadata(repo_root),
    }
    return result


def compare_results(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    before_usage = before.get("token_usage", {})
    after_usage = after.get("token_usage", {})
    before_total_observed = int(before_usage.get("total_observed_tokens", before_usage.get("input_tokens", 0) + before_usage.get("output_tokens", 0)))
    after_total_observed = int(after_usage.get("total_observed_tokens", after_usage.get("input_tokens", 0) + after_usage.get("output_tokens", 0)))
    before_legacy_total = int(before_usage.get("total_known_tokens", before_total_observed + int(before_usage.get("cached_input_tokens", 0))))
    after_legacy_total = int(after_usage.get("total_known_tokens", after_total_observed + int(after_usage.get("cached_input_tokens", 0))))
    deltas = {}
    for key in ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens"):
        deltas[key] = int(after_usage.get(key, 0)) - int(before_usage.get(key, 0))
    deltas["total_observed_tokens"] = after_total_observed - before_total_observed
    deltas["legacy_total_known_tokens"] = after_legacy_total - before_legacy_total
    return {
        "before_label": before.get("label", "before"),
        "after_label": after.get("label", "after"),
        "before_valid": benchmark_valid(before),
        "after_valid": benchmark_valid(after),
        "before_policy_interference": policy_interference(before),
        "after_policy_interference": policy_interference(after),
        "before_command_policy_interference": bool(before.get("command_policy_interference_detected", False)),
        "after_command_policy_interference": bool(after.get("command_policy_interference_detected", False)),
        "before_stop_hook_interference": bool(before.get("stop_hook_interference_detected", False)),
        "after_stop_hook_interference": bool(after.get("stop_hook_interference_detected", False)),
        "before_permission_mode": str(before.get("permission_mode", "") or ""),
        "after_permission_mode": str(after.get("permission_mode", "") or ""),
        "before_content_scope": str(before.get("content_scope", "") or ""),
        "after_content_scope": str(after.get("content_scope", "") or ""),
        "same_scenario_sha256": str(before.get("scenario_sha256", "") or "") == str(after.get("scenario_sha256", "") or ""),
        "before": before_usage,
        "after": after_usage,
        "before_total_observed_tokens": before_total_observed,
        "after_total_observed_tokens": after_total_observed,
        "before_legacy_total_known_tokens": before_legacy_total,
        "after_legacy_total_known_tokens": after_legacy_total,
        "delta": deltas,
    }


def render_compare_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Live Codex Token Benchmark Comparison",
        "",
        f"- before: `{report['before_label']}`",
        f"- after: `{report['after_label']}`",
        f"- before valid: `{report['before_valid']}`",
        f"- after valid: `{report['after_valid']}`",
        f"- same scenario sha256: `{report['same_scenario_sha256']}`",
        f"- before permission mode: `{report['before_permission_mode']}`",
        f"- after permission mode: `{report['after_permission_mode']}`",
        f"- before content scope: `{report['before_content_scope']}`",
        f"- after content scope: `{report['after_content_scope']}`",
        f"- before policy interference: `{report['before_policy_interference']}`",
        f"- after policy interference: `{report['after_policy_interference']}`",
        f"- before command policy interference: `{report['before_command_policy_interference']}`",
        f"- after command policy interference: `{report['after_command_policy_interference']}`",
        f"- before stop-hook interference: `{report['before_stop_hook_interference']}`",
        f"- after stop-hook interference: `{report['after_stop_hook_interference']}`",
        "",
        "| Metric | Before | After | Delta |",
        "|---|---:|---:|---:|",
    ]
    for key in ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens"):
        lines.append(
            f"| `{key}` | {int(report['before'].get(key, 0))} | {int(report['after'].get(key, 0))} | {int(report['delta'].get(key, 0)):+d} |"
        )
    lines.append(
        f"| `total_observed_tokens` | {report['before_total_observed_tokens']} | {report['after_total_observed_tokens']} | {int(report['delta'].get('total_observed_tokens', 0)):+d} |"
    )
    lines.append(
        f"| `legacy_total_known_tokens` | {report['before_legacy_total_known_tokens']} | {report['after_legacy_total_known_tokens']} | {int(report['delta'].get('legacy_total_known_tokens', 0)):+d} |"
    )
    lines.extend([
        "",
        "Notes:",
        "- Compare like-for-like only when `same_scenario_sha256=true`.",
        "- `input_tokens` may already include cached input tokens depending on the upstream usage schema.",
        "- `total_observed_tokens` is the safer comparison metric in this repo: `input_tokens + output_tokens`.",
        "- `legacy_total_known_tokens` is retained only for backward comparison with older saved artifacts.",
        "- `command_policy_interference` means command execution was rejected or rewritten by approval/sandbox policy.",
        "- `stop_hook_interference` means the wrapper stop-hook layer forced extra continuation or recovery work.",
        "",
    ])
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Benchmark live Codex token usage")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run")
    run_parser.add_argument("--label", required=True)
    run_parser.add_argument("--scenario", default=str(DEFAULT_SCENARIO))
    run_parser.add_argument("--codex-command", default="codex")
    run_parser.add_argument("--wizard-permission-mode", default="")
    run_parser.add_argument("--wizard-content-scope", default="")
    run_parser.add_argument("--timeout-seconds", type=int, default=300)
    run_parser.add_argument("--output", default="")

    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("--before", required=True)
    compare_parser.add_argument("--after", required=True)
    compare_parser.add_argument("--output", default="")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        scenario_path = Path(args.scenario)
        result = run_benchmark(
            label=args.label,
            scenario_path=scenario_path,
            codex_command=args.codex_command,
            timeout_seconds=args.timeout_seconds,
            repo_root=REPO_ROOT,
            permission_mode=resolve_permission_mode(args.wizard_permission_mode),
            content_scope=resolve_content_scope(args.wizard_content_scope),
        )
        output_path = Path(args.output) if args.output else DEFAULT_ARTIFACT_DIR / f"live_codex_{args.label}.json"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        return 0 if result["benchmark_valid"] else 1

    before = json.loads(Path(args.before).read_text(encoding="utf-8"))
    after = json.loads(Path(args.after).read_text(encoding="utf-8"))
    report = compare_results(before, after)
    rendered = render_compare_markdown(report) + "\n"
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = DEFAULT_ARTIFACT_DIR / "live_codex_compare.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
