"""manage_promotions — tool promotion lifecycle management.

Commands: list, promote, retire, stats.
Reads/writes data/promotions.json and reads from
data/shadow_results/ and data/promotion_candidates/.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_PROMOTIONS_PATH = _DATA_DIR / "promotions.json"
_SHADOW_DIR = _DATA_DIR / "shadow_results"
_CANDIDATES_DIR = _DATA_DIR / "promotion_candidates"


def _load_promotions(path: Path | None = None) -> dict:
    p = path or _PROMOTIONS_PATH
    if not p.exists():
        return {"version": 1, "promotions": []}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _save_promotions(data: dict, path: Path | None = None) -> None:
    p = path or _PROMOTIONS_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def _load_candidates(candidates_dir: Path | None = None) -> list[dict]:
    d = candidates_dir or _CANDIDATES_DIR
    if not d.exists():
        return []
    results = []
    for f in sorted(d.glob("candidates_*.json"), reverse=True):
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            results.append({
                "file": f.name,
                "generated_at": data.get("generated_at", ""),
                "candidate_count": data.get("candidate_count", 0),
                "candidates": data.get("candidates", []),
            })
        except (json.JSONDecodeError, OSError):
            continue
    return results


def _load_shadow_results(shadow_dir: Path | None = None) -> list[dict]:
    d = shadow_dir or _SHADOW_DIR
    if not d.exists():
        return []
    results = []
    for f in sorted(d.glob("*.json"), reverse=True):
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            results.append({"file": f.name, **data})
        except (json.JSONDecodeError, OSError):
            continue
    return results


def cmd_list(data: dict) -> dict:
    promotions = data.get("promotions", [])
    by_status = {}
    for p in promotions:
        status = p.get("status", "unknown")
        by_status.setdefault(status, []).append(p)
    return {
        "status": "ok",
        "command": "list",
        "total": len(promotions),
        "by_status": {k: len(v) for k, v in by_status.items()},
        "promotions": promotions,
    }


def cmd_promote(data: dict, pattern_name: str, pattern: list[str],
                source: str = "manual") -> dict:
    promotions = data.get("promotions", [])
    for p in promotions:
        if p.get("name") == pattern_name:
            return {
                "status": "error",
                "message": f"Promotion '{pattern_name}' already exists "
                           f"with status '{p.get('status')}'.",
            }
    entry = {
        "name": pattern_name,
        "pattern": pattern,
        "status": "promoted",
        "source": source,
        "promoted_at": datetime.now(timezone.utc).isoformat(),
        "retired_at": None,
        "usage_count": 0,
    }
    promotions.append(entry)
    data["promotions"] = promotions
    return {"status": "ok", "command": "promote", "entry": entry}


def cmd_retire(data: dict, pattern_name: str, reason: str = "") -> dict:
    promotions = data.get("promotions", [])
    for p in promotions:
        if p.get("name") == pattern_name:
            if p["status"] == "retired":
                return {"status": "error",
                        "message": f"'{pattern_name}' is already retired."}
            p["status"] = "retired"
            p["retired_at"] = datetime.now(timezone.utc).isoformat()
            p["retire_reason"] = reason
            data["promotions"] = promotions
            return {"status": "ok", "command": "retire", "entry": p}
    return {"status": "error",
            "message": f"Promotion '{pattern_name}' not found."}


def cmd_stats(data: dict, candidates_dir: Path | None = None,
              shadow_dir: Path | None = None) -> dict:
    promotions = data.get("promotions", [])
    candidates = _load_candidates(candidates_dir)
    shadow_results = _load_shadow_results(shadow_dir)
    active = sum(1 for p in promotions if p.get("status") == "promoted")
    retired = sum(1 for p in promotions if p.get("status") == "retired")
    total_candidates = sum(c.get("candidate_count", 0) for c in candidates)
    return {
        "status": "ok",
        "command": "stats",
        "promotions_total": len(promotions),
        "promotions_active": active,
        "promotions_retired": retired,
        "candidate_files": len(candidates),
        "total_candidates": total_candidates,
        "shadow_result_files": len(shadow_results),
    }


def manage_promotions(args: dict) -> dict:
    command = args.get("command", "list")
    promotions_path = args.get("promotions_path")
    path = Path(promotions_path) if promotions_path else None
    data = _load_promotions(path)

    if command == "list":
        return cmd_list(data)
    elif command == "promote":
        name = args.get("name")
        pattern = args.get("pattern")
        if not name or not pattern:
            return {"status": "error",
                    "message": "promote requires 'name' and 'pattern'."}
        result = cmd_promote(data, name, pattern, args.get("source", "manual"))
        if result["status"] == "ok":
            _save_promotions(data, path)
        return result
    elif command == "retire":
        name = args.get("name")
        if not name:
            return {"status": "error",
                    "message": "retire requires 'name'."}
        result = cmd_retire(data, name, args.get("reason", ""))
        if result["status"] == "ok":
            _save_promotions(data, path)
        return result
    elif command == "stats":
        return cmd_stats(data)
    else:
        return {"status": "error",
                "message": f"Unknown command: {command}. "
                           f"Use list/promote/retire/stats."}
