#!/usr/bin/env python3
"""Rank conservative extraction candidates for large Python and C++ files."""

from __future__ import annotations

import argparse
import ast
import json
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


CPP_METHOD_RE = re.compile(
    r"^(?P<prefix>(?:[\w:<>,~*&\s]+\s+)?)"
    r"(?P<class>[A-Za-z_]\w*)::(?P<name>~?[A-Za-z_]\w*)\s*\([^;{}]*\)"
    r"(?:\s*(?:const|noexcept|override|final))*\s*(?:->\s*[\w:<>,~*&\s]+)?\s*\{",
    re.MULTILINE,
)
CPP_HELPER_RE = re.compile(
    r"^(?P<prefix>(?:inline\s+|static\s+|constexpr\s+|const\s+|auto\s+|[\w:<>,~*&]+\s+)+)"
    r"(?P<name>[A-Za-z_]\w*)\s*\([^;{}]*\)"
    r"(?:\s*(?:const|noexcept))*\s*(?:->\s*[\w:<>,~*&\s]+)?\s*\{",
    re.MULTILINE,
)
IDENT_CALL_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
WIN32_CALL_RE = re.compile(
    r"\b(?:CreateWindow|SendMessage|PostMessage|GetWindow|SetWindow|InvalidateRect|"
    r"BeginPaint|EndPaint|SelectObject|DeleteObject|MoveWindow|ShowWindow|"
    r"SetTimer|KillTimer|ShellExecute|CreateProcess|CloseHandle)\w*\s*\("
)

PREFIX_RULES = (
    (re.compile(r"^ensure[A-Z]"), "ensure_*"),
    (re.compile(r"^promote[A-Z]"), "promote_*"),
    (re.compile(r"^record[A-Z]"), "record_*"),
    (re.compile(r"^maybe[A-Z]"), "maybe_*"),
    (re.compile(r"^handle[A-Z]"), "handle_*"),
    (re.compile(r"^build[A-Z]"), "build_*"),
    (re.compile(r"^apply[A-Z]"), "apply_*"),
    (re.compile(r"^restore[A-Z]"), "restore_*"),
    (re.compile(r"^launch[A-Z]"), "launch_*"),
    (re.compile(r"^on[A-Z].*Done$"), "on_*Done"),
    (re.compile(r"^on[A-Z]"), "on_*"),
    (re.compile(r"^paint[A-Z]"), "paint_*"),
    (re.compile(r"^sync[A-Z]"), "sync_*"),
    (re.compile(r"^route[A-Z]"), "route_*"),
    (re.compile(r"^run[A-Z]"), "run_*"),
)

HOT_PATH_NAMES = {"handleCompletedPrompt", "routePromptToAgent", "wndProc", "handleMessage"}


@dataclass
class Symbol:
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    body: str
    calls: set[str] = field(default_factory=set)
    win32_calls: int = 0

    @property
    def loc(self) -> int:
        return max(1, self.end_line - self.start_line + 1)


@dataclass
class Group:
    name: str
    symbols: list[Symbol]
    helper_fan_in: set[str]
    cross_calls: set[str]
    external_calls: set[str]
    win32_calls: int
    score: int

    @property
    def loc(self) -> int:
        return sum(symbol.loc for symbol in self.symbols)


def line_for_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def find_matching_brace(text: str, open_index: int) -> int:
    depth = 0
    i = open_index
    in_line_comment = False
    in_block_comment = False
    in_string: str | None = None
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue
        if in_string:
            if ch == "\\":
                i += 2
                continue
            if ch == in_string:
                in_string = None
            i += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch in {'"', "'"}:
            in_string = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text) - 1


def iter_cpp_matches(text: str) -> Iterable[tuple[str, str, str, int, int, str]]:
    occupied: list[tuple[int, int]] = []
    for match in CPP_METHOD_RE.finditer(text):
        open_index = text.find("{", match.end() - 1)
        close_index = find_matching_brace(text, open_index)
        name = match.group("name")
        cls = match.group("class")
        if cls == "std" or cls[:1].islower():
            continue
        occupied.append((match.start(), close_index))
        yield name, f"{cls}::{name}", "method", match.start(), close_index, text[match.start() : close_index + 1]
    for match in CPP_HELPER_RE.finditer(text):
        start = match.start()
        if any(a <= start <= b for a, b in occupied):
            continue
        if match.group("prefix").strip().endswith("::"):
            continue
        name = match.group("name")
        if name in {"if", "for", "while", "switch", "catch"}:
            continue
        open_index = text.find("{", match.end() - 1)
        close_index = find_matching_brace(text, open_index)
        yield name, name, "helper", start, close_index, text[start : close_index + 1]


