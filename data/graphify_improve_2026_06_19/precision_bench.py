#!/usr/bin/env python3
"""Deterministic precision/recall bench: OLD (live hook ranker) vs NEW (v2 candidate).

No `claude -p` spawning. For each eval item {cwd, prompt, needed_files[]} we run the
SAME top-k ranking both hooks would emit and score the ordered candidate list against
the ground-truth needed_files.

  * OLD  = the live hook `graphify_scout_hook.py`. We import its ranking function
           `_select_paths(root, prompt, budget, deadline, boosts)` directly — that is
           exactly what `_handle_user_prompt_submit` emits for shortlist prompts.
  * NEW  = the candidate `graphify_scout_hook_v2.py`. Primary path: import
           `_select_paths_v2(...)` (returns `(paths, EmitMeta)`) with
           WIZARD_GRAPHIFY_SCOUT_V2=1. Fallback path (`--subprocess`): invoke the v2
           script as a real UserPromptSubmit hook process and parse CANDIDATE_PATHS
           out of the emitted <context_pack> block.

Metrics per item (k = WIZARD_GRAPHIFY_SCOUT_BUDGET budget, default 8):
  precision@k = |predicted∩needed| / |predicted|
  recall@k    = |predicted∩needed| / |needed|
  MRR         = 1 / (1-based rank of first needed file in predicted, else 0)
  hit@k       = 1.0 if any needed file appears in predicted top-k else 0.0
Macro-averages = unweighted mean over all scored items, for OLD and NEW on the SAME set.

Path matching: normalized repo-relative (forward slashes, leading "./" stripped,
case-insensitive — Windows). An item with an empty predicted list scores precision 0;
an item with empty needed_files is skipped (recall undefined) but counted in `skipped`.

Run:  py -3.14 precision_bench.py            # direct-import NEW (primary)
      py -3.14 precision_bench.py --subprocess  # subprocess NEW (independent check)
Writes 06_precision_results.json + 06_precision_results.md and prints the macro JSON.
"""
from __future__ import annotations

import argparse
import importlib.util as ilu
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable

# UTF-8 stdout (Windows cp1251 default can't encode em-dashes etc.)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

DATA = Path(r"C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/data/graphify_improve_2026_06_19")
HOOKS = Path(r"C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/src/mcp/hooks")
LIVE_HOOK = HOOKS / "graphify_scout_hook.py"
V2_HOOK = HOOKS / "graphify_scout_hook_v2.py"
EVALSET = DATA / "03_evalset.jsonl"
DONUT = DATA / "04_donut_tasks.jsonl"
OUT_JSON = DATA / "06_precision_results.json"
OUT_MD = DATA / "06_precision_results.md"

BUDGET = 8  # k for precision@k / recall@k / hit@k (matches DEFAULT_PATH_BUDGET)
# Generous per-root pre-warm + per-call deadline so neither ranker's content/mtime
# pass is truncated by accumulated wall-clock across the long-lived module loop.
WARM_DEADLINE_SECONDS = 120.0
CALL_DEADLINE_SECONDS = 30.0


def _load_module(name: str, path: Path):
    spec = ilu.spec_from_file_location(name, str(path))
    mod = ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _norm(p: str) -> str:
    """Normalize a repo-relative path for set comparison: backslash->slash,
    strip a leading './', drop surrounding whitespace, lowercase (Windows)."""
    s = str(p).strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.lower()


def _load_items() -> list[dict]:
    items: list[dict] = []
    for src in (EVALSET, DONUT):
        if not src.is_file():
            continue
        for line in src.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            cwd = row.get("cwd")
            prompt = row.get("prompt")
            needed = row.get("needed_files") or []
            if not cwd or not prompt:
                continue
            items.append({
                "cwd": cwd,
                "prompt": prompt,
                "needed_files": [str(n) for n in needed if isinstance(n, str)],
                "source": src.name,
            })
    return items


