#!/usr/bin/env python3
"""
Edit Quality Hook — PostToolUse
=================================
Checks code quality after Edit/Write using Python's ast module.
Catches common mistakes BEFORE they cause runtime errors.

Checks:
- Bare except: clauses (swallows all errors)
- Hardcoded secret patterns (API_KEY, PASSWORD, TOKEN)
- Functions >50 lines (complexity warning)
- print() in non-test files (likely debug leftover)

Install: Add to ~/.claude/settings.json under hooks.PostToolUse
Matcher: "Edit|Write"
"""

import ast
import json
import os
import re
import sys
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


# Patterns that suggest hardcoded secrets
SECRET_PATTERNS = [
    re.compile(r"""(?:api[_-]?key|secret|password|token|auth)\s*=\s*['"][^'"]{8,}['"]""", re.I),
    re.compile(r"""['"](?:sk-|pk-|ghp_|gho_|Bearer )[A-Za-z0-9_-]{20,}['"]"""),
]


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})

    if tool_name not in ("Edit", "Write"):
        sys.exit(0)

    file_path = ""
    if isinstance(tool_input, dict):
        file_path = tool_input.get("file_path", "")
    if not file_path or not file_path.endswith(".py"):
        sys.exit(0)

    # Skip test files (print() is expected there)
    basename = os.path.basename(file_path).lower()
    is_test = basename.startswith("test_") or basename.endswith("_test.py")

    # Skip large files
    try:
        if os.path.getsize(file_path) > 200_000:
            sys.exit(0)
    except OSError:
        sys.exit(0)

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            source = f.read()
    except Exception:
        sys.exit(0)

    warnings = []

    # AST-based checks
    try:
        tree = ast.parse(source)
        warnings.extend(_check_ast(tree, is_test))
    except SyntaxError:
        # syntax_check_hook handles this
        sys.exit(0)

    # Regex-based checks
    warnings.extend(_check_secrets(source))

    if warnings:
        msg = "\n".join(f"  - {w}" for w in warnings[:5])
        context = (
            f"<edit-quality file=\"{os.path.basename(file_path)}\">\n"
            f"Quality warnings:\n{msg}\n"
            f"</edit-quality>"
        )
        print(json.dumps({"additionalContext": context}))

        # Persist quality warnings as memories for cross-project learning
        try:
            WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
            if WIZARD_DIR not in sys.path:
                sys.path.insert(0, WIZARD_DIR)
            import wizard_db as db
            # Only save secrets and bare-except (important patterns)
            important = [w for w in warnings if "secret" in w.lower() or "bare" in w.lower()]
            if important:
                db.save_memory(
                    title=f"Quality: {os.path.basename(file_path)}: {important[0][:50]}",
                    content=f"File: {file_path}\n" + "\n".join(important),
                    memory_type="episodic",
                    importance=0.7,
                    source="edit_quality_hook",
                )
        except Exception:
            pass

    sys.exit(0)


def _check_ast(tree: ast.AST, is_test: bool) -> list[str]:
    """AST-based quality checks."""
    warnings = []

    for node in ast.walk(tree):
        # Bare except
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            warnings.append(
                f"Line {node.lineno}: bare 'except:' — catches SystemExit/KeyboardInterrupt. "
                f"Use 'except Exception:' instead"
            )

        # Long functions (>50 lines)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if hasattr(node, "end_lineno") and node.end_lineno:
                length = node.end_lineno - node.lineno
                if length > 50:
                    warnings.append(
                        f"Line {node.lineno}: function '{node.name}' is {length} lines — "
                        f"consider splitting"
                    )

        # print() in non-test code
        if not is_test and isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "print":
                warnings.append(
                    f"Line {node.lineno}: print() call — debug leftover?"
                )

    return warnings


def _check_secrets(source: str) -> list[str]:
    """Check for hardcoded secrets."""
    warnings = []
    for pattern in SECRET_PATTERNS:
        for match in pattern.finditer(source):
            line_no = source[:match.start()].count("\n") + 1
            # Show just the key name, not the value
            snippet = match.group()[:30] + "..."
            warnings.append(
                f"Line {line_no}: possible hardcoded secret: {snippet}"
            )
    return warnings


if __name__ == "__main__":
    main()
