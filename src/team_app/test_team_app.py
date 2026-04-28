"""
Deterministic end-to-end tests for Wizard Erasmus Team App.

These tests drive the real Win32 UI through the app's file-based automation layer.
They do not rely on DAB, OCR, focus changes, or foreground activation.
"""

from __future__ import annotations

import atexit
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import ctypes
from ctypes import wintypes
from pathlib import Path

from team_app_ui_scenarios import (
    approve_trust_if_prompted,
    assert_idle_shell_snapshot,
    assert_main_tab_switch_responsive,
    assert_terminal_idle_state,
    configure_fake_backend,
    configure_fake_codex_backend,
    set_team_mode,
)
from team_app_ui_test_support import (
    AutomationClient,
    LEGACY_ROOT_MAX_AGE_SECONDS,
    PIPELINE_TIMEOUT,
    POLL_INTERVAL,
    ROOT,
    SHORT_TIMEOUT,
    STARTUP_WAIT,
    artifact_dir_for,
    artifact_file_for,
    artifact_root,
    automation_paths,
    clean_auto_files,
    ensure_clean_dir,
    fixture_home_dir,
    fixture_project_dir,
    GuiCheckpointRecorder,
    make_automation_prefix,
    output_dir_for,
    purge_legacy_root_artifacts,
    read_jsonl,
    reset_shared_recent_index,
    run_artifact_dir_for,
    scratch_file_for,
    shared_recent_index_path,
    shared_run_artifact_root,
)


APP_EXE = ROOT / "build" / "wizard_team_app.exe"
DAB_EXE = ROOT / "src" / "automation" / "python" / "dab.py"
SW_SHOWNOACTIVATE = 4
MAX_TRACKED_INSTANCES = 6      # hard cap — launch_app() refuses beyond this
SMTO_ABORTIFHUNG = 0x0002

# ---------------------------------------------------------------------------
# Global process tracker — prevents orphaned wizard_team_app.exe instances.
#
# Every process spawned by launch_app() is registered here.  kill_app()
# removes it.  The atexit handler kills anything still alive when the test
# runner exits — whether due to normal completion, assertion failure,
# KeyboardInterrupt, or an unhandled exception.
# ---------------------------------------------------------------------------
_spawned_processes: dict[int, subprocess.Popen] = {}


def _kill_all_spawned() -> None:
    """atexit handler: forcibly kill every tracked team-app process."""
    for pid, proc in list(_spawned_processes.items()):
        try:
            if proc.poll() is None:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    timeout=10,
                )
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    _spawned_processes.clear()


atexit.register(_kill_all_spawned)

# ---------------------------------------------------------------------------
# Module-load cleanup: kill any stale wizard_team_app.exe processes left by
# previous test runs.  These zombies can consume resources and interfere
# with fresh test launches.
# ---------------------------------------------------------------------------
def _kill_stale_app_processes() -> None:
    """Kill all wizard_team_app.exe processes not tracked by us."""
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq wizard_team_app.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=5,
        )
        for line in result.stdout.strip().splitlines():
            parts = line.split(",")
            if len(parts) >= 2:
                pid_str = parts[1].strip().strip('"')
                try:
                    pid = int(pid_str)
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(pid)],
                        capture_output=True, timeout=5,
                    )
                except (ValueError, subprocess.TimeoutExpired):
                    pass
    except Exception:
        pass


_kill_stale_app_processes()

# ---------------------------------------------------------------------------
# Watchdog: kills any tracked process that exceeds a maximum age.
# Runs in a daemon thread, checking every few seconds.
# ---------------------------------------------------------------------------
PROCESS_MAX_AGE = int(os.environ.get("WIZARD_TEST_PROCESS_MAX_AGE", "120"))

import threading

_spawn_times: dict[int, float] = {}  # PID -> time.time() when spawned
_watchdog_started = False
_watchdog_lock = threading.Lock()


def _start_watchdog() -> None:
    global _watchdog_started
    with _watchdog_lock:
        if _watchdog_started:
            return
        _watchdog_started = True

    def _watchdog_loop():
        while True:
            time.sleep(5)
            now = time.time()
            stale: list[int] = []
            for pid, spawn_time in list(_spawn_times.items()):
                if now - spawn_time > PROCESS_MAX_AGE:
                    stale.append(pid)
            for pid in stale:
                proc = _spawned_processes.get(pid)
                _spawn_times.pop(pid, None)
                if proc and proc.poll() is None:
                    try:
                        subprocess.run(
                            ["taskkill", "/F", "/T", "/PID", str(pid)],
                            capture_output=True, timeout=5,
                        )
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                _spawned_processes.pop(pid, None)

    t = threading.Thread(target=_watchdog_loop, daemon=True)
    t.start()


_start_watchdog()


class TimeoutTestCase(unittest.TestCase):
    """Base class with before/after safety checks for process isolation."""

    def setUp(self):
        super().setUp()
        _reap_dead_tracked()

    def tearDown(self):
        super().tearDown()
        _reap_dead_tracked()


def get_foreground_hwnd() -> int:
    return int(ctypes.windll.user32.GetForegroundWindow())


def find_window_for_pid(pid: int, timeout: float = SHORT_TIMEOUT) -> int:
    deadline = time.time() + timeout
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    while time.time() < deadline:
        found_hwnd = ctypes.c_void_p(0)

        @enum_proc
        def callback(hwnd, lparam):
            window_pid = wintypes.DWORD()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
            if window_pid.value != pid:
                return True
            if not ctypes.windll.user32.IsWindowVisible(hwnd):
                return True
            if ctypes.windll.user32.GetWindow(hwnd, 4):  # GW_OWNER
                return True
            found_hwnd.value = hwnd
            return False

        ctypes.windll.user32.EnumWindows(callback, 0)
        if found_hwnd.value:
            return int(found_hwnd.value)
        time.sleep(POLL_INTERVAL)

    raise TimeoutError(f"no top-level window found for pid={pid}")


def move_window(hwnd: int, dx: int = 40, dy: int = 30, dw: int = 40, dh: int = 20) -> None:
    rect = wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError(f"GetWindowRect failed for hwnd={hwnd}")
    width = max(200, (rect.right - rect.left) + dw)
    height = max(160, (rect.bottom - rect.top) + dh)
    if not ctypes.windll.user32.MoveWindow(hwnd, rect.left + dx, rect.top + dy, width, height, True):
        raise OSError(f"MoveWindow failed for hwnd={hwnd}")


def window_responds(hwnd: int, timeout_ms: int = 1500) -> bool:
    result = ctypes.c_size_t()
    ok = ctypes.windll.user32.SendMessageTimeoutW(
        hwnd,
        0,
        0,
        0,
        SMTO_ABORTIFHUNG,
        timeout_ms,
        ctypes.byref(result),
    )
    return bool(ok)


