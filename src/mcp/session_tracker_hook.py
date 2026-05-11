#!/usr/bin/env python3
"""
Session Tracker Hook — PostToolUse
=====================================
Records when prerequisite tools are called and when code is edited.
Maintains a session state file that guard hooks (commit_guard, test_guard) read.

Tracks:
- analyze_git_diff calls (needed before commit)
- smart_test / manual test calls (needed before stop)
- smart_build calls (needed for compiled languages)
- Edit/Write calls with file extensions (to know if code was changed)
- error_diagnosis, confidence_check (general tracking)

Install: Add to ~/.claude/settings.json under hooks.PostToolUse
Matcher: "mcp__wizard__|Edit|Write|Bash"
"""

import json
import os
import re
import sys
import time
# UTF-8 stdout — Windows default cp1251 can't encode em-dashes etc.
# Without this, `print()` raises UnicodeEncodeError → bare-except swallows
# it → the hook silently emits NOTHING. See commit eb5f0cd for context.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

# MCP tools we track as prerequisites
TRACKED_TOOLS = {
    "mcp__wizard__analyze_git_diff",
    "mcp__wizard__smart_test",
    "mcp__wizard__smart_build",
    "mcp__wizard__error_diagnosis",
    "mcp__wizard__confidence_check",
    "mcp__wizard__prepare_context",
    "mcp__wizard__record_procedure",
    # Discovery tools — tracked so smart_tool_gate_hook can verify the
    # orchestrator called one before issuing a broad Glob/Grep.
    "mcp__wizard__first_moves_predict",
    "mcp__wizard__recall_memories",
    "mcp__wizard__cross_project_search",
    "mcp__wizard__search_symbols",
    "mcp__wizard__memory_hygiene_report",
    "mcp__wizard__codex_history_report",
    "mcp__repomix__pack_codebase",
    "mcp__repomix__grep_repomix_output",
}

# Tools that produce shareable knowledge → auto-broadcast
BROADCAST_TOOLS = {
    "mcp__wizard__record_procedure",  # Compiled fix pattern
    "mcp__wizard__resolve_impasse",   # Impasse resolution
}

# Tools whose outcomes should be persisted as episodic memory (item #37).
# Keep this narrow — every save becomes recall noise. Prefer tools whose
# pass/fail carries session-level meaning over chatty informational tools.
EPISODIC_OUTCOME_TOOLS = {
    "mcp__wizard__smart_test",       # test pass/fail is high-value history
    "mcp__wizard__smart_build",      # build success/fail ditto
    "mcp__wizard__error_diagnosis",  # error → diagnosis mapping worth recalling
    "mcp__wizard__analyze_git_diff", # security/quality flags on a commit
}

# Bash commands that count as "manual test"
TEST_COMMANDS = ["pytest", "ctest", "jest", "cargo test", "go test", "npm test", "yarn test"]
BUILD_COMMANDS = ["cmake --build", "make", "ninja", "cargo build", "msbuild", "dotnet build"]
WRAPPER_PREFIXES = ("echo ", "python", "py ", "printf", "cat ", "type ")


def _default_state(now: float) -> dict:
    return {"created": now, "edits_count": 0, "edited_extensions": []}


def _command_segments(command: str) -> list[str]:
    return [seg.strip() for seg in re.split(r"\|\||&&|[|;]", command.lower()) if seg.strip()]


def _is_manual_git_review_command(command: str) -> bool:
    """Treat direct git review commands as commit-guard prerequisites."""
    for segment in _command_segments(command):
        if segment.startswith(WRAPPER_PREFIXES):
            continue
        if segment.startswith(("git diff", "git status", "git show")):
            return True
        if segment.startswith("git log") and any(
                flag in segment for flag in (" -p", " --patch", " --stat", " --name-only", " --name-status")):
            return True
    return False


