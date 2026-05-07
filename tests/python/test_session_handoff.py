from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from scripts import session_handoff


@pytest.fixture(autouse=True)
def isolated_session_roots(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / ".claude"))
    monkeypatch.setenv("WIZARD_PWSH_SESSION_ROOT", str(tmp_path / "pwsh-sessions-empty"))
    monkeypatch.delenv("WIZARD_MANAGED_TERMINAL_HOME", raising=False)


def _write_codex_session(root: Path, *, session_id: str, cwd: str, user: str, assistant: str = "") -> Path:
    path = root / "sessions" / "2026" / "04" / "26" / f"rollout-2026-04-26T12-00-00-{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "timestamp": "2026-04-26T12:00:00Z",
            "type": "session_meta",
            "payload": {
                "id": session_id,
                "timestamp": "2026-04-26T12:00:00Z",
                "cwd": cwd,
                "source": "cli",
            },
        },
        {
            "timestamp": "2026-04-26T12:00:01Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": user}],
            },
        },
    ]
    if assistant:
        rows.append(
            {
                "timestamp": "2026-04-26T12:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": assistant}],
                },
            }
        )
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


def _write_managed(
    root: Path,
    *,
    session_id: str,
    provider: str = "codex",
    cwd: str = r"C:\Repo",
    title: str = "Repo",
    child_args: list[str] | None = None,
) -> Path:
    path = root / "wizard_sidecars" / "managed_terminals" / f"{session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "session_id": session_id,
        "provider": provider,
        "child_args": child_args or [],
        "cwd": cwd,
        "window_title": title,
        "hwnd": 123,
        "process_pid": 456,
        "updated_at": 1_777_000_000,
        "state": "attached",
        "semantic_state": "codex_ready",
        "last_text_preview": "Codex session ready",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _write_claude_session(root: Path, *, session_id: str, cwd: str, user: str) -> Path:
    path = root / "projects" / "C--Repo" / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-04-26T12:00:00Z", "sessionId": session_id, "content": user},
        {
            "type": "user",
            "timestamp": "2026-04-26T12:00:01Z",
            "cwd": cwd,
            "sessionId": session_id,
            "message": {"role": "user", "content": user},
        },
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


def test_discover_and_score_by_text_and_project(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    _write_codex_session(
        codex_home,
        session_id="aaa",
        cwd=r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus",
        user="please work",
        assistant="Current repo changes from this pass remain uncommitted.",
    )
    _write_codex_session(
        codex_home,
        session_id="bbb",
        cwd=r"C:\Users\Oleh\Documents\GitHub\Other",
        user="different",
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    rows = session_handoff.score_candidates(
        session_handoff.discover_all(include_windows=False),
        provider="codex",
        project="Wizard_Erasmus",
        match_text="Current repo changes",
    )

    assert [row.session_id for row in rows] == ["aaa"]
    assert rows[0].score >= 750
    assert "text match" in rows[0].reason
    assert "project match" in rows[0].reason


def test_managed_sidecar_is_independently_discoverable(tmp_path, monkeypatch):
    home = tmp_path / ".codex"
    _write_managed(home, session_id="codex-1", cwd=r"C:\Repo\SlavaTask", title="SlavaTask")
    monkeypatch.setenv("CODEX_HOME", str(home))

    rows = session_handoff.score_candidates(
        session_handoff.discover_all(include_windows=False),
        managed_session_id="codex-1",
    )

    assert len(rows) == 1
    assert rows[0].managed_session_id == "codex-1"
    assert rows[0].hwnd == 123


def test_managed_sidecar_exposes_real_resume_target_from_child_args(tmp_path, monkeypatch):
    home = tmp_path / ".codex"
    _write_managed(
        home,
        session_id="codex-managed-1",
        cwd=r"C:\Repo\SlavaTask",
        title="SlavaTask",
        child_args=["--ask-for-approval", "never", "resume", "019d-real-session"],
    )
    monkeypatch.setenv("CODEX_HOME", str(home))

    rows = session_handoff.score_candidates(
        session_handoff.discover_all(include_windows=False),
        managed_session_id="codex-managed-1",
    )

    assert len(rows) == 1
    assert rows[0].managed_session_id == "codex-managed-1"
    assert rows[0].session_id == "019d-real-session"


def test_claude_history_is_independently_discoverable(tmp_path, monkeypatch):
    claude_home = tmp_path / ".claude"
    _write_claude_session(claude_home, session_id="claude-abc", cwd=r"C:\Repo\ClaudeProject", user="continue the report")
    monkeypatch.setenv("CLAUDE_HOME", str(claude_home))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))

    rows = session_handoff.score_candidates(
        session_handoff.discover_all(include_windows=False),
        provider="claude",
        project="ClaudeProject",
        title="continue",
    )

    assert len(rows) == 1
    assert rows[0].provider == "claude"
    assert rows[0].session_id == "claude-abc"


