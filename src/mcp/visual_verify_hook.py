#!/usr/bin/env python3
"""
Visual Verification Hook for Claude Code
==========================================
PostToolUse hook that automatically captures visual state after:
- Bash commands (build, test, run, deploy)
- DAB interaction tools (click, type_text, send_keys)
- smart_build / smart_test completions

Injects structured visual context so Claude sees what actually happened
on screen, not just command output text.

Based on analysis of 112 missed DAB opportunities across 3 projects:
- 50 after-Bash with no visual check
- 11 GUI interactions with no verification
- 10 error investigations with no visual evidence

Install: Add to ~/.claude/settings.json under hooks.PostToolUse
"""

import json
import os
import sys
import subprocess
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

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
DAB_SCRIPT = os.path.join(WIZARD_DIR, "..", "automation", "python", "dab.py")

# Keywords that trigger visual verification after Bash
BASH_VERIFY_KEYWORDS = [
    "build", "cmake", "make", "ninja", "compile", "msbuild",
    "test", "pytest", "ctest", "jest", "cargo test",
    "run", "execute", "launch", "start",
    "deploy", "install",
    "_rebuild", "verify",
]

# Keywords that indicate errors (always capture visual state)
ERROR_KEYWORDS = [
    "error", "fail", "exception", "crash", "segfault", "abort",
    "traceback", "undefined", "fatal", "denied", "refused",
]

# Cache last scan per session to enable diffing
_last_scan_text = {}


def run_dab_command(*args, timeout=10):
    """Run a dab.py command and return result."""
    try:
        result = subprocess.run(
            [sys.executable, DAB_SCRIPT, *[str(a) for a in args]],
            capture_output=True, timeout=timeout
        )
        stdout = result.stdout.decode("utf-8", errors="replace").strip()
        if stdout:
            try:
                return json.loads(stdout)
            except json.JSONDecodeError:
                return {"text": stdout}
        return {}
    except Exception:
        return {}


def find_active_terminal_window():
    """Find the VS Code or terminal window that's likely showing the command output."""
    try:
        raw = run_dab_command("list_windows")
        result = raw.get("windows", raw) if isinstance(raw, dict) else raw
        if not isinstance(result, list):
            return None

        # Prefer VS Code windows, then terminals
        for w in result:
            title = w.get("title", "").lower()
            if "visual studio code" in title:
                return w.get("hwnd")

        return None
    except Exception:
        return None


def scan_window(hwnd):
    """OCR scan a window and return structured text."""
    try:
        ocr = run_dab_command("ocr", str(hwnd))
        if isinstance(ocr, dict):
            return ocr.get("text", ""), ocr.get("lines", [])
        return "", []
    except Exception:
        return "", []


def extract_visual_context(ocr_text, ocr_lines, tool_name, tool_output=""):
    """Build compact visual context from OCR results."""
    if not ocr_text:
        return None

    lines = ocr_text.strip().split("\n") if isinstance(ocr_text, str) else []

    # Detect patterns in visual output
    patterns = []
    text_lower = ocr_text.lower()

    if any(kw in text_lower for kw in ERROR_KEYWORDS):
        patterns.append("ERRORS_VISIBLE")
    if "passed" in text_lower or "success" in text_lower:
        patterns.append("SUCCESS_VISIBLE")
    if "warning" in text_lower:
        patterns.append("WARNINGS_VISIBLE")
    if "bypass" in text_lower:
        patterns.append("CLAUDE_RUNNING")
    if ">" in ocr_text and ("ps " in text_lower or "$ " in text_lower):
        patterns.append("PROMPT_READY")

    # Extract the most relevant terminal lines (last 10 non-empty)
    terminal_lines = [l.strip() for l in lines if l.strip() and len(l.strip()) > 3]
    recent_lines = terminal_lines[-10:]

    # Diff with previous scan
    session_key = f"visual_{tool_name}"
    prev_text = _last_scan_text.get(session_key, "")
    _last_scan_text[session_key] = ocr_text

    new_content = ""
    if prev_text:
        prev_set = set(prev_text.split("\n"))
        curr_set = set(ocr_text.split("\n"))
        new_lines = [l for l in ocr_text.split("\n") if l not in prev_set and l.strip()]
        if new_lines:
            new_content = f"NEW since last scan: {'; '.join(new_lines[-5:])}"

    context_parts = [f"<visual-verify tool=\"{tool_name}\">"]
    discrepancy_messages = []

    if patterns:
        context_parts.append(f"Visual patterns: {', '.join(patterns)}")

    if recent_lines:
        context_parts.append(f"Terminal state (last {len(recent_lines)} lines):")
        for line in recent_lines:
            context_parts.append(f"  {line}")

    if new_content:
        context_parts.append(new_content)

    # Flag discrepancies between tool output and visual state
    if tool_output:
        tool_lower = tool_output.lower()
        if "success" in tool_lower and "ERRORS_VISIBLE" in patterns:
            discrepancy_messages.append("WARNING: Tool reports success but errors visible on screen!")
        if "error" in tool_lower and "SUCCESS_VISIBLE" in patterns:
            discrepancy_messages.append("NOTE: Tool reports error but success also visible — check which is current.")

    context_parts.extend(discrepancy_messages)

    context_parts.append("</visual-verify>")
    return {
        "context": "\n".join(context_parts),
        "patterns": patterns,
        "recent_lines": recent_lines,
        "new_content": new_content,
        "discrepancy_messages": discrepancy_messages,
    }


