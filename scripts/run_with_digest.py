#!/usr/bin/env python3
"""Run a command while returning only a compact stdout/stderr digest.

The full stdout/stderr streams are written to local log files. The JSON printed
to stdout is intentionally small enough to paste into an agent turn without
dragging the whole command output through the conversation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any


_FILE_RE = re.compile(
    r"\b[\w./\\:-]+\.(?:py|ts|tsx|js|jsx|json|md|txt|toml|yaml|yml|cpp|c|h|hpp|cs|rs|java|kt|swift|log)\b",
    re.IGNORECASE,
)

_PASS_SIGNAL_RE = re.compile(r"\b(?:passed|success|ok)\b|\bpass\s*:", re.IGNORECASE)
_ZERO_STATUS_PATTERNS = {
    "errors": (
        re.compile(r"\b0\s+errors?\b", re.IGNORECASE),
        re.compile(r"\bno\s+errors?\b", re.IGNORECASE),
        re.compile(r"\bwithout\s+errors?\b", re.IGNORECASE),
    ),
    "failures": (
        re.compile(r"\b0\s+(?:failed|failures?)\b", re.IGNORECASE),
        re.compile(r"\bfailed\s*:\s*0\b", re.IGNORECASE),
        re.compile(r"\bno\s+(?:failed|failures?)\b", re.IGNORECASE),
        re.compile(r"\bwithout\s+failures?\b", re.IGNORECASE),
    ),
    "warnings": (
        re.compile(r"\b0\s+warnings?\b", re.IGNORECASE),
        re.compile(r"\bno\s+warnings?\b", re.IGNORECASE),
        re.compile(r"\bwithout\s+warnings?\b", re.IGNORECASE),
    ),
}


def _remove_zero_status_forms(text: str, category: str) -> str:
    cleaned = text
    for pattern in _ZERO_STATUS_PATTERNS[category]:
        cleaned = pattern.sub("", cleaned)
    return cleaned


def _has_error_signal(line: str) -> bool:
    lowered = line.lower()
    if any(token in lowered for token in ("exception", "traceback", "fatal", "panic", "assertionerror")):
        return True
    if re.search(r"\b[1-9]\d*\s+errors?\b", lowered):
        return True
    return bool(re.search(r"\berrors?\b", _remove_zero_status_forms(lowered, "errors")))


def _has_failure_signal(line: str) -> bool:
    lowered = line.lower()
    if "assertion" in lowered:
        return True
    if re.search(r"\b[1-9]\d*\s+(?:failed|failures?)\b", lowered):
        return True
    if re.search(r"\bfailed\s*:\s*[1-9]\d*\b", lowered):
        return True
    return bool(re.search(r"\b(?:fail|failed|failure|failures)\b", _remove_zero_status_forms(lowered, "failures")))


def _has_warning_signal(line: str) -> bool:
    lowered = line.lower()
    if re.search(r"\b[1-9]\d*\s+warnings?\b", lowered):
        return True
    return bool(re.search(r"\bwarnings?\b", _remove_zero_status_forms(lowered, "warnings")))


def _slug(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", (text or "").strip()).strip("-")
    return slug[:60] or "command"


def _collapse_line(text: str, limit: int = 220) -> str:
    collapsed = re.sub(r"\s+", " ", (text or "").strip())
    return collapsed[:limit]


def _signal_flags(line: str) -> dict[str, bool]:
    lowered = line.lower()
    return {
        "errors": _has_error_signal(line),
        "failures": _has_failure_signal(line),
        "warnings": _has_warning_signal(line),
        "passes": bool(_PASS_SIGNAL_RE.search(line)),
        "build_or_test": any(token in lowered for token in ("build", "test", "pytest", "ctest", "cargo test")),
    }


def _popen_kwargs_for_tree() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def _kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    except OSError:
        proc.kill()


def summarize_log(path: Path, *, max_signals: int = 8, max_files: int = 8) -> dict[str, Any]:
    counts = {
        "errors": 0,
        "failures": 0,
        "warnings": 0,
        "passes": 0,
        "build_or_test": 0,
    }
    head: list[str] = []
    tail: deque[str] = deque(maxlen=3)
    signals: list[str] = []
    files: list[str] = []
    digest = hashlib.sha256()
    line_count = 0

    try:
        byte_count = path.stat().st_size
    except OSError:
        return {
            "path": str(path),
            "exists": False,
            "byte_count": 0,
            "line_count": 0,
            "sha256": "",
            "head": [],
            "tail": [],
            "signals": [],
            "signal_counts": counts,
            "files": [],
        }

    with path.open("rb") as handle:
        for raw_line in handle:
            digest.update(raw_line)
            line_count += 1
            text = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            collapsed = _collapse_line(text)
            if collapsed:
                if len(head) < 3:
                    head.append(collapsed)
                tail.append(collapsed)
            flags = _signal_flags(text)
            if any(flags.values()):
                for key, active in flags.items():
                    if active:
                        counts[key] += 1
                if collapsed and collapsed not in signals and len(signals) < max_signals:
                    signals.append(collapsed)
            if len(files) >= max_files:
                continue
            for match in _FILE_RE.finditer(text):
                if len(files) >= max_files:
                    break
                found = _collapse_line(match.group(0), 140)
                if found and found not in files:
                    files.append(found)

    return {
        "path": str(path),
        "exists": True,
        "byte_count": byte_count,
        "line_count": line_count,
        "sha256": digest.hexdigest(),
        "head": head,
        "tail": list(tail),
        "signals": signals,
        "signal_counts": counts,
        "files": files,
    }


def run_with_digest(
    command: list[str],
    *,
    cwd: str | None = None,
    output_root: Path | None = None,
    label: str = "",
    timeout_seconds: float = 120.0,
) -> dict[str, Any]:
    if not command:
        raise ValueError("command is required")

    started = time.time()
    run_cwd = str(Path(cwd or os.getcwd()).resolve())
    root = output_root or Path(os.environ.get("WIZARD_DIGEST_DIR", "logs/output-digests"))
    if not root.is_absolute():
        root = Path(run_cwd) / root
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = root / f"{stamp}-{_slug(label or command[0])}-{os.getpid()}"
    run_dir.mkdir(parents=True, exist_ok=True)

    stdout_path = run_dir / "stdout.log"
    stderr_path = run_dir / "stderr.log"
    timed_out = False
    spawn_error = ""
    return_code = -1

    with stdout_path.open("wb") as stdout_file, stderr_path.open("wb") as stderr_file:
        try:
            proc = subprocess.Popen(
                command,
                cwd=run_cwd,
                stdout=stdout_file,
                stderr=stderr_file,
                shell=False,
                **_popen_kwargs_for_tree(),
            )
        except OSError as exc:
            spawn_error = f"{type(exc).__name__}: {exc}"
            stderr_file.write(f"Failed to start command: {spawn_error}\n".encode("utf-8"))
        else:
            try:
                return_code = proc.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_process_tree(proc)
                return_code = proc.wait()
                stderr_file.write(f"\nTimed out after {timeout_seconds:g}s\n".encode("utf-8"))

    duration_sec = round(time.time() - started, 3)
    result: dict[str, Any] = {
        "status": "spawn_error" if spawn_error else "timeout" if timed_out else "ok",
        "return_code": return_code,
        "timed_out": timed_out,
        "spawn_error": spawn_error,
        "duration_sec": duration_sec,
        "command": command,
        "cwd": run_cwd,
        "artifact_dir": str(run_dir),
        "stdout": summarize_log(stdout_path),
        "stderr": summarize_log(stderr_path),
    }
    digest_path = run_dir / "digest.json"
    digest_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    result["digest_path"] = str(digest_path)
    return result


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="", help="short label used in the artifact directory name")
    parser.add_argument("--cwd", default="", help="working directory for the command")
    parser.add_argument("--output-root", default="", help="directory for stdout/stderr/digest artifacts")
    parser.add_argument("--timeout", type=float, default=120.0, help="timeout in seconds")
    parser.add_argument(
        "--propagate-exit-code",
        action="store_true",
        help="exit with the wrapped command's return code instead of 0",
    )
    parser.add_argument("command", nargs=argparse.REMAINDER, help="command to run, usually after --")
    args = parser.parse_args(argv)
    if args.command and args.command[0] == "--":
        args.command = args.command[1:]
    if not args.command:
        parser.error("command is required; pass it after --")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv if argv is not None else sys.argv[1:]))
    output_root = Path(args.output_root).expanduser() if args.output_root else None
    result = run_with_digest(
        list(args.command),
        cwd=args.cwd or None,
        output_root=output_root,
        label=args.label,
        timeout_seconds=float(args.timeout),
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.propagate_exit_code:
        return int(result.get("return_code") or 0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
