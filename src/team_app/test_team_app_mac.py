from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

from team_app_ui_scenarios import (
    assert_idle_shell_snapshot,
    assert_main_tab_switch_responsive,
    assert_terminal_idle_state,
    run_full_codex_smoke,
    run_simple_codex_smoke,
)
from team_app_ui_test_support import (
    AutomationClient,
    PIPELINE_TIMEOUT,
    POLL_INTERVAL,
    ROOT,
    SHORT_TIMEOUT,
    STARTUP_WAIT,
    artifact_dir_for,
    capture_macos_window,
    clean_auto_files,
    make_automation_prefix,
    output_dir_for,
    purge_legacy_root_artifacts,
    run_artifact_dir_for,
    shared_run_artifact_root,
)

def _candidate_app_executables() -> list[Path]:
    roots = (
        ROOT / "build-mac",
        ROOT / "build-host",
        ROOT / "build-mac" / "debug",
        ROOT / "build-mac" / "release",
        ROOT / "build-host" / "debug",
        ROOT / "build-host" / "release",
    )
    candidates: list[Path] = []
    for root in roots:
        candidates.append(root / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app")
        candidates.append(root / "src" / "team_app" / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app")
    return candidates


def resolve_app_executable() -> Path:
    for candidate in _candidate_app_executables():
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        "app not found; looked in: " + ", ".join(str(path) for path in _candidate_app_executables())
    )


try:
    APP_EXE = resolve_app_executable()
except FileNotFoundError as exc:
    raise unittest.SkipTest(str(exc))


def kill_stale_team_app_processes() -> None:
    seen: set[str] = set()
    for pattern in (str(path) for path in _candidate_app_executables()):
        if pattern in seen:
            continue
        seen.add(pattern)
        subprocess.run(["pkill", "-f", pattern], check=False, capture_output=True)


def launch_app_mac(*, automation_prefix: str, extra_env: dict[str, str] | None = None,
                   args: list[str] | None = None, cwd: Path | None = None,
                   kill_existing: bool = True) -> subprocess.Popen:
    if not APP_EXE.exists():
        raise FileNotFoundError(f"app not found: {APP_EXE}")

    if kill_existing:
        kill_stale_team_app_processes()
    purge_legacy_root_artifacts()
    clean_auto_files(automation_prefix)
    env = os.environ.copy()
    artifact_dir = artifact_dir_for(automation_prefix)
    run_dir = run_artifact_dir_for(automation_prefix)
    shared_run_root = shared_run_artifact_root()
    artifact_dir.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(parents=True, exist_ok=True)
    shared_run_root.mkdir(parents=True, exist_ok=True)
    env["WIZARD_TEAM_APP_AUTOMATION_PREFIX"] = automation_prefix
    env["WIZARD_TEAM_APP_HEADLESS_PROMPTS"] = "1"
    env["WIZARD_TEAM_APP_NO_ACTIVATE"] = "1"
    env["WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS"] = "1"
    env["WIZARD_TEAM_APP_TEMP_DIR"] = str(artifact_dir)
    env["WIZARD_TEAM_APP_RUN_ARTIFACT_DIR"] = str(run_dir)
    env["WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT"] = str(shared_run_root)
    env.setdefault("WIZARD_FAKE_AGENT_CAPTURE_PATH", str(run_dir / "fake_agent_capture.jsonl"))
    env.setdefault("WIZARD_TEAM_APP_GEMINI_COMMAND", "python src/team_app/fake_gemini_headless.py")
    env.setdefault("WIZARD_FAKE_GEMINI_CAPTURE_PATH", str(run_dir / "fake_gemini_capture.jsonl"))
    if extra_env:
        env.update(extra_env)

    proc = subprocess.Popen([str(APP_EXE), *(args or [])], cwd=str(cwd or ROOT), env=env)
    client = AutomationClient(automation_prefix)
    deadline = time.time() + max(STARTUP_WAIT, SHORT_TIMEOUT * 2)
    last_error: Exception | None = None
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"app exited during startup with code {proc.returncode}")
        try:
            snap = client.send("snapshot", timeout=1.0)
            if snap.get("status") == "ok":
                return proc
        except TimeoutError as exc:
            last_error = exc
            time.sleep(0.2)

    kill_app_mac(proc)
    raise TimeoutError(f"app did not become automation-ready for prefix {automation_prefix}: {last_error}")


def kill_app_mac(proc: subprocess.Popen, *, cooldown: float = 0.5) -> None:
    if proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    if proc.poll() is None:
        try:
            os.kill(proc.pid, signal.SIGKILL)
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    if cooldown > 0:
        time.sleep(cooldown)


def wait_for_file(path: Path, timeout: float, label: str) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            return
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f"{label} did not appear: {path}")


def wait_for_process_exit(proc: subprocess.Popen, timeout: float, label: str) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f"{label} did not exit: pid={proc.pid}")