def should_emit_visual_context(summary: dict | None, tool_name: str) -> bool:
    """Only inject when the visual state adds signal beyond routine success."""
    if not summary:
        return False

    patterns = set(summary.get("patterns", []) or [])
    if patterns.intersection({"ERRORS_VISIBLE", "WARNINGS_VISIBLE"}):
        return True
    if summary.get("discrepancy_messages"):
        return True
    if summary.get("new_content"):
        return True
    if tool_name.startswith("mcp__wizard__dab_") and patterns - {"PROMPT_READY", "SUCCESS_VISIBLE"}:
        return True
    return False


def _inline_abductive(error_lines: list, domain: str, past_memories: list) -> list:
    """Inline version of abductive_explain — runs in the hook, no Claude needed.
    Uses the same template-based hypothesis generation as the MCP tool,
    but triggered automatically on every error instead of waiting for Claude to call it.
    """
    templates = {
        "build": [
            ("Missing include/import", "A required header or module is not imported", 3),
            ("Dependency version mismatch", "A library version changed or is incompatible", 3),
            ("Syntax error in recent edit", "The last edit introduced a syntax problem", 3),
            ("Build cache stale", "Cached objects from a different configuration", 2),
            ("Platform-specific behavior", "Code behaves differently on this OS/compiler", 1),
        ],
        "test": [
            ("Test data stale", "Fixtures or test data don't match current schema", 3),
            ("Mock divergence", "Mocked behavior doesn't match real implementation", 3),
            ("Race condition", "Non-deterministic timing issue", 2),
            ("Wrong assertion", "Test checks the wrong value", 1),
        ],
        "security": [
            ("Input not sanitized", "User input reaches internal code unvalidated", 3),
            ("Permission check missing", "Operation lacks authorization verification", 3),
            ("Credential exposure", "Sensitive data in logs or error output", 2),
        ],
        "debugging": [
            ("State corruption", "A previous operation left bad state", 3),
            ("Wrong assumption about input", "Input doesn't match expected format", 3),
            ("Off-by-one error", "Boundary condition at array/string edge", 2),
            ("Null/undefined reference", "Variable used before initialization", 2),
        ],
    }

    error_text = " ".join(error_lines[:3]).lower()
    domain_templates = templates.get(domain, templates["debugging"])

    scored = []
    for name, reasoning, base in domain_templates:
        # Keyword overlap between hypothesis and error
        h_words = set(name.lower().split()) | set(reasoning.lower().split())
        e_words = set(error_text.split())
        overlap = len(h_words & e_words)
        explanatory = min(1.0, overlap / max(len(e_words), 1) * 3)

        # Memory boost: have we seen this type of fix before?
        memory_boost = 0
        past_match = False
        for m in (past_memories or []):
            m_text = f"{m.get('title', '')} {m.get('content', '')}".lower()
            if any(w in m_text for w in name.lower().split() if len(w) >= 4):
                memory_boost += 0.5
                past_match = True

        score = (base / 3) * 0.4 + explanatory * 0.3 + min(1.0, memory_boost) * 0.3
        scored.append({
            "rank": 0,
            "name": name,
            "reasoning": reasoning,
            "score": round(score, 2),
            "past_match": past_match,
        })

    scored.sort(key=lambda x: x["score"], reverse=True)
    for i, h in enumerate(scored, 1):
        h["rank"] = i

    return scored[:3]


