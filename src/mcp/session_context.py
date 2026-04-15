"""session_context — snapshot repo state at session boundaries.

Stores a repo snapshot at session end (commit, branch, dirty files),
and diffs against it at session start to produce a structured delta.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_SNAPSHOT_PATH = _DATA_DIR / "repo_snapshot.json"


def _git(args: list[str], cwd: str) -> str:
    try:
        r = subprocess.run(
            ["git"] + args,
            capture_output=True, text=True, cwd=cwd, timeout=15,
        )
        return r.stdout.strip()
    except Exception:
        return ""


def _collect_snapshot(project_path: str) -> dict:
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], project_path)
    commit = _git(["rev-parse", "HEAD"], project_path)
    short_commit = commit[:8] if commit else ""
    dirty = _git(["diff", "--name-only"], project_path).splitlines()
    staged = _git(["diff", "--name-only", "--cached"], project_path).splitlines()
    untracked = _git(["ls-files", "--others", "--exclude-standard"], project_path).splitlines()
    log_lines = _git(["log", "--oneline", "-5"], project_path).splitlines()

    return {
        "branch": branch,
        "commit": commit,
        "short_commit": short_commit,
        "dirty_files": [f for f in dirty if f],
        "staged_files": [f for f in staged if f],
        "untracked_files": [f for f in untracked if f],
        "recent_commits": log_lines,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "project_path": project_path,
    }


def save_snapshot(project_path: str, snapshot_path: str | None = None) -> dict:
    path = Path(snapshot_path) if snapshot_path else _SNAPSHOT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)

    snapshot = _collect_snapshot(project_path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, indent=2)

    return {
        "status": "ok",
        "action": "saved",
        "branch": snapshot["branch"],
        "commit": snapshot["short_commit"],
        "dirty_count": len(snapshot["dirty_files"]),
        "staged_count": len(snapshot["staged_files"]),
        "untracked_count": len(snapshot["untracked_files"]),
        "snapshot_path": str(path),
    }


def load_delta(project_path: str, snapshot_path: str | None = None) -> dict:
    path = Path(snapshot_path) if snapshot_path else _SNAPSHOT_PATH

    if not path.exists():
        return {
            "status": "no_prior_snapshot",
            "message": "No prior snapshot found. Run save_snapshot first.",
            "current": _collect_snapshot(project_path),
        }

    with open(path, encoding="utf-8") as f:
        prior = json.load(f)

    current = _collect_snapshot(project_path)

    new_commits = []
    if prior.get("commit") and current.get("commit"):
        log = _git(
            ["log", "--oneline", f"{prior['commit']}..{current['commit']}"],
            project_path,
        )
        new_commits = log.splitlines() if log else []

    prior_dirty = set(prior.get("dirty_files", []))
    current_dirty = set(current.get("dirty_files", []))
    prior_untracked = set(prior.get("untracked_files", []))
    current_untracked = set(current.get("untracked_files", []))

    return {
        "status": "ok",
        "action": "delta",
        "branch_changed": prior.get("branch") != current["branch"],
        "prior_branch": prior.get("branch"),
        "current_branch": current["branch"],
        "prior_commit": prior.get("short_commit"),
        "current_commit": current["short_commit"],
        "new_commits": new_commits,
        "new_commit_count": len(new_commits),
        "files_now_dirty": sorted(current_dirty - prior_dirty),
        "files_now_clean": sorted(prior_dirty - current_dirty),
        "new_untracked": sorted(current_untracked - prior_untracked),
        "removed_untracked": sorted(prior_untracked - current_untracked),
        "prior_timestamp": prior.get("timestamp"),
        "current_timestamp": current["timestamp"],
    }


def session_context(args: dict) -> dict:
    project_path = args.get("project_path", os.getcwd())
    action = args.get("action", "delta")
    snapshot_path = args.get("snapshot_path")

    if action == "save":
        return save_snapshot(project_path, snapshot_path)
    elif action == "delta":
        return load_delta(project_path, snapshot_path)
    elif action == "snapshot":
        return {"status": "ok", "action": "snapshot", **_collect_snapshot(project_path)}
    else:
        return {"status": "error", "message": f"Unknown action: {action}. Use save/delta/snapshot."}
