from __future__ import annotations

import json
from pathlib import Path

import ai_wrappers._dab_bridge as dab_bridge
from ai_wrappers import managed_terminal
from ai_wrappers._dab_bridge import _extract_longest_uia_text


def test_extract_longest_uia_text_picks_terminal_buffer_text():
    tree = {
        "name": "",
        "type": "Dialog",
        "children": [
            {"name": "New Tab", "type": "Button"},
            {
                "name": "",
                "type": "Custom",
                "children": [
                    {
                        "name": "Line 1\nLine 2\n3. Always allow",
                        "type": "Static",
                    }
                ],
            },
        ],
    }

    assert _extract_longest_uia_text(tree) == "Line 1\nLine 2\n3. Always allow"


def test_extract_longest_uia_text_ignores_non_dict_nodes():
    tree = {
        "name": "",
        "children": [
            None,
            "not-a-node",
            {"name": "short"},
            {"name": "much longer text block"},
        ],
    }

    assert _extract_longest_uia_text(tree) == "much longer text block"


def test_build_dab_observer_falls_back_from_generic_terminal_chrome(monkeypatch):
    calls: list[str] = []

    monkeypatch.setattr(
        dab_bridge,
        "dab_read_window_text",
        lambda hwnd: "Wizard_Erasmus\nСистема\nЗгорнути\nРозгорнути\nЗакрити\nText Area",
    )
    monkeypatch.setattr(
        dab_bridge,
        "dab_ocr",
        lambda hwnd: calls.append("ocr") or {"status": "ok", "text": "Implement this plan?\n› 1. Yes"},
    )

    observer = dab_bridge.build_dab_observer(42)

    assert observer() == "Implement this plan?\n› 1. Yes"
    assert calls == ["ocr"]


def test_build_dab_observer_falls_back_from_localized_terminal_chrome(monkeypatch):
    calls: list[str] = []

    monkeypatch.setattr(dab_bridge, "dab_read_window_text", lambda hwnd: "Перемістити вгору")
    monkeypatch.setattr(
        dab_bridge,
        "dab_ocr",
        lambda hwnd: calls.append("ocr") or {"status": "ok", "text": "Plan mode (shift+tab to cycle)"},
    )

    observer = dab_bridge.build_dab_observer(42)

    assert observer() == "Plan mode (shift+tab to cycle)"
    assert calls == ["ocr"]


