#!/usr/bin/env python3
"""Save running team app instance PIDs and their session restore paths, then close them gracefully.

Writes a JSON manifest to %LOCALAPPDATA%/wizard_team_app/saved_instances.json
that restore_instances.py can pick up later.

Usage:  python scripts/save_instances.py
"""
import ctypes
import json
import os
import subprocess
import sys
import time

BEACON_PATH = os.path.join(os.environ.get("TEMP", ""), "wizard_team_app", "active_instances.json")
RUNS_ROOT = os.path.join(os.environ.get("LOCALAPPDATA", ""), "wizard_team_app", "runs")
MANIFEST_PATH = os.path.join(os.environ.get("LOCALAPPDATA", ""), "wizard_team_app", "saved_instances.json")

WM_CLOSE = 0x0010


def find_running_instances():
    """Return list of PIDs for running wizard_team_app.exe processes."""
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq wizard_team_app.exe", "/FO", "CSV", "/NH"],
            text=True, stderr=subprocess.DEVNULL
        )
    except subprocess.CalledProcessError:
        return []
    pids = []
    for line in out.strip().splitlines():
        parts = line.strip('"').split('","')
        if len(parts) >= 2:
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def find_session_restore_for_pid(pid):
    """Find the most recent session_restore.json whose run dir name contains the PID."""
    if not os.path.isdir(RUNS_ROOT):
        return None
    best = None
    best_mtime = 0
    for entry in os.scandir(RUNS_ROOT):
        if not entry.is_dir():
            continue
        # Run dirs are named like _auto_{PID}_{timestamp}
        parts = entry.name.split("_")
        if len(parts) >= 3 and parts[0] == "" and parts[1] == "auto":
            try:
                dir_pid = int(parts[2])
            except ValueError:
                continue
            if dir_pid != pid:
                continue
        else:
            continue
        state_path = os.path.join(entry.path, "session_restore.json")
        if os.path.isfile(state_path):
            mtime = os.path.getmtime(state_path)
            if mtime > best_mtime:
                best = state_path
                best_mtime = mtime
    return best


def find_latest_sessions(count=5):
    """Fallback: find the N most recently modified session_restore.json files."""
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


def close_process_gracefully(pid, timeout=5):
    """Send WM_CLOSE to all windows of the given PID, then wait for exit."""
    import ctypes.wintypes

    EnumWindows = ctypes.windll.user32.EnumWindows
    GetWindowThreadProcessId = ctypes.windll.user32.GetWindowThreadProcessId
    PostMessageW = ctypes.windll.user32.PostMessageW
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

    def callback(hwnd, lparam):
        proc_id = ctypes.wintypes.DWORD()
        GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value == pid:
            PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return True

    EnumWindows(WNDENUMPROC(callback), 0)

    # Wait for process to exit
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=3
            )
            if str(pid) not in result.stdout:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def main():
    pids = find_running_instances()
    if not pids:
        print("No running wizard_team_app instances found.")
        # Still save a manifest with the latest sessions for convenience
        latest = find_latest_sessions(2)
        if latest:
            manifest = []
            for path in latest:
                try:
                    data = json.load(open(path, encoding="utf-8"))
                    manifest.append({
                        "state_path": path,
                        "session_title": data.get("session_title", ""),
                        "project_path": data.get("project_path", ""),
                        "phase": data.get("phase", ""),
                        "pid": 0,
                    })
                except Exception:
                    manifest.append({"state_path": path, "pid": 0})
            os.makedirs(os.path.dirname(MANIFEST_PATH), exist_ok=True)
            with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2)
            print(f"Saved {len(manifest)} latest session(s) to {MANIFEST_PATH}")
        return

    manifest = []
    for pid in pids:
        state_path = find_session_restore_for_pid(pid)
        entry = {"pid": pid, "state_path": state_path or ""}
        if state_path and os.path.isfile(state_path):
            try:
                data = json.load(open(state_path, encoding="utf-8"))
                entry["session_title"] = data.get("session_title", "")
                entry["project_path"] = data.get("project_path", "")
                entry["phase"] = data.get("phase", "")
            except Exception:
                pass
        manifest.append(entry)
        print(f"  PID {pid}: {entry.get('session_title', '?')[:60]} -> {state_path or '(no state found)'}")

    # Close all instances gracefully, with taskkill fallback
    print(f"\nClosing {len(pids)} instance(s)...")
    for pid in pids:
        ok = close_process_gracefully(pid, timeout=8)
        if not ok:
            # Fallback: taskkill
            try:
                subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                               capture_output=True, timeout=5)
                ok = True
            except Exception:
                pass
        status = "closed" if ok else "still running"
        print(f"  PID {pid}: {status}")

    # Wait a moment for final state writes
    time.sleep(2)

    # Re-read state paths (they may have been updated during shutdown)
    for entry in manifest:
        pid = entry["pid"]
        state_path = find_session_restore_for_pid(pid)
        if state_path:
            entry["state_path"] = state_path
            try:
                data = json.load(open(state_path, encoding="utf-8"))
                entry["session_title"] = data.get("session_title", "")
                entry["project_path"] = data.get("project_path", "")
                entry["phase"] = data.get("phase", "")
            except Exception:
                pass

    os.makedirs(os.path.dirname(MANIFEST_PATH), exist_ok=True)
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(f"\nSaved {len(manifest)} instance(s) to {MANIFEST_PATH}")
    print(f"Run 'python scripts/restore_instances.py' to restore them.")


if __name__ == "__main__":
    main()