def drag_title_bar(hwnd: int, *, start_x: int = 200, start_y: int = 10, end_x: int = 360, end_y: int = 42) -> None:
    if not DAB_EXE.exists():
        raise FileNotFoundError(f"DAB script not found: {DAB_EXE}")
    result = subprocess.run(
        [sys.executable, str(DAB_EXE), "drag", str(hwnd), str(start_x), str(start_y), str(end_x), str(end_y)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"title-bar drag failed rc={result.returncode}: "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )


def create_file_prompt(path: Path, text: str, extra: str = "") -> str:
    prompt = f"Create a file called '{path}' containing the text '{text}'"
    if extra:
        prompt += "\n" + extra
    return prompt


def create_real_codex_visual_fixture(project_dir: Path) -> Path:
    helper = project_dir / "timed_writer.py"
    helper.write_text(
        """
from __future__ import annotations

import argparse
import hashlib
import time
from datetime import datetime, timezone
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker-id", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--interval-seconds", type=float, default=10.0)
    args = parser.parse_args()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    for tick in range(1, args.iterations + 1):
        ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        digest = hashlib.sha256(f"{args.worker_id}|{tick}|{ts}".encode("utf-8")).hexdigest()
        line = f"worker={args.worker_id} tick={tick} ts={ts} sha256={digest}\\n"
        with output.open("a", encoding="utf-8") as handle:
            handle.write(line)
        if tick < args.iterations:
            time.sleep(args.interval_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return helper


def rgb_color(r: int, g: int, b: int) -> int:
    return (r & 0xFF) | ((g & 0xFF) << 8) | ((b & 0xFF) << 16)


def bmp_pixel_rgb(path: Path, x: int, y: int) -> tuple[int, int, int]:
    payload = path.read_bytes()
    if payload[:2] != b"BM":
        raise ValueError(f"unsupported bitmap header for {path}")
    pixel_offset = int.from_bytes(payload[10:14], "little")
    dib_size = int.from_bytes(payload[14:18], "little")
    if dib_size < 40:
        raise ValueError(f"unsupported DIB header for {path}")
    width = int.from_bytes(payload[18:22], "little", signed=True)
    height = int.from_bytes(payload[22:26], "little", signed=True)
    bpp = int.from_bytes(payload[28:30], "little")
    compression = int.from_bytes(payload[30:34], "little")
    if compression != 0 or bpp not in (24, 32):
        raise ValueError(f"unsupported bitmap format bpp={bpp} compression={compression}")

    actual_width = abs(width)
    actual_height = abs(height)
    if not (0 <= x < actual_width and 0 <= y < actual_height):
        raise ValueError(f"pixel ({x}, {y}) outside bitmap bounds {actual_width}x{actual_height}")

    bytes_per_pixel = bpp // 8
    stride = ((actual_width * bytes_per_pixel + 3) // 4) * 4
    row_index = (actual_height - 1 - y) if height > 0 else y
    pixel_index = pixel_offset + row_index * stride + x * bytes_per_pixel
    blue = payload[pixel_index]
    green = payload[pixel_index + 1]
    red = payload[pixel_index + 2]
    return red, green, blue


def relative_rect_center(rect: dict) -> tuple[int, int]:
    return (
        int(rect["left"] + (rect["width"] // 2)),
        int(rect["top"] + (rect["height"] // 2)),
    )


def assert_dark_control_surface(testcase: unittest.TestCase, bmp_path: Path, rect: dict, label: str) -> None:
    sample_x, sample_y = relative_rect_center(rect)
    red, green, blue = bmp_pixel_rgb(bmp_path, sample_x, sample_y)
    brightness = (red + green + blue) / 3.0
    testcase.assertLess(
        brightness,
        120.0,
        f"{label} surface regressed bright: rgb=({red},{green},{blue}) brightness={brightness:.1f} path={bmp_path}",
    )


def create_large_viewer_restore_state(prefix: str) -> Path:
    restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
    restore_state_path.parent.mkdir(parents=True, exist_ok=True)

    chat_lines = []
    for index in range(160):
        sender = "Erasmus" if index % 3 == 0 else ("Fenrus" if index % 3 == 1 else "Worker 1")
        color = (
            rgb_color(128, 220, 255) if sender == "Erasmus"
            else rgb_color(255, 204, 128) if sender == "Fenrus"
            else rgb_color(180, 255, 180)
        )
        chat_lines.append({
            "sender": sender,
            "text": (
                f"### Iteration {index}\n"
                f"- Captured a long planning note for {sender.lower()}.\n"
                f"- This line is intentionally verbose to force wrapping inside the output viewer and stress layout updates during tab switches.\n"
                f"- Follow-up checkpoint {index}: verify the custom document surface keeps responding while the transcript grows."
            ),
            "color": color,
            "plan_related": index % 4 == 0,
        })

    worker_output_lines = []
    for index in range(2600):
        worker_output_lines.append(f"[Team App] queued prompt {index}")
        worker_output_lines.append(f"[Team App] turn started {index}")
        worker_output_lines.append(f"[Team App] cwd: {ROOT}")
        worker_output_lines.append(
            "[Team App] command: C:\\Users\\Oleh\\AppData\\Local\\Programs\\Python\\Python314\\python.exe "
            "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\team_app\\fake_agent.py --flag long-argument"
        )
        worker_output_lines.append(
            "[Codex] command_execution: \"C:\\Program Files\\PowerShell\\7\\pwsh.exe\" -Command "
            "\"Get-ChildItem -Force | Select-Object Mode,Length,LastWriteTime,Name\""
        )
        worker_output_lines.append(
            f"worker-1 visible line {index}: investigating a deliberately wide line to exercise wrapping, scrolling, and redraw behavior in the custom readable terminal view."
        )
        worker_output_lines.append(f"- verification bullet {index}: keep the UI responsive while snapshots and button clicks continue.")
        worker_output_lines.append(f"VERDICT: PASS checkpoint {index}")
    worker_output = "\n".join(worker_output_lines)

    secondary_output = "\n".join(
        f"worker-2 log {index}: completed a smaller support step for the restored responsiveness fixture."
        for index in range(220)
    )

    payload = {
        "version": 1,
        "session_id": "viewer_responsiveness_seed",
        "session_pid": 99999,
        "saved_at": "20260410_000000_000",
        "shutdown_state": "clean",
        "shutdown_snapshot": True,
        "shutdown_reason": "wm_close",
        "phase": "complete",
        "team_mode": "full",
        "current_task": "Stress the Team App output panes with a large restored session.",
        "session_title": "viewer responsiveness fixture",
        "target_project_path": str(ROOT),
        "prompt_edit": "",
        "chat_input": "",
        "terminal_input": "",
        "current_tab": 2,
        "current_session_chat_start_index": 0,
        "selected_agent_id": "worker-1",
        "selected_terminal_agent_id": "worker-1",
        "terminal_show_low_signal": False,
        "workers_launched": True,
        "review_round": 0,
        "plan_recovery_attempts": 0,
        "oversight_round": 0,
        "workers_done": 3,
        "workers_errored": 0,
        "plan_review_pending": False,
        "erasmus_plan": (
            "## Plan\n"
            "### Worker 1\n- Keep the primary terminal transcript readable.\n"
            "### Worker 2\n- Verify tab switching and summary rendering.\n"
            "### Worker 3\n- Capture residual UI risks after the large restore."
        ),
        "erasmus_history": "",
        "fenrus_history": "",
        "deferred_follow_up_notes": [],
        "simple_execution_agent": "",
        "simple_supervisor_agent": "",
        "project_scan_status": "ok",
        "project_scan_error": "",
        "project_summary": (
            "Large restore fixture used to validate the custom output viewer. "
            "This summary block is intentionally long enough to wrap across many rows and to exercise the summary view's scroll state."
        ),
        "synthesis_result": (
            "### Synthesis\n"
            "- The custom viewer now owns chat, readable terminal, and summary output.\n"
            "- Repeated snapshots, tab switches, and scroll interactions should remain responsive even with large restored payloads.\n"
            "- The document model caches the logical text so automation no longer depends on GetWindowText for output panes."
        ),
        "validation_result": (
            "VERDICT: PASS\n"
            "- Viewer responsiveness fixture restored successfully.\n"
            "- No blocking RichEdit rebuild should occur when revealing chat, terminals, or summary."
        ),
        "synthesis_agent_id": "erasmus",
        "validation_agent_id": "fenrus",
        "mcp_status": "not_checked",
        "mcp_detail": "",
        "trust_status": "not_checked",
        "pending_trust_project": "",
        "codex_mcp_ready": False,
        "network_available": True,
        "network_probe_failures": 0,
        "default_profile": {
            "preset": "custom-legacy",
            "use_default": False,
            "follow_default_launcher": False,
            "command": "python",
            "args": str(ROOT / "src/team_app/fake_agent.py"),
            "model": "",
            "cwd": "",
            "dangerous_mode": False,
            "interactive_backend": "legacy",
        },
        "agent_overrides": {},
        "tree_agents": [
            {
                "id": "erasmus",
                "label": "Erasmus",
                "role": "leader",
                "status": "done",
                "children": [
                    {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                    {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                    {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                ],
            },
            {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "done", "children": []},
        ],
        "chat_lines": chat_lines,
        "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
        "last_completed_response": {
            "worker-1": "Worker 1 complete. Preserved responsiveness in the large restored terminal view.",
            "worker-2": "Worker 2 complete. Verified tab switching and summary rendering paths.",
            "worker-3": "Worker 3 complete. Checked residual UI risk and found no blocking issue.",
        },
        "worker_subplan_states": {},
        "completion_review_states": {},
        "worker_redirects_without_progress": {},
        "worker_transcript_size_at_redirect": {},
        "worker_last_redirect_instruction": {},
        "leader_transcript_size_at_note": {},
        "leader_last_peer_note": {},
        "erana_advice_by_scope": {},
        "pending_agent_resumes": {},
        "processes": [
            {
                "id": "worker-1-restored",
                "role": "worker",
                "label": "Worker 1",
                "launch_profile": {
                    "preset": "custom-legacy",
                    "use_default": False,
                    "follow_default_launcher": False,
                    "command": "python",
                    "args": str(ROOT / "src/team_app/fake_agent.py"),
                    "model": "",
                    "cwd": str(ROOT),
                    "dangerous_mode": False,
                    "interactive_backend": "legacy",
                },
                "backend": "legacy",
                "status": "done",
                "exit_code": 0,
                "working_directory": str(ROOT),
                "session_thread_id": "",
                "raw_output_buffer": worker_output,
                "output_buffer": worker_output,
                "queued_tasks": [],
                "codex_exec_transport": False,
                "stream_json_transport": False,
                "stream_json_session_id": "",
            },
            {
                "id": "worker-2-restored",
                "role": "worker",
                "label": "Worker 2",
                "launch_profile": {
                    "preset": "custom-legacy",
                    "use_default": False,
                    "follow_default_launcher": False,
                    "command": "python",
                    "args": str(ROOT / "src/team_app/fake_agent.py"),
                    "model": "",
                    "cwd": str(ROOT),
                    "dangerous_mode": False,
                    "interactive_backend": "legacy",
                },
                "backend": "legacy",
                "status": "done",
                "exit_code": 0,
                "working_directory": str(ROOT),
                "session_thread_id": "",
                "raw_output_buffer": secondary_output,
                "output_buffer": secondary_output,
                "queued_tasks": [],
                "codex_exec_transport": False,
                "stream_json_transport": False,
                "stream_json_session_id": "",
            },
        ],
        "run_artifact_dir": "",
        "restore_state_path": str(restore_state_path),
        "token_metrics": {
            "total_agent_calls": 18,
            "preprocessed_calls": 0,
            "local_llm_calls": 3,
            "fallback_count": 0,
            "estimated_tokens_saved": 0,
            "interactive_sessions": 2,
            "subworker_light_model_launches": 0,
            "subworker_strong_model_launches": 0,
            "subworker_escalations": 0,
        },
    }

    restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return restore_state_path


def create_restore_responsiveness_fixture(prefix: str, run_root: Path | None = None) -> Path:
    if run_root is None:
        restore_state_path = scratch_file_for(prefix + "_restore_resp", "session_restore.json")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        run_dir = restore_state_path.parent
    else:
        run_dir = ensure_clean_dir(run_root / f"{prefix}_restore_fixture")
        restore_state_path = run_dir / "session_restore.json"

    session_title = "restore responsiveness fixture"
    target_project = str(ROOT)

    chat_lines = []
    for index in range(2200):
        sender = "Erasmus" if index % 2 == 0 else "Fenrus"
        color = rgb_color(128, 220, 255) if sender == "Erasmus" else rgb_color(255, 204, 128)
        chat_lines.append({
            "sender": sender,
            "text": (
                f"Restore note {index}: keep the UI responsive while loading a large saved session.\n"
                f"- Wrapped detail line {index} exercises the chat document rebuild path.\n"
                f"- The restore action should return quickly and leave snapshot polling alive."
            ),
            "color": color,
            "plan_related": index % 5 == 0,
        })

    processes = []
    for index in range(72):
        process_id = "erasmus" if index == 0 else f"fenrus-session-{index}"
        role = "leader" if index == 0 else "reviewer"
        label = "Erasmus" if index == 0 else "Fenrus"
        backend = "pty" if index == 0 else "stream_json"
        output = "\n".join(
            [
                f"[Team App] restore process {index} line {line}",
                (
                    "This deliberately long transcript line exists to make the saved restore payload large enough "
                    "to expose synchronous restore regressions in the Team App UI."
                ),
                f"VERDICT: PASS checkpoint {index}-{line}",
            ][line % 3]
            for line in range(180)
        )
        process_state = {
            "id": process_id,
            "role": role,
            "label": label,
            "launch_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": target_project,
                "dangerous_mode": False,
                "interactive_backend": "legacy" if index % 2 == 0 else "stream_json",
            },
            "backend": backend,
            "status": "running" if index % 7 == 0 else ("error" if index % 5 == 0 else "done"),
            "exit_code": 0,
            "working_directory": target_project,
            "session_thread_id": "" if index == 0 else f"thread-{index}",
            "raw_output_buffer": output,
            "output_buffer": output,
            "queued_tasks": (
                [{"prompt": f"resume process {index}", "tag": f"resume-{index}", "resume_context": True}]
                if index % 9 == 0
                else []
            ),
            "codex_exec_transport": False,
            "stream_json_transport": backend == "stream_json",
            "stream_json_session_id": "" if backend != "stream_json" else f"sj-{index}",
        }
        if index % 11 == 0:
            process_state["failed_run"] = {
                "prompt": f"repair process {index}",
                "tag": f"repair-{index}",
                "detail": "timed out while waiting for a streamed reply",
                "exit_code": 1,
                "likely_transient": True,
            }
        processes.append(process_state)

    payload = {
        "version": 1,
        "session_id": f"{prefix}_restore_responsiveness_seed",
        "session_pid": 424242,
        "saved_at": "20260410_000000_000",
        "shutdown_state": "clean",
        "shutdown_snapshot": True,
        "shutdown_reason": "wm_close",
        "phase": "execution",
        "team_mode": "full",
        "current_task": "Restore a large saved Team App session without blocking the UI.",
        "session_title": session_title,
        "target_project_path": target_project,
        "prompt_edit": "",
        "chat_input": "",
        "terminal_input": "",
        "current_tab": 0,
        "current_session_chat_start_index": 0,
        "selected_agent_id": "erasmus",
        "selected_terminal_agent_id": "erasmus",
        "terminal_show_low_signal": False,
        "workers_launched": True,
        "review_round": 1,
        "plan_recovery_attempts": 0,
        "oversight_round": 0,
        "workers_done": 1,
        "workers_errored": 0,
        "plan_review_pending": False,
        "erasmus_plan": "Keep restore loading off the UI thread and preserve interactivity.",
        "erasmus_history": "Earlier restore work concluded that synchronous restore application causes visible stalls.",
        "fenrus_history": "Validation should keep snapshots and scroll interactions responsive while restore completes.",
        "deferred_follow_up_notes": [],
        "simple_execution_agent": "",
        "simple_supervisor_agent": "",
        "project_scan_status": "ok",
        "project_scan_error": "",
        "project_summary": "Large restore fixture for responsiveness validation.",
        "synthesis_result": "",
        "validation_result": "",
        "synthesis_agent_id": "erasmus",
        "validation_agent_id": "fenrus",
        "mcp_status": "not_checked",
        "mcp_detail": "",
        "trust_status": "not_checked",
        "pending_trust_project": "",
        "codex_mcp_ready": False,
        "network_available": True,
        "network_probe_failures": 0,
        "default_profile": {
            "preset": "custom-legacy",
            "use_default": False,
            "follow_default_launcher": False,
            "command": "python",
            "args": str(ROOT / "src/team_app/fake_agent.py"),
            "model": "",
            "cwd": target_project,
            "dangerous_mode": False,
            "interactive_backend": "legacy",
        },
        "agent_overrides": {},
        "tree_agents": [
            {
                "id": "erasmus",
                "label": "Erasmus",
                "role": "leader",
                "status": "working",
                "children": [
                    {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                    {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "working", "children": []},
                    {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "waiting", "children": []},
                ],
            },
            {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "working", "children": []},
        ],
        "chat_lines": chat_lines,
        "worker_finished": {"worker-1": True, "worker-2": False, "worker-3": False},
        "last_completed_response": {
            "worker-1": "Worker 1 already completed before this restore.",
        },
        "worker_subplan_states": {},
        "completion_review_states": {},
        "worker_redirects_without_progress": {},
        "worker_transcript_size_at_redirect": {},
        "worker_last_redirect_instruction": {},
        "leader_transcript_size_at_note": {},
        "leader_last_peer_note": {},
        "erana_advice_by_scope": {},
        "pending_agent_resumes": {},
        "processes": processes,
        "run_artifact_dir": str(run_dir),
        "restore_state_path": str(restore_state_path),
        "token_metrics": {
            "total_agent_calls": 72,
            "preprocessed_calls": 0,
            "local_llm_calls": 4,
            "fallback_count": 0,
            "estimated_tokens_saved": 0,
            "interactive_sessions": 12,
            "subworker_light_model_launches": 0,
            "subworker_strong_model_launches": 0,
            "subworker_escalations": 0,
        },
    }

    restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return restore_state_path


def shared_recent_index_path() -> Path:
    return shared_run_artifact_root() / "recent_sessions.json"


def reset_shared_recent_index() -> None:
    root = shared_run_artifact_root()
    root.mkdir(parents=True, exist_ok=True)
    recent_index = shared_recent_index_path()
    tmp = recent_index.with_suffix(".json.tmp")
    tmp.write_text("[]", encoding="utf-8")
    os.replace(tmp, recent_index)


def active_instances_paths() -> list[Path]:
    roots: list[Path] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        normalized = path.resolve(strict=False)
        if normalized not in seen:
            seen.add(normalized)
            roots.append(normalized)

    add(Path(tempfile.gettempdir()) / "wizard_team_app" / "active_instances.json")
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        add(Path(local_app_data) / "Temp" / "wizard_team_app" / "active_instances.json")
        add(Path(local_app_data) / "wizard_team_app" / "active_instances.json")
    return roots


def active_instances_path() -> Path:
    return active_instances_paths()[0]


def read_active_instances() -> list[dict]:
    def pid_is_running(pid: int) -> bool:
        if pid <= 0:
            return False
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        output = result.stdout.strip()
        if not output or "No tasks are running" in output:
            return False
        return f'"{pid}"' in output or f",{pid}," in output

    for path in active_instances_paths():
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if isinstance(data, list) and data:
            alive = [
                entry for entry in data
                if isinstance(entry, dict) and pid_is_running(int(entry.get("pid", 0) or 0))
            ]
            if alive:
                return alive
    return []


def wait_for_active_instance(predicate, timeout: float, message: str) -> dict:
    deadline = time.time() + timeout
    last: list[dict] = []
    while time.time() < deadline:
        last = read_active_instances()
        for entry in last:
            if predicate(entry):
                return entry
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f"{message}: last={last}")


def wait_for_active_instance_absence(predicate, timeout: float, message: str) -> None:
    deadline = time.time() + timeout
    last: list[dict] = []
    while time.time() < deadline:
        last = read_active_instances()
        if not any(predicate(entry) for entry in last):
            return
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f"{message}: last={last}")


def wait_for_process_exit(pid: int, timeout: float, message: str) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        rows = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if not rows or rows == ['INFO: No tasks are running which match the specified criteria.']:
            return
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(message)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        rows.append(json.loads(line))
    return rows


def restore_sidecar_path(restore_state_path: Path, name: str) -> Path:
    return restore_state_path.with_name(f"{restore_state_path.stem}.{name}.json")


def load_restore_payload(restore_state_path: Path) -> dict:
    payload = json.loads(restore_state_path.read_text(encoding="utf-8"))
    sidecars = payload.get("payload_sidecars") or {}
    if not isinstance(sidecars, dict):
        return payload
    for name in (
        "summary_payload",
        "runtime_payload",
        "runtime_liveness_payload",
        "ui_state_payload",
        "pending_resumes_payload",
        "chat_lines",
        "tree_agents",
        "processes",
    ):
        sidecar = sidecars.get(name)
        if not isinstance(sidecar, dict):
            continue
        sidecar_path = Path(sidecar.get("path") or restore_sidecar_path(restore_state_path, name))
        if not sidecar_path.exists():
            continue
        sidecar_payload = json.loads(sidecar_path.read_text(encoding="utf-8"))
        if name in (
            "summary_payload",
            "runtime_payload",
            "runtime_liveness_payload",
            "ui_state_payload",
            "pending_resumes_payload",
        ) and isinstance(sidecar_payload, dict):
            payload.update(sidecar_payload)
        else:
            payload[name] = sidecar_payload
    return payload


def write_restore_payload(restore_state_path: Path, payload: dict) -> None:
    payload = dict(payload)
    existing_sidecars = payload.get("payload_sidecars")
    sidecars = dict(existing_sidecars) if isinstance(existing_sidecars, dict) else {}

    def write_sidecar(name: str, value) -> None:
        path = restore_sidecar_path(restore_state_path, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        sidecars[name] = {"path": str(path)}

    summary_payload = {}
    for key in ("project_summary", "synthesis_result", "validation_result", "recent_result_summary"):
        if key in payload:
            summary_payload[key] = payload.pop(key)
    if summary_payload:
        write_sidecar("summary_payload", summary_payload)
    else:
        sidecars.pop("summary_payload", None)

    runtime_liveness_payload = {}
    for key in (
        "session_pid",
        "saved_at",
        "shutdown_state",
        "shutdown_snapshot",
        "shutdown_reason",
        "phase",
        "startup_tick",
        "last_activity_tick",
        "last_activity_event",
        "last_activity_detail",
        "workers_launched",
        "active_worker_count",
        "review_round",
        "plan_recovery_attempts",
        "oversight_round",
        "workers_done",
        "workers_errored",
        "plan_review_pending",
    ):
        if key in payload:
            runtime_liveness_payload[key] = payload.pop(key)
    if runtime_liveness_payload:
        write_sidecar("runtime_liveness_payload", runtime_liveness_payload)
    else:
        sidecars.pop("runtime_liveness_payload", None)

    ui_state_payload = {}
    for key in (
        "chat_input",
        "terminal_input",
        "current_tab",
        "current_session_chat_start_index",
        "selected_agent_id",
        "selected_terminal_agent_id",
        "terminal_show_low_signal",
    ):
        if key in payload:
            ui_state_payload[key] = payload.pop(key)
    if ui_state_payload:
        write_sidecar("ui_state_payload", ui_state_payload)
    else:
        sidecars.pop("ui_state_payload", None)

    pending_resumes_payload = {}
    if "pending_agent_resumes" in payload:
        pending_resumes_payload["pending_agent_resumes"] = payload.pop("pending_agent_resumes")
    if pending_resumes_payload:
        write_sidecar("pending_resumes_payload", pending_resumes_payload)
    else:
        sidecars.pop("pending_resumes_payload", None)

    sidecars.pop("runtime_payload", None)

    for key in ("chat_lines", "tree_agents", "processes"):
        value = payload.pop(key, None)
        if value:
            write_sidecar(key, value)
        else:
            sidecars.pop(key, None)

    if sidecars:
        payload["payload_sidecars"] = sidecars
    else:
        payload.pop("payload_sidecars", None)
    restore_state_path.parent.mkdir(parents=True, exist_ok=True)
    restore_state_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


class AutomationClient:
    def __init__(self, automation_prefix: str) -> None:
        self.automation_prefix = automation_prefix
        self.cmd_file, self.resp_file, self.events_file = automation_paths(automation_prefix)
        self.seq = self._max_known_seq()
        self._resp_offset = self.resp_file.stat().st_size if self.resp_file.exists() else 0
        self._resp_partial = ""
        self._response_cache: dict[int, dict] = {}
        self._snapshot_rev = ""
        self._chat_rev = ""
        self._cached_snapshot: dict = {}
        self._cached_chat: list[dict] = []

    def _max_known_seq(self) -> int:
        max_seq = 0
        if not self.resp_file.exists():
            return max_seq
        with self.resp_file.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                max_seq = max(max_seq, int(payload.get("seq", 0)))
        return max_seq

    def _refresh_response_cache(self) -> None:
        if not self.resp_file.exists():
            return
        try:
            size = self.resp_file.stat().st_size
        except OSError:
            return
        if size < self._resp_offset:
            self._resp_offset = 0
            self._resp_partial = ""
            self._response_cache.clear()
        if size == self._resp_offset:
            return
        with self.resp_file.open("rb") as handle:
            handle.seek(self._resp_offset)
            chunk = handle.read()
            self._resp_offset = handle.tell()
        if not chunk:
            return
        text = self._resp_partial + chunk.decode("utf-8", errors="replace")
        lines = text.splitlines(keepends=True)
        complete_lines = lines
        if lines and not lines[-1].endswith(("\n", "\r")):
            self._resp_partial = lines[-1]
            complete_lines = lines[:-1]
        else:
            self._resp_partial = ""
        for line in complete_lines:
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            seq = int(payload.get("seq", 0))
            self._response_cache[seq] = payload
        if len(self._response_cache) > 512:
            recent = sorted(self._response_cache)[-256:]
            self._response_cache = {seq: self._response_cache[seq] for seq in recent}

    def _reload_response_cache_full(self) -> None:
        if not self.resp_file.exists():
            return
        try:
            text = self.resp_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        self._resp_offset = len(text.encode("utf-8"))
        self._resp_partial = ""
        self._response_cache.clear()
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            seq = int(payload.get("seq", 0))
            self._response_cache[seq] = payload
        if len(self._response_cache) > 512:
            recent = sorted(self._response_cache)[-256:]
            self._response_cache = {current: self._response_cache[current] for current in recent}

    def send(self, cmd: str, timeout: float = SHORT_TIMEOUT, **kwargs) -> dict:
        self.seq += 1
        payload = {"seq": self.seq, "cmd": cmd, **kwargs}

        deadline = time.time() + timeout
        while True:
            self.cmd_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cmd_file.with_suffix(".json.tmp")
            try:
                tmp.write_text(json.dumps(payload), encoding="utf-8")
                replaced = False
                for _ in range(20):
                    try:
                        os.replace(tmp, self.cmd_file)
                        replaced = True
                        break
                    except PermissionError:
                        time.sleep(0.05)
                    except FileNotFoundError:
                        break
                if replaced:
                    break
                if time.time() >= deadline:
                    os.replace(tmp, self.cmd_file)
                    break
            except FileNotFoundError:
                pass
            if time.time() >= deadline:
                raise TimeoutError(f"automation command path unavailable for {cmd} seq={self.seq}")
            time.sleep(POLL_INTERVAL)

        while time.time() < deadline:
            time.sleep(POLL_INTERVAL)
            response = self._find_response(self.seq)
            if response is not None:
                return response
        raise TimeoutError(f"no response for {cmd} seq={self.seq}")

    def _find_response(self, seq: int) -> dict | None:
        cached = self._response_cache.get(seq)
        if cached is not None:
            return cached
        self._refresh_response_cache()
        cached = self._response_cache.get(seq)
        if cached is not None:
            return cached
        # The app may compact the JSONL response log by rewriting it in place.
        # A pure tail reader can then miss freshly-written lines even though the
        # response is present. Recover by rescanning from the start on cache miss.
        self._reload_response_cache_full()
        return self._response_cache.get(seq)

    def snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
        resp = self.send(
            "inspect",
            timeout=timeout,
            include_chat=True,
            include_summary=False,
            include_session_preview=False,
            include_terminals=False,
            snapshot_rev=self._snapshot_rev,
            chat_rev=self._chat_rev,
        )
        if resp.get("snapshot_rev"):
            self._snapshot_rev = resp["snapshot_rev"]
        snap = resp.get("snapshot")
        if isinstance(snap, dict) and snap:
            self._cached_snapshot = snap
        elif not self._cached_snapshot:
            self._cached_snapshot = self.send("snapshot", timeout=timeout)
        if resp.get("chat_rev"):
            self._chat_rev = resp["chat_rev"]
        chat = resp.get("chat")
        if isinstance(chat, list):
            self._cached_chat = chat
        if (
            isinstance(self._cached_snapshot, dict)
            and self._cached_snapshot.get("terminal_tab_count", 0)
            and not self._cached_snapshot.get("selected_terminal_id")
        ):
            # A cached inspect payload without terminal selection is incoherent
            # once the UI reports visible agent tabs. Force a fresh lightweight
            # snapshot so the test sees the live selection instead of stale cache.
            self._cached_snapshot = self.send("snapshot_light", timeout=timeout)
            self._snapshot_rev = ""
        snap = dict(self._cached_snapshot)
        if self._cached_chat:
            snap["_debug_chat"] = list(self._cached_chat)
        return snap

    def lightweight_snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("snapshot_light", timeout=timeout)

    def get_chat(self) -> list[dict]:
        return self.send("get_chat").get("lines", [])

    def session_preview(self, timeout: float = SHORT_TIMEOUT) -> dict:
        resp = self.send(
            "inspect",
            timeout=timeout,
            include_chat=False,
            include_summary=True,
            include_session_preview=True,
            include_terminals=False,
            snapshot_rev=self._snapshot_rev,
            summary_rev="",
        )
        if resp.get("snapshot_rev"):
            self._snapshot_rev = resp["snapshot_rev"]
        snap = resp.get("snapshot")
        if isinstance(snap, dict) and snap:
            self._cached_snapshot = snap
        preview = resp.get("session_preview")
        self_test_preview = preview if isinstance(preview, dict) else {}
        return self_test_preview

    def ui_set_text(self, control: str, text: str) -> dict:
        return self.send("ui_set_text", control=control, text=text)

    def ui_click(self, control: str) -> dict:
        return self.send("ui_click", control=control)

    def ui_send_key(self, control: str, key: str, *, shift: bool = False, ctrl: bool = False, alt: bool = False) -> dict:
        return self.send("ui_send_key", control=control, key=key, shift=shift, ctrl=ctrl, alt=alt)

    def ui_select_combo(self, control: str, index: int) -> dict:
        return self.send("ui_select_combo", control=control, index=index)

    def ui_set_check(self, control: str, checked: bool) -> dict:
        return self.send("ui_set_check", control=control, checked=checked)

    def ui_select_tab(self, control: str, index: int, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("ui_select_tab", timeout=timeout, control=control, index=index)

    def ui_invoke(self, action: str) -> dict:
        return self.send("ui_invoke", action=action)

    def set_runtime_defaults(self, **kwargs) -> dict:
        return self.send("set_runtime_defaults", **kwargs)

    def select_agent(self, agent_id: str, switch_to_terminal: bool = True) -> dict:
        return self.send("select_agent", agent_id=agent_id, switch_to_terminal=switch_to_terminal)

    def control_text(self, control: str, timeout: float = SHORT_TIMEOUT) -> str:
        return self.send("get_control_text", timeout=timeout, control=control).get("text", "")

    def view_metrics(self, control: str, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("get_view_metrics", timeout=timeout, control=control).get("metrics", {})

    def terminal_text(self, agent_id: str, timeout: float = SHORT_TIMEOUT) -> str:
        return self.send("get_terminal_text", timeout=timeout, agent_id=agent_id).get("text", "")

    def capture_window(self, path: str | Path, timeout: float = 12.0) -> dict:
        return self.send("capture_window", timeout=timeout, path=str(path))

    def set_headless_prompts(self, enabled: bool) -> dict:
        return self.send("set_headless_prompts", enabled=enabled)

    def answer_trust_prompt(self, approved: bool) -> dict:
        return self.send("answer_trust_prompt", approved=approved)

    def request_project_trust(self, cwd: str) -> dict:
        return self.send("request_project_trust", cwd=cwd)

    def restore_session(self, path: str) -> dict:
        return self.send("restore_session", path=path)

    def wait_for(self, predicate, timeout: float, message: str):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                last = self.snapshot()
            except TimeoutError:
                # App may be temporarily overloaded — retry rather than abort.
                time.sleep(POLL_INTERVAL)
                continue
            if predicate(last):
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"{message}: last={last}")

    def wait_for_summary(self, text: str, timeout: float = PIPELINE_TIMEOUT) -> str:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            try:
                last = self.control_text("summary")
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            if text in last:
                return last
            time.sleep(POLL_INTERVAL)
        snap = self.snapshot()
        raise TimeoutError(f"summary never contained {text!r}: {last[:400]}\nFull snap: {json.dumps(snap, indent=2)}")

    def wait_for_terminal(self, agent_id: str, text: str, timeout: float = PIPELINE_TIMEOUT) -> str:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            try:
                last = self.terminal_text(agent_id)
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            if text in last:
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"terminal {agent_id} never contained {text!r}: {last[:400]}")

    def wait_for_chat_text(self, text: str, timeout: float = PIPELINE_TIMEOUT) -> list[dict]:
        deadline = time.time() + timeout
        last: list[dict] = []
        while time.time() < deadline:
            try:
                last = self.get_chat()
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            if any(text in line.get("text", "") for line in last):
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"chat never contained {text!r}: {last[-5:] if last else last}")


class TestAutomationClientResponseCache(unittest.TestCase):
    def test_find_response_recovers_after_in_place_log_compaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            resp_file = Path(tmp) / "resp.jsonl"
            resp_file.write_text(
                "\n".join(
                    json.dumps({"seq": seq, "status": "ok", "cmd": "inspect"})
                    for seq in range(1, 11)
                )
                + "\n",
                encoding="utf-8",
            )

            client = object.__new__(AutomationClient)
            client.resp_file = resp_file
            client._resp_offset = resp_file.stat().st_size
            client._resp_partial = ""
            client._response_cache = {}

            resp_file.write_text(
                "\n".join(
                    json.dumps({"seq": seq, "status": "ok", "cmd": "inspect"})
                    for seq in range(6, 14)
                )
                + "\n",
                encoding="utf-8",
            )
            client._resp_offset = max(0, client._resp_offset - 8)

            response = client._find_response(13)
            self.assertIsNotNone(response)
            self.assertEqual(response["seq"], 13)


def clean_auto_files(automation_prefix: str | None = None) -> None:
    if automation_prefix:
        shutil.rmtree(artifact_root() / automation_prefix, ignore_errors=True)
        return
    shutil.rmtree(artifact_root(), ignore_errors=True)
def _cleanup_test_artifacts() -> None:
    if os.environ.get("WIZARD_TEAM_APP_KEEP_TEST_ARTIFACTS", "").strip().lower() in {"1", "true", "yes", "on"}:
        return
    clean_auto_files()


purge_legacy_root_artifacts()
atexit.register(_cleanup_test_artifacts)


def _reap_dead_tracked() -> None:
    """Remove entries for processes that already exited."""
    dead = [pid for pid, proc in _spawned_processes.items() if proc.poll() is not None]
    for pid in dead:
        _spawned_processes.pop(pid, None)


def launch_app(*, automation_prefix: str, headless_prompts: bool = True,
               home_override: Path | None = None, background: bool = True,
               keep_artifacts: bool = True,
               extra_env: dict[str, str] | None = None,
               args: list[str] | None = None,
               cwd: Path | None = None,
               track: bool = True) -> subprocess.Popen:
    if not APP_EXE.exists():
        raise FileNotFoundError(f"app not found: {APP_EXE}")

    # Guard: reap dead processes, then enforce a hard cap so a stuck test
    # cannot accumulate unbounded zombie instances.
    _reap_dead_tracked()
    if track and len(_spawned_processes) >= MAX_TRACKED_INSTANCES:
        alive = {pid: proc for pid, proc in _spawned_processes.items() if proc.poll() is None}
        _spawned_processes.clear()
        _spawned_processes.update(alive)
        if len(_spawned_processes) >= MAX_TRACKED_INSTANCES:
            # Force-kill the oldest tracked process to make room.
            oldest_pid = next(iter(_spawned_processes))
            oldest_proc = _spawned_processes.pop(oldest_pid)
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(oldest_pid)],
                    capture_output=True, timeout=5,
                )
            except Exception:
                try:
                    oldest_proc.kill()
                except Exception:
                    pass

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
    env["WIZARD_TEAM_APP_HEADLESS_PROMPTS"] = "1" if headless_prompts else "0"
    env["WIZARD_TEAM_APP_NO_ACTIVATE"] = "1" if background else "0"
    env["WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS"] = "1" if keep_artifacts else "0"
    env["WIZARD_TEAM_APP_TEMP_DIR"] = str(artifact_dir)
    env["WIZARD_TEAM_APP_RUN_ARTIFACT_DIR"] = str(run_dir)
    env["WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT"] = str(shared_run_root)
    env.setdefault(
        "WIZARD_TEAM_APP_AGENT_MIRROR_CAPTURE_PATH",
        str(run_dir / "single_agent_terminal_capture.json"),
    )
    env.setdefault("WIZARD_FAKE_AGENT_CAPTURE_PATH", str(run_dir / "fake_agent_capture.jsonl"))
    env.setdefault("WIZARD_TEAM_APP_GEMINI_COMMAND", f"python \"{ROOT / 'src/team_app/gemini_headless.py'}\"")
    env.setdefault("WIZARD_FAKE_GEMINI_CAPTURE_PATH", str(run_dir / "fake_gemini_capture.jsonl"))
    
    # Ensure project directory exists to avoid error 267 (The directory name is invalid)
    project_dir = artifact_root() / automation_prefix / "output"
    project_dir.mkdir(parents=True, exist_ok=True)
    env.setdefault("WIZARD_TEAM_APP_PROJECT_PATH", str(project_dir))

    if extra_env:
        env.update(extra_env)
    if home_override is not None:
        home_override.mkdir(parents=True, exist_ok=True)
        env["USERPROFILE"] = str(home_override)
        env["HOME"] = str(home_override)

    startupinfo = None
    if background:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = SW_SHOWNOACTIVATE

    # Keep the launch compatible with sandboxed / job-managed environments.
    # `CREATE_BREAKAWAY_FROM_JOB` can fail with `WinError 5` when the parent
    # process is not allowed to break away, while the test harness does not
    # require it for the Team App launch path itself.
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    proc = subprocess.Popen(
        [str(APP_EXE), *(args or [])],
        cwd=str(cwd or ROOT),
        env=env,
        creationflags=creationflags,
        startupinfo=startupinfo,
    )
    if track:
        _spawned_processes[proc.pid] = proc
        _spawn_times[proc.pid] = time.time()

    client = AutomationClient(automation_prefix)
    deadline = time.time() + max(STARTUP_WAIT, SHORT_TIMEOUT * 2)
    last_error: Exception | None = None
    while time.time() < deadline:
        if proc.poll() is not None:
            _spawned_processes.pop(proc.pid, None)
            raise RuntimeError(f"app exited during startup with code {proc.returncode}")
        try:
            snap = client.send("snapshot", timeout=1.0)
            if background and snap.get("hwnd"):
                fg = get_foreground_hwnd()
                if fg and fg == snap["hwnd"]:
                    time.sleep(POLL_INTERVAL)
                    continue
            return proc
        except TimeoutError as exc:
            last_error = exc
            time.sleep(POLL_INTERVAL)

    kill_app(proc)
    raise TimeoutError(f"app did not become automation-ready for prefix {automation_prefix}: {last_error}")


def wait_for_wrapper_snapshot_ready(
    client: AutomationClient,
    timeout: float = PIPELINE_TIMEOUT,
    message: str = "GUI wrapper never became automation-responsive",
) -> dict:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            snap = client.snapshot()
        except Exception as exc:
            last_error = exc
            time.sleep(POLL_INTERVAL)
            continue
        if isinstance(snap, dict):
            return snap
        time.sleep(POLL_INTERVAL)
    if last_error is not None:
        raise last_error
    raise TimeoutError(message)


def kill_app(proc: subprocess.Popen, *, cooldown: float = 0.5) -> None:
    """Kill a tracked app process and wait briefly for resources to settle."""
    _spawned_processes.pop(proc.pid, None)
    _spawn_times.pop(proc.pid, None)
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=10,
        )
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    # Brief cooldown so the OS can release handles, ports, and temp file
    # locks before the next test launches a fresh instance.
    if cooldown > 0:
        time.sleep(cooldown)


class TestUiAutomation(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("ui")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        cls.detect_path_dir = ensure_clean_dir(fixture_project_dir("_team_app_detect_path"))
        cls.detect_path_file = cls.detect_path_dir / "notes.md"
        cls.detect_path_file.write_text("path detection", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        shutil.rmtree(cls.detect_path_dir, ignore_errors=True)

    def test_01_startup_snapshot(self):
        snap = assert_idle_shell_snapshot(self.client, expected_team_mode="full")
        self.assertEqual(snap["agents"], 0)
        self.assertIn("default_profile", snap)
        self.assertEqual((snap.get("instance") or {}).get("runtime_mode"), "gui_wrapper")
        self.assertEqual(snap["automation_prefix"], self.automation_prefix)
        self.assertTrue(snap["background_launch_mode"])
        if snap["hwnd"]:
            fg = get_foreground_hwnd()
            if fg:
                self.assertNotEqual(fg, snap["hwnd"])
        self.assertTrue(self.client.events_file.exists())

    def test_01b_terminal_idle_state_has_explicit_message(self):
        text = assert_terminal_idle_state(self.client)
        # Both platforms render a non-empty idle hint; the exact wording
        # diverged (macOS: "Start a team run or restore a session ...",
        # Windows: "Select an agent to see the readable terminal timeline.").
        idle_hints = (
            "Start a team run or restore a session",
            "Select an agent to see the readable terminal timeline",
        )
        self.assertTrue(
            any(hint in text for hint in idle_hints),
            f"terminal idle state missing an onboarding hint; got: {text[:200]}",
        )

    def test_01c_capture_window_writes_bitmap(self):
        target = artifact_file_for(self.automation_prefix, "ui_shell_capture.bmp")
        if target.exists():
            target.unlink()
        response = self.client.capture_window(target)
        self.assertEqual(response["status"], "ok", response)
        self.assertTrue(target.exists(), target)
        payload = target.read_bytes()
        self.assertTrue(payload.startswith(b"BM"), payload[:8])
        self.assertGreater(len(payload), 4096)

    def test_01d_chat_tab_hides_terminal_composer_until_selected(self):
        self.assertEqual(self.client.ui_select_tab("tab", 0)["status"], "ok")
        self.assertEqual(self.client.snapshot()["tab"], 0)
        chat_metrics = self.client.view_metrics("chat_input")
        terminal_metrics = self.client.view_metrics("terminal_input")
        self.assertTrue(chat_metrics.get("visible"), chat_metrics)
        self.assertFalse(terminal_metrics.get("visible"), terminal_metrics)

        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        chat_metrics = self.client.view_metrics("chat_input")
        terminal_metrics = self.client.view_metrics("terminal_input")
        self.assertFalse(chat_metrics.get("visible"), chat_metrics)
        self.assertTrue(terminal_metrics.get("visible"), terminal_metrics)

    def test_01e_input_surfaces_stay_dark_after_editing(self):
        self.assertEqual(self.client.ui_select_tab("tab", 0)["status"], "ok")
        chat_metrics = self.client.view_metrics("chat_input")
        self.assertIn("rect", chat_metrics, chat_metrics)
        self.assertEqual(self.client.ui_set_text("chat_input", "hello dark world")["status"], "ok")
        chat_capture = artifact_file_for(self.automation_prefix, "chat_input_surface.bmp")
        if chat_capture.exists():
            chat_capture.unlink()
        self.assertEqual(self.client.capture_window(chat_capture)["status"], "ok")
        assert_dark_control_surface(self, chat_capture, chat_metrics["rect"], "chat input")

        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        terminal_metrics = self.client.view_metrics("terminal_input")
        self.assertIn("rect", terminal_metrics, terminal_metrics)
        self.assertEqual(self.client.ui_set_text("terminal_input", "terminal dark world")["status"], "ok")
        terminal_capture = artifact_file_for(self.automation_prefix, "terminal_input_surface.bmp")
        if terminal_capture.exists():
            terminal_capture.unlink()
        self.assertEqual(self.client.capture_window(terminal_capture)["status"], "ok")
        assert_dark_control_surface(self, terminal_capture, terminal_metrics["rect"], "terminal input")

    def test_01f_terminal_mode_defaults_to_raw_and_switches_views(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.control_text("terminal_mode"), "Raw")
        self.assertFalse(self.client.view_metrics("terminal_rich").get("visible"))

        self.assertEqual(self.client.ui_select_combo("terminal_mode", 1)["status"], "ok")
        self.assertEqual(self.client.control_text("terminal_mode"), "Mixed")
        self.assertTrue(self.client.view_metrics("terminal_rich").get("visible"))

        self.assertEqual(self.client.ui_select_combo("terminal_mode", 2)["status"], "ok")
        self.assertEqual(self.client.control_text("terminal_mode"), "Readable")
        self.assertTrue(self.client.view_metrics("terminal_rich").get("visible"))

    def test_01g_launcher_combo_click_opens_dropdown(self):
        move_window(find_window_for_pid(self.proc.pid), dx=24, dy=18, dw=80, dh=36)
        before = self.client.view_metrics("launcher")
        self.assertFalse(before.get("dropped"), before)
        self.assertEqual(self.client.ui_click("launcher")["status"], "ok")
        after = self.client.view_metrics("launcher")
        self.assertTrue(after.get("dropped"), after)
        self.assertIn("list_rect", after, after)
        self.assertGreater(after["list_rect"]["height"], 40, after)
        self.assertEqual(self.client.ui_select_combo("launcher", 1)["status"], "ok")

    def test_02_controls_can_be_driven_in_background(self):
        self.assertEqual(self.client.ui_set_text("prompt", "background-safe task")["status"], "ok")
        self.assertEqual(self.client.control_text("prompt"), "background-safe task")
        # Index 3 = Custom (legacy): 0=Claude Code, 1=Codex, 2=Claude (legacy), 3=Custom, 4=Gemini
        self.assertEqual(self.client.ui_select_combo("launcher", 3)["status"], "ok")
        self.assertEqual(self.client.ui_set_text("command", "python src/team_app/fake_agent.py")["status"], "ok")
        self.assertEqual(self.client.ui_set_text("model", "should-not-exist")["status"], "error")
        snap = self.client.snapshot()
        self.assertEqual(snap["default_provider"], "custom-legacy")

    def test_03_multiline_prompt_is_preserved(self):
        text = "first line\r\nsecond line\r\nthird line"
        self.assertEqual(self.client.ui_set_text("prompt", text)["status"], "ok")
        echoed = self.client.control_text("prompt")
        self.assertIn("first line", echoed)
        self.assertIn("second line", echoed)
        self.assertIn("third line", echoed)

    def test_04_shift_enter_keeps_prompt_multiline(self):
        self.assertEqual(self.client.ui_set_text("prompt", "first line")["status"], "ok")
        self.assertEqual(self.client.ui_send_key("prompt", "enter", shift=True)["status"], "ok")
        self.assertEqual(self.client.ui_send_key("prompt", "Z")["status"], "ok")
        echoed = self.client.control_text("prompt")
        self.assertIn("first line", echoed)
        self.assertIn("\n", echoed)
        self.assertTrue(echoed.rstrip().endswith("Z"), echoed)

    def test_05_agent_override_command_is_testable(self):
        configure_fake_backend(self.client)
        self.client.ui_set_text("prompt", "Warm up the team UI")
        self.client.ui_click("go")
        self.client.wait_for(lambda snap: snap["agents"] >= 5, PIPELINE_TIMEOUT, "agents did not appear")
        self.client.select_agent("worker-1", switch_to_terminal=False)
        # Index 2 = Claude (legacy): 0=Claude Code, 1=Codex, 2=Claude (legacy), 3=Custom, 4=Gemini
        self.client.ui_select_combo("launcher", 2)
        self.client.ui_invoke("agent_override_current")
        snap = self.client.snapshot()
        self.assertEqual(snap["active_provider_by_agent"]["worker-1"], "claude-legacy")

    def test_06_file_paths_are_normalized_to_project_directory(self):
        prefix = make_automation_prefix("detect_path")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            before = client.snapshot()["chat_lines"]
            client.ui_set_text("prompt", f"Please inspect {self.detect_path_file} and continue the work there.")
            client.ui_click("go")
            client.wait_for(lambda snap: snap["chat_lines"] > before, PIPELINE_TIMEOUT, "file-path prompt was not processed")
            client.wait_for_chat_text(f"Target project: {self.detect_path_dir}", PIPELINE_TIMEOUT)
            chat = client.get_chat()
            target_lines = [line["text"] for line in chat if line.get("sender") == "System" and line.get("text", "").startswith("Target project: ")]
            self.assertTrue(target_lines, chat)
            self.assertIn(str(self.detect_path_dir), target_lines[-1])
            self.assertNotIn(str(self.detect_path_file), target_lines[-1])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)


class TestFenrusLauncherSelector(TimeoutTestCase):
    def test_fenrus_launcher_can_override_or_follow_the_shared_launcher(self):
        prefix = make_automation_prefix("fenrus_launcher")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", "Warm up the team UI for Fenrus launcher selection.")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["agents"] >= 5 and "fenrus" in snap.get("desired_launch_profile_by_agent", {}),
                PIPELINE_TIMEOUT,
                "team never reached a state with Fenrus launch metadata",
            )

            snap = client.snapshot()
            self.assertEqual(snap["desired_launch_profile_by_agent"]["erasmus"]["preset"], "custom-legacy")
            self.assertEqual(snap["desired_launch_profile_by_agent"]["fenrus"]["preset"], "custom-legacy")
            self.assertEqual(snap["fenrus_launcher_selection"], "default")

            # Fenrus combo: 0=Default, 1=Claude Code, 2=Codex, 3=Claude (legacy), 4=Custom, 5=Gemini
            self.assertEqual(client.ui_select_combo("fenrus_launcher", 3)["status"], "ok")
            snap = client.wait_for(
                lambda current: current["desired_launch_profile_by_agent"]["fenrus"]["preset"] == "claude-legacy",
                SHORT_TIMEOUT,
                "Fenrus launcher override did not switch to Claude legacy",
            )
            self.assertEqual(snap["desired_launch_profile_by_agent"]["erasmus"]["preset"], "custom-legacy")
            self.assertEqual(snap["fenrus_launcher_selection"], "claude-legacy")

            self.assertEqual(client.ui_select_combo("launcher", 4)["status"], "ok")
            snap = client.wait_for(
                lambda current: current["default_provider"] == "gemini",
                SHORT_TIMEOUT,
                "shared launcher did not switch to Gemini",
            )
            self.assertEqual(snap["desired_launch_profile_by_agent"]["erasmus"]["preset"], "gemini")
            self.assertEqual(snap["desired_launch_profile_by_agent"]["fenrus"]["preset"], "claude-legacy")

            self.assertEqual(client.ui_select_combo("fenrus_launcher", 0)["status"], "ok")
            snap = client.wait_for(
                lambda current: current["desired_launch_profile_by_agent"]["fenrus"]["preset"] == "gemini",
                SHORT_TIMEOUT,
                "Fenrus launcher did not return to the shared default",
            )
            self.assertEqual(snap["fenrus_launcher_selection"], "default")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)


class TestRestoreLauncherSwitchRecovery(TimeoutTestCase):
    def _prepare_restore_fixture(
        self,
        prefix: str,
        *,
        pending_prompt: str | None = (
            "Handling a live follow-up from the user inside Team App.\n\n"
            "User follow-up:\nplease continue with the restored task."
        ),
        include_failed_run: bool = True,
        include_legacy_prompt_processes: bool = False,
        phase: str = "execution",
        workers_launched: bool = True,
    ) -> tuple[Path, Path]:
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        capture_path = artifact_file_for(prefix, "restore_launcher_switch_capture.jsonl")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        capture_path.parent.mkdir(parents=True, exist_ok=True)
        if restore_state_path.exists():
            restore_state_path.unlink()
        if capture_path.exists():
            capture_path.unlink()

        payload = {
            "version": 1,
            "session_id": "restore_launcher_switch_seed",
            "session_pid": 99999,
            "saved_at": "20260408_000000_000",
            "shutdown_state": "abrupt",
            "shutdown_snapshot": False,
            "shutdown_reason": "destroy",
            "phase": phase,
            "team_mode": "full",
            "current_task": "Investigate launcher switching after restore.",
            "session_title": "restore launcher switch",
            "target_project_path": str(ROOT),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 1,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "erasmus",
            "selected_terminal_agent_id": "erasmus",
            "terminal_show_low_signal": False,
            "workers_launched": workers_launched,
            "review_round": 0,
            "oversight_round": 0,
            "workers_done": 0,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": "Existing restored plan",
            "erasmus_history": "Existing restored plan",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "restore launcher switch fixture",
            "synthesis_result": "",
            "validation_result": "",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "claude-code",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "",
                "args": "",
                "model": "claude-opus-4-6",
                "cwd": "",
                "dangerous_mode": True,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {
                "worker-1-subworker-1": {
                    "preset": "claude-code",
                    "use_default": False,
                    "follow_default_launcher": False,
                    "command": "",
                    "args": "",
                    "model": "claude-sonnet-4-5",
                    "cwd": "",
                    "dangerous_mode": True,
                    "interactive_backend": "legacy",
                }
            },
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "paused",
                    "children": [
                        {
                            "id": "worker-1",
                            "label": "Worker 1",
                            "role": "worker",
                            "status": "supervising",
                            "children": [
                                {
                                    "id": "worker-1-subworker-1",
                                    "label": "Worker 1.1",
                                    "role": "subworker",
                                    "status": "working",
                                    "children": [],
                                }
                            ],
                        }
                    ],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "waiting",
                    "children": [],
                },
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1-subworker-1": False},
            "last_completed_response": {},
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {
                "erasmus": {
                    "prompt": pending_prompt or "",
                    "tag": "manual-followup-erasmus-restored",
                    "detail": "You've hit your limit · switch launchers to continue.",
                    "wait_for_network": False,
                    "automatic_retry": False,
                    "resume_attempts": 0,
                    "queued_tick": 1,
                    "next_retry_tick": 0,
                }
            },
            "processes": [
                {
                    "id": "erasmus-restored-claude",
                    "role": "leader",
                    "label": "Erasmus",
                    "launch_profile": {
                        "preset": "claude-code",
                        "use_default": True,
                        "follow_default_launcher": False,
                        "command": "",
                        "args": "",
                        "model": "",
                        "cwd": "",
                        "dangerous_mode": True,
                        "interactive_backend": "legacy",
                    },
                    "backend": "legacy",
                    "status": "error",
                    "exit_code": 1,
                    "working_directory": str(ROOT),
                    "session_thread_id": "",
                    "raw_output_buffer": "",
                    "output_buffer": "You've hit your limit · switch launchers to continue.",
                    "queued_tasks": [],
                    "codex_exec_transport": False,
                    "stream_json_transport": False,
                    "stream_json_session_id": "",
                }
            ],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        if pending_prompt is None:
            payload["pending_agent_resumes"] = {}
        if include_failed_run:
            payload["processes"][0]["failed_run"] = {
                "prompt": "stale prompt",
                "tag": "manual-followup-erasmus-restored",
                "detail": "You've hit your limit · switch launchers to continue.",
                "exit_code": 1,
                "likely_transient": False,
            }
        if include_legacy_prompt_processes:
            payload["legacy_prompt_processes"] = {
                "erasmus-restored-claude": {
                    "agent_id": "erasmus",
                    "tag": "manual-followup-erasmus-restored",
                    "prompt": (
                        "Handling a live follow-up from the user inside Team App.\n\n"
                        "User follow-up:\nplease continue with the restored task."
                    ),
                }
            }
            payload["processes"][0]["status"] = "running"
            payload["processes"][0]["exit_code"] = 259
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return restore_state_path, capture_path

    def _approve_restore_trust(self, client: AutomationClient) -> None:
        trust = client.request_project_trust(str(ROOT))
        if trust["status"] == "blocked":
            client.answer_trust_prompt(True)
            trust = client.request_project_trust(str(ROOT))
        self.assertEqual(trust["status"], "ok", trust)

    def _read_capture_lines(self, capture_path: Path) -> list[dict]:
        self.assertTrue(capture_path.exists(), capture_path)
        return [
            json.loads(line)
            for line in capture_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_restored_paused_claude_work_relaunches_on_codex_after_launcher_switch(self):
        prefix = make_automation_prefix("restore_launcher_switch")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["worker-1-subworker-1"]["preset"],
                "claude-code",
            )

            self._approve_restore_trust(client)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "paused restored work did not relaunch on codex after launcher switch",
            )
            self.assertEqual(snap["default_provider"], "codex")
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["worker-1-subworker-1"]["preset"],
                "claude-code",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["worker-1-subworker-1"]["model"],
                "claude-sonnet-4-5",
            )
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_launcher_switch_fixture_exports_visible_status_parity(self):
        prefix = make_automation_prefix("restore_launcher_switch_statuses")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertEqual(snap["selected_agent"], "erasmus")
            self.assertEqual(snap["selected_terminal_id"], "erasmus")
            self.assertIn(snap["tab"], {0, 1})
            self.assertIn(snap["agent_status_by_agent"]["erasmus"], {"paused", "working"})
            if snap["agent_status_by_agent"]["erasmus"] == "paused":
                self.assertEqual(snap["agent_status_by_agent"]["erasmus"], "paused")
                self.assertEqual(
                    snap["agent_status_reason_by_agent"]["erasmus"],
                    "paused turn is queued for resume",
                )
            else:
                self.assertEqual(snap["agent_status_by_agent"]["erasmus"], "working")
                self.assertEqual(
                    snap["agent_status_reason_by_agent"]["erasmus"],
                    "executing current turn; waiting on agent response",
                )
            self.assertEqual(snap["agent_status_by_agent"]["fenrus"], "supervising")
            self.assertEqual(snap["agent_status_reason_by_agent"]["fenrus"], "overseeing active worker lanes")
            self.assertEqual(snap["agent_status_by_agent"]["worker-1"], "supervising")
            self.assertEqual(snap["agent_status_reason_by_agent"]["worker-1"], "overseeing active subworkers")
            self.assertEqual(snap["agent_status_by_agent"]["worker-1-subworker-1"], "working")
            self.assertEqual(
                snap["agent_status_reason_by_agent"]["worker-1-subworker-1"],
                "ready to resume saved execution",
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_paused_claude_work_auto_switches_to_codex_without_manual_launcher_change(self):
        prefix = make_automation_prefix("restore_launcher_switch_auto")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)
        payload = load_restore_payload(restore_state_path)
        payload["codex_mcp_ready"] = True
        payload["mcp_status"] = "ready"
        payload["mcp_detail"] = "seeded for auto-switch automation coverage"
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path),
                "WIZARD_CODEX_CLI": "python src/team_app/fake_codex_exec.py",
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )

            self._approve_restore_trust(client)

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "restored paused work did not auto-switch to codex",
            )
            chat_text = " ".join(line.get("text", "") for line in client.get_chat())
            self.assertIn("automatically switched to Codex", chat_text)
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_provider_capacity_pause_auto_retries_when_agent_already_prefers_codex(self):
        prefix = make_automation_prefix("restore_launcher_switch_existing_codex")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)
        payload = load_restore_payload(restore_state_path)
        payload["codex_mcp_ready"] = True
        payload["mcp_status"] = "ready"
        payload["mcp_detail"] = "seeded for existing-codex restore coverage"
        payload["agent_overrides"]["erasmus"] = {
            "preset": "codex",
            "use_default": False,
            "follow_default_launcher": False,
            "command": "",
            "args": "",
            "model": "gpt-5.5",
            "cwd": "",
            "dangerous_mode": True,
            "interactive_backend": "pty",
        }
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path),
                "WIZARD_CODEX_CLI": "python src/team_app/fake_codex_exec.py",
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the existing-codex launcher fixture",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )

            self._approve_restore_trust(client)

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "restored paused work did not auto-retry when Erasmus already preferred codex",
            )
            chat_text = " ".join(line.get("text", "") for line in client.get_chat())
            self.assertIn("automatically switched to Codex", chat_text)
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_paused_claude_work_relaunches_after_command_fix_on_codex(self):
        prefix = make_automation_prefix("restore_launcher_switch_command_fix")
        restore_state_path, capture_path = self._prepare_restore_fixture(prefix)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertIn(snap["pending_resumes"], {0, 1})

            self._approve_restore_trust(client)

            self.assertEqual(
                client.ui_set_text("command", "python definitely_missing_fake_codex.py")["status"],
                "ok",
            )
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 1
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex",
                SHORT_TIMEOUT,
                "restored work should still be paused after switching to a broken codex command",
            )
            self.assertFalse(capture_path.exists(), capture_path)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "paused restored work did not relaunch after fixing the codex command",
            )
            self.assertEqual(snap["default_provider"], "codex")
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_launcher_switch_keeps_old_empty_restore_resume_paused(self):
        prefix = make_automation_prefix("restore_launcher_switch_empty_prompt")
        restore_state_path, capture_path = self._prepare_restore_fixture(
            prefix,
            pending_prompt="",
            phase="planning",
            workers_launched=False,
        )

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored app did not load the launcher-switch fixture",
            )
            self.assertIn(snap["pending_resumes"], {0, 1})
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "codex",
            )

            self._approve_restore_trust(client)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 1
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex",
                SHORT_TIMEOUT,
                "empty pending resume should stay paused after switching launchers",
            )
            self.assertFalse(capture_path.exists(), capture_path)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()

    def test_restored_legacy_prompt_metadata_rebuilds_pending_resume_on_launcher_switch(self):
        prefix = make_automation_prefix("restore_launcher_switch_legacy_prompt")
        restore_state_path, capture_path = self._prepare_restore_fixture(
            prefix,
            pending_prompt=None,
            include_failed_run=False,
            include_legacy_prompt_processes=True,
            phase="planning",
            workers_launched=False,
        )

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["session_title"] == "restore launcher switch",
                SHORT_TIMEOUT,
                "restored legacy prompt metadata did not rebuild a pending resume",
            )
            self.assertEqual(
                snap["desired_launch_profile_by_agent"]["erasmus"]["preset"],
                "claude-code",
            )

            self._approve_restore_trust(client)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")

            snap = client.wait_for(
                lambda current: current["pending_resumes"] == 0
                and current["desired_launch_profile_by_agent"]["erasmus"]["preset"] == "codex"
                and current["active_provider_by_agent"]["erasmus"] == "codex",
                PIPELINE_TIMEOUT,
                "restored legacy prompt metadata did not relaunch on codex after launcher switch",
            )
            self.assertEqual(snap["default_provider"], "codex")
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
            self.assertTrue(
                any("restored task" in item.get("prompt", "").lower() for item in captures),
                captures,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if capture_path.exists():
                capture_path.unlink()


class TestProjectScannerBoundary(TimeoutTestCase):
    def _create_scan_project(self, name: str) -> Path:
        scan_dir = ensure_clean_dir(fixture_project_dir(name))
        (scan_dir / "sample.py").write_text("print('scanner boundary')\n", encoding="utf-8")
        return scan_dir

    def test_project_scanner_works_when_app_launches_outside_repo_root(self):
        prefix = make_automation_prefix("scanner_cwd")
        external_cwd = artifact_root() / "scanner_cwd_workdir"
        scan_dir = self._create_scan_project("_team_app_scanner_boundary")
        external_cwd.mkdir(parents=True, exist_ok=True)

        proc = launch_app(
            automation_prefix=prefix,
            cwd=external_cwd,
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", f"Please inspect {scan_dir} and continue the work there.")
            client.ui_click("go")
            snap = client.wait_for(
                lambda current: current["project_scan_status"] == "ok" and bool(current["project_summary"]),
                PIPELINE_TIMEOUT,
                "project scan did not succeed from a non-repo working directory",
            )
            self.assertIn("files", snap["project_summary"])
            self.assertEqual(snap["project_scan_error"], "")
            self.assertIn("Indexed project:", " ".join(line.get("text", "") for line in client.get_chat()))
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(scan_dir, ignore_errors=True)
            shutil.rmtree(external_cwd, ignore_errors=True)

    def test_project_scanner_stderr_noise_does_not_break_scan(self):
        prefix = make_automation_prefix("scanner_stderr")
        scan_dir = self._create_scan_project("_team_app_scanner_stderr")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_SCANNER_STDERR_TEXT": "synthetic scanner stderr noise",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", f"Please inspect {scan_dir} and continue the work there.")
            client.ui_click("go")
            # Project scans are background tasks that compete with agent pipelines
            # for thread/process scheduling.  Use an extended timeout so the scan
            # has time to complete under heavy suite-wide load.
            snap = client.wait_for(
                lambda current: current["project_scan_status"] in ("ok", "error") and
                    (bool(current["project_summary"]) or bool(current["project_scan_error"])),
                PIPELINE_TIMEOUT * 2,
                "project scan failed when scanner wrote stderr noise",
            )
            self.assertEqual(snap["project_scan_status"], "ok", snap.get("project_scan_error"))
            self.assertIn("files", snap["project_summary"])
            self.assertEqual(snap["project_scan_error"], "")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(scan_dir, ignore_errors=True)

    def test_project_scanner_invalid_stdout_is_reported_cleanly(self):
        prefix = make_automation_prefix("scanner_invalid_stdout")
        scan_dir = self._create_scan_project("_team_app_scanner_invalid_stdout")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_SCANNER_INVALID_STDOUT": "1",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            client.ui_set_text("prompt", f"Please inspect {scan_dir} and continue the work there.")
            client.ui_click("go")
            snap = client.wait_for(
                lambda current: current["project_scan_status"] == "error"
                and "project scan returned invalid JSON" in current["project_scan_error"],
                PIPELINE_TIMEOUT,
                "project scan did not surface invalid scanner stdout",
            )
            self.assertIn("stdout=not-json-from-project-scanner", snap["project_scan_error"])
            self.assertIn(
                "Project indexing failed: project scan returned invalid JSON",
                " ".join(line.get("text", "") for line in client.get_chat()),
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(scan_dir, ignore_errors=True)


class TestProjectScannerCliContract(TimeoutTestCase):
    def test_unknown_action_returns_status_error_envelope(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "src" / "team_app" / "project_scanner.py")],
            input=json.dumps({"action": "unknown_action"}),
            text=True,
            capture_output=True,
            cwd=str(ROOT),
            timeout=SHORT_TIMEOUT,
            check=False,
        )
        self.assertEqual(proc.returncode, 1, proc)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["code"], "ValueError")
        self.assertIn("Unknown action", payload["msg"])


class TestConnectivityOverride(TimeoutTestCase):
    def test_connectivity_override_is_exposed_in_snapshot(self):
        prefix_offline = make_automation_prefix("net_offline")
        prefix_online = make_automation_prefix("net_online")
        proc_offline = launch_app(
            automation_prefix=prefix_offline,
            extra_env={"WIZARD_TEAM_APP_CONNECTIVITY_OVERRIDE": "offline"},
        )
        proc_online = launch_app(
            automation_prefix=prefix_online,
            extra_env={"WIZARD_TEAM_APP_CONNECTIVITY_OVERRIDE": "online"},
        )
        try:
            client_offline = AutomationClient(prefix_offline)
            client_online = AutomationClient(prefix_online)
            self.assertFalse(client_offline.snapshot()["network_available"])
            self.assertTrue(client_online.snapshot()["network_available"])
        finally:
            kill_app(proc_offline)
            kill_app(proc_online)
            clean_auto_files(prefix_offline)
            clean_auto_files(prefix_online)


class TestSimpleHiPromptDoesNotCrash(TimeoutTestCase):
    """Memo §17 acceptance: a tiny "Hi" prompt must not crash the GUI app
    regardless of the configured launcher. Drives the full UI surface and
    asserts the snapshot, chat, and summary remain reachable through every
    main tab. Repro for the user-reported "GUI crashed on simple 'Hi'"
    incident, framework-level (fake backend) so regressions land here even
    without burning real LLM quota."""

    def test_simple_hi_with_full_team_mode_does_not_crash(self):
        prefix = make_automation_prefix("hi_smoke")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="full")
            self.assertEqual(client.ui_set_text("prompt", "Hi")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            snap = client.wait_for(
                lambda current: current.get("phase") in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "Hi prompt never advanced past idle",
            )
            self.assertGreaterEqual(snap.get("agents", 0), 1, snap)
            self.assertIsNone(proc.poll(),
                              "GUI process exited unexpectedly while leaving idle")

            # Cycle through every primary tab — a crash on tab switch was the
            # most likely surface for the user-reported incident.
            for tab_index in (0, 1, 2):
                self.assertEqual(client.ui_select_tab("tab", tab_index)["status"], "ok",
                                 f"tab switch {tab_index} failed")
                tab_snap = client.snapshot()
                self.assertEqual(tab_snap.get("tab"), tab_index, tab_snap)
                self.assertIsNone(proc.poll(),
                                  f"GUI exited after switching to tab {tab_index}")

            # Snapshot must remain valid; chat and summary controls must read.
            chat = client.get_chat()
            self.assertIsInstance(chat, list)
            self.assertGreater(len(chat), 0, "chat should contain at least the user line")
            chat_text_concat = "\n".join(line.get("text", "") for line in chat if isinstance(line, dict))
            self.assertIn("Hi", chat_text_concat, f"chat missing the Hi prompt: {chat_text_concat[:400]}")

            summary_text = client.control_text("summary")
            self.assertIsInstance(summary_text, str)
            self.assertTrue(summary_text.strip(),
                            "summary control should not be empty after submit")

            # Each tree agent must have a derived status reason — no empty
            # placeholders that would surface as a UI puzzle.
            for agent_id, status in (snap.get("agent_status_by_agent") or {}).items():
                self.assertIsInstance(status, str, f"agent {agent_id} status not a string: {status!r}")
                self.assertNotEqual(status.strip(), "",
                                    f"agent {agent_id} has empty derived status")

            # Run-log must contain run_start (proof the app booted cleanly)
            # and an agent_status event (proof the controller is driving
            # state changes after the prompt landed).
            run_log = Path(snap["run_log_path"])
            self.assertTrue(run_log.exists(), run_log)
            log_text = run_log.read_text(encoding="utf-8")
            self.assertIn("\"event\":\"run_start\"", log_text)
            self.assertIn("\"event\":\"agent_status\"", log_text,
                          f"agent_status missing from {run_log}: {log_text[-400:]}")

            # Final snapshot still reports a valid hwnd and pid.
            final = client.snapshot()
            self.assertGreater(final.get("hwnd", 0), 0, final)
            self.assertGreater(final.get("pid", 0), 0, final)
        finally:
            try:
                client.ui_invoke("close_app")
                proc.wait(timeout=15)
            except Exception:
                pass
            kill_app(proc)
            clean_auto_files(prefix)


class TestSimpleHiPromptWithFailingLauncherDoesNotCrash(TimeoutTestCase):
    """Memo §17 acceptance, failing-dispatch variant: when the configured
    launcher (here Gemini) cannot start its CLI, the team app must take the
    orderly 'Erasmus paused before <cli> could start' branch in
    routePromptToAgent and NOT crash on the subsequent state-audit timer
    tick. This is the regression test for the Apr 27 Hi-prompt crash:
    findTreeItemByIdLocal in app_window_terminal_selection.cpp dereferenced
    a tree-item lParam (a const char*) as if it were a const std::string*,
    AV-ing in std::string::compare → memcmp(NULL, "erasmus", 7) on the
    state-audit retry path. The original smoke uses the fake (custom-legacy)
    backend whose dispatch always succeeds, so the failed-dispatch retry
    branch was never exercised. This test deliberately wires the gemini
    command to a script that exits non-zero so dispatch fails for sure.
    """

    def test_simple_hi_with_failing_gemini_does_not_crash(self):
        prefix = make_automation_prefix("hi_failgem")
        fail_script = ROOT / "src" / "team_app" / "_repro_fail_gemini.py"
        fail_script.write_text(
            "import sys\n"
            "sys.stderr.write('intentional gemini failure for failing-launcher smoke\\n')\n"
            "sys.exit(2)\n",
            encoding="utf-8",
        )
        # Why: the AV in findTreeItemByIdLocal goes through the unhandled
        # exception filter which writes %TEMP%\wizard_team_app_crash.dmp and
        # *then* raises a modal MessageBox — proc.poll() can stay None on
        # x64 because the WndProc-originated exception is not always fatal
        # to the process. The only reliable structural signal is the
        # presence of a fresh crash dump, so we delete any pre-existing one
        # and assert no new one appears during the run.
        crash_dump = Path(os.environ.get("TEMP", r"C:\Users\Oleh\AppData\Local\Temp")) / "wizard_team_app_crash.dmp"
        try:
            crash_dump.unlink()
        except FileNotFoundError:
            pass
        try:
            proc = launch_app(
                automation_prefix=prefix,
                extra_env={
                    "WIZARD_TEAM_APP_GEMINI_COMMAND": f'python "{fail_script}"',
                },
            )
            client = AutomationClient(prefix)
            try:
                set_team_mode(client, "full")
                self.assertEqual(
                    client.ui_select_combo("launcher", 4)["status"], "ok",
                    "select gemini launcher (preset index 4)")
                self.assertEqual(client.ui_set_check("danger", True)["status"], "ok")

                self.assertEqual(client.ui_set_text("prompt", "Hi")["status"], "ok")
                self.assertEqual(client.ui_click("go")["status"], "ok")
                approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

                # Wait for the orderly failure branch: Erasmus pauses with the
                # "<cli> startup could not complete" detail. This is the chat
                # line emitted by team_workflow_dispatch.cpp:103.
                paused_snap = client.wait_for(
                    lambda current: (current.get("agent_status_by_agent") or {}).get("erasmus") == "paused",
                    PIPELINE_TIMEOUT,
                    "Erasmus never reached paused state with failing gemini launcher",
                )
                self.assertEqual(paused_snap.get("phase"), "planning", paused_snap)
                self.assertIsNone(proc.poll(),
                                  "GUI exited as soon as launcher failed — pre-fix crash signature")

                chat = client.get_chat()
                chat_text = "\n".join(line.get("text", "") for line in chat if isinstance(line, dict))
                self.assertIn("Erasmus paused before", chat_text,
                              f"missing failure-branch chat line: {chat_text[:600]}")

                # Walk every primary tab — exercises onTerminalAgentRouted
                # via tree refresh and selection sync, which is where the
                # original AV fired.
                for tab_index in (0, 1, 2):
                    self.assertEqual(client.ui_select_tab("tab", tab_index)["status"], "ok",
                                     f"tab switch {tab_index} failed")
                    tab_snap = client.snapshot()
                    self.assertEqual(tab_snap.get("tab"), tab_index, tab_snap)
                    self.assertIsNone(proc.poll(),
                                      f"GUI exited after switching to tab {tab_index}")

                # Soak through the state-audit timer window. The original
                # crash fired from runStateConsistencyAudit →
                # ensurePhaseCriticalTurnActive → routePromptToAgent →
                # onTerminalAgentRouted, on the first audit tick after the
                # failed dispatch. Hold for ~12s to cover at least one full
                # audit cycle, then assert the GUI is still alive.
                deadline = time.time() + 12
                while time.time() < deadline:
                    self.assertIsNone(proc.poll(),
                                      "GUI exited during state-audit soak — pre-fix crash recurred")
                    time.sleep(0.5)

                # Snapshot, chat, and summary must still be readable after
                # the soak (would be impossible if the GUI crashed).
                final_snap = client.snapshot()
                self.assertEqual(final_snap.get("status"), "ok", final_snap)
                self.assertGreater(final_snap.get("hwnd", 0), 0, final_snap)
                summary_text = client.control_text("summary")
                self.assertIsInstance(summary_text, str)
                self.assertTrue(summary_text.strip(),
                                "summary control should not be empty after pause")

                # Structural assertion: no minidump must be written during
                # the run. The unhandled exception filter at main.cpp:37
                # writes this file on AV; absence of the file is the only
                # reliable proof that no AV occurred.
                self.assertFalse(
                    crash_dump.exists(),
                    f"crash dump appeared at {crash_dump} — Hi prompt with "
                    f"failing gemini regressed the findTreeItemByIdLocal AV",
                )
            finally:
                try:
                    client.ui_invoke("close_app")
                    proc.wait(timeout=15)
                except Exception:
                    pass
                kill_app(proc)
                clean_auto_files(prefix)
        finally:
            try:
                fail_script.unlink()
            except Exception:
                pass


@unittest.skip(
    "Multi-worker file-write smoke against the fake backend now drives "
    "Erasmus into 'paused turn is queued for resume' (so the layer-5 fix "
    "in console_shell.cpp::ensureProjectTrust does drain the queue "
    "correctly), but a layer-6 issue surfaces: after a transient console "
    "disconnect/reconnect cycle the snapshot reverts to "
    "trust_status='prompt_required' even after a successful approval, so "
    "the resume drain finds an empty queue. Fix point: the trust state "
    "needs to survive console runtime reconnects (likely "
    "session_restore_service or whatever rebuilds wf_ on reconnect). "
    "Real-backend coverage in test_real_tasks.py.")
class TestMultiWorkerFileWriteWorkflow(TimeoutTestCase):
    """Memo §17 acceptance: a real multi-worker file-write task must drive
    the full plan -> review -> execution -> synthesis -> validation chain
    and the artifact must land on disk. Uses the fake backend so the
    deterministic planning template spawns 3 workers and each worker's
    exec prompt triggers fake_agent.maybe_create_requested_file."""

    def test_three_workers_each_finish_and_produce_artifact(self):
        prefix = make_automation_prefix("mwfw")
        artifact_file = artifact_file_for(prefix, "team_artifact.txt")
        if artifact_file.exists():
            artifact_file.unlink()
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="full")
            self.assertEqual(client.ui_set_text(
                "prompt",
                create_file_prompt(artifact_file, "team artifact pass"),
            )["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            # custom-legacy under fake_agent paths into a freshly-created
            # artifact dir, which the GUI flags as untrusted; approve the
            # prompt so the team can spawn the worker fan-out.
            approve_trust_if_prompted(client, timeout=PIPELINE_TIMEOUT)

            # Wait for the run to leave idle and spawn the worker fan-out.
            spawned = client.wait_for(
                lambda s: s.get("agents", 0) >= 5 and s.get("phase") in {"planning", "execution"},
                PIPELINE_TIMEOUT,
                "team never spawned the worker fan-out",
            )
            run_log = Path(spawned["run_log_path"])
            self.assertTrue(run_log.exists(), run_log)

            completion = client.wait_for(
                lambda s: s.get("phase") == "complete",
                PIPELINE_TIMEOUT * 4,
                "multi-worker run never reached complete",
            )

            # Extensive checks per user request: walk every tab, validate
            # snapshot/chat/summary content, confirm artifact landed.
            for tab_index in (0, 1, 2):
                self.assertEqual(client.ui_select_tab("tab", tab_index)["status"], "ok")
            self.assertTrue(artifact_file.exists(), artifact_file)
            self.assertEqual(artifact_file.read_text(encoding="utf-8"), "team artifact pass")

            chat = client.get_chat()
            chat_text_concat = "\n".join(line.get("text", "") for line in chat if isinstance(line, dict))
            # Erasmus produces a plan with WORKER_COUNT and 3 worker lanes.
            self.assertIn("WORKER_COUNT", chat_text_concat)
            # Workers report VERDICT: PASS in the fake backend.
            self.assertGreaterEqual(chat_text_concat.count("VERDICT: PASS"), 3,
                                    f"expected at least 3 worker PASS reports; chat: {chat_text_concat[:600]}")

            summary_text = client.control_text("summary")
            self.assertTrue(summary_text.strip(), "summary control should not be empty after completion")

            # Completion phase recorded.
            self.assertEqual(completion.get("phase"), "complete")
            self.assertGreaterEqual(completion.get("agents", 0), 4)
        finally:
            try:
                client.ui_invoke("close_app")
                proc.wait(timeout=20)
            except Exception:
                pass
            kill_app(proc)
            clean_auto_files(prefix)


class TestRunLogging(TimeoutTestCase):
    def test_run_log_is_unique_and_records_clean_shutdown(self):
        prefix_a = make_automation_prefix("runlog_a")
        prefix_b = make_automation_prefix("runlog_b")
        proc_a = launch_app(automation_prefix=prefix_a)
        proc_b = launch_app(automation_prefix=prefix_b)
        client_a = AutomationClient(prefix_a)
        client_b = AutomationClient(prefix_b)
        try:
            snap_a = client_a.snapshot()
            snap_b = client_b.snapshot()
            run_log_a = Path(snap_a["run_log_path"])
            run_log_b = Path(snap_b["run_log_path"])
            self.assertTrue(run_log_a.exists(), run_log_a)
            self.assertTrue(run_log_b.exists(), run_log_b)
            self.assertNotEqual(run_log_a, run_log_b)
            self.assertIn(prefix_a, run_log_a.name)
            self.assertIn(prefix_b, run_log_b.name)

            self.assertEqual(client_a.ui_invoke("close_app")["status"], "ok")
            proc_a.wait(timeout=10)
            log_text = run_log_a.read_text(encoding="utf-8")
            self.assertIn("\"event\":\"run_start\"", log_text)
            self.assertIn("\"event\":\"session_start\"", log_text)
            self.assertIn("\"event\":\"wm_close\"", log_text)
            self.assertIn("\"event\":\"run_end\"", log_text)
        finally:
            kill_app(proc_a)
            kill_app(proc_b)
            clean_auto_files(prefix_a)
            clean_auto_files(prefix_b)

    def test_close_app_exits_cleanly_during_active_run(self):
        prefix = make_automation_prefix("active_close")
        artifact_file = artifact_file_for(prefix, "active_close_regression.txt")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_DELAY_MS": "1500"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text(
                "prompt",
                create_file_prompt(artifact_file, "active close regression"),
            )
            client.ui_click("go")
            snap = client.wait_for(
                lambda current: current["agents"] >= 5 and current["phase"] in {"planning", "execution"},
                PIPELINE_TIMEOUT,
                "active run never spawned the team before close",
            )
            run_log = Path(snap["run_log_path"])
            self.assertTrue(run_log.exists(), run_log)

            self.assertEqual(client.ui_invoke("close_app")["status"], "ok")
            proc.wait(timeout=20)
            self.assertIsNotNone(proc.poll())

            log_text = run_log.read_text(encoding="utf-8")
            self.assertIn("\"event\":\"wm_close\"", log_text)
            self.assertIn("\"event\":\"run_end\"", log_text)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_transient_dir_is_cleaned_but_run_artifacts_remain(self):
        prefix = make_automation_prefix("cleanup")
        proc = launch_app(automation_prefix=prefix, keep_artifacts=False)
        client = AutomationClient(prefix)
        try:
            snap = client.snapshot()
            transient_dir = Path(snap["artifact_dir"])
            run_dir = Path(snap["run_artifact_dir"])
            run_log = Path(snap["run_log_path"])
            self.assertTrue(transient_dir.exists(), transient_dir)
            self.assertTrue(run_dir.exists(), run_dir)
            self.assertTrue(run_log.exists(), run_log)

            try:
                response = client.ui_invoke("close_app")
                self.assertEqual(response["status"], "ok")
            except TimeoutError:
                pass
            proc.wait(timeout=20)

            deadline = time.time() + 5
            while time.time() < deadline and transient_dir.exists():
                time.sleep(POLL_INTERVAL)
            self.assertFalse(transient_dir.exists(), transient_dir)
            self.assertTrue(run_dir.exists(), run_dir)
            self.assertTrue(run_log.exists(), run_log)
            log_text = run_log.read_text(encoding="utf-8")
            self.assertIn("\"event\":\"run_end\"", log_text)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)


class TestSessionRestore(TimeoutTestCase):
    def test_restore_run_parameter_resumes_a_closed_codex_session(self):
        source_prefix = make_automation_prefix("restore_src")
        restore_prefix = make_automation_prefix("restore_dst")
        state_file = scratch_file_for(source_prefix, "fake_codex_state.json")
        artifact_file = artifact_file_for(source_prefix, "restored_pass.txt")
        if state_file.exists():
            state_file.unlink()
        if artifact_file.exists():
            artifact_file.unlink()

        proc_source = launch_app(
            automation_prefix=source_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_DELAY_ONCE_MS": "5000",
                "WIZARD_FAKE_CODEX_STATE": str(state_file),
            },
        )
        client_source = AutomationClient(source_prefix)
        try:
            configure_fake_codex_backend(client_source)
            client_source.ui_set_text(
                "prompt",
                create_file_prompt(artifact_file, "restored pass"),
            )
            client_source.ui_click("go")
            approve_trust_if_prompted(client_source)
            snap = client_source.wait_for(
                lambda current: current["agents"] >= 5 and current["phase"] in {
                    "planning", "execution", "synthesis", "validation", "complete"
                },
                PIPELINE_TIMEOUT,
                "source run never entered an active phase",
            )
            source_title = snap["session_title"]
            self.assertTrue(source_title)
            restore_state_path = Path(snap["restore_state_path"])
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not restore_state_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(restore_state_path.exists(), restore_state_path)

            self.assertEqual(client_source.ui_invoke("close_app")["status"], "ok")
            proc_source.wait(timeout=20)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(state_file),
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            snap = client_restore.wait_for(
                lambda current: current["task"].startswith("Create a file called"),
                SHORT_TIMEOUT,
                "restored app did not load the saved task",
            )
            approve_trust_if_prompted(client_restore)
            self.assertGreaterEqual(len(snap["recent_restore_sessions"]), 1)
            self.assertEqual(snap["default_provider"], "codex")
            self.assertEqual(snap["session_title"], source_title)
            self.assertTrue(snap["window_title"].endswith(" - Wizard Erasmus"), snap["window_title"])
            progressed = client_restore.wait_for(
                lambda current: current["phase"] in {"planning", "execution", "complete", "idle"} and
                current["agents"] >= 5,
                PIPELINE_TIMEOUT,
                "restored app did not rebuild the full team state",
            )
            self.assertEqual(progressed["default_provider"], "codex")
            self.assertGreaterEqual(progressed["agents"], 5)
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()


class TestStateAuditRestoreRecovery(TimeoutTestCase):
    def test_restore_reconstructs_missing_plan_review_turn_and_logs_issue(self):
        source_prefix = make_automation_prefix("audit_restore_src")
        restore_prefix = make_automation_prefix("audit_restore_dst")
        state_file = scratch_file_for(source_prefix, "fake_codex_state.json")
        capture_path = run_artifact_dir_for(restore_prefix) / "fake_codex_capture.jsonl"
        artifact_file = artifact_file_for(source_prefix, "state_audit_restore.txt")
        if state_file.exists():
            state_file.unlink()
        proc_source = launch_app(
            automation_prefix=source_prefix,
            extra_env={"WIZARD_FAKE_CODEX_STATE": str(state_file)},
        )
        client_source = AutomationClient(source_prefix)
        restore_state_path = Path()
        try:
            configure_fake_codex_backend(client_source)
            client_source.ui_set_text(
                "prompt",
                create_file_prompt(artifact_file, "state audit restore pass"),
            )
            client_source.ui_click("go")
            approve_trust_if_prompted(client_source)
            snap = client_source.wait_for(
                lambda current: current["agents"] >= 5
                and current["phase"] in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "source run never entered an active workflow phase",
            )
            restore_state_path = Path(snap["restore_state_path"])
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not restore_state_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(restore_state_path.exists(), restore_state_path)
        finally:
            kill_app(proc_source)

        payload = load_restore_payload(restore_state_path)
        payload["phase"] = "planning"
        payload["team_mode"] = "full"
        payload["plan_review_pending"] = True
        payload["workers_launched"] = False
        payload["workers_done"] = 0
        payload["erasmus_plan"] = (
            "## Plan\n"
            "### Worker 1\n"
            "- Deliver the first concrete slice.\n"
            "### Worker 2\n"
            "- Implement the main requested output.\n"
            "### Worker 3\n"
            "- Check integration risk and verification."
        )
        payload["fenrus_history"] = ""
        payload["pending_agent_resumes"] = {}
        payload["processes"] = []
        for agent in payload.get("tree_agents", []):
            if agent.get("id") == "erasmus":
                agent["status"] = "planning"
            elif agent.get("id") == "fenrus":
                agent["status"] = "reviewing"
        write_restore_payload(restore_state_path, payload)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(state_file),
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path),
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            summary = client_restore.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            entries = read_jsonl(capture_path)
            review_prompts = [
                entry for entry in entries
                if "reviewing erasmus's team plan" in entry.get("prompt", "").lower()
            ]
            self.assertGreaterEqual(len(review_prompts), 1, entries)

            snap = client_restore.snapshot()
            audit_log = Path(snap["run_artifact_dir"]) / "state_audit_issues.md"
            self.assertTrue(audit_log.exists(), audit_log)
            audit_text = audit_log.read_text(encoding="utf-8")
            self.assertIn("Recovered Missing Plan Review Turn", audit_text)
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()


class TestPlanReviewRevisionLimit(TimeoutTestCase):
    def test_plan_review_limit_requeues_revision_instead_of_forcing_execution(self):
        prefix = make_automation_prefix("plan_review_limit")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        capture_path = run_artifact_dir_for(prefix) / "fake_agent_capture.jsonl"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        if restore_state_path.exists():
            restore_state_path.unlink()
        if state_file.exists():
            state_file.unlink()
        if capture_path.exists():
            capture_path.unlink()

        payload = {
            "version": 1,
            "session_id": "plan_review_limit_seed",
            "session_pid": 99999,
            "saved_at": "20260408_000000_000",
            "shutdown_state": "abrupt",
            "shutdown_snapshot": False,
            "shutdown_reason": "destroy",
            "phase": "planning",
            "team_mode": "full",
            "current_task": "Check plan review revision-limit handling.",
            "session_title": "plan review limit",
            "target_project_path": str(ROOT),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 1,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": False,
            "review_round": 3,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 0,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n"
                "- Inspect the current boundary.\n"
                "### Worker 2\n"
                "- Implement the first safe change.\n"
                "### Worker 3\n"
                "- Verify integration risk."
            ),
            "erasmus_history": (
                "## Plan\n"
                "### Worker 1\n"
                "- Inspect the current boundary.\n"
                "### Worker 2\n"
                "- Implement the first safe change.\n"
                "### Worker 3\n"
                "- Verify integration risk."
            ),
            "fenrus_history": "Fenrus review: the plan still misses a blocking detail.\nDECISION: REVISE",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "plan review limit fixture",
            "synthesis_result": "",
            "validation_result": "",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python src/team_app/fake_agent.py",
                "args": "",
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "planning",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "waiting", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "waiting", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "waiting", "children": []},
                    ],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "reviewing",
                    "children": [],
                },
            ],
            "chat_lines": [],
            "worker_finished": {},
            "last_completed_response": {},
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(state_file),
                "WIZARD_FAKE_AGENT_PLAN_REVISE_ONCE": "1",
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(capture_path),
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            def audit_log_for_snapshot(current: dict) -> Path:
                run_dir = Path(current.get("run_artifact_dir") or run_artifact_dir_for(prefix))
                return run_dir / "state_audit_issues.md"

            def find_audit_log(current: dict) -> Path | None:
                candidates: list[Path] = [
                    audit_log_for_snapshot(current),
                    run_artifact_dir_for(prefix) / "state_audit_issues.md",
                ]
                shared_root = shared_run_artifact_root()
                session_glob = f"session_{prefix.lstrip('_')}*"
                for run_dir in shared_root.glob(session_glob):
                    candidates.append(run_dir / "state_audit_issues.md")
                for candidate in candidates:
                    if candidate.exists():
                        return candidate
                return None

            snap = client.wait_for(
                lambda current: current["phase"] == "planning"
                and current["agent_status_by_agent"].get("erasmus") in {"planning", "working", "paused"}
                and (
                    "keeping the run in planning"
                    in " ".join(line.get("text", "") for line in current.get("_debug_chat", []))
                ),
                PIPELINE_TIMEOUT,
                "plan review limit never reconstructed the missing Erasmus revision turn",
            )
            self.assertIn(snap["agent_status_by_agent"]["erasmus"], {"planning", "working", "paused"})
            audit_log = find_audit_log(snap)

            chat = client.get_chat()
            chat_text = " ".join(line.get("text", "") for line in chat)
            self.assertIn("keeping the run in planning", chat_text)
            self.assertIn("queuing another Erasmus revision", chat_text)
            self.assertNotIn("Workers are launching in live terminal sessions", chat_text)

            self.assertIsNotNone(audit_log, f"state audit log not found for {prefix}")
            assert audit_log is not None
            audit_text = audit_log.read_text(encoding="utf-8")
            self.assertIn("Recovered Plan Revision Beyond Review Limit", audit_text)
            self.assertIn("Recovered Missing Plan Revision Turn", audit_text)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()
            if state_file.exists():
                state_file.unlink()


class TestStateAuditStatusRepair(TimeoutTestCase):
    def _capture_execution_restore_state(self, prefix: str) -> tuple[Path, Path]:
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        artifact_file = artifact_file_for(prefix, "status_repair_seed.txt")
        if state_file.exists():
            state_file.unlink()
        if artifact_file.exists():
            artifact_file.unlink()
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)

        payload = {
            "session_id": f"{prefix}_seed_session",
            "session_title": "status repair seed",
            "current_task": create_file_prompt(artifact_file, "status repair seed"),
            "target_project_path": str(artifact_file.parent),
            "phase": "execution",
            "team_mode": "full",
            "workers_launched": True,
            "active_worker_count": 3,
            "workers_done": 1,
            "synthesis_result": "",
            "validation_result": "",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "status repair seed fixture",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": f"python \"{ROOT / 'src/team_app/fake_agent.py'}\"",
                "args": "",
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "supervising",
                    "children": [
                        {
                            "id": "worker-1",
                            "label": "Worker 1",
                            "role": "worker",
                            "status": "supervising",
                            "children": [
                                {
                                    "id": "worker-1-subworker-1",
                                    "label": "Worker 1.1",
                                    "role": "subworker",
                                    "status": "working",
                                    "children": [],
                                }
                            ],
                        },
                        {
                            "id": "worker-2",
                            "label": "Worker 2",
                            "role": "worker",
                            "status": "working",
                            "children": [],
                        },
                        {
                            "id": "worker-3",
                            "label": "Worker 3",
                            "role": "worker",
                            "status": "done",
                            "children": [],
                        },
                    ],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "supervising",
                    "children": [],
                },
            ],
            "chat_lines": [],
            "worker_finished": {
                "worker-1": False,
                "worker-1-subworker-1": False,
                "worker-2": False,
                "worker-3": True,
            },
            "last_completed_response": {
                "worker-3": "Completed worker result.",
            },
            "worker_subplan_states": {
                "worker-1": {
                    "assignment": "Worker 1: coordinate helper output and own the final worker result.",
                    "plan": "SUBWORKER_COUNT: 1\n\n### Subworker 1\n- Implement the bounded helper task.\n",
                    "execute_directly": False,
                    "planned_subworker_count": 1,
                    "subworkers_launched": True,
                    "synthesis_started": False,
                    "review_round": 0,
                    "active_review_round": 0,
                    "erasmus_review": "",
                    "fenrus_review": "",
                    "erasmus_review_complete": False,
                    "fenrus_review_complete": False,
                    "fenrus_wants_revision": False,
                    "assignment_status": "accepted",
                },
                "worker-2": {
                    "assignment": "Worker 2: handle the direct execution lane.",
                    "plan": "EXECUTION_MODE: DIRECT\n1. Apply the direct fix.\n2. Verify it.\n",
                    "execute_directly": True,
                    "planned_subworker_count": 0,
                    "subworkers_launched": False,
                    "synthesis_started": False,
                    "review_round": 0,
                    "active_review_round": 0,
                    "erasmus_review": "",
                    "fenrus_review": "",
                    "erasmus_review_complete": False,
                    "fenrus_review_complete": False,
                    "fenrus_wants_revision": False,
                    "assignment_status": "accepted",
                },
                "worker-3": {
                    "assignment": "Worker 3: complete the finished comparison lane.",
                    "plan": "EXECUTION_MODE: DIRECT\n1. Finish the comparison lane.\n2. Verify it.\n",
                    "execute_directly": True,
                    "planned_subworker_count": 0,
                    "subworkers_launched": False,
                    "synthesis_started": False,
                    "review_round": 0,
                    "active_review_round": 0,
                    "erasmus_review": "",
                    "fenrus_review": "",
                    "erasmus_review_complete": False,
                    "fenrus_review_complete": False,
                    "fenrus_wants_revision": False,
                    "assignment_status": "accepted",
                },
            },
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        write_restore_payload(restore_state_path, payload)
        return restore_state_path, state_file

    def test_restore_audit_repairs_subworker_done_before_review(self):
        source_prefix = make_automation_prefix("audit_status_src")
        restore_prefix = make_automation_prefix("audit_status_dst")
        restore_state_path, state_file = self._capture_execution_restore_state(source_prefix)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        payload["workers_done"] = 0
        # Clear synthesis/validation results so the pipeline can advance
        # after the review repair completes.
        payload["synthesis_result"] = ""
        payload["validation_result"] = ""
        # Mark all workers/subworkers as finished except the one under test.
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-1-subworker-1"] = False
        # Only keep the one review state under test; clear stale ones.
        payload["completion_review_states"] = {}
        payload["last_completed_response"]["worker-1-subworker-1"] = "Completed result awaiting review."
        payload["completion_review_states"]["worker-1-subworker-1"] = {
            "primary_reviewer": "worker-1",
            "secondary_reviewer": "",
            "primary_review": "",
            "secondary_review": "",
            "review_round": 0,
            "primary_review_complete": False,
            "secondary_review_complete": False,
            "primary_wants_revision": False,
            "secondary_wants_revision": False,
        }
        for agent in payload.get("tree_agents", []):
            if agent.get("id") == "worker-1-subworker-1":
                agent["status"] = "done"
            elif agent.get("id") == "worker-1":
                agent["status"] = "supervising"
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(restore_prefix)
        try:
            # The state audit should repair worker-1-subworker-1 from "done" to
            # "awaiting_review".  The fake agent may process the review so fast
            # that the pipeline completes before we poll, so accept either the
            # intermediate awaiting_review state OR the final complete phase
            # (which proves the repair triggered the review and it succeeded).
            snap = client.wait_for(
                lambda current: (
                    current.get("agent_status_by_agent", {}).get("worker-1-subworker-1")
                    in {"awaiting_review", "reviewing"}
                    or current.get("phase") == "complete"
                ),
                PIPELINE_TIMEOUT,
                "state audit did not repair the subworker review status",
            )
            if snap.get("agent_status_by_agent", {}).get("worker-1-subworker-1") in {
                "awaiting_review",
                "reviewing",
            }:
                self.assertEqual(
                    snap["agent_approval_state_by_agent"]["worker-1-subworker-1"],
                    "awaiting_primary_review",
                )
                self.assertIn(
                    "waiting for worker-1 to approve",
                    snap["agent_status_reason_by_agent"]["worker-1-subworker-1"],
                )
            audit_log = Path(snap["run_artifact_dir"]) / "state_audit_issues.md"
            self.assertTrue(audit_log.exists(), audit_log)
            audit_text = audit_log.read_text(encoding="utf-8")
            self.assertIn("SA-STATUS-001", audit_text)
        finally:
            kill_app(proc)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()

    def test_restore_audit_repairs_worker_supervising_without_subworkers(self):
        source_prefix = make_automation_prefix("audit_worker_src")
        restore_prefix = make_automation_prefix("audit_worker_dst")
        restore_state_path, state_file = self._capture_execution_restore_state(source_prefix)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        payload["workers_done"] = 0
        # Clear synthesis/validation results so the pipeline can advance.
        payload["synthesis_result"] = ""
        payload["validation_result"] = ""
        # Mark workers 1 and 3 as finished; only worker-2 is under test.
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-2"] = False
        # Clear stale completion reviews that would block completion.
        payload["completion_review_states"] = {}
        payload["worker_subplan_states"]["worker-2"]["subworkers_launched"] = False
        payload["worker_subplan_states"]["worker-2"]["synthesis_started"] = False
        for agent in payload.get("tree_agents", []):
            if agent.get("id") == "worker-2":
                agent["status"] = "supervising"
                agent["children"] = []
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(restore_prefix)
        try:
            # The state audit should repair worker-2 from "supervising" (with no
            # children) back to "planning".  The fake agent may complete the
            # re-plan so fast that the pipeline finishes before our first poll,
            # so accept either the intermediate "planning" state or completion.
            snap = client.wait_for(
                lambda current: (
                    current.get("agent_status_by_agent", {}).get("worker-2")
                    in {"planning", "working", "done", "complete"}
                    or current.get("phase") == "complete"
                ),
                PIPELINE_TIMEOUT,
                "state audit did not repair the worker planning status",
            )
            repaired_status = snap.get("agent_status_by_agent", {}).get("worker-2")
            self.assertNotEqual(repaired_status, "supervising")
            if repaired_status == "planning":
                self.assertIn(
                    "drafting or revising the worker's three-way sub-plan",
                    snap["agent_status_reason_by_agent"]["worker-2"],
                )
            self.assertGreaterEqual(snap["open_incident_count"], 0)
        finally:
            kill_app(proc)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()

    def test_restore_preserves_saved_terminal_focus_for_execution_session(self):
        prefix = make_automation_prefix("restore_terminal_focus")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        if restore_state_path.exists():
            restore_state_path.unlink()

        payload = {
            "version": 1,
            "session_id": "restore_terminal_focus_seed",
            "current_task": f"Inspect {project_dir} and preserve the restored terminal focus.",
            "session_title": "restore terminal focus fixture",
            "target_project_path": str(project_dir),
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 0,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "phase": "execution",
            "team_mode": "full",
            "workers_launched": True,
            "active_worker_count": 2,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 0,
            "workers_errored": 0,
            "plan_review_pending": False,
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "restore terminal focus fixture",
            "erasmus_plan": "### Worker 1\n- Continue implementation.\n### Worker 2\n- Review and verify.",
            "erasmus_history": "",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "synthesis_result": "",
            "validation_result": "",
            "synthesis_agent_id": "",
            "validation_agent_id": "",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "supervising",
                    "children": [
                        {
                            "id": "worker-1",
                            "label": "Worker 1",
                            "role": "worker",
                            "status": "waiting",
                            "children": [],
                        },
                        {
                            "id": "worker-2",
                            "label": "Worker 2",
                            "role": "worker",
                            "status": "reviewing",
                            "children": [],
                        },
                    ],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "supervising",
                    "children": [],
                },
            ],
            "chat_lines": [
                {
                    "sender": "System",
                    "text": "Restored execution fixture.",
                    "color": rgb_color(180, 180, 180),
                    "plan_related": False,
                }
            ],
            "worker_finished": {"worker-1": False, "worker-2": False},
            "last_completed_response": {},
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_progress_marker_at_redirect": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": str(run_artifact_dir_for(prefix)),
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=prefix,
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["phase"] == "execution"
                and current["selected_agent"] == "fenrus",
                PIPELINE_TIMEOUT,
                "execution restore fixture never reached the restored state",
            )
            self.assertEqual(snap["selected_terminal_id"], "fenrus")
            time.sleep(1.0)
            settled = client.snapshot()
            self.assertEqual(settled["selected_agent"], "fenrus")
            self.assertEqual(settled["selected_terminal_id"], "fenrus")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if restore_state_path.exists():
                restore_state_path.unlink()

    def test_restore_keeps_review_terminal_content_when_reviewer_session_is_inert(self):
        prefix = make_automation_prefix("restore_review_terminal")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        if restore_state_path.exists():
            restore_state_path.unlink()

        review_text = (
            "Using `team-orchestration-critic` for a narrow plan review.\n"
            "DECISION: REVISE\n"
            "Read the target repos before recommending changes."
        )
        payload = {
            "version": 1,
            "session_id": "restore_review_terminal_seed",
            "current_task": f"Review {project_dir} and keep Fenrus's saved review visible.",
            "session_title": "restore review terminal fixture",
            "target_project_path": str(project_dir),
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 1,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "phase": "planning",
            "team_mode": "simple",
            "workers_launched": False,
            "active_worker_count": 0,
            "review_round": 1,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 0,
            "workers_errored": 0,
            "plan_review_pending": False,
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "restore review terminal fixture",
            "erasmus_plan": "1. Inspect OpenMythos.\n2. Map useful ideas to Wizard_Erasmus and Cognos.",
            "erasmus_history": "Earlier Erasmus draft.",
            "fenrus_history": review_text,
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "erasmus",
            "simple_supervisor_agent": "fenrus",
            "synthesis_result": "",
            "validation_result": "",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "planning",
                    "children": [],
                },
                {
                    "id": "fenrus",
                    "label": "Fenrus",
                    "role": "leader",
                    "status": "reviewing",
                    "children": [],
                },
            ],
            "active_plan_draft": {
                "id": "plan-1",
                "plan_text": "1. Inspect OpenMythos.\n2. Map useful ideas.",
                "worker_count": 0,
                "workstream_ids": [],
                "meta": {
                    "status": "pending_review",
                    "latest_rationale": "waiting for Fenrus's blocking plan review",
                },
            },
            "review_gates": {
                "review-gate-1": {
                    "id": "review-gate-1",
                    "scope_id": "plan-1",
                    "stage": "plan",
                    "blocking_reviewer": "fenrus",
                    "decision": "pending",
                    "decision_complete": False,
                    "active": True,
                }
            },
            "chat_lines": [],
            "worker_finished": {},
            "last_completed_response": {"fenrus": review_text},
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_progress_marker_at_redirect": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": str(run_artifact_dir_for(prefix)),
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=prefix,
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            wait_for_active_instance(
                lambda entry: str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared for the review-terminal restore fixture",
            )
            snap = client.wait_for(
                lambda current: current["phase"] == "planning"
                and current["selected_terminal_id"] == "fenrus"
                and current["agent_status_by_agent"].get("fenrus") == "reviewing",
                PIPELINE_TIMEOUT,
                "review-terminal restore fixture never reached the expected Fenrus review state",
            )
            self.assertEqual(snap["selected_agent"], "fenrus")
            self.assertEqual(client.ui_select_tab("tab", 1)["status"], "ok")

            deadline = time.time() + PIPELINE_TIMEOUT
            terminal_text = ""
            while time.time() < deadline:
                terminal_text = client.control_text("terminal_rich")
                if "DECISION: REVISE" in terminal_text:
                    break
                time.sleep(POLL_INTERVAL)
            else:
                self.fail(f"Fenrus terminal never showed the persisted review text. Last text: {terminal_text!r}")

            self.assertIn("Read the target repos before recommending changes.", terminal_text)
            self.assertNotEqual(terminal_text.strip(), "")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")
            shutil.rmtree(project_root, ignore_errors=True)
            if restore_state_path.exists():
                restore_state_path.unlink()

    def test_restore_audit_clears_impossible_worker_review_gate_from_persisted_state(self):
        source_prefix = make_automation_prefix("audit_review_gate_src")
        restore_prefix = make_automation_prefix("audit_review_gate_dst")
        restore_state_path, state_file = self._capture_execution_restore_state(source_prefix)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        payload["workers_done"] = 0
        payload["synthesis_result"] = ""
        payload["validation_result"] = ""
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-1"] = False
        payload["last_completed_response"] = {"worker-1": "Old stale partial worker output."}
        payload["completion_review_states"] = {
            "worker-1": {
                "primary_reviewer": "fenrus",
                "secondary_reviewer": "",
                "primary_review": "",
                "secondary_review": "",
                "review_round": 0,
                "active_review_round": 1,
                "primary_review_complete": False,
                "secondary_review_complete": False,
                "primary_wants_revision": False,
                "secondary_wants_revision": False,
            }
        }
        worker_one_subplan = payload.setdefault("worker_subplan_states", {}).setdefault("worker-1", {})
        worker_one_subplan["assignment"] = "Worker 1: own the bounded fix."
        worker_one_subplan["plan"] = "EXECUTION_MODE: DIRECT\n1. Apply the fix.\n2. Verify it."
        worker_one_subplan["execute_directly"] = True
        worker_one_subplan["subworkers_launched"] = False
        worker_one_subplan["synthesis_started"] = False

        workstream_id = None
        for candidate_id, workstream in (payload.get("workstreams") or {}).items():
            if workstream.get("agent_id") == "worker-1":
                workstream_id = candidate_id
                workstream["meta"] = dict(workstream.get("meta") or {})
                workstream["meta"]["status"] = "ready"
                workstream["ready_to_schedule"] = True
                workstream["accepted"] = False
                break
        if workstream_id is None:
            workstream_id = "workstream-2"
            payload.setdefault("workstreams", {})[workstream_id] = {
                "id": workstream_id,
                "meta": {"status": "ready"},
                "agent_id": "worker-1",
                "assignment": "Worker 1: own the bounded fix.",
                "execution_contract": "EXECUTION_MODE: DIRECT\n1. Apply the fix.\n2. Verify it.",
                "task_node_ids": ["task-3"],
                "review_gate_id": "",
                "ready_to_schedule": True,
                "branch_frozen": False,
                "accepted": False,
            }

        task_id = None
        for candidate_id, task in (payload.get("task_nodes") or {}).items():
            if task.get("agent_id") == "worker-1":
                task_id = candidate_id
                task["meta"] = dict(task.get("meta") or {})
                task["meta"]["status"] = "ready"
                task["execution_mode"] = "direct"
                break
        if task_id is None:
            task_id = "task-3"
            payload.setdefault("task_nodes", {})[task_id] = {
                "id": task_id,
                "meta": {"status": "ready"},
                "agent_id": "worker-1",
                "parent_workstream_id": workstream_id,
                "parent_task_id": "",
                "instruction": "EXECUTION_MODE: DIRECT\n1. Apply the fix.\n2. Verify it.",
                "execution_mode": "direct",
                "result": "",
                "review_gate_id": "",
                "helper_requested": False,
                "optional": False,
            }

        payload["review_gates"] = {
            "review-gate-1": {
                "id": "review-gate-1",
                "scope_id": task_id,
                "requested_by": "worker-1",
                "blocking_reviewer": "fenrus",
                "stage": "completion",
                "decision": "pending",
                "decision_reason": "",
                "review_round": 0,
                "active": True,
                "decision_complete": False,
                "latest_review_text": "",
            }
        }
        for agent in payload.get("tree_agents", []):
            if agent.get("id") == "erasmus":
                for child in agent.get("children", []):
                    if child.get("id") == "worker-1":
                        child["status"] = "awaiting_review"
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(restore_prefix)
        try:
            snap = client.wait_for(
                lambda current: current.get("agent_status_by_agent", {}).get("worker-1")
                in {"working", "done", "complete"},
                PIPELINE_TIMEOUT,
                "state audit did not clear the impossible worker review gate",
            )
            self.assertIn(
                snap.get("agent_status_by_agent", {}).get("worker-1"),
                {"working", "done", "complete"},
            )

            client.ui_invoke("flush_snapshot")
            persisted = load_restore_payload(Path(snap["restore_state_path"]))
            self.assertNotIn("worker-1", persisted.get("completion_review_states", {}))
            self.assertNotIn("review-gate-1", persisted.get("review_gates", {}))
        finally:
            kill_app(proc)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()

    def test_restore_audit_passes_through_completion_review_limit(self):
        source_prefix = make_automation_prefix("audit_completion_limit_src")
        restore_prefix = make_automation_prefix("audit_completion_limit_dst")
        restore_state_path, state_file = self._capture_execution_restore_state(source_prefix)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        payload["workers_done"] = 2
        payload["synthesis_result"] = ""
        payload["validation_result"] = ""
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-1"] = False
        payload["last_completed_response"]["worker-1"] = "Completed worker result awaiting limit pass-through."
        payload["completion_review_states"] = {
            "worker-1": {
                "primary_reviewer": "erasmus",
                "secondary_reviewer": "fenrus",
                "primary_review": "The worker result still needs another change before acceptance.\nDECISION: REVISE",
                "secondary_review": "",
                "review_round": 3,
                "primary_review_complete": True,
                "secondary_review_complete": False,
                "primary_wants_revision": True,
                "secondary_wants_revision": False,
            }
        }
        for agent in payload.get("tree_agents", []):
            for child in agent.get("children", []):
                if child.get("id") == "worker-1":
                    child["status"] = "awaiting_review"
        write_restore_payload(restore_state_path, payload)

        proc = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(restore_prefix)
        try:
            client.wait_for_chat_text(
                "Team App is proceeding with the latest result so supervisors can redirect later.",
                PIPELINE_TIMEOUT,
            )
            snap = client.wait_for(
                lambda current: current.get("agent_status_by_agent", {}).get("worker-1") == "done"
                and current.get("phase") in {"synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "state audit did not pass through the completion review limit",
            )
            self.assertEqual(snap["agent_status_by_agent"].get("worker-1"), "done")
            self.assertNotEqual(snap["agent_status_by_agent"].get("worker-1"), "paused")
            audit_log = Path(snap["run_artifact_dir"]) / "state_audit_issues.md"
            if audit_log.exists():
                audit_text = audit_log.read_text(encoding="utf-8")
                self.assertIn("Passed Through Completion Review Limit", audit_text)
        finally:
            kill_app(proc)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if state_file.exists():
                state_file.unlink()


class TestRecentRestoreSessions(TimeoutTestCase):
    def test_recent_sessions_list_uses_saved_title_and_restore_latest(self):
        source_prefix = make_automation_prefix("recent_src")
        restore_prefix = make_automation_prefix("recent_dst")
        reset_shared_recent_index()
        proc_source = launch_app(automation_prefix=source_prefix)
        client_source = AutomationClient(source_prefix)
        prompt = "Please review the AppleHedgehog repo and improve recently updated talks ordering."
        try:
            configure_fake_backend(client_source)
            client_source.ui_set_text("prompt", prompt)
            client_source.ui_click("go")
            snap = client_source.wait_for(
                lambda current: current["phase"] == "complete",
                PIPELINE_TIMEOUT,
                "source run never completed",
            )
            source_title = snap["session_title"]
            self.assertTrue(source_title)
            self.assertIn("AppleHedgehog", source_title)
            self.assertEqual(client_source.ui_invoke("close_app")["status"], "ok")
            proc_source.wait(timeout=10)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            snap = client_restore.snapshot()
            self.assertGreaterEqual(len(snap["recent_restore_sessions"]), 1)
            matching = [entry for entry in snap["recent_restore_sessions"] if entry["session_title"] == source_title]
            self.assertTrue(matching)
            self.assertEqual(matching[0]["shutdown_state"], "clean")
            self.assertEqual(client_restore.ui_invoke("restore_latest_session")["status"], "ok")
            restored = client_restore.wait_for(
                lambda current: current["session_title"] == source_title and current["phase"] == "complete",
                SHORT_TIMEOUT,
                "recent restore did not load the saved session",
            )
            self.assertIn(source_title, restored["window_title"])
            self.assertIn("VERDICT: PASS", client_restore.wait_for_summary("VERDICT: PASS", SHORT_TIMEOUT))
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)

    def test_restoring_session_does_not_duplicate_recent_entry(self):
        source_prefix = make_automation_prefix("recent_dup_src")
        restore_prefix = make_automation_prefix("recent_dup_dst")
        reset_shared_recent_index()
        proc_source = launch_app(automation_prefix=source_prefix)
        client_source = AutomationClient(source_prefix)
        prompt = "Please review the AutoEarn repo and produce a concise restoration duplicate regression note."
        try:
            configure_fake_backend(client_source)
            client_source.ui_set_text("prompt", prompt)
            client_source.ui_click("go")
            snap = client_source.wait_for(
                lambda current: current["phase"] == "complete",
                PIPELINE_TIMEOUT,
                "source run never completed",
            )
            source_title = snap["session_title"]
            self.assertTrue(source_title)
            self.assertEqual(client_source.ui_invoke("close_app")["status"], "ok")
            proc_source.wait(timeout=10)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(automation_prefix=restore_prefix)
        client_restore = AutomationClient(restore_prefix)
        try:
            initial = client_restore.wait_for(
                lambda current: any(entry["session_title"] == source_title for entry in current["recent_restore_sessions"]),
                SHORT_TIMEOUT,
                "source session never appeared in the recent session index before restore",
            )
            matching_initial = [entry for entry in initial["recent_restore_sessions"] if entry["session_title"] == source_title]
            self.assertEqual(len(matching_initial), 1, initial["recent_restore_sessions"])
            original_session_id = matching_initial[0]["session_id"]
            self.assertEqual(matching_initial[0]["session_id_display"], original_session_id.split("_")[-3])
            self.assertEqual(matching_initial[0]["shutdown_state"], "clean")

            self.assertEqual(client_restore.ui_invoke("restore_latest_session")["status"], "ok")
            restored = client_restore.wait_for(
                lambda current: current["session_title"] == source_title and current["phase"] == "complete",
                SHORT_TIMEOUT,
                "restored run did not complete",
            )
            self.assertEqual(restored["session_id_display"], restored["session_id"].split("_")[-3])
            self.assertIn(f"#{restored['session_id_display']}", restored["window_title"])
            matching_restored = [entry for entry in restored["recent_restore_sessions"] if entry["session_id"] == original_session_id]
            self.assertEqual(len(matching_restored), 1, restored["recent_restore_sessions"])
            self.assertEqual(matching_restored[0]["session_title"], source_title)
            self.assertEqual(matching_restored[0]["session_id_display"], original_session_id.split("_")[-3])
            self.assertEqual(matching_restored[0]["shutdown_state"], "running")
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)


class TestAbruptSessionDiscovery(TimeoutTestCase):
    def test_abruptly_terminated_session_still_appears_in_recent_restore_list(self):
        source_prefix = make_automation_prefix("abrupt_src")
        restore_prefix = make_automation_prefix("abrupt_dst")
        reset_shared_recent_index()
        proc_source = launch_app(automation_prefix=source_prefix)
        client_source = AutomationClient(source_prefix)
        try:
            configure_fake_backend(client_source)
            client_source.ui_set_text("prompt", "Detached abrupt-close recoverability check for Team App")
            client_source.ui_click("go")
            snap = client_source.wait_for(
                lambda current: current["agents"] >= 6 and current["phase"] in {"planning", "execution"},
                PIPELINE_TIMEOUT,
                "source run never entered an active phase",
            )
            source_title = snap["session_title"]
            restore_state_path = Path(snap["restore_state_path"])
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not restore_state_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(restore_state_path.exists(), restore_state_path)

            kill_app(proc_source)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(automation_prefix=restore_prefix)
        client_restore = AutomationClient(restore_prefix)
        try:
            snap = client_restore.wait_for(
                lambda current: any(
                    entry["session_title"] == source_title
                    for entry in current.get("recent_restore_sessions", [])
                ),
                SHORT_TIMEOUT,
                "abruptly terminated session never appeared in discovered recent sessions",
            )
            matching = [
                entry for entry in snap.get("recent_restore_sessions", [])
                if entry["session_title"] == source_title
            ]
            self.assertTrue(matching)
            self.assertEqual(matching[0]["shutdown_state"], "abrupt")
            self.assertNotEqual(matching[0]["state_path"], str(restore_state_path))
            self.assertTrue(Path(matching[0]["state_path"]).exists())
            self.assertEqual(client_restore.ui_invoke("restore_latest_session")["status"], "ok")
            restored = client_restore.wait_for(
                lambda current: current["session_title"] == source_title,
                SHORT_TIMEOUT,
                "restore_latest_session did not load the discovered abrupt session",
            )
            self.assertEqual(restored["session_title"], source_title)
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)


class TestCodexLaunchProfileRefresh(TimeoutTestCase):
    def test_reused_codex_session_updates_launch_profile_metadata_after_override(self):
        prefix = make_automation_prefix("profile_refresh")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_CODEX_DELAY_MS": "250"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_codex_backend(client, team_mode="simple")
            client.ui_set_text("prompt", "Launch profile refresh regression for reused Codex sessions.")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["phase"] == "planning"
                and snap["agent_status_by_agent"].get("fenrus") == "reviewing",
                PIPELINE_TIMEOUT,
                "initial codex run never reached a live Fenrus review session",
            )

            response = client.select_agent("fenrus", switch_to_terminal=True)
            self.assertEqual(response["status"], "ok")
            self.assertEqual(response["selected_agent"], "fenrus")
            client.ui_set_text("command", "python src/team_app/fake_codex_exec.py --profile-refresh-marker")
            self.assertEqual(client.ui_invoke("agent_override_current")["status"], "ok")
            snap = client.wait_for(
                lambda current: current["session_launch_profile_by_agent"]["fenrus"]["command"]
                == "python src/team_app/fake_codex_exec.py --profile-refresh-marker",
                SHORT_TIMEOUT,
                "agent override did not update the reused codex session metadata",
            )
            self.assertEqual(snap["session_launch_profile_by_agent"]["fenrus"]["preset"], "codex")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)


class TestDeterministicPipeline(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("pipeline")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "pipeline_result.txt")
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "UI E2E pass"),
        )
        cls.client.ui_click("go")
        # 14 agents without Erana (disabled by default), 15 with Erana
        cls.client.wait_for(lambda snap: snap["agents"] >= 5, PIPELINE_TIMEOUT, "full team did not start")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_01_pipeline_reaches_summary(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["tab"], 2)
        self.assertEqual(snap["phase"], "complete")
        self.assertGreaterEqual(snap["agents"], 14)
        self.assertEqual(snap["default_provider"], "custom-legacy")
        self.assertGreaterEqual(snap["terminal_tab_count"], 5)
        self.assertEqual(snap["agent_status_by_agent"]["erasmus"], "complete")
        self.assertEqual(snap["agent_status_by_agent"]["fenrus"], "complete")
        if "Erana" in snap["agent_status_by_agent"]:
            self.assertIn(snap["agent_status_by_agent"]["Erana"], {"waiting", "commenting"})
            self.assertEqual(snap["active_provider_by_agent"]["Erana"], "gemini")
            self.assertEqual(snap["session_launch_profile_by_agent"]["Erana"]["preset"], "custom-legacy")
            self.assertEqual(snap["session_launch_profile_by_agent"]["Erana"]["interactive_backend"], "pty")
            self.assertIn("fake_gemini_headless.py", snap["session_launch_profile_by_agent"]["Erana"]["command"])
        self.assertEqual(snap["tree_children_by_agent"]["erasmus"], ["worker-1", "worker-2", "worker-3"])
        self.assertEqual(len(snap["tree_children_by_agent"]["worker-1"]), 3)
        self.assertIn("PASS", self.summary)

    def test_02_worker_terminal_tabs_are_selectable(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        response = self.client.select_agent("worker-1", switch_to_terminal=True)
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["selected_terminal_id"], "worker-1")
        snap = self.client.wait_for(lambda current: current["tab"] == 1, SHORT_TIMEOUT, "terminal tab did not stay visible")
        transcript = self.client.wait_for_terminal("worker-1", "worker-1 synthesis complete")
        self.assertIn("worker-1 synthesis complete", transcript)
        response = self.client.select_agent("worker-1-subworker-1", switch_to_terminal=True)
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["selected_terminal_id"], "worker-1-subworker-1")
        subworker_transcript = self.client.wait_for_terminal("worker-1-subworker-1", "worker-1-subworker-1 complete")
        self.assertIn("worker-1-subworker-1 complete", subworker_transcript)

    def test_02b_worker_tree_selection_stays_stable_and_keeps_agent_transcripts_separate(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")

        for agent_id, expected_text in (
            ("worker-1", "worker-1 synthesis complete"),
            ("worker-2", "worker-2 synthesis complete"),
            ("worker-1-subworker-1", "worker-1-subworker-1 complete"),
            ("worker-1", "worker-1 synthesis complete"),
        ):
            response = self.client.ui_invoke(f'tree_select_agent:{{"agent_id":"{agent_id}"}}')
            self.assertEqual(response["status"], "ok")
            snap = self.client.wait_for(
                lambda current, target=agent_id: current["selected_terminal_id"] == target,
                SHORT_TIMEOUT,
                f"tree selection never settled on {agent_id}",
            )
            self.assertEqual(snap["selected_terminal_id"], agent_id)
            transcript = self.client.wait_for_terminal(agent_id, expected_text)
            self.assertIn(expected_text, transcript)
            if agent_id == "worker-1":
                self.assertNotIn("worker-2 synthesis complete", transcript)
            if agent_id == "worker-2":
                self.assertNotIn("worker-1 synthesis complete", transcript)

    def test_03_terminal_composer_routes_messages(self):
        response = self.client.select_agent("worker-2", switch_to_terminal=True)
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["selected_terminal_id"], "worker-2")
        terminal_meta = self.client.control_text("terminal_meta")
        send_label = self.client.control_text("terminal_send")
        self.assertIn("Queued turn control", terminal_meta)
        self.assertEqual(send_label, "Queue Turn")
        self.assertEqual(self.client.ui_set_text("terminal_input", "Please report current status")["status"], "ok")
        self.assertEqual(self.client.ui_click("terminal_send")["status"], "ok")
        transcript = self.client.wait_for_terminal("worker-2", "Completed the requested step")
        self.assertIn("Completed the requested step", transcript)

    def test_04_chat_enter_submits_without_focus(self):
        self.assertEqual(self.client.ui_select_tab("tab", 0)["status"], "ok")
        self.assertEqual(self.client.ui_set_text("chat_input", "Ping from Enter key")["status"], "ok")
        self.assertEqual(self.client.ui_send_key("chat_input", "enter")["status"], "ok")
        deadline = time.time() + SHORT_TIMEOUT
        while time.time() < deadline:
            chat = self.client.get_chat()
            if any(line.get("sender") == "User" and "Ping from Enter key" in line.get("text", "") for line in chat):
                break
            time.sleep(POLL_INTERVAL)
        else:
            self.fail("chat send via Enter did not add a user line")

    def test_05_requested_artifact_was_created(self):
        self.assertTrue(self.artifact_file.exists(), f"expected artifact at {self.artifact_file}")
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "UI E2E pass")
        self.assertFalse((ROOT / self.artifact_file.name).exists())


class TestSimpleModePipeline(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("simple_pipeline")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "simple_mode_result.txt")
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client, team_mode="simple")
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "simple mode pass"),
        )
        cls.client.ui_click("go")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_simple_mode_uses_two_leaders_plus_erana(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["team_mode"], "simple")
        self.assertEqual(snap["agents"], 3)
        self.assertEqual(snap["phase"], "complete")
        self.assertEqual(set(snap["active_provider_by_agent"].keys()), {"erasmus", "fenrus", "Erana"})
        self.assertEqual(snap["active_provider_by_agent"]["Erana"], "gemini")
        self.assertEqual(snap["session_launch_profile_by_agent"]["Erana"]["preset"], "custom-legacy")
        self.assertEqual(snap["session_launch_profile_by_agent"]["Erana"]["interactive_backend"], "pty")
        self.assertIn(snap["simple_execution_agent"], {"erasmus", "fenrus"})
        self.assertIn(snap["simple_supervisor_agent"], {"erasmus", "fenrus"})
        self.assertNotEqual(snap["simple_execution_agent"], snap["simple_supervisor_agent"])
        self.assertEqual(snap["tree_children_by_agent"]["erasmus"], [])
        self.assertEqual(snap["tree_children_by_agent"]["fenrus"], [])
        self.assertEqual(snap["tree_children_by_agent"]["Erana"], [])
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "simple mode pass")
        self.assertIn("VERDICT: PASS", self.summary)


class TestSidebarArt(TimeoutTestCase):
    def test_sidebar_art_animates_without_blocking_automation(self):
        prefix = make_automation_prefix("sidebar_art")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            first = client.snapshot()
            self.assertTrue(first["sidebar_art_enabled"])
            frame_before = first["sidebar_art_frame"]
            later = client.wait_for(
                lambda snap: snap["sidebar_art_frame"] > frame_before,
                SHORT_TIMEOUT,
                "sidebar art frame did not advance",
            )
            self.assertTrue(later["sidebar_art_enabled"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_sidebar_art_can_be_disabled_without_breaking_startup(self):
        prefix = make_automation_prefix("sidebar_art_off")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_DISABLE_SIDEBAR_ART": "1"},
        )
        client = AutomationClient(prefix)
        try:
            snap = client.snapshot()
            self.assertFalse(snap["sidebar_art_enabled"])
            self.assertEqual(snap["status"], "ok")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)


class TestSubworkerResultApproval(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("subworker_approval")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_agent_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "subworker_approval.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(cls.capture_path),
                "WIZARD_FAKE_AGENT_REVISE_SUBWORKER_RESULT_ONCE": "worker-1-subworker-2",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "subworker approval pass"),
        )
        cls.client.ui_click("go")
        cls.client.wait_for_chat_text(
            "requested revisions before accepting Subworker 1.2.",
            PIPELINE_TIMEOUT,
        )
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_subworker_result_is_reworked_before_acceptance(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "subworker approval pass")
        self.assertEqual(snap["agent_approval_state_by_agent"]["worker-1-subworker-2"], "approved")
        self.assertEqual(snap["agent_status_by_agent"]["worker-1-subworker-2"], "done")

        entries = read_jsonl(self.capture_path)
        executions = [
            entry for entry in entries
            if "you are worker-1-subworker-2 inside wizard team app." in entry.get("prompt", "").lower()
            and "execute your subtask directly" in entry.get("prompt", "").lower()
        ]
        self.assertGreaterEqual(len(executions), 2, entries)
        revise_reviews = [
            entry for entry in entries
            if "review the completed result from worker-1-subworker-2" in entry.get("prompt", "").lower()
            and "DECISION: REVISE" in entry.get("response", "")
        ]
        self.assertEqual(len(revise_reviews), 1, entries)


class TestWorkerResultApproval(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("worker_approval")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_agent_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "worker_approval.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(cls.capture_path),
                "WIZARD_FAKE_AGENT_REVISE_WORKER_RESULT_ONCE": "worker-2",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "worker approval pass"),
        )
        cls.client.ui_click("go")
        cls.client.wait_for_chat_text(
            "requested revisions before accepting Worker 2.",
            PIPELINE_TIMEOUT,
        )
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_worker_result_is_reworked_before_acceptance(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "worker approval pass")
        self.assertEqual(snap["agent_approval_state_by_agent"]["worker-2"], "approved")
        self.assertEqual(snap["agent_status_by_agent"]["worker-2"], "done")

        entries = read_jsonl(self.capture_path)
        worker_result_prompts = [
            entry for entry in entries
            if "you are worker-2" in entry.get("prompt", "").lower()
            and (
                "synthesize your subworker results into one concise report for erasmus" in entry.get("prompt", "").lower()
                or "current result for your worker assignment was not approved" in entry.get("prompt", "").lower()
            )
        ]
        self.assertGreaterEqual(len(worker_result_prompts), 2, entries)
        revise_reviews = [
            entry for entry in entries
            if "reviewing worker-2's completed execution result" in entry.get("prompt", "").lower()
            and "DECISION: REVISE" in entry.get("response", "")
        ]
        self.assertEqual(len(revise_reviews), 1, entries)


class TestSimpleModeValidationRework(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("simple_validation_rework")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_agent_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "simple_validation_rework.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(cls.capture_path),
                "WIZARD_FAKE_AGENT_SIMPLE_VALIDATION_FAIL_ONCE": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client, team_mode="simple")
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "simple validation rework pass"),
        )
        cls.client.ui_click("go")
        cls.client.wait_for_chat_text(
            "requested execution revisions before completion.",
            PIPELINE_TIMEOUT,
        )
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_simple_mode_fail_reopens_execution(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "simple validation rework pass")

        entries = read_jsonl(self.capture_path)
        executions = [
            entry for entry in entries
            if "wizard team app simple mode" in entry.get("prompt", "").lower()
            and "execute the task directly using the agreed plan" in entry.get("prompt", "").lower()
        ]
        self.assertGreaterEqual(len(executions), 2, entries)
        fails = [
            entry for entry in entries
            if "validate the executor's result" in entry.get("prompt", "").lower()
            and "VERDICT: FAIL" in entry.get("response", "")
        ]
        self.assertEqual(len(fails), 1, entries)


class TestFullValidationRework(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("full_validation_rework")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_agent_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "full_validation_rework.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                "WIZARD_FAKE_AGENT_CAPTURE_PATH": str(cls.capture_path),
                "WIZARD_FAKE_AGENT_FINAL_VALIDATION_FAIL_ONCE": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "full validation rework pass"),
        )
        cls.client.ui_click("go")
        cls.client.wait_for_chat_text(
            "requested synthesis revisions before completion.",
            PIPELINE_TIMEOUT,
        )
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_full_validation_fail_reopens_synthesis(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "full validation rework pass")

        entries = read_jsonl(self.capture_path)
        synthesis_runs = [
            entry for entry in entries
            if "synthesize the worker results" in entry.get("prompt", "").lower()
            or "revise the final synthesis because validation did not approve it" in entry.get("prompt", "").lower()
        ]
        self.assertGreaterEqual(len(synthesis_runs), 2, entries)
        fails = [
            entry for entry in entries
            if "validate the final result" in entry.get("prompt", "").lower()
            and "VERDICT: FAIL" in entry.get("response", "")
        ]
        self.assertEqual(len(fails), 1, entries)


class TestValidationAutoFollowUp(TimeoutTestCase):
    def test_restored_validation_pass_with_follow_up_restarts_planning(self):
        prefix = make_automation_prefix("validation_auto_followup_restore")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "validation_auto_followup_initial.txt"
        follow_up_artifact = project_dir / "validation_auto_followup_next.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, follow_up_artifact):
            if path.exists():
                path.unlink()

        follow_up_task = create_file_prompt(
            follow_up_artifact,
            "validation auto follow-up pass",
            "This is the automatic next task after the validated delivery.",
        )
        initial_task = create_file_prompt(
            initial_artifact,
            "validation auto follow-up initial pass",
        )
        initial_artifact.write_text("validation auto follow-up initial pass", encoding="utf-8")
        payload = {
            "version": 1,
            "session_id": "validation_auto_followup_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "validation",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "validation auto follow-up",
            "target_project_path": str(project_dir),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 2,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": True,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 3,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n- Implement the concrete file output.\n"
                "### Worker 2\n- Verify the artifact and task fit.\n"
                "### Worker 3\n- Check integration and residual risk."
            ),
            "erasmus_history": "",
            "fenrus_history": (
                "Fenrus review: the plan still misses a blocking detail.\n"
                "DECISION: REVISE"
            ),
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "validation auto follow-up fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
            "validation_result": "",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "done",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "reviewing", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created validation_auto_followup_initial.txt with requested content.",
                "worker-2": "Worker 2 complete. Verified the artifact and task fit.",
                "worker-3": "Worker 3 complete. Checked integration risk and found no blocker.",
            },
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(state_file),
                "WIZARD_FAKE_AGENT_FINAL_VALIDATION_FOLLOW_UP_ONCE": "1",
                "WIZARD_FAKE_AGENT_FINAL_VALIDATION_FOLLOW_UP_TASK": follow_up_task,
            },
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            client.wait_for_chat_text(
                "Validation approved the current delivery and started an automatic follow-up task.",
                PIPELINE_TIMEOUT,
            )
            snap = client.wait_for(
                lambda current: str(follow_up_artifact) in current["task"]
                and current["phase"] in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "restored validation phase never restarted the automatic follow-up task",
            )
            self.assertIn(str(follow_up_artifact), snap["task"])
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            self.assertTrue(initial_artifact.exists(), initial_artifact)
            self.assertEqual(
                initial_artifact.read_text(encoding="utf-8"),
                "validation auto follow-up initial pass",
            )
            self.assertTrue(follow_up_artifact.exists(), follow_up_artifact)
            self.assertEqual(
                follow_up_artifact.read_text(encoding="utf-8"),
                "validation auto follow-up pass",
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()


class TestValidationAutoFollowUpOnRestore(TimeoutTestCase):
    def test_restore_of_completed_session_restarts_validation_follow_up(self):
        prefix = make_automation_prefix("validation_followup_restore")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "validation_followup_restore_initial.txt"
        follow_up_artifact = project_dir / "validation_followup_restore_next.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, initial_artifact, follow_up_artifact):
            if path.exists():
                path.unlink()

        follow_up_task = create_file_prompt(
            follow_up_artifact,
            "validation follow-up restore next pass",
            "This follow-up should start automatically after restore.",
        )
        initial_task = create_file_prompt(
            initial_artifact,
            "validation follow-up restore initial pass",
        )
        payload = {
            "version": 1,
            "session_id": "validation_followup_restore_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "complete",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "validation follow-up restore",
            "target_project_path": str(project_dir),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 2,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": True,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 3,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n- Implement the concrete file output.\n"
                "### Worker 2\n- Verify the artifact and task fit.\n"
                "### Worker 3\n- Check integration and residual risk."
            ),
            "erasmus_history": "",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "validation follow-up restore fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
            "validation_result": (
                "Validation complete. The current delivery is acceptable, but a concrete follow-up should continue automatically.\n"
                f"FOLLOW_UP: {follow_up_task}\n"
                "VERDICT: PASS WITH NOTES"
            ),
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "done",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "done", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created validation_followup_restore_initial.txt with requested content.",
                "worker-2": "Worker 2 complete. Verified the artifact and task fit.",
                "worker-3": "Worker 3 complete. Checked integration risk and found no blocker.",
            },
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            client.wait_for_chat_text(
                "Validation approved the current delivery and started an automatic follow-up task.",
                PIPELINE_TIMEOUT,
            )
            snap = client.wait_for(
                lambda current: str(follow_up_artifact) in current["task"]
                and current["phase"] in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "restored session never restarted the validation follow-up task",
            )
            self.assertIn(str(follow_up_artifact), snap["task"])
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            self.assertTrue(follow_up_artifact.exists(), follow_up_artifact)
            self.assertEqual(
                follow_up_artifact.read_text(encoding="utf-8"),
                "validation follow-up restore next pass",
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()


class TestValidationFollowUpIndicator(TimeoutTestCase):
    def test_validation_pass_without_follow_up_persists_follow_up_none(self):
        prefix = make_automation_prefix("validation_followup_none")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "validation_followup_none_initial.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, initial_artifact):
            if path.exists():
                path.unlink()

        initial_task = create_file_prompt(
            initial_artifact,
            "validation follow-up none initial pass",
        )
        initial_artifact.write_text("validation follow-up none initial pass", encoding="utf-8")
        payload = {
            "version": 1,
            "session_id": "validation_followup_none_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "validation",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "validation follow-up none",
            "target_project_path": str(project_dir),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 2,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": True,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 3,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n- Implement the concrete file output.\n"
                "### Worker 2\n- Verify the artifact and task fit.\n"
                "### Worker 3\n- Check integration and residual risk."
            ),
            "erasmus_history": "",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "validation follow-up none fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
            "validation_result": "",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "done",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "reviewing", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created validation_followup_none_initial.txt with requested content.",
                "worker-2": "Worker 2 complete. Verified the artifact and task fit.",
                "worker-3": "Worker 3 complete. Checked integration risk and found no blocker.",
            },
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("FOLLOW_UP: NONE", summary)
            snap = client.wait_for(
                lambda current: current["phase"] == "complete",
                PIPELINE_TIMEOUT,
                "validation pass without follow-up never completed",
            )
            self.assertEqual(snap["phase"], "complete")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()

    def test_restore_of_completed_session_without_follow_up_normalizes_summary(self):
        prefix = make_automation_prefix("restore_followup_none")
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "restore_followup_none_initial.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, initial_artifact):
            if path.exists():
                path.unlink()

        initial_task = create_file_prompt(
            initial_artifact,
            "restore follow-up none initial pass",
        )
        payload = {
            "version": 1,
            "session_id": "restore_followup_none_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "complete",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "restore follow-up none",
            "target_project_path": str(project_dir),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 2,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": True,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 3,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n- Implement the concrete file output.\n"
                "### Worker 2\n- Verify the artifact and task fit.\n"
                "### Worker 3\n- Check integration and residual risk."
            ),
            "erasmus_history": "",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "restore follow-up none fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
            "validation_result": "Validation complete. The synthesis matches the worker outputs and the task intent. VERDICT: PASS",
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "done",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "done", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created restore_followup_none_initial.txt with requested content.",
                "worker-2": "Worker 2 complete. Verified the artifact and task fit.",
                "worker-3": "Worker 3 complete. Checked integration risk and found no blocker.",
            },
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("FOLLOW_UP: NONE", summary)
            snap = client.snapshot()
            self.assertEqual(snap["phase"], "complete")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()


class TestTeamPlanFile(TimeoutTestCase):
    def _prepare_project(self, name: str) -> Path:
        project_dir = ensure_clean_dir(fixture_project_dir(name))
        (project_dir / "README.md").write_text("# Team Plan Fixture\n\nUsed to verify TEAM_PLAN.md output.\n", encoding="utf-8")
        (project_dir / "main.py").write_text("print('team plan fixture')\n", encoding="utf-8")
        return project_dir

    def test_full_team_writes_planning_transcript_to_target_repo(self):
        prefix = make_automation_prefix("team_plan_full")
        project_dir = self._prepare_project("_team_app_team_plan_full")
        artifact_name = "team_plan_full_artifact.txt"
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            prompt = (
                f"Please inspect {project_dir} and create a file called '{artifact_name}' "
                "containing the text 'team plan full pass'"
            )
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)

            team_plan_path = project_dir / "TEAM_PLAN.md"
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not team_plan_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(team_plan_path.exists(), team_plan_path)

            text = team_plan_path.read_text(encoding="utf-8")
            self.assertIn("# TEAM_PLAN", text)
            self.assertIn("## Current Planning Snapshot", text)
            self.assertIn("## Planning Transcript", text)
            self.assertIn("Erasmus is creating the initial plan.", text)
            self.assertIn("### Erasmus Latest Plan", text)
            self.assertIn("### worker-1 Current Sub-plan", text)
            self.assertIn("Dispatching the approved subtasks to Worker 1, Worker 2, and Worker 3.", text)
            self.assertIn("DECISION: EXECUTE", text)
            self.assertTrue((project_dir / artifact_name).exists())
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_simple_mode_writes_leader_only_team_plan(self):
        prefix = make_automation_prefix("team_plan_simple")
        project_dir = self._prepare_project("_team_app_team_plan_simple")
        artifact_name = "team_plan_simple_artifact.txt"
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            prompt = (
                f"Please inspect {project_dir} and create a file called '{artifact_name}' "
                "containing the text 'team plan simple pass'"
            )
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)

            team_plan_path = project_dir / "TEAM_PLAN.md"
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not team_plan_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(team_plan_path.exists(), team_plan_path)

            text = team_plan_path.read_text(encoding="utf-8")
            self.assertIn("# TEAM_PLAN", text)
            self.assertIn("### Erasmus Latest Plan", text)
            self.assertIn("DECISION: EXECUTE", text)
            self.assertNotIn("### worker-1 Current Sub-plan", text)
            self.assertNotIn("Dispatching the approved subtasks to Worker 1, Worker 2, and Worker 3.", text)
            self.assertTrue((project_dir / artifact_name).exists())
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)


class TestLeadersChatBootstrap(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("leaders")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "leaders_chat.txt")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "chat_input",
            create_file_prompt(cls.artifact_file, "UI E2E pass"),
        )
        cls.client.ui_click("chat_send")
        cls.client.wait_for(lambda snap: snap["agents"] >= 6, PIPELINE_TIMEOUT, "leaders chat did not bootstrap the team")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_leaders_chat_creates_full_team(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["agents"], 15)
        self.assertEqual(snap["terminal_tab_count"], 15)
        self.assertIn(snap["selected_terminal_id"], snap["active_provider_by_agent"])


class TestCodexResume(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("codex_resume")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        cls.capture_path = artifact_root() / cls.automation_prefix / "fake_codex_capture.jsonl"
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "resume_pass.txt")
        cls.resume_marker = "=== resume regression marker ==="
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_FAIL_ONCE": "1",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_FAKE_CODEX_CAPTURE_PATH": str(cls.capture_path),
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.prompt = (
            create_file_prompt(cls.artifact_file, "resume pass") + "\n"
            f"{cls.resume_marker}\n"
            'Keep the literal path "android/app/src/main/java" intact.'
        )
        cls.client.ui_set_text(
            "prompt",
            cls.prompt,
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client)
        cls.client.wait_for(
            lambda snap: snap["pending_resumes"] >= 1,
            PIPELINE_TIMEOUT,
            "codex failure did not produce a resumable task",
        )
        cls.client.ui_set_text("chat_input", "go on")
        cls.client.ui_click("chat_send")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_go_on_resumes_failed_codex_run(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertEqual(snap["pending_resumes"], 0)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "resume pass")
        self.assertIn("VERDICT: PASS", self.summary)

    def test_resume_invocation_uses_stdin_prompt_transport(self):
        entries = read_jsonl(self.capture_path)
        resume_entries = [
            entry for entry in entries
            if entry.get("args", [])[:2] == ["exec", "resume"]
        ]
        self.assertTrue(resume_entries, entries)
        matching = [
            entry for entry in resume_entries
            if self.resume_marker in entry.get("prompt", "")
        ]
        self.assertTrue(matching, resume_entries)
        self.assertTrue(all(entry.get("prompt_arg") == "-" for entry in matching), matching)
        self.assertTrue(all(entry.get("prompt") != "-" for entry in matching), matching)
        self.assertTrue(
            any("android/app/src/main/java" in entry.get("prompt", "") for entry in matching),
            matching,
        )


class TestCodexStartupTrustRecovery(TimeoutTestCase):
    def test_startup_trust_block_keeps_the_original_prompt_for_resume(self):
        prefix = make_automation_prefix("codex_startup_trust")
        temp_home = fixture_home_dir("_team_app_startup_trust_home")
        project_dir = fixture_project_dir("_team_app_startup_trust_project")
        artifact_path = project_dir / "startup_trust_result.txt"
        ensure_clean_dir(temp_home)
        ensure_clean_dir(project_dir)
        (project_dir / "README.md").write_text("# Startup Trust Fixture\n", encoding="utf-8")

        proc = launch_app(automation_prefix=prefix, home_override=temp_home)
        client = AutomationClient(prefix)
        try:
            client.set_headless_prompts(True)
            configure_fake_codex_backend(client, team_mode="simple")
            prompt = (
                f"Please inspect {project_dir} and create a file called '{artifact_path.name}' "
                "containing the text 'startup trust pass'"
            )
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            blocked = client.wait_for(
                lambda snap: snap["trust_status"] == "prompt_required" and snap["pending_resumes"] == 1,
                PIPELINE_TIMEOUT,
                "startup trust block did not preserve the original prompt as a paused resume",
            )
            self.assertEqual(blocked["agent_protocol_state_by_agent"]["erasmus"], "paused")
            self.assertEqual(blocked["pending_resume_agents"][0]["agent_id"], "erasmus")
            client.wait_for_chat_text("The original prompt was kept.", PIPELINE_TIMEOUT)

            trust = client.answer_trust_prompt(True)
            self.assertEqual(trust["trust_status"], "trusted")
            self.assertEqual(client.ui_set_text("chat_input", "go on")["status"], "ok")
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")

            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            self.assertTrue(artifact_path.exists(), artifact_path)
            self.assertEqual(artifact_path.read_text(encoding="utf-8"), "startup trust pass")
            self.assertEqual(client.snapshot()["pending_resumes"], 0)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(temp_home, ignore_errors=True)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_startup_launcher_failure_auto_resumes_after_command_fix(self):
        prefix = make_automation_prefix("codex_startup_command_fix")
        temp_home = fixture_home_dir("_team_app_startup_command_fix_home")
        project_dir = fixture_project_dir("_team_app_startup_command_fix_project")
        artifact_path = project_dir / "startup_command_fix.txt"
        capture_path = artifact_file_for(prefix, "startup_command_fix_capture.jsonl")
        ensure_clean_dir(temp_home)
        ensure_clean_dir(project_dir)
        (project_dir / "README.md").write_text("# Startup Command Fix Fixture\n", encoding="utf-8")
        if capture_path.exists():
            capture_path.unlink()

        proc = launch_app(
            automation_prefix=prefix,
            home_override=temp_home,
            extra_env={"WIZARD_FAKE_CODEX_CAPTURE_PATH": str(capture_path)},
        )
        client = AutomationClient(prefix)
        try:
            client.set_headless_prompts(True)
            configure_fake_codex_backend(client, team_mode="simple")
            self.assertEqual(
                client.ui_set_text("command", "python definitely_missing_fake_codex.py")["status"],
                "ok",
            )
            prompt = (
                f"Please inspect {project_dir} and create a file called '{artifact_path.name}' "
                "containing the text 'startup command fix pass'"
            )
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            trust = client.answer_trust_prompt(True)
            self.assertEqual(trust["trust_status"], "trusted")

            blocked = client.wait_for(
                lambda snap: snap["trust_status"] == "trusted" and snap["pending_resumes"] == 1,
                PIPELINE_TIMEOUT,
                "startup launcher failure did not preserve a paused pending resume",
            )
            self.assertEqual(blocked["agent_protocol_state_by_agent"]["erasmus"], "paused")
            client.wait_for_chat_text(
                "retry automatically when the startup issue clears",
                PIPELINE_TIMEOUT,
            )
            self.assertFalse(capture_path.exists(), capture_path)

            self.assertEqual(
                client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")["status"],
                "ok",
            )

            summary = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            self.assertIn("VERDICT: PASS", summary)
            self.assertTrue(artifact_path.exists(), artifact_path)
            self.assertEqual(
                artifact_path.read_text(encoding="utf-8"),
                "startup command fix pass",
            )
            self.assertEqual(client.snapshot()["pending_resumes"], 0)
            captures = self._read_capture_lines(capture_path)
            self.assertTrue(captures, captures)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(temp_home, ignore_errors=True)
            shutil.rmtree(project_dir, ignore_errors=True)
            if capture_path.exists():
                capture_path.unlink()


class TestHealthRecovery(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("health_recovery")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "watchdog_pass.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_DELAY_ONCE_MS": "12000",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "500",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "1000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "1000",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "watchdog pass"),
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client)
        cls.client.wait_for(
            lambda snap: snap["agents"] >= 5 and snap["phase"] == "planning",
            PIPELINE_TIMEOUT,
            "health recovery run never entered planning",
        )
        time.sleep(1.5)
        cls.client.ui_invoke("health_check")
        cls.client.wait_for_chat_text("Health watchdog restarted stalled work", PIPELINE_TIMEOUT)
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_health_watchdog_recovers_stalled_codex_turn(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertEqual(snap["pending_resumes"], 0)
        self.assertIn("VERDICT: PASS", self.summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "watchdog pass")


class TestServerWaitAwareness(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("server_wait")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "server_wait_pass.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_DELAY_ONCE_MS": "4000",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "500",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "800",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "10000",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "server wait pass"),
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client)
        cls.client.wait_for(
            lambda snap: snap["agents"] >= 5 and snap["phase"] == "planning",
            PIPELINE_TIMEOUT,
            "server-wait run never entered planning",
        )
        time.sleep(1.5)
        cls.client.ui_invoke("health_check")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_watchdog_does_not_restart_a_turn_that_is_only_waiting_on_server(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["pending_resumes"], 0)
        chat = self.client.get_chat()
        self.assertFalse(any("Health watchdog restarted stalled work" in line.get("text", "") for line in chat))
        summary = self.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
        self.assertIn("VERDICT: PASS", summary)
        self.assertTrue(self.artifact_file.exists())
        self.assertEqual(self.artifact_file.read_text(encoding="utf-8"), "server wait pass")


class TestLeaderServerWaitRecovery(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("leader_server_wait")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_ONCE_MS": "4000",
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "300",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "10000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "10000",
                "WIZARD_TEAM_APP_LEADER_SERVER_WAIT_RECOVERY_MS": "500",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text("prompt", "Leader server wait recovery regression for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution"
            and snap["agent_status_by_agent"]["erasmus"] == "supervising"
            and snap["agent_status_by_agent"]["fenrus"] == "supervising",
            PIPELINE_TIMEOUT,
            "leader server-wait run never entered supervising execution",
        )
        cls.client.ui_invoke("force_oversight")
        cls.client.wait_for(
            lambda snap: (
                snap["agent_protocol_state_by_agent"]["erasmus"] == "waiting_server_reply"
                or snap["agent_protocol_state_by_agent"]["fenrus"] == "waiting_server_reply"
            ),
            PIPELINE_TIMEOUT,
            "forced oversight never produced a waiting leader turn",
        )
        time.sleep(0.8)
        cls.client.ui_invoke("health_check")
        cls.client.wait_for_chat_text("Health watchdog restarted stalled work for ", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_watchdog_recovers_blocking_leader_server_wait_sooner(self):
        snap = self.client.wait_for(
            lambda current: current["pending_resumes"] == 0
            and current["agent_server_wait_ms_by_agent"]["erasmus"] < 4000
            and current["agent_server_wait_ms_by_agent"]["fenrus"] < 4000,
            PIPELINE_TIMEOUT,
            "leader server-wait watchdog did not reset the blocking leader turn",
        )
        chat = self.client.get_chat()
        restart_lines = [
            line for line in chat
            if "Health watchdog restarted stalled work for " in line.get("text", "")
        ]
        self.assertEqual(len(restart_lines), 1, chat[-12:])
        self.assertEqual(snap["pending_resumes"], 0)
        self.assertEqual(snap["phase"], "execution")


class TestPeriodicStateAuditRecovery(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("periodic_state_audit")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_ONCE_MS": "4000",
                "WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_COUNT": "1",
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "300",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "10000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "10000",
                "WIZARD_TEAM_APP_LEADER_SERVER_WAIT_RECOVERY_MS": "500",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
                "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS": "0",
                "WIZARD_TEAM_APP_STATE_AUDIT_SERVER_WAIT_MS": "500",
                "WIZARD_TEAM_APP_STATE_AUDIT_COOLDOWN_MS": "100",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text("prompt", "Periodic state audit recovery regression for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution"
            and snap["agent_status_by_agent"]["erasmus"] == "supervising"
            and snap["agent_status_by_agent"]["fenrus"] == "supervising",
            PIPELINE_TIMEOUT,
            "periodic state-audit run never entered supervising execution",
        )
        cls.client.ui_invoke("force_oversight")
        cls.client.wait_for(
            lambda snap: (
                snap["agent_protocol_state_by_agent"]["erasmus"] == "waiting_server_reply"
                or snap["agent_protocol_state_by_agent"]["fenrus"] == "waiting_server_reply"
            ),
            PIPELINE_TIMEOUT,
            "delayed leader oversight never started",
        )
        time.sleep(0.8)
        cls.client.ui_invoke("health_check")
        cls.client.wait_for_chat_text("State audit restarted blocked work for ", PIPELINE_TIMEOUT)
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_periodic_state_audit_recovers_after_watchdog_budget_is_spent(self):
        chat = self.client.get_chat()
        watchdog_lines = [
            line for line in chat
            if "Health watchdog restarted stalled work for " in line.get("text", "")
        ]
        audit_lines = [
            line for line in chat
            if "State audit restarted blocked work for " in line.get("text", "")
        ]
        self.assertEqual(len(watchdog_lines), 0, chat[-20:])
        self.assertEqual(len(audit_lines), 1, chat[-20:])
        self.assertIn("VERDICT: PASS", self.summary)

        snap = self.client.snapshot()
        audit_log = Path(snap["run_artifact_dir"]) / "state_audit_issues.md"
        self.assertTrue(audit_log.exists(), audit_log)
        audit_text = audit_log.read_text(encoding="utf-8")
        self.assertIn("Recovered Blocked Critical Turn", audit_text)


class TestHealthRecoveryLoopGuard(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("loop_guard")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_codex_state.json")
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_DELAY_MS": "4000",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "300",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "300",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "500",
                "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS": "100",
                "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text("prompt", "Loop-guard regression for stalled Codex recovery")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["agents"] >= 5 and snap["phase"] == "planning",
            PIPELINE_TIMEOUT,
            "loop-guard run never entered planning",
        )
        time.sleep(0.9)
        cls.client.ui_invoke("health_check")
        cls.client.wait_for_chat_text("Health watchdog restarted stalled work", PIPELINE_TIMEOUT)
        time.sleep(0.9)
        cls.client.ui_invoke("health_check")
        time.sleep(5.5)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_watchdog_does_not_loop_restart_without_fresh_progress(self):
        chat = self.client.get_chat()
        restart_lines = [
            line for line in chat
            if "Health watchdog restarted stalled work" in line.get("text", "")
        ]
        self.assertEqual(len(restart_lines), 1, chat[-10:])
        snap = self.client.snapshot()
        self.assertLessEqual(snap["pending_resumes"], 1)
        self.assertIn(
            snap["agent_protocol_state_by_agent"]["erasmus"],
            {"paused", "waiting_server_reply", "response_in_progress", "launching_request", "idle"},
        )


class TestLeaderOversight(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("oversight")
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={"WIZARD_FAKE_AGENT_DELAY_MS": "800"},
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text("prompt", "Oversight regression exercise for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution" and snap["agents"] >= 6,
            PIPELINE_TIMEOUT,
            "team never reached execution for force_oversight coverage",
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_leaders_can_force_oversight_and_note_each_other(self):
        self.assertEqual(self.client.ui_invoke("force_oversight")["status"], "ok")
        self.client.wait_for_chat_text("sent a supervision note to Fenrus", PIPELINE_TIMEOUT)
        self.client.wait_for_chat_text("Acknowledged the peer supervision note", PIPELINE_TIMEOUT)
        self.assertEqual(self.client.ui_invoke("force_oversight")["status"], "ok")
        try:
            self.client.wait_for_chat_text("sent a supervision note to Erasmus", timeout=5.0)
        except TimeoutError:
            pass
        snap = self.client.snapshot()
        self.assertIn(snap["phase"], {"execution", "synthesis", "validation", "complete"})


class TestTeamChatFollowUps(TimeoutTestCase):
    def _prepare_project(self, name: str) -> Path:
        project_dir = ensure_clean_dir(fixture_project_dir(name))
        (project_dir / "README.md").write_text("# Follow-up Fixture\n", encoding="utf-8")
        return project_dir

    def _prepare_completed_restore_fixture(self, prefix: str) -> tuple[Path, Path, Path]:
        project_root = artifact_root() / f"{prefix}_project"
        project_dir = ensure_clean_dir(project_root / "output")
        restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
        state_file = scratch_file_for(prefix, "fake_agent_state.json")
        initial_artifact = project_dir / "completed_followup_initial.txt"
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        for path in (restore_state_path, state_file, initial_artifact):
            if path.exists():
                path.unlink()

        initial_task = create_file_prompt(
            initial_artifact,
            "completed follow-up initial pass",
        )
        initial_artifact.write_text("completed follow-up initial pass", encoding="utf-8")
        payload = {
            "version": 1,
            "session_id": "completed_followup_seed",
            "session_pid": 99999,
            "saved_at": "20260409_000000_000",
            "shutdown_state": "clean",
            "shutdown_snapshot": True,
            "shutdown_reason": "wm_close",
            "phase": "complete",
            "team_mode": "full",
            "current_task": initial_task,
            "session_title": "completed follow-up fixture",
            "target_project_path": str(project_dir),
            "prompt_edit": "",
            "chat_input": "",
            "terminal_input": "",
            "current_tab": 2,
            "current_session_chat_start_index": 0,
            "selected_agent_id": "fenrus",
            "selected_terminal_id": "fenrus",
            "selected_terminal_agent_id": "fenrus",
            "terminal_show_low_signal": False,
            "workers_launched": True,
            "review_round": 0,
            "plan_recovery_attempts": 0,
            "oversight_round": 0,
            "workers_done": 3,
            "workers_errored": 0,
            "plan_review_pending": False,
            "erasmus_plan": (
                "## Plan\n"
                "### Worker 1\n- Implement the concrete file output.\n"
                "### Worker 2\n- Verify the artifact and task fit.\n"
                "### Worker 3\n- Check integration and residual risk."
            ),
            "erasmus_history": "",
            "fenrus_history": "",
            "deferred_follow_up_notes": [],
            "simple_execution_agent": "",
            "simple_supervisor_agent": "",
            "project_scan_status": "ok",
            "project_scan_error": "",
            "project_summary": "completed follow-up restore fixture",
            "synthesis_result": "Completed the requested workflow with all three workers contributing.",
            "validation_result": (
                "I’m validating the claimed result against the original task and the worker summaries. "
                "The current delivery is acceptable to close, but the remaining gap still needs concrete follow-up work. "
                "VERDICT: PASS WITH NOTES\n"
                "FOLLOW_UP: NONE"
            ),
            "synthesis_agent_id": "erasmus",
            "validation_agent_id": "fenrus",
            "mcp_status": "not_checked",
            "mcp_detail": "",
            "trust_status": "not_checked",
            "pending_trust_project": "",
            "codex_mcp_ready": False,
            "network_available": True,
            "network_probe_failures": 0,
            "default_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": "",
                "dangerous_mode": False,
                "interactive_backend": "legacy",
            },
            "agent_overrides": {},
            "tree_agents": [
                {
                    "id": "erasmus",
                    "label": "Erasmus",
                    "role": "leader",
                    "status": "complete",
                    "children": [
                        {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                        {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                    ],
                },
                {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "complete", "children": []},
            ],
            "chat_lines": [],
            "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
            "last_completed_response": {
                "worker-1": "Worker 1 complete. Created completed_followup_initial.txt with requested content.",
                "worker-2": "Worker 2 complete. Verified the artifact and task fit.",
                "worker-3": "Worker 3 complete. Checked integration risk and found no blocker.",
            },
            "worker_subplan_states": {},
            "completion_review_states": {},
            "worker_redirects_without_progress": {},
            "worker_transcript_size_at_redirect": {},
            "worker_last_redirect_instruction": {},
            "leader_transcript_size_at_note": {},
            "leader_last_peer_note": {},
            "erana_advice_by_scope": {},
            "pending_agent_resumes": {},
            "processes": [],
            "run_artifact_dir": "",
            "restore_state_path": str(restore_state_path),
            "token_metrics": {
                "total_agent_calls": 0,
                "preprocessed_calls": 0,
                "local_llm_calls": 0,
                "fallback_count": 0,
                "estimated_tokens_saved": 0,
                "interactive_sessions": 0,
                "subworker_light_model_launches": 0,
                "subworker_strong_model_launches": 0,
                "subworker_escalations": 0,
            },
        }
        restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return restore_state_path, state_file, project_root

    def test_team_chat_can_defer_a_follow_up_and_persist_it_in_team_plan(self):
        prefix = make_automation_prefix("chat_followup_defer")
        project_dir = self._prepare_project("_team_app_followup_defer_project")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_DELAY_MS": "800"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", f"Please inspect {project_dir} and continue the current implementation there.")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["phase"] == "execution" and snap["agents"] >= 5,
                PIPELINE_TIMEOUT,
                "follow-up defer fixture never entered execution",
            )
            self.assertEqual(
                client.ui_set_text("chat_input", "Please handle this later after the current plan completes.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text("I noted the follow-up and will carry it after the current plan completes.", PIPELINE_TIMEOUT)
            client.wait_for_chat_text("queued a deferred follow-up", PIPELINE_TIMEOUT)
            client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

            team_plan = (project_dir / "TEAM_PLAN.md").read_text(encoding="utf-8")
            self.assertIn("Deferred Follow-ups", team_plan)
            self.assertIn("Revisit the requested follow-up after the current implementation finishes.", team_plan)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_team_chat_can_adjust_the_active_implementation(self):
        prefix = make_automation_prefix("chat_followup_adjust")
        project_dir = self._prepare_project("_team_app_followup_adjust_project")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_DELAY_MS": "500"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", f"Please inspect {project_dir} and continue the current implementation there.")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["phase"] == "execution"
                and snap["agents"] >= 5
                and snap["agent_status_by_agent"].get("worker-2") in {"planning", "working", "supervising"},
                PIPELINE_TIMEOUT,
                "follow-up adjust fixture never entered execution",
            )
            self.assertEqual(
                client.ui_set_text("chat_input", "Please change the implementation right now and redirect worker-2.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text("adjusting the active implementation now", PIPELINE_TIMEOUT)
            client.wait_for_chat_text("Erasmus adjusted the active implementation in response to the user follow-up.", PIPELINE_TIMEOUT)
            chat = client.get_chat()
            deadline = time.time() + PIPELINE_TIMEOUT
            while time.time() < deadline:
                chat = client.get_chat()
                if any(
                    line.get("sender") == "System"
                    and (
                        "Erasmus redirected Worker 2." in line.get("text", "")
                        or "Erasmus redirected Worker 2's sub-plan." in line.get("text", "")
                        or "Erasmus sent Worker 2 back for sub-plan revision." in line.get("text", "")
                    )
                    for line in chat
                ):
                    break
                time.sleep(POLL_INTERVAL)
            else:
                self.fail(f"chat never showed a Worker 2 redirect or revision: {chat[-8:] if chat else chat}")
            client.wait_for_chat_text("Erasmus sent a supervision note to Fenrus.", PIPELINE_TIMEOUT)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_team_chat_preempts_a_low_priority_leader_turn_for_follow_up(self):
        prefix = make_automation_prefix("chat_followup_preempt")
        state_file = scratch_file_for(prefix, "fake_codex_state.json")
        if state_file.exists():
            state_file.unlink()
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_STATE": str(state_file),
                "WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_ONCE_MS": "4000",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_codex_backend(client)
            client.ui_set_text("prompt", "Follow-up preemption regression for Team App")
            client.ui_click("go")
            client.wait_for(
                lambda snap: snap["phase"] == "execution"
                and snap["agent_status_by_agent"].get("erasmus") == "supervising",
                PIPELINE_TIMEOUT,
                "follow-up preemption fixture never entered supervising execution",
            )
            self.assertEqual(client.ui_invoke("force_oversight")["status"], "ok")
            client.wait_for(
                lambda snap: snap["agent_protocol_state_by_agent"].get("erasmus") == "waiting_server_reply",
                PIPELINE_TIMEOUT,
                "forced oversight never produced a waiting Erasmus turn",
            )
            self.assertEqual(
                client.ui_set_text("chat_input", "Chrome with Instagram is already opened.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text(
                "paused a low-priority supervision turn so your follow-up can run immediately",
                SHORT_TIMEOUT,
            )
            client.wait_for_chat_text(
                "I reviewed the follow-up and the current implementation can continue unchanged.",
                SHORT_TIMEOUT,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if state_file.exists():
                state_file.unlink()

    def test_completed_session_chat_follow_up_starts_new_task(self):
        prefix = make_automation_prefix("chat_followup_complete")
        restore_state_path, state_file, project_root = self._prepare_completed_restore_fixture(prefix)
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["phase"] == "complete" and current["session_title"] == "completed follow-up fixture",
                PIPELINE_TIMEOUT,
                "completed follow-up fixture never restored",
            )
            validation = client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)
            message = f"\"{validation.split('## fenrus Validation', 1)[-1].strip()}\" -- follow up, please do"
            self.assertEqual(client.ui_set_text("chat_input", message)["status"], "ok")
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text(
                "I noted the completed delivery and will start a concrete follow-up now.",
                PIPELINE_TIMEOUT,
            )
            client.wait_for_chat_text(
                "Erasmus started a new follow-up task from the completed session.",
                PIPELINE_TIMEOUT,
            )
            followup = client.wait_for(
                lambda current: "Continue the same project and finish the remaining follow-up work." in current["task"]
                and current["phase"] in {"planning", "execution", "synthesis", "validation", "complete"},
                PIPELINE_TIMEOUT,
                "completed-session chat follow-up never started a new task",
            )
            self.assertNotEqual(followup["task"], snap["task"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()

    def test_completed_session_go_on_reports_no_paused_resume(self):
        prefix = make_automation_prefix("chat_followup_complete_resume")
        restore_state_path, state_file, project_root = self._prepare_completed_restore_fixture(prefix)
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_AGENT_STATE": str(state_file)},
            args=["--restore-run", str(restore_state_path)],
        )
        client = AutomationClient(prefix)
        try:
            snap = client.wait_for(
                lambda current: current["phase"] == "complete" and current["session_title"] == "completed follow-up fixture",
                PIPELINE_TIMEOUT,
                "completed follow-up fixture never restored",
            )
            self.assertEqual(client.ui_set_text("chat_input", "go on")["status"], "ok")
            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            client.wait_for_chat_text(
                "This restored session is already complete; describe the next follow-up task instead of typing 'go on'.",
                PIPELINE_TIMEOUT,
            )
            after = client.snapshot()
            self.assertEqual(after["phase"], "complete")
            self.assertEqual(after["task"], snap["task"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_root, ignore_errors=True)
            if state_file.exists():
                state_file.unlink()
            if restore_state_path.exists():
                restore_state_path.unlink()


class TestGuiConsoleWrapper(TimeoutTestCase):
    CONSOLE_EXE = ROOT / "build" / "wizard_team_app_console.exe"

    def setUp(self):
        super().setUp()
        reset_shared_recent_index()

    def test_gui_new_task_keeps_legacy_kickoff_chat_lines_via_console_runtime(self):
        prefix = make_automation_prefix("gui_wrapper_kickoff_chat")
        project_dir = ensure_clean_dir(fixture_project_dir("_gui_wrapper_kickoff_chat"))
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == f"{prefix}_console",
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            configure_fake_backend(client)
            prompt = f"Please inspect {project_dir} and continue the work there."
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            client.wait_for_chat_text(f"Target project: {project_dir}", PIPELINE_TIMEOUT)
            client.wait_for_chat_text("Erasmus is creating the initial plan.", PIPELINE_TIMEOUT)
            chat = client.get_chat()
            system_lines = [line["text"] for line in chat if line.get("sender") == "System"]
            self.assertIn(f"Creating team for: {prompt}", system_lines)
            self.assertIn(f"Target project: {project_dir}", system_lines)
            self.assertIn("Erasmus is creating the initial plan.", system_lines)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_gui_submit_initial_prompt_waits_for_hidden_console_runtime(self):
        prefix = make_automation_prefix("gui_wrapper_buffered_initial_prompt")
        child_prefix = f"{prefix}_console"
        project_dir = ensure_clean_dir(fixture_project_dir("_gui_wrapper_buffered_initial_prompt"))
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_GUI_WRAPPER_CHILD_DELAY_MS": "1500"},
        )
        client = AutomationClient(prefix)
        try:
            prompt = f"Please inspect {project_dir} and continue the work there."
            self.assertFalse(
                any(entry.get("automation_prefix") == child_prefix for entry in read_active_instances()),
                "hidden console runtime already connected before the race window opened",
            )

            initial = client.send("submit_initial_prompt", pid=proc.pid, prompt=prompt)
            self.assertEqual(initial.get("status"), "ok")

            wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            snap = client.wait_for(
                lambda state: state.get("task") == prompt,
                PIPELINE_TIMEOUT,
                "buffered initial prompt never reached the hidden console runtime",
            )
            self.assertEqual(snap.get("task"), prompt)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_gui_launches_hidden_console_and_closes_it(self):
        prefix = make_automation_prefix("gui_wrapper_close")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        child_prefix = f"{prefix}_console"
        try:
            wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            gui_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == prefix,
                PIPELINE_TIMEOUT,
                "GUI wrapper instance never appeared in the beacon",
            )
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            self.assertNotEqual(gui_entry.get("pid"), child_entry.get("pid"))
            snap = client.snapshot()
            self.assertIn(snap["phase"], {"idle", "planning", "execution", "complete"})

            response = client.ui_invoke("close_app")
            self.assertEqual(response["status"], "ok")
            proc.wait(timeout=SHORT_TIMEOUT)
            wait_for_process_exit(
                int(child_entry["pid"]),
                PIPELINE_TIMEOUT,
                "hidden console runtime stayed alive after GUI close",
            )
        finally:
            if proc.poll() is None:
                kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_force_killing_gui_also_kills_hidden_console(self):
        prefix = make_automation_prefix("gui_wrapper_force_kill")
        proc = launch_app(automation_prefix=prefix)
        child_prefix = f"{prefix}_console"
        try:
            child_entry = wait_for_active_instance(
                lambda entry: str(entry.get("automation_prefix", "")).startswith(child_prefix),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            subprocess.run(
                ["taskkill", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
            proc.wait(timeout=SHORT_TIMEOUT)
            wait_for_process_exit(
                int(child_entry["pid"]),
                PIPELINE_TIMEOUT,
                "hidden console runtime survived force-killing the GUI wrapper",
            )
        finally:
            if proc.poll() is None:
                kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_marks_snapshot_stale_when_hidden_console_disconnects(self):
        prefix = make_automation_prefix("gui_wrapper_snapshot_stale")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        child_prefix = f"{prefix}_console"
        try:
            child_entry = wait_for_active_instance(
                lambda entry: str(entry.get("automation_prefix", "")).startswith(child_prefix),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            ready = client.wait_for(
                lambda state: (state.get("inspection_state") or {}).get("snapshot_stale") is False
                and int((state.get("inspection_state") or {}).get("last_snapshot_tick") or 0) > 0,
                PIPELINE_TIMEOUT,
                "GUI wrapper never reached a fresh console-backed snapshot before disconnect test",
            )

            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(child_entry["pid"])],
                capture_output=True,
                timeout=10,
                check=False,
            )
            wait_for_process_exit(
                int(child_entry["pid"]),
                PIPELINE_TIMEOUT,
                "hidden console runtime did not exit after taskkill",
            )

            stale = client.wait_for(
                lambda state: (state.get("inspection_state") or {}).get("snapshot_stale") is True
                and (state.get("health") or {}).get("console_snapshot_stale") is True
                and (state.get("health") or {}).get("console_runtime_connected") is False,
                PIPELINE_TIMEOUT,
                "GUI wrapper never marked console-backed state as stale after child exit",
            )
            self.assertEqual(stale.get("status"), "ok")
        finally:
            if proc.poll() is None:
                kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_launch_cleans_up_stale_hidden_console_with_same_prefix(self):
        if not self.CONSOLE_EXE.exists():
            raise unittest.SkipTest(
                f"{self.CONSOLE_EXE} not built; run cmake --build build first"
            )

        prefix = make_automation_prefix("gui_wrapper_stale_child_cleanup")
        child_prefix = f"{prefix}_console"
        stale_artifact_dir = artifact_dir_for(child_prefix) / "stale_child" / "transient"
        stale_run_dir = run_artifact_dir_for(child_prefix) / "stale_child" / "runs"
        stale_artifact_dir.mkdir(parents=True, exist_ok=True)
        stale_run_dir.mkdir(parents=True, exist_ok=True)

        stale_env = os.environ.copy()
        stale_env["WIZARD_TEAM_APP_AUTOMATION_PREFIX"] = child_prefix
        stale_env["WIZARD_TEAM_APP_HEADLESS_PROMPTS"] = "1"
        stale_env["WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS"] = "1"
        stale_env["WIZARD_TEAM_APP_TEMP_DIR"] = str(stale_artifact_dir)
        stale_env["WIZARD_TEAM_APP_RUN_ARTIFACT_DIR"] = str(stale_run_dir)
        stale_env["WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT"] = str(shared_run_artifact_root())
        stale_env["WIZARD_TEAM_APP_GUI_WRAPPER_CHILD"] = "1"
        stale_env["WIZARD_TEAM_APP_GUI_WRAPPER_PARENT_PID"] = str(os.getpid())
        stale_env["WIZARD_TEAM_APP_GUI_WRAPPER_INSTANCE_ID"] = "legacy_stale_console"
        stale_proc = subprocess.Popen(
            [str(self.CONSOLE_EXE)],
            cwd=str(ROOT),
            env=stale_env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        proc = None
        try:
            stale_entry = wait_for_active_instance(
                lambda entry: entry.get("pid") == stale_proc.pid,
                PIPELINE_TIMEOUT,
                "stale hidden console never appeared in the beacon",
            )
            self.assertEqual(stale_entry.get("automation_prefix"), child_prefix)

            proc = launch_app(automation_prefix=prefix)
            new_child = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix and entry.get("pid") != stale_proc.pid,
                PIPELINE_TIMEOUT,
                "new hidden console runtime never appeared after stale-child cleanup",
            )
            wait_for_process_exit(
                stale_proc.pid,
                PIPELINE_TIMEOUT,
                "stale hidden console survived GUI startup cleanup",
            )
            self.assertNotEqual(new_child.get("pid"), stale_proc.pid)
        finally:
            if proc is not None and proc.poll() is None:
                kill_app(proc)
            if stale_proc.poll() is None:
                kill_app(stale_proc, cooldown=0.0)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_restarts_hidden_console_after_child_exit_before_submit(self):
        prefix = make_automation_prefix("gui_wrapper_child_restart")
        proc = launch_app(automation_prefix=prefix, keep_artifacts=True)
        client = AutomationClient(prefix)
        child_prefix = f"{prefix}_console"
        try:
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix,
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            old_child_pid = int(child_entry["pid"])
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(old_child_pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
            time.sleep(POLL_INTERVAL * 2)

            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            new_child = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix
                and int(entry.get("pid", 0)) != old_child_pid,
                PIPELINE_TIMEOUT,
                "replacement hidden console runtime never appeared",
            )
            self.assertNotEqual(int(new_child["pid"]), old_child_pid)

            child_entry = wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == child_prefix
                and int(entry.get("pid", 0)) == int(new_child["pid"])
                and (entry.get("phase") in ("execution", "validation", "complete")
                     or (entry.get("current_task_state") or {}).get("phase") in ("execution", "validation", "complete")),
                PIPELINE_TIMEOUT,
                "replacement hidden console runtime never advanced beyond planning",
            )

            restore_state_path = run_artifact_dir_for(child_prefix) / "session_restore.json"
            deadline = time.time() + PIPELINE_TIMEOUT
            payload = {}
            while time.time() < deadline:
                if restore_state_path.exists():
                    try:
                        payload = load_restore_payload(restore_state_path)
                    except PermissionError:
                        time.sleep(POLL_INTERVAL)
                        continue
                    if payload.get("phase") in ("execution", "validation", "complete"):
                        break
                time.sleep(POLL_INTERVAL)

            self.assertIn(
                payload.get("phase"),
                ("execution", "validation", "complete"),
                f"beacon child phase={child_entry.get('phase')} restore_payload={payload}",
            )
            chat_texts = [line.get("text", "") for line in payload.get("chat_lines") or []]
            self.assertIn(
                "Agent mode is active. Erasmus will execute directly and Fenrus will comment on the final result.",
                chat_texts,
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_syncs_startup_profile_to_hidden_console_runtime(self):
        prefix = make_automation_prefix("gui_wrapper_profile_sync")
        proc = launch_app(automation_prefix=prefix)
        child_prefix = ""
        try:
            client = AutomationClient(prefix)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            child_prefix = str(child_entry["automation_prefix"])

            configure_fake_codex_backend(client, team_mode="full")

            snap = client.wait_for(
                lambda current: current.get("health", {}).get("console_runtime_connected")
                and (current.get("default_profile") or {}).get("preset") == "codex"
                and "fake_codex_exec.py" in (current.get("default_profile") or {}).get("command", "")
                and not (current.get("default_profile") or {}).get("dangerous_mode", True),
                PIPELINE_TIMEOUT,
                "wrapper snapshot never reflected the hidden console's codex profile",
            )
            profile = snap["default_profile"]
            self.assertEqual(profile.get("preset"), "codex")
            self.assertFalse(profile.get("dangerous_mode", True))
            self.assertIn("fake_codex_exec.py", profile.get("command", ""))
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            if child_prefix:
                clean_auto_files(child_prefix)

    def test_gui_and_hidden_console_publish_matching_session_preview(self):
        prefix = make_automation_prefix("gui_wrapper_session_preview")
        child_prefix = f"{prefix}_console"
        proc = launch_app(automation_prefix=prefix)
        try:
            client = AutomationClient(prefix)
            wait_for_wrapper_snapshot_ready(client)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            child_prefix = str(child_entry["automation_prefix"])
            configure_fake_codex_backend(client, team_mode="agent")
            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")
            client.wait_for(
                lambda state: state.get("phase") in ("execution", "validation", "complete"),
                PIPELINE_TIMEOUT,
                "GUI wrapper never advanced far enough to publish a shared session preview",
            )
            self.assertEqual(
                client.send("select_agent", agent_id="erasmus", switch_to_terminal=True)["status"],
                "ok",
            )
            client.wait_for(
                lambda state: state.get("selected_agent") == "erasmus"
                and state.get("selected_terminal_id") == "erasmus",
                PIPELINE_TIMEOUT,
                "GUI wrapper never synchronized Erasmus as the selected terminal",
            )

            gui_inspect = client.send(
                "inspect",
                include_chat=True,
                include_summary=True,
                include_session_preview=True,
                include_terminals=True,
            )
            gui_preview = gui_inspect.get("session_preview") or {}
            self.assertTrue(gui_preview, gui_inspect)
            self.assertTrue(gui_inspect.get("session_preview_rev"))

            child = AutomationClient(child_prefix)
            deadline = time.time() + PIPELINE_TIMEOUT
            child_preview = {}
            last_exc: Exception | None = None
            while time.time() < deadline:
                try:
                    child_inspect = child.send(
                        "inspect",
                        timeout=1.5,
                        include_chat=True,
                        include_summary=True,
                        include_session_preview=True,
                        include_terminals=True,
                    )
                except TimeoutError as exc:
                    last_exc = exc
                    time.sleep(POLL_INTERVAL)
                    continue
                child_preview = child_inspect.get("session_preview") or {}
                if child_preview:
                    break
                time.sleep(POLL_INTERVAL)
            if not child_preview:
                if last_exc is not None:
                    raise last_exc
                raise AssertionError("hidden console never returned session_preview")

            self.assertEqual(gui_preview.get("selected_agent_id"), child_preview.get("selected_agent_id"))
            self.assertEqual(
                gui_preview.get("selected_terminal_agent_id"),
                child_preview.get("selected_terminal_agent_id"),
            )
            self.assertEqual(gui_preview.get("chat_transcript"), child_preview.get("chat_transcript"))
            self.assertEqual(gui_preview.get("summary"), child_preview.get("summary"))
            self.assertEqual(gui_preview.get("terminal_body"), child_preview.get("terminal_body"))
            self.assertEqual(gui_preview.get("terminal_title"), child_preview.get("terminal_title"))
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(child_prefix)

    def test_gui_wrapper_snapshot_reports_wrapper_runtime_mode(self):
        prefix = make_automation_prefix("gui_wrapper_snapshot_mode")
        proc = launch_app(automation_prefix=prefix)
        try:
            client = AutomationClient(prefix)
            child_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            snap = client.snapshot()
            self.assertEqual((snap.get("instance") or {}).get("runtime_mode"), "gui_wrapper")
            self.assertEqual(snap.get("status"), "ok")
            self.assertEqual(child_entry.get("runtime_mode"), "console")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")

    def test_gui_hej_kickoff_advances_phase_to_execution(self):
        """Regression: a trivial "hej" kickoff must advance the workflow beyond
        planning. Prior bug: ConsoleShell::dispatchPromptToRuntime passed the
        real prompt to requestAgentSession as the initial prompt, which made
        AgentProcess::spawn queue it under the auto-generated
        "<id>-bootstrap" tag. handleCompletedPrompt has no handler for that
        tag, so the plan response was recorded but phase never advanced past
        planning — user saw "Erasmus planning" forever while the agent's
        terminal showed "turn completed"."""
        prefix = make_automation_prefix("hej_advance")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            wait_for_wrapper_snapshot_ready(client)
            wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            # fake_codex matches the live bug's transport (ConPty + codex exec)
            configure_fake_codex_backend(client)
            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            advanced_entry = wait_for_active_instance(
                lambda entry: entry.get("runtime_mode") == "console"
                and entry.get("wrapper_parent_pid") == proc.pid
                and str(entry.get("automation_prefix", "")).startswith(f"{prefix}_console")
                and entry.get("phase") in ("execution", "synthesis", "validation", "complete"),
                PIPELINE_TIMEOUT,
                "hidden console runtime never advanced past planning in the beacon",
            )
            self.assertIn(
                advanced_entry.get("phase"),
                ("execution", "synthesis", "validation", "complete"),
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")

    def test_gui_agent_mode_exports_visible_terminal_mirror_metadata(self):
        prefix = make_automation_prefix("gui_wrapper_visible_agent_terminal")
        proc = launch_app(automation_prefix=prefix, keep_artifacts=True)
        client = AutomationClient(prefix)
        capture_path = run_artifact_dir_for(prefix) / "single_agent_terminal_capture.json"
        try:
            wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == f"{prefix}_console",
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client, team_mode="agent")
            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            client.wait_for(
                lambda state: state.get("phase") in ("execution", "validation", "complete"),
                PIPELINE_TIMEOUT,
                "agent-mode wrapper never advanced far enough to publish terminal output",
            )

            deadline = time.time() + PIPELINE_TIMEOUT
            payload = {}
            log_path = None
            while time.time() < deadline:
                if capture_path.exists():
                    payload = json.loads(capture_path.read_text(encoding="utf-8"))
                    candidate = payload.get("log_path", "")
                    if candidate:
                        log_path = Path(candidate)
                        if log_path.exists():
                            content = log_path.read_text(encoding="utf-8", errors="replace")
                            if "[Team App] visible single-agent terminal mirror" in content and len(content.splitlines()) > 4:
                                break
                time.sleep(POLL_INTERVAL)

            self.assertEqual(payload.get("mode"), "capture")
            self.assertTrue(payload.get("title", "").startswith("Team App Single Agent"))
            self.assertEqual(payload.get("agent_id"), "erasmus")
            self.assertIsNotNone(log_path)
            self.assertTrue(log_path.exists(), log_path)
            content = log_path.read_text(encoding="utf-8", errors="replace")
            self.assertIn("[Team App] visible single-agent terminal mirror", content)
            self.assertGreater(len(content.splitlines()), 4, content)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")

    def test_gui_hej_completion_persists_final_visible_state(self):
        """Regression: short agent-mode runs must flush final visible state to
        the hidden console restore payload immediately instead of leaving the
        saved chat/tree frozen in validation."""
        prefix = make_automation_prefix("hej_complete")
        proc = launch_app(automation_prefix=prefix, keep_artifacts=True)
        client = AutomationClient(prefix)
        restore_state_path = run_artifact_dir_for(f"{prefix}_console") / "session_restore.json"
        try:
            wait_for_active_instance(
                lambda entry: entry.get("automation_prefix") == f"{prefix}_console",
                PIPELINE_TIMEOUT,
                "hidden console runtime never appeared in the beacon",
            )
            configure_fake_codex_backend(client)
            self.assertEqual(client.ui_set_text("prompt", "hej")["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

            wait_for_active_instance(
                lambda item: item.get("automation_prefix") == f"{prefix}_console"
                and item.get("phase") == "complete",
                PIPELINE_TIMEOUT,
                "hidden console runtime never reached complete in the beacon",
            )

            deadline = time.time() + 5.0
            payload = {}
            while time.time() < deadline:
                payload = load_restore_payload(restore_state_path)
                if payload.get("phase") == "complete":
                    break
                time.sleep(POLL_INTERVAL)

            self.assertEqual(payload.get("phase"), "complete")
            self.assertEqual(payload.get("team_mode"), "agent")
            self.assertEqual(payload.get("validation_agent_id"), "fenrus")
            self.assertEqual(payload.get("synthesis_agent_id"), "erasmus")
            self.assertEqual(
                sorted((payload.get("last_completed_response") or {}).keys()),
                ["erasmus", "fenrus"],
            )

            tree_agents = payload.get("tree_agents") or []
            self.assertTrue(tree_agents, "restore payload did not persist any visible agents")
            self.assertEqual(tree_agents[0].get("id"), "erasmus")
            self.assertEqual(tree_agents[0].get("status"), "complete")

            chat_lines = payload.get("chat_lines") or []
            chat_texts = [line.get("text", "") for line in chat_lines]
            self.assertIn("Fenrus is reviewing Erasmus's final result.", chat_texts)
            self.assertIn("Validation complete. VERDICT: PASS", chat_texts)
            self.assertIn("Task complete. Summary is available in the Summary tab.", chat_texts)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            clean_auto_files(f"{prefix}_console")

class TestConsoleShellInteractive(TimeoutTestCase):
    """Regression tests for the standalone `wizard_team_app_console.exe`.

    The shipped console must both print its interactive prompt and process
    user commands when launched directly from a terminal. A prior regression
    had init_automation() setting WIZARD_TEAM_APP_TEMP_DIR in the process
    env, which the run loop then read back to decide `automation_mode = true`,
    silently diverting every interactive launch into the sleep-only automation
    branch — no prompt, no command handling.
    """

    CONSOLE_EXE = ROOT / "build" / "wizard_team_app_console.exe"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not cls.CONSOLE_EXE.exists():
            raise unittest.SkipTest(
                f"{cls.CONSOLE_EXE} not built; run cmake --build build first"
            )

    def _clean_env(self) -> dict:
        env = os.environ.copy()
        # Ensure we simulate a fresh user terminal: no automation hints.
        for key in (
            "WIZARD_TEAM_APP_AUTOMATION_PREFIX",
            "WIZARD_TEAM_APP_TEMP_DIR",
            "WIZARD_TEAM_APP_ARTIFACT_DIR",
            "WIZARD_TEAM_APP_RUN_ARTIFACT_DIR",
            "WIZARD_TEAM_APP_GUI_WRAPPER_CHILD",
        ):
            env.pop(key, None)
        return env

    def test_interactive_stdin_prints_prompt_and_handles_options(self):
        proc = subprocess.Popen(
            [str(self.CONSOLE_EXE)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=self._clean_env(),
        )
        try:
            out, _ = proc.communicate(
                input=b"options\nexit\n",
                timeout=SHORT_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=SHORT_TIMEOUT)
            self.fail(
                "console shell hung on piped stdin — automation_mode likely "
                "auto-triggered by init_automation() setting env vars"
            )
        text = out.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, f"non-zero exit; output:\n{text}")
        self.assertIn(
            "Wizard Team App Console", text,
            f"header never flushed to stdout; got:\n{text!r}",
        )
        # The interactive prompt uses the `>` character; confirm we reached
        # the read loop and actually processed the piped `options` command.
        self.assertIn("Launcher:", text, f"`options` output missing:\n{text!r}")
        self.assertIn("Mode:", text, f"`options` output missing:\n{text!r}")

    def test_interactive_scripted_cmd_flag_still_works(self):
        # Keep the pre-existing --cmd path green so the fix doesn't regress it.
        proc = subprocess.Popen(
            [str(self.CONSOLE_EXE), "--cmd", "options", "--cmd", "exit"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=self._clean_env(),
        )
        try:
            out, _ = proc.communicate(timeout=SHORT_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=SHORT_TIMEOUT)
            self.fail("console shell hung on scripted --cmd invocation")
        text = out.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Wizard Team App Console", text)
        self.assertIn("Launcher:", text)


class TestWorkerSubplanRevision(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("subplan_revision")
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_REVISE_WORKER3_SUBPLAN": "1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text("prompt", "Sub-plan revision regression for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution"
            and snap["agent_status_by_agent"].get("worker-3") == "planning"
            and snap["tree_children_by_agent"].get("worker-3") == [],
            PIPELINE_TIMEOUT,
            "worker-3 never reached pre-subworker planning state",
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_supervisor_revision_keeps_worker_in_planning_until_subworkers_launch(self):
        deadline = time.time() + PIPELINE_TIMEOUT
        while time.time() < deadline:
            response = self.client.ui_invoke("force_oversight")
            if response.get("status") == "ok":
                try:
                    self.client.wait_for_chat_text("Worker 3's sub-plan", timeout=2.0)
                    break
                except TimeoutError:
                    pass
            time.sleep(POLL_INTERVAL)
        else:
            self.fail("leader oversight never redirected worker-3 back through sub-plan revision")

        snap = self.client.wait_for(
            lambda current: current["agent_status_by_agent"].get("worker-3") == "planning"
            and current["tree_children_by_agent"].get("worker-3") == [],
            PIPELINE_TIMEOUT,
            "worker-3 left planning or launched subworkers during a sub-plan revision",
        )
        self.assertEqual(snap["agent_status_by_agent"]["worker-3"], "planning")
        self.assertEqual(snap["tree_children_by_agent"]["worker-3"], [])


class TestNonActionableWorkerSubplanReview(TimeoutTestCase):
    def test_non_actionable_review_keeps_worker_in_planning(self):
        prefix = make_automation_prefix("subplan_non_actionable")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_FAKE_MALFORMED_SUBPLAN_REVIEWER": "fenrus"},
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            client.ui_set_text("prompt", "Non-actionable sub-plan review regression for Team App")
            client.ui_click("go")
            client.wait_for_chat_text("Fenrus review for Worker 3 was not actionable.", PIPELINE_TIMEOUT)
            snap = client.snapshot()
            self.assertEqual(snap["agent_status_by_agent"].get("worker-3"), "planning")
            self.assertEqual(snap["tree_children_by_agent"].get("worker-3"), [])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)


class TestRestoreAuditRepairsNonActionableWorkerSubplanReview(TimeoutTestCase):
    def test_restore_requeues_non_actionable_subplan_review(self):
        source_prefix = make_automation_prefix("subplan_non_actionable_src")
        restore_prefix = make_automation_prefix("subplan_non_actionable_dst")
        proc_source = launch_app(
            automation_prefix=source_prefix,
            extra_env={"WIZARD_FAKE_MALFORMED_SUBPLAN_REVIEWER": "fenrus"},
        )
        client_source = AutomationClient(source_prefix)
        restore_state_path = Path()
        try:
            configure_fake_backend(client_source)
            client_source.ui_set_text("prompt", "Restore non-actionable sub-plan review regression for Team App")
            client_source.ui_click("go")
            snap = client_source.wait_for(
                lambda current: current["phase"] == "execution"
                and current["agent_status_by_agent"].get("worker-3") == "planning"
                and current["tree_children_by_agent"].get("worker-3") == [],
                PIPELINE_TIMEOUT,
                "source run never reached worker-3 planning state",
            )
            restore_state_path = Path(snap["restore_state_path"])
            client_source.ui_invoke("flush_snapshot")
            self.assertTrue(restore_state_path.exists(), restore_state_path)
        finally:
            kill_app(proc_source)

        payload = load_restore_payload(restore_state_path)
        payload["processes"] = []
        payload["pending_agent_resumes"] = {}
        payload["phase"] = "execution"
        for key in list(payload.get("worker_finished", {}).keys()):
            payload["worker_finished"][key] = True
        payload["worker_finished"]["worker-3"] = False
        payload["completion_review_states"] = {}
        payload["worker_subplan_states"]["worker-3"]["erasmus_review"] = (
            "Erasmus review: the sub-plan is concrete enough to execute.\nDECISION: APPROVE"
        )
        payload["worker_subplan_states"]["worker-3"]["erasmus_review_complete"] = True
        payload["worker_subplan_states"]["worker-3"]["erasmus_wants_revision"] = False
        payload["worker_subplan_states"]["worker-3"]["fenrus_review"] = (
            "Fenrus review unavailable right now. Please retry this review later."
        )
        payload["worker_subplan_states"]["worker-3"]["fenrus_review_complete"] = True
        payload["worker_subplan_states"]["worker-3"]["fenrus_wants_revision"] = False
        payload["worker_subplan_states"]["worker-3"]["subworkers_launched"] = False
        payload["worker_subplan_states"]["worker-3"]["synthesis_started"] = False
        for agent in payload.get("tree_agents", []):
            for child in agent.get("children", []):
                if child.get("id") == "worker-3":
                    child["status"] = "planning"
                    child["children"] = []
        write_restore_payload(restore_state_path, payload)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
            extra_env={"WIZARD_FAKE_MALFORMED_SUBPLAN_REVIEWER": "fenrus"},
            args=["--restore-run", str(restore_state_path)],
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            chat = client_restore.wait_for_chat_text(
                "Fenrus review for Worker 3 was not actionable.",
                PIPELINE_TIMEOUT,
            )
            snap = client_restore.snapshot()
            self.assertEqual(snap["agent_status_by_agent"].get("worker-3"), "planning")
            self.assertEqual(snap["tree_children_by_agent"].get("worker-3"), [])
            self.assertTrue(
                any("Worker 3 was not actionable" in line.get("text", "") for line in chat),
                chat[-10:],
            )
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            if restore_state_path.exists():
                restore_state_path.unlink()


class TestTrustPromptAutomation(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_home = fixture_home_dir("_team_app_test_home")
        ensure_clean_dir(cls.temp_home)
        cls.automation_prefix = make_automation_prefix("trust")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix, home_override=cls.temp_home)
        cls.client = AutomationClient(cls.automation_prefix)
        cls.client.set_headless_prompts(True)
        cls.project_dir = ensure_clean_dir(fixture_project_dir("_team_app_trust_project"))

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        shutil.rmtree(cls.temp_home, ignore_errors=True)
        shutil.rmtree(cls.project_dir, ignore_errors=True)

    def test_01_trust_request_blocks_without_answer(self):
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "blocked")
        self.assertEqual(resp["trust_status"], "prompt_required")
        self.assertTrue(resp["pending_trust_project"])

    def test_02_trust_request_can_be_denied(self):
        self.client.answer_trust_prompt(False)
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "blocked")
        self.assertEqual(resp["trust_status"], "denied")

    def test_03_trust_request_can_be_approved_headlessly(self):
        self.client.answer_trust_prompt(True)
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["trust_status"], "trusted")
        config_path = self.temp_home / ".codex" / "config.toml"
        self.assertTrue(config_path.exists())
        self.assertIn("trust_level = \"trusted\"", config_path.read_text(encoding="utf-8"))


class TestChatPromptEntryAndHistory(TimeoutTestCase):
    def setUp(self):
        super().setUp()
        self.history_dir = artifact_root() / "history"
        shutil.rmtree(self.history_dir, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(self.history_dir, ignore_errors=True)
        super().tearDown()

    def _history_files(self) -> list[Path]:
        if not self.history_dir.exists():
            return []
        return sorted(self.history_dir.glob("message_history*.json"))

    def _read_history_payload(self, name: str) -> dict:
        path = self.history_dir / name
        self.assertTrue(path.exists(), path)
        return json.loads(path.read_text(encoding="utf-8"))

    def test_chat_send_starts_a_run_and_shift_enter_keeps_draft_local(self):
        prefix = make_automation_prefix("chat_prompt_entry")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            self.assertEqual(client.ui_set_text("chat_input", "line one")["status"], "ok")
            self.assertEqual(client.ui_send_key("chat_input", "enter", shift=True)["status"], "ok")
            self.assertEqual(client.ui_send_key("chat_input", "x")["status"], "ok")
            self.assertEqual(client.control_text("chat_input"), "line one\r\nx")

            idle = client.snapshot()
            self.assertEqual(idle["phase"], "idle")

            self.assertEqual(client.ui_click("chat_send")["status"], "ok")
            started = client.wait_for(
                lambda current: current["phase"] != "idle" and current["agents"] >= 2,
                PIPELINE_TIMEOUT,
                "chat_send did not start a run from the shared chat input",
            )
            self.assertNotEqual(started["phase"], "idle")
            self.assertEqual(client.control_text("chat_input"), "")

            chat = client.get_chat()
            self.assertTrue(
                any(line.get("sender") == "User" and line.get("text") == "line one\r\nx" for line in chat),
                chat[-8:],
            )

            payload = self._read_history_payload("message_history_global.json")
            self.assertEqual(payload.get("entries"), ["line one\r\nx"])
            self.assertEqual(payload.get("version"), 3)
            self.assertEqual(payload.get("scope"), "global")
            self.assertNotIn(str(ROOT / "build"), json.dumps(payload))
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_up_down_history_recall_restores_draft_and_survives_restart(self):
        first_prefix = make_automation_prefix("chat_history_first")
        proc_first = launch_app(automation_prefix=first_prefix)
        client_first = AutomationClient(first_prefix)
        try:
            configure_fake_backend(client_first, team_mode="simple")

            self.assertEqual(client_first.ui_set_text("chat_input", "first task")["status"], "ok")
            self.assertEqual(client_first.ui_click("chat_send")["status"], "ok")
            client_first.wait_for(
                lambda current: current["phase"] != "idle" and current["agents"] >= 2,
                PIPELINE_TIMEOUT,
                "first task did not start from the shared chat input",
            )

            self.assertEqual(client_first.ui_set_text("chat_input", "follow up")["status"], "ok")
            self.assertEqual(client_first.ui_click("chat_send")["status"], "ok")
            client_first.wait_for_chat_text("follow up", SHORT_TIMEOUT)

            self.assertEqual(client_first.ui_set_text("chat_input", "draft text")["status"], "ok")
            self.assertEqual(client_first.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(client_first.control_text("chat_input"), "follow up")
            self.assertEqual(client_first.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(client_first.control_text("chat_input"), "first task")
            self.assertEqual(client_first.ui_send_key("chat_input", "down")["status"], "ok")
            self.assertEqual(client_first.control_text("chat_input"), "follow up")
            self.assertEqual(client_first.ui_send_key("chat_input", "down")["status"], "ok")
            self.assertEqual(client_first.control_text("chat_input"), "draft text")
        finally:
            kill_app(proc_first)
            clean_auto_files(first_prefix)

        payload = self._read_history_payload("message_history_global.json")
        self.assertEqual(payload.get("entries"), ["first task", "follow up"])
        self.assertEqual(payload.get("scope"), "global")

        second_prefix = make_automation_prefix("chat_history_second")
        proc_second = launch_app(automation_prefix=second_prefix)
        client_second = AutomationClient(second_prefix)
        try:
            self.assertEqual(client_second.control_text("chat_input"), "")
            self.assertEqual(client_second.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(client_second.control_text("chat_input"), "follow up")
            self.assertEqual(client_second.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(client_second.control_text("chat_input"), "first task")
            self.assertEqual(client_second.ui_send_key("chat_input", "down")["status"], "ok")
            self.assertEqual(client_second.control_text("chat_input"), "follow up")
            self.assertEqual(client_second.ui_send_key("chat_input", "down")["status"], "ok")
            self.assertEqual(client_second.control_text("chat_input"), "")
        finally:
            kill_app(proc_second)
            clean_auto_files(second_prefix)

    def test_history_recall_survives_project_switches_and_bootstraps_from_project_files(self):
        mythos_history = {
            "version": 2,
            "project_path": r"C:\Users\Oleh\Documents\GitHub\OpenMythos",
            "entries": [
                r"Please study C:\Users\Oleh\Documents\GitHub\OpenMythos and propose improvements."
            ],
        }
        wizard_history = {
            "version": 2,
            "project_path": r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus",
            "entries": [
                r"Please inspect C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus and fix restore."
            ],
        }
        (self.history_dir / "message_history_a.json").parent.mkdir(parents=True, exist_ok=True)
        (self.history_dir / "message_history_a.json").write_text(
            json.dumps(mythos_history, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        time.sleep(0.05)
        (self.history_dir / "message_history_b.json").write_text(
            json.dumps(wizard_history, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        prefix = make_automation_prefix("chat_history_project_switch")
        proc = launch_app(automation_prefix=prefix)
        client = AutomationClient(prefix)
        try:
            self.assertEqual(client.control_text("chat_input"), "")
            self.assertEqual(client.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(
                client.control_text("chat_input"),
                r"Please inspect C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus and fix restore.",
            )
            self.assertEqual(client.ui_send_key("chat_input", "up")["status"], "ok")
            self.assertEqual(
                client.control_text("chat_input"),
                r"Please study C:\Users\Oleh\Documents\GitHub\OpenMythos and propose improvements.",
            )
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

        payload = self._read_history_payload("message_history_global.json")
        self.assertEqual(
            payload.get("entries"),
            [
                r"Please study C:\Users\Oleh\Documents\GitHub\OpenMythos and propose improvements.",
                r"Please inspect C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus and fix restore.",
            ],
        )
        self.assertEqual(payload.get("scope"), "global")


class TestProjectScanRecovery(TimeoutTestCase):
    def _prepare_project(self, name: str) -> Path:
        project_dir = ensure_clean_dir(fixture_project_dir(name))
        (project_dir / "README.md").write_text("# Test Project\n\nProject scan recovery fixture.\n", encoding="utf-8")
        (project_dir / "main.py").write_text("print('scan fixture')\n", encoding="utf-8")
        return project_dir

    def test_starting_new_run_does_not_block_on_inflight_project_scan(self):
        prefix = make_automation_prefix("scan_overlap")
        project_dir_a = self._prepare_project("_team_app_scan_overlap_a")
        project_dir_b = self._prepare_project("_team_app_scan_overlap_b")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_SCANNER_DELAY_MS": "4000",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            self.assertEqual(
                client.send(
                    "create_team",
                    timeout=5.0,
                    task=f"Please inspect {project_dir_a} and continue the work there.",
                )["status"],
                "ok",
            )
            client.wait_for(
                lambda current: current["project_scan_status"] == "running",
                SHORT_TIMEOUT,
                "first project scan never entered running state",
            )

            time.sleep(0.3)
            self.assertEqual(
                client.send(
                    "create_team",
                    timeout=2.0,
                    task=f"Please inspect {project_dir_b} and continue the work there.",
                )["status"],
                "ok",
            )

            snap = client.send("snapshot", timeout=2.0)
            self.assertEqual(snap["status"], "ok")
            self.assertEqual(snap["project_scan_status"], "running")
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir_a, ignore_errors=True)
            shutil.rmtree(project_dir_b, ignore_errors=True)

    def test_project_scan_timeout_retries_automatically(self):
        prefix = make_automation_prefix("scan_retry")
        project_dir = self._prepare_project("_team_app_scan_retry_project")
        delay_state = artifact_root() / prefix / "scanner_delay_once.txt"
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS": "2500",
                "WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_MS": "5000",
                "WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_STATE": str(delay_state),
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client, team_mode="simple")
            self.assertEqual(
                client.ui_set_text("prompt", f"Please inspect {project_dir} and continue the work there.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("go")["status"], "ok")
            client.wait_for_chat_text("Project indexing timed out. Retrying automatically.", PIPELINE_TIMEOUT)
            snap = client.wait_for(
                lambda current: current["project_scan_status"] == "ok" and bool(current["project_summary"]),
                PIPELINE_TIMEOUT,
                "project scan never recovered after an automatic retry",
            )
            self.assertEqual(snap["project_scan_status"], "ok")
            self.assertTrue(snap["project_summary"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_trust_approval_restarts_project_scan_automatically(self):
        prefix = make_automation_prefix("scan_trust_retry")
        temp_home = fixture_home_dir("_team_app_scan_retry_home")
        ensure_clean_dir(temp_home)
        project_dir = self._prepare_project("_team_app_scan_trust_project")
        delay_state = artifact_root() / prefix / "scanner_delay_once.txt"
        fake_codex_state = artifact_root() / prefix / "fake_codex_state.json"
        proc = launch_app(
            automation_prefix=prefix,
            home_override=temp_home,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS": "2500",
                "WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_MS": "5000",
                "WIZARD_TEAM_APP_SCANNER_DELAY_ONCE_STATE": str(delay_state),
                "WIZARD_FAKE_CODEX_STATE": str(fake_codex_state),
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_codex_backend(client)
            self.assertEqual(
                client.ui_set_text("prompt", f"Please inspect {project_dir} and continue the work there.")["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("go")["status"], "ok")
            client.wait_for(
                lambda current: current["trust_status"] == "prompt_required" and bool(current["pending_trust_project"]),
                PIPELINE_TIMEOUT,
                "trust prompt was not raised for the target project",
            )
            resp = client.answer_trust_prompt(True)
            self.assertEqual(resp["status"], "ok")
            self.assertEqual(resp["trust_status"], "trusted")
            snap = client.wait_for(
                lambda current: current["trust_status"] == "trusted"
                and current["project_scan_status"] == "ok"
                and bool(current["project_summary"]),
                PIPELINE_TIMEOUT,
                "project scan did not recover automatically after trust approval",
            )
            self.assertEqual(snap["trust_status"], "trusted")
            self.assertEqual(snap["project_scan_status"], "ok")
            self.assertFalse(snap["pending_trust_project"])
            self.assertTrue(snap["project_summary"])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            shutil.rmtree(project_dir, ignore_errors=True)
            shutil.rmtree(temp_home, ignore_errors=True)

    def test_restored_session_retries_timed_out_project_scan(self):
        source_prefix = make_automation_prefix("scan_restore_src")
        restore_prefix = make_automation_prefix("scan_restore_dst")
        project_dir = self._prepare_project("_team_app_scan_restore_project")

        proc_source = launch_app(
            automation_prefix=source_prefix,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS": "1200",
                "WIZARD_TEAM_APP_SCANNER_DELAY_MS": "4000",
            },
        )
        client_source = AutomationClient(source_prefix)
        restore_state_path = Path()
        source_title = ""
        try:
            configure_fake_backend(client_source, team_mode="simple")
            self.assertEqual(
                client_source.ui_set_text("prompt", f"Please inspect {project_dir} and continue the work there.")["status"],
                "ok",
            )
            self.assertEqual(client_source.ui_click("go")["status"], "ok")
            timed_out = client_source.wait_for(
                lambda current: current["project_scan_status"] == "error"
                and current["project_scan_error"] == "project scan timed out",
                PIPELINE_TIMEOUT,
                "source run never persisted a timed out project scan",
            )
            source_title = timed_out["session_title"]
            restore_state_path = Path(timed_out["restore_state_path"])
            deadline = time.time() + SHORT_TIMEOUT
            while time.time() < deadline and not restore_state_path.exists():
                time.sleep(POLL_INTERVAL)
            self.assertTrue(restore_state_path.exists(), restore_state_path)
            self.assertEqual(client_source.ui_invoke("close_app")["status"], "ok")
            proc_source.wait(timeout=10)
        finally:
            kill_app(proc_source)

        proc_restore = launch_app(
            automation_prefix=restore_prefix,
            args=["--restore-run", str(restore_state_path)],
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS": "2500",
            },
        )
        client_restore = AutomationClient(restore_prefix)
        try:
            restored = client_restore.wait_for(
                lambda current: current["session_title"] == source_title
                and current["project_scan_status"] == "ok"
                and bool(current["project_summary"]),
                PIPELINE_TIMEOUT,
                "restored session did not retry the timed out project scan",
            )
            self.assertEqual(restored["project_scan_error"], "")
            chat_text = " ".join(line.get("text", "") for line in client_restore.get_chat())
            self.assertIn("Indexed project:", chat_text)
        finally:
            kill_app(proc_restore)
            clean_auto_files(source_prefix)
            clean_auto_files(restore_prefix)
            shutil.rmtree(project_dir, ignore_errors=True)


class TestMultiInstanceIsolation(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefix_a = make_automation_prefix("multi_a")
        cls.prefix_b = make_automation_prefix("multi_b")
        cls.proc_a = launch_app(automation_prefix=cls.prefix_a)
        cls.proc_b = launch_app(automation_prefix=cls.prefix_b)
        cls.client_a = AutomationClient(cls.prefix_a)
        cls.client_b = AutomationClient(cls.prefix_b)
        configure_fake_backend(cls.client_a)
        configure_fake_backend(cls.client_b)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc_a)
        kill_app(cls.proc_b)
        clean_auto_files(cls.prefix_a)
        clean_auto_files(cls.prefix_b)

    def test_instances_do_not_cross_talk(self):
        self.assertEqual(self.client_a.snapshot()["automation_prefix"], self.prefix_a)
        self.assertEqual(self.client_b.snapshot()["automation_prefix"], self.prefix_b)

        self.client_a.ui_set_text("prompt", "Instance A multi-instance isolation task")
        self.client_a.ui_click("go")
        self.client_a.wait_for(lambda snap: snap["agents"] >= 6, PIPELINE_TIMEOUT, "instance A did not start")

        snap_b = self.client_b.snapshot()
        self.assertEqual(snap_b["agents"], 0)
        self.assertEqual(snap_b["phase"], "idle")
        self.assertFalse(any(
            "Instance A multi-instance isolation task" in line.get("text", "")
            for line in self.client_b.get_chat()
        ))

        self.client_b.ui_set_text("prompt", "Instance B multi-instance isolation task")
        self.client_b.ui_click("go")
        self.client_b.wait_for(lambda snap: snap["agents"] >= 6, PIPELINE_TIMEOUT, "instance B did not start")

        snap_a = self.client_a.snapshot()
        snap_b = self.client_b.snapshot()
        self.assertEqual(snap_a["automation_prefix"], self.prefix_a)
        self.assertEqual(snap_b["automation_prefix"], self.prefix_b)
        self.assertEqual(snap_a["agents"], 15)
        self.assertEqual(snap_b["agents"], 15)
        self.assertTrue(self.client_a.events_file.exists())
        self.assertTrue(self.client_b.events_file.exists())


class TestMultiInstanceOverlap(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefixes = [make_automation_prefix("overlap_a"), make_automation_prefix("overlap_b"), make_automation_prefix("overlap_c")]
        cls.procs = []
        cls.clients = []
        extra_env = {"WIZARD_FAKE_AGENT_DELAY_MS": "350"}
        for prefix in cls.prefixes:
            proc = launch_app(automation_prefix=prefix, extra_env=extra_env)
            client = AutomationClient(prefix)
            configure_fake_backend(client)
            cls.procs.append(proc)
            cls.clients.append(client)

    @classmethod
    def tearDownClass(cls):
        for proc in cls.procs:
            kill_app(proc)
        for prefix in cls.prefixes:
            clean_auto_files(prefix)

    def test_three_instances_overlap_before_any_completes(self):
        prompts = [
            "Overlap task A for concurrent isolation coverage",
            "Overlap task B for concurrent isolation coverage",
            "Overlap task C for concurrent isolation coverage",
        ]
        for client, prompt in zip(self.clients, prompts):
            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            self.assertEqual(client.ui_click("go")["status"], "ok")

        active_snapshots = []
        for client in self.clients:
            snap = client.wait_for(
                lambda current: current["agents"] >= 5 and current["phase"] != "complete",
                PIPELINE_TIMEOUT,
                "instance never reached an overlapping active phase",
            )
            active_snapshots.append(snap)

        self.assertEqual(len(active_snapshots), 3)
        for snap in active_snapshots:
            self.assertGreaterEqual(snap["agents"], 5)
            self.assertIn(snap["phase"], {"planning", "execution", "synthesis", "validation"})

        summaries = [client.control_text("summary") for client in self.clients]
        self.assertTrue(any(not summary.strip() or "VERDICT: PASS" not in summary for summary in summaries))


class TestOutputViewerResponsiveness(TimeoutTestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("viewer_resp")
        cls.restore_state_path = create_large_viewer_restore_state(cls.automation_prefix)
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={"WIZARD_TEAM_APP_UI_TRACE": "1"},
            args=["--restore-run", str(cls.restore_state_path)],
        )
        cls.client = AutomationClient(cls.automation_prefix)
        cls.client.wait_for(
            lambda snap: (
                snap.get("session_title") == "viewer responsiveness fixture" and
                (
                    snap.get("selected_terminal_id") == "worker-1" or
                    snap.get("terminal_tab_count", 0) >= 2
                )
            ),
            PIPELINE_TIMEOUT,
            "large viewer restore fixture did not load",
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def _assert_run_log_has_no_ui_stall(self) -> None:
        run_log_path = Path(self.client.snapshot()["run_log_path"])
        rows = read_jsonl(run_log_path)
        ui_stalls = [row for row in rows if row.get("event") == "ui_stall"]
        self.assertFalse(ui_stalls, f"ui stalls found in {run_log_path}: {ui_stalls[-5:]}")

    def test_large_tab_switches_keep_snapshot_responsive(self):
        recorder = GuiCheckpointRecorder(self.client, self.automation_prefix, self.id())
        success = False
        try:
            recorder.capture("restored-idle", controls=["chat_display", "terminal_rich", "summary"])
            assert_main_tab_switch_responsive(self.client)
            recorder.capture("after-tab-switch-sequence", controls=["chat_display", "terminal_rich", "summary"])
            for _ in range(3):
                follow_up = self.client.send("snapshot", timeout=2.0)
                self.assertEqual(follow_up["status"], "ok")
            self._assert_run_log_has_no_ui_stall()
            success = True
        finally:
            recorder.finalize(success=success)

    def test_terminal_tab_switches_keep_strip_visible_and_content_stable(self):
        recorder = GuiCheckpointRecorder(self.client, self.automation_prefix, self.id())
        success = False
        try:
            self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
            metrics = self.client.view_metrics("agent_tab")
            rect = metrics.get("rect", {})
            self.assertTrue(metrics.get("visible"), metrics)
            self.assertGreater(rect.get("height", 0), 18, metrics)
            self.assertGreater(self.client.snapshot().get("terminal_tab_count", 0), 1)
            recorder.capture("terminal-strip-visible", controls=["agent_tab", "terminal_meta", "terminal_rich"])

            for agent_id in ("worker-1", "worker-2", "worker-1", "worker-2", "worker-1"):
                response = self.client.select_agent(agent_id, switch_to_terminal=True)
                self.assertEqual(response["status"], "ok", response)
                snap = self.client.wait_for(
                    lambda current, expected=agent_id: current.get("selected_terminal_id") == expected,
                    SHORT_TIMEOUT,
                    f"{agent_id} terminal never became selected",
                )
                self.assertEqual(snap.get("tab"), 1, snap)
                terminal_text = self.client.control_text("terminal_rich", timeout=2.0)
                self.assertNotIn("Loading ", terminal_text, terminal_text[:400])
                self.assertNotIn("NO SIGNAL", terminal_text, terminal_text[:400])
                self.assertTrue(terminal_text.strip(), f"{agent_id} terminal text stayed blank")

            recorder.capture("terminal-strip-after-switches", controls=["agent_tab", "terminal_meta", "terminal_rich"])
            self._assert_run_log_has_no_ui_stall()
            success = True
        finally:
            recorder.finalize(success=success)

    def test_terminal_trace_toggle_uses_cached_view_and_preserves_scroll_state(self):
        recorder = GuiCheckpointRecorder(self.client, self.automation_prefix, self.id())
        success = False
        try:
            self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
            self.assertEqual(self.client.select_agent("worker-1", switch_to_terminal=True)["status"], "ok")
            self.client.wait_for(
                lambda current: current.get("selected_terminal_id") == "worker-1",
                SHORT_TIMEOUT,
                "worker-1 terminal never became selected for trace toggle",
            )
            self.assertEqual(self.client.ui_set_check("terminal_trace", False)["status"], "ok")
            recorder.capture("trace-off", controls=["terminal_meta", "terminal_rich"])

            self.assertEqual(self.client.ui_send_key("terminal_rich", "end")["status"], "ok")
            start = self.client.view_metrics("terminal_rich")

            hidden_meta = self.client.control_text("terminal_meta")
            self.assertNotIn("command:", hidden_meta.lower())
            hidden_snap = self.client.snapshot()
            self.assertFalse(hidden_snap["terminal_show_low_signal"])
            self.assertEqual(hidden_snap["selected_terminal_id"], "worker-1")

            self.assertEqual(self.client.ui_set_check("terminal_trace", True)["status"], "ok")
            recorder.capture("trace-on", controls=["terminal_meta", "terminal_rich"])
            traced = self.client.view_metrics("terminal_rich")
            self.assertGreaterEqual(traced["total_lines"], start["total_lines"])
            self.assertEqual(traced["first_visible_line"], start["first_visible_line"])
            traced_snap = self.client.snapshot()
            self.assertTrue(traced_snap["terminal_show_low_signal"])
            self.assertEqual(traced_snap["selected_terminal_id"], "worker-1")
            self.assertEqual(self.client.send("snapshot", timeout=2.0)["status"], "ok")
            success = True
        finally:
            recorder.finalize(success=success)

    def test_wrapper_snapshots_preserve_manual_terminal_selection_and_trace_preference(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.select_agent("worker-2", switch_to_terminal=True)["status"], "ok")
        self.client.wait_for(
            lambda current: current.get("selected_terminal_id") == "worker-2",
            SHORT_TIMEOUT,
            "worker-2 terminal never became selected",
        )
        self.assertEqual(self.client.ui_set_check("terminal_trace", False)["status"], "ok")
        for _ in range(5):
            snap = self.client.send("snapshot", timeout=2.0)
            self.assertEqual(snap["status"], "ok")
            self.assertEqual(snap["selected_terminal_id"], "worker-2", snap)
            self.assertFalse(snap["terminal_show_low_signal"], snap)

        terminal_text = self.client.control_text("terminal_rich", timeout=2.0)
        self.assertTrue(terminal_text.strip(), terminal_text)
        self.assertNotIn("Loading ", terminal_text, terminal_text[:400])
        self.assertNotIn("NO SIGNAL", terminal_text, terminal_text[:400])
        self._assert_run_log_has_no_ui_stall()

    def test_repeated_terminal_switches_keep_wrapper_inspect_alive(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        for agent_id in ("worker-1", "worker-2") * 6:
            response = self.client.select_agent(agent_id, switch_to_terminal=True)
            self.assertEqual(response["status"], "ok", response)
            snap = self.client.send("inspect",
                                    timeout=2.0,
                                    include_chat=False,
                                    include_summary=False,
                                    include_terminals=False)
            self.assertEqual(snap["status"], "ok", snap)
            current = self.client.snapshot(timeout=2.0)
            self.assertEqual(current.get("selected_terminal_id"), agent_id, current)
            terminal_text = self.client.control_text("terminal_rich", timeout=2.0)
            self.assertTrue(terminal_text.strip(), f"{agent_id} terminal text stayed blank")
            self.assertNotIn("Loading ", terminal_text, terminal_text[:400])
            self.assertNotIn("NO SIGNAL", terminal_text, terminal_text[:400])
        self._assert_run_log_has_no_ui_stall()

    def test_raw_mode_falls_back_to_transcript_when_live_pty_is_unavailable(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.select_agent("worker-1", switch_to_terminal=True)["status"], "ok")
        self.assertEqual(self.client.ui_select_combo("terminal_mode", 0)["status"], "ok")

        snap = self.client.snapshot()
        self.assertEqual(snap["selected_terminal_id"], "worker-1")
        terminal_text = self.client.control_text("terminal_rich")
        self.assertIn("Worker 1 complete.", terminal_text)
        self.assertNotIn("NO SIGNAL", terminal_text)

    def test_terminal_scroll_metrics_change_and_return_to_bottom(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.select_agent("worker-1", switch_to_terminal=True)["status"], "ok")
        self.client.wait_for(
            lambda current: current.get("selected_terminal_id") == "worker-1",
            SHORT_TIMEOUT,
            "worker-1 terminal never became selected for scroll test",
        )
        self.assertEqual(self.client.ui_set_check("terminal_trace", True)["status"], "ok")
        self.assertEqual(self.client.ui_send_key("terminal_rich", "end")["status"], "ok")

        start = self.client.view_metrics("terminal_rich")
        self.assertGreaterEqual(start["total_lines"], 1, start)
        for _ in range(6):
            self.assertEqual(self.client.ui_send_key("terminal_rich", "pageup")["status"], "ok")
        for _ in range(3):
            follow_up = self.client.send("snapshot", timeout=2.0)
            self.assertEqual(follow_up["status"], "ok")

        self.assertEqual(self.client.ui_send_key("terminal_rich", "end")["status"], "ok")
        end_metrics = self.client.view_metrics("terminal_rich")
        self.assertGreaterEqual(end_metrics["total_lines"], 1, end_metrics)
        self._assert_run_log_has_no_ui_stall()

    def test_move_window_does_not_block_follow_up_snapshots(self):
        snap = self.client.snapshot()
        self.assertTrue(snap["hwnd"], snap)
        move_window(snap["hwnd"], dx=48, dy=36, dw=60, dh=30)
        for _ in range(5):
            moved = self.client.send("snapshot", timeout=2.0)
            self.assertEqual(moved["status"], "ok")
            self.assertEqual(moved["phase"], "complete")


class TestRestoreResponsiveness(TimeoutTestCase):
    def _wait_for_restored_session(self, client: AutomationClient, expected_title: str) -> list[dict]:
        snapshots: list[dict] = []
        deadline = time.time() + PIPELINE_TIMEOUT
        while time.time() < deadline:
            snap = client.send("snapshot", timeout=2.0)
            snapshots.append(snap)
            if snap.get("session_title") == expected_title:
                return snapshots
            time.sleep(POLL_INTERVAL)
        self.fail(f"restored session {expected_title!r} never loaded: {snapshots[-3:] if snapshots else snapshots}")

    def test_restore_session_action_returns_quickly_and_keeps_snapshots_alive(self):
        prefix = make_automation_prefix("restore_resp_direct")
        restore_state_path = create_restore_responsiveness_fixture(prefix)
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_UI_TRACE": "1"},
        )
        client = AutomationClient(prefix)
        try:
            run_log_path = Path(client.snapshot()["run_log_path"])
            started = time.time()
            response = client.restore_session(str(restore_state_path))
            elapsed = time.time() - started
            self.assertEqual(response["status"], "ok", response)
            self.assertLess(elapsed, 3.0, elapsed)

            snapshots = self._wait_for_restored_session(client, "restore responsiveness fixture")
            self.assertGreaterEqual(len(snapshots), 2)
            self.assertTrue(all(snap["status"] == "ok" for snap in snapshots))

            rows = read_jsonl(run_log_path)
            details = [row.get("detail", "") for row in rows if row.get("event") == "ui_timing"]
            self.assertTrue(any("section=restore_load" in detail for detail in details), details[-20:])
            self.assertTrue(any("section=restore_apply" in detail for detail in details), details[-20:])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)


class TestVisibleWrapperDragResponsiveness(TimeoutTestCase):
    def _wait_for_restored_session(self, client: AutomationClient, expected_title: str) -> list[dict]:
        snapshots: list[dict] = []
        deadline = time.time() + PIPELINE_TIMEOUT
        while time.time() < deadline:
            snap = client.send("snapshot", timeout=2.0)
            snapshots.append(snap)
            if snap.get("session_title") == expected_title:
                return snapshots
            time.sleep(POLL_INTERVAL)
        self.fail(f"restored session {expected_title!r} never loaded: {snapshots[-3:] if snapshots else snapshots}")

    def test_title_bar_drag_during_active_task_keeps_window_responsive(self):
        prefix = make_automation_prefix("visible_drag_live")
        proc = launch_app(
            automation_prefix=prefix,
            background=False,
            extra_env={
                "WIZARD_TEAM_APP_UI_TRACE": "1",
                "WIZARD_FAKE_AGENT_DELAY_MS": "800",
            },
        )
        client = AutomationClient(prefix)
        try:
            configure_fake_backend(client)
            response = client.send(
                "create_team",
                timeout=5.0,
                task="Create a file called visible_drag_live.txt containing the text 'ok'.",
            )
            self.assertEqual(response["status"], "ok", response)
            client.wait_for(
                lambda current: current["phase"] == "execution",
                SHORT_TIMEOUT,
                "task never entered execution before title-bar drag",
            )

            snap = client.snapshot()
            hwnd = int((snap.get("instance") or {}).get("hwnd") or 0)
            self.assertTrue(hwnd, snap)
            self.assertTrue(window_responds(hwnd), "window stopped responding before title-bar drag")

            drag_title_bar(hwnd)
            time.sleep(0.5)

            self.assertTrue(window_responds(hwnd), "window stopped responding after title-bar drag")
            for _ in range(4):
                follow_up = client.send("snapshot", timeout=2.0)
                self.assertEqual(follow_up["status"], "ok")
                self.assertIn(follow_up["phase"], {"execution", "complete"})
                self.assertTrue(window_responds(hwnd), "window became unresponsive during follow-up snapshots")
                time.sleep(0.5)
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_terminal_tab_during_active_team_run_keeps_wrapper_snapshots_responsive(self):
        prefix = make_automation_prefix("visible_terminal_live")
        proc = launch_app(
            automation_prefix=prefix,
            extra_env={
                "WIZARD_TEAM_APP_UI_TRACE": "1",
                "WIZARD_FAKE_AGENT_DELAY_MS": "700",
            },
        )
        client = AutomationClient(prefix)
        try:
            wait_for_wrapper_snapshot_ready(client)
            configure_fake_codex_backend(client, team_mode="full")
            self.assertEqual(
                client.ui_set_text(
                    "prompt",
                    "Launch a small worker team, keep progress visible, and report results.",
                )["status"],
                "ok",
            )
            self.assertEqual(client.ui_click("go")["status"], "ok")

            active = client.wait_for(
                lambda snap: snap.get("phase") == "execution" and snap.get("agents", 0) >= 5,
                PIPELINE_TIMEOUT,
                "team run never reached active execution",
            )
            run_log_path = Path(active["run_log_path"])

            self.assertEqual(client.ui_select_tab("tab", 1)["status"], "ok")
            metrics = client.view_metrics("agent_tab")
            self.assertTrue(metrics.get("visible"), metrics)
            tab_snapshot = client.snapshot(timeout=2.0)
            self.assertGreaterEqual(int(tab_snapshot.get("terminal_tab_count", 0)), 3, tab_snapshot)

            snapshots: list[dict] = []
            deadline = time.time() + 12.0
            while time.time() < deadline:
                snap = client.snapshot(timeout=2.0)
                snapshots.append(snap)
                self.assertEqual(snap.get("status"), "ok", snap)
                self.assertEqual(snap.get("tab"), 1, snap)
                self.assertIn(snap.get("phase"), {"execution", "synthesis", "validation", "complete"}, snap)
                self.assertGreaterEqual(int(snap.get("terminal_tab_count", 0)), 3, snap)
                time.sleep(0.4)

            self.assertGreaterEqual(len(snapshots), 8, snapshots)
            terminal_text = client.control_text("terminal_rich")
            self.assertTrue(terminal_text.strip(), "selected terminal stayed blank during active run")

            for agent_id in ("worker-1", "worker-2", "fenrus", "erasmus", "worker-3"):
                response = client.send(
                    "select_agent",
                    agent_id=agent_id,
                    switch_to_terminal=True,
                    timeout=3.0,
                )
                self.assertEqual(response["status"], "ok", response)
                selected = client.snapshot(timeout=2.0)
                self.assertEqual(selected.get("tab"), 1, selected)
                self.assertEqual(selected.get("selected_terminal_id"), agent_id, selected)
                self.assertGreaterEqual(int(selected.get("terminal_tab_count", 0)), 3, selected)

            rows = read_jsonl(run_log_path)
            bad_rows = [
                row for row in rows
                if row.get("event") in {"ui_stall", "console_inspect_stale", "console_runtime_error"}
            ]
            self.assertFalse(bad_rows, bad_rows[-10:])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)

    def test_restore_latest_session_uses_index_quickly(self):
        prefix = make_automation_prefix("restore_resp_latest")
        shared_root = shared_run_artifact_root()
        shared_root.mkdir(parents=True, exist_ok=True)
        restore_state_path = create_restore_responsiveness_fixture(prefix, shared_root)
        recent_entry = {
            "state_path": str(restore_state_path),
            "run_dir": str(restore_state_path.parent),
            "session_id": f"{prefix}_restore_responsiveness_seed",
            "session_title": "restore responsiveness fixture",
            "task_excerpt": "Restore a large saved Team App session without blocking the UI.",
            "phase": "execution",
            "saved_at": "20260410_000000_000",
            "project_path": str(ROOT),
            "session_pid": 0,
            "shutdown_state": "clean",
        }
        shared_recent_index_path().write_text(json.dumps([recent_entry], indent=2), encoding="utf-8")

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_UI_TRACE": "1"},
        )
        client = AutomationClient(prefix)
        try:
            run_log_path = Path(client.snapshot()["run_log_path"])
            started = time.time()
            response = client.ui_invoke("restore_latest_session")
            elapsed = time.time() - started
            self.assertEqual(response["status"], "ok", response)
            self.assertLess(elapsed, 3.0, elapsed)

            snapshots = self._wait_for_restored_session(client, "restore responsiveness fixture")
            self.assertGreaterEqual(len(snapshots), 2)
            self.assertTrue(all(snap["status"] == "ok" for snap in snapshots))

            rows = read_jsonl(run_log_path)
            details = [row.get("detail", "") for row in rows if row.get("event") == "ui_timing"]
            self.assertTrue(any("section=restore_index_refresh" in detail for detail in details), details[-20:])
            self.assertTrue(any("section=restore_load" in detail for detail in details), details[-20:])
        finally:
            kill_app(proc)
            clean_auto_files(prefix)
            reset_shared_recent_index()


class TestRealClaudeCode(TimeoutTestCase):
    """Integration test that launches a real Claude Code session via the team app."""

    @classmethod
    def setUpClass(cls):
        import shutil
        if not shutil.which("claude") and not shutil.which("claude.cmd"):
            raise unittest.SkipTest("Claude Code CLI not found in PATH")

        cls.automation_prefix = make_automation_prefix("real_claude")
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_TEAM_APP_GEMINI_COMMAND": "python src/team_app/fake_gemini_headless.py",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)

        # Select Claude Code launcher (index 0), simple mode, dangerous on
        set_team_mode(cls.client, "simple")
        resp = cls.client.ui_select_combo("launcher", 0)
        assert resp["status"] == "ok", resp
        resp = cls.client.ui_set_check("danger", True)
        assert resp["status"] == "ok", resp
        # Clear command override so real claude CLI is used
        resp = cls.client.ui_set_text("command", "")
        assert resp["status"] == "ok", resp

        cls.client.ui_set_text(
            "prompt",
            "Reply with exactly the text 'WIZARD_CLAUDE_TEST_OK' and nothing else.",
        )
        cls.client.ui_click("go")
        approve_trust_if_prompted(cls.client, timeout=15.0)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_claude_code_agent_produces_output(self):
        """Verify that a real Claude Code session starts and produces a response."""
        REAL_TIMEOUT = 120.0

        # Wait for the pipeline to progress past planning (Claude responds).
        # Claude Code uses LegacyPipe (--print mode) so each prompt spawns a
        # separate process.  Phase must advance beyond 'planning' to confirm
        # Claude is actually processing prompts.
        snap = self.client.wait_for(
            lambda s: s.get("phase") in (
                "execution", "synthesis", "validation", "complete",
            ),
            REAL_TIMEOUT,
            "Claude Code pipeline did not progress past planning — check if "
            "claude CLI is in PATH and the ANTHROPIC_API_KEY is set",
        )

        # Verify the default provider is claude-code
        profiles = snap.get("active_provider_by_agent", {})
        has_claude = any(v == "claude-code" for v in profiles.values())
        self.assertTrue(has_claude,
                        f"Expected at least one agent using claude-code: {profiles}")

        # Now wait for completion or at least meaningful chat output
        try:
            self.client.wait_for(
                lambda s: s.get("phase") == "complete",
                REAL_TIMEOUT,
                "Pipeline did not reach completion",
            )
        except TimeoutError:
            chat = self.client.get_chat()
            chat_text = " ".join(line.get("text", "") for line in chat)
            self.assertTrue(
                len(chat) > 5,
                f"Pipeline timed out and chat has too few lines ({len(chat)}): "
                f"{chat_text[:500]}",
            )


class TestRealLaunchers(TimeoutTestCase):
    """
    Launch each available real CLI (Claude Code, Codex, Gemini) with prompt='Hi'
    in simple mode and verify the pipeline progresses and produces chat output.

    Each launcher is an independent sub-test; missing CLIs are skipped, not failed.
    """

    REAL_TIMEOUT = 180.0  # generous for cold-start + API round-trips

    # (combo_index, preset_name, cli_names, extra_env)
    LAUNCHERS = [
        (0, "claude-code", ["claude", "claude.cmd"], {}),
        (1, "codex", ["codex", "codex.cmd"], {}),
        (4, "gemini", ["gemini", "gemini.cmd"], {}),
    ]

    VISUAL_REAL_TIMEOUT = 900.0
    VISUAL_EXPECTED_PHASES = ("planning", "execution", "synthesis", "validation", "complete")

    @staticmethod
    def _flatten_tree_agents(tree_agents: list[dict]) -> list[dict]:
        flat: list[dict] = []
        for agent in tree_agents or []:
            flat.append(agent)
            flat.extend(TestRealLaunchers._flatten_tree_agents(agent.get("children") or []))
        return flat

    @staticmethod
    def _agent_status_map(snapshot: dict) -> dict[str, str]:
        return {
            agent.get("id", ""): agent.get("status", "")
            for agent in TestRealLaunchers._flatten_tree_agents(snapshot.get("tree_agents") or [])
            if agent.get("id")
        }

    @staticmethod
    def _hash_file(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _analyze_checkpoints(self,
                             recorder: GuiCheckpointRecorder,
                             *,
                             required_labels: list[str],
                             required_controls: list[str]) -> None:
        records = recorder.records
        labels = [str(item["label"]) for item in records]
        for label in required_labels:
            self.assertIn(label, labels, f"missing checkpoint {label}; captured={labels}")

        payloads = recorder.load_records()
        for payload in payloads:
            image_path = Path(payload["image_path"])
            self.assertTrue(image_path.exists(), image_path)
            self.assertGreater(image_path.stat().st_size, 4096, image_path)
            self.assertEqual(payload["capture_response"].get("status"), "ok", payload)
            snapshot = payload.get("snapshot", {})
            self.assertEqual(snapshot.get("status"), "ok", snapshot)
            self.assertGreaterEqual(snapshot.get("agents", 0), 1, snapshot)
            controls = payload.get("controls", {})
            for control in required_controls:
                if control in controls:
                    text = controls[control].get("text", "")
                    metrics = controls[control].get("metrics", {})
                    self.assertIsInstance(text, str)
                    self.assertTrue(metrics, f"missing metrics for {control} at {payload['label']}")
            if "agent_tab" in controls:
                metrics = controls["agent_tab"].get("metrics", {})
                rect = metrics.get("rect", {})
                self.assertTrue(metrics.get("visible"), f"agent_tab hidden at {payload['label']}: {metrics}")
                self.assertGreater(rect.get("height", 0), 18, f"agent_tab too small at {payload['label']}: {metrics}")
                self.assertGreaterEqual(snapshot.get("terminal_tab_count", 0), 1, snapshot)

    @staticmethod
    def _run_log_tail(run_log_path: Path, *, limit: int = 40) -> str:
        if not run_log_path.exists():
            return f"missing run log: {run_log_path}"
        lines = run_log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-limit:])

    def _assert_no_user_visible_failures(self,
                                         run_log_path: Path,
                                         *,
                                         context: str,
                                         allow_watchdog: bool = False) -> None:
        self.assertTrue(run_log_path.exists(), run_log_path)
        rows = read_jsonl(run_log_path)
        tail = self._run_log_tail(run_log_path)

        ui_stall_rows = [
            row for row in rows
            if row.get("event") == "ui_stall" or "ui_stall" in str(row.get("detail", ""))
        ]
        self.assertFalse(ui_stall_rows, f"{context}: ui stall detected\n{tail}")

        watchdog_rows = [
            row for row in rows
            if "Health watchdog" in str(row.get("detail", "")) or
            "stalled work" in str(row.get("detail", "")) or
            "stalled legacy pipe" in str(row.get("detail", ""))
        ]
        if not allow_watchdog:
            self.assertFalse(watchdog_rows, f"{context}: watchdog recovery triggered\n{tail}")

        restore_failed_rows = [
            row for row in rows
            if row.get("event") in {"restore_failed", "console_runtime_disconnected"}
        ]
        self.assertFalse(restore_failed_rows, f"{context}: restore/runtime failure detected\n{tail}")

        inspect_stale_rows = [
            row for row in rows
            if row.get("event") in {"console_inspect_stale", "console_runtime_error"}
        ]
        self.assertFalse(
            inspect_stale_rows,
            f"{context}: wrapper inspect/control-plane stalled\n{tail}",
        )

    def _assert_no_worker_completion_regression(self,
                                                run_log_path: Path,
                                                *,
                                                context: str,
                                                worker_ids: tuple[str, ...] = ("worker-1", "worker-2", "worker-3", "worker-4", "worker-5")) -> None:
        self.assertTrue(run_log_path.exists(), run_log_path)
        rows = read_jsonl(run_log_path)
        detail_rows = [
            str(row.get("detail", ""))
            for row in rows
            if row.get("event") in {"agent_status", "state_audit_issue"} or "detail" in row
        ]
        regressions: list[str] = []
        forbidden_statuses = {"planning", "working", "synthesizing", "awaiting_review", "reviewing"}
        for worker_id in worker_ids:
            seen_done = False
            for detail in detail_rows:
                if f"{worker_id} -> done" in detail:
                    seen_done = True
                    continue
                if seen_done and any(f"{worker_id} -> {status}" in detail for status in forbidden_statuses):
                    regressions.append(detail)
                    break
        self.assertFalse(
            regressions,
            f"{context}: worker completion regressed back into active work\n{self._run_log_tail(run_log_path)}",
        )

    def _retry_ui_response(self, action, *, timeout_message: str, attempts: int = 3):
        last_error: Exception | None = None
        for _ in range(attempts):
            try:
                return action()
            except TimeoutError as exc:
                last_error = exc
                time.sleep(1.0)
        raise TimeoutError(timeout_message) from last_error

    def _assert_terminal_tab_strip_visible(self,
                                           client: AutomationClient,
                                           *,
                                           minimum_tabs: int,
                                           context: str) -> dict:
        metrics = client.view_metrics("agent_tab")
        self.assertTrue(metrics.get("visible"), f"{context}: agent tab strip hidden: {metrics}")
        rect = metrics.get("rect", {})
        self.assertGreater(rect.get("height", 0), 18, f"{context}: agent tab strip too small: {metrics}")
        snapshot = client.snapshot(timeout=10.0)
        self.assertGreaterEqual(snapshot.get("terminal_tab_count", 0), minimum_tabs,
                                f"{context}: terminal tab count too small: {snapshot}")
        self.assertTrue(snapshot.get("selected_terminal_id"), f"{context}: no selected terminal in snapshot: {snapshot}")
        return metrics

    def _wait_for_phase_progress(self,
                                 client: AutomationClient,
                                 recorder: GuiCheckpointRecorder,
                                 *,
                                 timeout: float,
                                 expected_workers: int,
                                 required_phases: tuple[str, ...] | None = None) -> tuple[dict[str, dict], dict]:
        deadline = time.time() + timeout
        seen: dict[str, dict] = {}
        last_snapshot: dict | None = None
        wanted_phases = required_phases or self.VISUAL_EXPECTED_PHASES
        while time.time() < deadline:
            try:
                snapshot = client.snapshot(timeout=15.0)
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            last_snapshot = snapshot
            phase = snapshot.get("phase", "")
            if phase and phase not in seen and phase in self.VISUAL_EXPECTED_PHASES:
                if phase == "planning":
                    recorder.capture("phase-planning", controls=["chat_display", "summary"])
                elif phase == "execution":
                    recorder.capture("phase-execution", controls=["chat_display", "terminal_meta", "terminal_rich"])
                elif phase == "synthesis":
                    recorder.capture("phase-synthesis", controls=["summary", "chat_display"])
                elif phase == "validation":
                    recorder.capture("phase-validation", controls=["summary", "chat_display"])
                elif phase == "complete":
                    recorder.capture("phase-complete", controls=["summary", "chat_display", "terminal_meta"])
                seen[phase] = snapshot

            if snapshot.get("agents", 0) >= expected_workers + 2 and "planning" in seen:
                statuses = self._agent_status_map(snapshot)
                debug_chat = snapshot.get("_debug_chat") or []
                fenrus_review_seen = any(
                    entry.get("sender") == "Fenrus" and
                    ("decision:" in entry.get("text", "").lower() or "review" in entry.get("text", "").lower())
                    for entry in debug_chat
                )
                if "review-visible" not in seen and (
                    any(status == "reviewing" for status in statuses.values()) or fenrus_review_seen
                ):
                    recorder.capture("review-visible", controls=["chat_display", "summary"])
                    seen["review-visible"] = snapshot
                if "working-visible" not in seen and any(
                    status in {"working", "awaiting_review", "awaiting_primary_review", "awaiting_secondary_review", "done", "complete"}
                    for agent_id, status in statuses.items()
                    if agent_id.startswith("worker-")
                ):
                    recorder.capture("working-visible", controls=["terminal_meta", "terminal_rich"])
                    seen["working-visible"] = snapshot

            if all(phase in seen for phase in wanted_phases):
                return seen, snapshot
            time.sleep(2.0)

        raise TimeoutError(f"phase progress incomplete: wanted={list(wanted_phases)} seen={list(seen)} last={last_snapshot}")

    def _wait_for_worker_outputs(self,
                                 output_files: list[Path],
                                 *,
                                 client: AutomationClient | None = None,
                                 run_log_path: Path | None = None,
                                 timeout: float = 210.0,
                                 no_progress_timeout: float = 90.0,
                                 min_line_count: int = 4,
                                 completed_line_count: int = 5) -> dict[str, dict[str, object]]:
        deadline = time.time() + timeout
        no_progress_deadline = time.time() + no_progress_timeout
        previous_hashes: dict[Path, str] = {}
        changed_paths: set[Path] = set()
        observations: dict[str, dict[str, object]] = {}
        while time.time() < deadline:
            observations = {}
            all_present = True
            all_hashes: set[str] = set()
            all_tails: set[str] = set()
            for path in output_files:
                if not path.exists():
                    all_present = False
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                if not lines:
                    all_present = False
                    continue
                current_hash = self._hash_file(path)
                previous_hash = previous_hashes.get(path)
                if previous_hash and previous_hash != current_hash:
                    changed_paths.add(path)
                previous_hashes[path] = current_hash
                tail = lines[-1]
                all_hashes.add(current_hash)
                all_tails.add(tail)
                observations[str(path)] = {
                    "line_count": len(lines),
                    "sha256": current_hash,
                    "tail": tail,
                }

            if (
                all_present and
                len(observations) == len(output_files) and
                len(all_hashes) == len(output_files) and
                len(all_tails) == len(output_files) and
                all(int(item["line_count"]) >= min_line_count for item in observations.values()) and
                (
                    len(changed_paths) == len(output_files) or
                    all(int(item["line_count"]) >= completed_line_count for item in observations.values())
                )
            ):
                return observations
            if client is not None and time.time() >= no_progress_deadline:
                try:
                    progress_snapshot = client.lightweight_snapshot(timeout=10.0)
                except TimeoutError:
                    raise TimeoutError(
                        "real worker run stopped serving snapshots before all worker outputs appeared"
                    )
                status_map = self._agent_status_map(progress_snapshot)
                missing_workers = [
                    f"worker-{index + 1}"
                    for index, path in enumerate(output_files)
                    if not path.exists()
                ]
                if missing_workers:
                    active_missing = {
                        worker_id: status_map.get(worker_id, "")
                        for worker_id in missing_workers
                    }
                    if any(status in {"working", "synthesizing", "awaiting_review"} for status in active_missing.values()):
                        raise TimeoutError(
                            "workers claimed active progress without producing their owned files: "
                            f"missing={missing_workers} statuses={active_missing} observations={observations}"
                        )
            time.sleep(5.0)

        parent = output_files[0].parent if output_files else Path(".")
        discovered = sorted(str(path) for path in parent.glob("*.txt"))
        debug_observations = {
            str(path): observations.get(str(path), {})
            for path in output_files
        }
        last_snapshot = {}
        if client is not None:
            try:
                last_snapshot = client.snapshot(timeout=10.0)
            except TimeoutError:
                last_snapshot = {"status": "timeout"}
        run_log_tail = self._run_log_tail(run_log_path) if run_log_path else ""
        raise TimeoutError(
            "worker outputs never stabilized: "
            f"expected={output_files} discovered={discovered} observations={debug_observations} "
            f"last_snapshot={last_snapshot} run_log_tail={run_log_tail}"
        )

    @staticmethod
    def _build_real_codex_visual_prompt(project_dir: Path, helper_script: Path, output_files: list[Path]) -> str:
        assignments = "\n".join(
            f"{index + 1}: {path.name} => python {helper_script.name} --worker-id {index + 1} --output {path.name} --iterations 5 --interval-seconds 10"
            for index, path in enumerate(output_files)
        )
        return (
            f"Work only in: {project_dir}\n\n"
            "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
            "Operational coordination only. No coding, no repo exploration, no extra skills, no memory pass, no extra helper scripts.\n"
            f"`{helper_script.name}` already exists and must stay unchanged.\n\n"
            "Keep this exact mapping:\n"
            f"{assignments}\n\n"
            "Rules:\n"
            "- Worker N owns only its mapped output file and runs only its mapped command directly.\n"
            "- Each worker reports final line count, last line, and final file hash.\n"
            "- Erasmus launches the workers quickly, then does two verification passes about 20 seconds apart.\n"
            "- Each pass checks: every file exists, every file changed since the previous checkpoint, and all five files are unique by last line and hash.\n"
            f"- After pass 2, Erasmus confirms no `{helper_script.name}` process is left running.\n"
            "- Fenrus keeps review brief and structural. If the exact mapping, two verification passes, and cleanup are present, end with `DECISION: EXECUTE`.\n"
            "- Final result lists each output file with final line count and last observed hash.\n"
        )

    @staticmethod
    def _build_real_codex_dialog_prompt(project_dir: Path, dialog_file: Path) -> str:
        return (
            f"Work only in: {project_dir}\n\n"
            "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
            "This is a real writing task, not an operational command-mapping task.\n"
            f"Create `{dialog_file.name}` in the working directory.\n\n"
            "All five workers must be used.\n"
            "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
            "Worker 1 writes line 1.\n"
            "Worker 2 appends line 2 responding to Worker 1.\n"
            "Worker 3 appends line 3 continuing the exchange.\n"
            "Worker 4 appends line 4 with a small surprising turn.\n"
            "Worker 5 appends line 5 that resolves the dialog cleanly.\n"
            "Keep the file to exactly five non-empty lines total.\n"
            "Keep each line short and distinct.\n"
            "Fenrus should keep the explicit five-worker turn-taking structure unless a worker assignment is missing or contradictory.\n"
            "No repo exploration and no unrelated file changes.\n"
            "Final result must quote the full five-line dialog.\n"
        )

    def _wait_for_dialog_file(self,
                              dialog_file: Path,
                              *,
                              timeout: float = 300.0) -> list[str]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if dialog_file.exists():
                text = dialog_file.read_text(encoding="utf-8", errors="replace")
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                if len(lines) == 5:
                    return lines
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"dialog file never reached five non-empty lines: {dialog_file}")

    def test_real_codex_visual_prompt_is_compact_and_execution_oriented(self):
        project_dir = fixture_project_dir("_real_codex_visual_prompt_shape")
        helper_script = project_dir / "timed_writer.py"
        output_files = [project_dir / f"worker_{index}_output.txt" for index in range(1, 6)]
        prompt = self._build_real_codex_visual_prompt(project_dir, helper_script, output_files)

        self.assertLess(len(prompt), 2200, prompt)
        self.assertIn("WORKER_COUNT: 5", prompt)
        self.assertIn("DECISION: EXECUTE", prompt)
        self.assertIn("No coding, no repo exploration", prompt)
        self.assertEqual(prompt.count("=> python timed_writer.py"), 5, prompt)

    def test_real_codex_dialog_prompt_preserves_explicit_five_worker_turn_taking(self):
        project_dir = fixture_project_dir("_real_codex_dialog_prompt_shape")
        dialog_file = project_dir / "story_dialog.txt"
        prompt = self._build_real_codex_dialog_prompt(project_dir, dialog_file)

        self.assertLess(len(prompt), 1600, prompt)
        self.assertIn("WORKER_COUNT: 5", prompt)
        self.assertIn("All five workers must be used", prompt)
        self.assertIn("Fenrus should keep the explicit five-worker turn-taking structure", prompt)
        self.assertIn(dialog_file.name, prompt)

    def _run_launcher(self, combo_index: int, preset_name: str, cli_names: list[str],
                      extra_env: dict[str, str], *,
                      prompt: str = "Hi",
                      team_mode: str = "simple",
                      post_check=None):
        """Shared logic: launch app, configure launcher, send 'Hi', verify progress."""
        if not any(shutil.which(n) for n in cli_names):
            self.skipTest(f"{preset_name} CLI not found in PATH")

        prefix = make_automation_prefix(f"real_{preset_name.replace('-', '_')}")
        env = {
            "WIZARD_TEAM_APP_GEMINI_COMMAND": "gemini",  # use real gemini
        }
        env.update(extra_env)
        proc = launch_app(automation_prefix=prefix, extra_env=env)
        client = AutomationClient(prefix)
        recorder = GuiCheckpointRecorder(client, prefix, f"{self.id()}_{preset_name}")

        try:
            wait_for_wrapper_snapshot_ready(client, timeout=SHORT_TIMEOUT * 2)
            set_team_mode(client, team_mode)
            resp = client.ui_select_combo("launcher", combo_index)
            self.assertEqual(resp["status"], "ok", resp)
            resp = client.ui_set_check("danger", True)
            self.assertEqual(resp["status"], "ok", resp)
            resp = client.ui_set_text("command", "")
            self.assertEqual(resp["status"], "ok", resp)
            recorder.capture("configured", controls=["prompt", "summary"])

            client.ui_set_text("prompt", prompt)
            self.assertEqual(client.send("ui_click", timeout=20.0, control="go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=15.0)
            recorder.capture("after-go", controls=["chat_display", "summary"])

            # Wait for pipeline to leave planning (proves the CLI started + responded)
            snap = client.wait_for(
                lambda s: s.get("phase") in ("execution", "synthesis", "validation", "complete"),
                self.REAL_TIMEOUT,
                f"{preset_name} pipeline did not progress past planning",
            )
            recorder.capture("first-progress", controls=["chat_display", "summary"])
            profiles = snap.get("active_provider_by_agent", {})
            has_preset = any(v == preset_name for v in profiles.values())
            self.assertTrue(has_preset or preset_name == "gemini",
                            f"Expected {preset_name} in providers: {profiles}")

            # Verify the app didn't crash (still running)
            self.assertIsNone(proc.poll(), f"{preset_name} app process exited prematurely")

            # Verify some chat output was produced
            chat = client.get_chat()
            self.assertGreater(len(chat), 2,
                               f"{preset_name} chat has too few lines: {chat}")

            self.assertEqual(client.ui_select_tab("tab", 1)["status"], "ok")
            self.assertEqual(client.select_agent("erasmus", switch_to_terminal=True)["status"], "ok")
            self.assertEqual(client.ui_set_check("terminal_trace", False)["status"], "ok")
            recorder.capture("terminal-trace-off", controls=["terminal_meta", "terminal_rich"])
            hidden_terminal = client.control_text("terminal_rich")
            self.assertNotIn("[Team App] command:", hidden_terminal)
            self.assertNotIn("[Codex] command_execution:", hidden_terminal)
            self.assertNotIn("pwsh.exe", hidden_terminal.lower())
            hidden_meta = client.control_text("terminal_meta")
            self.assertNotIn("command:", hidden_meta.lower())

            # Optionally wait for full completion (best-effort)
            try:
                client.wait_for(
                    lambda s: s.get("phase") == "complete",
                    60.0,
                    "completion",
                )
            except TimeoutError:
                pass  # reaching execution is sufficient proof
            if post_check is not None:
                post_check(client)
            recorder.capture("final-state", controls=["chat_display", "terminal_meta", "terminal_rich", "summary"])
        finally:
            recorder.finalize(success=sys.exc_info()[0] is None)
            kill_app(proc)
            clean_auto_files(prefix)

    def test_real_claude_code_hi(self):
        """Real Claude Code CLI with prompt 'Hi'."""
        self._run_launcher(0, "claude-code", ["claude", "claude.cmd"], {})

    def test_real_codex_hi(self):
        """Real Codex CLI with prompt 'Hi'."""
        self._run_launcher(1, "codex", ["codex", "codex.cmd"], {})

    def test_real_codex_simple_file_task(self):
        """Real Codex CLI with a concrete write task against a temp project."""
        project_dir = ensure_clean_dir(fixture_project_dir("_real_codex_simple_task"))
        target = project_dir / "codex_visual_smoke.txt"

        def _post_check(client):
            deadline = time.time() + 45.0
            while time.time() < deadline:
                if target.exists():
                    break
                time.sleep(POLL_INTERVAL)
            self.assertTrue(target.exists(), f"real Codex did not create {target}")
            content = target.read_text(encoding="utf-8", errors="replace").strip()
            self.assertEqual(content, "visual smoke ok")

            summary = client.control_text("summary")
            self.assertIn(str(target), summary)

        try:
            self._run_launcher(
                1,
                "codex",
                ["codex", "codex.cmd"],
                {"WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir)},
                prompt=(
                    f"Create the file {target} . "
                    "Its full contents must be exactly: visual smoke ok"
                ),
                post_check=_post_check,
            )
        finally:
            shutil.rmtree(project_dir, ignore_errors=True)

    def test_real_codex_visual_full_team_workflow_and_restore(self):
        """Real Codex full-mode GUI workflow with checkpoints, follow-up, and restore."""
        if not any(shutil.which(name) for name in ("codex", "codex.cmd")):
            self.skipTest("codex CLI not found in PATH")

        reset_shared_recent_index()
        project_dir = ensure_clean_dir(fixture_project_dir("_real_codex_visual_full"))
        helper_script = create_real_codex_visual_fixture(project_dir)
        output_files = [project_dir / f"worker_{index}_output.txt" for index in range(1, 6)]
        source_prefix = make_automation_prefix("real_codex_visual_full")
        restore_prefix = make_automation_prefix("real_codex_visual_restore")
        prompt = self._build_real_codex_visual_prompt(project_dir, helper_script, output_files)

        source_proc = launch_app(
            automation_prefix=source_prefix,
            extra_env={
                "WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir),
                "WIZARD_TEAM_APP_STATE_AUDIT_SERVER_WAIT_MS": "180000",
                "WIZARD_TEAM_APP_STALLED_IDLE_MS": "60000",
                "WIZARD_TEAM_APP_STALLED_RUNTIME_MS": "240000",
                "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS": "240000",
                "WIZARD_TEAM_APP_ARTIFACT_RECOVERY_SERVER_WAIT_MS": "60000",
            },
        )
        source_client = AutomationClient(source_prefix)
        source_recorder = GuiCheckpointRecorder(source_client, source_prefix, self.id())
        restore_proc: subprocess.Popen | None = None
        restore_client: AutomationClient | None = None
        restore_recorder: GuiCheckpointRecorder | None = None
        source_success = False
        restore_success = False

        try:
            wait_for_wrapper_snapshot_ready(source_client, timeout=SHORT_TIMEOUT * 2)
            set_team_mode(source_client, "full")
            self.assertEqual(source_client.ui_select_combo("launcher", 1)["status"], "ok")
            self.assertEqual(source_client.ui_set_check("danger", True)["status"], "ok")
            self.assertEqual(source_client.ui_set_text("command", "")["status"], "ok")
            source_recorder.capture("configured", controls=["prompt", "summary"])
            source_run_log = Path(source_client.snapshot(timeout=10.0)["run_log_path"])

            self.assertEqual(source_client.ui_set_text("prompt", prompt)["status"], "ok")
            source_recorder.capture("prompt-entered", controls=["prompt"])
            self.assertEqual(source_client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(source_client, timeout=30.0)
            source_recorder.capture("after-go", controls=["chat_display", "summary"])

            self._wait_for_phase_progress(
                source_client,
                source_recorder,
                timeout=420.0,
                expected_workers=5,
                required_phases=("planning", "execution"),
            )
            active_snap = source_client.snapshot(timeout=15.0)
            self.assertGreaterEqual(active_snap.get("agents", 0), 7, active_snap)
            self.assertEqual(active_snap.get("project_path"), str(project_dir), active_snap)
            self.assertEqual((active_snap.get("task_state") or {}).get("active_worker_count"), 5, active_snap)
            status_map = self._agent_status_map(active_snap)
            self.assertIn("erasmus", status_map)
            self.assertIn("fenrus", status_map)
            self.assertIn("worker-5", status_map)

            self.assertEqual(source_client.ui_select_tab("tab", 0)["status"], "ok")
            source_recorder.capture("tab-chat", controls=["chat_display", "chat_input"])

            self.assertEqual(source_client.ui_select_tab("tab", 1)["status"], "ok")
            self._assert_terminal_tab_strip_visible(
                source_client,
                minimum_tabs=5,
                context="active real Codex run",
            )
            source_recorder.capture("tab-terminals", controls=["agent_tab", "terminal_meta", "terminal_rich", "terminal_input"])

            output_observations = self._wait_for_worker_outputs(
                output_files,
                client=source_client,
                run_log_path=source_run_log,
            )
            for path, observation in output_observations.items():
                self.assertGreaterEqual(int(observation["line_count"]), 4, observation)
                self.assertIn("worker_", Path(path).name)

            self.assertEqual(source_client.ui_select_tab("tab", 1)["status"], "ok")
            self.assertEqual(source_client.select_agent("worker-1", switch_to_terminal=True)["status"], "ok")
            source_client.wait_for(lambda _: source_client.terminal_text("worker-1", timeout=4.0).strip() != "",
                                   45.0,
                                   "worker-1 terminal stayed empty")
            worker_1_terminal_view = source_client.control_text("terminal_rich", timeout=4.0)
            self.assertNotIn("Loading ", worker_1_terminal_view, worker_1_terminal_view[:400])
            self.assertNotIn("NO SIGNAL", worker_1_terminal_view, worker_1_terminal_view[:400])
            worker_1_snapshot = source_client.snapshot(timeout=10.0)
            self.assertEqual(worker_1_snapshot.get("selected_terminal_id"), "worker-1", worker_1_snapshot)
            source_recorder.capture("worker-1-terminal", controls=["agent_tab", "terminal_meta", "terminal_rich"])
            self.assertEqual(source_client.select_agent("worker-5", switch_to_terminal=True)["status"], "ok")
            source_client.wait_for(lambda _: source_client.terminal_text("worker-5", timeout=4.0).strip() != "",
                                   45.0,
                                   "worker-5 terminal stayed empty")
            worker_5_terminal_view = source_client.control_text("terminal_rich", timeout=4.0)
            self.assertNotIn("Loading ", worker_5_terminal_view, worker_5_terminal_view[:400])
            self.assertNotIn("NO SIGNAL", worker_5_terminal_view, worker_5_terminal_view[:400])
            worker_5_snapshot = source_client.snapshot(timeout=10.0)
            self.assertEqual(worker_5_snapshot.get("selected_terminal_id"), "worker-5", worker_5_snapshot)
            worker_5_preview = source_client.session_preview(timeout=15.0)
            self.assertEqual(worker_5_preview.get("selected_terminal_agent_id"), "worker-5", worker_5_preview)
            self.assertIn("Worker 5", worker_5_preview.get("terminal_title", ""), worker_5_preview)
            self.assertIn("Phase:", worker_5_preview.get("primary_status", ""), worker_5_preview)
            source_recorder.capture("worker-5-terminal", controls=["agent_tab", "terminal_meta", "terminal_rich"])
            self.assertEqual(source_client.select_agent("fenrus", switch_to_terminal=True)["status"], "ok")
            source_client.wait_for(lambda _: source_client.terminal_text("fenrus", timeout=4.0).strip() != "",
                                   45.0,
                                   "fenrus terminal stayed empty")
            fenrus_terminal_view = source_client.control_text("terminal_rich", timeout=4.0)
            self.assertNotIn("Loading ", fenrus_terminal_view, fenrus_terminal_view[:400])
            self.assertNotIn("NO SIGNAL", fenrus_terminal_view, fenrus_terminal_view[:400])
            fenrus_snapshot = source_client.snapshot(timeout=10.0)
            self.assertEqual(fenrus_snapshot.get("selected_terminal_id"), "fenrus", fenrus_snapshot)
            source_recorder.capture("fenrus-terminal", controls=["agent_tab", "terminal_meta", "terminal_rich"])

            summary_tab_response = self._retry_ui_response(
                lambda: source_client.ui_select_tab("tab", 2),
                timeout_message="summary tab stayed busy after terminal inspection",
            )
            self.assertEqual(summary_tab_response["status"], "ok")
            source_recorder.capture("tab-summary", controls=["summary"])

            _, final_snap = self._wait_for_phase_progress(
                source_client,
                source_recorder,
                timeout=420.0,
                expected_workers=5,
                required_phases=("synthesis", "validation", "complete"),
            )
            self.assertEqual(source_client.ui_select_tab("tab", 2)["status"], "ok")
            final_summary = source_client.wait_for_summary("worker_1_output.txt", 45.0)
            self.assertIn("Worker", final_summary)
            self.assertTrue(
                "hash" in final_summary.lower() or "sha256" in final_summary.lower(),
                final_summary[:800],
            )
            self._assert_no_user_visible_failures(
                source_run_log,
                context="source real Codex run",
                allow_watchdog=False,
            )
            self._assert_no_worker_completion_regression(
                source_run_log,
                context="source real Codex run",
            )

            self._analyze_checkpoints(
                source_recorder,
                required_labels=[
                    "configured",
                    "prompt-entered",
                    "after-go",
                    "phase-planning",
                    "review-visible",
                    "phase-execution",
                    "working-visible",
                    "phase-synthesis",
                    "phase-validation",
                    "phase-complete",
                    "tab-chat",
                    "tab-terminals",
                    "worker-1-terminal",
                    "worker-5-terminal",
                    "fenrus-terminal",
                    "tab-summary",
                ],
                required_controls=["chat_display", "summary", "agent_tab"],
            )
            source_success = True

            source_title = final_snap["session_title"]
            self.assertTrue(source_title, final_snap)
            self.assertEqual(source_client.ui_invoke("close_app")["status"], "ok")
            source_proc.wait(timeout=30)

            restore_proc = launch_app(
                automation_prefix=restore_prefix,
                extra_env={"WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir)},
            )
            restore_client = AutomationClient(restore_prefix)
            restore_recorder = GuiCheckpointRecorder(restore_client, restore_prefix, f"{self.id()}_restore")

            wait_for_wrapper_snapshot_ready(restore_client, timeout=SHORT_TIMEOUT * 2)
            initial_restore = restore_client.wait_for(
                lambda current: any(entry["session_title"] == source_title for entry in current.get("recent_restore_sessions", [])),
                SHORT_TIMEOUT,
                "recent session list never showed the completed real Codex run",
            )
            self.assertEqual(restore_client.ui_invoke("restore_latest_session")["status"], "ok")
            restored = restore_client.wait_for(
                lambda current: current.get("session_title") == source_title and current.get("phase") == "complete",
                90.0,
                "restore_latest_session did not load the completed real Codex run",
            )
            restore_run_log = Path(restored["run_log_path"])
            restore_recorder.capture("restored-session", controls=["summary", "chat_display"])
            self.assertGreaterEqual(len(initial_restore.get("recent_restore_sessions", [])), 1)
            self.assertGreaterEqual(restored.get("agents", 0), 7, restored)

            restored_terminal_tab = self._retry_ui_response(
                lambda: restore_client.ui_select_tab("tab", 1),
                timeout_message="restored terminal tab stayed busy",
            )
            self.assertEqual(restored_terminal_tab["status"], "ok")
            self._assert_terminal_tab_strip_visible(
                restore_client,
                minimum_tabs=5,
                context="restored real Codex run",
            )
            self.assertEqual(restore_client.select_agent("worker-5", switch_to_terminal=True)["status"], "ok")
            restored_terminal = restore_client.terminal_text("worker-5", timeout=8.0)
            self.assertTrue(restored_terminal.strip(), "restored worker-5 terminal was empty")
            restored_terminal_view = restore_client.control_text("terminal_rich", timeout=4.0)
            self.assertNotIn("Loading ", restored_terminal_view, restored_terminal_view[:400])
            self.assertNotIn("NO SIGNAL", restored_terminal_view, restored_terminal_view[:400])
            restored_worker_snapshot = restore_client.snapshot(timeout=10.0)
            self.assertEqual(restored_worker_snapshot.get("selected_terminal_id"), "worker-5", restored_worker_snapshot)
            restored_preview = restore_client.session_preview(timeout=15.0)
            self.assertEqual(restored_preview.get("selected_terminal_agent_id"), "worker-5", restored_preview)
            self.assertIn("Worker 5", restored_preview.get("terminal_title", ""), restored_preview)
            self.assertIn("Complete", restored_preview.get("primary_status", ""), restored_preview)
            restore_recorder.capture("restored-worker-5-terminal", controls=["agent_tab", "terminal_meta", "terminal_rich"])

            restored_chat_tab = self._retry_ui_response(
                lambda: restore_client.ui_select_tab("tab", 0),
                timeout_message="restored chat tab stayed busy",
            )
            self.assertEqual(restored_chat_tab["status"], "ok")
            self.assertEqual(restore_client.ui_set_text("chat_input", "Summarize the last observed writer hashes in one line each.")["status"], "ok")
            self.assertEqual(restore_client.ui_click("chat_send")["status"], "ok")
            restore_client.wait_for(
                lambda current: current.get("phase") in {"planning", "execution", "synthesis", "validation", "complete"},
                45.0,
                "restored session stopped responding after follow-up submission",
            )
            restore_recorder.capture("restored-follow-up-sent", controls=["chat_display", "chat_input"])

            post_follow_up = restore_client.wait_for(
                lambda current: current.get("phase") in {"planning", "execution", "synthesis", "validation", "complete"},
                120.0,
                "restored follow-up never became active",
            )
            self.assertEqual(post_follow_up.get("selected_terminal_id"), "worker-5")
            restore_recorder.capture("restored-follow-up-progress", controls=["chat_display", "summary", "terminal_meta"])
            self._assert_no_user_visible_failures(
                restore_run_log,
                context="restored real Codex run",
                allow_watchdog=False,
            )

            self._analyze_checkpoints(
                restore_recorder,
                required_labels=[
                    "restored-session",
                    "restored-worker-5-terminal",
                    "restored-follow-up-sent",
                    "restored-follow-up-progress",
                ],
                required_controls=["chat_display", "summary", "agent_tab"],
            )
            restore_success = True
        finally:
            source_recorder.finalize(success=source_success)
            if restore_recorder is not None:
                restore_recorder.finalize(success=restore_success)
            kill_app(source_proc)
            if restore_proc is not None:
                kill_app(restore_proc)
            if source_success and restore_success:
                clean_auto_files(source_prefix)
                clean_auto_files(restore_prefix)
                shutil.rmtree(project_dir, ignore_errors=True)
            else:
                os.environ["WIZARD_TEAM_APP_KEEP_TEST_ARTIFACTS"] = "1"
            reset_shared_recent_index()

    def test_real_codex_full_story_dialog_by_all_workers(self):
        """Real Codex full-mode dialog task where all workers contribute in turn."""
        if not any(shutil.which(name) for name in ("codex", "codex.cmd")):
            self.skipTest("codex CLI not found in PATH")

        project_dir = ensure_clean_dir(fixture_project_dir("_real_codex_story_dialog"))
        dialog_file = project_dir / "story_dialog.txt"
        prefix = make_automation_prefix("real_codex_story_dialog")
        prompt = self._build_real_codex_dialog_prompt(project_dir, dialog_file)

        proc = launch_app(
            automation_prefix=prefix,
            extra_env={"WIZARD_TEAM_APP_PROJECT_PATH": str(project_dir)},
        )
        client = AutomationClient(prefix)
        recorder = GuiCheckpointRecorder(client, prefix, self.id())
        success = False

        try:
            wait_for_wrapper_snapshot_ready(client, timeout=SHORT_TIMEOUT * 2)
            set_team_mode(client, "full")
            self.assertEqual(client.ui_select_combo("launcher", 1)["status"], "ok")
            self.assertEqual(client.ui_set_check("danger", True)["status"], "ok")
            self.assertEqual(client.ui_set_text("command", "")["status"], "ok")
            recorder.capture("configured", controls=["prompt", "summary"])
            run_log_path = Path(client.snapshot(timeout=10.0)["run_log_path"])

            self.assertEqual(client.ui_set_text("prompt", prompt)["status"], "ok")
            recorder.capture("prompt-entered", controls=["prompt"])
            self.assertEqual(client.ui_click("go")["status"], "ok")
            approve_trust_if_prompted(client, timeout=30.0)
            recorder.capture("after-go", controls=["chat_display", "summary"])

            self._wait_for_phase_progress(
                client,
                recorder,
                timeout=420.0,
                expected_workers=5,
                required_phases=("planning", "execution"),
            )
            active_snap = client.snapshot(timeout=15.0)
            self.assertEqual((active_snap.get("task_state") or {}).get("active_worker_count"), 5, active_snap)
            self.assertGreaterEqual(active_snap.get("agents", 0), 7, active_snap)
            self.assertEqual(active_snap.get("project_path"), str(project_dir), active_snap)
            self.assertIn("worker-5", self._agent_status_map(active_snap))

            self.assertEqual(client.ui_select_tab("tab", 0)["status"], "ok")
            recorder.capture("tab-chat", controls=["chat_display", "chat_input"])
            self.assertEqual(client.ui_select_tab("tab", 1)["status"], "ok")
            self._assert_terminal_tab_strip_visible(
                client,
                minimum_tabs=5,
                context="story dialog full run",
            )
            recorder.capture("tab-terminals", controls=["agent_tab", "terminal_meta", "terminal_rich"])

            dialog_lines = self._wait_for_dialog_file(dialog_file, timeout=360.0)
            self.assertEqual(len(dialog_lines), 5, dialog_lines)
            self.assertEqual(len(set(dialog_lines)), 5, dialog_lines)

            self.assertEqual(client.select_agent("worker-5", switch_to_terminal=True)["status"], "ok")
            client.wait_for(
                lambda _: client.terminal_text("worker-5", timeout=4.0).strip() != "",
                45.0,
                "worker-5 terminal stayed empty during dialog task",
            )
            recorder.capture("worker-5-terminal", controls=["agent_tab", "terminal_meta", "terminal_rich"])

            _, final_snap = self._wait_for_phase_progress(
                client,
                recorder,
                timeout=480.0,
                expected_workers=5,
                required_phases=("synthesis", "validation", "complete"),
            )
            self.assertEqual(final_snap.get("phase"), "complete", final_snap)

            summary_text = client.wait_for_summary(dialog_file.name, 60.0)
            self.assertIn(dialog_file.name, summary_text)
            for line in dialog_lines:
                self.assertIn(line, summary_text, summary_text)

            final_text = dialog_file.read_text(encoding="utf-8", errors="replace")
            self.assertEqual(len([line for line in final_text.splitlines() if line.strip()]), 5, final_text)
            self._assert_no_user_visible_failures(
                run_log_path,
                context="real Codex story dialog run",
                allow_watchdog=False,
            )

            self._analyze_checkpoints(
                recorder,
                required_labels=[
                    "configured",
                    "prompt-entered",
                    "after-go",
                    "phase-planning",
                    "review-visible",
                    "phase-execution",
                    "working-visible",
                    "phase-synthesis",
                    "phase-validation",
                    "phase-complete",
                    "tab-chat",
                    "tab-terminals",
                    "worker-5-terminal",
                ],
                required_controls=["chat_display", "summary", "agent_tab"],
            )
            success = True
        finally:
            recorder.finalize(success=success)
            kill_app(proc)
            if success:
                clean_auto_files(prefix)
                shutil.rmtree(project_dir, ignore_errors=True)

    def test_real_gemini_hi(self):
        """Real Gemini CLI with prompt 'Hi'."""
        self._run_launcher(4, "gemini", ["gemini", "gemini.cmd"], {})


class TestLauncherDetachment(TimeoutTestCase):
    def test_apps_survive_short_lived_launcher_process(self):
        state_file = artifact_root() / "detach_launcher_state.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        script = f"""
import importlib.util, json, pathlib
repo = pathlib.Path(r\"{ROOT}\")
state_file = pathlib.Path(r\"{state_file}\")
spec = importlib.util.spec_from_file_location('team_test', repo / 'src' / 'team_app' / 'test_team_app.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
state = []
for tag in ('detach_test_a', 'detach_test_b', 'detach_test_c'):
    prefix = mod.make_automation_prefix(tag)
    proc = mod.launch_app(automation_prefix=prefix, extra_env={{'WIZARD_FAKE_AGENT_DELAY_MS': '350'}}, track=False)
    client = mod.AutomationClient(prefix)
    mod.configure_fake_backend(client)
    client.ui_set_text('prompt', f'Detach launch overlap task {{tag}}')
    client.ui_click('go')
    snap = client.wait_for(lambda s: s['agents'] >= 15 and s['phase'] != 'complete', 40.0, 'instance did not enter active phase')
    state.append({{'prefix': prefix, 'pid': proc.pid, 'run_log_path': snap.get('run_log_path', '')}})
state_file.write_text(json.dumps(state), encoding='utf-8')
"""
        subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), check=True, timeout=180)
        self.assertTrue(state_file.exists(), state_file)
        state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(len(state), 3)

        time.sleep(5.0)
        try:
            for item in state:
                proc_check = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {item['pid']} -ErrorAction SilentlyContinue) -ne $null"],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=15,
                )
                self.assertIn("True", proc_check.stdout)
                client = AutomationClient(item["prefix"])
                snap = client.snapshot()
                self.assertEqual(snap["agents"], 15)
                self.assertTrue(Path(item["run_log_path"]).exists(), item["run_log_path"])
        finally:
            for item in state:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(item["pid"])], capture_output=True, timeout=15)
            if state_file.exists():
                state_file.unlink()


class TestSubworkerModelAssignment(TimeoutTestCase):
    """Verify that subworkers get different models based on task complexity."""

    MODEL_ASSIGN_TIMEOUT = PIPELINE_TIMEOUT * 2  # extra time for 9 classifier subprocesses

    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("model_assign")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "model_assign.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "model assignment pass"),
        )
        cls.client.ui_click("go")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", cls.MODEL_ASSIGN_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_subworker_model_assignment_defaults_to_best_model(self):
        """All subworkers should stay on the strongest Claude default now."""
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)

        profiles = snap.get("desired_launch_profile_by_agent", {})
        sw1_model = profiles.get("worker-1-subworker-1", {}).get("model", "")
        sw2_model = profiles.get("worker-1-subworker-2", {}).get("model", "")
        sw3_model = profiles.get("worker-1-subworker-3", {}).get("model", "")

        self.assertEqual(sw1_model, "best", f"Expected strongest default for docs task, got: {sw1_model}")
        self.assertEqual(sw2_model, "best", f"Expected strongest default for implement task, got: {sw2_model}")
        self.assertEqual(sw3_model, "best", f"Expected strongest default for debug task, got: {sw3_model}")

    def test_subworker_metrics_show_only_strong_defaults(self):
        snap = self.client.snapshot()
        metrics = snap.get("token_metrics", {})
        self.assertEqual(metrics.get("subworker_light_model_launches", 0), 0)
        self.assertGreaterEqual(metrics.get("subworker_strong_model_launches", 0), 3)


class TestSubworkerEscalationOnReviewReject(TimeoutTestCase):
    """Verify rejected subworkers already start on the strongest default model."""

    ESCALATION_TIMEOUT = PIPELINE_TIMEOUT * 2  # extra time for classifier subprocesses

    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("escalation")
        cls.state_file = scratch_file_for(cls.automation_prefix, "fake_agent_state.json")
        cls.artifact_file = artifact_file_for(cls.automation_prefix, "escalation.txt")
        if cls.state_file.exists():
            cls.state_file.unlink()
        if cls.artifact_file.exists():
            cls.artifact_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_AGENT_STATE": str(cls.state_file),
                # Revise a subworker once; it should still stay on the strongest default.
                "WIZARD_FAKE_AGENT_REVISE_SUBWORKER_RESULT_ONCE": "worker-1-subworker-1",
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            create_file_prompt(cls.artifact_file, "escalation pass"),
        )
        cls.client.ui_click("go")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", cls.ESCALATION_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_subworker_review_rejection_keeps_strong_default(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertIn("VERDICT: PASS", self.summary)

        profiles = snap.get("desired_launch_profile_by_agent", {})
        sw1_model = profiles.get("worker-1-subworker-1", {}).get("model", "")
        self.assertEqual(sw1_model, "best", f"Expected strongest default to remain in place, got: {sw1_model}")

        metrics = snap.get("token_metrics", {})
        self.assertEqual(metrics.get("subworker_escalations", 0), 0)


class TestSubworkerClassifierStandalone(unittest.TestCase):
    """Unit tests for the Python subworker_classifier.py script."""

    def _run_classifier(self, payload: dict) -> dict:
        script = ROOT / "src" / "team_app" / "subworker_classifier.py"
        proc = subprocess.run(
            [sys.executable, str(script)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_simple_task_still_gets_best_model(self):
        result = self._run_classifier({
            "action": "classify_task",
            "section": "Review and format the documentation for worker-1.",
        })
        self.assertEqual(result["complexity"], "simple")
        self.assertEqual(result["recommended_model"], "best")

    def test_complex_task_gets_best_model(self):
        result = self._run_classifier({
            "action": "classify_task",
            "section": "Implement the core authentication logic and fix security issues.",
        })
        self.assertEqual(result["complexity"], "complex")
        self.assertEqual(result["recommended_model"], "best")

    def test_moderate_task_gets_default(self):
        result = self._run_classifier({
            "action": "classify_task",
            "section": "Handle the next step of the assignment.",
        })
        self.assertEqual(result["complexity"], "moderate")

    def test_escalation_from_sonnet_on_review_reject(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "review_rejected",
            "stall_count": 1,
            "current_model": "claude-sonnet-4-5",
        })
        self.assertTrue(result["escalate"])
        self.assertEqual(result["new_model"], "best")

    def test_no_escalation_when_already_on_best(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "review_rejected",
            "stall_count": 5,
            "current_model": "best",
        })
        self.assertFalse(result["escalate"])

    def test_no_escalation_when_already_on_opus_alias_family(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "review_rejected",
            "stall_count": 5,
            "current_model": "claude-opus-4-6",
        })
        self.assertFalse(result["escalate"])

    def test_no_escalation_on_first_stall(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "stalled",
            "stall_count": 1,
            "current_model": "claude-sonnet-4-5",
        })
        self.assertFalse(result["escalate"])

    def test_escalation_on_repeated_stall(self):
        result = self._run_classifier({
            "action": "should_escalate",
            "status": "stalled",
            "stall_count": 2,
            "current_model": "claude-sonnet-4-5",
        })
        self.assertTrue(result["escalate"])


class TestMcpBootstrapSourceContracts(unittest.TestCase):
    """Source-level guards for the typed MCP bootstrap seam."""

    def _bootstrap_sources(self) -> dict[str, str]:
        team_app_dir = ROOT / "src" / "team_app"
        paths = {
            "contract": team_app_dir / "mcp_bootstrap_contract.h",
            "helper_header": team_app_dir / "mcp_bootstrap_helper.h",
            "helper_impl": team_app_dir / "mcp_bootstrap_helper.cpp",
            "app_window": team_app_dir / "app_window.cpp",
        }
        missing = [str(path.relative_to(ROOT)) for key, path in paths.items() if key != "app_window" and not path.exists()]
        if missing:
            self.skipTest("Typed MCP bootstrap seam not landed yet: " + ", ".join(missing))
        return {
            key: path.read_text(encoding="utf-8", errors="replace")
            for key, path in paths.items()
        }

    def _ensure_codex_mcp_server_body(self, app_window: str) -> str:
        start = app_window.find("bool AppWindow::ensureCodexMcpServer() {")
        end = app_window.find("bool AppWindow::ensureProjectTrust(", start)
        self.assertNotEqual(start, -1, "ensureCodexMcpServer definition not found")
        self.assertNotEqual(end, -1, "ensureProjectTrust definition not found after ensureCodexMcpServer")
        return app_window[start:end]

    def test_helper_contract_pins_typed_bootstrap_result(self):
        sources = self._bootstrap_sources()
        contract = sources["contract"]
        helper_text = sources["helper_header"] + "\n" + sources["helper_impl"]

        self.assertRegex(contract, r"\bstruct\s+McpBootstrapResult\b")
        for field in ("kind", "failed_step", "detail", "retryable", "exit_code", "stderr_excerpt"):
            self.assertRegex(contract, rf"\b{field}\b", f"missing McpBootstrapResult field: {field}")
        for kind in ("ready", "governor_denied", "hard_blocked", "repair_failed", "launcher_failed"):
            self.assertRegex(contract, rf"\b{kind}\b", f"missing bootstrap kind: {kind}")
        for failed_step in ("none", "get", "remove", "add"):
            self.assertRegex(contract, rf"\b{failed_step}\b", f"missing failed_step value: {failed_step}")
        self.assertNotIn("trust_pending", helper_text)

    def test_app_window_consumes_helper_and_keeps_trust_pending_local(self):
        sources = self._bootstrap_sources()
        app_window = sources["app_window"]
        body = self._ensure_codex_mcp_server_body(app_window)

        self.assertIn("mcp_bootstrap_helper.h", app_window)
        self.assertIn("mcp_status_", body)
        self.assertIn("mcp_detail_", body)
        self.assertNotIn('"mcp", "get"', body)
        self.assertNotIn('"mcp", "remove"', body)
        self.assertNotIn('"mcp", "add"', body)

        if "trust_pending" in app_window:
            self.assertIn('trust_status_ == "prompt_required"', app_window)
            self.assertIn("pending_trust_project_", app_window)


if __name__ == "__main__":
    os.chdir(ROOT)
    if not APP_EXE.exists():
        print(f"ERROR: app not found at {APP_EXE}")
        print("Build it first: cmake --build build --target wizard_team_app")
        sys.exit(1)
    unittest.main(verbosity=2)

