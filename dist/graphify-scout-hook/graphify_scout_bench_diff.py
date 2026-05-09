"""Side-by-side comparison of two graphify_scout_bench reports.

Reads ``--baseline`` and ``--after`` JSON files (produced by
``graphify_scout_bench.py``), joins on prompt label, prints a per-prompt
table showing:

* ``with-baseline``   — hook ON, before the change
* ``with-after``      — hook ON, after the change
* ``Δwith``           — change in the hook's behaviour for this prompt

The control row (hook OFF) is shown too so big swings can be checked
against natural prompt-cache / model variance.

Use::

    python graphify_scout_bench_diff.py \\
        --baseline data/graphify_bench_baseline.json \\
        --after    data/graphify_bench_after.json \\
        --metric   tool_uses

``--metric`` may be ``tool_uses``, ``output_tokens``, ``cost_usd`` or
``wall_seconds``. Defaults to ``tool_uses`` because that's the cleanest
"did the model open more files than necessary" signal — token counts and
cost track tool calls but also reflect output verbosity that's often
unrelated to the hook.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

METRIC_FIELDS = ("tool_uses", "output_tokens", "cost_usd", "wall_seconds")


def _load(path: Path) -> dict[str, dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {row["label"]: row for row in payload.get("rows", [])}


def _fmt(v, ndigits: int = 0) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.{ndigits}f}" if ndigits else f"{v:.2f}"
    return str(v)


def _signed(v, ndigits: int = 0) -> str:
    if v is None:
        return "n/a"
    sign = "+" if v > 0 else ""
    if isinstance(v, float):
        return f"{sign}{v:.{ndigits}f}"
    return f"{sign}{v}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--metric", default="tool_uses",
                        choices=METRIC_FIELDS)
    args = parser.parse_args()

    base = _load(args.baseline)
    aft = _load(args.after)
    labels = sorted(set(base) & set(aft))
    if not labels:
        print("no overlapping labels between baseline and after",
              file=sys.stderr)
        return 2

    metric = args.metric
    ndigits = 4 if metric == "cost_usd" else (1 if metric == "wall_seconds" else 0)

    fmt = "{:<32} {:>12} {:>12} {:>10} | {:>12} {:>12} {:>10}"
    print()
    print(f"# Bench diff — metric: {metric}")
    print(f"# baseline: {args.baseline}")
    print(f"# after:    {args.after}")
    print()
    print(fmt.format(
        "label",
        "without_b", "without_a", "d_ctrl",
        "with_b", "with_a", "d_hook",
    ))
    print(fmt.format(*("-" * 11 for _ in range(7))))

    improvers = []
    regressors = []
    flat_n = 0
    for label in labels:
        b = base[label]
        a = aft[label]
        b_without = (b.get("without") or {}).get(metric)
        a_without = (a.get("without") or {}).get(metric)
        b_with = (b.get("with") or {}).get(metric)
        a_with = (a.get("with") or {}).get(metric)
        d_ctrl = (None if (a_without is None or b_without is None)
                  else a_without - b_without)
        d_hook = (None if (a_with is None or b_with is None)
                  else a_with - b_with)
        print(fmt.format(
            label[:32],
            _fmt(b_without, ndigits), _fmt(a_without, ndigits),
            _signed(d_ctrl, ndigits),
            _fmt(b_with, ndigits), _fmt(a_with, ndigits),
            _signed(d_hook, ndigits),
        ))
        # Direction of "better" depends on metric: lower is better for all
        # four supported fields (tool_uses, output_tokens, cost, wall).
        if d_hook is None or b_with is None:
            continue
        if d_hook < 0:
            improvers.append((label, d_hook))
        elif d_hook > 0:
            # Discount within the control's noise band (the same prompt run
            # with no hook also drifted by some amount). If d_hook is within
            # |d_ctrl| we call it noise.
            ctrl_band = abs(d_ctrl) if d_ctrl is not None else 0
            if abs(d_hook) <= ctrl_band:
                flat_n += 1
            else:
                regressors.append((label, d_hook))
        else:
            flat_n += 1

    print()
    print(f"improved with hook (lower {metric}): {len(improvers)}")
    for label, d in sorted(improvers, key=lambda x: x[1]):
        print(f"  {label:<32} {_signed(d, ndigits)}")
    print(f"regressed beyond control noise:      {len(regressors)}")
    for label, d in sorted(regressors, key=lambda x: -x[1]):
        print(f"  {label:<32} {_signed(d, ndigits)}")
    print(f"flat / within control noise:         {flat_n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
