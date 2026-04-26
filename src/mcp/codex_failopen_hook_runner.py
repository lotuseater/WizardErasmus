#!/usr/bin/env python3
"""Run an advisory Codex hook and always fail open."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _audit(message: str) -> None:
    try:
        path = Path.home() / ".codex" / "hook_failopen.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(message.rstrip() + "\n")
    except Exception:
        pass


def main() -> int:
    if len(sys.argv) < 2:
        return 0

    script = Path(sys.argv[1])
    payload = sys.stdin.buffer.read()
    env = os.environ.copy()
    env.setdefault("WIZARD_HOOK", "1")

    try:
        proc = subprocess.run(
            [sys.executable, str(script), *sys.argv[2:]],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            timeout=10,
        )
    except Exception as exc:
        _audit(f"{script}: runner exception: {type(exc).__name__}: {exc}")
        return 0

    if proc.stdout:
        try:
            sys.stdout.buffer.write(proc.stdout)
            sys.stdout.buffer.flush()
        except Exception:
            pass
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace")[:2000]
        _audit(f"{script}: exit={proc.returncode}: {stderr}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