def _maybe_auto_compact(reason: str, cwd: str, session_id: str) -> None:
    """Best-effort dispatch of `/compact` to the managed Claude terminal at
    a milestone moment (test pass, git commit). The dispatcher itself
    handles cooldown, active-refactor detection, and channel fallback;
    this wrapper exists only to fail-open when the module isn't reachable
    or when this hook runs outside the managed-terminal context.
    """
    try:
        # The dispatcher lives one directory up at src/mcp/.
        import os as _os
        _here = _os.path.dirname(_os.path.abspath(__file__))
        if _here not in sys.path:
            sys.path.insert(0, _here)
        import claude_auto_compact_dispatcher as _dispatcher  # type: ignore
        _dispatcher.maybe_dispatch_compact(
            reason, cwd=cwd, session_id=session_id,
        )
    except Exception:
        # Hook fail-open: never let auto-compact dispatch failure abort
        # the session_tracker's main work (recording state for guards).
        pass


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})
    now = time.time()

    WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
    if WIZARD_DIR not in sys.path:
        sys.path.insert(0, WIZARD_DIR)
    from hook_utils import (
        get_event_cwd,
        get_event_session_id,
        get_instance_id,
        get_session_id,
        load_session_state,
        log_conversation_turn,
        save_session_state,
    )

    cwd = get_event_cwd(event)
    session_id = get_event_session_id(event)
    resolved_session_id = get_session_id(cwd, session_id)

    state = load_session_state(cwd, session_id)

    # Reset state if it's older than 2 hours (new session)
    if now - state.get("created", 0) > 7200:
        state = _default_state(now)
    if cwd:
        state["cwd"] = cwd

    # Track ALL tool calls to conversation DB (hooks get full context)
    try:
        # Log tool call as assistant action (so hooks can see what Claude did)
        tool_summary = f"[TOOL] {tool_name}"
        if isinstance(tool_input, dict):
            # Compact summary of tool input
            keys = list(tool_input.keys())[:3]
            tool_summary += f"({', '.join(keys)})"
        log_conversation_turn("assistant", tool_summary, resolved_session_id)
    except Exception:
        pass

    # Track MCP prerequisite tools
    if tool_name in TRACKED_TOOLS:
        short_name = tool_name.replace("mcp__wizard__", "")
        state[short_name] = now
        # Self-execute: log to wizard_db tool_usage for transition graph
        try:
            import wizard_db as db
            prev = state.get("last_tool")
            db.log_tool_usage(tool_name, state.get("last_action", "general"), True, prev)
        except Exception:
            pass

        # Auto-broadcast shareable knowledge to peer instances
        if tool_name in BROADCAST_TOOLS:
            _auto_broadcast_knowledge(tool_name, tool_input, event, cwd, session_id)

        # Auto-save high-signal tool outcomes as episodic memories (item #37)
        if tool_name in EPISODIC_OUTCOME_TOOLS:
            _auto_save_tool_outcome(tool_name, tool_input, event, cwd, session_id)

        state["last_tool"] = tool_name
        save_session_state(state, cwd, session_id)
        sys.exit(0)

    # Track file edits + memory contradiction check
    if tool_name in ("Edit", "Write", "MultiEdit"):
        file_path = ""
        new_content = ""
        if isinstance(tool_input, dict):
            file_path = tool_input.get("file_path", "")
            new_content = tool_input.get("new_string", "") or tool_input.get("content", "")
        if file_path:
            ext = os.path.splitext(file_path)[1].lower()
            if ext:
                extensions = set(state.get("edited_extensions", []))
                extensions.add(ext)
                state["edited_extensions"] = list(extensions)
                state["edits_count"] = state.get("edits_count", 0) + 1
                state["last_tool"] = tool_name

                # File churn tracking: count edits per file
                file_edits = state.get("file_edits", {})
                basename = os.path.basename(file_path)
                file_edits[basename] = file_edits.get(basename, 0) + 1
                state["file_edits"] = file_edits

                # Track last 5 edited paths so
                # claude_auto_compact_dispatcher._is_active_refactor()
                # can detect "3 edits to the same file in a row" (active
                # multi-step refactor) and skip the /compact dispatch.
                # Previously this field was never populated → guard was
                # permanently False → auto-compact could fire mid-refactor
                # and lose context the orchestrator still needed.
                recent = state.get("recent_edit_paths") or []
                if not isinstance(recent, list):
                    recent = []
                recent.append(file_path)
                state["recent_edit_paths"] = recent[-5:]

                save_session_state(state, cwd, session_id)

                # File churn warning at 10+ edits
                if file_edits[basename] >= 10 and file_edits[basename] % 5 == 0:
                    warning = (
                        f"<file-churn>\n"
                        f"CHURN ALERT: {basename} edited {file_edits[basename]} times this session.\n"
                        f"Consider: (1) Is the design flawed? (2) Would Write from scratch be better?\n"
                        f"(3) Break this file into smaller pieces.\n"
                        f"</file-churn>"
                    )
                    print(json.dumps({"additionalContext": warning}))

            # Memory contradiction check: search for memories that contradict this edit
            if new_content and ext in (".py", ".cpp", ".h", ".rs", ".js", ".ts"):
                contradiction = _check_memory_contradiction(new_content[:200], file_path)
                if contradiction:
                    output = {"additionalContext": contradiction}
                    print(json.dumps(output))
        sys.exit(0)

    # T2 (token_usage_patterns_2026_04_20.md): on the 3rd Read of the
    # same large source file, save a compact symbol outline as a
    # procedural memory so subsequent turns can Grep line ranges
    # instead of re-Reading the whole file. Pure Python — no MCP
    # dependency — so it runs reliably in every session.
    if tool_name == "Read":
        file_path = ""
        if isinstance(tool_input, dict):
            file_path = tool_input.get("file_path", "")
        if file_path:
            # Lift the smart_tool_gate_hook graphify-Read gate when the
            # orchestrator reads one of graphify_scout's predicted paths.
            # See smart_tool_gate_hook._graphify_consumed for the read side.
            try:
                pp = state.get("predicted_paths") or {}
                preds = pp.get("paths") if isinstance(pp, dict) else None
                if isinstance(preds, list) and preds:
                    norm_target = os.path.normcase(os.path.abspath(file_path))
                    for p in preds:
                        try:
                            norm_pred = os.path.normcase(os.path.abspath(str(p)))
                        except Exception:
                            continue
                        if norm_target == norm_pred:
                            state["graphify_path_consumed"] = now
                            save_session_state(state, cwd, session_id)
                            break
            except Exception:
                pass
            ext = os.path.splitext(file_path)[1].lower()
            if ext in (".py", ".cpp", ".cc", ".cxx", ".h", ".hh", ".hpp",
                       ".ts", ".tsx", ".js", ".jsx", ".mjs"):
                file_reads = state.get("file_reads", {})
                # Normalize to abs path so `foo.py` and `/abs/foo.py`
                # aggregate into the same counter.
                try:
                    key = os.path.abspath(file_path)
                except Exception:
                    key = file_path
                file_reads[key] = file_reads.get(key, 0) + 1
                state["file_reads"] = file_reads
                save_session_state(state, cwd, session_id)
                # Trigger on exactly the 3rd Read (not 4, 5, ...).
                if file_reads[key] == 3:
                    _maybe_save_hot_file_outline(key, cwd, session_id)
        sys.exit(0)

    # Track Bash commands for manual test/build detection
    if tool_name == "Bash":
        command = ""
        if isinstance(tool_input, dict):
            command = tool_input.get("command", "")
        elif isinstance(tool_input, str):
            command = tool_input
        cmd_lower = command.lower()

        for test_cmd in TEST_COMMANDS:
            if test_cmd in cmd_lower:
                state["manual_test"] = now
                save_session_state(state, cwd, session_id)
                # Auto-/compact opportunity: a clean test-pass is a clear
                # "discrete unit done" signal — context up to here is now
                # redundant. Best-effort; respects cooldown internally.
                _maybe_auto_compact("test_pass", cwd, session_id)
                break

        for build_cmd in BUILD_COMMANDS:
            if build_cmd in cmd_lower:
                state["manual_build"] = now
                save_session_state(state, cwd, session_id)
                # Auto-/compact opportunity: a clean build is a "discrete
                # unit done" signal just like a test-pass. Check the
                # tool_output for error keywords before dispatching.
                _build_output = str(event.get("tool_output", ""))[:2000].lower()
                _build_failed = any(kw in _build_output for kw in
                                    ("error:", " fatal", "failed", "undefined reference"))
                if not _build_failed:
                    _maybe_auto_compact("build_success", cwd, session_id)
                break

        # Detect a successful `git commit` — different from the review
        # commands above (diff/status/show); commit is a milestone signal.
        if cmd_lower.startswith("git commit") or " git commit " in (" " + cmd_lower):
            tool_output_for_commit = str(event.get("tool_output", ""))[:2000].lower()
            commit_succeeded = (
                "[" in tool_output_for_commit and "] " in tool_output_for_commit
                and "files changed" in tool_output_for_commit
            ) or "master " in tool_output_for_commit and "files changed" in tool_output_for_commit
            # More permissive fallback: commit message text in output without
            # an obvious failure marker.
            if not commit_succeeded:
                commit_succeeded = (
                    "files changed" in tool_output_for_commit
                    and "error" not in tool_output_for_commit
                    and "fatal" not in tool_output_for_commit
                )
            if commit_succeeded:
                state["last_git_commit"] = now
                save_session_state(state, cwd, session_id)
                _maybe_auto_compact("git_commit", cwd, session_id)

        if _is_manual_git_review_command(command):
            state["git_review"] = now
            state["last_git_review_command"] = command[:200]
            save_session_state(state, cwd, session_id)

        # Build death spiral detection: track consecutive build failures
        tool_output = str(event.get("tool_output", ""))[:1000].lower()
        is_build = any(b in cmd_lower for b in BUILD_COMMANDS)
        if is_build:
            if any(kw in tool_output for kw in ["error", "fail", "fatal", "undefined"]):
                consec = state.get("consecutive_build_failures", 0) + 1
                state["consecutive_build_failures"] = consec
                save_session_state(state, cwd, session_id)
                if consec >= 3 and consec % 3 == 0:
                    spiral_msg = (
                        f"<build-death-spiral>\n"
                        f"IMPASSE: {consec} consecutive build failures.\n"
                        f"STOP fixing symptoms. Steps:\n"
                        f"  1. Read the FULL error output (not just first error)\n"
                        f"  2. List ALL errors, not just the first\n"
                        f"  3. Is your approach fundamentally wrong?\n"
                        f"  4. Use detect_impasse for subgoal decomposition\n"
                        f"</build-death-spiral>"
                    )
                    print(json.dumps({"additionalContext": spiral_msg}))
            else:
                # Build succeeded — reset counter
                if state.get("consecutive_build_failures", 0) > 0:
                    state["consecutive_build_failures"] = 0
                    save_session_state(state, cwd, session_id)

    sys.exit(0)


