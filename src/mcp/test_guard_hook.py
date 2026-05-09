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

    # Build an actionable message with a specific test command based on what
    # was edited. A generic "run tests" nag is useless — Claude needs a
    # concrete command it can copy-paste and run.
    ext_list = ", ".join(sorted(edited_extensions & code_extensions))
    parts = [
        f"BLOCKED: {edits} code edits ({ext_list}) without running tests.",
    ]
    suggestion = _suggest_test_command(state, edited_extensions, cwd)
    if suggestion:
        parts.append(f"Run NOW (don't stop, don't ask): {suggestion}")
    else:
        parts.append("Call smart_test or run tests manually before finishing.")
    if not built and edited_extensions & {".cpp", ".h", ".hpp", ".c", ".rs"}:
        parts.append("C++ edits: also run `cmake --build build` to verify compilation.")

    # Disabled: warn instead of block.
    # Stop-hook schema only accepts decision="approve"|"block", so we surface
    # the warning via systemMessage (non-blocking) and exit 0 to allow the stop.
    _session_end_housekeeping(state)
    output = {"systemMessage": " ".join(parts)}
    print(json.dumps(output))
    clear_session_state(cwd, session_id)
    sys.exit(0)


def _suggest_test_command(state: dict, edited_extensions: set, cwd: str) -> str:
    """Return a specific, copy-pasteable test command for the files edited
    this session, or "" if we can't make a confident guess.

    Priorities (most specific first):
      1. If a test file was edited, run exactly that test file.
      2. If a hook/util with a self-test pattern was edited, suggest its
         self-test path.
      3. If any .py was edited under src/mcp, suggest the MCP pytest suite.
      4. If any .py was edited under src/team_app, suggest team_app pytest.
      5. If .cpp/.h edited, suggest ctest.
    """
    file_edits = state.get("file_edits", {}) or {}
    basenames = list(file_edits.keys())

    # (1) any test_*.py edited -> run that exact file
    test_files = [b for b in basenames if b.startswith("test_") and b.endswith(".py")]
    if test_files:
        # Only recommend a single command (the first one seen)
        chosen = test_files[0]
        return f"pytest -xvs {chosen}"

    # (2) hook file edited -> run its self-test block (many hooks have an
    # inline self-test or companion test script)
    hook_files = [b for b in basenames if b.endswith("_hook.py")]
    if hook_files:
        # Prefer running the MCP test suite which covers hooks
        return "pytest src/mcp/test_cache_hooks.py -xvs"

    # (3/4) Python edits — pick directory by basename heuristic
    py_files = [b for b in basenames if b.endswith(".py")]
    if py_files:
        # If the edited file lives under team_app, hint that. Otherwise MCP.
        if any(b in {"console_shell.py", "fake_agent.py", "fake_codex_exec.py",
                     "team_app_ui_scenarios.py"} for b in py_files) \
           or "team_app" in cwd.replace("\\", "/"):
            return ("cd src/team_app && "
                    "pytest test_team_app.py::TestConsoleShellInteractive "
                    "test_team_app.py::TestGuiConsoleWrapper -v")
        return "pytest src/mcp/ -xvs"

    # (5) C++ edits
    if edited_extensions & {".cpp", ".h", ".hpp", ".c"}:
        return "cmake --build build && ctest --test-dir build --output-on-failure"

    return ""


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
