#!/usr/bin/env python3
"""Close all running Team App windows, rebuild, and restore the closed sessions."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable


SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
IS_WINDOWS = os.name == "nt"
APP_EXE_NAME = "wizard_team_app.exe" if IS_WINDOWS else "wizard_team_app"
WM_CLOSE = 0x0010


@dataclass
class SavedInstance:
    pid: int
    state_path: str = ""
    session_title: str = ""
    project_path: str = ""
    phase: str = ""


def run_artifact_root() -> Path:
    override = os.environ.get("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", "").strip()
    if override:
        return Path(os.path.expandvars(os.path.expanduser(override))).resolve()
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA", "").strip()
        if local:
            return Path(local).resolve() / "wizard_team_app" / "runs"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "wizard_team_app" / "runs"
    xdg_state_home = os.environ.get("XDG_STATE_HOME", "").strip()
    if xdg_state_home:
        return Path(xdg_state_home).resolve() / "wizard_team_app" / "runs"
    return Path.home() / ".local" / "state" / "wizard_team_app" / "runs"


def manifest_path() -> Path:
    return run_artifact_root().parent / "saved_instances.json"


def build_output_path(repo_root: Path) -> Path:
    return repo_root / "build" / APP_EXE_NAME


def backup_output_path(repo_root: Path) -> Path:
    return repo_root / "build" / ("wizard_team_app.prev.exe" if IS_WINDOWS else "wizard_team_app.prev")


def build_log_path(repo_root: Path) -> Path:
    return repo_root / "build" / "rebuild_team_app.log"


def build_dir_path(repo_root: Path) -> Path:
    return repo_root / "build"


def build_tree_has_generator_outputs(build_dir: Path) -> bool:
    if not build_dir.exists():
        return False
    markers = [build_dir / "build.ninja", build_dir / "Makefile"]
    if any(marker.exists() for marker in markers):
        return True
    return any(build_dir.glob("*.sln"))


def is_broken_build_tree(build_dir: Path, log_path: Path | None = None) -> bool:
    if not build_dir.exists():
        return False
    has_cache = (build_dir / "CMakeCache.txt").is_file()
    has_cmakefiles = (build_dir / "CMakeFiles").is_dir()
    if (has_cache or has_cmakefiles) and not build_tree_has_generator_outputs(build_dir):
        return True
    if log_path and log_path.is_file():
        try:
            lower = log_path.read_text(encoding="utf-8", errors="replace").lower()
        except OSError:
            return False
        broken_markers = (
            "not a cmake build directory",
            "generator: build tool execution failed",
            "cmake_make_program is not set",
            "could not load cache",
        )
        if any(marker in lower for marker in broken_markers):
            return True
    return False


def clean_broken_build_tree(repo_root: Path) -> bool:
    build_dir = build_dir_path(repo_root)
    if not build_dir.exists():
        return False
    shutil.rmtree(build_dir, ignore_errors=True)
    return not build_dir.exists()


def summarize_build_failure(log_path: Path) -> list[str]:
    if not log_path.is_file():
        return []
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    lower = text.lower()
    summary: list[str] = []
    if "lnk1180" in lower or "insufficient disk space" in lower:
        summary.append("Probable cause: linker ran out of disk space.")
        summary.append("Action: free disk space on the build drive and retry the rebuild.")
    if "lnk1168" in lower or "cannot open" in lower and ".exe for writing" in lower:
        summary.append("Probable cause: build output executable is still running or locked.")
        summary.append("Action: close the running Team App or other process holding the exe, then retry.")
    if "cmake" in lower and "error" in lower and not summary:
        summary.append("Probable cause: cmake configure/build failed. Check the rebuild log for the first error.")
    return summary


def default_parallel_jobs() -> int:
    raw = os.environ.get("WIZARD_CMAKE_BUILD_JOBS", "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    cpus = os.cpu_count() or 2
    return max(1, min(8, max(1, cpus // 2)))


def is_transient_parallel_build_failure(log_path: Path) -> bool:
    if not log_path.is_file():
        return False
    try:
        lower = log_path.read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return False
    return (
        "permission denied" in lower
        and (
            "cannot open compiler generated file" in lower
            or "fatal error c1083" in lower
        )
    )


def cmake_build_command(target: str, jobs: int) -> list[str]:
    return ["cmake", "--build", "build", "--target", target, "--", f"-j{max(1, jobs)}"]


def load_state_metadata(state_path: Path) -> dict:
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def find_running_instances() -> list[int]:
    if not IS_WINDOWS:
        return []
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", f"IMAGENAME eq {APP_EXE_NAME}", "/FO", "CSV", "/NH"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError:
        return []
    pids: list[int] = []
    for line in out.strip().splitlines():
        parts = line.strip('"').split('","')
        if len(parts) < 2:
            continue
        try:
            pids.append(int(parts[1]))
        except ValueError:
            continue
    return pids


def find_session_restore_for_pid(pid: int, runs_root: Path | None = None) -> Path | None:
    root = runs_root or run_artifact_root()
    if not root.is_dir():
        return None
    best: Path | None = None
    best_mtime = -1.0
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        parts = entry.name.split("_")
        if len(parts) < 3 or parts[0] != "" or parts[1] != "auto":
            continue
        try:
            dir_pid = int(parts[2])
        except ValueError:
            continue
        if dir_pid != pid:
            continue
        state_path = entry / "session_restore.json"
        if not state_path.is_file():
            continue
        try:
            mtime = state_path.stat().st_mtime
        except OSError:
            continue
        if mtime > best_mtime:
            best = state_path
            best_mtime = mtime
    return best


def snapshot_running_instances(pids: list[int] | None = None,
                               runs_root: Path | None = None) -> list[SavedInstance]:
    root = runs_root or run_artifact_root()
    instances: list[SavedInstance] = []
    for pid in (pids or find_running_instances()):
        state = find_session_restore_for_pid(pid, root)
        meta = load_state_metadata(state) if state else {}
        instances.append(
            SavedInstance(
                pid=pid,
                state_path=str(state) if state else "",
                session_title=str(meta.get("session_title", "")),
                project_path=str(meta.get("project_path", "")),
                phase=str(meta.get("phase", "")),
            )
        )
    return instances


def refresh_state_paths(instances: list[SavedInstance], runs_root: Path | None = None) -> None:
    root = runs_root or run_artifact_root()
    for entry in instances:
        state = find_session_restore_for_pid(entry.pid, root)
        if not state:
            continue
        entry.state_path = str(state)
        meta = load_state_metadata(state)
        entry.session_title = str(meta.get("session_title", entry.session_title))
        entry.project_path = str(meta.get("project_path", entry.project_path))
        entry.phase = str(meta.get("phase", entry.phase))


def write_manifest(instances: list[SavedInstance], path: Path | None = None) -> Path:
    target = path or manifest_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps([asdict(entry) for entry in instances], indent=2),
        encoding="utf-8",
    )
    return target


def close_process_gracefully(pid: int, timeout: float = 8.0) -> bool:
    if not IS_WINDOWS:
        return False

    EnumWindows = ctypes.windll.user32.EnumWindows
    GetWindowThreadProcessId = ctypes.windll.user32.GetWindowThreadProcessId
    PostMessageW = ctypes.windll.user32.PostMessageW
    WNDENUMPROC = ctypes.WINFUNCTYPE(
        ctypes.wintypes.BOOL,
        ctypes.wintypes.HWND,
        ctypes.wintypes.LPARAM,
    )

    def callback(hwnd, _lparam):
        proc_id = ctypes.wintypes.DWORD()
        GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value == pid:
            PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return True

    EnumWindows(WNDENUMPROC(callback), 0)

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if str(pid) not in result.stdout:
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def close_instances(instances: list[SavedInstance],
                    close_fn: Callable[[int], bool] = close_process_gracefully) -> None:
    for entry in instances:
        closed = close_fn(entry.pid)
        if not closed and IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/F", "/PID", str(entry.pid)],
                capture_output=True,
                timeout=5,
                check=False,
            )


def backup_existing_exe(repo_root: Path) -> Path | None:
    exe_path = build_output_path(repo_root)
    backup_path = backup_output_path(repo_root)
    if not exe_path.is_file():
        return None
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(exe_path, backup_path)
    return backup_path


def run_build(repo_root: Path, log_path: Path, *, jobs: int | None = None) -> int:
    def _build_once() -> int:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w", encoding="utf-8", errors="replace") as handle:
            if (repo_root / "CMakePresets.json").is_file():
                configure = subprocess.run(
                    ["cmake", "--preset", "default"],
                    cwd=str(repo_root),
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    check=False,
                )
                if configure.returncode != 0:
                    return configure.returncode
            for target in ("wizard_team_app_console", "wizard_team_app"):
                build = subprocess.run(
                    cmake_build_command(target, jobs or default_parallel_jobs()),
                    cwd=str(repo_root),
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    check=False,
                )
                if build.returncode != 0:
                    return build.returncode
        return 0

    build_dir = build_dir_path(repo_root)
    exit_code = _build_once()
    if exit_code == 0:
        return 0
    if is_broken_build_tree(build_dir, log_path):
        print("Detected broken build tree. Cleaning build/ and retrying once...")
        clean_broken_build_tree(repo_root)
        return _build_once()
    if (jobs or default_parallel_jobs()) > 1 and is_transient_parallel_build_failure(log_path):
        print("Detected transient parallel compiler file-lock failure. Retrying once with -j1...")
        return run_build(repo_root, log_path, jobs=1)

    return exit_code


def launch_instance(exe_path: Path,
                    state_path: Path,
                    *,
                    build_failed_log: Path | None = None) -> subprocess.Popen:
    args = [str(exe_path), "--restore-run", str(state_path)]
    if build_failed_log is not None:
        args.extend(["--build-failed", str(build_failed_log)])
    if IS_WINDOWS:
        return subprocess.Popen(
            args,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS,
            close_fds=True,
        )
    return subprocess.Popen(
        args,
        cwd=str(ROOT_DIR),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )


def restore_instances(instances: list[SavedInstance],
                      exe_path: Path,
                      *,
                      build_failed_log: Path | None = None,
                      launch_delay_seconds: float = 1.0) -> int:
    launched = 0
    seen: set[str] = set()
    for entry in instances:
        if not entry.state_path:
            continue
        state_path = Path(entry.state_path)
        if not state_path.is_file():
            continue
        key = str(state_path.resolve())
        if key in seen:
            continue
        seen.add(key)
        proc = launch_instance(exe_path, state_path, build_failed_log=build_failed_log)
        launched += 1
        print(f"Restored PID {proc.pid}: {state_path}")
        if launch_delay_seconds > 0:
            time.sleep(launch_delay_seconds)
    return launched


def rebuild_and_restore(repo_root: Path,
                        *,
                        startup_delay_ms: int = 0,
                        close_timeout_seconds: float = 8.0,
                        launch_delay_seconds: float = 1.0) -> int:
    if startup_delay_ms > 0:
        time.sleep(startup_delay_ms / 1000.0)

    runs_root = run_artifact_root()
    instances = snapshot_running_instances(runs_root=runs_root)
    print(f"Found {len(instances)} running Team App instance(s).")
    for entry in instances:
        state_label = entry.state_path or "(no restore state found)"
        print(f"  PID {entry.pid}: {state_label}")

    write_manifest(instances)

    if instances:
        close_instances(
            instances,
            close_fn=lambda pid: close_process_gracefully(pid, timeout=close_timeout_seconds),
        )
        time.sleep(1.0)
        refresh_state_paths(instances, runs_root=runs_root)
        write_manifest(instances)

    backup_path = backup_existing_exe(repo_root)
    log_path = build_log_path(repo_root)
    print("Building wizard_team_app_console and wizard_team_app...")
    build_exit = run_build(repo_root, log_path)
    if build_exit == 0:
        exe_path = build_output_path(repo_root)
        if not exe_path.is_file():
            print(f"Build reported success but {exe_path} is missing.")
            return 1
        launched = restore_instances(instances, exe_path, launch_delay_seconds=launch_delay_seconds)
        print(f"Build succeeded. Restored {launched} instance(s).")
        return 0

    print(f"Build failed with exit code {build_exit}.")
    if log_path.is_file():
        print(f"Build log: {log_path}")
        for line in summarize_build_failure(log_path):
            print(f"  {line}")
    fallback_exe = backup_path if backup_path and backup_path.is_file() else build_output_path(repo_root)
    if instances and fallback_exe.is_file():
        launched = restore_instances(
            instances,
            fallback_exe,
            build_failed_log=log_path if log_path.is_file() else None,
            launch_delay_seconds=launch_delay_seconds,
        )
        print(f"Restored {launched} instance(s) using fallback binary.")
    return build_exit or 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        default=str(ROOT_DIR),
        help="Repository root containing build/ and CMakePresets.json",
    )
    parser.add_argument(
        "--startup-delay-ms",
        type=int,
        default=0,
        help="Delay before scanning and closing instances; useful for in-app scheduling.",
    )
    parser.add_argument(
        "--close-timeout-seconds",
        type=float,
        default=8.0,
        help="How long to wait for each window to exit after WM_CLOSE.",
    )
    parser.add_argument(
        "--launch-delay-seconds",
        type=float,
        default=1.0,
        help="Delay between restoring saved sessions.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    repo_root = Path(os.path.expandvars(os.path.expanduser(args.repo_root))).resolve()
    return rebuild_and_restore(
        repo_root,
        startup_delay_ms=max(0, args.startup_delay_ms),
        close_timeout_seconds=max(0.0, args.close_timeout_seconds),
        launch_delay_seconds=max(0.0, args.launch_delay_seconds),
    )


if __name__ == "__main__":
    raise SystemExit(main())
