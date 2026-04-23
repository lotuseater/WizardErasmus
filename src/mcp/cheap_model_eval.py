#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path

import task_family_store


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _run_codex(prompt: str, model: str, effort: str) -> tuple[int, str]:
    codex_exe = shutil.which("codex") or shutil.which("codex.cmd")
    if not codex_exe:
        raise FileNotFoundError("Could not resolve codex executable on PATH.")
    started = time.perf_counter()
    proc = subprocess.run(
        [
            codex_exe,
            "exec",
            "-m",
            model,
            "-c",
            f'reasoning_effort="{effort}"',
            "--skip-git-repo-check",
            prompt,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    output = (proc.stdout or "").strip()
    if not output and proc.stderr:
        output = proc.stderr.strip()
    return elapsed_ms, output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate cheap vs strong Codex lanes for bounded routing families.")
    parser.add_argument("--family", required=True)
    parser.add_argument("--prompt")
    parser.add_argument("--prompt-file")
    parser.add_argument("--cheap-model", default="gpt-5.4-mini")
    parser.add_argument("--cheap-effort", default="low")
    parser.add_argument("--strong-model", default="gpt-5.4")
    parser.add_argument("--strong-effort", default="high")
    parser.add_argument("--verdict", choices=["pass", "fail", "inconclusive"], default="inconclusive")
    parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)
    prompt = args.prompt or ""
    if args.prompt_file:
        prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    if not prompt.strip():
        parser.error("one of --prompt or --prompt-file is required")

    cheap_ms, cheap_output = _run_codex(prompt, args.cheap_model, args.cheap_effort)
    strong_ms, strong_output = _run_codex(prompt, args.strong_model, args.strong_effort)

    task_family_store.record_eval_run(
        provider="codex",
        family_id=args.family,
        cheap_model=args.cheap_model,
        cheap_effort=args.cheap_effort,
        strong_model=args.strong_model,
        strong_effort=args.strong_effort,
        prompt=prompt,
        cheap_output=cheap_output,
        strong_output=strong_output,
        cheap_ms=cheap_ms,
        strong_ms=strong_ms,
        verdict=args.verdict,
        notes=args.notes,
    )

    print(
        json.dumps(
            {
                "family": args.family,
                "cheap_model": args.cheap_model,
                "cheap_effort": args.cheap_effort,
                "strong_model": args.strong_model,
                "strong_effort": args.strong_effort,
                "cheap_ms": cheap_ms,
                "strong_ms": strong_ms,
                "cheap_output": cheap_output,
                "strong_output": strong_output,
                "stored_db": str(task_family_store._routing_db_path()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
