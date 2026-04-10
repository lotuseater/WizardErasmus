from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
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
    ROOT,
    SHORT_TIMEOUT,
    STARTUP_WAIT,
    artifact_dir_for,
    clean_auto_files,
    make_automation_prefix,
    purge_legacy_root_artifacts,
    run_artifact_dir_for,
    shared_run_artifact_root,
)


APP_EXE = ROOT / "build-mac" / "src" / "team_app" / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app"


def kill_stale_team_app_processes() -> None:
    patterns = (
        str(APP_EXE),
        str(ROOT / "build-host" / "src" / "team_app" / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app"),
    )
    for pattern in patterns:
        subprocess.run(["pkill", "-f", pattern], check=False, capture_output=True)


def launch_app_mac(*, automation_prefix: str, extra_env: dict[str, str] | None = None,
                   args: list[str] | None = None, cwd: Path | None = None) -> subprocess.Popen:
    if not APP_EXE.exists():
        raise FileNotFoundError(f"app not found: {APP_EXE}")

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


def run_all_scenarios() -> None:
    prefix = make_automation_prefix("mac_ui_shared")
    proc = launch_app_mac(automation_prefix=prefix)
    client = AutomationClient(prefix)
    try:
        print(f"[mac-ui] startup shell: {prefix}", flush=True)
        assert_idle_shell_snapshot(client)
        print("[mac-ui] main tabs", flush=True)
        assert_main_tab_switch_responsive(client)
        print("[mac-ui] terminal idle state", flush=True)
        assert_terminal_idle_state(client)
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
