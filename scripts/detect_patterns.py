#!/usr/bin/env python3
"""Detect repeated tool-use patterns from trace data.

Reads JSONL trace files, groups by session, extracts tool sequences,
and finds frequently-repeated subsequences that are candidates for
compiled procedures or hook optimization.

Usage:
    python scripts/detect_patterns.py [--days 7] [--min-freq 3]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TRACE_DIR = Path(__file__).resolve().parents[1] / "data" / "tool_traces"
_OUTPUT_DIR = Path(__file__).resolve().parents[1] / "data" / "promotion_candidates"


def _load_traces(days: int) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    records: list[dict] = []
    if not _TRACE_DIR.exists():
        return records
    for path in sorted(_TRACE_DIR.glob("*.jsonl")):
        try:
            date_str = path.stem
            file_date = datetime.strptime(date_str, "%Y-%m-%d").replace(
                tzinfo=timezone.utc
            )
            if file_date < cutoff - timedelta(days=1):
                continue
        except ValueError:
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    ts = rec.get("timestamp", "")
                    if ts:
                        rec_time = datetime.fromisoformat(ts)
                        if rec_time < cutoff:
                            continue
                    records.append(rec)
                except (json.JSONDecodeError, ValueError):
                    continue
    return records


def _group_by_session(records: list[dict]) -> dict[str, list[dict]]:
    sessions: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        sid = rec.get("session_id", "unknown")
        sessions[sid].append(rec)
    for sid in sessions:
        sessions[sid].sort(key=lambda r: r.get("timestamp", ""))
    return sessions


def _extract_subsequences(
    tools: list[str],
    successes: list[bool],
    costs: list[int],
    min_len: int = 3,
    max_len: int = 8,
) -> list[tuple[tuple[str, ...], float, float]]:
    results = []
    n = len(tools)
    for length in range(min_len, min(max_len + 1, n + 1)):
        for start in range(n - length + 1):
            subseq = tuple(tools[start : start + length])
            sub_success = successes[start : start + length]
            sub_costs = costs[start : start + length]
            success_rate = (
                sum(sub_success) / len(sub_success) if sub_success else 0.0
            )
            avg_cost = sum(sub_costs) / len(sub_costs) if sub_costs else 0.0
            results.append((subseq, success_rate, avg_cost))
    return results


def detect_patterns(days: int = 7, min_freq: int = 3) -> list[dict]:
    records = _load_traces(days)
    if not records:
        return []

    sessions = _group_by_session(records)

    subseq_counts: Counter[tuple[str, ...]] = Counter()
    subseq_success: defaultdict[tuple[str, ...], list[float]] = defaultdict(list)
    subseq_cost: defaultdict[tuple[str, ...], list[float]] = defaultdict(list)

    for _sid, recs in sessions.items():
        tools = [r.get("tool_name", "") for r in recs]
        successes = [r.get("result_success", True) for r in recs]
        costs = [r.get("token_cost_estimate", 0) for r in recs]

        for subseq, success_rate, avg_cost in _extract_subsequences(
            tools, successes, costs
        ):
            subseq_counts[subseq] += 1
            subseq_success[subseq].append(success_rate)
            subseq_cost[subseq].append(avg_cost)

    candidates = []
    for subseq, count in subseq_counts.items():
        if count < min_freq:
            continue
        avg_success = sum(subseq_success[subseq]) / len(subseq_success[subseq])
        if avg_success < 0.8:
            continue
        avg_cost = sum(subseq_cost[subseq]) / len(subseq_cost[subseq])
        score = count * avg_cost
        candidates.append(
            {
                "pattern": list(subseq),
                "frequency": count,
                "avg_success_rate": round(avg_success, 3),
                "avg_token_cost": round(avg_cost, 1),
                "score": round(score, 1),
                "length": len(subseq),
            }
        )

    candidates.sort(key=lambda c: c["score"], reverse=True)
    return candidates


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Detect repeated tool-use patterns from trace data"
    )
    parser.add_argument(
        "--days", type=int, default=7, help="Number of days to analyze (default: 7)"
    )
    parser.add_argument(
        "--min-freq",
        type=int,
        default=3,
        help="Minimum frequency threshold (default: 3)",
    )
    args = parser.parse_args()

    candidates = detect_patterns(days=args.days, min_freq=args.min_freq)

    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    out_file = _OUTPUT_DIR / f"candidates_{now.strftime('%Y-%m-%d')}.json"

    output = {
        "generated_at": now.isoformat(),
        "parameters": {"days": args.days, "min_freq": args.min_freq},
        "candidate_count": len(candidates),
        "candidates": candidates,
    }

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(
        f"Found {len(candidates)} candidate patterns -> {out_file}", file=sys.stderr
    )
    if candidates:
        print(
            f"Top pattern: {candidates[0]['pattern']} "
            f"(score={candidates[0]['score']}, freq={candidates[0]['frequency']})",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
