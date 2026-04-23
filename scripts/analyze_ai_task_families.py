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

import task_family_history_audit  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Analyze repeated Codex and Claude task families from local history.")
    parser.add_argument("--codex-history-path", default="")
    parser.add_argument("--claude-history-path", default="")
    parser.add_argument("--top-n", type=int, default=15)
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    parser.add_argument("--output", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = task_family_history_audit.combined_report(
        codex_history_path=args.codex_history_path or None,
        claude_history_path=args.claude_history_path or None,
        top_n=args.top_n,
    )
    if args.format == "json":
        rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    else:
        rendered = task_family_history_audit.render_markdown(report, top_n=args.top_n) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