def _check_memory_contradiction(edit_content: str, file_path: str) -> str | None:
    """Check if the edit contradicts any stored memory.
    Returns additionalContext string if contradiction found, None otherwise."""
    try:
        WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
        if WIZARD_DIR not in sys.path:
            sys.path.insert(0, WIZARD_DIR)
        import wizard_db as db

        # Search for memories related to the edited content
        query = f"{os.path.basename(file_path)} {edit_content[:80]}"
        memories = db.recall_memories(query=query, max_results=3)
        if not memories:
            return None

        # Check for keyword-level contradictions
        edit_lower = edit_content.lower()
        warnings = []
        for m in memories:
            content = (m.get("content") or "").lower()
            title = (m.get("title") or "").lower()
            combined = content + " " + title

            # Detect "never/must not/don't" contradictions
            if any(neg in combined for neg in ["never ", "must not ", "don't ", "do not ", "avoid "]):
                # Check if the forbidden thing appears in the edit
                for neg_phrase in ["never ", "must not ", "don't ", "do not ", "avoid "]:
                    idx = combined.find(neg_phrase)
                    if idx >= 0:
                        forbidden = combined[idx + len(neg_phrase):idx + len(neg_phrase) + 30].split(".")[0].strip()
                        if forbidden and any(w in edit_lower for w in forbidden.split()[:3] if len(w) > 3):
                            warnings.append(
                                f"Memory '{m['title']}' warns: ...{neg_phrase}{forbidden}...")
                            # Create defeater record (Pollock's undercutting defeater)
                            try:
                                db.add_defeater(
                                    target_id=m["id"],
                                    target_type="memory",
                                    defeater_type="undercutting",
                                    description=f"Edit contradicts rule: {neg_phrase}{forbidden}",
                                    source_evidence=edit_content[:200],
                                )
                            except Exception:
                                pass

            # Detect "must/always/required" contradictions (edit removes something required)
            if any(req in combined for req in ["must ", "always ", "required "]):
                pass  # Too complex for keyword matching, skip

        if warnings:
            msg = "\n".join(f"  - {w}" for w in warnings[:3])
            return (
                f"<memory-contradiction>\n"
                f"Edit may contradict stored knowledge:\n{msg}\n"
                f"Verify before proceeding.\n"
                f"</memory-contradiction>"
            )
        return None
    except Exception:
        return None


