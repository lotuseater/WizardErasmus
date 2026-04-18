#!/usr/bin/env python3

from __future__ import annotations

import os
import sys

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(WIZARD_DIR))
AUTOMATION_DIR = os.path.join(REPO_ROOT, "src", "automation", "python")
if AUTOMATION_DIR not in sys.path:
    sys.path.insert(0, AUTOMATION_DIR)

import dab


class _FakeProc:
    pass


def test_clipboard_set_uses_powershell_without_bom(monkeypatch):
    calls = {}

    def fake_run(args, input=None, text=None, capture_output=None, timeout=None):
        calls["args"] = args
        calls["input"] = input
        calls["text"] = text
        calls["capture_output"] = capture_output
        calls["timeout"] = timeout
        return type("FakeCompleted", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(dab.subprocess, "run", fake_run)
    dab._clipboard_set("Wizard")
    assert calls["args"] == [
        "powershell.exe",
        "-NoProfile",
        "-Command",
        "Set-Clipboard -Value ([Console]::In.ReadToEnd())",
    ]
    assert calls["input"] == "Wizard"
    assert calls["text"] is True
    assert calls["capture_output"] is True
    assert calls["timeout"] == 5


def test_cmd_type_text_prefers_clipboard_paste(monkeypatch):
    payload = {}
    send_calls = []
    clipboard_calls = []

    monkeypatch.setattr(dab, "_require_pywinauto", lambda: None)
    monkeypatch.setattr(dab, "_is_own_window", lambda hwnd: False)
    monkeypatch.setattr(dab, "_focus_window", lambda hwnd: None)
    monkeypatch.setattr(dab, "_verify_foreground_target", lambda hwnd: {"ok": True})
    monkeypatch.setattr(dab, "_maybe_capture_action", lambda *args, **kwargs: None)
    monkeypatch.setattr(dab.time, "sleep", lambda *_: None)
    monkeypatch.setattr(dab, "_clipboard_set", lambda text: clipboard_calls.append(text))
    monkeypatch.setattr(dab, "pw_send_keys", lambda text, **kwargs: send_calls.append((text, kwargs)))
    monkeypatch.setattr(dab, "j", lambda result: payload.update(result))

    dab.cmd_type_text(123, "Wizard Open Automation")

    assert payload["status"] == "ok"
    assert payload["typing_method"] == "clipboard_paste"
    assert clipboard_calls == ["Wizard Open Automation"]
    assert send_calls == [("^v", {})]
