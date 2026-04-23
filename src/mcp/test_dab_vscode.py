#!/usr/bin/env python3

from __future__ import annotations

import os
import sys

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(WIZARD_DIR))
AUTOMATION_DIR = os.path.join(REPO_ROOT, "src", "automation", "python")
if AUTOMATION_DIR not in sys.path:
    sys.path.insert(0, AUTOMATION_DIR)

import dab_vscode


def test_looks_like_command_palette_with_direct_marker():
    text = "Show and run commands\n> Wizard: Open Automation Panel"
    assert dab_vscode._looks_like_command_palette(text)


def test_looks_like_command_palette_with_blank_palette_command_list():
    text = "\n".join([
        "File Edit Selection View",
        "Accounts: Manage Accounts",
        "Accounts: Manage Extension Account Preferences...",
        "Accounts: Manage Trusted Extensions For Account",
        "Accounts: Manage Trusted MCP Servers For Account",
        "Add Data Breakpoint at Address",
    ])
    assert dab_vscode._looks_like_command_palette(text)


def test_looks_like_command_palette_with_recently_used_command_list():
    text = "\n".join([
        "File Edit Selection Explorer",
        "Developer: Reload Window",
        "View: Toggle Terminal",
        "Terminal: Create New Terminal",
        "View: Toggle Maximized Panel",
        "recently used",
    ])
    assert dab_vscode._looks_like_command_palette(text)


def test_looks_like_command_palette_rejects_plain_editor_text():
    text = "\n".join([
        "src/gui_main.cpp",
        "void RenderSidebar() {",
        "    // no command list here",
        "}",
    ])
    assert not dab_vscode._looks_like_command_palette(text)


def test_type_uses_force_flag(monkeypatch):
    calls = []

    def fake_dab(*args, **kwargs):
        calls.append((args, kwargs))
        return {"status": "ok"}

    monkeypatch.setattr(dab_vscode, "dab", fake_dab)
    result = dab_vscode._type(123, "Wizard: Open Automation Panel")
    assert result["status"] == "ok"
    assert calls == [
        (("type_text", "123", "Wizard: Open Automation Panel", "--force"), {})
    ]