def test_non_interactive_codex_history_is_excluded_by_default(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    path = _write_codex_session(codex_home, session_id="exec-id", cwd=r"C:\Repo", user="exec task")
    lines = path.read_text(encoding="utf-8").splitlines()
    meta = json.loads(lines[0])
    meta["payload"]["source"] = "exec"
    lines[0] = json.dumps(meta)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / ".claude"))

    default_rows = session_handoff.score_candidates(session_handoff.discover_all(include_windows=False), project="Repo")
    explicit_rows = session_handoff.score_candidates(
        session_handoff.discover_all(include_windows=False),
        project="Repo",
        include_non_interactive=True,
    )

    assert default_rows == []
    assert [row.session_id for row in explicit_rows] == ["exec-id"]


def test_assistant_text_match_outranks_user_quote(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    _write_codex_session(
        codex_home,
        session_id="old-answer",
        cwd=r"C:\Repo",
        user="work",
        assistant="Current repo changes from this pass remain uncommitted.",
    )
    _write_codex_session(
        codex_home,
        session_id="new-quote",
        cwd=r"C:\Repo",
        user="please find text: Current repo changes from this pass remain uncommitted.",
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / ".claude"))

    rows = session_handoff.score_candidates(
        session_handoff.discover_all(include_windows=False),
        provider="codex",
        match_text="Current repo changes from this pass remain uncommitted",
    )

    assert [row.session_id for row in rows] == ["old-answer", "new-quote"]
    assert "assistant text match" in rows[0].reason


def test_current_codex_thread_can_be_excluded(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    _write_codex_session(codex_home, session_id="current", cwd=r"C:\Repo", user="current task")
    _write_codex_session(codex_home, session_id="older", cwd=r"C:\Repo", user="older task")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / ".claude"))
    monkeypatch.setenv("CODEX_THREAD_ID", "current")

    rows = session_handoff.score_candidates(
        session_handoff.discover_all(include_windows=False),
        project="Repo",
        exclude_session_ids={session_handoff.os.environ["CODEX_THREAD_ID"]},
    )

    assert [row.session_id for row in rows] == ["older"]


def test_build_resume_loop_command():
    candidate = session_handoff.SessionCandidate(provider="codex", score=1, session_id="019d-test", cwd=r"C:\Repo")

    command = session_handoff.build_resume_command(candidate, loop=True, period=60, max_seconds=3600)

    assert command == ["codex", "resume", "019d-test", "loop", "--period", "60", "--max-seconds", "3600"]


def test_build_resume_loop_command_uses_wrapper_default_period():
    candidate = session_handoff.SessionCandidate(provider="codex", score=1, session_id="019d-test", cwd=r"C:\Repo")

    command = session_handoff.build_resume_command(candidate, loop=True)

    assert command == ["codex", "resume", "019d-test", "loop"]


def test_build_claude_resume_loop_command_preserves_loop_options():
    candidate = session_handoff.SessionCandidate(provider="claude", score=1, session_id="claude-old", cwd=r"C:\Repo")

    command = session_handoff.build_resume_command(candidate, loop=True, period=60, max_seconds=3600)

    assert command == ["claude", "resume", "claude-old", "loop", "--period", "60", "--max-seconds", "3600"]


def test_build_attach_loop_command_targets_existing_console_without_focus():
    command = session_handoff.build_attach_loop_command(
        session_id="claude-tab",
        hwnd=6623234,
        target_pid=22572,
        provider="claude",
        period=60,
    )

    assert command[:3] == [session_handoff.sys.executable, "-m", "ai_wrappers.self_loop_attach"]
    assert "--hwnd" in command and "6623234" in command
    assert "--target-pid" in command and "22572" in command
    assert "--target-provider" in command and "claude" in command
    assert "--blind-console" in command
    assert command[-3:] == ["--", "--period", "60"]


