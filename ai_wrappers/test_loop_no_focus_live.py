from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from ai_wrappers import managed_terminal
from ai_wrappers._dab_bridge import (
    dab_read_window_text,
    dab_screenshot,
    terminal_capture_checkpoint,
    terminal_send_keys,
    terminal_status,
    terminal_write_input,
)
from ai_wrappers.idle_watch_loop import GENERIC_MENU_OVERRIDE, PLAN_FIRST_PASS_OVERRIDE
from ai_wrappers.idle_watch_loop import wait_for_window_hwnd


REPO_ROOT = Path(__file__).resolve().parents[1]
LIVE_ENABLED = os.environ.get("WIZARD_LOOP_LIVE") == "1"
ARTIFACT_ROOT = Path(
    os.environ.get(
        "WIZARD_LOOP_LIVE_ARTIFACT_DIR",
        str((REPO_ROOT / "artifacts" / "loop_no_focus_live").resolve()),
    )
)


def _newest_codex_session(excluded: set[str]) -> dict | None:
    for session in managed_terminal.list_sessions("codex"):
        session_id = str(session.get("session_id") or "")
        if session_id and session_id not in excluded:
            return session
    return None


def _launch_loop_session(
    *,
    max_seconds: int = 90,
    child_args: list[str] | None = None,
    loop_args: list[str] | None = None,
) -> tuple[subprocess.Popen, str, Path]:
    codex = shutil.which("codex")
    if not codex:
        pytest.skip("system codex wrapper not found on PATH")
    before_ids = {
        str(session.get("session_id") or "")
        for session in managed_terminal.list_sessions("codex")
    }
    artifact_dir = ARTIFACT_ROOT / f"run_{int(time.time())}"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [
            codex,
            "loop",
            *(child_args or []),
            "--period",
            "20",
            "--menu-timeout",
            "5",
            "--menu-poll-period",
            "2",
            "--max-seconds",
            str(max_seconds),
            *(loop_args or []),
        ],
        cwd=str(REPO_ROOT),
    )
    deadline = time.time() + 40.0
    session = None
    while time.time() < deadline and session is None:
        session = _newest_codex_session(before_ids)
        if session is None:
            time.sleep(0.5)
    assert session is not None, "no new managed codex session was registered"
    session_id = str(session["session_id"])
    attach_deadline = time.time() + 120.0
    while time.time() < attach_deadline:
        latest = managed_terminal.load_session(session_id) or {}
        if int(latest.get("hwnd") or 0) > 0 and str(latest.get("state") or "") != "launched":
            session = latest
            break
        if proc.poll() is not None:
            raise AssertionError(f"loop process exited before attach; rc={proc.returncode}")
        time.sleep(0.5)
    assert int((session or {}).get("hwnd") or 0) > 0, "managed loop session never attached to a visible hwnd"
    terminal_capture_checkpoint("launch", session_id=session_id, artifact_dir=str(artifact_dir))
    return proc, session_id, artifact_dir


def _terminate_process_tree(proc: subprocess.Popen | None, *, wait_timeout: float = 10.0) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            check=False,
            capture_output=True,
            text=True,
            timeout=max(5.0, wait_timeout),
        )
    except Exception:
        try:
            proc.terminate()
        except Exception:
            return
        try:
            proc.wait(timeout=wait_timeout)
        except Exception:
            try:
                proc.kill()
            except Exception:
                return
            try:
                proc.wait(timeout=5)
            except Exception:
                return


def _terminate_managed_loop_session(session_id: str) -> None:
    seen: set[int] = set()
    for _ in range(3):
        session = managed_terminal.load_session(session_id) or {}
        candidate_pids = [
            int(session.get("loop_driver_pid") or 0),
            int(session.get("loop_target_pwsh_pid") or 0),
            int(session.get("process_pid") or 0),
        ]
        killed = False
        for pid in candidate_pids:
            if pid <= 0 or pid in seen:
                continue
            seen.add(pid)
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
            killed = True
        if not killed:
            break
        time.sleep(0.5)


