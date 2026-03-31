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
    def __init__(self):
        self.communicated = None
        self.wait_called = False

    def communicate(self, input=None):
        self.communicated = input
        return (b"", b"")

    def wait(self):
        self.wait_called = True
        return 0


def test_clipboard_set_writes_utf16le_with_bom(monkeypatch):
    fake = _FakeProc()

    def fake_popen(args, stdin=None):
        assert args == ["clip.exe"]
        return fake

    monkeypatch.setattr(dab.subprocess, "Popen", fake_popen)
    dab._clipboard_set("Wizard")
    assert fake.communicated == (b"\xff\xfe" + "Wizard".encode("utf-16-le"))
    assert fake.wait_called


def test_cmd_type_text_prefers_literal_send_keys(monkeypatch):
    payload = {}
    send_calls = []

    monkeypatch.setattr(dab, "_require_pywinauto", lambda: None)
    monkeypatch.setattr(dab, "_is_own_window", lambda hwnd: False)
    monkeypatch.setattr(dab, "_focus_window", lambda hwnd: None)
    monkeypatch.setattr(dab, "_verify_foreground_target", lambda hwnd: {"ok": True})
    monkeypatch.setattr(dab, "_maybe_capture_action", lambda *args, **kwargs: None)
    monkeypatch.setattr(dab.time, "sleep", lambda *_: None)
    monkeypatch.setattr(dab, "pw_send_keys", lambda text, **kwargs: send_calls.append((text, kwargs)))
    monkeypatch.setattr(dab, "j", lambda result: payload.update(result))

    dab.cmd_type_text(123, "Wizard Open Automation")

    assert payload["status"] == "ok"
    assert payload["typing_method"] == "send_keys"
    assert send_calls == [("Wizard Open Automation", {"with_spaces": True, "pause": 0.01})]
