#!/usr/bin/env python3
"""
Cognitive Pulse Hook for Claude Code
=====================================
UserPromptSubmit hook that automatically runs cognitive_pulse on every
user interaction and injects results into Claude's context.

This ENFORCES cognitive tool usage — no more 99% miss rate.
Claude sees the pulse results as additionalContext and can act on signals.

Install: Add to ~/.claude/settings.json under hooks.UserPromptSubmit
"""

import json
import os
import sys
import time

# Disable heavy embedding model in hook subprocess (60s load time per process)
os.environ["WIZARD_HOOK"] = "1"

# Add wizard MCP server directory to path for imports
WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
if WIZARD_DIR not in sys.path:
    sys.path.insert(0, WIZARD_DIR)

_CURRENT_CWD = ""
_CURRENT_SESSION_ID = ""


def _set_hook_context(cwd: str = "", session_id: str = ""):
    global _CURRENT_CWD, _CURRENT_SESSION_ID
    _CURRENT_CWD = cwd or ""
    _CURRENT_SESSION_ID = session_id or ""


def run_pulse(user_input: str, cwd: str = "", session_id: str = "") -> dict:
    """Run cognitive_pulse directly by importing wizard_db."""
    try:
        import wizard_db as db
        from hook_utils import (log_conversation_turn, get_recent_turns,
                                get_screen_history, hook_receive, get_session_id)

        result = {"signals": [], "actions": []}
        _set_hook_context(cwd, session_id)

        # Truncate input
        user_input = (user_input or "")[:300]

        session_id = get_session_id(cwd, session_id)

        # Log this user turn to conversation DB (hooks can see full history)
        try:
            log_conversation_turn("user", user_input, session_id)
        except Exception:
            pass

        # Sync Claude's responses from JSONL session file → conversation_turns
        # (This gives hooks access to Claude's FULL reasoning, not just tool names)
        try:
            _sync_jsonl_to_conversation_db(cwd, session_id)
        except Exception:
            pass

        # Guess action type from keywords
        input_lower = user_input.lower()
        action = "research"
        if any(w in input_lower for w in ["build", "compile", "cmake", "make"]):
            action = "build"
        elif any(w in input_lower for w in ["test", "pytest", "verify"]):
            action = "test"
        elif any(w in input_lower for w in ["commit", "push", "merge"]):
            action = "commit"
        elif any(w in input_lower for w in ["debug", "fix", "error", "bug", "fail", "crash", "segfault",
                                             "traceback", "exception", "delete", "broken"]):
            action = "debug"
        elif any(w in input_lower for w in ["edit", "change", "update", "add", "remove", "port", "convert"]):
            action = "edit"
        elif any(w in input_lower for w in ["review", "check", "analyze"]):
            action = "review"

        memory_ids = []  # Track for Hebbian learning

        # 1. Memory scan
        try:
            query = user_input[:100]
            memories = db.recall_memories(query=query, max_results=3)
            if memories:
                memory_ids = [m["id"] for m in memories]
                result["relevant_memories"] = [{
                    "id": m["id"],
                    "title": m["title"],
                    "type": m.get("memory_type"),
                    "confidence": m.get("confidence"),
                    "preview": (m.get("content") or "")[:80],
                } for m in memories]
                # 1a. Check for defeated memories (argumentation)
                for m in memories:
                    defeaters = db.get_defeaters(m["id"], "memory")
                    if defeaters:
                        result["signals"].append(
                            f"DEFEATED: Memory '{m['title']}' has {len(defeaters)} "
                            f"active defeater(s) -- verify before using")
        except Exception:
            pass

        # 1b. Spreading activation — find related memories via graph edges
        try:
            if memory_ids:
                spread = db.spreading_activation(
                    start_ids=memory_ids, max_nodes=5, decay_factor=0.6)
                # Add non-duplicate spread results
                existing_ids = set(memory_ids)
                for s in spread:
                    if s["id"] not in existing_ids:
                        existing_ids.add(s["id"])
                        memory_ids.append(s["id"])
                        result.setdefault("relevant_memories", []).append({
                            "id": s["id"],
                            "title": s.get("title", "?"),
                            "type": s.get("memory_type"),
                            "confidence": s.get("confidence"),
                            "preview": (s.get("content") or "")[:60],
                            "source": "association",
                        })
        except Exception:
            pass

        # 1c. Working memory — cross-turn continuity
        try:
            wm_items = db.wm_get(session_id)
            if wm_items:
                result["working_memory"] = [{
                    "content": (w.get("content") or "")[:80],
                    "relevance": w.get("relevance", 0),
                } for w in wm_items[:5]]
        except Exception:
            pass

        # 2. Compiled procedures
        try:
            patterns = db.get_compiled_patterns()
            matching = [p for p in patterns
                       if any(w in p["pattern_name"].lower()
                             for w in user_input.lower().split() if len(w) >= 3)]
            if matching:
                best = matching[0]
                steps = best.get("steps", "[]")
                if isinstance(steps, str):
                    try:
                        steps = json.loads(steps)
                    except Exception:
                        pass
                result["compiled_procedure"] = {
                    "name": best["pattern_name"],
                    "success_count": best.get("success_count", 0),
                    "steps": steps if isinstance(steps, list) else [],
                }
                result["signals"].append(
                    f"FAST PATH: Compiled procedure '{best['pattern_name']}' "
                    f"({best.get('success_count', 0)} successes)")
        except Exception:
            pass

        # 3. Anti-pattern detection
        if any(w in input_lower for w in ["try again", "retry", "one more time", "still failing"]):
            result["signals"].append("ANTI-PATTERN: Retry detected -- consider different approach")
        if any(w in input_lower for w in ["rewrite", "from scratch", "redo everything"]):
            result["signals"].append("ANTI-PATTERN: Large rewrite -- break into incremental steps")
        if any(w in input_lower for w in ["workaround", "hack", "force", "override"]):
            result["signals"].append("ANTI-PATTERN: Workaround -- find root cause instead")

        # 4. Security check
        if any(w in input_lower for w in ["security", "auth", "permission", "delete", "password",
                                           "vulnerability", "audit", "dependency"]):
            result["signals"].append("CAUTION: Security-sensitive operation")
            result["actions"].append("confidence_check")
            if any(w in input_lower for w in ["vulnerability", "audit", "dependency"]):
                result["actions"].append("dependency_check")

        # 5. Action recommendations
        if action == "build":
            result["actions"].append("smart_build")
        elif action == "test":
            result["actions"].append("smart_test")
        elif action == "commit":
            result["actions"].extend(["analyze_git_diff", "generate_commit_msg"])
        elif action == "debug":
            result["actions"].extend(["error_diagnosis", "counterfactual_reason"])
        elif action == "edit":
            result["actions"].append("prepare_context")
        elif action == "review":
            result["actions"].append("smart_lint")

        # 5a. Lint/format/coverage triggers
        if any(w in input_lower for w in ["lint", "style", "quality", "clean up code"]):
            if "smart_lint" not in result["actions"]:
                result["actions"].append("smart_lint")
        if any(w in input_lower for w in ["format", "reformat", "prettify"]):
            result["actions"].append("smart_format")
        if any(w in input_lower for w in ["coverage", "uncovered", "what's tested"]):
            result["actions"].append("test_coverage")

        # 5b. Tool transition prediction — suggest next tool from history
        try:
            from hook_utils import load_session_state
            state = load_session_state(cwd, session_id)
            last_tool = state.get("last_tool")
            if last_tool:
                transitions = db.get_tool_transitions(
                    last_tool=last_tool, context_type=action, min_count=2)
                if transitions:
                    top = transitions[:2]
                    for t in top:
                        tool_short = t["tool_name"].replace("mcp__wizard__", "")
                        if tool_short not in result["actions"]:
                            result["actions"].append(tool_short)
        except Exception:
            pass

        # 6. Error detection
        if any(w in input_lower for w in ["error", "failed", "broken", "crash", "exception",
                                           "traceback", "undefined", "segfault"]):
            result["signals"].append("ERROR DETECTED: Use error_diagnosis for structured analysis")
            if "error_diagnosis" not in result["actions"]:
                result["actions"].append("error_diagnosis")

        # 7. Spaced review — fetch actual due item, not just count
        try:
            now_ms = int(time.time() * 1000)
            with db.get_db() as conn:
                due = conn.execute(
                    "SELECT id, title, content FROM structured_memory "
                    "WHERE next_review IS NOT NULL AND next_review <= ? "
                    "AND epistemic_status NOT IN ('disproven', 'superseded') "
                    "ORDER BY next_review ASC LIMIT 1",
                    (now_ms,)
                ).fetchone()
                due_count = conn.execute(
                    "SELECT COUNT(*) as c FROM structured_memory "
                    "WHERE next_review IS NOT NULL AND next_review <= ? "
                    "AND epistemic_status NOT IN ('disproven', 'superseded')",
                    (now_ms,)
                ).fetchone()["c"]
            if due_count > 0:
                msg = f"REVIEW: {due_count} memories due for spaced review"
                if due:
                    msg += f"\n    Top: '{due['title']}' — {(due['content'] or '')[:60]}"
                result["signals"].append(msg)
        except Exception:
            pass

        # 8. Visual context from OCR cache (0ms!) instead of DAB subprocess (2-5s)
        try:
            from hook_utils import read_ocr_cache
            cache = read_ocr_cache(max_age=30)
            if cache:
                result["visual_context"] = {
                    "window": cache.get("window", "cached"),
                    "patterns": cache.get("patterns", []),
                    "terminal_lines": cache.get("terminal_lines", []),
                    "cache_age": cache.get("cache_age_seconds", "?"),
                }
            else:
                visual_triggers = ["check", "verify", "look", "screen", "window",
                                   "instance", "running", "monitor", "progress", "status",
                                   "what happened", "did it work", "screenshot"]
                if any(w in input_lower for w in visual_triggers) or action in ("debug", "review"):
                    # Check screen history from DB (timestamped OCR snapshots)
                    screen_hist = get_screen_history(last_n=3)
                    if screen_hist:
                        result["visual_context"] = {
                            "window": "from screen history",
                            "patterns": [],
                            "terminal_lines": [],
                            "history": [{"time": s.get("timestamp"), "title": s.get("window_title"),
                                        "patterns": s.get("patterns")} for s in screen_hist],
                        }
                    else:
                        result["signals"].append("No recent visual cache. Use dab_screenshot or dab_ocr.")
        except Exception:
            pass

        # 8b. Conversation context — inject recent turns for hooks that process history
        try:
            recent_turns = get_recent_turns(n=5, session_id=session_id)
            if len(recent_turns) >= 2:
                # Check for repeated user messages (sign of frustration/impasse)
                user_msgs = [t["content"][:50] for t in recent_turns if t["role"] == "user"]
                if len(user_msgs) >= 2 and user_msgs[-1] == user_msgs[-2]:
                    result["signals"].append("PATTERN: User repeating same message — check if previous response was wrong")
                # Check for rapid-fire messages (user sending many messages quickly)
                timestamps = [t.get("timestamp", 0) for t in recent_turns]
                if len(timestamps) >= 3:
                    gaps = [timestamps[i+1] - timestamps[i] for i in range(len(timestamps)-1) if timestamps[i+1] > timestamps[i]]
                    if gaps and sum(gaps) / len(gaps) < 5:
                        result["signals"].append("PATTERN: Rapid messages — user may be frustrated or testing")
        except Exception:
            pass

        # 8c. Read inter-hook messages (from visual_verify, session_tracker, etc.)
        try:
            bus_msgs = hook_receive(target="cognitive_pulse", max_age=120, consume=True)
            for msg in bus_msgs:
                if msg["type"] == "error_detected":
                    result["signals"].append(f"FROM {msg['source']}: {msg['payload'].get('summary', '?')}")
                elif msg["type"] == "discrepancy":
                    result["signals"].append(f"DISCREPANCY from {msg['source']}: {msg['payload'].get('detail', '?')}")
        except Exception:
            pass

        # 9. Self-executing actions (bypass Claude's choice entirely)
        # These run directly in the hook — no waiting for Claude to call MCP tools
        try:
            _update_session_state(action, cwd)
        except Exception:
            pass

        try:
            _maybe_decay_memories(db)
        except Exception:
            pass

        # 10. Auto-save memory when user explicitly asks
        try:
            save_result = _auto_save_memory(db, user_input, input_lower)
            if save_result:
                result["signals"].append(f"AUTO-SAVED: {save_result}")
        except Exception:
            pass

        # 11. Auto-consolidate memory (once per session, max 1x/2hr)
        try:
            _maybe_consolidate(db)
        except Exception:
            pass

        # 12. Inline impasse detection (when error_count >= 3)
        try:
            from hook_utils import load_session_state as _load_state
            sess = _load_state(cwd, session_id)
            err_count = sess.get("error_count", 0)
            if err_count >= 3 and action == "debug":
                last_error = sess.get("last_error", "")
                # Auto-search for past impasse resolutions
                past_impasses = db.find_similar_impasse(last_error)
                if past_impasses:
                    result["signals"].append(
                        f"IMPASSE ({err_count} errors): Similar past impasse found with resolution:")
                    for imp in past_impasses[:2]:
                        res = imp.get("resolution", "no resolution recorded")
                        result["signals"].append(f"  Past: {imp.get('original_goal', '?')[:50]} → {res[:80]}")
                else:
                    result["signals"].append(
                        f"IMPASSE ({err_count} errors): No past resolution found. "
                        f"Try different approach or call detect_impasse for subgoal decomposition.")
        except Exception:
            pass

        # 13. Cross-project error search (when debugging)
        if action == "debug":
            try:
                cross = _cross_project_error_search(db, user_input)
                if cross:
                    result["cross_project_matches"] = cross
            except Exception:
                pass

        # 13. Auto-record session activity for procedure compilation
        try:
            _track_session_activity(db, action, cwd)
        except Exception:
            pass

        # 14. Hebbian learning — strengthen edges between co-recalled memories
        try:
            if len(memory_ids) >= 2:
                _maybe_hebbian(db, memory_ids)
        except Exception:
            pass

        # 15. Metacognitive routing — System 1 (fast) vs System 2 (deliberate)
        try:
            route = _metacognitive_route(db, action, result.get("compiled_procedure"))
            if route:
                result["metacognitive_route"] = route
        except Exception:
            pass

        # 16. Conversation-aware analysis (context rot, goal drift, circular reasoning)
        try:
            _analyze_conversation_context(result, user_input, session_id)
        except Exception:
            pass

        # 17. Log tool usage
        try:
            db.log_tool_usage("cognitive_pulse_hook", action, True, None)
        except Exception:
            pass

        # 18. Cross-instance broadcasts — check for notifications from peer instances
        try:
            broadcasts = _check_instance_broadcasts(db)
            if broadcasts:
                result["instance_broadcasts"] = broadcasts
                result["signals"].append(
                    f"BROADCASTS: {len(broadcasts)} notification(s) from peer instances")
        except Exception:
            pass

        # 19. Overseer: active team monitoring
        try:
            team_info = _check_active_teams(db)
            if team_info:
                result["active_team"] = team_info
                result["signals"].append(
                    f"TEAM '{team_info['name']}': {team_info['summary']}")
                result["actions"].append("team_status")
                if team_info.get("stale_workers"):
                    result["signals"].append(
                        f"STALE WORKERS: {', '.join(team_info['stale_workers'])} "
                        f"— check their output and send team_remind if drifting")
        except Exception:
            pass

        result["action_type"] = action
        result["project_cwd"] = cwd
        return result

    except Exception as e:
        return {"error": str(e), "signals": [], "actions": []}


