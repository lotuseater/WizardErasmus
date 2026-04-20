"""Lightweight symbol-outline extractor for the hot-file hook (T2).

Goal: given the text of a source file, return a compact (~500 token)
outline of its top-level symbols so a subsequent turn can Grep targeted
line ranges instead of re-reading the whole file.

Design:
- Pure Python, no MCP dependency. Runs inside session_tracker_hook.
- Python files use ast.parse for correctness.
- C/C++ / TypeScript / JavaScript use conservative regexes — false
  positives are fine (they just add a name to the outline that isn't
  really a symbol), false negatives are fine too (missing one function
  out of many doesn't break anything).
- Capped output so a pathological file doesn't produce a 50 KB memory.
"""

from __future__ import annotations

import ast
import os
import re
from typing import List, Tuple

# Max chars in the serialized outline (keeps memory roughly ~500 tokens).
MAX_OUTLINE_CHARS = 2000

# Max symbols we'll list, even if the file has many more.
MAX_SYMBOLS = 40


def _outline_py(text: str) -> List[Tuple[str, int, int]]:
    """Return [(label, start_line, end_line), ...] for top-level Python defs."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    out: List[Tuple[str, int, int]] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            start = getattr(node, "lineno", 0)
            end = getattr(node, "end_lineno", start) or start
            out.append((f"class {node.name}", start, end))
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if sub.name.startswith("_") and sub.name != "__init__":
                        continue
                    s = getattr(sub, "lineno", 0)
                    e = getattr(sub, "end_lineno", s) or s
                    out.append((f"  def {sub.name}", s, e))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("_"):
                continue
            s = getattr(node, "lineno", 0)
            e = getattr(node, "end_lineno", s) or s
            out.append((f"def {node.name}", s, e))
    return out


_CPP_DECL_RE = re.compile(
    r"""^\s*
    (?:(?:class|struct|namespace|enum|union)\s+(?P<type_name>\w+))
    """,
    re.VERBOSE,
)
_CPP_FUNC_RE = re.compile(
    # Simple heuristic: `ReturnType Scope::Name(...)` or `Name(...)` at col 0.
    r"""^
    (?!\s)                          # column 0 (no leading whitespace)
    (?:[a-zA-Z_][\w:<>\s\*&,]*\s+)  # return type (incl. templates / ptr refs)
    (?P<name>(?:\w+::)*\w+)          # optional qualifier + function name
    \s*\(
    """,
    re.VERBOSE,
)


def _outline_cpp(text: str) -> List[Tuple[str, int, int]]:
    """Regex-based C/C++ outline. Intentionally conservative."""
    out: List[Tuple[str, int, int]] = []
    lines = text.splitlines()
    for i, line in enumerate(lines, start=1):
        m = _CPP_DECL_RE.match(line)
        if m:
            # e.g. `class Foo`, `struct Bar`, `namespace Baz`
            head = line.strip().rstrip("{").strip()
            # Drop trailing : ... for class derivations
            head = head.split(":", 1)[0].strip()
            out.append((head[:80], i, i))
            continue
        m = _CPP_FUNC_RE.match(line)
        if m:
            name = m.group("name")
            # Skip obvious noise: likely-macro names, CamelCase keywords.
            if name.upper() == name and len(name) > 2:
                continue  # all-caps likely a macro invocation
            if name in {"if", "for", "while", "switch", "return", "sizeof"}:
                continue
            out.append((f"{name}()", i, i))
    return out


_TS_DECL_RE = re.compile(
    r"""^\s*
    (?:export\s+)?
    (?:default\s+)?
    (?:async\s+)?
    (?P<kind>class|function|interface|type|const|let|var|enum)\s+
    (?P<name>\w+)
    """,
    re.VERBOSE,
)


def _outline_ts(text: str) -> List[Tuple[str, int, int]]:
    out: List[Tuple[str, int, int]] = []
    for i, line in enumerate(text.splitlines(), start=1):
        m = _TS_DECL_RE.match(line)
        if m:
            kind = m.group("kind")
            name = m.group("name")
            out.append((f"{kind} {name}", i, i))
    return out


def extract_outline(path: str, text: str | None = None) -> str:
    """Return a short human-readable outline for the file at ``path``.

    Returns the empty string if the file is too small, the extension
    isn't supported, or the parser returned nothing useful.
    """
    if not path:
        return ""
    ext = os.path.splitext(path)[1].lower()
    if ext not in {".py", ".cpp", ".cc", ".cxx", ".h", ".hh", ".hpp",
                    ".ts", ".tsx", ".js", ".jsx", ".mjs"}:
        return ""
    if text is None:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return ""
    line_count = text.count("\n") + 1
    # Gate on file size — small files don't need an outline memory; the
    # user's next full-file Read still hits cache.
    if line_count < 200:
        return ""

    if ext == ".py":
        entries = _outline_py(text)
    elif ext in {".cpp", ".cc", ".cxx", ".h", ".hh", ".hpp"}:
        entries = _outline_cpp(text)
    else:  # ts / tsx / js / jsx / mjs
        entries = _outline_ts(text)

    if not entries:
        return ""

    entries = entries[:MAX_SYMBOLS]
    lines: list[str] = [f"# outline: {os.path.basename(path)} "
                        f"({line_count} lines, {len(entries)} symbols shown)"]
    for label, start, end in entries:
        if end > start:
            lines.append(f"  {start}-{end}: {label}")
        else:
            lines.append(f"  {start}: {label}")
    out = "\n".join(lines)
    if len(out) > MAX_OUTLINE_CHARS:
        # Truncate on line boundary.
        cut = out.rfind("\n", 0, MAX_OUTLINE_CHARS)
        if cut < 0:
            cut = MAX_OUTLINE_CHARS
        out = out[:cut] + "\n  ... [outline truncated]"
    return out
