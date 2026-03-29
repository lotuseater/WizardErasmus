#!/usr/bin/env python3
"""
Shared cognitive pulse logic used by the hook path, MCP tool, and Codex preflight.
The scoring is deterministic and intentionally cheap: no second LLM, only local
state, DB lookups, and lightweight git/session checks.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Any


ERROR_KEYWORDS = {
    "error", "errors", "failed", "failing", "failure", "broken", "crash",
    "traceback", "exception", "undefined", "segfault", "linker", "compile",
    "build", "hang", "timeout",
}
SECURITY_KEYWORDS = {
    "security", "auth", "authentication", "authorization", "permission",
    "permissions", "password", "token", "credential", "tls", "certificate",
    "governor", "allowlist", "hard_blocks", "delete", "vulnerability", "audit",
}
CONTINUE_PATTERNS = (
    "continue last conversation",
    "continue previous work",
    "continue where we left off",
    "pick up where we left off",
    "continue",
    "resume",
    "what do you remember",
    "recall",
    "last time",
)
RETRY_PATTERNS = (
    "try again",
    "retry",
    "still failing",
    "same error",
    "again",
    "fourth time",
    "third time",
    "one more time",
)
RISKY_FILE_HINTS = (
    "governor",
    "allowlist",
    "hard_blocks",
    "auth",
    "permission",
    "security",
    "tls",
    "cert",
)


def normalize_intent(prompt: str) -> str:
    lowered = re.sub(r"\s+", " ", (prompt or "").strip().lower())
    lowered = re.sub(r"[^a-z0-9_./ -]+", " ", lowered)
    return re.sub(r"\s+", " ", lowered).strip()[:240]


def infer_action_type(user_input: str, explicit_action: str = "") -> str:
    if explicit_action:
        return explicit_action

    lowered = (user_input or "").lower()
    if any(word in lowered for word in ["build", "compile", "cmake", "ninja", "msbuild", "linker"]):
        return "build"
    if any(word in lowered for word in ["test", "pytest", "ctest", "verify", "coverage"]):
        return "test"
    if any(word in lowered for word in ["commit", "push", "merge", "branch", "pr "]):
        return "commit"
    if any(word in lowered for word in ["debug", "fix", "error", "bug", "crash", "traceback", "hang"]):
        return "debug"
    if any(word in lowered for word in ["edit", "change", "update", "add", "remove", "refactor", "implement"]):
        return "edit"
    if any(word in lowered for word in ["review", "check", "analyze", "audit"]):
        return "review"
    return "research"


def infer_domain(user_input: str, action_type: str, files_involved: str = "") -> str:
    lowered = f"{user_input or ''} {files_involved or ''}".lower()
    if any(word in lowered for word in SECURITY_KEYWORDS):
        return "security"
    if any(word in lowered for word in ["ui", "window", "dpi", "screen", "layout", "renderer", "gui"]):
        return "ui"
    if any(word in lowered for word in ["instance", "orchestrator", "team", "worker", "magichat"]):
        return "instance"
    if any(word in lowered for word in ["message", "broadcast", "socket", "websocket", "protocol"]):
        return "communication"
    if action_type in ("build", "test"):
        return "build"
    if action_type == "debug":
        return "debugging"
    return "general"


def _safe_import_hook_utils():
    try:
        import hook_utils
        return hook_utils
    except Exception:
        return None


def _split_files(files_involved: str) -> list[str]:
    if not files_involved:
        return []
    if isinstance(files_involved, list):
        return [str(item).strip() for item in files_involved if str(item).strip()]
    return [part.strip() for part in str(files_involved).split(",") if part.strip()]


def _dedupe_list(values: list[str]) -> list[str]:
    seen = set()
    unique = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            unique.append(value)
    return unique


def _clamp(value: float, minimum: float = 0.0, maximum: float = 10.0) -> float:
    return max(minimum, min(maximum, value))


def _git_snapshot(cwd: str) -> dict[str, Any]:
    if not cwd or not os.path.isdir(cwd):
        return {"branch": "", "dirty": False}

    try:
        branch = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", cwd, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        ).stdout.strip()
        return {"branch": branch, "dirty": bool(dirty)}
    except Exception:
        return {"branch": "", "dirty": False}


def _memory_preview(memory: dict[str, Any], limit: int = 100) -> dict[str, Any]:
    content = memory.get("content") or ""
    return {
        "id": memory.get("id"),
        "title": memory.get("title"),
        "type": memory.get("memory_type"),
        "confidence": memory.get("confidence"),
        "epistemic": memory.get("epistemic_status", "believed"),
        "preview": content[:limit],
    }


def _compiled_pattern_matches(pattern_name: str, tokens: set[str]) -> int:
    name_tokens = {
        token for token in re.split(r"[^a-z0-9]+", pattern_name.lower())
        if len(token) >= 3
    }
    return len(name_tokens & tokens)


def _detect_continue_previous(normalized_prompt: str) -> bool:
    return any(pattern in normalized_prompt for pattern in CONTINUE_PATTERNS)


def _detect_retry(normalized_prompt: str, session_state: dict[str, Any], recent_turns: list[dict[str, Any]]) -> bool:
    if any(pattern in normalized_prompt for pattern in RETRY_PATTERNS):
        return True
    if session_state.get("consecutive_build_failures", 0) >= 2:
        return True
    if session_state.get("error_count", 0) >= 2:
        return True

    overlap_hits = 0
    current_words = set(normalized_prompt.split())
    for turn in recent_turns[-6:]:
        if turn.get("role") != "user":
            continue
        prior_text = normalize_intent(turn.get("content") or "")
        if not prior_text or prior_text == normalized_prompt:
            continue
        prior_words = set(prior_text.split())
        if len(current_words & prior_words) >= 4:
            overlap_hits += 1
    return overlap_hits >= 2


def _detect_security_sensitive(normalized_prompt: str, files: list[str]) -> bool:
    if any(keyword in normalized_prompt for keyword in SECURITY_KEYWORDS):
        return True
    file_blob = " ".join(files).lower()
    return any(hint in file_blob for hint in RISKY_FILE_HINTS)


def _collect_due_review_count(db_module: Any, max_results: int = 50) -> int:
    try:
        due = db_module.get_memories_due_for_review(max_results=max_results) or []
        return len(due)
    except Exception:
        return 0


def _load_project_signals(hook_utils: Any, cwd: str, session_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not hook_utils:
        return {}, []
    try:
        state = hook_utils.load_session_state(cwd, session_id)
    except Exception:
        state = {}
    try:
        recent_turns = hook_utils.get_recent_turns(n=12, session_id=session_id)
    except Exception:
        recent_turns = []
    return state or {}, recent_turns or []


def _update_git_state(hook_utils: Any, cwd: str, session_id: str, state: dict[str, Any], git_state: dict[str, Any]) -> dict[str, Any]:
    previous = state.get("pulse_last_git", {})
    state["pulse_last_git"] = git_state
    if hook_utils:
        try:
            hook_utils.save_session_state(state, cwd, session_id)
        except Exception:
            pass
    return previous if isinstance(previous, dict) else {}


def run_cognitive_pulse(
    user_input: str,
    action_type: str = "",
    files_involved: str | list[str] = "",
    cwd: str = "",
    session_id: str = "",
    db_module: Any = None,
) -> dict[str, Any]:
    """Deterministic pulse evaluation shared by hook and MCP entrypoints."""
    if db_module is None:
        import wizard_db as db_module

    hook_utils = _safe_import_hook_utils()
    session_state, recent_turns = _load_project_signals(hook_utils, cwd, session_id)
    normalized_prompt = normalize_intent(user_input)
    files = _split_files(files_involved)
    action = infer_action_type(user_input, action_type)
    domain = infer_domain(user_input, action, ",".join(files))
    tokens = {token for token in normalized_prompt.split() if len(token) >= 3}

    result: dict[str, Any] = {
        "status": "ok",
        "signals": [],
        "actions": [],
        "action_type": action,
        "suggested_domain": domain,
        "suggested_task_description": (user_input or "").strip()[:220],
    }
    # Snapshot due reviews before recall_memories(), which refreshes last_accessed
    # and reschedules next_review for recalled entries.
    due_review_count = _collect_due_review_count(db_module)

    memory_ids: list[int] = []
    low_confidence_memories = False
    try:
        query = (user_input or "")[:120]
        if files:
            query = f"{query} {' '.join(files[:4])}"
        memories = db_module.recall_memories(query=query, max_results=3) or []
        if memories:
            result["relevant_memories"] = [_memory_preview(memory) for memory in memories]
            memory_ids = [int(memory["id"]) for memory in memories if memory.get("id")]
            confidences = [float(memory.get("confidence") or 0) for memory in memories]
            low_confidence_memories = not confidences or max(confidences) < 0.65
            for memory in memories:
                try:
                    defeaters = db_module.get_defeaters(memory["id"], "memory")
                except Exception:
                    defeaters = []
                if defeaters:
                    result["signals"].append(
                        f"WARNING: Memory '{memory['title']}' has {len(defeaters)} active defeater(s)")
                    low_confidence_memories = True
    except Exception:
        memories = []

    try:
        patterns = db_module.get_compiled_patterns() or []
    except Exception:
        patterns = []

    compiled_matches = []
    for pattern in patterns:
        match_score = _compiled_pattern_matches(pattern.get("pattern_name", ""), tokens)
        if match_score:
            compiled_matches.append((match_score, pattern))
    compiled_matches.sort(key=lambda item: (-item[0], -(item[1].get("success_count") or 0)))
    if compiled_matches:
        best = compiled_matches[0][1]
        steps = best.get("steps", [])
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except Exception:
                steps = []
        result["compiled_procedure"] = {
            "name": best.get("pattern_name", ""),
            "success_count": best.get("success_count", 0),
            "steps": steps if isinstance(steps, list) else [],
        }
        result["signals"].append(
            f"FAST PATH: Compiled procedure '{best.get('pattern_name', '')}' "
            f"({best.get('success_count', 0)} successes)")

    try:
        impasses = db_module.find_similar_impasse((user_input or "")[:180]) or []
    except Exception:
        impasses = []
    open_impasses = [imp for imp in impasses if imp.get("status", "open") == "open"]
    if open_impasses:
        result["impasse_matches"] = [{
            "goal": imp.get("original_goal", ""),
            "stuck_description": (imp.get("stuck_description") or "")[:140],
            "resolution": (imp.get("resolution") or "")[:160],
            "status": imp.get("status", "open"),
        } for imp in impasses[:2]]
        result["signals"].append("IMPASSE: Similar open impasse exists for this task")

    security_sensitive = _detect_security_sensitive(normalized_prompt, files)
    continue_previous = _detect_continue_previous(normalized_prompt)
    retry_detected = _detect_retry(normalized_prompt, session_state, recent_turns)
    file_count = len(files)
    risky_multifile = action == "edit" and file_count >= 4

    git_state = _git_snapshot(cwd)
    previous_git_state = _update_git_state(hook_utils, cwd, session_id, session_state, git_state)
    git_changed = (
        bool(previous_git_state) and (
            previous_git_state.get("branch") != git_state.get("branch") or
            previous_git_state.get("dirty") != git_state.get("dirty")
        )
    )

    if security_sensitive:
        result["signals"].append("CAUTION: Security-sensitive operation")
        result["actions"].append("confidence_check")
    if retry_detected:
        result["signals"].append("ANTI-PATTERN: Retry detected — consider a different approach")
        result["actions"].append("check_antipatterns")
    if any(word in normalized_prompt for word in ["rewrite", "from scratch", "redo everything"]):
        result["signals"].append("ANTI-PATTERN: Large rewrite — break into incremental steps")
        result["actions"].append("check_antipatterns")
    if any(word in normalized_prompt for word in ["workaround", "hack", "force", "override"]):
        result["signals"].append("ANTI-PATTERN: Workaround — find root cause instead")
    if risky_multifile:
        result["signals"].append(f"SCOPE: Editing {file_count} files — split into smaller verified steps")
    if continue_previous:
        result["signals"].append("CONTEXT: Request references prior work or prior conversation state")
    if git_changed:
        result["signals"].append("CONTEXT SHIFT: Git branch/worktree state changed since the last pulse")
    if action == "build":
        result["actions"].append("smart_build")
    elif action == "test":
        result["actions"].append("smart_test")
    elif action == "commit":
        result["actions"].extend(["analyze_git_diff", "generate_commit_msg"])
    elif action == "debug":
        result["actions"].extend(["error_diagnosis", "counterfactual_reason"])
    elif action == "edit" and files:
        result["actions"].append("prepare_context")

    if any(word in normalized_prompt for word in ERROR_KEYWORDS):
        result["signals"].append("ERROR DETECTED: Use error_diagnosis for structured analysis")
        result["actions"].append("error_diagnosis")

    if due_review_count > 0:
        result["signals"].append(f"REVIEW: {due_review_count} memories due for spaced review")

    try:
        last_tool = session_state.get("last_tool") if isinstance(session_state, dict) else None
        transitions = db_module.get_tool_transitions(
            last_tool=last_tool or "cognitive_pulse",
            context_type=action,
            min_count=1,
        )
        if transitions:
            predictions = []
            for transition in transitions[:5]:
                tool_name = transition.get("tool") or transition.get("tool_name")
                probability = float(transition.get("probability", 0))
                if tool_name:
                    predictions.append({
                        "tool": tool_name,
                        "probability": probability,
                    })
                    if probability > 0.15 and tool_name not in result["actions"]:
                        result["actions"].append(tool_name)
            if predictions:
                result["tool_predictions"] = predictions
    except Exception:
        pass

    risk_score = 0.0
    if security_sensitive:
        risk_score += 6.5
    if open_impasses:
        risk_score += 1.5
    if action in ("commit", "debug"):
        risk_score += 1.5
    if any(hint in " ".join(files).lower() for hint in RISKY_FILE_HINTS):
        risk_score += 2.0
    if any(keyword in normalized_prompt for keyword in ["delete", "override", "force"]):
        risk_score += 2.0

    complexity_score = 0.0
    complexity_score += min(file_count * 1.2, 4.0)
    complexity_score += min(len(tokens) / 6.0, 3.0)
    if action in ("build", "debug", "review"):
        complexity_score += 2.0
    if git_changed:
        complexity_score += 1.5
    if session_state.get("edits_count", 0) >= 5:
        complexity_score += 1.5
    if result.get("compiled_procedure") and result["compiled_procedure"].get("success_count", 0) >= 3:
        complexity_score -= 1.5

    novelty_score = 0.0
    if not result.get("relevant_memories"):
        novelty_score += 5.0
    if not result.get("compiled_procedure"):
        novelty_score += 2.0
    if continue_previous:
        novelty_score -= 1.0
    if git_changed:
        novelty_score += 1.5

    retry_score = 0.0
    if retry_detected:
        retry_score += 5.0
    retry_score += min(float(session_state.get("consecutive_build_failures", 0)) * 1.5, 3.0)
    retry_score += min(float(session_state.get("error_count", 0)) * 1.2, 3.0)
    if open_impasses:
        retry_score += 2.0

    risk_score = round(_clamp(risk_score), 2)
    complexity_score = round(_clamp(complexity_score), 2)
    novelty_score = round(_clamp(novelty_score), 2)
    retry_score = round(_clamp(retry_score), 2)

    hard_triggers = []
    if security_sensitive:
        hard_triggers.append("security_sensitive")
    if retry_detected:
        hard_triggers.append("repeated_failure")
    if risky_multifile:
        hard_triggers.append("multi_file_edit")
    if continue_previous:
        hard_triggers.append("continue_previous_work")
    if low_confidence_memories and result.get("relevant_memories"):
        hard_triggers.append("weak_memory_confidence")
    if open_impasses:
        hard_triggers.append("open_impasse_match")

    weighted_score = round(
        risk_score * 0.35 +
        complexity_score * 0.30 +
        novelty_score * 0.20 +
        retry_score * 0.25,
        2,
    )
    needs_prepare_context = bool(hard_triggers) or weighted_score >= 5.6

    if "prepare_context" not in result["actions"] and needs_prepare_context:
        result["actions"].append("prepare_context")

    if security_sensitive or retry_score >= 7.0 or file_count >= 6:
        context_budget = "rich"
    elif needs_prepare_context:
        context_budget = "standard"
    else:
        context_budget = "compact"

    if hard_triggers:
        prepare_reason = "hard trigger(s): " + ", ".join(hard_triggers)
    elif needs_prepare_context:
        prepare_reason = f"weighted score {weighted_score} crossed threshold"
    else:
        prepare_reason = f"weighted score {weighted_score} stayed below threshold"

    result["signals"] = _dedupe_list(result["signals"])[:8]
    result["actions"] = _dedupe_list(result["actions"])[:8]
    result["hard_triggers"] = hard_triggers
    result["needs_prepare_context"] = needs_prepare_context
    result["prepare_reason"] = prepare_reason
    result["context_budget"] = context_budget
    result["risk_score"] = risk_score
    result["complexity_score"] = complexity_score
    result["novelty_score"] = novelty_score
    result["retry_score"] = retry_score
    result["memory_ids"] = memory_ids
    result["git_state"] = git_state
    result["session_signals"] = {
        "edits_count": session_state.get("edits_count", 0),
        "repeated_file_edits": max((session_state.get("file_edits") or {}).values(), default=0)
            if isinstance(session_state.get("file_edits"), dict) else 0,
        "consecutive_build_failures": session_state.get("consecutive_build_failures", 0),
        "error_count": session_state.get("error_count", 0),
    }

    if not result["signals"] and not result.get("relevant_memories"):
        result["summary"] = "No cognitive signals. Proceed normally."
    else:
        parts = []
        if result.get("relevant_memories"):
            parts.append(f"{len(result['relevant_memories'])} relevant memories")
        if result.get("compiled_procedure"):
            parts.append("compiled procedure available")
        if result["signals"]:
            parts.append(f"{len(result['signals'])} signals")
        parts.append(f"context={context_budget}")
        result["summary"] = "Cognitive pulse: " + ", ".join(parts) + "."

    try:
        prev_tool = session_state.get("last_tool") if isinstance(session_state, dict) else None
        db_module.log_tool_usage("cognitive_pulse", action or "general", True, prev_tool)
    except Exception:
        pass

    return result