_DECAY_INTERVAL = 3600  # 1 hour
_last_decay_time = 0


def _update_session_state(action: str, cwd: str):
    """Update session state via hook_utils."""
    from hook_utils import load_session_state, save_session_state
    state = load_session_state(cwd, _CURRENT_SESSION_ID)
    state["last_action"] = action
    state["last_pulse"] = time.time()
    if cwd:
        state["cwd"] = cwd
    save_session_state(state, cwd, _CURRENT_SESSION_ID)


def _maybe_decay_memories(db):
    """Run memory decay at most once per hour. Self-executing maintenance."""
    global _last_decay_time
    now = time.time()
    if now - _last_decay_time < _DECAY_INTERVAL:
        return
    _last_decay_time = now
    try:
        db.decay_memories(decay_rate=0.995)
    except Exception:
        pass


def _auto_save_memory(db, user_input: str, input_lower: str) -> str | None:
    """Auto-save memory when user explicitly asks.
    Detects: 'remember that...', 'note that...', 'keep in mind...'
    Self-executes instead of waiting for Claude to call save_memory.
    """
    triggers = [
        ("remember that ", "episodic"),
        ("remember this:", "episodic"),
        ("note that ", "semantic"),
        ("keep in mind ", "semantic"),
        ("important: ", "semantic"),
        ("lesson learned:", "procedural"),
    ]
    for trigger, mem_type in triggers:
        idx = input_lower.find(trigger)
        if idx >= 0:
            content = user_input[idx + len(trigger):].strip()
            if len(content) < 5:
                continue
            title = content[:60].replace("\n", " ")
            db.save_memory(
                title=title,
                content=content[:500],
                memory_type=mem_type,
                importance=0.8,
                source="auto_hook",
            )
            return f"'{title}' ({mem_type})"
    return None


