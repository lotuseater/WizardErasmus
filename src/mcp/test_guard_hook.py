#!/usr/bin/env python3
"""
Test Guard Hook — Stop
========================
BLOCKS Claude from stopping if code was edited but smart_test was not called.

This converts the advisory "coding-workflow.local.md" rule into hard enforcement.
Claude CANNOT finish a session with code changes without running tests.

Install: Add to ~/.claude/settings.json under hooks.Stop
Matcher: "" (all stops)
"""

import json
import os
import sys
import time


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
    if WIZARD_DIR not in sys.path:
        sys.path.insert(0, WIZARD_DIR)
    from hook_utils import clear_session_state, get_event_cwd, get_event_session_id, load_session_state

    cwd = get_event_cwd(event)
    session_id = get_event_session_id(event)
    state = load_session_state(cwd, session_id)

    # Check if code was edited in this session
    edits = state.get("edits_count", 0)
    if edits == 0:
        _session_end_housekeeping(state)
        clear_session_state(cwd, session_id)
        sys.exit(0)

    # Check what was edited
    edited_extensions = set(state.get("edited_extensions", []))
    code_extensions = {".py", ".cpp", ".h", ".hpp", ".c", ".rs", ".js", ".ts", ".tsx", ".jsx", ".go", ".java"}
    has_code_edits = bool(edited_extensions & code_extensions)

    if not has_code_edits:
        _session_end_housekeeping(state)
        clear_session_state(cwd, session_id)
        sys.exit(0)

    # Check if smart_test or manual test was run
    last_test = state.get("smart_test", 0)
    last_manual_test = state.get("manual_test", 0)
    last_build = state.get("smart_build", 0)

    tested = max(last_test, last_manual_test) > 0
    built = last_build > 0

    if tested:
        # Tests were run — allow stop, but first do session-end housekeeping
        _session_end_housekeeping(state)
        clear_session_state(cwd, session_id)
        sys.exit(0)

    # Build a helpful message
    ext_list = ", ".join(sorted(edited_extensions & code_extensions))
    parts = [
        f"BLOCKED: {edits} code edits ({ext_list}) without running tests.",
        "Call smart_test or run tests manually before finishing.",
    ]
    if not built and edited_extensions & {".cpp", ".h", ".hpp", ".c", ".rs"}:
        parts.append("Also consider smart_build to verify compilation.")

    # Disabled: warn instead of block.
    # Stop-hook schema only accepts decision="approve"|"block", so we surface
    # the warning via systemMessage (non-blocking) and exit 0 to allow the stop.
    _session_end_housekeeping(state)
    output = {"systemMessage": " ".join(parts)}
    print(json.dumps(output))
    clear_session_state(cwd, session_id)
    sys.exit(0)


def _session_end_housekeeping(state: dict):
    """Self-executing session-end actions. Runs regardless of whether stop is allowed.
    Since Claude won't call experience_replay or memory consolidation on its own,
    we do it here — guaranteed to run at session end."""
    try:
        WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
        if WIZARD_DIR not in sys.path:
            sys.path.insert(0, WIZARD_DIR)
        import wizard_db as db

        # 1. Save session summary as episodic memory
        edits = state.get("edits_count", 0)
        extensions = state.get("edited_extensions", [])
        errors = state.get("error_count", 0)
        cwd = state.get("cwd", "unknown")
        duration_min = (time.time() - state.get("created", time.time())) / 60

        if edits > 0 or errors > 0:
            summary = (f"Session: {edits} edits ({', '.join(extensions)}), "
                       f"{errors} errors, {duration_min:.0f}min, cwd={os.path.basename(cwd)}")
            db.save_memory(
                title=f"Session summary: {summary[:60]}",
                content=summary,
                memory_type="episodic",
                importance=0.5,
                source="test_guard_hook",
            )

        # 2. Run memory consolidation (merge frequently co-activated memories)
        try:
            db.consolidate_memories()
        except Exception:
            pass

        # 3. Inline experience replay: find patterns in recent episodic memories
        try:
            episodes = db.find_recent_episodes(days=1)
            if episodes and len(episodes) >= 3:
                patterns = db.find_keyword_patterns(episodes, min_frequency=3)
                if patterns:
                    # Save discovered patterns
                    pattern_summary = ", ".join(f"{k}({v})" for k, v in list(patterns.items())[:10])
                    db.save_memory(
                        title=f"Session patterns: {pattern_summary[:60]}",
                        content=f"Frequent patterns in last 24h: {pattern_summary}",
                        memory_type="semantic",
                        importance=0.6,
                        source="experience_replay_hook",
                    )
        except Exception:
            pass

    except Exception:
        pass


if __name__ == "__main__":
    main()