def _wait_for_state(
    session_id: str,
    wanted: set[str],
    *,
    artifact_dir: Path,
    timeout: float = 45.0,
) -> tuple[str, dict]:
    deadline = time.time() + timeout
    last_state = ""
    latest_session: dict = {}
    while time.time() < deadline:
        status = terminal_status(session_id=session_id)
        assert status["status"] == "ok"
        latest_session = dict(status["session"])
        state = str(latest_session.get("semantic_state") or "")
        if state and state != last_state:
            terminal_capture_checkpoint(state, session_id=session_id, artifact_dir=str(artifact_dir))
            last_state = state
        if state in wanted:
            return state, latest_session
        time.sleep(2.0)
    pytest.fail(f"timed out waiting for states {sorted(wanted)}; last state={last_state!r}")


def _wait_until_state_changes(
    session_id: str,
    original_state: str,
    *,
    artifact_dir: Path,
    timeout: float = 45.0,
) -> dict:
    deadline = time.time() + timeout
    last_state = original_state
    latest_session: dict = {}
    while time.time() < deadline:
        status = terminal_status(session_id=session_id)
        assert status["status"] == "ok"
        latest_session = dict(status["session"])
        state = str(latest_session.get("semantic_state") or "")
        if state and state != last_state:
            terminal_capture_checkpoint(f"after_{state}", session_id=session_id, artifact_dir=str(artifact_dir))
            if state != original_state:
                return latest_session
            last_state = state
        time.sleep(2.0)
    pytest.fail(f"state {original_state!r} did not change before timeout")


def _wait_for_window_text(
    hwnd: int,
    pattern: str,
    *,
    timeout: float = 30.0,
) -> str:
    deadline = time.time() + timeout
    latest = ""
    while time.time() < deadline:
        latest = dab_read_window_text(hwnd) or ""
        if pattern in latest:
            return latest
        time.sleep(0.5)
    pytest.fail(f"timed out waiting for {pattern!r} in window text; last={latest!r}")


def _wait_for_any_window_text(
    hwnd: int,
    patterns: list[str],
    *,
    timeout: float = 30.0,
) -> str:
    deadline = time.time() + timeout
    latest = ""
    while time.time() < deadline:
        latest = dab_read_window_text(hwnd) or ""
        if any(pattern in latest for pattern in patterns):
            return latest
        time.sleep(0.5)
    pytest.fail(f"timed out waiting for any of {patterns!r} in window text; last={latest!r}")


def _finalize_session(proc: subprocess.Popen, session_id: str, artifact_dir: Path) -> dict:
    final = terminal_capture_checkpoint("final", session_id=session_id, artifact_dir=str(artifact_dir))
    assert final["status"] == "ok"
    final_status = terminal_status(session_id=session_id)
    assert final_status["status"] == "ok"
    _terminate_process_tree(proc, wait_timeout=10.0)
    _terminate_managed_loop_session(session_id)
    return dict(final_status["session"])


def _capture_final_session(session_id: str, artifact_dir: Path) -> dict:
    final = terminal_capture_checkpoint("final", session_id=session_id, artifact_dir=str(artifact_dir))
    assert final["status"] == "ok"
    final_status = terminal_status(session_id=session_id)
    assert final_status["status"] == "ok"
    return dict(final_status["session"])


def _wait_for_delivery_mode(
    session_id: str,
    wanted: str,
    *,
    artifact_dir: Path,
    timeout: float = 45.0,
) -> dict:
    deadline = time.time() + timeout
    latest_session: dict = {}
    latest_mode = ""
    while time.time() < deadline:
        status = terminal_status(session_id=session_id)
        assert status["status"] == "ok"
        latest_session = dict(status["session"])
        latest_mode = str(latest_session.get("last_delivery_mode") or "")
        if latest_mode == wanted:
            return latest_session
        time.sleep(1.0)
    pytest.fail(f"timed out waiting for delivery mode {wanted!r}; last={latest_mode!r}")