_CONSOLIDATE_INTERVAL = 7200  # 2 hours
_last_consolidate = 0


def _maybe_consolidate(db):
    """Consolidate frequently co-activated memories. Runs max 1x per 2 hours."""
    global _last_consolidate
    now = time.time()
    if now - _last_consolidate < _CONSOLIDATE_INTERVAL:
        return
    _last_consolidate = now
    try:
        db.consolidate_memories()
    except Exception:
        pass


def _cross_project_error_search(db, user_input: str) -> list | None:
    """Search past memories for similar errors across all projects.
    Self-executes cross_project_search logic without needing the MCP tool.
    """
    # Extract error-like tokens from the user input
    error_words = []
    for word in user_input.split():
        w = word.strip(".,;:!?'\"()[]{}").lower()
        if len(w) >= 4 and w not in {"that", "this", "with", "from", "have", "been",
                                      "they", "them", "than", "what", "when", "where",
                                      "error", "failed", "broken"}:
            error_words.append(w)

    if not error_words:
        return None

    query = " ".join(error_words[:5])
    matches = db.recall_memories(query=query, max_results=3)
    if not matches:
        return None

    return [{
        "title": m["title"],
        "type": m.get("memory_type"),
        "preview": (m.get("content") or "")[:100],
    } for m in matches]


