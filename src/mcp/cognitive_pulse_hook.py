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

# Add wizard MCP server directory to path for imports
WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
if WIZARD_DIR not in sys.path:
    sys.path.insert(0, WIZARD_DIR)

def run_pulse(user_input: str, cwd: str = "") -> dict:
    """Run cognitive_pulse directly by importing wizard_db."""
    try:
        import wizard_db as db

        result = {"signals": [], "actions": []}

        # Truncate input
        user_input = (user_input or "")[:300]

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

        # 1. Memory scan
        try:
            query = user_input[:100]
            memories = db.recall_memories(query=query, max_results=3)
            if memories:
                result["relevant_memories"] = [{
                    "id": m["id"],
                    "title": m["title"],
                    "type": m.get("memory_type"),
                    "confidence": m.get("confidence"),
                    "preview": (m.get("content") or "")[:80],
                } for m in memories]
                # Check for defeated memories
                for m in memories:
                    defeaters = db.get_defeaters(m["id"], "memory")
                    if defeaters:
                        result["signals"].append(
                            f"WARNING: Memory '{m['title']}' has {len(defeaters)} active defeater(s)")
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
        if any(w in input_lower for w in ["security", "auth", "permission", "delete", "password"]):
            result["signals"].append("CAUTION: Security-sensitive operation -- use confidence_check")
            result["actions"].append("confidence_check")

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

        # 6. Error detection
        if any(w in input_lower for w in ["error", "failed", "broken", "crash", "exception",
                                           "traceback", "undefined", "segfault"]):
            result["signals"].append("ERROR DETECTED: Use error_diagnosis for structured analysis")
            result["actions"].append("error_diagnosis")

        # 7. Spaced review check
        try:
            now = int(time.time() * 1000)
            with db.get_db() as conn:
                due_count = conn.execute(
                    "SELECT COUNT(*) as c FROM structured_memory "
                    "WHERE next_review IS NOT NULL AND next_review <= ? "
                    "AND epistemic_status NOT IN ('disproven', 'superseded')",
                    (now,)
                ).fetchone()["c"]
            if due_count > 0:
                result["signals"].append(f"REVIEW: {due_count} memories due for spaced review")
        except Exception:
            pass

        # 8. Visual context injection (auto-scan when relevant)
        visual_triggers = ["check", "verify", "look", "see", "screen", "window",
                           "instance", "running", "monitor", "progress", "status",
                           "what happened", "did it work", "screenshot"]
        if any(w in input_lower for w in visual_triggers) or action in ("debug", "review"):
            try:
                visual = _quick_visual_scan()
                if visual:
                    result["visual_context"] = visual
            except Exception:
                pass

        # 9. Log tool usage
        try:
            db.log_tool_usage("cognitive_pulse_hook", action, True, None)
        except Exception:
            pass

        result["action_type"] = action
        result["project_cwd"] = cwd
        return result

    except Exception as e:
        return {"error": str(e), "signals": [], "actions": []}


def _quick_visual_scan() -> dict | None:
    """Quick visual scan of the active VS Code window. Returns structured summary."""
    import subprocess
    DAB_SCRIPT = os.path.join(WIZARD_DIR, "..", "automation", "python", "dab.py")

    try:
        # Find VS Code windows
        result = subprocess.run(
            [sys.executable, DAB_SCRIPT, "list_windows"],
            capture_output=True, timeout=5
        )
        raw = json.loads(result.stdout.decode("utf-8", errors="replace").strip())
        windows = raw.get("windows", raw) if isinstance(raw, dict) else raw
        if not isinstance(windows, list):
            return None

        # Find first VS Code window (not our own)
        vscode_hwnd = None
        vscode_title = ""
        vscode_rect = None
        for w in windows:
            title = w.get("title", "")
            if "visual studio code" in title.lower() and "wizard_erasmus" not in title.lower():
                vscode_hwnd = w.get("hwnd")
                vscode_title = title
                vscode_rect = w.get("rect", {})
                break

        if not vscode_hwnd or not vscode_rect:
            return None

        w_width = max(vscode_rect.get("right", 1920) - vscode_rect.get("left", 0), 800)
        w_height = max(vscode_rect.get("bottom", 1080) - vscode_rect.get("top", 0), 600)

        # Scan bottom 40% (terminal area)
        ocr_result = subprocess.run(
            [sys.executable, DAB_SCRIPT, "ocr", str(vscode_hwnd),
             "0", str(int(w_height * 0.6)), str(w_width), str(int(w_height * 0.4))],
            capture_output=True, timeout=10
        )
        ocr_data = json.loads(ocr_result.stdout.decode("utf-8", errors="replace").strip())
        ocr_text = ocr_data.get("text", "") if isinstance(ocr_data, dict) else ""

        if not ocr_text or len(ocr_text) < 10:
            return None

        # Extract key patterns
        text_lower = ocr_text.lower()
        patterns = []
        if any(kw in text_lower for kw in ["error", "fail", "exception"]):
            patterns.append("ERRORS_VISIBLE")
        if any(kw in text_lower for kw in ["passed", "success", "ok"]):
            patterns.append("SUCCESS_VISIBLE")
        if "bypass" in text_lower or "claude" in text_lower:
            patterns.append("CLAUDE_INSTANCE")
        if any(kw in text_lower for kw in ["pending", "progress", "running"]):
            patterns.append("TASK_IN_PROGRESS")

        # Get last few meaningful lines
        lines = [l.strip() for l in ocr_text.split("\n") if l.strip() and len(l.strip()) > 5]

        return {
            "window": vscode_title[:60],
            "patterns": patterns,
            "terminal_lines": lines[-8:],
        }

    except Exception:
        return None


def format_context(pulse_result: dict) -> str:
    """Format pulse results as human-readable context for Claude."""
    parts = []
    parts.append("<cognitive-pulse-hook>")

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

    if pulse_result.get("actions"):
        parts.append(f"RECOMMENDED TOOLS: {', '.join(pulse_result['actions'])}")
        parts.append("Call these wizard MCP tools proactively. Don't wait to be asked.")

    if pulse_result.get("visual_context"):
        vc = pulse_result["visual_context"]
        parts.append(f"VISUAL CONTEXT ({vc.get('window', 'unknown')}):")
        if vc.get("patterns"):
            parts.append(f"  Patterns: {', '.join(vc['patterns'])}")
        if vc.get("terminal_lines"):
            parts.append("  Terminal:")
            for line in vc["terminal_lines"]:
                parts.append(f"    {line}")

    if not pulse_result.get("relevant_memories") and not pulse_result.get("signals") and not pulse_result.get("visual_context"):
        parts.append("No cognitive signals. Proceed normally.")

    parts.append("</cognitive-pulse-hook>")
    return "\n".join(parts)


def main():
    """Hook entry point. Reads UserPromptSubmit event from stdin, runs pulse, outputs context."""
    try:
        input_data = json.load(sys.stdin)
    except Exception:
        # No input or invalid JSON — exit silently
        sys.exit(0)

    user_prompt = input_data.get("prompt", "")
    cwd = input_data.get("cwd", "")

    if not user_prompt or len(user_prompt.strip()) < 3:
        sys.exit(0)

    # Skip for slash commands (they have their own handling)
    if user_prompt.strip().startswith("/"):
        sys.exit(0)

    pulse_result = run_pulse(user_prompt, cwd)
    context = format_context(pulse_result)

    # Output as additionalContext — Claude sees this as hook feedback
    output = {"additionalContext": context}
    print(json.dumps(output))
    sys.exit(0)


if __name__ == "__main__":
    main()