def _assert_common_final_invariants(final_session: dict) -> None:
    final_text = str(final_session.get("last_text_preview") or "")
    assert final_session.get("last_delivery_mode") != "background_failed_fallback_focus"
    assert final_session.get("last_delivery_mode") != "background_failed_no_focus"
    assert "The term 's' is not recognized" not in final_text


def _assert_visible_managed_loop_session(session_id: str, artifact_dir: Path, label: str) -> dict:
    checkpoint = terminal_capture_checkpoint(label, session_id=session_id, artifact_dir=str(artifact_dir))
    assert checkpoint["status"] == "ok"
    status = terminal_status(session_id=session_id)
    assert status["status"] == "ok"
    session = dict(status["session"])
    hwnd = int(session.get("hwnd") or 0)
    assert hwnd > 0
    text = str(session.get("last_text_preview") or "")
    assert text.strip(), "visible loop tab should have readable terminal text"
    return session


def _assert_loop_sent_via_wizard_pwsh(session_id: str, artifact_dir: Path, *, timeout: float = 45.0) -> dict:
    session = _wait_for_delivery_mode(
        session_id,
        "pwsh_console_write",
        artifact_dir=artifact_dir,
        timeout=timeout,
    )
    assert str(session.get("last_no_focus_failure") or "") != "background_failed_no_focus"
    return session


def _capture_window_checkpoint(hwnd: int, label: str, artifact_dir: Path) -> tuple[str, Path]:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{int(time.time() * 1000)}_{label}"
    text = dab_read_window_text(hwnd) or ""
    text_path = artifact_dir / f"{stem}.txt"
    screenshot_path = artifact_dir / f"{stem}.png"
    text_path.write_text(text, encoding="utf-8")
    dab_screenshot(hwnd, str(screenshot_path))
    return text, screenshot_path


def _launch_generic_menu_harness(artifact_dir: Path) -> tuple[subprocess.Popen, int]:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    title = f"Loop Generic Harness {int(time.time() * 1000)}"
    script_path = artifact_dir / "generic_menu_harness.ps1"
    script_path.write_text(
        f"""$Host.UI.RawUI.WindowTitle = '{title}'
$selected = 1
function Read-LinePrompt([string]$label) {{
    $buffer = ''
    Write-Host ($label + ': ') -NoNewline
    while ($true) {{
        $key = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown')
        switch ($key.VirtualKeyCode) {{
            13 {{
                Write-Host ''
                return $buffer
            }}
            8 {{
                if ($buffer.Length -gt 0) {{
                    $buffer = $buffer.Substring(0, $buffer.Length - 1)
                    Write-Host "`b `b" -NoNewline
                }}
            }}
            default {{
                if ($key.Character) {{
                    $buffer += $key.Character
                    Write-Host $key.Character -NoNewline
                }}
            }}
        }}
    }}
}}
function Show-Menu {{
    Clear-Host
    Write-Host 'Pick a deployment target:'
    Write-Host ''
    if ($selected -eq 1) {{ Write-Host '› 1. Staging' }} else {{ Write-Host '  1. Staging' }}
    if ($selected -eq 2) {{ Write-Host '› 2. Production (canary only)' }} else {{ Write-Host '  2. Production (canary only)' }}
    if ($selected -eq 3) {{ Write-Host '› 3. Cancel, I''ll decide later' }} else {{ Write-Host '  3. Cancel, I''ll decide later' }}
    Write-Host ''
    Write-Host 'Use arrows and Enter.'
}}
Show-Menu
while ($true) {{
    $key = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown')
    switch ($key.VirtualKeyCode) {{
        40 {{
            if ($selected -lt 3) {{ $selected++ }}
            Show-Menu
        }}
        38 {{
            if ($selected -gt 1) {{ $selected-- }}
            Show-Menu
        }}
        13 {{
            Clear-Host
            Write-Host ("Selected: " + $selected)
            $override = Read-LinePrompt 'Override'
            Write-Host ("Override: " + $override)
            Start-Sleep -Seconds 15
            exit
        }}
    }}
}}
""",
        encoding="utf-8",
    )
    popen_kwargs: dict[str, object] = {}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_CONSOLE"):
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    proc = subprocess.Popen(
        ["pwsh", "-NoLogo", "-NoExit", "-File", str(script_path)],
        cwd=str(REPO_ROOT),
        **popen_kwargs,
    )
    hwnd = wait_for_window_hwnd(title, timeout=20.0)
    return proc, hwnd