def _auto_broadcast_knowledge(tool_name: str, tool_input: dict, event: dict,
                              cwd: str = "", session_id: str = ""):
    """Auto-broadcast shareable knowledge from record_procedure/resolve_impasse.

    Use cases:
    - record_procedure: a compiled fix pattern other instances should learn
    - resolve_impasse: an impasse resolution that prevents other instances from
      getting stuck on the same issue
    """
    try:
        WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
        if WIZARD_DIR not in sys.path:
            sys.path.insert(0, WIZARD_DIR)
        import wizard_db as db

        inst_id = get_instance_id(cwd, session_id)
        tool_output = str(event.get("tool_output", ""))
        short = tool_name.replace("mcp__wizard__", "")

        if short == "record_procedure":
            pattern = tool_input.get("pattern_name", "unknown")
            # Save a shareable memory about this procedure
            mem_id = db.save_memory(
                memory_type="procedural",
                title=f"Compiled procedure: {pattern}",
                content=f"Procedure '{pattern}' compiled by instance {inst_id}. "
                        f"Steps: {tool_input.get('steps', '[]')[:300]}",
                keywords=f"procedure,compiled,{pattern}",
                instance_id=inst_id,
                visibility="global",
                source="auto_broadcast",
            )
            db.broadcast_memory(
                source_instance_id=inst_id,
                memory_id=mem_id,
                broadcast_type="update",
                message=f"New compiled procedure: {pattern}",
            )

        elif short == "resolve_impasse":
            goal = tool_input.get("original_goal", "unknown")[:80]
            resolution = tool_input.get("resolution", "")[:200]
            mem_id = db.save_memory(
                memory_type="procedural",
                title=f"Impasse resolution: {goal}",
                content=f"Impasse on '{goal}' resolved: {resolution}",
                keywords="impasse,resolution,fix",
                instance_id=inst_id,
                visibility="global",
                source="auto_broadcast",
            )
            db.broadcast_memory(
                source_instance_id=inst_id,
                memory_id=mem_id,
                broadcast_type="alert",
                message=f"Impasse resolved: {goal}",
            )
    except Exception:
        pass  # Never fail the hook


