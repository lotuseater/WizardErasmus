#!/usr/bin/env python3
"""
Syntax Check Hook — PostToolUse
=================================
Validates file syntax after Edit/Write operations.
Catches syntax errors IMMEDIATELY instead of waiting for build/test failure.

Supported: .py (compile), .json (json.loads), .yaml/.yml (yaml.safe_load)

Install: Add to ~/.claude/settings.json under hooks.PostToolUse
Matcher: "Edit|Write"
"""

import json
import os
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


def _extract_file_path(tool_input: dict) -> str:
    if not isinstance(tool_input, dict):
        return ""
    for key in ("file_path", "path"):
        candidate = tool_input.get(key)
        if isinstance(candidate, str) and candidate:
            return candidate
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if not isinstance(item, dict):
                continue
            candidate = item.get("file_path") or item.get("path")
            if isinstance(candidate, str) and candidate:
                return candidate
    return ""


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})

    if tool_name not in ("Edit", "Write", "MultiEdit"):
        sys.exit(0)

    file_path = _extract_file_path(tool_input)
    if not file_path:
        sys.exit(0)

    ext = os.path.splitext(file_path)[1].lower()
    if ext not in (".py", ".json", ".yaml", ".yml", ".toml"):
        sys.exit(0)

    # Skip large files (>200KB)
    try:
        if os.path.getsize(file_path) > 200_000:
            sys.exit(0)
    except OSError:
        sys.exit(0)

    errors = []

    if ext == ".py":
        errors = _check_python(file_path)
    elif ext == ".json":
        errors = _check_json(file_path)
    elif ext in (".yaml", ".yml"):
        errors = _check_yaml(file_path)
    elif ext == ".toml":
        errors = _check_toml(file_path)

    if errors:
        msg = "\n".join(errors)
        context = f"<syntax-check>\nERROR in {os.path.basename(file_path)}:\n{msg}\nFix this before proceeding.\n</syntax-check>"

        # Persist to memory for cross-project error search
        try:
            WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
            if WIZARD_DIR not in sys.path:
                sys.path.insert(0, WIZARD_DIR)
            import wizard_db as db
            db.save_memory(
                title=f"Syntax error: {os.path.basename(file_path)}: {errors[0][:50]}",
                content=f"File: {file_path}\n{msg}",
                memory_type="episodic",
                importance=0.6,
                source="syntax_check_hook",
            )
        except Exception:
            pass
        print(json.dumps({"additionalContext": context}))

    sys.exit(0)


def _check_python(path: str) -> list[str]:
    """Validate Python syntax using compile()."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            source = f.read()
        compile(source, path, "exec")
        return []
    except SyntaxError as e:
        return [f"SyntaxError at line {e.lineno}: {e.msg}"]
    except Exception as e:
        return [f"Error reading file: {e}"]


def _check_json(path: str) -> list[str]:
    """Validate JSON syntax."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            json.loads(f.read())
        return []
    except json.JSONDecodeError as e:
        return [f"JSON error at line {e.lineno}, col {e.colno}: {e.msg}"]
    except Exception as e:
        return [f"Error reading file: {e}"]


def _check_yaml(path: str) -> list[str]:
    """Validate YAML syntax if PyYAML is available."""
    try:
        import yaml
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            yaml.safe_load(f.read())
        return []
    except ImportError:
        return []  # yaml not installed, skip
    except yaml.YAMLError as e:
        return [f"YAML error: {e}"]
    except Exception as e:
        return [f"Error reading file: {e}"]


def _check_toml(path: str) -> list[str]:
    """Validate TOML syntax if tomllib is available (Python 3.11+)."""
    try:
        import tomllib
        with open(path, "rb") as f:
            tomllib.load(f)
        return []
    except ImportError:
        return []
    except Exception as e:
        return [f"TOML error: {e}"]


if __name__ == "__main__":
    main()
