#!/usr/bin/env python3
"""Start and stop this repo's wizard_erasmus bridge process."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class WizardProcess:
    pid: int
    executable_path: Path | None
    command_line: str


def bridge_binary(repo_root: Path = ROOT) -> Path:
    return repo_root / "build" / "wizard_erasmus.exe"


def bridge_config(repo_root: Path = ROOT) -> Path:
    return repo_root / "config" / "default.yaml"


def _norm_path(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _process_query_script() -> str:
    return (
        "$rows = Get-CimInstance Win32_Process -Filter \"Name='wizard_erasmus.exe'\" "
        "| Select-Object ProcessId,ExecutablePath,CommandLine; "
        "$rows | ConvertTo-Json -Compress"
    )


def query_wizard_processes() -> list[WizardProcess]:
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            _process_query_script(),
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        return []
    try:
        raw = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return []
    rows = raw if isinstance(raw, list) else [raw]
    processes: list[WizardProcess] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            pid = int(row.get("ProcessId"))
        except (TypeError, ValueError):
            continue
        executable = row.get("ExecutablePath")
        processes.append(
            WizardProcess(
                pid=pid,
                executable_path=Path(executable) if executable else None,
                command_line=str(row.get("CommandLine") or ""),
            )
        )
    return processes


def is_repo_bridge_process(process: WizardProcess, repo_root: Path = ROOT) -> bool:
    target = _norm_path(bridge_binary(repo_root))
    if process.executable_path and _norm_path(process.executable_path) == target:
        return True
    command_line = process.command_line.lower()
    return bool(command_line and target.lower() in command_line)


def repo_bridge_processes(repo_root: Path = ROOT) -> list[WizardProcess]:
    return [p for p in query_wizard_processes() if is_repo_bridge_process(p, repo_root)]


def terminate_process_tree(pid: int, *, dry_run: bool = False) -> int:
    if dry_run:
        return 0
    completed = subprocess.run(
        ["taskkill", "/F", "/T", "/PID", str(pid)],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    return completed.returncode


def stop_bridge(repo_root: Path = ROOT, *, quiet: bool = False, dry_run: bool = False) -> int:
    processes = repo_bridge_processes(repo_root)
    if not processes:
        if not quiet:
            print("No Wizard bridge server processes found.")
        return 0
    failures = 0
    for process in processes:
        if not quiet:
            print(f"Stopping Wizard bridge server process {process.pid}...")
        result = terminate_process_tree(process.pid, dry_run=dry_run)
        if result != 0:
            failures += 1
    if failures:
        print(f"Failed to stop {failures} Wizard bridge server process(es).")
        return 1
    if not quiet:
        action = "Would stop" if dry_run else "Stopped"
        print(f"{action} {len(processes)} Wizard bridge server process(es).")
    return 0


def start_bridge(repo_root: Path = ROOT, *, quiet: bool = False, dry_run: bool = False) -> int:
    running = repo_bridge_processes(repo_root)
    if running:
        if not quiet:
            pids = ", ".join(str(process.pid) for process in running)
            print(f"Wizard bridge server already running: {pids}")
        return 0
    binary = bridge_binary(repo_root)
    if not binary.is_file():
        print(f"Error: {binary} not found. Please build wizard_erasmus first.")
        return 1
    args = [str(binary), "--server-only"]
    config = bridge_config(repo_root)
    if config.is_file():
        args.extend(["--config", str(config)])
    if dry_run:
        if not quiet:
            print("+ " + " ".join(args))
        return 0
    subprocess.Popen(
        args,
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0),
    )
    if not quiet:
        print("Wizard bridge server started.")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("start", "stop", "restart"))
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-pause", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    repo_root = args.repo_root.resolve()
    if args.command == "stop":
        return stop_bridge(repo_root, quiet=args.quiet, dry_run=args.dry_run)
    if args.command == "start":
        return start_bridge(repo_root, quiet=args.quiet, dry_run=args.dry_run)
    stop_result = stop_bridge(repo_root, quiet=args.quiet, dry_run=args.dry_run)
    if stop_result != 0:
        return stop_result
    return start_bridge(repo_root, quiet=args.quiet, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
