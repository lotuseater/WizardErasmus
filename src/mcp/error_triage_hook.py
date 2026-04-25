#!/usr/bin/env python3
"""PostToolUse hook — structural error pre-summarizer.

Watches Bash/smart_build/smart_test/error_diagnosis tool runs. When the tool
indicates failure (non-zero exit, 'error' patterns in stderr, etc.), this
hook parses the output into a compact structured card and emits it via
``additionalContext`` so Claude reads the summary instead of the raw build
log on the next turn.

Default-off (``WIZARD_TOKEN_G_ERROR_TRIAGE=1`` to enable). Stdlib only —
the regex set is a copy of ``_parse_errors_from_output`` from
``wizard_mcp_server.py:4876`` to avoid the ~430 ms cold import that
function would carry. If the regex set diverges, update both sites.
"""
from __future__ import annotations

import json
import os
import re
import sys


# Compiled once at module load. Mirrors wizard_mcp_server._parse_errors_from_output.
_ERROR_PATTERNS = (
    # MSVC: file(line): error Cxxxx: message
    ("msvc", re.compile(r"([^\s(]+)\((\d+)\)\s*:\s*(error|warning)\s+(\w+)\s*:\s*(.+)")),
    # GCC/Clang: file:line:col: error: message
    ("gcc",  re.compile(r"([^\s:]+):(\d+):(\d+):\s*(error|warning):\s*(.+)")),
    # Python traceback: File "xxx", line N
    ("py",   re.compile(r'File "([^"]+)", line (\d+)')),
    # pytest: FAILED tests/test_foo.py::test_name
    ("pyt",  re.compile(r"FAILED\s+([^\s:]+)::(\w+)")),
    # CMake: CMake Error at file:line
    ("cm",   re.compile(r"CMake Error at ([^\s:]+):(\d+)")),
    # Linker: undefined reference / unresolved external
    ("ln",   re.compile(r"(?:undefined reference to|unresolved external symbol)\s+[`\"]?(\S+)")),
    # Rust: error[Exxxx]: message
    ("rs",   re.compile(r"error\[(E\d+)\]:\s*(.+)")),
)


def _flag_enabled() -> bool:
    return (os.environ.get("WIZARD_TOKEN_G_ERROR_TRIAGE") or "").strip() == "1"


def _extract_errors(output: str) -> list[dict]:
    if not output:
        return []
    errors: list[dict] = []
    for kind, pattern in _ERROR_PATTERNS:
        for m in pattern.finditer(output):
            if kind == "msvc":
                errors.append({"file": m.group(1), "line": int(m.group(2)),
                               "severity": m.group(3), "code": m.group(4),
                               "message": m.group(5).strip()})
            elif kind == "gcc":
                errors.append({"file": m.group(1), "line": int(m.group(2)),
                               "col": int(m.group(3)), "severity": m.group(4),
                               "message": m.group(5).strip()})
            elif kind == "py":
                errors.append({"file": m.group(1), "line": int(m.group(2)),
                               "severity": "error", "message": "Python traceback"})
            elif kind == "pyt":
                errors.append({"file": m.group(1), "severity": "error",
                               "message": f"Test failed: {m.group(2)}"})
            elif kind == "cm":
                errors.append({"file": m.group(1), "line": int(m.group(2)),
                               "severity": "error", "message": "CMake error"})
            elif kind == "ln":
                errors.append({"severity": "error", "code": "LINK",
                               "message": f"Undefined symbol: {m.group(1)}"})
            elif kind == "rs":
                errors.append({"severity": "error", "code": m.group(1),
                               "message": m.group(2).strip()})
    # Dedupe.
    seen, unique = set(), []
    for e in errors:
        key = (e.get("file"), e.get("line"), e.get("message", "")[:50])
        if key not in seen:
            seen.add(key)
            unique.append(e)
    return unique


def _flatten_tool_response(response) -> tuple[bool, str]:
    """Return (looks_like_failure, combined_text)."""
    if response is None:
        return False, ""
    if isinstance(response, str):
        text = response
    elif isinstance(response, dict):
        parts: list[str] = []
        for key in ("stderr", "stdout", "output", "content", "result", "error"):
            v = response.get(key)
            if isinstance(v, str):
                parts.append(v)
        text = "\n".join(parts)
    elif isinstance(response, list):
        parts = []
        for item in response:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        text = "\n".join(parts)
    else:
        return False, ""

    rc = 0
    if isinstance(response, dict):
        for key in ("exit_code", "returncode", "exitCode", "return_code"):
            v = response.get(key)
            if isinstance(v, int):
                rc = v
                break
    failure_signals = (
        rc != 0,
        "Traceback (most recent call last)" in text,
        "FAILED " in text,
        re.search(r"\berror:", text, re.IGNORECASE) is not None,
        "CMake Error" in text,
    )
    return any(failure_signals), text


def _format_summary(errors: list[dict], full_text: str) -> str:
    error_count = sum(1 for e in errors if e.get("severity") == "error")
    warning_count = sum(1 for e in errors if e.get("severity") == "warning")
    lines = [
        "<wizard-error-triage>",
        f"failed: yes  errors={error_count}  warnings={warning_count}",
    ]
    if errors:
        first = errors[:3]
        lines.append("first_errors:")
        for e in first:
            loc = ""
            if "file" in e:
                loc = e["file"] + (f":{e['line']}" if "line" in e else "")
            code = e.get("code", "")
            head = f"  - {loc}: " if loc else "  - "
            if code:
                head += f"[{code}] "
            head += e.get("message", "")[:160]
            lines.append(head)
    else:
        lines.append("no structured errors matched the regex patterns; raw output preserved below.")
    lines.append("</wizard-error-triage>")
    return "\n".join(lines)


def main() -> int:
    if not _flag_enabled():
        return 0
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    tool_name = str(event.get("tool_name") or "")
    if not tool_name:
        return 0

    failed, text = _flatten_tool_response(event.get("tool_response"))
    if not failed or not text:
        return 0

    errors = _extract_errors(text)
    summary = _format_summary(errors, text)
    payload = {"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "additionalContext": summary,
    }}
    sys.stdout.write(json.dumps(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
