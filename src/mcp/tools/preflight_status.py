#!/usr/bin/env python3
"""preflight-status — on-demand summary of the smart-tool / preflight
telemetry. Run when you want to see whether the system is firing,
how often, and where.

Reads (all best-effort, fail-quiet):
  ~/.claude/cache/smart_tool_autorun.log    — autorun firing log
  ~/.claude/cache/smart_tool_neglect.log    — Stop-hook neglect events
  ~/.claude/cache/preflight_latest.txt      — last preflight block
  ~/.claude/cache/preflight_prompt_cache.json — repeat-prompt cache
  ~/.claude/cache/graphify_scout/            — graphify emissions
  ~/.claude/cache/first_moves_fired/         — first_moves session markers

Install:
  py -3.14 -m pip install --user -- (no deps; Python stdlib only)
  Optionally drop a shim at ~/bin/preflight-status that invokes this.

Usage:
  py -3.14 src/mcp/tools/preflight_status.py
  py -3.14 src/mcp/tools/preflight_status.py --since 1h     # filter window
  py -3.14 src/mcp/tools/preflight_status.py --json         # machine-readable
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

CACHE = Path.home() / ".claude" / "cache"


def _parse_since(value: str | None) -> float | None:
    if not value:
        return None
    suffix = value[-1].lower()
    try:
        n = int(value[:-1]) if suffix in ("h", "d", "m") else int(value)
    except ValueError:
        return None
    if suffix == "h":
        return time.time() - n * 3600
    if suffix == "d":
        return time.time() - n * 86400
    if suffix == "m":
        return time.time() - n * 60
    return time.time() - n


def _autorun_summary(since_ts: float | None) -> dict:
    log = CACHE / "smart_tool_autorun.log"
    if not log.is_file():
        return {"present": False}
    rows = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        try:
            ts = datetime.fromisoformat(parts[0]).timestamp()
        except ValueError:
            continue
        if since_ts is not None and ts < since_ts:
            continue
        rows.append((ts, parts[1]))
    emit = sum(1 for _, m in rows if m.startswith("emit"))
    silent = sum(1 for _, m in rows if m.startswith("silent"))
    cwds = Counter()
    pred_counts = Counter()
    for _, m in rows:
        if "cwd=" in m:
            cwd = m.split("cwd=", 1)[1].split()[0]
            cwds[cwd] += 1
        if m.startswith("emit predictions="):
            try:
                n = int(m.split("predictions=")[1].split()[0])
                pred_counts[n] += 1
            except (ValueError, IndexError):
                pass
    return {
        "present": True,
        "total_fires": len(rows),
        "emit": emit,
        "silent": silent,
        "emit_rate_pct": round(100 * emit / len(rows), 1) if rows else 0,
        "cwds": dict(cwds.most_common()),
        "prediction_count_distribution": dict(pred_counts.most_common()),
    }


def _neglect_summary(since_ts: float | None) -> dict:
    log = CACHE / "smart_tool_neglect.log"
    if not log.is_file():
        return {"present": False, "rows": 0}
    rows = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            obj = json.loads(line)
            if since_ts is not None and obj.get("ts", 0) < since_ts:
                continue
            rows.append(obj)
        except (json.JSONDecodeError, ValueError):
            continue
    return {"present": True, "rows": len(rows), "samples": rows[-3:]}


def _preflight_latest() -> dict:
    f = CACHE / "preflight_latest.txt"
    if not f.is_file():
        return {"present": False}
    txt = f.read_text(encoding="utf-8", errors="replace")
    return {
        "present": True,
        "size_bytes": len(txt.encode("utf-8")),
        "size_chars": len(txt),
        "approx_tokens": len(txt) // 4,
        "first_line": txt.splitlines()[0] if txt else "",
    }


def _prompt_cache() -> dict:
    f = CACHE / "preflight_prompt_cache.json"
    if not f.is_file():
        return {"present": False}
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return {"present": True, "entries": len(d)}
    except Exception:
        return {"present": True, "entries": 0, "error": "parse"}


def _graphify_emissions(since_ts: float | None) -> dict:
    d = CACHE / "graphify_scout"
    if not d.is_dir():
        return {"present": False}
    files = list(d.iterdir())
    if since_ts is not None:
        files = [f for f in files if f.stat().st_mtime >= since_ts]
    return {"present": True, "files": len(files)}


def render_text(report: dict) -> str:
    out: list[str] = []
    out.append("=== preflight-status ===")
    out.append(f"  generated: {datetime.now().isoformat(timespec='seconds')}")
    if report.get("since"):
        out.append(f"  filter:    since {report['since']}")
    out.append("")

    a = report["autorun"]
    out.append("[smart_tool_autorun_hook]")
    if a.get("present"):
        out.append(f"  fires:     {a['total_fires']}  (emit={a['emit']}, silent={a['silent']}, emit-rate={a['emit_rate_pct']}%)")
        if a.get("cwds"):
            out.append("  cwds:")
            for cwd, n in list(a["cwds"].items())[:6]:
                out.append(f"    {n:3}  {cwd}")
        if a.get("prediction_count_distribution"):
            out.append("  prediction-count distribution:")
            for pc, n in a["prediction_count_distribution"].items():
                out.append(f"    predictions={pc}: {n}")
    else:
        out.append("  (no log; autorun has never fired in the filter window)")
    out.append("")

    n = report["neglect"]
    out.append("[smart_tool_reflection_hook (Stop)]")
    if n.get("present"):
        out.append(f"  neglect rows: {n['rows']}")
    else:
        out.append("  (no neglect log — Stop hook hasn't seen the bad pattern)")
    out.append("")

    p = report["preflight_latest"]
    out.append("[preflight_latest.txt]")
    if p.get("present"):
        out.append(f"  size: {p['size_chars']} chars (~{p['approx_tokens']} tokens)")
        out.append(f"  first line: {p['first_line']}")
    else:
        out.append("  (no preflight cache file yet)")
    out.append("")

    c = report["prompt_cache"]
    out.append("[preflight_prompt_cache.json]")
    if c.get("present"):
        out.append(f"  cached prompts: {c['entries']} (LRU bounded to 16)")
    else:
        out.append("  (no prompt cache file yet)")
    out.append("")

    g = report["graphify"]
    out.append("[graphify_scout emissions]")
    if g.get("present"):
        out.append(f"  emission files: {g['files']}")
    else:
        out.append("  (no emission dir)")

    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Smart-tool / preflight telemetry summary")
    parser.add_argument("--since", help="Window: e.g. '1h', '7d', '60m', or seconds.")
    parser.add_argument("--json", action="store_true", help="Machine-readable output")
    args = parser.parse_args()

    since_ts = _parse_since(args.since)

    report = {
        "since": args.since if since_ts is not None else None,
        "autorun": _autorun_summary(since_ts),
        "neglect": _neglect_summary(since_ts),
        "preflight_latest": _preflight_latest(),
        "prompt_cache": _prompt_cache(),
        "graphify": _graphify_emissions(since_ts),
    }
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(render_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