def main():
    """PostToolUse hook entry point."""
    try:
        input_data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = input_data.get("tool_name", "")
    tool_input = input_data.get("tool_input", {})
    tool_output = str(input_data.get("tool_output", ""))[:500]
    cwd = input_data.get("cwd", "")
    session_id = input_data.get("session_id", "") or input_data.get("sessionId", "")

    # Decide if visual verification is needed
    should_verify = False
    reason = ""

    if tool_name == "Bash":
        command = ""
        if isinstance(tool_input, dict):
            command = tool_input.get("command", "")
        elif isinstance(tool_input, str):
            command = tool_input
        cmd_lower = command.lower()

        # After build/test/run commands
        if any(kw in cmd_lower for kw in BASH_VERIFY_KEYWORDS):
            should_verify = True
            reason = f"bash:{command[:40]}"

        # After any command that produced errors
        if any(kw in tool_output.lower() for kw in ERROR_KEYWORDS):
            should_verify = True
            reason = f"error_in_output:{tool_name}"

    elif tool_name in ("mcp__wizard__dab_click", "mcp__wizard__dab_type_text",
                       "mcp__wizard__dab_send_keys", "mcp__wizard__dab_ocr_click",
                       "mcp__wizard__dab_click_image"):
        should_verify = True
        reason = f"gui_interaction:{tool_name}"

    elif tool_name in ("mcp__wizard__smart_build", "mcp__wizard__smart_test"):
        should_verify = True
        reason = f"coding_workflow:{tool_name}"

    elif tool_name in ("mcp__wizard__vscode_terminal_run",):
        should_verify = True
        reason = f"terminal_command:{tool_name}"

    if not should_verify:
        sys.exit(0)

    # Find the window to scan
    hwnd = None

    # If the tool itself had an hwnd, use that
    if isinstance(tool_input, dict):
        hwnd = tool_input.get("hwnd")

    if not hwnd:
        hwnd = find_active_terminal_window()

    if not hwnd:
        sys.exit(0)

    # Small delay for screen to update after the action
    time.sleep(0.5)

    # Scan the window
    ocr_text, ocr_lines = scan_window(hwnd)

    if not ocr_text:
        sys.exit(0)

    # Build visual context
    context_summary = extract_visual_context(ocr_text, ocr_lines, tool_name, tool_output)

    # Write OCR results to shared cache (cognitive_pulse_hook reads this)
    try:
        sys.path.insert(0, WIZARD_DIR)
        from hook_utils import write_ocr_cache, log_screen_state, hook_send, get_screen_history
        patterns_for_cache = []
        text_lower = ocr_text.lower()
        if any(kw in text_lower for kw in ERROR_KEYWORDS):
            patterns_for_cache.append("ERRORS_VISIBLE")
        if "passed" in text_lower or "success" in text_lower:
            patterns_for_cache.append("SUCCESS_VISIBLE")
        if "warning" in text_lower:
            patterns_for_cache.append("WARNINGS_VISIBLE")
        terminal_lines = [l.strip() for l in ocr_text.split("\n")
                          if l.strip() and len(l.strip()) > 3]

        # Write to OCR cache (cognitive_pulse_hook reads this)
        write_ocr_cache(
            hwnd=hwnd,
            text=ocr_text,
            patterns=patterns_for_cache,
            lines=terminal_lines[-10:],
        )

        # Log to screen state DB (timestamped visual history)
        window_title = ""
        if isinstance(tool_input, dict):
            window_title = str(tool_input.get("hwnd", ""))
        log_screen_state(
            hwnd=hwnd or 0,
            window_title=window_title,
            ocr_text=ocr_text,
            patterns=patterns_for_cache,
            element_count=len(terminal_lines),
        )

        # Visual regression detection: compare with previous screen state
        try:
            prev_states = get_screen_history(last_n=2)
            if len(prev_states) >= 2:
                prev_patterns = set(json.loads(prev_states[-2].get("patterns", "[]")))
                curr_patterns = set(patterns_for_cache)
                # New error appeared that wasn't there before
                if "ERRORS_VISIBLE" in curr_patterns and "ERRORS_VISIBLE" not in prev_patterns:
                    context_summary["context"] += "\n\nREGRESSION: Errors appeared that weren't visible before!"
                    context_summary.setdefault("discrepancy_messages", []).append(
                        "REGRESSION: Errors appeared that weren't visible before!")
                # Success disappeared
                if "SUCCESS_VISIBLE" in prev_patterns and "SUCCESS_VISIBLE" not in curr_patterns:
                    context_summary["context"] += "\n\nREGRESSION: Previous success is now gone!"
                    context_summary.setdefault("discrepancy_messages", []).append(
                        "REGRESSION: Previous success is now gone!")
        except Exception:
            pass

        # Send inter-hook message if errors detected
        if "ERRORS_VISIBLE" in patterns_for_cache:
            hook_send("visual_verify", "error_detected",
                      {"summary": "; ".join(terminal_lines[-3:])[:200],
                       "patterns": patterns_for_cache},
                      target="cognitive_pulse")
    except Exception:
        pass

    if context_summary:
        # Self-execute: when errors visible, do inline error diagnosis
        # (instead of recommending error_diagnosis tool which Claude ignores 99% of the time)
        if "ERRORS_VISIBLE" in (context_summary.get("patterns", []) or []):
            try:
                sys.path.insert(0, WIZARD_DIR)
                import wizard_db as db
                # Extract error lines from OCR
                error_lines = [l for l in (ocr_text or "").split("\n")
                               if any(kw in l.lower() for kw in ERROR_KEYWORDS)
                               and len(l.strip()) > 10]
                if error_lines:
                    error_summary = "; ".join(error_lines[:3])[:200]

                    # 1. Save to memory for cross-project search
                    db.save_memory(
                        title=f"Visual error after {tool_name}: {error_summary[:60]}",
                        content=f"Tool: {tool_name}\nErrors seen on screen:\n" + "\n".join(error_lines[:5]),
                        memory_type="episodic",
                        importance=0.7,
                        source="visual_verify_hook",
                    )

                    # 2. Inline error diagnosis: search past memories for this error
                    query = " ".join(error_lines[0].split()[:8])
                    past_fixes = db.recall_memories(query=query, max_results=2)
                    if past_fixes:
                        context_summary["context"] += "\n\nPAST FIXES FOR SIMILAR ERRORS:"
                        for fix in past_fixes:
                            context_summary["context"] += f"\n  - [{fix.get('memory_type','')}] {fix['title']}"
                            preview = (fix.get("content") or "")[:100]
                            if preview:
                                context_summary["context"] += f"\n    {preview}"

                    # 3. Inline abductive_explain — generate hypotheses automatically
                    # (instead of waiting for Claude to call abductive_explain)
                    domain = "build"
                    if any(kw in error_summary.lower() for kw in ["test", "assert", "fixture"]):
                        domain = "test"
                    elif any(kw in error_summary.lower() for kw in ["permission", "denied", "auth"]):
                        domain = "security"
                    hypotheses = _inline_abductive(error_lines, domain, past_fixes)
                    if hypotheses:
                        context_summary["context"] += "\n\nAUTO-HYPOTHESES (most likely causes):"
                        for h in hypotheses[:3]:
                            context_summary["context"] += f"\n  {h['rank']}. {h['name']} (score: {h['score']:.2f})"
                            context_summary["context"] += f"\n     {h['reasoning']}"
                            if h.get("past_match"):
                                context_summary["context"] += "\n     CONFIRMED: seen before in memory"

                    # 4. Check for compiled procedure that matches this error type
                    patterns = db.get_compiled_patterns()
                    for p in patterns:
                        pname = p["pattern_name"].lower()
                        if any(w in pname for w in error_lines[0].lower().split()[:3] if len(w) > 3):
                            steps = p.get("steps", "[]")
                            if isinstance(steps, str):
                                try:
                                    steps = json.loads(steps)
                                except Exception:
                                    steps = []
                            if steps:
                                context_summary["context"] += (
                                    f"\n\nCOMPILED FIX: '{p['pattern_name']}' "
                                    f"({p.get('success_count',0)} successes)"
                                )
                                for i, s in enumerate(steps[:5], 1):
                                    context_summary["context"] += f"\n  {i}. {s}"
                            break

                    # 4. Track error count in session for impasse detection
                    from hook_utils import load_session_state, save_session_state
                    state = load_session_state(cwd, session_id)
                    error_count = state.get("error_count", 0) + 1
                    state["error_count"] = error_count
                    state["last_error"] = error_summary[:100]
                    if cwd:
                        state["cwd"] = cwd
                    save_session_state(state, cwd, session_id)
                    if error_count >= 3:
                        context_summary["context"] += (
                            f"\n\nWARNING: {error_count} errors this session. "
                            f"Consider detect_impasse for stuck-state analysis."
                        )

            except Exception:
                pass

        if should_emit_visual_context(context_summary, tool_name):
            output = {"additionalContext": context_summary["context"]}
            print(json.dumps(output))

    sys.exit(0)


if __name__ == "__main__":
    main()