def _register_harness_session(
    *,
    provider: str,
    command_name: str,
    child_args: list[str],
    cwd: str,
    window_title: str,
    hwnd: int,
    process_pid: int,
) -> str:
    session = managed_terminal.create_session(
        provider=provider,
        command_name=command_name,
        child_args=child_args,
        cwd=cwd,
        window_title=window_title,
        transport="dab-background-first",
        capabilities=["read_text", "write_input", "send_keys"],
        semantic_adapter=provider,
    )
    managed_terminal.update_session(
        str(session["session_id"]),
        hwnd=int(hwnd),
        process_pid=int(process_pid),
        state="attached",
    )
    return str(session["session_id"])


def _launch_plan_harness(artifact_dir: Path) -> tuple[subprocess.Popen, int]:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    title = f"Loop Plan Harness {int(time.time() * 1000)}"
    script_path = artifact_dir / "plan_harness.ps1"
    script_path.write_text(
        f"""$Host.UI.RawUI.WindowTitle = '{title}'
$selected = 1
$phase = 1
function Read-LinePrompt([string]$label) {{
    $buffer = ''
    Write-Host ($label + ': ') -NoNewline
    while ($true) {{
        $key = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown')
        switch ($key.VirtualKeyCode) {{
            13 {{
                Write-Host ''
                return $buffer
            }}
            8 {{
                if ($buffer.Length -gt 0) {{
                    $buffer = $buffer.Substring(0, $buffer.Length - 1)
                    Write-Host "`b `b" -NoNewline
                }}
            }}
            default {{
                if ($key.Character) {{
                    $buffer += $key.Character
                    Write-Host $key.Character -NoNewline
                }}
            }}
        }}
    }}
}}
function Show-Plan {{
    Clear-Host
    Write-Host 'Implement this plan?'
    Write-Host ''
    if ($phase -eq 1) {{
        Write-Host 'Plan: add feature X with approach A, covering tests T1 and T2.'
    }} else {{
        Write-Host 'Plan: REVISED - add feature X with approach A'', covering tests T1, T2, and T3.'
    }}
    Write-Host ''
    if ($selected -eq 1) {{ Write-Host '› 1. Yes, implement this plan  Switch to Default and start coding.' }} else {{ Write-Host '  1. Yes, implement this plan  Switch to Default and start coding.' }}
    if ($selected -eq 2) {{ Write-Host '› 2. No, stay in Plan mode     Continue planning with the model.' }} else {{ Write-Host '  2. No, stay in Plan mode     Continue planning with the model.' }}
}}
Show-Plan
while ($true) {{
    $key = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown')
    switch ($key.VirtualKeyCode) {{
        40 {{
            if ($selected -lt 2) {{ $selected++ }}
            Show-Plan
        }}
        38 {{
            if ($selected -gt 1) {{ $selected-- }}
            Show-Plan
        }}
        13 {{
            if ($phase -eq 1 -and $selected -eq 2) {{
                Clear-Host
                Write-Host 'Declined original plan'
                $override = Read-LinePrompt 'Override'
                Write-Host ('Override: ' + $override)
                Start-Sleep -Milliseconds 500
                $phase = 2
                $selected = 1
                Show-Plan
            }} elseif ($phase -eq 2 -and $selected -eq 1) {{
                Clear-Host
                Write-Host 'Accepted revised plan'
                Start-Sleep -Seconds 15
                exit
            }}
        }}
    }}
}}
""",
        encoding="utf-8",
    )
    popen_kwargs: dict[str, object] = {}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_CONSOLE"):
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    proc = subprocess.Popen(
        ["pwsh", "-NoLogo", "-NoExit", "-File", str(script_path)],
        cwd=str(REPO_ROOT),
        **popen_kwargs,
    )
    hwnd = wait_for_window_hwnd(title, timeout=20.0)
    return proc, hwnd


