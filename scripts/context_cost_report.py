#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
TEXT_EXTENSIONS = {
    ".c",
    ".cc",
    ".cmake",
    ".cpp",
    ".h",
    ".hpp",
    ".ini",
    ".json",
    ".md",
    ".ps1",
    ".py",
    ".toml",
    ".txt",
    ".yaml",
    ".yml",
}
NOISE_PATTERNS = (
    "articles/**",
    "research/*.rtf",
    ".codex-test-temp/**",
    ".pytest_cache_local/**",
    "_pytest_scratch/**",
    ".pytest_tmp/**",
    ".pytest_tmp_local/**",
    "pytest-cache-files-*/**",
    ".portable_tier0_verify/**",
    ".portable_tier0_verify_cognos/**",
    ".serena/**",
    "artifacts/**",
    "visual_loop_demo/**",
    "tmp_*",
)


def tracked_files(repo_root: Path) -> list[Path]:
    completed = subprocess.run(
        ["git", "ls-files"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "git ls-files failed")
    files: list[Path] = []
    for line in completed.stdout.splitlines():
        if not line.strip():
            continue
        path = repo_root / line.strip()
        if path.is_file():
            files.append(path)
    return files


def effective_files(repo_root: Path) -> list[Path]:
    completed = subprocess.run(
        ["rg", "--files"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "rg --files failed")
    files: list[Path] = []
    for line in completed.stdout.splitlines():
        if not line.strip():
            continue
        path = repo_root / line.strip()
        if path.is_file():
            files.append(path)
    return files


def classify_noise(relative_path: str) -> str | None:
    path = Path(relative_path)
    normalized = relative_path.replace("\\", "/")
    for pattern in NOISE_PATTERNS:
        if path.match(pattern) or normalized == pattern.rstrip("/**"):
            return pattern
    return None


def count_lines(path: Path) -> int:
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        return sum(1 for _ in handle)


def _as_row(path: Path, repo_root: Path) -> dict[str, Any]:
    rel = path.relative_to(repo_root).as_posix()
    return {
        "path": rel,
        "size_bytes": path.stat().st_size,
        "extension": path.suffix.lower(),
        "noise_pattern": classify_noise(rel),
    }


def build_report(
    repo_root: Path,
    *,
    tracked: list[Path] | None = None,
    mode: str = "tracked",
    top_n: int = 15,
    line_thresholds: tuple[int, int] = (1500, 2000),
) -> dict[str, Any]:
    if tracked is not None:
        files = tracked
    elif mode == "effective":
        files = effective_files(repo_root)
    else:
        files = tracked_files(repo_root)
    rows = [_as_row(path, repo_root) for path in files]
    text_rows = [row for row in rows if row["extension"] in TEXT_EXTENSIONS]

    for row in text_rows:
        row["line_count"] = count_lines(repo_root / row["path"])

    by_size = sorted(text_rows, key=lambda row: (row["size_bytes"], row["path"]), reverse=True)
    by_lines = sorted(text_rows, key=lambda row: (row.get("line_count", 0), row["path"]), reverse=True)
    noise_rows = [row for row in rows if row["noise_pattern"]]

    soft, hard = line_thresholds
    over_soft = [row for row in text_rows if int(row.get("line_count", 0)) >= soft]
    over_hard = [row for row in text_rows if int(row.get("line_count", 0)) >= hard]

    return {
        "repo_root": str(repo_root),
        "mode": mode,
        "file_count": len(rows),
        "text_file_count": len(text_rows),
        "line_thresholds": {"soft": soft, "hard": hard},
        "files_over_soft_threshold": len(over_soft),
        "files_over_hard_threshold": len(over_hard),
        "top_by_size": by_size[:top_n],
        "top_by_lines": by_lines[:top_n],
        "noise_candidates": sorted(noise_rows, key=lambda row: row["path"])[:top_n],
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Context Cost Report",
        "",
        f"- repo root: `{report['repo_root']}`",
        f"- mode: `{report['mode']}`",
        f"- files: `{report['file_count']}`",
        f"- text files: `{report['text_file_count']}`",
        f"- files over soft threshold: `{report['files_over_soft_threshold']}`",
        f"- files over hard threshold: `{report['files_over_hard_threshold']}`",
        "",
        "## Top By Size",
        "",
    ]
    for row in report["top_by_size"]:
        lines.append(f"- `{row['path']}`: `{row['size_bytes']}` bytes")
    lines.extend(["", "## Top By Lines", ""])
    for row in report["top_by_lines"]:
        lines.append(f"- `{row['path']}`: `{row.get('line_count', 0)}` lines")
    lines.extend(["", "## Noise Candidates", ""])
    if report["noise_candidates"]:
        for row in report["noise_candidates"]:
            lines.append(f"- `{row['path']}` via `{row['noise_pattern']}`")
    else:
        lines.append("- none")
    lines.append("")
    return "\n".join(lines)


def compare_reports(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    before_top = [row["path"] for row in before.get("top_by_lines", [])[:5]]
    after_top = [row["path"] for row in after.get("top_by_lines", [])[:5]]
    return {
        "before_mode": before.get("mode", "unknown"),
        "after_mode": after.get("mode", "unknown"),
        "before_file_count": int(before.get("file_count", 0)),
        "after_file_count": int(after.get("file_count", 0)),
        "before_text_file_count": int(before.get("text_file_count", 0)),
        "after_text_file_count": int(after.get("text_file_count", 0)),
        "before_files_over_soft_threshold": int(before.get("files_over_soft_threshold", 0)),
        "after_files_over_soft_threshold": int(after.get("files_over_soft_threshold", 0)),
        "before_files_over_hard_threshold": int(before.get("files_over_hard_threshold", 0)),
        "after_files_over_hard_threshold": int(after.get("files_over_hard_threshold", 0)),
        "delta": {
            "file_count": int(after.get("file_count", 0)) - int(before.get("file_count", 0)),
            "text_file_count": int(after.get("text_file_count", 0)) - int(before.get("text_file_count", 0)),
            "files_over_soft_threshold": int(after.get("files_over_soft_threshold", 0)) - int(before.get("files_over_soft_threshold", 0)),
            "files_over_hard_threshold": int(after.get("files_over_hard_threshold", 0)) - int(before.get("files_over_hard_threshold", 0)),
        },
        "before_top_by_lines": before_top,
        "after_top_by_lines": after_top,
        "remaining_noise_candidates": [row["path"] for row in after.get("noise_candidates", [])],
    }


def render_compare_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Context Cost Comparison",
        "",
        f"- before mode: `{report['before_mode']}`",
        f"- after mode: `{report['after_mode']}`",
        "",
        "| Metric | Before | After | Delta |",
        "|---|---:|---:|---:|",
        f"| `file_count` | {report['before_file_count']} | {report['after_file_count']} | {report['delta']['file_count']:+d} |",
        f"| `text_file_count` | {report['before_text_file_count']} | {report['after_text_file_count']} | {report['delta']['text_file_count']:+d} |",
        f"| `files_over_soft_threshold` | {report['before_files_over_soft_threshold']} | {report['after_files_over_soft_threshold']} | {report['delta']['files_over_soft_threshold']:+d} |",
        f"| `files_over_hard_threshold` | {report['before_files_over_hard_threshold']} | {report['after_files_over_hard_threshold']} | {report['delta']['files_over_hard_threshold']:+d} |",
        "",
        "## Before Top By Lines",
        "",
    ]
    for path in report["before_top_by_lines"]:
        lines.append(f"- `{path}`")
    lines.extend(["", "## After Top By Lines", ""])
    for path in report["after_top_by_lines"]:
        lines.append(f"- `{path}`")
    lines.extend(["", "## Remaining Noise Candidates", ""])
    if report["remaining_noise_candidates"]:
        for path in report["remaining_noise_candidates"]:
            lines.append(f"- `{path}`")
    else:
        lines.append("- none")
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Report repo context-cost hotspots")
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run")
    run_parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    run_parser.add_argument("--output", default="", help="Optional output path")
    run_parser.add_argument("--mode", choices=("tracked", "effective"), default="tracked")
    run_parser.add_argument("--top-n", type=int, default=15)
    run_parser.add_argument("--soft-threshold", type=int, default=1500)
    run_parser.add_argument("--hard-threshold", type=int, default=2000)

    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("--before", required=True)
    compare_parser.add_argument("--after", required=True)
    compare_parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    compare_parser.add_argument("--output", default="", help="Optional output path")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(argv) if argv is not None else sys.argv[1:]
    if not argv or argv[0] not in {"run", "compare"}:
        argv = ["run", *argv]
    args = build_parser().parse_args(argv)
    command = getattr(args, "command", None) or "run"
    if command == "run":
        report = build_report(
            REPO_ROOT,
            mode=args.mode,
            top_n=args.top_n,
            line_thresholds=(args.soft_threshold, args.hard_threshold),
        )
        rendered = json.dumps(report, indent=2) + "\n" if args.format == "json" else render_markdown(report) + "\n"
    else:
        before = json.loads(Path(args.before).read_text(encoding="utf-8"))
        after = json.loads(Path(args.after).read_text(encoding="utf-8"))
        report = compare_reports(before, after)
        rendered = json.dumps(report, indent=2) + "\n" if args.format == "json" else render_compare_markdown(report) + "\n"
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
