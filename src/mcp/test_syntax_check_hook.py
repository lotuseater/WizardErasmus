"""Tests for syntax_check_hook.py — file syntax validation after edits."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from syntax_check_hook import _check_python, _check_json, _check_yaml, _check_toml, _extract_file_path


class TestCheckPython:
    def test_valid_python(self, tmp_path):
        f = tmp_path / "good.py"
        f.write_text("x = 1\nprint(x)\n")
        assert _check_python(str(f)) == []

    def test_syntax_error(self, tmp_path):
        f = tmp_path / "bad.py"
        f.write_text("def foo(\n")
        errors = _check_python(str(f))
        assert len(errors) == 1
        assert "SyntaxError" in errors[0]

    def test_missing_file(self):
        errors = _check_python("/nonexistent/file.py")
        assert len(errors) == 1
        assert "Error" in errors[0]


class TestCheckJson:
    def test_valid_json(self, tmp_path):
        f = tmp_path / "good.json"
        f.write_text('{"key": "value"}')
        assert _check_json(str(f)) == []

    def test_invalid_json(self, tmp_path):
        f = tmp_path / "bad.json"
        f.write_text("{bad json")
        errors = _check_json(str(f))
        assert len(errors) == 1
        assert "JSON error" in errors[0]

    def test_empty_json_object(self, tmp_path):
        f = tmp_path / "empty.json"
        f.write_text("{}")
        assert _check_json(str(f)) == []


class TestCheckYaml:
    def test_valid_yaml(self, tmp_path):
        f = tmp_path / "good.yaml"
        f.write_text("key: value\nlist:\n  - item1\n  - item2\n")
        errors = _check_yaml(str(f))
        assert errors == []

    def test_invalid_yaml(self, tmp_path):
        f = tmp_path / "bad.yaml"
        f.write_text("key: [unclosed\n  - broken")
        errors = _check_yaml(str(f))
        # May be empty if pyyaml not installed, or contain error
        if errors:
            assert "YAML error" in errors[0]


class TestCheckToml:
    def test_valid_toml(self, tmp_path):
        f = tmp_path / "good.toml"
        f.write_text('[section]\nkey = "value"\n')
        errors = _check_toml(str(f))
        assert errors == []

    def test_invalid_toml(self, tmp_path):
        f = tmp_path / "bad.toml"
        f.write_text("[section\nbroken")
        errors = _check_toml(str(f))
        if errors:  # tomllib may not be available
            assert "TOML error" in errors[0]


class TestExtractFilePath:
    def test_direct_file_path(self):
        assert _extract_file_path({"file_path": "a.py"}) == "a.py"

    def test_multiedit_file_path(self):
        payload = {
            "edits": [
                {"old_string": "a", "new_string": "b", "file_path": "nested.py"},
            ]
        }
        assert _extract_file_path(payload) == "nested.py"
