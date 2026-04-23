#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_DIR = REPO_ROOT / "src" / "mcp"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import codex_workflow_audit  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Audit Codex-first memory and cache health")
    parser.add_argument("--history-path", default="", help="Path to ~/.codex/history.jsonl")
    parser.add_argument("--sessions-dir", default="", help="Path to ~/.codex/sessions")
    parser.add_argument("--db-path", default="", help="Optional Wizard DB path override")
    parser.add_argument("--index-path", default="", help="Optional MEMORY.md path override")
    parser.add_argument("--session-sample-limit", type=int, default=80, help="How many recent session files to sample")
    parser.add_argument("--top-n", type=int, default=15, help="Number of top rows per section")
    parser.add_argument("--since-days", type=int, default=7, help="Cache lookback window")
    parser.add_argument("--agent", default="", help="Optional cache agent filter")
    parser.add_argument("--include-test", action="store_true", help="Include synthetic cache rows")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    parser.add_argument("--output", default="", help="Optional output file path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = codex_workflow_audit.memory_cache_stack_report(
        history_path=args.history_path or None,
        sessions_dir=args.sessions_dir or None,
        db_path=args.db_path or None,
        index_path=args.index_path or None,
        session_sample_limit=args.session_sample_limit,
        top_n=args.top_n,
        since_days=args.since_days,
        agent=args.agent or None,
        include_test=args.include_test,
    )
    if args.format == "json":
        rendered = json.dumps(report, indent=2) + "\n"
    else:
        rendered = codex_workflow_audit.render_memory_cache_stack_markdown(report) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