def parse_cpp(path: Path) -> list[Symbol]:
    text = path.read_text(encoding="utf-8", errors="replace")
    symbols: list[Symbol] = []
    for name, qualname, kind, start, end, body in iter_cpp_matches(text):
        symbols.append(
            Symbol(
                name=name,
                qualname=qualname,
                kind=kind,
                start_line=line_for_offset(text, start),
                end_line=line_for_offset(text, end),
                body=body,
                calls=set(IDENT_CALL_RE.findall(body)),
                win32_calls=len(WIN32_CALL_RE.findall(body)),
            )
        )
    return symbols


class CallCollector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.calls: set[str] = set()

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name):
            self.calls.add(node.func.id)
        elif isinstance(node.func, ast.Attribute):
            self.calls.add(node.func.attr)
        self.generic_visit(node)


def parse_python(path: Path) -> list[Symbol]:
    text = path.read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(text, filename=str(path))
    symbols: list[Symbol] = []
    lines = text.splitlines()

    def add_function(node: ast.AST, qualname: str, kind: str) -> None:
        name = qualname.rsplit(".", 1)[-1]
        start = int(getattr(node, "lineno", 1))
        end = int(getattr(node, "end_lineno", start))
        body = "\n".join(lines[start - 1 : end])
        collector = CallCollector()
        collector.visit(node)
        symbols.append(Symbol(name, qualname, kind, start, end, body, collector.calls, 0))

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add_function(node, node.name, "function")
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add_function(item, f"{node.name}.{item.name}", "method")
    return symbols


def family_for(name: str) -> str:
    for pattern, label in PREFIX_RULES:
        if pattern.search(name):
            return label
    snake = re.match(r"^([a-z]+)_", name)
    if snake:
        return f"{snake.group(1)}_*"
    return "misc"


def component_groups(symbols: list[Symbol], internal_names: set[str]) -> list[list[Symbol]]:
    by_name = {symbol.name: symbol for symbol in symbols}
    adjacency: dict[str, set[str]] = {symbol.name: set() for symbol in symbols}
    for symbol in symbols:
        for call in symbol.calls & internal_names:
            if call == symbol.name:
                continue
            adjacency[symbol.name].add(call)
            adjacency.setdefault(call, set()).add(symbol.name)
    groups: list[list[Symbol]] = []
    seen: set[str] = set()
    for symbol in symbols:
        if symbol.name in seen:
            continue
        queue = deque([symbol.name])
        seen.add(symbol.name)
        names: list[str] = []
        while queue:
            current = queue.popleft()
            names.append(current)
            for nxt in adjacency.get(current, set()):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        groups.append([by_name[name] for name in names if name in by_name])
    return groups


def score_group(group_symbols: list[Symbol], *, internal_names: set[str], helpers: set[str]) -> Group:
    group_names = {symbol.name for symbol in group_symbols}
    calls = set().union(*(symbol.calls for symbol in group_symbols)) if group_symbols else set()
    helper_fan_in = (calls & helpers) - group_names
    internal_out = (calls & internal_names) - group_names
    external = {call for call in calls if call not in internal_names and call not in group_names}
    win32_calls = sum(symbol.win32_calls for symbol in group_symbols)
    score = 100
    score -= min(15 * len(external), 45)
    score -= min(3 * len(internal_out), 30)
    score -= min(2 * win32_calls, 20)
    if any(symbol.name in HOT_PATH_NAMES for symbol in group_symbols):
        score -= 10
    if sum(symbol.loc for symbol in group_symbols) < 40:
        score -= 15
    if len(group_symbols) > 20:
        score -= 10
    label = family_for(group_symbols[0].name) if group_symbols else "empty"
    return Group(label, group_symbols, helper_fan_in, internal_out, external, win32_calls, max(0, score))


def build_groups(symbols: list[Symbol]) -> list[Group]:
    internal_names = {symbol.name for symbol in symbols}
    helpers = {symbol.name for symbol in symbols if symbol.kind in {"helper", "function"}}
    groups: list[Group] = []

    by_family: dict[str, list[Symbol]] = defaultdict(list)
    for symbol in symbols:
        if symbol.kind == "helper":
            continue
        by_family[family_for(symbol.name)].append(symbol)
    for family, family_symbols in by_family.items():
        if family == "misc" and len(family_symbols) == 1:
            continue
        group = score_group(family_symbols, internal_names=internal_names, helpers=helpers)
        group.name = family
        groups.append(group)

    for idx, component in enumerate(component_groups([s for s in symbols if s.kind != "helper"], internal_names), start=1):
        if len(component) <= 1:
            continue
        group = score_group(component, internal_names=internal_names, helpers=helpers)
        group.name = f"component_{idx}"
        groups.append(group)

    single_large = [symbol for symbol in symbols if symbol.kind != "helper" and symbol.loc >= 120]
    for symbol in single_large:
        group = score_group([symbol], internal_names=internal_names, helpers=helpers)
        group.name = f"single_{symbol.name}"
        groups.append(group)

    groups.sort(key=lambda item: (item.score, item.loc), reverse=True)
    return groups


