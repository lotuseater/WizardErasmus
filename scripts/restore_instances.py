#!/usr/bin/env python3
"""Restore Team App instances from saved state files.

Supports the Windows build and the macOS app bundle.

Usage:
  python scripts/restore_instances.py
  python scripts/restore_instances.py --latest 2
  python scripts/restore_instances.py /path/to/session_restore.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"


def app_data_root() -> Path:
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA", "")
        return Path(local) if local else Path()
    if IS_MAC:
        return Path.home() / "Library" / "Application Support"
    xdg_state_home = os.environ.get("XDG_STATE_HOME", "")
    if xdg_state_home:
        return Path(xdg_state_home)
    return Path.home() / ".local" / "state"


APP_DATA_ROOT = app_data_root()
MANIFEST_PATH = APP_DATA_ROOT / "wizard_team_app" / "saved_instances.json"
RUNS_ROOT = APP_DATA_ROOT / "wizard_team_app" / "runs"
BEACON_PATH = Path(tempfile.gettempdir()) / "wizard_team_app" / "active_instances.json"

WIN_EXE_CANDIDATES = [
    ROOT_DIR / "build" / "wizard_team_app.exe",
    ROOT_DIR / "build" / "Release" / "wizard_team_app.exe",
    ROOT_DIR / "build" / "Debug" / "wizard_team_app.exe",
    ROOT_DIR / "build" / "src" / "team_app" / "wizard_team_app.exe",
    ROOT_DIR / "build" / "src" / "team_app" / "Release" / "wizard_team_app.exe",
    ROOT_DIR / "build" / "src" / "team_app" / "Debug" / "wizard_team_app.exe",
]

MAC_EXE_CANDIDATES = [
    ROOT_DIR / "build-mac" / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app",
    ROOT_DIR / "build-mac" / "Debug" / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app",
    ROOT_DIR / "build-mac" / "Release" / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app",
]


def resolve_path(value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(value))).resolve()


def find_exe() -> Path | None:
    candidates = WIN_EXE_CANDIDATES if IS_WINDOWS else MAC_EXE_CANDIDATES
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    if IS_MAC:
        for candidate in (ROOT_DIR / "build-mac").glob("**/wizard_team_app.app/Contents/MacOS/wizard_team_app"):
            if candidate.is_file():
                return candidate
    return None


def find_latest_sessions(count: int) -> list[Path]:
    if count <= 0 or not RUNS_ROOT.is_dir():
        return []
    candidates: list[tuple[float, Path]] = []
    for entry in RUNS_ROOT.iterdir():
        if not entry.is_dir():
            continue
        state_path = entry / "session_restore.json"
        if state_path.is_file():
            candidates.append((state_path.stat().st_mtime, state_path))
    candidates.sort(reverse=True)
    return [path for _, path in candidates[:count]]


def load_manifest() -> list[Path]:
    if not MANIFEST_PATH.is_file():
        return []
    try:
        data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"Error reading manifest: {exc}")
        return []
    state_paths: list[Path] = []
    for entry in data:
        state_path = entry.get("state_path") if isinstance(entry, dict) else None
        if state_path:
            state_paths.append(resolve_path(state_path))
    return state_paths


def read_state_file(state_path: Path) -> dict:
    return json.loads(state_path.read_text(encoding="utf-8"))


def describe_session(state_path: Path) -> str:
    try:
        data = read_state_file(state_path)
        title = str(data.get("session_title", ""))[:60]
        phase = data.get("phase", "?")
        return f"[{phase}] {title}"
    except Exception:
        return state_path.parent.name


def load_active_instances() -> list[dict]:
    if not BEACON_PATH.is_file():
        return []
    try:
        data = json.loads(BEACON_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [entry for entry in data if isinstance(entry, dict)]


def normalized_str(path_value: str | None) -> str:
    if not path_value:
        return ""
    try:
        return str(resolve_path(path_value))
    except Exception:
        return str(path_value)


def is_console_instance(entry: dict) -> bool:
    prefix = str(entry.get("automation_prefix", "")).strip()
    return prefix.startswith("_console")


def find_running_instance_for_state(state_path: Path) -> dict | None:
    target_path = normalized_str(str(state_path))
    try:
        target_state = read_state_file(state_path)
    except Exception:
        target_state = {}
    target_session_id = str(target_state.get("session_id", "")).strip()

    for entry in load_active_instances():
        restore_state = normalized_str(entry.get("restore_state_path"))
        latest_restore = normalized_str(entry.get("latest_recent_restore_state_path"))
        if target_path and restore_state == target_path:
            return entry
        if target_path and latest_restore == target_path and not is_console_instance(entry):
            return entry
        if target_session_id and str(entry.get("session_id", "")).strip() == target_session_id:
            return entry
    return None


def launch_instance(exe: Path, state_path: Path) -> subprocess.Popen:
    args = [str(exe), "--restore-run", str(state_path)]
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


def unique_existing_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    unique: list[Path] = []
    for path in paths:
        try:
            resolved = str(path.resolve())
        except Exception:
            resolved = str(path)
        if resolved in seen:
            continue
        seen.add(resolved)
        if path.is_file():
            unique.append(path)
    return unique


def main() -> int:
    parser = argparse.ArgumentParser(description="Restore Team App instances")
    parser.add_argument("state_paths", nargs="*",
                        help="Explicit session_restore.json paths to restore")
    parser.add_argument("--latest", type=int, default=0,
                        help="Restore N most recent sessions instead of the saved manifest")
    parser.add_argument("--allow-duplicate", action="store_true",
                        help="Launch even if the target session already appears to be running")
    args = parser.parse_args()

    exe = find_exe()
    if not exe:
        build_hint = "cmake --build build" if IS_WINDOWS else "cmake --build build-mac"
        print(f"ERROR: Team App executable not found. Build first with: {build_hint}")
        return 1
    print(f"Using: {exe}")

    explicit_paths = [resolve_path(path) for path in args.state_paths]
    if explicit_paths:
        state_paths = unique_existing_paths(explicit_paths)
        if not state_paths:
            print("No valid state files were provided.")
            return 1
    elif args.latest > 0:
        state_paths = find_latest_sessions(args.latest)
        if not state_paths:
            print("No recent sessions found.")
            return 1
        print(f"Restoring {len(state_paths)} most recent session(s):\n")
    else:
        state_paths = load_manifest()
        if not state_paths:
            print("No saved manifest found, falling back to 2 most recent sessions.\n")
            state_paths = find_latest_sessions(2)
            if not state_paths:
                print("No recent sessions found.")
                return 1
        state_paths = unique_existing_paths(state_paths)

    for index, path in enumerate(state_paths, start=1):
        print(f"  {index}. {describe_session(path)}")
        print(f"     {path}")

    print()
    launched = 0
    skipped = 0
    for index, path in enumerate(state_paths, start=1):
        running = None if args.allow_duplicate else find_running_instance_for_state(path)
        if running is not None:
            skipped += 1
            pid = running.get("pid", "?")
            run_dir = running.get("run_artifact_dir", "")
            print(f"  Session {index} already appears to be running as PID {pid}")
            if run_dir:
                print(f"     {run_dir}")
            continue

        proc = launch_instance(exe, path)
        launched += 1
        print(f"  Launched PID {proc.pid} for session {index}")
        if index < len(state_paths):
            time.sleep(2)

    if launched == 0:
        print("\nNo new instances launched.")
    else:
        print(f"\nLaunched {launched} instance(s).")
    if skipped:
        print(f"Skipped {skipped} instance(s) that were already running.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