def test_build_dab_injector_prefers_background_when_observer_changes(monkeypatch):
    calls: list[tuple[str, str]] = []
    snapshots = iter(["before", "after"])

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_post_text", lambda hwnd, text: calls.append(("post_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: calls.append(("post_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_focus", lambda hwnd: calls.append(("focus", "")) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_type_text", lambda hwnd, text: calls.append(("type_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_send_keys", lambda hwnd, keys: calls.append(("send_keys", keys)) or {"status": "ok"})

    injector = dab_bridge.build_dab_injector(99, observer=lambda: next(snapshots))
    injector("/permissions")

    assert calls == [("post_text", "/permissions"), ("post_keys", "{ENTER}")]


def test_build_dab_injector_prefers_console_input_for_managed_session(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Console",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: calls.append(("console_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append(("console_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_text", lambda hwnd, text: calls.append(("post_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: calls.append(("post_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_focus", lambda hwnd: calls.append(("focus", "")) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_type_text", lambda hwnd, text: calls.append(("type_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_send_keys", lambda hwnd, keys: calls.append(("send_keys", keys)) or {"status": "ok"})

    injector = dab_bridge.build_dab_injector(
        99,
        observer=lambda: (_ for _ in ()).throw(AssertionError("console success should not poll UIA")),
        session_id=str(session["session_id"]),
    )
    injector("/permissions")

    assert calls == [("console_text", "/permissions"), ("console_text", "\r"), ("console_keys", "{ENTER}")]


def test_build_dab_injector_accepts_submitted_console_input_left_in_scrollback(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Console Scrollback",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: calls.append(("console_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append(("console_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(
        dab_bridge,
        "dab_console_read",
        lambda pid: {"status": "ok", "text": "Codex\n› go on\nWorking..."},
    )
    monkeypatch.setattr(
        dab_bridge,
        "dab_post_text",
        lambda hwnd, text: (_ for _ in ()).throw(AssertionError("submitted console input must not be duplicated")),
    )

    injector = dab_bridge.build_dab_injector(
        99,
        observer=lambda: (_ for _ in ()).throw(AssertionError("console success should not poll UIA")),
        session_id=str(session["session_id"]),
    )
    injector("go on")

    updated = managed_terminal.load_session(str(session["session_id"]))
    assert calls == [("console_text", "go on"), ("console_text", "\r"), ("console_keys", "{ENTER}")]
    assert updated is not None
    assert updated["last_delivery_mode"] == "console_success"


def test_build_dab_injector_does_not_require_console_readback_after_write(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Console Readback Error",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: calls.append(("console_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append(("console_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(
        dab_bridge,
        "dab_console_read",
        lambda pid: (_ for _ in ()).throw(AssertionError("readback must not gate accepted console writes")),
    )
    monkeypatch.setattr(
        dab_bridge,
        "dab_post_text",
        lambda hwnd, text: (_ for _ in ()).throw(AssertionError("accepted console input must not be duplicated")),
    )

    injector = dab_bridge.build_dab_injector(
        99,
        observer=lambda: (_ for _ in ()).throw(AssertionError("console success should not poll UIA")),
        session_id=str(session["session_id"]),
    )
    injector("go on")

    updated = managed_terminal.load_session(str(session["session_id"]))
    assert calls == [("console_text", "go on"), ("console_text", "\r"), ("console_keys", "{ENTER}")]
    assert updated is not None
    assert updated["last_delivery_mode"] == "console_success"


def test_native_pwsh_snapshot_prompt_contains_wrapped_queued_prompt():
    prompt = (
        "Please inspect C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus "
        "and write a concise status report after checking the Team App summary tab"
    )
    snapshot = (
        "Codex\n"
        "› Please inspect C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus and write a\n"
        "concise status report after checking the Team App summary tab"
    )

    assert dab_bridge._native_pwsh_snapshot_prompt_contains(snapshot, prompt)


def test_native_pwsh_snapshot_prompt_contains_wrapped_prompt_with_status_word_continuation():
    prompt = (
        "Please inspect C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus "
        "Working with the Team App summary tab and terminal state"
    )
    snapshot = (
        "Codex\n"
        "› Please inspect C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\n"
        "Working with the Team App summary tab and terminal state"
    )

    assert dab_bridge._native_pwsh_snapshot_prompt_contains(snapshot, prompt)


def test_native_pwsh_snapshot_prompt_contains_rejects_submitted_wrapped_scrollback():
    prompt = (
        "Please inspect C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus "
        "and write a concise status report after checking the Team App summary tab"
    )
    snapshot = (
        "Codex\n"
        "› Please inspect C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus and write a\n"
        "concise status report after checking the Team App summary tab\n"
        "• Thinking"
    )

    assert not dab_bridge._native_pwsh_snapshot_prompt_contains(snapshot, prompt)


def test_inject_text_with_fallback_does_not_duplicate_after_console_write(monkeypatch):
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "_candidate_console_pids", lambda console_pid=None: [4242])
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: calls.append(("console_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append(("console_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(
        dab_bridge,
        "dab_console_read",
        lambda pid: {"status": "error", "msg": "CONOUT unavailable"},
    )
    monkeypatch.setattr(
        dab_bridge,
        "dab_post_text",
        lambda hwnd, text: (_ for _ in ()).throw(AssertionError("fallback would duplicate accepted console input")),
    )

    delivery_mode = dab_bridge._inject_text_with_fallback(99, "go on", observer=lambda: "stale prompt")

    assert delivery_mode == "console_success"
    assert calls == [("console_text", "go on"), ("console_text", "\r"), ("console_keys", "{ENTER}")]


def test_build_dab_injector_accepts_newer_codex_active_status_after_submit(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Console Active Status",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str]] = []
    reads = iter(
        [
            {"status": "ok", "text": "Codex\n› go on\n• Architecting"},
            {"status": "ok", "text": "Codex\n› go on\n· Thinking"},
        ]
    )

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: calls.append(("console_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append(("console_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_read", lambda pid: next(reads))
    monkeypatch.setattr(
        dab_bridge,
        "dab_post_text",
        lambda hwnd, text: (_ for _ in ()).throw(AssertionError("submitted console input must not be duplicated")),
    )

    injector = dab_bridge.build_dab_injector(
        99,
        observer=lambda: (_ for _ in ()).throw(AssertionError("console success should not poll UIA")),
        session_id=str(session["session_id"]),
    )
    injector("go on")

    updated = managed_terminal.load_session(str(session["session_id"]))
    assert calls == [("console_text", "go on"), ("console_text", "\r"), ("console_keys", "{ENTER}")]
    assert updated is not None
    assert updated["last_delivery_mode"] == "console_success"


def test_build_dab_injector_prefers_native_powershell_pipe(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Native",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str, bool]] = []

    monkeypatch.setattr(dab_bridge, "_native_pwsh_pipe_for_pid", lambda pid: "wizard-pwsh-4242" if pid == 4242 else "")
    monkeypatch.setattr(
        dab_bridge,
        "_native_pwsh_write",
        lambda pipe, text, submit: calls.append((pipe, text, submit)) or {"status": "ok", "written": 6},
    )
    monkeypatch.setattr(dab_bridge, "_native_pwsh_read", lambda pipe: {"status": "ok", "text": "Codex\nWorking..."})
    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(
        dab_bridge,
        "dab_console_text",
        lambda pid, text: (_ for _ in ()).throw(AssertionError("native pipe should be tried before DAB console input")),
    )

    injector = dab_bridge.build_dab_injector(99, observer=lambda: "before", session_id=str(session["session_id"]))
    injector("go on")

    assert calls == [("wizard-pwsh-4242", "go on", True)]


def test_build_dab_injector_native_powershell_sends_enter_when_prompt_still_has_text(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Native",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str, bool]] = []

    monkeypatch.setattr(dab_bridge, "_native_pwsh_pipe_for_pid", lambda pid: "wizard-pwsh-4242" if pid == 4242 else "")
    monkeypatch.setattr(
        dab_bridge,
        "_native_pwsh_write",
        lambda pipe, text, submit: calls.append((pipe, text, submit)) or {"status": "ok", "written": len(text) + (1 if submit else 0)},
    )
    reads = iter([
        {"status": "ok", "text": "Codex\n› go on"},
        {"status": "ok", "text": "Codex\nWorking..."},
    ])
    monkeypatch.setattr(dab_bridge, "_native_pwsh_read", lambda pipe: next(reads))
    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(
        dab_bridge,
        "dab_console_text",
        lambda pid, text: (_ for _ in ()).throw(AssertionError("native pipe should be tried before DAB console input")),
    )

    injector = dab_bridge.build_dab_injector(99, observer=lambda: "before", session_id=str(session["session_id"]))
    injector("go on")

    assert calls == [("wizard-pwsh-4242", "go on", True), ("wizard-pwsh-4242", "", True)]


def test_build_dab_injector_prefers_last_console_read_pid(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="claude",
        command_name="claude",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Claude Neighbor Tab",
        transport="self-loop-attach",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(
        str(session["session_id"]),
        hwnd=99,
        process_pid=4242,
        last_console_read_pid=5001,
    )
    calls: list[tuple[int, str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: calls.append((pid, "console_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append((pid, "console_keys", keys)) or {"status": "ok"})

    injector = dab_bridge.build_dab_injector(99, observer=lambda: "before", session_id=str(session["session_id"]))
    injector("go on")

    assert calls == [
        (5001, "console_text", "go on"),
        (5001, "console_text", "\r"),
        (5001, "console_keys", "{ENTER}"),
    ]


def test_terminal_read_text_prefers_console_buffer_for_managed_session(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="claude",
        command_name="claude",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Claude Loop Console",
        transport="dab-background-first",
        capabilities=["read_text"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    monkeypatch.setattr(
        dab_bridge,
        "dab_console_read",
        lambda pid: {"status": "ok", "text": "You've hit your limit · resets Apr 28, 2026 3:50am (Europe/Kiev)"},
    )
    monkeypatch.setattr(
        dab_bridge,
        "dab_read_window_text",
        lambda hwnd: (_ for _ in ()).throw(AssertionError("console buffer should be used before UIA")),
    )

    result = dab_bridge.terminal_read_text(session_id=str(session["session_id"]))

    assert result["status"] == "ok"
    assert result["source"] == "console"
    assert "hit your limit" in result["text"]
    refreshed = managed_terminal.load_session(str(session["session_id"]))
    assert refreshed["last_text_source"] == "console"
    assert refreshed["last_text_hash"]
    assert refreshed["last_text_changed_at"]


def test_terminal_read_text_keeps_changed_at_when_text_same(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Console",
        transport="dab-background-first",
        capabilities=["read_text"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    monkeypatch.setattr(dab_bridge, "dab_console_read", lambda pid: {"status": "ok", "text": "same text"})

    first = dab_bridge.terminal_read_text(session_id=str(session["session_id"]))
    first_session = first["session"]
    changed_at = first_session["last_text_changed_at"]
    monkeypatch.setattr(dab_bridge.time, "time", lambda: changed_at + 120.0)
    second = dab_bridge.terminal_read_text(session_id=str(session["session_id"]))

    assert second["status"] == "ok"
    assert second["session"]["last_text_changed_at"] == changed_at


def test_console_injection_waits_for_slow_terminal_refresh(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Slow Refresh",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str]] = []
    snapshots = iter(["before", "before", "before", "before", "after"])

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: calls.append(("console_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append(("console_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_text", lambda hwnd, text: calls.append(("post_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: calls.append(("post_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_focus", lambda hwnd: calls.append(("focus", "")) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_type_text", lambda hwnd, text: calls.append(("type_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_send_keys", lambda hwnd, keys: calls.append(("send_keys", keys)) or {"status": "ok"})

    injector = dab_bridge.build_dab_injector(99, observer=lambda: next(snapshots), session_id=str(session["session_id"]))
    injector("go on")

    assert calls == [("console_text", "go on"), ("console_text", "\r"), ("console_keys", "{ENTER}")]


def test_console_injection_tries_child_console_owner(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Child Console",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[int, str, str]] = []
    def fake_children(pid: int) -> list[dict]:
        if pid == 4242:
            return [{"ProcessId": 5001, "Name": "cmd.exe", "CommandLine": "codex.cmd resume"}]
        return []

    def fake_console_result(pid: int) -> dict:
        if pid == 4242:
            return {"status": "error", "msg": "wrong console"}
        return {"status": "ok", "written": 1}

    monkeypatch.setattr(dab_bridge, "_direct_child_processes", fake_children)
    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: calls.append((pid, "console_text", text)) or fake_console_result(pid))
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append((pid, "console_keys", keys)) or fake_console_result(pid))
    monkeypatch.setattr(dab_bridge, "dab_post_text", lambda hwnd, text: calls.append((hwnd, "post_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: calls.append((hwnd, "post_keys", keys)) or {"status": "ok"})

    injector = dab_bridge.build_dab_injector(99, observer=lambda: "before", session_id=str(session["session_id"]))
    injector("go on")

    assert calls == [
        (4242, "console_text", "go on"),
        (5001, "console_text", "go on"),
        (5001, "console_text", "\r"),
        (5001, "console_keys", "{ENTER}"),
    ]


def test_build_dab_injector_never_focuses_when_background_does_not_change(monkeypatch):
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_post_text", lambda hwnd, text: calls.append(("post_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: calls.append(("post_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_focus", lambda hwnd: (_ for _ in ()).throw(AssertionError("focus should not be called")))
    monkeypatch.setattr(dab_bridge, "dab_type_text", lambda hwnd, text: calls.append(("type_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_send_keys", lambda hwnd, keys: calls.append(("send_keys", keys)) or {"status": "ok"})

    injector = dab_bridge.build_dab_injector(99, observer=lambda: "same")
    injector("go on")

    assert calls == [
        ("post_text", "go on"),
        ("post_keys", "{ENTER}"),
    ]


def test_build_dab_press_keys_never_focuses_when_background_does_not_change(monkeypatch):
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: calls.append(("post_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_focus", lambda hwnd: (_ for _ in ()).throw(AssertionError("focus should not be called")))
    monkeypatch.setattr(dab_bridge, "dab_send_keys", lambda hwnd, keys: calls.append(("send_keys", keys)) or {"status": "ok"})

    press = dab_bridge.build_dab_press_keys(99, observer=lambda: "same")
    press("{DOWN}")

    assert calls == [("post_keys", "{DOWN}")]


def test_build_dab_press_keys_uses_console_key_events_for_shift_tab(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Shift Tab",
        transport="dab-background-first",
        capabilities=["send_keys"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append(("console_keys", keys)) or {"status": "ok"})

    press = dab_bridge.build_dab_press_keys(99, session_id=str(session["session_id"]))
    press("shift+{TAB}")

    assert calls == [("console_keys", "shift+{TAB}")]


def test_build_dab_press_keys_falls_back_when_console_key_does_not_change_terminal(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Enter Fallback",
        transport="dab-background-first",
        capabilities=["send_keys"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=99, process_pid=4242)
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: calls.append(("console_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: calls.append(("post_keys", keys)) or {"status": "ok"})

    press = dab_bridge.build_dab_press_keys(
        99,
        observer=iter(["same", "same", "same", "same", "same", "changed"]).__next__,
        session_id=str(session["session_id"]),
    )
    press("{ENTER}")

    assert calls == [("console_keys", "{ENTER}"), ("post_keys", "{ENTER}")]


def test_build_dab_injector_can_refuse_focus_fallback(monkeypatch):
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_post_text", lambda hwnd, text: calls.append(("post_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: calls.append(("post_keys", keys)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_focus", lambda hwnd: calls.append(("focus", "")) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_type_text", lambda hwnd, text: calls.append(("type_text", text)) or {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_send_keys", lambda hwnd, keys: calls.append(("send_keys", keys)) or {"status": "ok"})

    injector = dab_bridge.build_dab_injector(99, observer=lambda: "same", allow_focus_fallback=False)
    injector("go on")

    assert calls == [("post_text", "go on"), ("post_keys", "{ENTER}")]


def test_terminal_status_reads_text_for_managed_session(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop 1",
        transport="dab-background-first",
        capabilities=["read_text"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=77)
    monkeypatch.setattr(dab_bridge, "dab_tree", lambda hwnd: {"tree": {"name": "Line 1\nLine 2"}})

    result = dab_bridge.terminal_status(session_id=str(session["session_id"]))

    assert result["status"] == "ok"
    assert result["session"]["session_id"] == session["session_id"]
    assert result["session"]["last_text_preview"] == "Line 1\nLine 2"
    assert result["session"]["semantic_state"] == "codex_ready"


def test_terminal_status_uses_ocr_when_uia_is_localized_chrome(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Localized Chrome",
        transport="dab-background-first",
        capabilities=["read_text"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=77)
    monkeypatch.setattr(dab_bridge, "dab_tree", lambda hwnd: {"tree": {"name": "Перемістити вгору"}})
    monkeypatch.setattr(
        dab_bridge,
        "dab_ocr",
        lambda hwnd: {"status": "ok", "text": "Plan mode (shift+tab to cycle)"},
    )

    result = dab_bridge.terminal_status(session_id=str(session["session_id"]))

    assert result["status"] == "ok"
    assert result["session"]["last_text_source"] == "ocr"
    assert result["session"]["semantic_state"] == "plan_mode"


def test_terminal_write_input_updates_delivery_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop 2",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=88, process_pid=5001)
    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_console_text", lambda pid, text: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_console_keys", lambda pid, keys: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_text", lambda hwnd, text: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_focus", lambda hwnd: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_type_text", lambda hwnd, text: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_send_keys", lambda hwnd, keys: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_tree", lambda hwnd: {"tree": {"name": "before\nafter"}})

    result = dab_bridge.terminal_write_input("go on", session_id=str(session["session_id"]))

    assert result["status"] == "ok"
    assert result["delivery_mode"] in {"console_success", "background_success", "background_failed_no_focus"}


def test_terminal_write_input_records_no_focus_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop 3",
        transport="dab-background-first",
        capabilities=["write_input"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=89)
    monkeypatch.setattr(dab_bridge, "time", type("FakeTime", (), {"sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(dab_bridge, "dab_post_text", lambda hwnd, text: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_post_keys", lambda hwnd, keys: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_focus", lambda hwnd: (_ for _ in ()).throw(AssertionError("focus should not be called")))
    monkeypatch.setattr(dab_bridge, "dab_type_text", lambda hwnd, text: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_send_keys", lambda hwnd, keys: {"status": "ok"})
    monkeypatch.setattr(dab_bridge, "dab_tree", lambda hwnd: {"tree": {"name": "same"}})

    delivery_mode = dab_bridge._inject_text_with_fallback(89, "go on", observer=lambda: "same", allow_focus_fallback=False)
    managed_terminal.update_session(
        str(session["session_id"]),
        last_delivery_mode=delivery_mode,
        last_no_focus_failure=delivery_mode if delivery_mode == "background_failed_no_focus" else "",
    )
    updated = managed_terminal.load_session(str(session["session_id"]))

    assert delivery_mode == "background_failed_no_focus"
    assert updated is not None
    assert updated["last_no_focus_failure"] == "background_failed_no_focus"


def test_terminal_capture_checkpoint_writes_text_screenshot_and_metadata(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop 4",
        transport="dab-background-first",
        capabilities=["read_text"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=90)
    monkeypatch.setattr(dab_bridge, "dab_tree", lambda hwnd: {"tree": {"name": "Do you trust the contents of this directory?\n1. Yes, continue"}})

    def fake_screenshot(hwnd, path):
        with open(path, "wb") as handle:
            handle.write(b"png")
        return {"status": "ok", "path": path}

    monkeypatch.setattr(dab_bridge, "dab_screenshot", fake_screenshot)

    result = dab_bridge.terminal_capture_checkpoint(
        "trust_prompt",
        session_id=str(session["session_id"]),
        artifact_dir=str(tmp_path / "artifacts"),
    )

    assert result["status"] == "ok"
    assert Path(result["text_path"]).is_file()
    assert Path(result["screenshot_path"]).is_file()
    assert Path(result["checkpoint_path"]).is_file()
    payload = json.loads(Path(result["checkpoint_path"]).read_text(encoding="utf-8"))
    assert payload["semantic_state"] == "trust_prompt"
    updated = managed_terminal.load_session(str(session["session_id"]))
    assert updated is not None
    assert updated["last_checkpoint_label"] == "trust_prompt"
    assert updated["last_screenshot_path"] == result["screenshot_path"]