def analyze(path: Path) -> dict:
    suffix = path.suffix.lower()
    if suffix == ".py":
        language = "python"
        symbols = parse_python(path)
    elif suffix in {".cpp", ".cc", ".cxx", ".h", ".hpp", ".hh"}:
        language = "cpp"
        symbols = parse_cpp(path)
    else:
        raise ValueError(f"unsupported file type: {path}")
    groups = build_groups(symbols)
    return {
        "file": str(path),
        "language": language,
        "symbol_count": len(symbols),
        "helper_count": sum(1 for symbol in symbols if symbol.kind in {"helper", "function"}),
        "method_count": sum(1 for symbol in symbols if symbol.kind == "method"),
        "groups": groups,
        "symbols": symbols,
    }


def render_markdown(results: list[dict], *, top: int) -> str:
    out = ["# Slicing Planner Report", ""]
    for result in results:
        out.extend(
            [
                f"## {result['file']}",
                "",
                f"- language: `{result['language']}`",
                f"- symbols: {result['symbol_count']} ({result['method_count']} methods, {result['helper_count']} helpers/functions)",
                "",
                "### Ranked Candidates",
                "",
            ]
        )
        for group in result["groups"][:top]:
            names = ", ".join(symbol.name for symbol in group.symbols[:12])
            if len(group.symbols) > 12:
                names += f", ... +{len(group.symbols) - 12}"
            blockers = []
            if len(group.helper_fan_in) >= 10:
                blockers.append("large helper fan-in; prefer header promotion plus atomic duplicate cleanup")
            if any(symbol.name in HOT_PATH_NAMES for symbol in group.symbols):
                blockers.append("hot-path method; verify behavior before extraction")
            out.extend(
                [
                    f"#### {group.name} (score {group.score}, loc {group.loc})",
                    "",
                    f"- symbols ({len(group.symbols)}): {names}",
                    f"- helper fan-in ({len(group.helper_fan_in)}): {', '.join(sorted(group.helper_fan_in)[:20]) or 'none'}",
                    f"- internal cross-calls ({len(group.cross_calls)}): {', '.join(sorted(group.cross_calls)[:20]) or 'none'}",
                    f"- external call names: {len(group.external_calls)}",
                    f"- Win32 call count: {group.win32_calls}",
                    f"- blockers: {'; '.join(blockers) if blockers else 'none'}",
                    "",
                ]
            )
        out.extend(["### Largest Symbols", ""])
        largest = sorted(result["symbols"], key=lambda symbol: symbol.loc, reverse=True)[:10]
        for symbol in largest:
            out.append(f"- `{symbol.qualname}` ({symbol.kind}) lines {symbol.start_line}-{symbol.end_line}, loc {symbol.loc}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_jsonable(result: dict, *, top: int) -> dict:
    return {
        "file": result["file"],
        "language": result["language"],
        "symbol_count": result["symbol_count"],
        "helper_count": result["helper_count"],
        "method_count": result["method_count"],
        "groups": [
            {
                "name": group.name,
                "score": group.score,
                "loc": group.loc,
                "symbols": [symbol.qualname for symbol in group.symbols],
                "helper_fan_in": sorted(group.helper_fan_in),
                "cross_calls": sorted(group.cross_calls),
                "external_call_count": len(group.external_calls),
                "win32_calls": group.win32_calls,
            }
            for group in result["groups"][:top]
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--top", type=int, default=12)
    parser.add_argument("--markdown-out", type=Path, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args(argv)

    results = [analyze(path) for path in args.files]
    if args.json_out:
        payload = {"files": [to_jsonable(result, top=args.top) for result in results]}
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    markdown = render_markdown(results, top=args.top)
    if args.markdown_out:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(markdown, encoding="utf-8")
    if args.format == "json":
        print(json.dumps({"files": [to_jsonable(result, top=args.top) for result in results]}, indent=2))
    else:
        print(markdown, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
