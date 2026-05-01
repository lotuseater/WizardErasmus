#!/usr/bin/env python3
"""
Codex preflight middleware wrapper.

This runs outside the model:
1. always execute governed cognitive_pulse
2. only if pulse says richer context is needed, fetch prepare_context plus
   native lessons/project notes
3. emit a compact <codex-preflight> block
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pulse_core
from wizard_binary import (
    REPO_ROOT,
    resolve_binary_path as resolve_wizard_binary_path,
    resolve_config_path as resolve_wizard_config_path,
)

try:
    import move_predictor  # type: ignore
except Exception:
    move_predictor = None  # type: ignore
try:
    import tool_cache  # type: ignore
except Exception:
    tool_cache = None  # type: ignore

# Cap warm_files at 20 paths per session start. The hints file emits up to 60
# candidate paths; 20 covers the top-of-funnel reads (per data analysis in
# data/codex_cache_hints.json most sessions touch <15 distinct files) without
# burning too much I/O at startup.
_WARM_CAP = 20

# Filename of the hints file relative to data/. Tests can monkeypatch
# `_cache_hints_path()` instead of this constant.
_HINTS_FILENAME = "codex_cache_hints.json"
_FIRST_MOVES_MAX_READS = 10


def _cache_hints_path() -> Path:
    """Locate data/codex_cache_hints.json relative to the repo root."""
    return REPO_ROOT / "data" / _HINTS_FILENAME


def _load_warm_files(cwd: str) -> list[str]:
    """Read codex_cache_hints.json and return absolute paths to warm.

    The hints file stores relative paths (`src/main.cpp`, `memory/MEMORY.md`,
    etc.) which are resolved against the provided cwd. Only paths that
    currently resolve to existing files are returned — missing files get
    silently filtered so the warm pass doesn't waste syscalls on stale hints.
    """
    if not cwd:
        return []
    try:
        hints_path = _cache_hints_path()
        if not hints_path.exists():
            return []
        data = json.loads(hints_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    raw = data.get("warm_files")
    if not isinstance(raw, list):
        return []
    cwd_path = Path(cwd)
    resolved: list[str] = []
    seen: set[str] = set()
    for entry in raw[:_WARM_CAP]:
        if not isinstance(entry, str) or not entry:
            continue
        candidate = Path(entry)
        if not candidate.is_absolute():
            candidate = cwd_path / candidate
        try:
            if candidate.is_file():
                abs_str = str(candidate.resolve())
                if abs_str not in seen:
                    seen.add(abs_str)
                    resolved.append(abs_str)
        except OSError:
            continue
    return resolved


def _warm_cache_for_session(binary: Path, cwd: str, session_state: dict[str, Any]) -> dict[str, Any]:
    """Touch warm_files paths into OS page cache. Runs once per session_id.

    Returns a diagnostic dict suitable for embedding in the preflight result
    (`warm` key). Fail-open — exceptions are caught and reported but never
    raise out of preflight. The session_state flag prevents re-warming on
    every turn within the same session.
    """
    if session_state.get("codex_cache_warmed"):
        return {"status": "skipped", "reason": "already_warmed_this_session"}
    paths = _load_warm_files(cwd)
    if not paths:
        session_state["codex_cache_warmed"] = True
        return {"status": "skipped", "reason": "no_hints_or_cwd"}
    try:
        args = {"paths": paths, "project_dir": cwd or None}
        # Preferred governed MCP tool path for Codex warm-start.
        try:
            result = _run_governed_tool(binary, "mcp__wizard__cache_warm", args)
        except Exception:
            # Backward-compatible fallback for environments exposing bare names.
            result = _run_governed_tool(binary, "cache_warm", args)
        session_state["codex_cache_warmed"] = True
        return {
            "status": "ok",
            "touched": result.get("touched", 0),
            "missing": result.get("missing", 0),
            "paths_tried": len(paths),
        }
    except Exception as exc:
        # Don't flip codex_cache_warmed — next preflight may succeed.
        if "Unknown tool" in str(exc):
            return {"status": "skipped", "reason": "cache_warm_tool_unavailable"}
        return {"status": "error", "error": str(exc)}


def _warm_project_context(cwd: str, prompt: str) -> dict[str, Any] | None:
    """Warm shared project context Reads for GitHub projects.

    This populates the same user-level tool_cache used by Claude hooks, so the
    first Codex preflight after a repo is seen leaves baseline files hot for
    later Codex, Claude, and collaborator sessions.
    """
    if tool_cache is None:
        return None
    try:
        result = tool_cache.warm_project_context(
            cwd,
            prompt=prompt,
            source_agent="codex",
        )
        return result if isinstance(result, dict) else None
    except Exception:
        return None


def _project_warm_state_key(cwd: str) -> str:
    norm = os.path.normcase(os.path.normpath(cwd or ""))
    digest = hashlib.sha1(norm.encode("utf-8", errors="replace")).hexdigest()[:16]
    return f"codex_project_cache_warmed:{digest}"


def resolve_binary_path() -> Path:
    return resolve_wizard_binary_path("WIZARD_CODEX_BINARY", REPO_ROOT)


def resolve_config_path() -> Path:
    return resolve_wizard_config_path("WIZARD_CODEX_CONFIG", REPO_ROOT)


def _import_hook_utils():
    try:
        import hook_utils
        return hook_utils
    except Exception:
        return None


def _run_governed_tool(binary: Path, tool_name: str, arguments: dict[str, Any]) -> Any:
    proc = subprocess.run(
        [
            str(binary),
            "--config", str(resolve_config_path()),
            "--tool", tool_name,
            "--input", json.dumps(arguments),
            "--json-output",
        ],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=120,
        check=False,
    )
    payload = json.loads(proc.stdout or "{}")
    if proc.returncode != 0 or not payload.get("success", False):
        message = payload.get("error") or payload.get("content") or proc.stderr.strip() or proc.stdout.strip()
        raise RuntimeError(f"{tool_name} failed: {message}")
    if "structured_data" in payload and payload.get("structured_data") is not None:
        return payload.get("structured_data")
    return payload


def _project_name_from_cwd(cwd: str) -> str:
    if not cwd:
        return ""
    return Path(cwd).name


def _load_session_state(hook_utils: Any, cwd: str, session_id: str) -> dict[str, Any]:
    if not hook_utils:
        return {}
    try:
        return hook_utils.load_session_state(cwd, session_id) or {}
    except Exception:
        return {}


def _save_session_state(hook_utils: Any, state: dict[str, Any], cwd: str, session_id: str):
    if not hook_utils:
        return
    try:
        hook_utils.save_session_state(state, cwd, session_id)
    except Exception:
        pass


def _cache_key(prompt: str, cwd: str, session_id: str, file_hints: list[str], session_state: dict[str, Any]) -> dict[str, Any]:
    git_state = pulse_core._git_snapshot(cwd)
    return {
        "session_id": session_id or "",
        "cwd": cwd or "",
        "intent": pulse_core.normalize_intent(prompt),
        "file_hints": ",".join(file_hints),
        "branch": git_state.get("branch", ""),
        "dirty": bool(git_state.get("dirty")),
        "edits_count": session_state.get("edits_count", 0),
        "build_failures": session_state.get("consecutive_build_failures", 0),
        "error_count": session_state.get("error_count", 0),
    }


def _compact_memories(pulse: dict[str, Any], prepare_context: dict[str, Any]) -> list[str]:
    items: list[str] = []
    for memory in pulse.get("relevant_memories", [])[:3]:
        items.append(f"[{memory.get('type', '?')}] {memory.get('title', '')}: {memory.get('preview', '')}")
    briefing = prepare_context.get("briefing", {}) if isinstance(prepare_context, dict) else {}
    for memory in briefing.get("relevant_memories", [])[:3]:
        title = memory.get("title", "")
        content = memory.get("content", "")[:100]
        entry = f"[{memory.get('type', '?')}] {title}: {content}"
        if entry not in items:
            items.append(entry)
    return items[:3]


def _compact_procedures(pulse: dict[str, Any], prepare_context: dict[str, Any]) -> list[str]:
    procedures: list[str] = []
    compiled = pulse.get("compiled_procedure")
    if compiled:
        procedures.append(
            f"compiled:{compiled.get('name', '')} ({compiled.get('success_count', 0)} successes)")
    briefing = prepare_context.get("briefing", {}) if isinstance(prepare_context, dict) else {}
    for proc in briefing.get("procedures", [])[:2]:
        procedures.append(f"procedure:{proc.get('title', '')}")
    for impasse in briefing.get("past_impasse_resolutions", [])[:2]:
        procedures.append(f"impasse:{impasse.get('resolution', '')[:90]}")
    return procedures[:2]


def _compact_notes(lessons: Any, notes: Any) -> list[str]:
    compact: list[str] = []
    if isinstance(lessons, list):
        for lesson in lessons[:2]:
            compact.append(f"lesson:{lesson.get('title', '')} - {(lesson.get('content') or '')[:90]}")
    if isinstance(notes, list):
        for note in notes[:2]:
            compact.append(f"project-note:{note.get('topic', '')} - {(note.get('content') or '')[:90]}")
    return compact[:3]


def _first_moves_context(prompt: str, cwd: str) -> dict[str, Any] | None:
    if move_predictor is None or not cwd:
        return None
    if os.environ.get("WIZARD_CODEX_DISABLE_FIRST_MOVES") == "1":
        return None
    try:
        should_predict = (
            move_predictor.is_whole_repo_explore_prompt(prompt)
            or getattr(move_predictor, "is_repo_readonly_prompt")(prompt, cwd)
        )
        if not should_predict:
            return None
        bundle = move_predictor.predict(cwd, prompt)
    except Exception:
        return None
    moves = []
    for move in getattr(bundle, "moves", [])[: _FIRST_MOVES_MAX_READS]:
        if move.kind != "read":
            continue
        path = (move.payload or {}).get("file_path")
        if not path:
            continue
        moves.append({
            "kind": move.kind,
            "path": path,
            "confidence": move.confidence,
            "reason": move.reason,
        })
    if not moves:
        return None
    return {
        "intent": getattr(bundle, "intent", "unknown"),
        "confidence": getattr(bundle, "confidence", 0.0),
        "moves": moves[:_FIRST_MOVES_MAX_READS],
        "notes": list(getattr(bundle, "notes", []) or []),
    }


def should_emit_preflight_block(pulse: dict[str, Any],
                                prepare_context: dict[str, Any] | None,
                                lessons: Any,
                                notes: Any,
                                first_moves: dict[str, Any] | None = None) -> bool:
    if first_moves and first_moves.get("moves"):
        return True
    if pulse.get("needs_prepare_context"):
        return True
    if pulse.get("signals"):
        return True
    if pulse.get("relevant_memories"):
        return True
    if pulse.get("compiled_procedure"):
        return True
    if _compact_memories(pulse, prepare_context or {}):
        return True
    if _compact_procedures(pulse, prepare_context or {}):
        return True
    if _compact_notes(lessons, notes):
        return True
    return False


def format_preflight_block(prompt: str,
                           pulse: dict[str, Any],
                           prepare_context: dict[str, Any] | None,
                           lessons: Any,
                           notes: Any,
                           first_moves: dict[str, Any] | None = None) -> str:
    lines = ["<codex-preflight>"]
    lines.append(f"Pulse: {pulse.get('summary', 'no summary')}")
    lines.append(
        f"Decision: prepare_context={'yes' if pulse.get('needs_prepare_context') else 'no'} "
        f"({pulse.get('prepare_reason', 'n/a')})"
    )

    warnings = pulse.get("signals", [])[:3]
    if warnings:
        lines.append("Warnings:")
        for warning in warnings:
            lines.append(f"- {warning}")

    memories = _compact_memories(pulse, prepare_context or {})
    if memories:
        lines.append("Relevant Memory:")
        for memory in memories:
            lines.append(f"- {memory}")

    procedures = _compact_procedures(pulse, prepare_context or {})
    if procedures:
        lines.append("Procedures/Impasses:")
        for procedure in procedures:
            lines.append(f"- {procedure}")

    notes_block = _compact_notes(lessons, notes)
    if notes_block:
        lines.append("Native Notes:")
        for item in notes_block:
            lines.append(f"- {item}")

    if first_moves and first_moves.get("moves"):
        lines.append("First Moves:")
        lines.append(
            "Use these ranked reads for repo study or read-only checks before broad scans:"
        )
        for move in first_moves.get("moves", [])[:_FIRST_MOVES_MAX_READS]:
            conf = move.get("confidence", 0.0)
            try:
                conf_text = f"{float(conf):.2f}"
            except Exception:
                conf_text = "?"
            lines.append(
                f"- read {move.get('path')} "
                f"(conf {conf_text}; {move.get('reason', '')})"
            )

    actions = pulse.get("actions", [])[:2]
    if actions:
        lines.append(f"Suggested next tool chain: {' -> '.join(actions)}")

    lines.append(f"Task: {(pulse.get('suggested_task_description') or prompt)[:200]}")
    lines.append(f"Domain: {pulse.get('suggested_domain', 'general')}")
    lines.append("</codex-preflight>")
    return "\n".join(lines)


def codex_preflight(prompt: str,
                    cwd: str = "",
                    session_id: str = "",
                    file_hints: list[str] | None = None,
                    binary_path: str | None = None) -> dict[str, Any]:
    file_hints = file_hints or []
    binary = Path(binary_path) if binary_path else resolve_binary_path()
    if not binary.exists():
        raise FileNotFoundError(f"Wizard binary not found: {binary}")

    hook_utils = _import_hook_utils()
    session_state = _load_session_state(hook_utils, cwd, session_id)
    key = _cache_key(prompt, cwd, session_id, file_hints, session_state)

    # Warm the OS page cache from the Codex hints file. Gated on a
    # per-session `codex_cache_warmed` flag so repeated preflight calls
    # within the same session don't re-stat the top-20 file list on every
    # turn. Runs BEFORE the cache check so the warming state is recorded
    # even when we return a cached preflight result.
    project_warm = None
    project_warm_key = _project_warm_state_key(cwd)
    if not session_state.get(project_warm_key):
        project_warm = _warm_project_context(cwd, prompt)
        if project_warm and project_warm.get("status") in {"ok", "skipped"}:
            session_state[project_warm_key] = True
    warm_result = _warm_cache_for_session(binary, cwd, session_state)

    cache = session_state.get("codex_preflight_cache")
    if isinstance(cache, dict) and cache.get("key") == key and isinstance(cache.get("result"), dict):
        cached = dict(cache["result"])
        cached["cache_hit"] = True
        if project_warm and project_warm.get("status") == "ok":
            cached["project_cache_warm"] = project_warm
        if warm_result:
            cached["warm"] = warm_result
        _save_session_state(hook_utils, session_state, cwd, session_id)
        return cached

    pulse = _run_governed_tool(binary, "cognitive_pulse", {
        "user_input": prompt[:300],
        "action_type": pulse_core.infer_action_type(prompt),
        "files_involved": ",".join(file_hints),
        "cwd": cwd,
        "session_id": session_id,
    })

    prepare_context = None
    lessons: Any = []
    notes: Any = []
    first_moves = _first_moves_context(prompt, cwd)

    if pulse.get("needs_prepare_context"):
        prepare_context = _run_governed_tool(binary, "prepare_context", {
            "task_description": pulse.get("suggested_task_description") or prompt[:220],
            "domain": pulse.get("suggested_domain") or "general",
        })
        try:
            lessons = _run_governed_tool(binary, "recall_lessons", {
                "query": prompt[:120],
                "limit": 3,
            })
        except Exception:
            lessons = []
        project_name = _project_name_from_cwd(cwd)
        if project_name:
            try:
                notes = _run_governed_tool(binary, "get_project_notes", {
                    "project": project_name,
                })
            except Exception:
                notes = []

    should_inject = should_emit_preflight_block(pulse, prepare_context, lessons, notes, first_moves)
    block = format_preflight_block(
        prompt, pulse, prepare_context, lessons, notes, first_moves,
    ) if should_inject else ""
    result = {
        "status": "ok",
        "cache_hit": False,
        "pulse": pulse,
        "prepare_context_ran": bool(prepare_context),
        "prepare_context": prepare_context,
        "lessons": lessons,
        "project_notes": notes,
        "first_moves": first_moves,
        "should_inject_preflight": should_inject,
        "preflight_block": block,
    }
    if warm_result:
        result["warm"] = warm_result
    if project_warm and project_warm.get("status") == "ok":
        result["project_cache_warm"] = project_warm

    session_state["codex_preflight_cache"] = {"key": key, "result": result}
    _save_session_state(hook_utils, session_state, cwd, session_id)
    return result


def main():
    parser = argparse.ArgumentParser(description="Run Codex preflight middleware")
    parser.add_argument("--prompt", help="Prompt text")
    parser.add_argument("--cwd", default="")
    parser.add_argument("--session-id", default="")
    parser.add_argument("--file-hints", default="")
    parser.add_argument("--json", action="store_true", help="Print full JSON result")
    args = parser.parse_args()

    prompt = args.prompt
    if not prompt and not sys.stdin.isatty():
        try:
            payload = json.load(sys.stdin)
            prompt = payload.get("prompt", "")
            args.cwd = payload.get("cwd", args.cwd)
            args.session_id = payload.get("session_id", args.session_id)
            args.file_hints = ",".join(payload.get("file_hints", [])) if isinstance(payload.get("file_hints"), list) else payload.get("file_hints", args.file_hints)
        except Exception:
            prompt = prompt or ""

    if not prompt:
        print(json.dumps({"status": "error", "error": "prompt is required"}))
        sys.exit(1)

    try:
        result = codex_preflight(
            prompt=prompt,
            cwd=args.cwd,
            session_id=args.session_id,
            file_hints=[hint.strip() for hint in args.file_hints.split(",") if hint.strip()],
        )
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}))
        sys.exit(1)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(json.dumps({"additionalContext": result["preflight_block"]}))


if __name__ == "__main__":
    main()