def _score(predicted: list[str], needed: list[str]) -> dict:
    """precision@k / recall@k / MRR / hit@k for one item. Caller guarantees
    `needed` is non-empty (empty-needed items are skipped upstream)."""
    pred_norm = [_norm(p) for p in predicted]
    need_set = {_norm(n) for n in needed}
    # de-dup predicted preserving order (rank for MRR uses first occurrence)
    seen: set[str] = set()
    pred_unique: list[str] = []
    for p in pred_norm:
        if p and p not in seen:
            seen.add(p)
            pred_unique.append(p)
    inter = [p for p in pred_unique if p in need_set]
    n_pred = len(pred_unique)
    precision = (len(set(pred_unique) & need_set) / n_pred) if n_pred else 0.0
    recall = len(set(pred_unique) & need_set) / len(need_set)
    mrr = 0.0
    for idx, p in enumerate(pred_unique, start=1):
        if p in need_set:
            mrr = 1.0 / idx
            break
    hit = 1.0 if inter else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "mrr": mrr,
        "hit": hit,
        "n_predicted": n_pred,
        "n_needed": len(need_set),
        "n_intersect": len(set(pred_unique) & need_set),
    }


def _macro(per_item: list[dict]) -> dict:
    n = len(per_item)
    if n == 0:
        return {"precision_at_8": 0.0, "recall_at_8": 0.0, "mrr": 0.0,
                "hit_at_8": 0.0, "n_items": 0}
    return {
        "precision_at_8": round(sum(d["precision"] for d in per_item) / n, 4),
        "recall_at_8": round(sum(d["recall"] for d in per_item) / n, 4),
        "mrr": round(sum(d["mrr"] for d in per_item) / n, 4),
        "hit_at_8": round(sum(d["hit"] for d in per_item) / n, 4),
        "n_items": n,
    }


