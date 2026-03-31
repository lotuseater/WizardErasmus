#!/usr/bin/env python3
"""Focused tests for inline DAB dispatch edge cases."""

from __future__ import annotations

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dab_inline


def test_inline_dab_preserves_optional_force_flag_for_send_keys():
    original_dab = dab_inline._dab
    original_commands = dab_inline._dab_commands
    try:
        dab_inline._dab = types.SimpleNamespace(j=lambda obj: None)

        def fake_send_keys(hwnd, keys, *flags):
            dab_inline._dab.j({"status": "ok", "args": [hwnd, keys, *flags]})

        dab_inline._dab_commands = {
            "send_keys": (fake_send_keys, [2, 3]),
        }
        result = dab_inline._inline_dab_for_vscode("send_keys", "111", "^+p", "--force")
        assert result["status"] == "ok"
        assert result["args"] == ["111", "^+p", "--force"]
    finally:
        dab_inline._dab = original_dab
        dab_inline._dab_commands = original_commands


def test_inline_dab_preserves_optional_force_flag_for_type_text():
    original_dab = dab_inline._dab
    original_commands = dab_inline._dab_commands
    try:
        dab_inline._dab = types.SimpleNamespace(j=lambda obj: None)

        def fake_type_text(hwnd, text, *flags):
            dab_inline._dab.j({"status": "ok", "args": [hwnd, text, *flags]})

        dab_inline._dab_commands = {
            "type_text": (fake_type_text, [2, 3]),
        }
        result = dab_inline._inline_dab_for_vscode("type_text", "111", "hello", "--force")
        assert result["status"] == "ok"
        assert result["args"] == ["111", "hello", "--force"]
    finally:
        dab_inline._dab = original_dab
        dab_inline._dab_commands = original_commands
