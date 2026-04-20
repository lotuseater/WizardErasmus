"""Unit tests for symbol_outline.extract_outline (T2 helper).

Covers:
- Python via AST (classes, methods, top-level funcs, underscore skip)
- C++ via regex (class / struct / namespace / function heads)
- TypeScript via regex (export class/function/interface/type/const)
- Small-file gate (< 200 lines → empty)
- Unsupported extension → empty
- Output cap (MAX_OUTLINE_CHARS / MAX_SYMBOLS)
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from symbol_outline import (  # noqa: E402
    MAX_OUTLINE_CHARS,
    MAX_SYMBOLS,
    extract_outline,
)


def _pad_to_min_lines(text: str, min_lines: int = 210) -> str:
    """Make a test source long enough to pass the line_count >= 200 gate."""
    current = text.count("\n") + 1
    if current >= min_lines:
        return text
    return text + "\n# padding line" * (min_lines - current) + "\n"


class PythonOutlineTests(unittest.TestCase):
    def test_basic_classes_and_functions(self):
        src = _pad_to_min_lines('''
class Alpha:
    """First class."""
    def __init__(self):
        pass
    def public_method(self):
        return 1
    def _private_method(self):
        return 2


class Beta:
    pass


def module_func():
    return 42


def _private_func():
    return 99
''')
        out = extract_outline("foo.py", src)
        self.assertIn("class Alpha", out)
        self.assertIn("class Beta", out)
        self.assertIn("def public_method", out)
        self.assertIn("def __init__", out)
        self.assertIn("def module_func", out)
        # Underscore-private methods/functions skipped
        self.assertNotIn("def _private_method", out)
        self.assertNotIn("def _private_func", out)

    def test_syntax_error_returns_empty(self):
        src = _pad_to_min_lines("def broken(\n")
        out = extract_outline("broken.py", src)
        self.assertEqual(out, "")


class CppOutlineTests(unittest.TestCase):
    def test_class_struct_namespace_and_functions(self):
        src = _pad_to_min_lines('''
namespace wiz {

class Alpha {
public:
    void ping();
};

struct Point { int x, y; };

int add(int a, int b) {
    return a + b;
}

static std::string wiz::format(const char* s) {
    return s;
}

} // namespace
''')
        out = extract_outline("foo.cpp", src)
        self.assertIn("namespace wiz", out)
        self.assertIn("class Alpha", out)
        self.assertIn("struct Point", out)
        # At least one of the function heads is detected
        self.assertTrue("add()" in out or "format()" in out,
                        f"expected function head in outline: {out!r}")


class TypeScriptOutlineTests(unittest.TestCase):
    def test_export_class_function_interface(self):
        src = _pad_to_min_lines('''
export class Foo {
    bar() { return 1; }
}
export function quux() { return 2; }
export interface Iface { x: number; }
export type Alias = number;
const k = 1;
let mut = 2;
''')
        out = extract_outline("foo.ts", src)
        self.assertIn("class Foo", out)
        self.assertIn("function quux", out)
        self.assertIn("interface Iface", out)
        self.assertIn("type Alias", out)
        self.assertIn("const k", out)


class GatingTests(unittest.TestCase):
    def test_short_file_skipped(self):
        src = "def tiny():\n    return 1\n"
        self.assertEqual(extract_outline("tiny.py", src), "")

    def test_unknown_extension_skipped(self):
        src = _pad_to_min_lines("# lots of lines\n")
        self.assertEqual(extract_outline("README.md", src), "")
        self.assertEqual(extract_outline("foo.txt", src), "")

    def test_output_size_capped(self):
        # Python file with many top-level functions — force the truncation
        # or MAX_SYMBOLS cap.
        funcs = "\n".join(
            f"def f_{i}():\n    pass"
            for i in range(MAX_SYMBOLS + 10)
        )
        src = _pad_to_min_lines(funcs)
        out = extract_outline("many.py", src)
        self.assertTrue(out)
        # Either truncation footer present or symbol count capped.
        symbol_lines = [ln for ln in out.splitlines() if "def f_" in ln]
        self.assertLessEqual(len(symbol_lines), MAX_SYMBOLS)
        self.assertLessEqual(len(out), MAX_OUTLINE_CHARS + 64)


if __name__ == "__main__":
    unittest.main()