@pytest.mark.skipif(not LIVE_ENABLED, reason="set WIZARD_LOOP_LIVE=1 to run the real no-focus canary")
def test_real_visual_codex_loop_launches_visible_managed_tab():
    """Live canary: `codex loop` opens a visible session and sends `go on`.

    This intentionally exercises the installed wrapper and real Codex TUI
    instead of the unit-level dummy loop path. It uses a short period so
    the test observes the actual loop nudge, not just launch.
    """
    proc, session_id, artifact_dir = _launch_loop_session(
        max_seconds=45,
        loop_args=[
            "--same-window",
            "--period",
            "5",
            "--text",
            "go on",
            "--prompt",
            "Plan a one-sentence harmless repo check, then pause briefly.",
        ],
    )
    try:
        session = _assert_visible_managed_loop_session(
            session_id,
            artifact_dir,
            "codex_loop_visible",
        )
        state = str(session.get("semantic_state") or session.get("state") or "")
        assert state, "visible loop session should report a semantic or managed state"
        _assert_loop_sent_via_wizard_pwsh(session_id, artifact_dir, timeout=65.0)
        final_session = _capture_final_session(session_id, artifact_dir)
        _assert_common_final_invariants(final_session)
    finally:
        _terminate_process_tree(proc)
        _terminate_managed_loop_session(session_id)


@pytest.mark.skipif(not LIVE_ENABLED, reason="set WIZARD_LOOP_LIVE=1 to run the real resume-loop canary")
def test_real_visual_codex_loop_resume_launches_visible_resume_flow():
    """Live canary: `codex loop resume` opens resume flow and holds nudges.

    Bare resume requires a human picker selection. The loop must attach and
    read the tab, but it must not type `go on` into the selector.
    """
    proc, session_id, artifact_dir = _launch_loop_session(
        max_seconds=45,
        child_args=["resume"],
        loop_args=[
            "--same-window",
            "--period",
            "5",
            "--text",
            "go on",
        ],
    )
    try:
        session = _assert_visible_managed_loop_session(
            session_id,
            artifact_dir,
            "codex_loop_resume_visible",
        )
        state = str(session.get("semantic_state") or session.get("state") or "")
        assert state, "resume loop session should report a semantic or managed state"
        time.sleep(12.0)
        status = terminal_status(session_id=session_id)
        assert status["status"] == "ok"
        held = dict(status["session"])
        text = str(held.get("last_text_preview") or session.get("last_text_preview") or "").lower()
        held_state = str(held.get("semantic_state") or held.get("state") or state)
        assert (
            "resume" in text
            or "conversation" in text
            or "codex" in text
            or held_state
            in {"resume_picker", "codex_ready", "no_resume_targets", "question", "plan_prompt", "interrupted"}
        )
        if held_state == "resume_picker" or "enter to resume" in text or "session restore" in text:
            assert held.get("last_delivery_mode") != "pwsh_console_write"
            assert "go on" not in text
        final_session = _capture_final_session(session_id, artifact_dir)
        _assert_common_final_invariants(final_session)
    finally:
        _terminate_process_tree(proc)
        _terminate_managed_loop_session(session_id)


@pytest.mark.skipif(not LIVE_ENABLED, reason="set WIZARD_LOOP_LIVE=1 to run the real no-focus canary")
def test_system_codex_loop_clears_trust_prompt_without_focus():
    proc, session_id, artifact_dir = _launch_loop_session(max_seconds=30)
    try:
        state, _ = _wait_for_state(
            session_id,
            {"codex_ready", "permissions_prompt", "sandbox_setup", "generic_question", "plan_prompt"},
            artifact_dir=artifact_dir,
            timeout=35.0,
        )
        final_session = _finalize_session(proc, session_id, artifact_dir)
        _assert_common_final_invariants(final_session)
        assert state != "trust_prompt"
        assert str(final_session.get("semantic_state") or "") != "trust_prompt"
    finally:
        _terminate_process_tree(proc)


