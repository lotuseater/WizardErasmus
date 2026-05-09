"""Batch benchmark for graphify_scout_hook against multiple prompts.

Wraps :mod:`graphify_scout_compare` and runs a fixed prompt suite across
two repos (Wizard_Erasmus + Serial_to_Google_Doc_topdown), saves a single
aggregated JSON report, and prints a delta table.

Each prompt fires `claude -p --output-format stream-json
--no-session-persistence` twice (once with the hook, once with
``WIZARD_GRAPHIFY_SCOUT=0``) and we compare token / cost / tool-use
counts. ~12 invocations per phase by default. Phase tag goes in the
output filename so baseline and after-improvement runs don't clobber
each other:

    python graphify_scout_bench.py --phase baseline \\
        --out ../../data/graphify_bench_baseline.json
    # … make heuristic changes …
    python graphify_scout_bench.py --phase after \\
        --out ../../data/graphify_bench_after.json

Then diff the two reports to see whether the change actually moved
tokens. Bail-on-first-error is the default — silent retries hide cost.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Import the compare harness as a sibling module.
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from graphify_scout_compare import run_claude, extract_metrics  # type: ignore

WIZARD_REPO = Path("C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus")
SERIAL_REPO = Path("C:/Users/Oleh/Documents/GitHub/Serial_to_Google_Doc_topdown")

# (label, repo, prompt). Six prompts × two repos = 12 entries. Labels
# stay stable across phases so deltas can be joined by label later.
PROMPT_SUITE: tuple[tuple[str, Path, str], ...] = (
    ("wizard_broad_discovery", WIZARD_REPO,
     "Find three audit tools in this repo. Output path: one-line summary."),
    ("wizard_exploration_tour", WIZARD_REPO,
     "Give me a tour of this repo — what are the main components?"),
    ("wizard_entry_point", WIZARD_REPO,
     "What is the entry point for this codebase?"),
    ("wizard_how_does", WIZARD_REPO,
     "How does the hook system in this repo work?"),
    ("wizard_narrow_file", WIZARD_REPO,
     "Summarise dist/graphify-scout-hook/graphify_scout_hook.py."),
    ("wizard_bare_symbol_canary", WIZARD_REPO,
     "run_pipeline_kernel_mode"),

    ("serial_broad_discovery", SERIAL_REPO,
     "Find three audit tools in this repo. Output path: one-line summary."),
    ("serial_exploration_tour", SERIAL_REPO,
     "Give me a tour of this repo — what are the main components?"),
    ("serial_entry_point", SERIAL_REPO,
     "What is the entry point for this codebase?"),
    ("serial_how_does", SERIAL_REPO,
     "How does the verify_mar08 parity gate work?"),
    ("serial_narrow_file", SERIAL_REPO,
     "Summarise pipeline_runner.cpp."),
    ("serial_bare_symbol_canary", SERIAL_REPO,
     "run_pipeline_kernel_mode"),
)


def _delta(a, b):
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return None
    return b - a


def _percent(a, delta):
    if not isinstance(a, (int, float)) or a == 0 or delta is None:
        return None
    return round(100.0 * delta / a, 1)


def _row_deltas(without_m: dict, with_m: dict) -> dict:
    out: dict = {}
    for field in ("wall_seconds", "input_tokens", "output_tokens",
                  "cache_read", "cache_creation", "tool_uses",
                  "num_turns", "result_chars", "cost_usd"):
        a = without_m.get(field)
        b = with_m.get(field)
        d = _delta(a, b)
        out[field] = {"without": a, "with": b, "delta": d,
                      "pct": _percent(a, d)}
    return out


def _print_summary(rows: list[dict]) -> None:
    # ASCII-only labels — Windows console (cp1251 default) cannot print
    # delta or em-dash glyphs without an encoding workaround.
    headers = ("label", "d_tool_uses", "d_out_tok", "d_cost_usd", "d_wall_s")
    fmt = "{:<32} {:>11} {:>11} {:>12} {:>10}"
    print()
    print(fmt.format(*headers))
    print(fmt.format(*("-" * len(h) for h in headers)))
    for row in rows:
        d = row["deltas"]
        def fmt_delta(field: str, ndigits: int = 0) -> str:
            v = d.get(field, {}).get("delta")
            if v is None:
                return "n/a"
            sign = "+" if v > 0 else ""
            if ndigits == 0:
                return f"{sign}{int(v)}"
            return f"{sign}{v:.{ndigits}f}"
        print(fmt.format(
            row["label"][:32],
            fmt_delta("tool_uses"),
            fmt_delta("output_tokens"),
            fmt_delta("cost_usd", 4),
            fmt_delta("wall_seconds", 1),
        ))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True,
                        help="Free-form tag for this run; used inside the "
                             "output JSON. Conventional values are "
                             "'baseline' and 'after', but any string works "
                             "(e.g. 'after_idf') so multiple post-change "
                             "rounds can coexist on disk.")
    parser.add_argument("--out", type=Path, required=True,
                        help="Aggregated report destination (JSON).")
    parser.add_argument("--only", default=None,
                        help="Optional substring filter on labels — useful "
                             "for re-running a single noisy prompt.")
    parser.add_argument("--continue-on-error", action="store_true",
                        help="Don't bail on the first claude rc!=0; keep "
                             "running the rest of the suite. Off by default "
                             "because silent retries hide real cost.")
    args = parser.parse_args()

    suite = [
        item for item in PROMPT_SUITE
        if (args.only is None or args.only in item[0])
    ]
    if not suite:
        print(f"No prompts matched --only={args.only!r}", file=sys.stderr)
        return 2

    started = time.time()
    rows: list[dict] = []
    failed: list[str] = []
    # Resume: if --out already has rows, keep them and skip those labels.
    # Lets us recover from a crashed mid-suite run without re-paying the API
    # for prompts that already completed cleanly.
    if args.out.is_file():
        try:
            prior = json.loads(args.out.read_text(encoding="utf-8"))
            for r in prior.get("rows", []):
                if (r.get("without", {}).get("rc") == 0
                        and r.get("with", {}).get("rc") == 0):
                    rows.append(r)
        except Exception:
            rows = []
    skip = {r["label"] for r in rows}
    if skip:
        print(f"Resuming — {len(skip)} prompt(s) already in {args.out.name}: "
              f"{sorted(skip)}", flush=True)
    for idx, (label, repo, prompt) in enumerate(suite, start=1):
        if label in skip:
            print(f"[{idx}/{len(suite)}] {label}  (cached, skipped)",
                  flush=True)
            continue
        print(f"[{idx}/{len(suite)}] {label}  ({repo.name})", flush=True)
        if not repo.is_dir():
            print(f"  SKIP — repo not found: {repo}", file=sys.stderr)
            failed.append(label)
            if not args.continue_on_error:
                break
            continue
        # without first, then with — the compare harness default. Same order
        # for every prompt so prompt-cache warmup bias is consistent.
        without = run_claude("without", prompt, repo,
                             env_extra={"WIZARD_GRAPHIFY_SCOUT": "0"})
        if without.rc != 0:
            print(f"  ! claude rc={without.rc} (without) — stderr below",
                  file=sys.stderr)
            print(without.raw_text[-500:], file=sys.stderr)
            failed.append(label)
            if not args.continue_on_error:
                break
        with_hook = run_claude("with", prompt, repo, env_extra={})
        if with_hook.rc != 0:
            print(f"  ! claude rc={with_hook.rc} (with) — stderr below",
                  file=sys.stderr)
            print(with_hook.raw_text[-500:], file=sys.stderr)
            failed.append(label)
            if not args.continue_on_error:
                break
        m_without = extract_metrics(without)
        m_with = extract_metrics(with_hook)
        rows.append({
            "label": label,
            "cwd": str(repo),
            "prompt": prompt,
            "without": m_without,
            "with": m_with,
            "deltas": _row_deltas(m_without, m_with),
        })
        print(f"  without: tool_uses={m_without.get('tool_uses')} "
              f"output={m_without.get('output_tokens')} "
              f"cost=${m_without.get('cost_usd')}", flush=True)
        print(f"  with   : tool_uses={m_with.get('tool_uses')} "
              f"output={m_with.get('output_tokens')} "
              f"cost=${m_with.get('cost_usd')}", flush=True)

    elapsed = time.time() - started
    payload = {
        "phase": args.phase,
        "started_at": int(started),
        "elapsed_seconds": round(elapsed, 1),
        "rows": rows,
        "failed_labels": failed,
        "n_prompts_total": len(suite),
        "n_prompts_completed": len(rows),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    _print_summary(rows)
    print()
    print(f"Wrote {args.out}  ({len(rows)}/{len(suite)} prompts, "
          f"{elapsed:.0f}s wall)")
    if failed:
        print(f"FAILED: {failed}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
