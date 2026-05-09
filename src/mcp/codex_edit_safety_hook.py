#!/usr/bin/env python3
"""Combined fail-open Codex PostToolUse edit safety hook.

This replaces the old Codex global path that launched syntax and edit-quality
checks as two separate Python subprocesses.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any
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


SUPPORTED_SYNTAX_EXTENSIONS = {".py", ".json", ".yaml", ".yml", ".toml"}
PYTHON_EXTENSIONS = {".py"}
DEFAULT_SLOW_MS = 1500


def _audit(message: str) -> None:
    try:
        path = Path.home() / ".codex" / "hook_failopen.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(message.rstrip() + "\n")
    except Exception:
        pass


def _extract_file_path(tool_input: Any) -> str:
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


def _read_small_text(path: str, *, max_bytes: int = 200_000) -> str | None:
    try:
        if os.path.getsize(path) > max_bytes:
            return None
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _syntax_errors(path: str, extension: str) -> list[str]:
    from syntax_check_hook import _check_json, _check_python, _check_toml, _check_yaml

    if extension == ".py":
        return _check_python(path)
    if extension == ".json":
        return _check_json(path)
    if extension in {".yaml", ".yml"}:
        return _check_yaml(path)
    if extension == ".toml":
        return _check_toml(path)
    return []


def _quality_warnings(path: str, source: str) -> list[str]:
    import ast

    from edit_quality_hook import _check_ast, _check_secrets

    basename = os.path.basename(path).lower()
    is_test = basename.startswith("test_") or basename.endswith("_test.py")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    return [*_check_ast(tree, is_test), *_check_secrets(source)]


def _merge_context(chunks: list[str]) -> str:
    if not chunks:
        return ""
    return "\n\n".join(chunks)


def evaluate_event(event: dict[str, Any]) -> dict[str, Any] | None:
    tool_name = str(event.get("tool_name") or "")
    if tool_name not in {"Edit", "Write", "MultiEdit"}:
        return None

    file_path = _extract_file_path(event.get("tool_input", {}))
    if not file_path:
        return None
    extension = os.path.splitext(file_path)[1].lower()
    if extension not in SUPPORTED_SYNTAX_EXTENSIONS | PYTHON_EXTENSIONS:
        return None

    contexts: list[str] = []
    if extension in SUPPORTED_SYNTAX_EXTENSIONS:
        errors = _syntax_errors(file_path, extension)
        if errors:
            msg = "\n".join(errors)
            contexts.append(
                f"<syntax-check>\nERROR in {os.path.basename(file_path)}:\n"
                f"{msg}\nFix this before proceeding.\n</syntax-check>"
            )

    if extension in PYTHON_EXTENSIONS:
        source = _read_small_text(file_path)
        if source is not None:
            warnings = _quality_warnings(file_path, source)
            if warnings:
                msg = "\n".join(f"  - {warning}" for warning in warnings[:5])
                contexts.append(
                    f"<edit-quality file=\"{os.path.basename(file_path)}\">\n"
                    f"Quality warnings:\n{msg}\n</edit-quality>"
                )

    context = _merge_context(contexts)
    if not context:
        return None
    return {"additionalContext": context}


def main() -> int:
    started = time.perf_counter()
    strict = os.environ.get("WIZARD_HOOK_STRICT", "").strip() == "1"
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            return 0
        output = evaluate_event(event)
        if output:
            print(json.dumps(output))
        return 0
    except Exception as exc:
        _audit(
            "codex_edit_safety_hook.py: "
            f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}"
        )
        return 1 if strict else 0
    finally:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        try:
            threshold = int(os.environ.get("WIZARD_CODEX_HOOK_SLOW_MS", str(DEFAULT_SLOW_MS)))
        except ValueError:
            threshold = DEFAULT_SLOW_MS
        if elapsed_ms > threshold:
            _audit(f"codex_edit_safety_hook.py: slow hook elapsed_ms={elapsed_ms}")


if __name__ == "__main__":
    raise SystemExit(main())