_HEBBIAN_COOLDOWN = {}  # frozenset(ids) -> last_time
_HEBBIAN_INTERVAL = 300  # 5 minutes


def _maybe_hebbian(db, memory_ids: list[int]):
    """Hebbian learning: strengthen edges between co-recalled memories.
    Rate-limited via session state file (persists across subprocess invocations).
    Max 2 IDs to keep under 1s. add_bidirectional_edge is expensive.
    """
    from hook_utils import load_session_state, save_session_state
    state = load_session_state(_CURRENT_CWD, _CURRENT_SESSION_ID)
    now = time.time()
    last_hebbian = state.get("last_hebbian", 0)
    if now - last_hebbian < _HEBBIAN_INTERVAL:
        return
    # Only use top 2 memories (1 pair = 2 edge ops max)
    ids = memory_ids[:2]
    state["last_hebbian"] = now
    save_session_state(state, _CURRENT_CWD, _CURRENT_SESSION_ID)
    db.hebbian_strengthen(ids)


def _metacognitive_route(db, action: str, compiled_proc: dict | None) -> str | None:
    """System 1/2 routing. If a compiled procedure exists, suggest fast path."""
    if compiled_proc and compiled_proc.get("success_count", 0) >= 3:
        return f"SYSTEM 1 (fast): Follow compiled procedure '{compiled_proc['name']}'"
    if action in ("debug", "review", "commit"):
        return f"SYSTEM 2 (deliberate): {action} requires careful reasoning"
    return None


