#!/usr/bin/env python3
"""Restore team app instances that were saved by save_instances.py.

Reads %LOCALAPPDATA%/wizard_team_app/saved_instances.json and launches
wizard_team_app.exe --restore-run <state_path> for each entry.

Usage:
  python scripts/restore_instances.py           # restore from saved manifest
  python scripts/restore_instances.py --latest N # restore N most recent sessions (default 2)
"""
import argparse
import json
import os
import subprocess
import sys
import time

MANIFEST_PATH = os.path.join(os.environ.get("LOCALAPPDATA", ""), "wizard_team_app", "saved_instances.json")
RUNS_ROOT = os.path.join(os.environ.get("LOCALAPPDATA", ""), "wizard_team_app", "runs")

# Locate the built executable
EXE_CANDIDATES = [
    os.path.join(os.path.dirname(__file__), "..", "build", "wizard_team_app.exe"),
    os.path.join(os.path.dirname(__file__), "..", "build", "Release", "wizard_team_app.exe"),
    os.path.join(os.path.dirname(__file__), "..", "build", "Debug", "wizard_team_app.exe"),
    os.path.join(os.path.dirname(__file__), "..", "build", "src", "team_app", "wizard_team_app.exe"),
    os.path.join(os.path.dirname(__file__), "..", "build", "src", "team_app", "Release", "wizard_team_app.exe"),
    os.path.join(os.path.dirname(__file__), "..", "build", "src", "team_app", "Debug", "wizard_team_app.exe"),
]


def find_exe():
    for candidate in EXE_CANDIDATES:
        path = os.path.normpath(candidate)
        if os.path.isfile(path):
            return path
    return None


def find_latest_sessions(count):
    """Find the N most recently modified session_restore.json files."""
    if not os.path.isdir(RUNS_ROOT):
        return []
    candidates = []
    for entry in os.scandir(RUNS_ROOT):
        if not entry.is_dir():
            continue
        state_path = os.path.join(entry.path, "session_restore.json")
        if os.path.isfile(state_path):
            candidates.append((os.path.getmtime(state_path), state_path))
    candidates.sort(reverse=True)
    return [path for _, path in candidates[:count]]


def load_manifest():
    """Load saved manifest, return list of state_path strings."""
    if not os.path.isfile(MANIFEST_PATH):
        return []
    try:
        data = json.load(open(MANIFEST_PATH, encoding="utf-8"))
        return [e["state_path"] for e in data if e.get("state_path")]
    except Exception as e:
        print(f"Error reading manifest: {e}")
        return []


def describe_session(state_path):
    """Return a short description of the session."""
    try:
        data = json.load(open(state_path, encoding="utf-8"))
        title = data.get("session_title", "")[:60]
        phase = data.get("phase", "?")
        return f"[{phase}] {title}"
    except Exception:
        return os.path.basename(os.path.dirname(state_path))


def launch_instance(exe, state_path):
    """Launch a team app instance with --restore-run."""
    return subprocess.Popen(
        [exe, "--restore-run", state_path],
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS,
        close_fds=True,
    )


def main():
    parser = argparse.ArgumentParser(description="Restore team app instances")
    parser.add_argument("--latest", type=int, default=0,
                        help="Restore N most recent sessions instead of the saved manifest")
    args = parser.parse_args()

    exe = find_exe()
    if not exe:
        print("ERROR: wizard_team_app.exe not found. Build first with: cmake --build build")
        sys.exit(1)
    print(f"Using: {exe}")

    if args.latest > 0:
        state_paths = find_latest_sessions(args.latest)
        if not state_paths:
            print("No recent sessions found.")
            sys.exit(1)
        print(f"Restoring {len(state_paths)} most recent session(s):\n")
    else:
        state_paths = load_manifest()
        if not state_paths:
            # Fallback to latest 2
            print("No saved manifest found, falling back to 2 most recent sessions.\n")
            state_paths = find_latest_sessions(2)
            if not state_paths:
                print("No recent sessions found.")
                sys.exit(1)

    for i, path in enumerate(state_paths):
        desc = describe_session(path)
        print(f"  {i+1}. {desc}")
        print(f"     {path}")

    print()
    for i, path in enumerate(state_paths):
        proc = launch_instance(exe, path)
        print(f"  Launched PID {proc.pid} for session {i+1}")
        if i < len(state_paths) - 1:
            time.sleep(2)  # stagger launches

    print(f"\nAll {len(state_paths)} instance(s) launched.")


if __name__ == "__main__":
    main()
