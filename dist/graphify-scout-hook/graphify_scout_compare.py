"""Compare Claude Code token usage with and without graphify_scout_hook.

Spawns ``claude -p`` twice for the same prompt in the chosen repo, once with
the graphify hook enabled (default) and once with ``WIZARD_GRAPHIFY_SCOUT=0``,
captures the JSON result, and prints a small comparison table.

Run::

    py -3.14 graphify_scout_compare.py \\
        --cwd C:/Users/Oleh/Documents/GitHub/Serial_to_Google_Doc_topdown \\
        --prompt "Find which tool audits dead C++ facades and explain how it works"
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Run:
    label: str
    rc: int
    wall_seconds: float
    raw: dict | None
    raw_text: str
    cmd: list[str]


def run_claude(label: str, prompt: str, cwd: Path, env_extra: dict[str, str]) -> Run:
    cmd = [
        "claude",
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--no-session-persistence",
        prompt,
    ]
    env = os.environ.copy()
    env.update(env_extra)
    started = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    wall = time.monotonic() - started
    raw_text = proc.stdout
    # Stream-json emits one JSON object per line. Find the final result event
    # for usage stats; track tool_use blocks across the stream.
    tool_uses = 0
    result_event: dict | None = None
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("type") == "result":
            result_event = obj
        if obj.get("type") == "assistant":
            content = (obj.get("message") or {}).get("content") or []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tool_uses += 1
    if result_event is not None:
        result_event = dict(result_event)
        result_event["_tool_uses_observed"] = tool_uses
    return Run(
        label=label,
        rc=proc.returncode,
        wall_seconds=wall,
        raw=result_event,
        raw_text=raw_text,
        cmd=cmd,
    )


def extract_metrics(run: Run) -> dict:
    metrics = {
        "rc": run.rc,
        "wall_seconds": round(run.wall_seconds, 2),
        "input_tokens": None,
        "output_tokens": None,
        "cache_read": None,
        "cache_creation": None,
        "cost_usd": None,
        "num_turns": None,
        "tool_uses": None,
        "result_chars": None,
    }
    if not run.raw:
        return metrics
    raw = run.raw
    usage = raw.get("usage") or raw.get("token_usage") or {}
    metrics["input_tokens"] = usage.get("input_tokens")
    metrics["output_tokens"] = usage.get("output_tokens")
    metrics["cache_read"] = usage.get("cache_read_input_tokens")
    metrics["cache_creation"] = usage.get("cache_creation_input_tokens")
    metrics["cost_usd"] = raw.get("total_cost_usd")
    metrics["num_turns"] = raw.get("num_turns")
    metrics["result_chars"] = len(raw.get("result", "") or "")
    metrics["tool_uses"] = raw.get("_tool_uses_observed")
    return metrics


def render_table(metrics_a: dict, metrics_b: dict, label_a: str, label_b: str) -> str:
    fields = [
        "rc",
        "wall_seconds",
        "input_tokens",
        "cache_read",
        "cache_creation",
        "output_tokens",
        "num_turns",
        "tool_uses",
        "result_chars",
        "cost_usd",
    ]
    lines = [f"| {'metric':<18} | {label_a:>16} | {label_b:>16} | {'delta':>14} |"]
    lines.append(f"| {'-' * 18} | {'-' * 16} | {'-' * 16} | {'-' * 14} |")
    for field in fields:
        a = metrics_a.get(field)
        b = metrics_b.get(field)
        delta_text = ""
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            delta = b - a
            sign = "+" if delta > 0 else ""
            delta_text = f"{sign}{delta:.2f}" if isinstance(delta, float) else f"{sign}{delta}"
        lines.append(
            f"| {field:<18} | {str(a):>16} | {str(b):>16} | {delta_text:>14} |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", required=True, help="Target repo")
    parser.add_argument("--prompt", required=True, help="Prompt to send")
    parser.add_argument(
        "--save",
        type=Path,
        default=None,
        help="Optional path to write a JSON report",
    )
    parser.add_argument(
        "--order",
        choices=("without_first", "with_first"),
        default="without_first",
        help="Run order — useful for controlling prompt-cache warmup bias",
    )
    args = parser.parse_args()

    cwd = Path(args.cwd).resolve()
    if not cwd.is_dir():
        print(f"cwd not found: {cwd}", file=sys.stderr)
        return 2

    print(f"# graphify_scout comparison")
    print(f"cwd: {cwd}")
    print(f"prompt: {args.prompt!r}")
    print()

    def run_without() -> Run:
        print("Running WITHOUT graphify_scout_hook ...", flush=True)
        out = run_claude(
            "without",
            args.prompt,
            cwd,
            env_extra={"WIZARD_GRAPHIFY_SCOUT": "0"},
        )
        print(f"  rc={out.rc} wall={out.wall_seconds:.1f}s", flush=True)
        return out

    def run_with() -> Run:
        print("Running WITH graphify_scout_hook ...", flush=True)
        out = run_claude("with", args.prompt, cwd, env_extra={})
        print(f"  rc={out.rc} wall={out.wall_seconds:.1f}s", flush=True)
        return out

    if args.order == "with_first":
        with_hook = run_with()
        without = run_without()
    else:
        without = run_without()
        with_hook = run_with()

    m_without = extract_metrics(without)
    m_with = extract_metrics(with_hook)

    print()
    print(render_table(m_without, m_with, "without_hook", "with_hook"))
    print()

    if args.save:
        report = {
            "cwd": str(cwd),
            "prompt": args.prompt,
            "without": {
                "metrics": m_without,
                "raw_first_500": without.raw_text[:500],
            },
            "with": {
                "metrics": m_with,
                "raw_first_500": with_hook.raw_text[:500],
            },
        }
        args.save.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Saved report: {args.save}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