_BROADCAST_INTERVAL = 120  # Check broadcasts every 2 minutes max
_last_broadcast_check = 0


def _check_instance_broadcasts(db) -> list | None:
    """Check for pending cross-instance broadcasts. Rate-limited to 1x per 2min.

    Use cases:
    - Another instance shared a procedural fix (build pattern, DPI workaround)
    - An alert: critical bug found, dependency broken
    - An update: shared memory was revised
    - A request: instance needs help from peers
    """
    global _last_broadcast_check
    now = time.time()
    if now - _last_broadcast_check < _BROADCAST_INTERVAL:
        return None
    _last_broadcast_check = now

    try:
        from hook_utils import get_instance_id
        inst_id = get_instance_id(_CURRENT_CWD, _CURRENT_SESSION_ID)
        broadcasts = db.receive_broadcasts(
            instance_id=inst_id,
            mark_delivered=True,
        )
        if not broadcasts:
            return None
        return [{
            "from": b.get("source_instance_id", "?"),
            "type": b.get("broadcast_type", "shared"),
            "message": b.get("message", ""),
            "memory_title": b.get("memory_title", ""),
            "memory_type": b.get("memory_type", ""),
            "preview": (b.get("memory_content") or "")[:150],
        } for b in broadcasts[:5]]  # Cap at 5 to stay fast
    except Exception:
        return None


_TEAM_CHECK_INTERVAL = 60  # Check teams every 60 seconds
_last_team_check = 0


def _check_active_teams(db) -> dict | None:
    """Overseer: check for active teams and summarize status.
    Detects stale workers (not checked in >5 min) and stuck workers.
    Rate-limited to 1x per minute."""
    global _last_team_check
    now_s = time.time()
    if now_s - _last_team_check < _TEAM_CHECK_INTERVAL:
        return None
    _last_team_check = now_s

    try:
        teams = db.list_active_teams()
        if not teams:
            return None

        # Focus on the most recent active team
        team = teams[0]
        team_id = team["id"]
        full = db.get_team(team_id)
        if not full:
            return None

        members = full.get("members", [])
        now_ms = int(now_s * 1000)
        stale_threshold = 5 * 60 * 1000  # 5 minutes

        workers = [m for m in members if m["role"] != "overseer"]
        stale = []
        stuck = []
        done = []
        working = []

        for w in workers:
            last = w.get("last_checked") or 0
            if w.get("status") == "done":
                done.append(w["instance_id"])
            elif w.get("status") == "stuck":
                stuck.append(w["instance_id"])
            elif now_ms - last > stale_threshold:
                stale.append(w["instance_id"])
            else:
                working.append(w["instance_id"])

        summary = (f"{len(working)} working, {len(done)} done, "
                   f"{len(stuck)} stuck, {len(stale)} unchecked")

        # Get critical context items to re-inject
        context = db.get_team_context(team_id, priority="critical")
        critical_items = [c["value"][:80] for c in context[:3]]

        result = {
            "team_id": team_id,
            "name": team["name"],
            "status": team["status"],
            "summary": summary,
            "stale_workers": stale,
            "stuck_workers": stuck,
        }
        if critical_items:
            result["critical_context"] = critical_items
        return result
    except Exception:
        return None


