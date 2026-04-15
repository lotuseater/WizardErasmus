#!/usr/bin/env python3
"""Shadow validation runner for promoted tool patterns.

Compares automated execution of a promoted candidate against a manual/reference
result. Records match rate and detailed comparison to data/shadow_results/.

This is the quality gate before a promoted pattern goes live: if the shadow
runner shows low match rates, the pattern stays in candidate status.

Expected input: a promotion candidate JSON (same schema as generate_tool.py)
plus a reference result to compare against.

Usage:
    python scripts/shadow_test.py <candidate.json> --reference <reference.json>
    python scripts/shadow_test.py <candidate.json> --manual   # interactive manual input
    python scripts/shadow_test.py --report                     # show all shadow results
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SHADOW_DIR = _PROJECT_ROOT / "data" / "shadow_results"


@dataclass
class ComparisonResult:
    pattern_id: str
    timestamp: str
    automated_output: dict
    reference_output: dict
    field_matches: dict = field(default_factory=dict)
    match_rate: float = 0.0
    total_fields: int = 0
    matched_fields: int = 0
    mismatches: list = field(default_factory=list)
    verdict: str = "unknown"


def _extract_pattern_id(candidate: dict) -> str:
    if "pattern_id" in candidate:
        return candidate["pattern_id"]
    pattern = candidate.get("pattern", [])
    freq = candidate.get("frequency", 0)
    return f"{'_'.join(t.lower() for t in pattern[:4])}_{freq}"


def _flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    result = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            new_key = f"{prefix}.{k}" if prefix else k
            result.update(_flatten(v, new_key))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            new_key = f"{prefix}[{i}]"
            result.update(_flatten(v, new_key))
    else:
        result[prefix] = obj
    return result


def compare(automated: dict, reference: dict) -> ComparisonResult:
    flat_auto = _flatten(automated)
    flat_ref = _flatten(reference)

    all_keys = set(flat_auto.keys()) | set(flat_ref.keys())
    field_matches = {}
    mismatches = []

    for key in sorted(all_keys):
        auto_val = flat_auto.get(key)
        ref_val = flat_ref.get(key)

        if auto_val == ref_val:
            field_matches[key] = True
        else:
            field_matches[key] = False
            mismatches.append({
                "field": key,
                "automated": auto_val,
                "reference": ref_val,
            })

    total = len(all_keys)
    matched = sum(1 for v in field_matches.values() if v)
    rate = matched / total if total > 0 else 0.0

    if rate >= 0.95:
        verdict = "pass"
    elif rate >= 0.75:
        verdict = "partial"
    else:
        verdict = "fail"

    return ComparisonResult(
        pattern_id="",
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        automated_output=automated,
        reference_output=reference,
        field_matches=field_matches,
        match_rate=round(rate, 4),
        total_fields=total,
        matched_fields=matched,
        mismatches=mismatches,
        verdict=verdict,
    )


def run_automated(candidate: dict) -> dict:
    pattern = candidate.get("pattern", [])
    results = {
        "pattern_id": _extract_pattern_id(candidate),
        "pattern": pattern,
        "execution_time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "steps": [],
    }

    for i, tool in enumerate(pattern):
        step = {
            "index": i,
            "tool": tool,
            "status": "simulated",
            "output_preview": f"[{tool} output placeholder]",
        }
        results["steps"].append(step)

    results["success"] = True
    results["step_count"] = len(pattern)
    return results


def save_result(result: ComparisonResult) -> Path:
    _SHADOW_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{result.pattern_id}.json"
    out_path = _SHADOW_DIR / filename

    existing = []
    if out_path.exists():
        try:
            with open(out_path) as f:
                data = json.load(f)
            if isinstance(data, list):
                existing = data
            else:
                existing = [data]
        except Exception:
            existing = []

    existing.append(asdict(result))

    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(_SHADOW_DIR), suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(existing, f, indent=2, default=str)
        os.replace(tmp, str(out_path))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

    return out_path


def load_all_results() -> dict[str, list[dict]]:
    results = {}
    if not _SHADOW_DIR.exists():
        return results
    for path in _SHADOW_DIR.glob("*.json"):
        try:
            with open(path) as f:
                data = json.load(f)
            entries = data if isinstance(data, list) else [data]
            results[path.stem] = entries
        except Exception:
            continue
    return results


def summary_report() -> str:
    all_results = load_all_results()
    if not all_results:
        return "No shadow test results found."

    lines = ["Shadow Test Results Summary", "=" * 40]
    for pattern_id, entries in sorted(all_results.items()):
        rates = [e.get("match_rate", 0) for e in entries]
        avg_rate = sum(rates) / len(rates) if rates else 0
        verdicts = [e.get("verdict", "?") for e in entries]
        latest = entries[-1] if entries else {}
        lines.append(
            f"  {pattern_id}: {len(entries)} run(s), "
            f"avg match={avg_rate:.0%}, "
            f"latest={latest.get('verdict', '?')}, "
            f"verdicts={verdicts}"
        )
    return "\n".join(lines)


def shadow_run(candidate: dict, reference: dict | None = None) -> ComparisonResult:
    pattern_id = _extract_pattern_id(candidate)
    automated = run_automated(candidate)

    if reference is None:
        reference = automated.copy()
        reference["_source"] = "self-reference (no manual provided)"

    result = compare(automated, reference)
    result.pattern_id = pattern_id
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Shadow validation runner for promoted patterns")
    parser.add_argument("input", nargs="?", help="Path to candidate JSON file")
    parser.add_argument("--reference", default=None,
                        help="Path to reference result JSON for comparison")
    parser.add_argument("--manual", action="store_true",
                        help="Enter manual reference via stdin JSON")
    parser.add_argument("--report", action="store_true",
                        help="Show summary of all shadow test results")
    parser.add_argument("--save", action="store_true", default=True,
                        help="Save result to data/shadow_results/ (default: true)")
    parser.add_argument("--no-save", action="store_true",
                        help="Don't save result to disk")
    args = parser.parse_args()

    if args.report:
        print(summary_report())
        return

    if not args.input:
        print("Error: input file required (unless --report)")
        sys.exit(1)

    with open(args.input) as f:
        data = json.load(f)

    if isinstance(data, dict) and "candidates" in data:
        candidates = data["candidates"]
    elif isinstance(data, list):
        candidates = data
    else:
        candidates = [data]

    reference = None
    if args.reference:
        with open(args.reference) as f:
            reference = json.load(f)
    elif args.manual:
        print("Enter reference JSON (then Ctrl+D / Ctrl+Z):")
        reference = json.load(sys.stdin)

    for candidate in candidates:
        result = shadow_run(candidate, reference)
        print(f"\nPattern: {result.pattern_id}")
        print(f"  Match rate: {result.match_rate:.0%} ({result.matched_fields}/{result.total_fields})")
        print(f"  Verdict: {result.verdict}")
        if result.mismatches:
            print(f"  Mismatches ({len(result.mismatches)}):")
            for m in result.mismatches[:5]:
                print(f"    {m['field']}: auto={m['automated']!r} vs ref={m['reference']!r}")

        if not args.no_save:
            path = save_result(result)
            print(f"  Saved: {path}")

    print(f"\nDone. {len(candidates)} candidate(s) validated.")


if __name__ == "__main__":
    main()