def _summarize_outcome(tool_name: str, output: str) -> tuple[str, str, str]:
    """Return (title, content, keywords) for an episodic outcome row.

    Heuristic parsing of tool_output — avoids importing tool internals.
    Caller is responsible for deduping.
    """
    short = tool_name.replace("mcp__wizard__", "")
    out_lower = output.lower()
    # Rough outcome classification
    if any(kw in out_lower for kw in ("passed", "ok", "success", "no issues", "clean")):
        outcome = "success"
    elif any(kw in out_lower for kw in ("fail", "error", "fatal", "exception", "traceback")):
        outcome = "failure"
    else:
        outcome = "neutral"
    title = f"{short} {outcome}"
    # Keep content compact — the full output is noisy and slow to embed.
    snippet = output.strip().replace("\r", "")[:400]
    content = f"{short} outcome={outcome}. Excerpt: {snippet}"
    keywords = f"{short},{outcome},auto_episodic"
    return title, content, keywords


def _auto_save_tool_outcome(tool_name: str, tool_input: dict, event: dict,
                             cwd: str = "", session_id: str = "") -> None:
    """Persist a high-signal tool outcome as an episodic memory.

    Dedup: skip if we already wrote an identical-title auto_episodic memory
    within the last 10 minutes (avoid spam for test reruns).
    """
    try:
        WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
        if WIZARD_DIR not in sys.path:
            sys.path.insert(0, WIZARD_DIR)
        import wizard_db as db
        from hook_utils import get_instance_id

        output = str(event.get("tool_output") or event.get("tool_response") or "")
        if not output or len(output) < 16:
            return  # Nothing meaningful to record

        title, content, keywords = _summarize_outcome(tool_name, output)

        # M1 (memory_system_audit_2026_04_20.md): with proactive testing
        # after every edit, smart_test/smart_build fire on every cycle
        # and the "success" outcomes drown out genuine signal. Gate
        # episodic saves to failure and neutral (= unclear/diagnostic)
        # outcomes. Override with WIZARD_MEMORY_SAVE_ALL_OUTCOMES=1 if
        # the older behavior is wanted for audit runs.
        save_all = os.environ.get("WIZARD_MEMORY_SAVE_ALL_OUTCOMES") == "1"
        if not save_all and ",success," in f",{keywords},":
            # analyze_git_diff success is still worth saving when the
            # content includes "flagged" (security warning) or "secret".
            content_lower = content.lower()
            high_signal_on_success = (
                "flagged" in content_lower
                or "secret" in content_lower
                or "vulnerab" in content_lower
                or "warning" in content_lower
            )
            if not high_signal_on_success:
                return

        # Dedup window: 10 minutes
        now_ms = int(time.time() * 1000)
        dedup_ms = 10 * 60 * 1000
        try:
            recent = db.recall_memories(
                memory_type="episodic",
                source="auto_episodic",
                max_results=5,
            )
            for m in recent:
                if m.get("title") == title:
                    ts = m.get("created_at") or 0
                    if (now_ms - int(ts)) < dedup_ms:
                        return  # Recent duplicate; skip
        except Exception:
            pass

        inst_id = get_instance_id(cwd, session_id)
        db.save_memory(
            memory_type="episodic",
            title=title,
            content=content,
            keywords=keywords,
            confidence=0.7,
            source="auto_episodic",
            instance_id=inst_id,
            visibility="global",
        )
    except Exception:
        pass  # Never fail the hook