def run_automation_command_surface_smoke() -> None:
    prefix = make_automation_prefix("mac_ui_automation_cmds")
    proc = launch_app_mac(automation_prefix=prefix, kill_existing=False)
    client = AutomationClient(prefix)
    startup_prompt = "Summarize the repo structure without editing files."
    follow_up = "Acknowledge this follow-up in the Erasmus lane."
    try:
        initial = client.send("submit_initial_prompt", pid=proc.pid, prompt=startup_prompt)
        if initial.get("status") != "ok":
            raise AssertionError(f"submit_initial_prompt failed: {initial}")
        client.wait_for(
            lambda snap: snap.get("phase") != "idle" and snap.get("task") == startup_prompt,
            PIPELINE_TIMEOUT,
            "automation prompt did not leave the idle shell",
        )

        follow = client.send("submit_follow_up", pid=proc.pid, prompt=follow_up)
        if follow.get("status") != "ok":
            raise AssertionError(f"submit_follow_up failed: {follow}")

        deadline = time.time() + PIPELINE_TIMEOUT
        last_chat: list[dict] = []
        while time.time() < deadline:
            last_chat = client.get_chat()
            if any(follow_up in line.get("text", "") for line in last_chat):
                break
            time.sleep(POLL_INTERVAL)
        else:
            raise TimeoutError(f"follow-up never appeared in chat: {last_chat}")

        close = client.send("close_instance", pid=proc.pid)
        if close.get("status") != "ok":
            raise AssertionError(f"close_instance failed: {close}")
        wait_for_process_exit(proc, SHORT_TIMEOUT, "close_instance smoke app")
    finally:
        kill_app_mac(proc)
        clean_auto_files(prefix)


def run_restore_latest_smoke() -> None:
    source_prefix = make_automation_prefix("mac_ui_restore_source")
    source_proc = launch_app_mac(automation_prefix=source_prefix)
    source_client = AutomationClient(source_prefix)
    restore_state_path: Path | None = None
    try:
        run_full_codex_smoke(
            source_client,
            prompt="Summarize the repo structure and assign exactly three non-overlapping worker lanes without editing files.",
        )
        source_client.ui_select_tab("tab", 1)
        source_client.select_agent("worker-1", switch_to_terminal=True)
        source_client.ui_invoke("flush_snapshot")
        snap = source_client.snapshot()
        restore_state_path = Path(snap["restore_state_path"])
        wait_for_file(restore_state_path, SHORT_TIMEOUT, "restore snapshot")
    finally:
        kill_app_mac(source_proc)

    restore_prefix = make_automation_prefix("mac_ui_restore_latest")
    restore_proc = launch_app_mac(automation_prefix=restore_prefix)
    restore_client = AutomationClient(restore_prefix)
    try:
        restore_client.wait_for(
            lambda snap: any(entry.get("state_path") == str(restore_state_path)
                             for entry in snap.get("recent_restore_sessions", [])),
            SHORT_TIMEOUT,
            "recent restore entry did not appear",
        )
        response = restore_client.ui_click("restore")
        if response.get("status") != "ok":
            raise AssertionError(f"restore click failed: {response}")
        restored = restore_client.wait_for(
            lambda snap: snap.get("agents", 0) >= 5 and snap.get("selected_terminal_id") == "worker-1",
            PIPELINE_TIMEOUT,
            "latest restore did not reload the session",
        )
        if restored.get("tab") != 1:
            raise AssertionError(f"restored shell did not reopen the terminal tab: {restored}")
        terminal = restore_client.terminal_text("worker-1")
        if not terminal.strip():
            raise AssertionError("restored worker-1 terminal stayed empty")
        summary = restore_client.control_text("summary")
        if "## Worker Results" not in summary:
            raise AssertionError(f"restored summary missing worker results: {summary[:400]}")
    finally:
        kill_app_mac(restore_proc)
        clean_auto_files(restore_prefix)
        clean_auto_files(source_prefix)
        if restore_state_path is not None:
            try:
                restore_state_path.unlink()
            except OSError:
                pass


def run_all_scenarios() -> None:
    prefix = make_automation_prefix("mac_ui_shared")
    proc = launch_app_mac(automation_prefix=prefix)
    client = AutomationClient(prefix)
    try:
        print(f"[mac-ui] startup shell: {prefix}", flush=True)
        assert_idle_shell_snapshot(client)
        startup_capture = output_dir_for(prefix) / "startup-shell.png"
        capture_macos_window(startup_capture, pid=proc.pid)
        print("[mac-ui] main tabs", flush=True)
        assert_main_tab_switch_responsive(client)
        print("[mac-ui] terminal idle state", flush=True)
        assert_terminal_idle_state(client)
        print("[mac-ui] automation command surface", flush=True)
        run_automation_command_surface_smoke()
        print("[mac-ui] simple codex smoke", flush=True)
        run_simple_codex_smoke(
            client,
            prompt=("Add a short explanatory comment above the compile-guard test in "
                    "tests/unit/team_app_shared_compile_guard_test.cpp and stop after tests pass."),
        )
        print("[mac-ui] full codex smoke", flush=True)
        run_full_codex_smoke(
            client,
            prompt="Summarize the repo structure and assign exactly three non-overlapping worker lanes without editing files.",
        )
        print("[mac-ui] restore latest smoke", flush=True)
        run_restore_latest_smoke()
        print("[mac-ui] all shared scenarios passed", flush=True)
    finally:
        kill_app_mac(proc)
        clean_auto_files(prefix)


def main() -> int:
    parser = argparse.ArgumentParser(description="macOS Team App shared UI smoke scenarios")
    parser.parse_args()
    run_all_scenarios()
    print("macOS Team App shared UI smoke scenarios passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