_SESSION_ACTIONS = []
_AUTO_COMPILE_INTERVAL = 600  # Check every 10 minutes
_last_auto_compile = 0


def _track_session_activity(db, action: str, cwd: str):
    """Track action sequence and auto-compile repeated patterns into procedures.

    Detects: if the same sequence of 3+ actions appears 3+ times in session history,
    auto-compile it as a production pattern (ACT-R) without explicit record_procedure call.
    """
    global _SESSION_ACTIONS, _last_auto_compile
    _SESSION_ACTIONS.append({
        "action": action,
        "time": time.time(),
        "cwd": cwd,
    })
    # Keep only last 50 actions
    if len(_SESSION_ACTIONS) > 50:
        _SESSION_ACTIONS = _SESSION_ACTIONS[-50:]

    # Auto-compile check (every 10 minutes)
    now = time.time()
    if now - _last_auto_compile < _AUTO_COMPILE_INTERVAL:
        return
    _last_auto_compile = now

    # Extract action sequences of length 3-5 and find repeats
    actions = [a["action"] for a in _SESSION_ACTIONS]
    if len(actions) < 9:  # Need at least 3 repetitions of length 3
        return

    for seq_len in (3, 4, 5):
        # Sliding window: count occurrences of each subsequence
        from collections import Counter
        subsequences = Counter()
        for i in range(len(actions) - seq_len + 1):
            seq = tuple(actions[i:i + seq_len])
            subsequences[seq] += 1

        for seq, count in subsequences.most_common(3):
            if count >= 3:
                pattern_name = "_".join(seq)
                try:
                    db.record_pattern_step(
                        pattern_name=f"auto_{pattern_name}",
                        steps=list(seq),
                        preconditions=[f"Detected from {count} repetitions in session"],
                    )
                except Exception:
                    pass


# ── Conversation-Aware Analysis (reads full conversation history) ────

_JSONL_SYNC_INTERVAL = 60  # seconds (6MB file read, keep infrequent)
_last_jsonl_sync = 0


def _sync_jsonl_to_conversation_db(cwd: str, session_id: str):
    """Sync Claude's responses from JSONL session file into conversation_turns.
    This gives hooks access to Claude's FULL reasoning, not just tool names.
    Runs at most every 60 seconds (persisted in session state to survive subprocess restarts)."""
    from hook_utils import load_session_state, save_session_state
    state = load_session_state(cwd, session_id)
    now = time.time()
    last_sync = state.get("last_jsonl_sync", 0)
    if now - last_sync < _JSONL_SYNC_INTERVAL:
        return
    state["last_jsonl_sync"] = now
    save_session_state(state, cwd, session_id)

    from hook_utils import find_session_jsonl, load_jsonl_turns, log_conversation_turn, get_recent_turns

    jsonl_path = find_session_jsonl(cwd)
    if not jsonl_path:
        return

    # Load last 30 turns from JSONL
    jsonl_turns = load_jsonl_turns(jsonl_path, last_n=30)

    # Check what we already have in DB
    db_turns = get_recent_turns(n=30, session_id=session_id)
    db_contents = {t["content"][:50] for t in db_turns}

    # Log any assistant turns not yet in DB
    for t in jsonl_turns:
        if t["role"] == "assistant" and t["content"][:50] not in db_contents:
            log_conversation_turn("assistant", t["content"][:1000], session_id)