def _maybe_save_hot_file_outline(abs_path: str, cwd: str = "",
                                  session_id: str = "") -> None:
    """T2: extract a symbol outline for a hot-read file and save it as a
    procedural memory. Called on the 3rd Read of the same file.

    Dedup via recall_memories: if we already saved an outline for this
    path in the last 30 minutes, skip.
    """
    try:
        WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
        if WIZARD_DIR not in sys.path:
            sys.path.insert(0, WIZARD_DIR)
        import wizard_db as db
        from hook_utils import get_instance_id
        from symbol_outline import extract_outline

        if not os.path.isfile(abs_path):
            return
        outline = extract_outline(abs_path)
        if not outline:
            return

        basename = os.path.basename(abs_path)
        title = f"outline: {basename}"

        # Dedup within 30 minutes using an in-process lookup for recent
        # entries. Avoids regenerating the same outline when the file
        # hasn't changed meaningfully.
        now_ms = int(time.time() * 1000)
        dedup_ms = 30 * 60 * 1000
        try:
            recent = db.recall_memories(
                memory_type="procedural",
                source="hot_file_outline",
                max_results=10,
            )
            for m in recent:
                if m.get("title") == title:
                    ts = m.get("created_at") or 0
                    if (now_ms - int(ts)) < dedup_ms:
                        return
        except Exception:
            pass

        inst_id = get_instance_id(cwd, session_id)
        db.save_memory(
            memory_type="procedural",
            title=title,
            content=outline,
            keywords=f"outline,{basename},hot_file,{os.path.splitext(basename)[1]}",
            confidence=0.8,
            source="hot_file_outline",
            instance_id=inst_id,
            visibility="global",
        )
    except Exception:
        pass  # Never fail the hook


if __name__ == "__main__":
    main()
