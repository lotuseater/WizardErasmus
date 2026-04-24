from __future__ import annotations

from ai_wrappers import managed_terminal


def test_create_and_resolve_session_by_id(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=["resume"],
        cwd=r"C:\Repo",
        window_title="Codex Loop X",
        transport="dab-background-first",
        capabilities=["read_text", "write_input"],
    )

    resolved = managed_terminal.resolve_session(session_id=str(session["session_id"]))

    assert resolved is not None
    assert resolved["provider"] == "codex"
    assert resolved["child_args"] == ["resume"]


def test_resolve_session_by_hwnd_and_title(monkeypatch, tmp_path):
    monkeypatch.setenv("WIZARD_MANAGED_TERMINAL_HOME", str(tmp_path))
    session = managed_terminal.create_session(
        provider="codex",
        command_name="codex",
        child_args=[],
        cwd=r"C:\Repo",
        window_title="Codex Loop Y",
        transport="dab-background-first",
        capabilities=["read_text"],
    )
    managed_terminal.update_session(str(session["session_id"]), hwnd=321)

    by_hwnd = managed_terminal.resolve_session(hwnd=321)
    by_title = managed_terminal.resolve_session(title_regex="Loop Y")

    assert by_hwnd is not None
    assert by_title is not None
    assert by_hwnd["session_id"] == session["session_id"]
    assert by_title["session_id"] == session["session_id"]