def test_launch_attach_loop_requires_process_pid_for_no_focus():
    payload = session_handoff.launch_attach_loop(
        session_id="claude-tab",
        hwnd=6623234,
        target_pid=0,
        provider="claude",
        period=None,
        max_seconds=0.0,
        dry_run=True,
    )

    assert payload["status"] == "error"
    assert "--process-pid" in payload["msg"]


def test_cli_attach_loop_dry_run_does_not_require_discovery(capsys):
    rc = session_handoff.main([
        "attach-loop",
        "--provider",
        "claude",
        "--session-id",
        "claude-tab",
        "--hwnd",
        "6623234",
        "--process-pid",
        "22572",
        "--dry-run",
        "--json",
    ])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "dry_run"
    assert payload["target_pid"] == 22572


def test_build_resume_loop_command_rejects_managed_sidecar_without_resume_target():
    candidate = session_handoff.SessionCandidate(
        provider="codex",
        score=1,
        managed_session_id="codex-managed-1",
        cwd=r"C:\Repo",
    )

    with pytest.raises(ValueError, match="managed sidecar id is not resumable"):
        session_handoff.build_resume_command(candidate, loop=True)


def test_windows_terminal_launch_command_preserves_argv_boundaries(monkeypatch):
    launcher = r"C:\Tools\pwsh.exe"
    monkeypatch.setenv("WIZARD_PWSH_EXE", launcher)
    command = session_handoff._windows_terminal_command(
        ["codex", "resume", "019d-test", "loop"],
        r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus",
        keep_open=False,
    )

    assert command[:6] == ["wt.exe", "-w", session_handoff.DEFAULT_VISIBLE_TERMINAL_WINDOW, "new-tab", "-d", r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus"]
    assert command[6:] == [launcher, "-Command", "& codex resume 019d-test loop; exit 0"]


def test_windows_terminal_launch_command_can_keep_non_loop_tabs_open(monkeypatch):
    launcher = r"C:\Tools\pwsh.exe"
    monkeypatch.setenv("WIZARD_PWSH_EXE", launcher)
    command = session_handoff._windows_terminal_command(["codex", "resume", "019d-test"], r"C:\Repo")

    assert command[6:] == [launcher, "-NoExit", "-Command", "codex resume 019d-test"]


def test_windows_new_console_launch_uses_custom_pwsh_not_stock_powershell(monkeypatch):
    launcher = r"C:\Tools\pwsh.exe"
    monkeypatch.setenv("WIZARD_PWSH_EXE", launcher)

    command = session_handoff._windows_new_console_command(["codex", "resume", "019d-test"])

    assert command == [launcher, "-NoExit", "-Command", "codex resume 019d-test"]
    assert "powershell.exe" not in command


def test_legacy_wizard_pwsh_cmd_launcher_resolves_to_sibling_exe(monkeypatch, tmp_path):
    launcher = tmp_path / "wizard-pwsh.cmd"
    pwsh = tmp_path / "pwsh.exe"
    launcher.write_text("@echo off\n", encoding="utf-8")
    pwsh.write_text("", encoding="utf-8")
    monkeypatch.delenv("WIZARD_PWSH_EXE", raising=False)
    monkeypatch.setenv("WIZARD_PWSH_LAUNCHER", str(launcher))

    assert session_handoff._default_wizard_pwsh_exe() == str(pwsh)


def test_windows_terminal_launch_command_allows_named_tab_window():
    command = session_handoff._windows_terminal_command(
        ["codex", "resume", "019d-test", "loop"],
        r"C:\Repo",
        window_name="LoopTabs",
    )

    assert command[:3] == ["wt.exe", "-w", "LoopTabs"]


def test_exact_session_id_uses_fast_discovery(monkeypatch):
    args = session_handoff.build_parser().parse_args(["resume-loop", "--session-id", "aaa", "--dry-run", "--first"])
    expected = [session_handoff.SessionCandidate(provider="codex", score=0, session_id="aaa", cwd=r"C:\Repo")]

    monkeypatch.setattr(session_handoff, "_discover_codex_session_id", lambda session_id: expected)
    monkeypatch.setattr(session_handoff, "_discover_claude_session_id", lambda session_id: [])
    monkeypatch.setattr(
        session_handoff,
        "discover_all",
        lambda include_windows=True: pytest.fail("broad discovery should not run for exact session id"),
    )

    rows = session_handoff.discover_for_selectors(args)

    assert rows == expected


def test_close_original_refuses_without_confirmation():
    candidate = session_handoff.SessionCandidate(provider="codex", score=1, session_id="x", hwnd=123)

    result = session_handoff.close_original(candidate, confirm=False)

    assert result["status"] == "refused"
    assert "--confirm-close-original" in result["msg"]


def test_guarded_close_tab_refuses_managed_loop(monkeypatch):
    monkeypatch.setattr(session_handoff, "_managed_by_hwnd", lambda: {123: {"session_id": "loop-1"}})
    monkeypatch.setattr(session_handoff, "_window_text", lambda hwnd: "target text")

    result = session_handoff.guarded_close_tab(
        hwnd=123,
        require_text=["target text"],
        confirm=True,
    )

    assert result["status"] == "refused"
    assert "managed loop" in result["msg"]


def test_guarded_close_tab_dry_run_requires_text(monkeypatch):
    monkeypatch.setattr(session_handoff, "_managed_by_hwnd", lambda: {})
    monkeypatch.setattr(session_handoff, "_window_text", lambda hwnd: "old Wizard transcript")

    result = session_handoff.guarded_close_tab(
        hwnd=123,
        require_text=["missing"],
        dry_run=True,
        confirm=True,
    )

    assert result["status"] == "refused"
    assert result["missing_required_text"] == ["missing"]


def test_guarded_close_tab_dry_run_allows_exact_unmanaged_match(monkeypatch):
    monkeypatch.setattr(session_handoff, "_managed_by_hwnd", lambda: {})
    monkeypatch.setattr(session_handoff, "_window_text", lambda hwnd: "old Wizard transcript")

    result = session_handoff.guarded_close_tab(
        hwnd=123,
        require_text=["Wizard transcript"],
        dry_run=True,
        confirm=True,
    )

    assert result["status"] == "dry_run"
    assert result["missing_required_text"] == []


def test_guarded_close_tab_errors_when_required_text_remains(monkeypatch):
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(session_handoff, "_managed_by_hwnd", lambda: {})
    monkeypatch.setattr(session_handoff, "_window_text", lambda hwnd: "old Wizard transcript")
    monkeypatch.setattr(session_handoff, "_window_exists", lambda hwnd: True)

    def fake_run(args, *, timeout=10.0):
        calls.append(tuple(args))
        return {"status": "ok"}

    monkeypatch.setattr(session_handoff, "_run_json_command", fake_run)

    result = session_handoff.guarded_close_tab(
        hwnd=123,
        require_text=["Wizard transcript"],
        confirm=True,
    )

    assert result["status"] == "error"
    assert result["required_text_still_visible"] == ["Wizard transcript"]
    assert "do not fall back" in result["msg"]
    assert any("send_keys" in call for call in calls)


def test_guarded_close_tab_uses_ctrl_d_for_exited_terminal_hint(monkeypatch):
    calls: list[tuple[str, ...]] = []
    closed = {"value": False}
    exited_text = "old Wizard transcript [process exited with code 1] You can now close this terminal with Ctrl+D"
    monkeypatch.setattr(session_handoff, "_managed_by_hwnd", lambda: {})
    monkeypatch.setattr(session_handoff.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(session_handoff, "_window_text", lambda hwnd: "" if closed["value"] else exited_text)
    monkeypatch.setattr(session_handoff, "_window_exists", lambda hwnd: not closed["value"])

    def fake_run(args, *, timeout=10.0):
        calls.append(tuple(args))
        if args[-1] == "^d":
            closed["value"] = True
        return {"status": "ok"}

    monkeypatch.setattr(session_handoff, "_run_json_command", fake_run)

    result = session_handoff.guarded_close_tab(
        hwnd=123,
        require_text=["Wizard transcript"],
        confirm=True,
    )

    assert result["status"] == "ok"
    assert result["required_text_still_visible"] == []
    assert result["exists_after"] is False
    assert [call[-1] for call in calls if "send_keys" in call] == ["^+w", "^d"]


def test_guarded_close_tab_uses_selected_tab_close_after_exited_shortcuts(monkeypatch):
    calls: list[tuple[str, ...]] = []
    closed = {"value": False}
    exited_text = "old Wizard transcript [process exited with code 1] You can now close this terminal with Ctrl+D"
    monkeypatch.setattr(session_handoff, "_managed_by_hwnd", lambda: {})
    monkeypatch.setattr(session_handoff.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(session_handoff, "_window_text", lambda hwnd: "" if closed["value"] else exited_text)
    monkeypatch.setattr(session_handoff, "_window_exists", lambda hwnd: not closed["value"])

    def fake_run(args, *, timeout=10.0):
        calls.append(tuple(args))
        return {"status": "ok"}

    def fake_uia_close(hwnd):
        closed["value"] = True
        return {"status": "ok", "method": "uia_selected_tab_close"}

    monkeypatch.setattr(session_handoff, "_run_json_command", fake_run)
    monkeypatch.setattr(session_handoff, "_click_selected_terminal_tab_close", fake_uia_close)

    result = session_handoff.guarded_close_tab(
        hwnd=123,
        require_text=["Wizard transcript"],
        confirm=True,
    )

    assert result["status"] == "ok"
    assert result["uia_close_result"]["method"] == "uia_selected_tab_close"
    assert result["required_text_still_visible"] == []
    assert [call[-1] for call in calls if "send_keys" in call] == ["^+w", "^d"]


def test_cli_discover_json_without_windows(tmp_path, monkeypatch, capsys):
    codex_home = tmp_path / ".codex"
    _write_codex_session(
        codex_home,
        session_id="aaa",
        cwd=r"C:\Users\Oleh\Documents\GitHub\Serial_to_Google_Doc_topdown",
        user="Serial task",
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    rc = session_handoff.main(["discover", "--project", "Serial_to_Google_Doc_topdown", "--no-windows", "--json"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    assert payload["candidates"][0]["session_id"] == "aaa"


def test_terminal_inventory_joins_windows_managed_and_processes(monkeypatch, tmp_path):
    codex_home = tmp_path / ".codex"
    _write_managed(
        codex_home,
        session_id="codex-managed-1",
        provider="codex",
        cwd=r"C:\Repo",
        title="Codex Loop X",
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    def fake_run(cmd, timeout=10):
        text = " ".join(str(part) for part in cmd)
        if "dab.py" in text:
            return {
                "status": "ok",
                "windows": [{"hwnd": 123, "title": "Codex Loop X", "rect": {"left": 1}}],
            }
        return [
            {
                "ProcessId": 456,
                "ParentProcessId": 1,
                "Name": "pwsh.exe",
                "CommandLine": "pwsh codex",
                "CreationDate": "now",
            }
        ]

    monkeypatch.setattr(session_handoff, "_run_json_command", fake_run)

    payload = session_handoff.terminal_inventory()

    assert payload["status"] == "ok"
    assert payload["windows"][0]["hwnd"] == 123
    assert payload["windows"][0]["process_live"] is True
    assert payload["managed_sessions"][0]["managed_session_id"] == "codex-managed-1"
    assert payload["managed_sessions"][0]["process_live"] is True


def test_terminal_inventory_includes_native_powershell_sessions(monkeypatch, tmp_path):
    native_root = tmp_path / "pwsh-sessions"
    native_root.mkdir()
    (native_root / "456.json").write_text(
        json.dumps(
            {
                "provider": "powershell",
                "pid": 456,
                "pipe": "wizard-pwsh-456",
                "protocol": 1,
                "cwd": r"C:\Repo",
                "executable": r"C:\PowerShell\pwsh.exe",
                "startedAt": "2026-04-27T01:00:00Z",
                "updatedAt": "2026-04-27T01:01:00Z",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("WIZARD_PWSH_SESSION_ROOT", str(native_root))

    def fake_run(cmd, timeout=10):
        text = " ".join(str(part) for part in cmd)
        if "dab.py" in text:
            return {
                "status": "ok",
                "windows": [{"hwnd": 123, "title": "Wizard PowerShell", "rect": {"left": 1}}],
            }
        return [
            {
                "ProcessId": 456,
                "ParentProcessId": 1,
                "Name": "pwsh.exe",
                "CommandLine": r"C:\PowerShell\pwsh.exe",
                "CreationDate": "now",
            }
        ]

    monkeypatch.setattr(session_handoff, "_run_json_command", fake_run)

    payload = session_handoff.terminal_inventory()

    assert payload["status"] == "ok"
    assert payload["native_powershell_sessions"][0]["pipe"] == "wizard-pwsh-456"
    assert payload["native_powershell_sessions"][0]["process_live"] is True
    assert payload["processes"][0]["process_pid"] == 456


def test_terminal_inventory_reports_native_control_from_child_pwsh(monkeypatch, tmp_path):
    codex_home = tmp_path / ".codex"
    _write_managed(
        codex_home,
        session_id="codex-managed-1",
        provider="codex",
        cwd=r"C:\Repo",
        title="Codex Loop X",
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    native_root = tmp_path / "pwsh-sessions"
    native_root.mkdir()
    (native_root / "789.json").write_text(
        json.dumps(
            {
                "provider": "powershell",
                "pid": 789,
                "pipe": "wizard-pwsh-789",
                "protocol": 1,
                "cwd": r"C:\Repo",
                "executable": r"C:\PowerShell\pwsh.exe",
                "startedAt": "2026-04-27T01:00:00Z",
                "updatedAt": "2026-04-27T01:01:00Z",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("WIZARD_PWSH_SESSION_ROOT", str(native_root))

    def fake_run(cmd, timeout=10):
        text = " ".join(str(part) for part in cmd)
        if "dab.py" in text:
            return {
                "status": "ok",
                "windows": [{"hwnd": 123, "title": "Codex Loop X", "rect": {"left": 1}}],
            }
        return [
            {
                "ProcessId": 456,
                "ParentProcessId": 1,
                "Name": "conhost.exe",
                "CommandLine": "conhost pwsh codex",
                "CreationDate": "now",
            },
            {
                "ProcessId": 789,
                "ParentProcessId": 456,
                "Name": "pwsh.exe",
                "CommandLine": r"C:\PowerShell\pwsh.exe codex",
                "CreationDate": "now",
            },
        ]

    monkeypatch.setattr(session_handoff, "_run_json_command", fake_run)

    payload = session_handoff.terminal_inventory()

    assert payload["windows"][0]["native_control"] is True
    assert payload["windows"][0]["native_pipe"] == "wizard-pwsh-789"


def test_cli_resume_loop_dry_run_selects_first(tmp_path, monkeypatch, capsys):
    codex_home = tmp_path / ".codex"
    _write_codex_session(codex_home, session_id="aaa", cwd=r"C:\Repo", user="Task A")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    rc = session_handoff.main(
        [
            "resume-loop",
            "--session-id",
            "aaa",
            "--no-windows",
            "--first",
            "--dry-run",
            "--period",
            "30",
            "--json",
        ]
    )

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "dry_run"
    assert payload["command"] == ["codex", "resume", "aaa", "loop", "--period", "30"]


def test_cli_resume_loop_dry_run_omits_period_by_default(tmp_path, monkeypatch, capsys):
    codex_home = tmp_path / ".codex"
    _write_codex_session(codex_home, session_id="aaa", cwd=r"C:\Repo", user="Task A")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    rc = session_handoff.main(["resume-loop", "--session-id", "aaa", "--first", "--dry-run", "--json"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "dry_run"
    assert payload["command"] == ["codex", "resume", "aaa", "loop"]


def test_cli_resume_loop_dry_run_managed_sidecar_uses_real_resume_target(tmp_path, monkeypatch, capsys):
    codex_home = tmp_path / ".codex"
    _write_managed(
        codex_home,
        session_id="codex-managed-1",
        cwd=r"C:\Repo",
        child_args=["--sandbox", "danger-full-access", "resume", "019d-real-session"],
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    rc = session_handoff.main(
        [
            "resume-loop",
            "--managed-session-id",
            "codex-managed-1",
            "--first",
            "--dry-run",
            "--json",
        ]
    )

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "dry_run"
    assert payload["command"] == ["codex", "resume", "019d-real-session", "loop"]


def test_pwsh_control_write_routes_enter_token_as_key(monkeypatch):
    calls = []

    class FakeClient:
        def __init__(self, *, pipe_name, connect_timeout_ms):
            calls.append(("init", pipe_name, connect_timeout_ms))

        def write(self, text, submit=False):
            calls.append(("write", text, submit))
            return {"status": "ok", "written": 1}

    monkeypatch.setitem(
        sys.modules,
        "ai_wrappers.wizard_pwsh_client",
        type(
            "FakePwshModule",
            (),
            {
                "WizardPwshClient": FakeClient,
                "WizardPwshError": RuntimeError,
                "list_sessions": lambda: [],
            },
        )(),
    )

    payload = session_handoff.powershell_control(pipe="wizard-loop-test", op="write", text="{ENTER}")

    assert payload["status"] == "ok"
    assert calls[-1] == ("write", "", True)


@pytest.mark.parametrize("literal", ["enter", "down", "^u"])
def test_pwsh_control_write_keeps_key_aliases_literal(monkeypatch, literal):
    calls = []

    class FakeClient:
        def __init__(self, *, pipe_name, connect_timeout_ms):
            pass

        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok", "written": len(text)}

    monkeypatch.setitem(
        sys.modules,
        "ai_wrappers.wizard_pwsh_client",
        type(
            "FakePwshModule",
            (),
            {
                "WizardPwshClient": FakeClient,
                "WizardPwshError": RuntimeError,
                "list_sessions": lambda: [],
            },
        )(),
    )

    payload = session_handoff.powershell_control(
        pipe="wizard-loop-test",
        op="write",
        text=literal,
    )

    assert payload["status"] == "ok"
    assert calls == [(literal, True)]


def test_pwsh_control_keys_maps_ctrl_u(monkeypatch):
    calls = []

    class FakeClient:
        def __init__(self, *, pipe_name, connect_timeout_ms):
            pass

        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok", "written": 1}

    monkeypatch.setitem(
        sys.modules,
        "ai_wrappers.wizard_pwsh_client",
        type(
            "FakePwshModule",
            (),
            {
                "WizardPwshClient": FakeClient,
                "WizardPwshError": RuntimeError,
                "list_sessions": lambda: [],
            },
        )(),
    )

    payload = session_handoff.powershell_control(pipe="wizard-loop-test", op="keys", text="^u")

    assert payload["status"] == "ok"
    assert calls == [("\x15", False)]


def test_cli_pwsh_control_write_keeps_enter_literal(monkeypatch, capsys):
    calls = []

    class FakeClient:
        def __init__(self, *, pipe_name, connect_timeout_ms):
            pass

        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok", "written": len(text)}

    monkeypatch.setitem(
        sys.modules,
        "ai_wrappers.wizard_pwsh_client",
        type(
            "FakePwshModule",
            (),
            {
                "WizardPwshClient": FakeClient,
                "WizardPwshError": RuntimeError,
                "list_sessions": lambda: [],
            },
        )(),
    )

    rc = session_handoff.main([
        "pwsh-control",
        "--pipe",
        "wizard-loop-test",
        "--op",
        "write",
        "--text",
        "enter",
        "--json",
    ])

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ok"
    assert calls == [("enter", True)]


def test_cli_pwsh_control_keys_accepts_alias(monkeypatch, capsys):
    calls = []

    class FakeClient:
        def __init__(self, *, pipe_name, connect_timeout_ms):
            pass

        def write(self, text, submit=False):
            calls.append((text, submit))
            return {"status": "ok", "written": len(text)}

    monkeypatch.setitem(
        sys.modules,
        "ai_wrappers.wizard_pwsh_client",
        type(
            "FakePwshModule",
            (),
            {
                "WizardPwshClient": FakeClient,
                "WizardPwshError": RuntimeError,
                "list_sessions": lambda: [],
            },
        )(),
    )

    rc = session_handoff.main([
        "pwsh-control",
        "--pipe",
        "wizard-loop-test",
        "--op",
        "keys",
        "--text",
        "down",
        "--json",
    ])

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ok"
    assert calls == [("\x1b[B", False)]