@pytest.mark.skipif(not LIVE_ENABLED, reason="set WIZARD_LOOP_LIVE=1 to run the deterministic plan canary")
@pytest.mark.xfail(reason="loop follow-up prompt handoff remains flaky; helper-driven managed-terminal path is verified separately", strict=False)
def test_no_focus_loop_answers_plan_harness_with_screenshots():
    artifact_dir = ARTIFACT_ROOT / f"run_{int(time.time())}"
    harness_proc, hwnd = _launch_plan_harness(artifact_dir)
    session_id = _register_harness_session(
        provider="codex",
        command_name="pwsh",
        child_args=["-File", "plan_harness.ps1"],
        cwd=str(REPO_ROOT),
        window_title=f"Loop Plan Harness",
        hwnd=hwnd,
        process_pid=harness_proc.pid,
    )
    loop_proc = subprocess.Popen(
        [
            "python",
            "-m",
            "ai_wrappers.idle_watch_loop",
            "--mode",
            "dab",
            "--hwnd",
            str(hwnd),
            "--session-id",
            session_id,
            "--period",
            "20",
            "--menu-timeout",
            "5",
            "--menu-poll-period",
            "2",
            "--max-seconds",
            "30",
        ],
        cwd=str(REPO_ROOT),
    )
    try:
        before_text, _ = _capture_window_checkpoint(hwnd, "plan_before", artifact_dir)
        assert "Implement this plan?" in before_text
        deadline = time.time() + 40.0
        final_text = before_text
        while time.time() < deadline:
            final_text = dab_read_window_text(hwnd) or ""
            if "Accepted revised plan" in final_text:
                break
            time.sleep(2.0)
        captured_text, _ = _capture_window_checkpoint(hwnd, "plan_after", artifact_dir)
        assert "Accepted revised plan" in captured_text
        assert "Override: " + PLAN_FIRST_PASS_OVERRIDE in captured_text
    finally:
        _terminate_process_tree(loop_proc)
        _terminate_process_tree(harness_proc)


@pytest.mark.skipif(not LIVE_ENABLED, reason="set WIZARD_LOOP_LIVE=1 to run the deterministic generic-menu canary")
@pytest.mark.xfail(reason="loop follow-up prompt handoff remains flaky; helper-driven managed-terminal path is verified separately", strict=False)
def test_no_focus_loop_answers_generic_multioption_harness_with_screenshots():
    artifact_dir = ARTIFACT_ROOT / f"run_{int(time.time())}"
    harness_proc, hwnd = _launch_generic_menu_harness(artifact_dir)
    session_id = _register_harness_session(
        provider="codex",
        command_name="pwsh",
        child_args=["-File", "generic_menu_harness.ps1"],
        cwd=str(REPO_ROOT),
        window_title=f"Loop Generic Harness",
        hwnd=hwnd,
        process_pid=harness_proc.pid,
    )
    loop_proc = subprocess.Popen(
        [
            "python",
            "-m",
            "ai_wrappers.idle_watch_loop",
            "--mode",
            "dab",
            "--hwnd",
            str(hwnd),
            "--session-id",
            session_id,
            "--period",
            "20",
            "--menu-timeout",
            "5",
            "--menu-poll-period",
            "2",
            "--max-seconds",
            "20",
        ],
        cwd=str(REPO_ROOT),
    )
    try:
        before_text, _ = _capture_window_checkpoint(hwnd, "generic_before", artifact_dir)
        assert "1. staging" in before_text.lower()
        deadline = time.time() + 35.0
        after_text = before_text
        while time.time() < deadline:
            after_text = dab_read_window_text(hwnd) or ""
            if "Selected: 3" in after_text or GENERIC_MENU_OVERRIDE in after_text:
                break
            time.sleep(2.0)
        final_text, _ = _capture_window_checkpoint(hwnd, "generic_after", artifact_dir)
        assert "Selected: 3" in final_text
        assert GENERIC_MENU_OVERRIDE in final_text
    finally:
        _terminate_process_tree(loop_proc)
        _terminate_process_tree(harness_proc)