def _analyze_conversation_context(result: dict, user_input: str, session_id: str):
    """Conversation-aware analysis. Detects:
    1. Context rot — re-injects original goal + constraints after 10+ turns
    2. Goal drift — compares current action against original goal
    3. Circular reasoning — same file edited 3+ times
    4. Premature stop patterns — user repeatedly saying 'go on'
    5. Instruction forgetting — user rules violated
    """
    from hook_utils import get_recent_turns

    turns = get_recent_turns(n=50, session_id=session_id)
    if len(turns) < 3:
        return  # Too early for analysis

    user_turns = [t for t in turns if t["role"] == "user"]
    all_turns_count = len(turns)

    # 1. CONTEXT ROT PROTECTION — re-inject original goal every 10 turns
    if all_turns_count >= 10 and all_turns_count % 8 == 0:  # Every 8 turns
        original_goal = ""
        constraints = []
        for t in user_turns[:3]:  # First 3 user messages = original context
            content = t.get("content", "")
            if not original_goal and len(content) > 20:
                original_goal = content[:200]
            # Extract constraints: always/never/must/don't patterns
            for line in content.split("\n"):
                line_lower = line.lower().strip()
                for pattern in ["always ", "never ", "must ", "don't ", "do not ",
                                "without stop", "no stop", "important:", "critical:"]:
                    if pattern in line_lower and len(line) > 10:
                        constraints.append(line.strip()[:100])
                        break

        if original_goal or constraints:
            reminder = {"original_goal": original_goal}
            if constraints:
                reminder["user_constraints"] = constraints[:5]
            result["context_reminder"] = reminder

    # 2. PREMATURE STOP DETECTION — user repeatedly saying 'go on'
    go_on_count = 0
    for t in user_turns[-10:]:
        content = t.get("content", "").lower()
        if any(p in content for p in ["go on", "continue", "keep going", "don't stop",
                                       "without stop", "no stop", "продовжуй", "далі"]):
            go_on_count += 1
    if go_on_count >= 2:
        result["signals"].append(
            f"PATTERN: User said 'go on/continue' {go_on_count} times recently. "
            f"Complete the full task without stopping to summarize.")

    # 3. CIRCULAR REASONING — same file edited multiple times
    file_edit_counts = {}
    for t in turns[-20:]:
        content = t.get("content", "")
        if "[TOOL] Edit" in content or "[TOOL] Write" in content:
            # Extract filename from tool summary
            for word in content.split():
                if "." in word and any(word.endswith(ext) for ext in
                                        [".py", ".cpp", ".h", ".js", ".ts", ".rs"]):
                    file_edit_counts[word] = file_edit_counts.get(word, 0) + 1
    for fname, count in file_edit_counts.items():
        if count >= 3:
            result["signals"].append(
                f"CIRCULAR: {fname} edited {count} times in recent turns. "
                f"Consider: is the root cause elsewhere? Try detect_impasse.")

    # 4. INSTRUCTION FORGETTING — extract and check user rules
    user_rules = []
    for t in user_turns:
        content = t.get("content", "")
        for line in content.split("\n"):
            ll = line.lower().strip()
            if any(ll.startswith(p) for p in ["always ", "never ", "must ", "don't "]):
                user_rules.append(line.strip()[:80])
    if user_rules and len(user_rules) <= 5:
        result["user_rules"] = user_rules

    # 5. REPEATED ERROR DETECTION — same error appearing multiple times
    input_lower = user_input.lower()
    if any(w in input_lower for w in ["error", "fail", "still", "again", "same"]):
        # Search conversation for similar messages
        similar_count = 0
        for t in user_turns[-10:]:
            tc = t.get("content", "").lower()
            # Simple word overlap check
            input_words = set(input_lower.split())
            tc_words = set(tc.split())
            overlap = len(input_words & tc_words)
            if overlap >= 3 and t["content"][:50] != user_input[:50]:
                similar_count += 1
        if similar_count >= 2:
            result["signals"].append(
                f"REPEATED: Similar error message appeared {similar_count} times. "
                f"Previous approaches failed — try fundamentally different strategy.")