# --- NEW via subprocess (independent check; parses CANDIDATE_PATHS) ----------
def _predict_v2_subprocess(cwd: str, prompt: str) -> list[str]:
    """Run the v2 hook as a real UserPromptSubmit process and parse the
    candidate paths out of its <context_pack> block. Disables the on-disk
    inventory cache so each call walks fresh (no cross-run staleness), forces
    v2 ON, and routes the emissions log to a throwaway temp file so the bench
    never pollutes the real GOLD emissions.log."""
    event = json.dumps({
        "hook_event_name": "UserPromptSubmit",
        "prompt": prompt,
        "cwd": cwd,
        "session_id": "precision_bench",
    })
    env = dict(os.environ)
    env["WIZARD_GRAPHIFY_SCOUT_V2"] = "1"
    env["WIZARD_GRAPHIFY_SCOUT"] = "1"
    env["WIZARD_GRAPHIFY_SCOUT_BUDGET"] = str(BUDGET)
    env["WIZARD_GRAPHIFY_SCOUT_LOG_PATH"] = str(DATA / "_bench_emissions_scratch.log")
    try:
        proc = subprocess.run(
            [sys.executable, str(V2_HOOK)],
            input=event, capture_output=True, text=True, env=env,
            cwd=cwd, timeout=60,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    return _parse_candidate_paths(proc.stdout)


def _parse_candidate_paths(stdout: str) -> list[str]:
    """Extract '- <path>' lines from a <context_pack> block (CANDIDATE_PATHS,
    EXACT_MATCH, advisory, or RECENT_CANDIDATE_PATHS — all use the same
    per-path '- ' line format)."""
    out: list[str] = []
    in_pack = False
    started = False
    for raw in stdout.splitlines():
        line = raw.rstrip()
        low = line.lower()
        if "<context_pack" in low:
            in_pack = True
            continue
        if "</context_pack>" in low:
            break
        if not in_pack:
            continue
        # path list begins after the CANDIDATE_PATHS/EXACT_MATCH/RECENT header
        if ("candidate_paths" in low or "exact_match" in low
                or "recent_candidate_paths" in low):
            started = True
            continue
        if started and line.startswith("- "):
            out.append(line[2:].strip())
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subprocess", action="store_true",
                    help="compute NEW via v2 subprocess (parse CANDIDATE_PATHS) "
                         "instead of importing _select_paths_v2 directly")
    args = ap.parse_args()

    live = _load_module("gs_live_bench", LIVE_HOOK)
    v2 = _load_module("gs_v2_bench", V2_HOOK)

    items = _load_items()
    roots = {it["cwd"] for it in items if Path(it["cwd"]).is_dir()}

    # Pre-warm BOTH modules' per-root inventory + IDF cache with a generous
    # deadline. The on-disk cache (TTL 300s) then serves the per-item calls so
    # a later cold walk can't get truncated by accumulated wall-clock and
    # falsely diverge. (Same discipline as _v2_identity_test.py.)
    for r in roots:
        far = time.monotonic() + WARM_DEADLINE_SECONDS
        try:
            live._project_inventory(Path(r), far)
        except Exception:
            pass
        try:
            v2._project_inventory(Path(r), far)
        except Exception:
            pass

    old_items: list[dict] = []
    new_items: list[dict] = []
    per_item_rows: list[dict] = []
    skipped = 0
    advisory_count = 0

    for it in items:
        cwd = it["cwd"]
        prompt = it["prompt"]
        needed = it["needed_files"]
        root = Path(cwd)
        if not root.is_dir():
            skipped += 1
            continue
        if not needed:
            # recall undefined with no ground truth -> exclude from macro
            skipped += 1
            continue

        # boosts exactly as the live hook builds them at the _select_paths call site
        try:
            boosts = live._DEFAULT_OPERATIONAL_BOOSTS + live._load_extra_boosts(root)
        except Exception:
            boosts = live._DEFAULT_OPERATIONAL_BOOSTS

        # ---- OLD: live ranker (v2 master off, just in case shared env leaks) ----
        os.environ["WIZARD_GRAPHIFY_SCOUT_V2"] = "0"
        try:
            old_pred = live._select_paths(
                root, prompt, BUDGET,
                time.monotonic() + CALL_DEADLINE_SECONDS, boosts,
            )
        except Exception:
            old_pred = []
        if not isinstance(old_pred, list):
            old_pred = []

        # ---- NEW: v2 ranker ----
        gate_mode = ""
        confidence = None
        if args.subprocess:
            new_pred = _predict_v2_subprocess(cwd, prompt)
            gate_mode = "(subprocess)"
        else:
            os.environ["WIZARD_GRAPHIFY_SCOUT_V2"] = "1"
            try:
                res = v2._select_paths_v2(
                    root, prompt, BUDGET,
                    time.monotonic() + CALL_DEADLINE_SECONDS, boosts,
                )
                new_pred, meta = res
                gate_mode = getattr(meta, "gate_mode", "")
                confidence = getattr(meta, "confidence", None)
            except Exception:
                new_pred = []
            if not isinstance(new_pred, list):
                new_pred = []
        if gate_mode == "advisory":
            advisory_count += 1

        old_s = _score(old_pred, needed)
        new_s = _score(new_pred, needed)
        old_items.append(old_s)
        new_items.append(new_s)
        per_item_rows.append({
            "cwd": cwd,
            "source": it["source"],
            "prompt": prompt[:160].replace("\n", " "),
            "n_needed": len(needed),
            "old": {**old_s, "predicted": old_pred},
            "new": {**new_s, "predicted": new_pred,
                    "gate_mode": gate_mode,
                    "confidence": (round(confidence, 4)
                                   if isinstance(confidence, (int, float)) else None)},
        })

    old_macro = _macro(old_items)
    new_macro = _macro(new_items)

    # per-source breakdown (donut vs evalset) for context
    def _by_source(rows: list[dict], which: str) -> dict:
        out: dict = {}
        srcs = sorted({r["source"] for r in rows})
        for s in srcs:
            sub = [r[which] for r in rows if r["source"] == s]
            out[s] = _macro(sub)
        return out

    results = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "method": ("direct-import" if not args.subprocess else "subprocess"),
        "k": BUDGET,
        "n_items_scored": len(per_item_rows),
        "n_skipped": skipped,
        "new_advisory_gate_items": advisory_count,
        "old": old_macro,
        "new": new_macro,
        "delta": {
            "precision_at_8": round(new_macro["precision_at_8"] - old_macro["precision_at_8"], 4),
            "recall_at_8": round(new_macro["recall_at_8"] - old_macro["recall_at_8"], 4),
            "mrr": round(new_macro["mrr"] - old_macro["mrr"], 4),
            "hit_at_8": round(new_macro["hit_at_8"] - old_macro["hit_at_8"], 4),
        },
        "old_by_source": _by_source(per_item_rows, "old"),
        "new_by_source": _by_source(per_item_rows, "new"),
        "per_item": per_item_rows,
    }

    OUT_JSON.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_md(results)

    # primary return value: macro-averages only
    macro_only = {"old": old_macro, "new": new_macro}
    print(json.dumps(macro_only, ensure_ascii=False))
    return 0