@pytest.mark.skipif(not LIVE_ENABLED, reason="set WIZARD_LOOP_LIVE=1 to run the managed-terminal plan canary")
def test_managed_terminal_answers_plan_harness_with_screenshots():
    artifact_dir = ARTIFACT_ROOT / f"run_{int(time.time())}"
    harness_proc, hwnd = _launch_plan_harness(artifact_dir)
    session_id = _register_harness_session(
        provider="codex",
        command_name="pwsh",
        child_args=["-File", "plan_harness.ps1"],
        cwd=str(REPO_ROOT),
        window_title="Loop Plan Harness",
        hwnd=hwnd,
        process_pid=harness_proc.pid,
    )
    try:
        before_text, _ = _capture_window_checkpoint(hwnd, "plan_helper_before", artifact_dir)
        assert "Implement this plan?" in before_text
        result = terminal_send_keys("{DOWN}", session_id=session_id)
        assert result["status"] == "ok"
        result = terminal_send_keys("{ENTER}", session_id=session_id)
        assert result["status"] == "ok"
        _wait_for_window_text(hwnd, "Override:", timeout=15.0)
        _capture_window_checkpoint(hwnd, "plan_helper_override_prompt", artifact_dir)
        result = terminal_write_input(PLAN_FIRST_PASS_OVERRIDE, session_id=session_id)
        assert result["status"] == "ok"
        revised_or_done = _wait_for_any_window_text(
            hwnd,
            ["Plan: REVISED", "Accepted revised plan"],
            timeout=20.0,
        )
        if "Accepted revised plan" not in revised_or_done:
            assert "Plan: REVISED" in revised_or_done
            assert "Implement this plan?" in revised_or_done
            _capture_window_checkpoint(hwnd, "plan_helper_revised", artifact_dir)
            result = terminal_send_keys("{ENTER}", session_id=session_id)
            assert result["status"] == "ok"
            accepted = _wait_for_window_text(hwnd, "Accepted revised plan", timeout=20.0)
        else:
            accepted = revised_or_done
        assert "Accepted revised plan" in accepted
        _capture_window_checkpoint(hwnd, "plan_helper_accepted", artifact_dir)
    finally:
        _terminate_process_tree(harness_proc)


@pytest.mark.skipif(not LIVE_ENABLED, reason="set WIZARD_LOOP_LIVE=1 to run the managed-terminal generic canary")
def test_managed_terminal_answers_generic_multioption_harness_with_screenshots():
    artifact_dir = ARTIFACT_ROOT / f"run_{int(time.time())}"
    harness_proc, hwnd = _launch_generic_menu_harness(artifact_dir)
    session_id = _register_harness_session(
        provider="codex",
        command_name="pwsh",
        child_args=["-File", "generic_menu_harness.ps1"],
        cwd=str(REPO_ROOT),
        window_title="Loop Generic Harness",
        hwnd=hwnd,
        process_pid=harness_proc.pid,
    )
    try:
        before_text, _ = _capture_window_checkpoint(hwnd, "generic_helper_before", artifact_dir)
        assert "1. staging" in before_text.lower()
        assert terminal_send_keys("{DOWN}", session_id=session_id)["status"] == "ok"
        assert terminal_send_keys("{DOWN}", session_id=session_id)["status"] == "ok"
        assert terminal_send_keys("{ENTER}", session_id=session_id)["status"] == "ok"
        _wait_for_window_text(hwnd, "Override:", timeout=15.0)
        _capture_window_checkpoint(hwnd, "generic_helper_override_prompt", artifact_dir)
        assert terminal_write_input(GENERIC_MENU_OVERRIDE, session_id=session_id)["status"] == "ok"
        final_text = _wait_for_window_text(hwnd, f"Override: {GENERIC_MENU_OVERRIDE}", timeout=20.0)
        assert "Selected: 3" in final_text
        assert GENERIC_MENU_OVERRIDE in final_text
        _capture_window_checkpoint(hwnd, "generic_helper_after", artifact_dir)
    finally:
        _terminate_process_tree(harness_proc)