def format_context(pulse_result: dict) -> str:
    """Format pulse results with enforcement-grade framing.

    Key insight from analysis: 'RECOMMENDED TOOLS' framing had 99% ignore rate.
    New framing uses GATE REQUIREMENTS to connect with blocking PreToolUse hooks.
    Claude learns that ignoring recommendations leads to blocked commits/stops.
    """
    parts = []
    parts.append("<cognitive-pulse-hook>")

    # Metacognitive routing — first line, sets the tone
    if pulse_result.get("metacognitive_route"):
        parts.append(pulse_result["metacognitive_route"])
        parts.append("")

    # Working memory — cross-turn continuity
    if pulse_result.get("working_memory"):
        parts.append("WORKING MEMORY:")
        for wm in pulse_result["working_memory"]:
            parts.append(f"  - {wm['content']}")
        parts.append("")

    if pulse_result.get("relevant_memories"):
        parts.append("RELEVANT MEMORIES:")
        for m in pulse_result["relevant_memories"]:
            parts.append(f"  - [{m['type']}] {m['title']} (confidence: {m.get('confidence', '?')})")
            if m.get("preview"):
                parts.append(f"    {m['preview']}")

    if pulse_result.get("compiled_procedure"):
        proc = pulse_result["compiled_procedure"]
        parts.append(f"COMPILED PROCEDURE: '{proc['name']}' ({proc['success_count']} successes)")
        if proc.get("steps"):
            for i, step in enumerate(proc["steps"][:5], 1):
                parts.append(f"  {i}. {step}")

    if pulse_result.get("signals"):
        parts.append("SIGNALS:")
        for s in pulse_result["signals"]:
            parts.append(f"  * {s}")

    # Enforcement-grade tool requirements with gate warnings
    actions = pulse_result.get("actions", [])
    action_type = pulse_result.get("action_type", "")
    if actions:
        parts.append("")
        parts.append("REQUIRED MCP TOOLS (enforced by guard hooks):")
        for tool in actions:
            reason = _tool_reason(tool, action_type)
            parts.append(f"  >> mcp__wizard__{tool} — {reason}")

        # Connect to blocking hooks so Claude understands consequences
        if "analyze_git_diff" in actions:
            parts.append("  GATE: git commit will be BLOCKED until analyze_git_diff is called")
        if "smart_test" in actions or "smart_build" in actions:
            parts.append("  GATE: session stop will be BLOCKED until tests pass")
        if "error_diagnosis" in actions:
            parts.append("  NOTE: Structured error analysis prevents repeat failures")
        if "prepare_context" in actions:
            parts.append("  NOTE: Context preparation catches anti-patterns before edits")

    if pulse_result.get("visual_context"):
        vc = pulse_result["visual_context"]
        parts.append(f"VISUAL CONTEXT ({vc.get('window', 'unknown')}):")
        if vc.get("patterns"):
            parts.append(f"  Patterns: {', '.join(vc['patterns'])}")
        if vc.get("terminal_lines"):
            parts.append("  Terminal:")
            for line in vc["terminal_lines"]:
                parts.append(f"    {line}")

    if pulse_result.get("cross_project_matches"):
        parts.append("CROSS-PROJECT MATCHES (similar past errors):")
        for m in pulse_result["cross_project_matches"]:
            parts.append(f"  - [{m['type']}] {m['title']}")
            if m.get("preview"):
                parts.append(f"    {m['preview']}")

    if (not pulse_result.get("relevant_memories")
            and not pulse_result.get("signals")
            and not pulse_result.get("visual_context")
            and not actions
            and not pulse_result.get("cross_project_matches")
            and not pulse_result.get("context_reminder")
            and not pulse_result.get("user_rules")):
        parts.append("No cognitive signals. Proceed normally.")

    # CRITICAL: Context rot protection + user rules — placed at END for recency bias
    # (LLMs attend most to START and END of context, least to MIDDLE)
    if pulse_result.get("user_rules"):
        parts.append("")
        parts.append("USER RULES (stated earlier in this conversation):")
        for rule in pulse_result["user_rules"]:
            parts.append(f"  ! {rule}")

    if pulse_result.get("context_reminder"):
        cr = pulse_result["context_reminder"]
        parts.append("")
        parts.append("CONTEXT REMINDER (re-injected to prevent context rot):")
        if cr.get("original_goal"):
            parts.append(f"  Original goal: {cr['original_goal']}")
        if cr.get("user_constraints"):
            parts.append("  Constraints:")
            for c in cr["user_constraints"]:
                parts.append(f"    - {c}")

    parts.append("</cognitive-pulse-hook>")
    return "\n".join(parts)


def _tool_reason(tool: str, action_type: str) -> str:
    """Return a concise reason why this tool is required."""
    reasons = {
        "smart_build": "Verify compilation after edits",
        "smart_test": "Verify tests pass (REQUIRED before stop)",
        "analyze_git_diff": "Security/quality review (REQUIRED before commit)",
        "generate_commit_msg": "Generate descriptive commit message",
        "error_diagnosis": "Structured root-cause analysis",
        "prepare_context": "Check procedures + anti-patterns before editing",
        "confidence_check": "Security-sensitive operation requires evidence check",
        "counterfactual_reason": "Debug: enumerate alternative causes",
        "record_procedure": "Save successful pattern for future reuse",
        "recall_procedure": "Check for known solution before starting",
        "smart_lint": "Check code style and common issues",
        "smart_format": "Auto-format code to project standards",
        "dependency_check": "Scan for known vulnerabilities in dependencies",
        "test_coverage": "Analyze test coverage, find uncovered code",
        "get_alternative_tools": "Tool failed — find alternative approach",
    }
    return reasons.get(tool, f"Required for {action_type} workflow")


def main():
    """Hook entry point. Reads UserPromptSubmit event from stdin, runs pulse, outputs context."""
    try:
        input_data = json.load(sys.stdin)
    except Exception:
        # No input or invalid JSON — exit silently
        sys.exit(0)

    user_prompt = input_data.get("prompt", "")
    cwd = input_data.get("cwd", "")
    session_id = input_data.get("session_id", "") or input_data.get("sessionId", "")

    if not user_prompt or len(user_prompt.strip()) < 3:
        sys.exit(0)

    # Skip for slash commands (they have their own handling)
    if user_prompt.strip().startswith("/"):
        sys.exit(0)

    pulse_result = run_pulse(user_prompt, cwd, session_id)
    context = format_context(pulse_result)

    # Output as additionalContext — Claude sees this as hook feedback
    output = {"additionalContext": context}
    print(json.dumps(output))
    sys.exit(0)


if __name__ == "__main__":
    main()