def _write_md(results: dict) -> None:
    old = results["old"]
    new = results["new"]
    d = results["delta"]

    def row(metric_label: str, key: str) -> str:
        o = old[key]
        n = new[key]
        delta = d[key]
        return f"| {metric_label} | {o:.4f} | {n:.4f} | {delta:+.4f} |"

    lines: list[str] = []
    lines.append("# 06 — Precision/Recall Bench: OLD (live hook) vs NEW (v2 candidate)")
    lines.append("")
    lines.append(f"Generated: {results['generated']} • method: **{results['method']}** "
                 f"(no `claude -p` spawning) • k = {results['k']}")
    lines.append("")
    lines.append(f"- Items scored: **{results['n_items_scored']}** "
                 f"(skipped {results['n_skipped']}: missing cwd or empty needed_files)")
    lines.append(f"- NEW emitted an **advisory** gate on {results['new_advisory_gate_items']} items "
                 f"(confidence-softening; rest enforce)")
    lines.append("- OLD = live `graphify_scout_hook.py` `_select_paths(...)` ranking "
                 "(what the hook emits for shortlist prompts).")
    lines.append("- NEW = candidate `graphify_scout_hook_v2.py` `_select_paths_v2(...)` "
                 "ranking (WIZARD_GRAPHIFY_SCOUT_V2=1).")
    lines.append("")
    lines.append("## Macro-averages")
    lines.append("")
    lines.append("| metric | OLD | NEW | Δ (NEW−OLD) |")
    lines.append("|--------|-----|-----|-------------|")
    lines.append(row("precision@8", "precision_at_8"))
    lines.append(row("recall@8", "recall_at_8"))
    lines.append(row("MRR", "mrr"))
    lines.append(row("hit@8", "hit_at_8"))
    lines.append("")
    lines.append("## Per-source breakdown")
    lines.append("")
    obs = results["old_by_source"]
    nbs = results["new_by_source"]
    for src in sorted(set(obs) | set(nbs)):
        om = obs.get(src, {})
        nm = nbs.get(src, {})
        lines.append(f"### {src}  (n={om.get('n_items', nm.get('n_items', 0))})")
        lines.append("")
        lines.append("| metric | OLD | NEW |")
        lines.append("|--------|-----|-----|")
        for label, key in (("precision@8", "precision_at_8"), ("recall@8", "recall_at_8"),
                           ("MRR", "mrr"), ("hit@8", "hit_at_8")):
            lines.append(f"| {label} | {om.get(key, 0.0):.4f} | {nm.get(key, 0.0):.4f} |")
        lines.append("")
    lines.append("## Notes")
    lines.append("")
    lines.append("- Path matching: normalized repo-relative, forward slashes, "
                 "case-insensitive (Windows), leading `./` stripped.")
    lines.append("- precision@8 = |pred∩needed|/|pred| ; recall@8 = |pred∩needed|/|needed| ; "
                 "MRR = 1/(rank of first needed) ; hit@8 = any needed in top-8.")
    lines.append("- Macro = unweighted mean across scored items. Same eval set for OLD and NEW.")
    lines.append(f"- Full per-item predictions + scores: `{OUT_JSON.name}`.")
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # fail-loud for the bench (not a production hook)
        sys.stderr.write(f"precision_bench error: {exc!r}\n")
        sys.exit(1)
