#!/usr/bin/env python3
"""Targeted Windows-friendly CMake build helper.

Defaults to building only C++ targets affected by the current git working tree.
Use --all for the historical broad `cmake --build build` behavior.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

import wizard_server_lifecycle


ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = "build"
DEFAULT_MAX_JOBS = 8


TRANSIENT_LOCK_MARKERS = (
    "permission denied",
    "cannot open compiler generated file",
    "c1083",
)


def default_jobs() -> int:
    raw = os.environ.get("WIZARD_CMAKE_BUILD_JOBS", "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    cpus = os.cpu_count() or 2
    return max(1, min(DEFAULT_MAX_JOBS, max(1, cpus // 2)))


def run_capture(args: list[str], *, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    print("+ " + " ".join(args), flush=True)
    completed = subprocess.run(
        args,
        cwd=str(cwd),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    return completed


def git_lines(args: list[str]) -> list[str]:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(ROOT),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if completed.returncode != 0:
        return []
    return [line.rstrip().replace("\\", "/") for line in completed.stdout.splitlines() if line.strip()]


def changed_files() -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for line in git_lines(["status", "--porcelain=v1", "--untracked-files=normal"]):
        if len(line) < 4:
            continue
        item = line[3:]
        if " -> " in item:
            item = item.rsplit(" -> ", 1)[1]
        item = item.strip().strip('"').replace("\\", "/")
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def is_cpp_file(path: str) -> bool:
    return path.endswith((".cpp", ".cxx", ".cc", ".c", ".h", ".hpp", ".hh", ".rc"))


def infer_targets(paths: list[str]) -> list[str]:
    if not paths:
        return ["wizard_erasmus", "wizard_tests"]
    if not any(is_cpp_file(path) or path in {"CMakeLists.txt", "CMakePresets.json", "vcpkg.json"} for path in paths):
        return []
    if any(path in {"CMakeLists.txt", "CMakePresets.json", "vcpkg.json"} for path in paths):
        return ["wizard_erasmus", "wizard_tests", "wizard_team_app_console", "wizard_team_app", "codex_resume_shim"]

    targets: list[str] = []

    def add(target: str) -> None:
        if target not in targets:
            targets.append(target)

    for path in paths:
        if not is_cpp_file(path):
            continue
        if path == "src/tools/codex_resume_shim.cpp":
            add("codex_resume_shim")
        elif path.startswith("src/team_app/") or path.startswith("tests/unit/team_") or path.startswith("tests/unit/console_"):
            add("wizard_team_app_console")
            add("wizard_team_app")
            add("wizard_tests")
        elif path.startswith("tests/"):
            add("wizard_tests")
        else:
            add("wizard_erasmus")
            add("wizard_tests")
    return targets


def ensure_configured() -> int:
    build_dir = ROOT / BUILD_DIR
    if (build_dir / "CMakeCache.txt").is_file() and (build_dir / "build.ninja").is_file():
        return 0
    return run_capture(["cmake", "--preset", "default"]).returncode


def is_transient_parallel_failure(output: str) -> bool:
    lowered = output.lower()
    return any(marker in lowered for marker in TRANSIENT_LOCK_MARKERS)


def build_target(target: str | None, jobs: int) -> int:
    args = ["cmake", "--build", BUILD_DIR]
    if target:
        args.extend(["--target", target])
    args.extend(["--", f"-j{jobs}"])
    first = run_capture(args)
    if first.returncode == 0:
        return 0
    if jobs > 1 and is_transient_parallel_failure(first.stdout or ""):
        label = target or "all"
        print(f"Detected parallel file-lock failure while building {label}; retrying with -j1.", flush=True)
        retry_args = ["cmake", "--build", BUILD_DIR]
        if target:
            retry_args.extend(["--target", target])
        retry_args.extend(["--", "-j1"])
        return run_capture(retry_args).returncode
    return first.returncode


def targets_rebuild_bridge(targets: list[str]) -> bool:
    return any(target in {"", "wizard_erasmus"} for target in targets)


def stop_bridge_for_rebuild(*, dry_run: bool = False) -> bool:
    running = wizard_server_lifecycle.repo_bridge_processes(ROOT)
    if not running:
        return False
    pids = ", ".join(str(process.pid) for process in running)
    print(f"Stopping wizard_erasmus.exe before bridge rebuild: {pids}", flush=True)
    result = wizard_server_lifecycle.stop_bridge(ROOT, quiet=True, dry_run=dry_run)
    if result != 0:
        raise RuntimeError("failed to stop wizard_erasmus.exe before bridge rebuild")
    return True


def restart_bridge_after_rebuild(*, dry_run: bool = False) -> int:
    print("Restarting wizard_erasmus.exe after successful bridge rebuild.", flush=True)
    return wizard_server_lifecycle.start_bridge(ROOT, quiet=True, dry_run=dry_run)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="Run broad `cmake --build build`.")
    parser.add_argument("--target", action="append", default=[], help="CMake target to build; repeatable.")
    parser.add_argument("--jobs", type=int, default=default_jobs(), help="Parallel build jobs before fallback.")
    parser.add_argument("--ctest", action="store_true", help="Run ctest after successful build.")
    parser.add_argument("--show-plan", action="store_true", help="Print inferred changed files and targets.")
    parser.add_argument("--dry-run", action="store_true", help="Print the build plan without running CMake.")
    parser.add_argument(
        "--no-bridge-restart",
        action="store_true",
        help="Do not stop/restart wizard_erasmus.exe even when rebuilding the bridge target.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    jobs = max(1, args.jobs)
    files = changed_files()
    targets = list(args.target)
    if args.all:
        targets = [""]
    elif not targets:
        targets = infer_targets(files)

    if args.show_plan:
        print("Changed files:")
        for path in files:
            print(f"  {path}")
        print("Build targets:")
        for target in targets:
            print(f"  {target or '(all)'}")
    if args.dry_run:
        return 0

    if not targets:
        print("No C++ build needed for the current changed files.")
        return 0

    bridge_was_running = False
    if targets_rebuild_bridge(targets) and not args.no_bridge_restart:
        try:
            bridge_was_running = stop_bridge_for_rebuild()
        except RuntimeError as exc:
            print(f"Build aborted: {exc}", flush=True)
            return 1

    result = 0
    try:
        configured = ensure_configured()
        if configured != 0:
            result = configured
        else:
            for target in targets:
                result = build_target(target or None, jobs)
                if result != 0:
                    break

        if result == 0 and args.ctest:
            result = run_capture(["ctest", "--test-dir", BUILD_DIR, "--output-on-failure"]).returncode
    finally:
        if bridge_was_running:
            restart_result = restart_bridge_after_rebuild()
            if result == 0 and restart_result != 0:
                result = restart_result
    return result


if __name__ == "__main__":
    raise SystemExit(main())
