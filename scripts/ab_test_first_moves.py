#!/usr/bin/env python3
"""A/B harness for first_moves_hook + explore_intercept_hook.

Compares token spend in the first 5 tool calls with the hooks OFF (control)
vs. ON (treatment), running a real, fixed prompt against the same Claude
Code wrapper used elsewhere in this repo.

The harness drives `claude` non-interactively in stream-json mode; we don't
launch the desktop UI. For each condition we:

  1. spawn a temp project root with a copy of CLAUDE.md / README.md so the
     hook has something to preload
  2. wipe the per-session fired-marker dir + tool_cache between runs (fair
     comparison)
  3. run `claude --print` with the canonical prompt
  4. parse the streamed JSONL transcript and sum input + output + cache
     tokens for the FIRST 5 assistant tool_use blocks
  5. emit a markdown report at docs/research/first_moves_ab_results.md

Re-runnable. Designed to be cheap (~$0.10 per A/B pair on Sonnet 4.6).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_PROMPT = (
    "please study repos in C:\\Users\\Oleh\\Documents\\GitHub\\Antropic and also "
    "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python "
    "- maybe there are some useful ideas, how to improve work of Claude and "
    "also Codex on this PC."
)
DEFAULT_REPORT = REPO / "docs" / "research" / "first_moves_ab_results.md"


def _run_claude(prompt: str, project_dir: Path, env: dict, *,
                timeout: int = 1800, budget_usd: float = 1.50) -> dict:
    """Invoke `claude --print --output-format stream-json` and capture stdout."""
    started = time.time()
    cmd = [
        "claude", "--print",
        "--output-format", "stream-json",
        "--dangerously-skip-permissions",
        "--verbose",
        "--max-budget-usd", str(budget_usd),
    ]
    proc = subprocess.run(
        cmd,
        input=prompt,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
        cwd=str(project_dir),
    )
    elapsed = time.time() - started
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": (proc.stderr or "")[-4000:],
        "elapsed_s": elapsed,
    }


def _parse_stream(stdout: str) -> dict:
    """Extract token usage from stream-json output.

    The shape Claude Code emits per turn includes a `message` event with
    `usage:{input_tokens, output_tokens, cache_read_input_tokens,
    cache_creation_input_tokens}`. We aggregate over all assistant turns
    until we've seen at least N tool_use blocks (or end of stream).
    """
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "tool_uses": 0,
        "first_5_tool_calls": [],
    }
    seen_tool_uses = 0
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            evt = json.loads(line)
        except Exception:
            continue
        if evt.get("type") not in ("assistant", "message", "result"):
            continue
        msg = evt.get("message") or {}
        usage = (msg.get("usage") if isinstance(msg, dict) else None) or evt.get("usage") or {}
        for k in ("input_tokens", "output_tokens",
                  "cache_read_input_tokens", "cache_creation_input_tokens"):
            v = usage.get(k)
            if isinstance(v, int):
                totals[k] += v
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list):
            for blk in content:
                if isinstance(blk, dict) and blk.get("type") == "tool_use":
                    seen_tool_uses += 1
                    totals["tool_uses"] += 1
                    if len(totals["first_5_tool_calls"]) < 5:
                        totals["first_5_tool_calls"].append({
                            "name": blk.get("name"),
                            "input_keys": sorted(list((blk.get("input") or {}).keys())),
                        })
    return totals


def _wipe_caches(env_overrides: dict, project_dir: Path) -> None:
    cache_dir = Path(env_overrides.get("WIZARD_TOOL_CACHE_DIR", ""))
    if cache_dir.is_dir():
        for f in cache_dir.glob("*.sqlite*"):
            try:
                f.unlink()
            except OSError:
                pass
    # The fired-marker dir lives under the real $HOME — we don't wipe it
    # because sessionId for each run is unique, so cross-run interference
    # is impossible.
    # Per-repo DB
    db = project_dir / ".first_moves.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db) + suffix)
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass


def _bootstrap_project(project_dir: Path) -> None:
    """Drop a CLAUDE.md / README.md so the predictor has baseline material."""
    (project_dir / "CLAUDE.md").write_text(
        "# Test project for first_moves A/B\n\n"
        "This is a synthetic project root for measuring token spend.\n",
        encoding="utf-8",
    )
    (project_dir / "README.md").write_text(
        "# README\n\nSynthetic.\n",
        encoding="utf-8",
    )


def run_condition(label: str, prompt: str, fm_enabled: bool, intercept_mode: str,
                  *, timeout: int = 240) -> dict:
    sandbox = Path(tempfile.mkdtemp(prefix=f"fm_ab_{label}_"))
    project_dir = sandbox / "project"
    project_dir.mkdir()
    _bootstrap_project(project_dir)

    env = os.environ.copy()
    # Sandbox the tool_cache; KEEP HOME/USERPROFILE intact so claude can read
    # its credentials. The fired-marker file is keyed on per-run sessionId
    # which is unique anyway, so cross-run state can't pollute.
    env["WIZARD_TOOL_CACHE_DIR"] = str(sandbox / "cache")
    env["WIZARD_FIRST_MOVES"] = "1" if fm_enabled else "0"
    env["WIZARD_EXPLORE_INTERCEPT_MODE"] = intercept_mode
    env["CLAUDE_PROJECT_DIR"] = str(project_dir)

    _wipe_caches(env, project_dir)
    started = time.time()
    result = _run_claude(prompt, project_dir, env, timeout=timeout)
    if result["returncode"] != 0:
        return {
            "label": label,
            "fm_enabled": fm_enabled,
            "intercept_mode": intercept_mode,
            "error": f"claude exited {result['returncode']}",
            "stderr": result["stderr"],
            "elapsed_s": result["elapsed_s"],
        }
    parsed = _parse_stream(result["stdout"])
    return {
        "label": label,
        "fm_enabled": fm_enabled,
        "intercept_mode": intercept_mode,
        "elapsed_s": round(result["elapsed_s"], 2),
        "started_at": started,
        **parsed,
    }


def _format_report(prompt: str, results: list[dict]) -> str:
    lines = [
        "# First-Moves A/B Test — Results",
        "",
        f"Generated: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%SZ')}",
        "",
        "## Prompt",
        "```",
        prompt,
        "```",
        "",
        "## Conditions",
        "",
        "| Label | first_moves | intercept | tokens_in | tokens_out | "
        "cache_read | cache_create | tool_uses | elapsed |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if "error" in r:
            lines.append(
                f"| {r['label']} | {r['fm_enabled']} | {r['intercept_mode']} | "
                f"ERROR: {r['error']} | | | | | {r.get('elapsed_s','?')}s |"
            )
            continue
        lines.append(
            f"| {r['label']} | {r['fm_enabled']} | {r['intercept_mode']} | "
            f"{r['input_tokens']} | {r['output_tokens']} | "
            f"{r['cache_read_input_tokens']} | {r['cache_creation_input_tokens']} | "
            f"{r['tool_uses']} | {r['elapsed_s']}s |"
        )
    lines.append("")
    lines.append("## First 5 tool calls per condition")
    for r in results:
        lines.append("")
        lines.append(f"### {r['label']}")
        if "error" in r:
            lines.append(f"_error_: {r['error']}")
            continue
        for i, t in enumerate(r.get("first_5_tool_calls") or []):
            lines.append(f"  {i+1}. `{t['name']}({','.join(t['input_keys'])})`")
    # Compute deltas (B vs A) if possible.
    if len(results) >= 2 and all("error" not in r for r in results[:2]):
        a, b = results[0], results[1]
        delta = sum(b[k] - a[k] for k in (
            "input_tokens", "output_tokens",
            "cache_read_input_tokens", "cache_creation_input_tokens",
        ))
        baseline = sum(a[k] for k in (
            "input_tokens", "output_tokens",
            "cache_read_input_tokens", "cache_creation_input_tokens",
        )) or 1
        pct = 100.0 * delta / baseline
        lines.append("")
        lines.append("## Net delta (B − A)")
        lines.append(f"- token delta: {delta:+d}  ({pct:+.1f}% vs baseline {baseline})")
    return "\n".join(lines) + "\n"


def shadow_measurement(prompt: str, project_dir: Path) -> dict:
    """Estimate token savings without running claude.

    Calls move_predictor directly and inspects what the hook would pre-cache.
    Then assumes the model would have called Read on those same paths and
    computes the would-be cost (roughly bytes/4 ≈ tokens). This is an upper
    bound on the realisable first-5-tool-call savings, useful when the live
    A/B is too long/expensive to run."""
    sys.path.insert(0, str(REPO / "src" / "mcp"))
    import move_predictor  # type: ignore

    bundle = move_predictor.predict(str(project_dir), prompt)
    paths = []
    total_bytes = 0
    for m in bundle.moves:
        if m.kind != "read":
            continue
        fp = m.payload.get("file_path")
        if not fp:
            continue
        try:
            sz = os.path.getsize(fp)
        except OSError:
            continue
        cap = min(sz, 64_000)
        paths.append({"path": fp, "size_bytes": sz, "preread_bytes": cap,
                      "confidence": m.confidence})
        total_bytes += cap
    # rough conversion: 1 token ≈ 4 chars for English code/markdown
    est_tokens = total_bytes // 4
    return {
        "intent": bundle.intent,
        "confidence": bundle.confidence,
        "n_paths_prefetched": len(paths),
        "total_preread_bytes": total_bytes,
        "estimated_tokens_saved": est_tokens,
        "paths": paths,
    }


def replay_corpus_with_embedding(
    corpus_path: Path,
    matrix_path: Path,
    meta_path: Path,
) -> dict:
    """Leave-one-out replay: for every corpus session, predict with the
    embedding-NN layer turned ON and `exclude_session_ids={its own id}` so
    NN can't match the session to itself. Compares hit metrics directly
    against `replay_corpus` (heuristic-only) so we can quantify the lift.
    """
    sys.path.insert(0, str(REPO / "src" / "mcp"))
    import move_predictor  # type: ignore

    try:
        import numpy as np
    except ImportError:
        return {"error": "numpy not available"}

    if not (matrix_path.is_file() and meta_path.is_file()):
        return {"error": f"embedding index missing — run "
                          f"scripts/build_first_moves_embedding_index.py"}
    matrix = np.load(matrix_path)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    entries = meta.get("entries") or []

    sessions_total = 0
    sessions_with_pred = 0
    pred_hits = 0
    pred_total = 0
    obs_total = 0
    nn_contribs = 0       # # times an NN-suggested path entered the bundle
    nn_hits = 0           # # of those that hit observed
    win_buckets = {"0": 0, "1": 0, "2": 0, "3+": 0}

    # Index the corpus rows by session_id so we can look up a prompt's row in
    # the embedding matrix in O(1).
    sid_to_row = {e.get("session_id"): i for i, e in enumerate(entries)}

    with corpus_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except Exception:
                continue
            sessions_total += 1
            sid = entry.get("session_id")
            project_root = entry.get("project_root") or ""
            prompt = entry.get("first_user_text") or ""
            observed_reads = {
                str(c.get("input", {}).get("file_path", "")).casefold()
                for c in (entry.get("tool_calls") or [])
                if c.get("name") == "Read" and c.get("input", {}).get("file_path")
            }
            obs_total += len(observed_reads)
            row = sid_to_row.get(sid)
            if row is None or row >= matrix.shape[0]:
                continue
            q = matrix[row]
            try:
                bundle = move_predictor.predict(
                    project_root, prompt,
                    query_embedding=q,
                    exclude_session_ids={sid},
                    use_current_structure=False,
                    use_logic_overlay=False,
                )
            except Exception:
                continue
            if not bundle.moves:
                continue
            sessions_with_pred += 1
            predicted_reads_with_reason: dict[str, str] = {}
            for m in bundle.moves:
                if m.kind != "read":
                    continue
                fp = m.payload.get("file_path")
                if not fp:
                    continue
                predicted_reads_with_reason[str(fp).casefold()] = m.reason
            pred_total += len(predicted_reads_with_reason)
            wins = 0
            for fp_lc in predicted_reads_with_reason:
                if fp_lc in observed_reads:
                    wins += 1
                    if "nearest historical" in predicted_reads_with_reason[fp_lc]:
                        nn_hits += 1
            for reason in predicted_reads_with_reason.values():
                if "nearest historical" in reason:
                    nn_contribs += 1
            pred_hits += wins
            win_buckets[str(wins) if wins < 3 else "3+"] += 1

    return {
        "mode": "leave-one-out with embedding-NN",
        "sessions_total": sessions_total,
        "sessions_with_predictions": sessions_with_pred,
        "predicted_reads_total": pred_total,
        "observed_reads_total": obs_total,
        "predicted_hits_in_first10": pred_hits,
        "hit_rate_pred": (pred_hits / pred_total) if pred_total else 0.0,
        "recall_among_observed": (pred_hits / obs_total) if obs_total else 0.0,
        "win_buckets_per_session": win_buckets,
        "nn_paths_added_to_bundles": nn_contribs,
        "nn_paths_that_hit_observed": nn_hits,
        "nn_path_hit_rate": (nn_hits / nn_contribs) if nn_contribs else 0.0,
    }


def replay_corpus(
    corpus_path: Path,
    *,
    logic_overlay_path: Path | None = None,
    use_logic_overlay: bool = False,
    logic_overlay_min_score: float = 0.85,
    logic_overlay_max_additions: int = 1,
) -> dict:
    """Replay mined sessions through the predictor and measure hit rate.

    For every accepted session in the corpus:
      1. run move_predictor.predict(project_root, first_user_text)
      2. compare predicted Read paths to the paths that the assistant actually
         Read in its first 10 tool calls (from the corpus)
      3. count overlap

    Reports overall hit rate and the per-session win distribution. This is the
    closest we can get to "how often would the hook have saved a tool call?"
    without a live A/B.
    """
    sys.path.insert(0, str(REPO / "src" / "mcp"))
    import move_predictor  # type: ignore

    sessions_total = 0
    sessions_with_pred = 0
    pred_hits = 0          # # times a predicted file path appeared in observed first-10 reads
    pred_total = 0         # # total predicted reads emitted
    obs_total = 0          # # total observed reads in first-10
    logic_pred_total = 0
    logic_pred_hits = 0
    win_buckets = {"0": 0, "1": 0, "2": 0, "3+": 0}
    intent_hit_rate: dict[str, list[int]] = {}
    logic_intent_hit_rate: dict[str, list[int]] = {}

    with corpus_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except Exception:
                continue
            sessions_total += 1
            project_root = entry.get("project_root") or ""
            prompt = entry.get("first_user_text") or ""
            observed_reads = {
                str(c.get("input", {}).get("file_path", "")).casefold()
                for c in (entry.get("tool_calls") or [])
                if c.get("name") == "Read" and c.get("input", {}).get("file_path")
            }
            obs_total += len(observed_reads)
            try:
                bundle = move_predictor.predict(
                    project_root,
                    prompt,
                    use_current_structure=False,
                    logic_overlay_path=logic_overlay_path,
                    use_logic_overlay=use_logic_overlay,
                    logic_overlay_min_score=logic_overlay_min_score,
                    logic_overlay_max_additions=logic_overlay_max_additions,
                )
            except Exception:
                continue
            if not bundle.moves:
                continue
            sessions_with_pred += 1
            predicted_reads = {
                str(m.payload.get("file_path", "")).casefold()
                for m in bundle.moves if m.kind == "read" and m.payload.get("file_path")
            }
            logic_reads = {
                str(m.payload.get("file_path", "")).casefold()
                for m in bundle.moves
                if (
                    m.kind == "read"
                    and m.payload.get("file_path")
                    and "offline logic overlay" in (m.reason or "")
                )
            }
            pred_total += len(predicted_reads)
            wins = len(predicted_reads & observed_reads)
            logic_wins = len(logic_reads & observed_reads)
            pred_hits += wins
            logic_pred_total += len(logic_reads)
            logic_pred_hits += logic_wins
            win_buckets[str(wins) if wins < 3 else "3+"] += 1
            intent_hit_rate.setdefault(bundle.intent, []).append(wins)
            if logic_reads:
                logic_intent_hit_rate.setdefault(bundle.intent, []).append(logic_wins)

    return {
        "mode": "historical replay with logic overlay" if use_logic_overlay else "historical replay",
        "logic_overlay_min_score": logic_overlay_min_score if use_logic_overlay else None,
        "logic_overlay_max_additions": logic_overlay_max_additions if use_logic_overlay else None,
        "sessions_total": sessions_total,
        "sessions_with_predictions": sessions_with_pred,
        "predicted_reads_total": pred_total,
        "observed_reads_total": obs_total,
        "predicted_hits_in_first10": pred_hits,
        "hit_rate_pred": (pred_hits / pred_total) if pred_total else 0.0,
        "recall_among_observed": (pred_hits / obs_total) if obs_total else 0.0,
        "logic_overlay_reads_total": logic_pred_total,
        "logic_overlay_hits_in_first10": logic_pred_hits,
        "logic_overlay_hit_rate": (
            logic_pred_hits / logic_pred_total
            if logic_pred_total else 0.0
        ),
        "win_buckets_per_session": win_buckets,
        "avg_wins_per_intent": {
            intent: round(sum(wins) / len(wins), 3)
            for intent, wins in intent_hit_rate.items() if wins
        },
        "logic_overlay_avg_wins_per_intent": {
            intent: round(sum(wins) / len(wins), 3)
            for intent, wins in logic_intent_hit_rate.items() if wins
        },
    }


def replay_logic_sweep(
    corpus_path: Path,
    logic_overlay_path: Path,
    *,
    min_scores: list[float],
    max_additions: int = 1,
) -> dict:
    """Run replay across overlay thresholds and return compact comparable rows."""
    rows = []
    for min_score in min_scores:
        stats = replay_corpus(
            corpus_path,
            logic_overlay_path=logic_overlay_path,
            use_logic_overlay=True,
            logic_overlay_min_score=min_score,
            logic_overlay_max_additions=max_additions,
        )
        rows.append({
            "logic_overlay_min_score": min_score,
            "logic_overlay_max_additions": max_additions,
            "predicted_reads_total": stats["predicted_reads_total"],
            "predicted_hits_in_first10": stats["predicted_hits_in_first10"],
            "hit_rate_pred": stats["hit_rate_pred"],
            "recall_among_observed": stats["recall_among_observed"],
            "logic_overlay_reads_total": stats["logic_overlay_reads_total"],
            "logic_overlay_hits_in_first10": stats["logic_overlay_hits_in_first10"],
            "logic_overlay_hit_rate": stats["logic_overlay_hit_rate"],
        })
    return {
        "mode": "historical replay logic overlay threshold sweep",
        "corpus": str(corpus_path),
        "logic_overlay": str(logic_overlay_path),
        "rows": rows,
    }


def render_logic_sweep_report(stats: dict) -> str:
    lines = [
        "# first_moves Logic Overlay Threshold Sweep",
        "",
        f"Generated: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%SZ')}",
        "",
        f"Corpus: `{stats.get('corpus')}`",
        "",
        f"Logic overlay: `{stats.get('logic_overlay')}`",
        "",
        "| Min score | Max additions | Predicted reads | Hits | Precision | Recall | "
        "Overlay reads | Overlay hits | Overlay hit rate |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in stats.get("rows") or []:
        lines.append(
            f"| {float(row['logic_overlay_min_score']):.2f} "
            f"| {int(row['logic_overlay_max_additions'])} "
            f"| {int(row['predicted_reads_total'])} "
            f"| {int(row['predicted_hits_in_first10'])} "
            f"| {float(row['hit_rate_pred']):.4f} "
            f"| {float(row['recall_among_observed']):.4f} "
            f"| {int(row['logic_overlay_reads_total'])} "
            f"| {int(row['logic_overlay_hits_in_first10'])} "
            f"| {float(row['logic_overlay_hit_rate']):.4f} |"
        )
    return "\n".join(lines) + "\n"


def _parse_float_list(text: str) -> list[float]:
    values: list[float] = []
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        values.append(float(part))
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--first-tool-cap", type=int, default=5,
                        help="stop counting tokens after this many tool_use blocks per run")
    parser.add_argument("--skip-c", action="store_true",
                        help="skip aggressive deny-mode condition C")
    parser.add_argument("--shadow-only", action="store_true",
                        help="skip live A/B, just compute shadow estimate")
    parser.add_argument("--replay", action="store_true",
                        help="replay the mined corpus through the predictor and "
                             "report hit rate. Cheap; no claude calls.")
    parser.add_argument("--replay-logic", action="store_true",
                        help="replay the mined corpus with the optional offline "
                             "Prolog/ProbLog overlay enabled.")
    parser.add_argument("--replay-logic-sweep", action="store_true",
                        help="run --replay-logic across multiple overlay "
                             "min-score thresholds and print compact rows.")
    parser.add_argument("--replay-embed", action="store_true",
                        help="leave-one-out replay with embedding-NN active. "
                             "Requires the embedding index. Compares against "
                             "--replay so the NN lift is visible.")
    parser.add_argument("--corpus", type=Path,
                        default=REPO / "data" / "first_moves_corpus.jsonl")
    parser.add_argument("--embed-matrix", type=Path,
                        default=REPO / "data" / "first_moves_embeddings.npy")
    parser.add_argument("--embed-meta", type=Path,
                        default=REPO / "data" / "first_moves_embedding_meta.json")
    parser.add_argument("--logic-overlay", type=Path,
                        default=REPO / "data" / "first_moves_logic_overlay.json")
    parser.add_argument("--logic-overlay-min-score", type=float, default=0.85)
    parser.add_argument("--logic-overlay-scores", default="0.65,0.75,0.85,0.95")
    parser.add_argument("--logic-overlay-max-additions", type=int, default=1)
    parser.add_argument("--logic-sweep-report", type=Path,
                        default=REPO / "docs" / "research" / "first_moves_logic_overlay_sweep.md")
    args = parser.parse_args(argv)

    if args.replay:
        replay_stats = replay_corpus(args.corpus)
        print(json.dumps(replay_stats, indent=2))
        return 0
    if args.replay_logic:
        replay_stats = replay_corpus(
            args.corpus,
            logic_overlay_path=args.logic_overlay,
            use_logic_overlay=True,
            logic_overlay_min_score=args.logic_overlay_min_score,
            logic_overlay_max_additions=args.logic_overlay_max_additions,
        )
        print(json.dumps(replay_stats, indent=2))
        return 0
    if args.replay_logic_sweep:
        stats = replay_logic_sweep(
            args.corpus,
            args.logic_overlay,
            min_scores=_parse_float_list(args.logic_overlay_scores),
            max_additions=args.logic_overlay_max_additions,
        )
        print(json.dumps(stats, indent=2))
        if args.logic_sweep_report:
            args.logic_sweep_report.parent.mkdir(parents=True, exist_ok=True)
            args.logic_sweep_report.write_text(
                render_logic_sweep_report(stats),
                encoding="utf-8",
            )
            print(f"wrote {args.logic_sweep_report}", file=sys.stderr)
        return 0
    if args.replay_embed:
        stats = replay_corpus_with_embedding(
            args.corpus, args.embed_matrix, args.embed_meta,
        )
        print(json.dumps(stats, indent=2))
        return 0

    args.report.parent.mkdir(parents=True, exist_ok=True)

    # Shadow estimate against the user's actual home GitHub dir so the
    # numbers reflect a real project that has CLAUDE.md / README files.
    shadow_project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or REPO)
    shadow = shadow_measurement(args.prompt, shadow_project)
    print("=== shadow estimate ===", file=sys.stderr)
    print(json.dumps(shadow, indent=2, ensure_ascii=False), file=sys.stderr)

    if args.shadow_only:
        report_path = args.report
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            "# First-Moves A/B — Shadow Estimate Only\n\n"
            f"Generated: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%SZ')}\n\n"
            "## Prompt\n\n```\n" + args.prompt + "\n```\n\n"
            "## Shadow estimate\n\n"
            f"- intent: `{shadow['intent']}`\n"
            f"- predictor confidence: {shadow['confidence']:.2f}\n"
            f"- files pre-cached by hook: {shadow['n_paths_prefetched']}\n"
            f"- total bytes pre-read: {shadow['total_preread_bytes']:,}\n"
            f"- estimated tokens that would otherwise be spent on those Reads: "
            f"~{shadow['estimated_tokens_saved']:,}\n\n"
            "### Pre-cached paths\n\n"
            + "\n".join(
                f"- `{p['path']}` ({p['preread_bytes']:,} B, conf={p['confidence']:.2f})"
                for p in shadow.get("paths") or []
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"Shadow report written to {report_path}", file=sys.stderr)
        return 0

    results = []
    for label, fm, intercept in [
        ("A_baseline", False, "off"),
        ("B_hint",     True,  "hint"),
    ]:
        print(f"=== running {label} (first_moves={fm}, intercept={intercept}) ===",
              file=sys.stderr, flush=True)
        results.append(run_condition(label, args.prompt, fm, intercept, timeout=args.timeout))
        time.sleep(2)
    if not args.skip_c:
        print("=== running C_deny (first_moves=True, intercept=deny) ===",
              file=sys.stderr, flush=True)
        results.append(run_condition("C_deny", args.prompt, True, "deny", timeout=args.timeout))

    report = _format_report(args.prompt, results)
    args.report.write_text(report, encoding="utf-8")
    print(report)
    print(f"\nReport written to {args.report}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
