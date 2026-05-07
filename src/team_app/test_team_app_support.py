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
try:
    import msvcrt
except ImportError:  # pragma: no cover - non-Windows fallback
    msvcrt = None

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
from test_team_app_restore_fixtures import (
    create_large_viewer_restore_state,
    create_restore_responsiveness_fixture,
)


APP_EXE = ROOT / "build" / "wizard_team_app.exe"
DAB_EXE = ROOT / "src" / "automation" / "python" / "dab.py"
SW_SHOWNOACTIVATE = 4
MAX_TRACKED_INSTANCES = 6      # hard cap - launch_app() refuses beyond this
SMTO_ABORTIFHUNG = 0x0002

# ---------------------------------------------------------------------------
# Global process tracker - prevents orphaned wizard_team_app.exe instances.
#
# Every process spawned by launch_app() is registered here.  kill_app()
# removes it.  The atexit handler kills anything still alive when the test
# runner exits - whether due to normal completion, assertion failure,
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
# Real Codex launcher canaries legitimately run several minutes while workers
# complete and the restore UI is verified. Keep the orphan-process watchdog
# above those test-level timeouts so it only catches genuinely leaked apps.
PROCESS_MAX_AGE = int(os.environ.get("WIZARD_TEST_PROCESS_MAX_AGE", "600"))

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
    project_dir.mkdir(parents=True, exist_ok=True)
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


def create_real_codex_dialog_helper(project_dir: Path) -> Path:
    helper = project_dir / "append_dialog_line.py"
    helper.write_text(
        """
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--line-number", type=int, action="append")
    parser.add_argument("--line", action="append", required=True)
    parser.add_argument("--worker-id", default="")
    args = parser.parse_args()

    target = Path(args.file)
    lock = target.with_suffix(target.suffix + ".lock")
    deadline = time.time() + 30.0
    fd = None
    while time.time() < deadline:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            time.sleep(0.05)
    if fd is None:
        raise SystemExit(f"could not acquire lock: {lock}")
    try:
        existing = []
        if target.exists():
            existing = target.read_text(encoding="utf-8", errors="replace").splitlines()

        if args.line_number is not None:
            if len(args.line_number) != len(args.line):
                raise SystemExit("line-number mode requires one --line-number for each --line")
            for line_number, line in zip(args.line_number, args.line):
                index = line_number - 1
                if index < 0:
                    raise SystemExit("line-number must be positive")
                while len(existing) <= index:
                    existing.append("")
                if existing[index].strip() and existing[index].strip() != line:
                    raise SystemExit(f"line {line_number} already differs: {existing[index]!r}")
                existing[index] = line
        else:
            existing = [line.strip() for line in existing if line.strip()]
            for line in args.line:
                if line not in existing:
                    existing.append(line)

        target.write_text("\\n".join(existing) + "\\n", encoding="utf-8")
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except FileNotFoundError:
            pass
    print(f"FILE: {target.name}")
    print(f"COUNT: {len([line for line in existing if line.strip()])}")
    if args.worker_id:
        print(f"WORKER: {args.worker_id}")
    for index, line in enumerate(args.line):
        if args.line_number is not None:
            print(f"LINE-NUMBER: {args.line_number[index]}")
        print(f"LINE: {line}")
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
        if os.name == "nt":
            process_query_limited_information = 0x1000
            still_active = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return exit_code.value == still_active
            finally:
                kernel32.CloseHandle(handle)
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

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


def wrapper_console_prefix(parent_prefix: str, parent_pid: int) -> str:
    return f"{parent_prefix}_console_{parent_pid}"


def wait_for_active_instance_absence(predicate, timeout: float, message: str) -> None:
    deadline = time.time() + timeout
    last: list[dict] = []
    while time.time() < deadline:
        last = read_active_instances()
        if not any(predicate(entry) for entry in last):
            return
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f"{message}: last={last}")


def connect_hidden_console_runtime(parent_proc: subprocess.Popen,
                                   parent_prefix: str,
                                   message: str) -> AutomationClient:
    child_entry = wait_for_active_instance(
        lambda entry: entry.get("runtime_mode") == "console"
        and entry.get("wrapper_parent_pid") == parent_proc.pid
        and str(entry.get("automation_prefix", "")).startswith(f"{parent_prefix}_console"),
        PIPELINE_TIMEOUT,
        message,
    )
    runtime_client = AutomationClient(str(child_entry["automation_prefix"]))
    runtime_client.cmd_file = Path(child_entry["cmd_path"])
    runtime_client.resp_file = Path(child_entry["resp_path"])
    runtime_client.events_file = Path(child_entry["events_path"])
    runtime_client.seq = runtime_client._max_known_seq()
    runtime_client._resp_offset = (
        runtime_client.resp_file.stat().st_size
        if runtime_client.resp_file.exists()
        else 0
    )
    runtime_client._resp_partial = ""
    runtime_client._response_cache.clear()
    wait_for_wrapper_snapshot_ready(
        runtime_client,
        timeout=PIPELINE_TIMEOUT,
        message="hidden console runtime never became automation-responsive",
    )
    return runtime_client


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
        max_seq = int(time.time() * 1_000_000)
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

    def _next_seq(self) -> int:
        return max(self.seq + 1, int(time.time() * 1_000_000))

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
        deadline = time.time() + timeout
        self.cmd_file.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.cmd_file.with_name(f"{self.cmd_file.name}.lock")
        with lock_path.open("a+b") as lock_file:
            locked = False
            while time.time() < deadline:
                if msvcrt is None:
                    locked = True
                    break
                try:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    time.sleep(POLL_INTERVAL)
            if not locked:
                raise TimeoutError(f"automation command lock unavailable for {cmd} seq={self.seq}")
            try:
                self.seq = max(self._next_seq(), self._max_known_seq() + 1)
                payload = {"seq": self.seq, "cmd": cmd, **kwargs}
                while True:
                    tmp = self.cmd_file.with_name(
                        f"{self.cmd_file.stem}.{os.getpid()}.{self.seq}.tmp"
                    )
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
            finally:
                if msvcrt is not None:
                    try:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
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

    def ui_set_text(self, control: str, text: str, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("ui_set_text", timeout=timeout, control=control, text=text)

    def ui_click(self, control: str) -> dict:
        return self.send("ui_click", control=control)

    def ui_send_key(self, control: str, key: str, *, shift: bool = False, ctrl: bool = False, alt: bool = False) -> dict:
        return self.send("ui_send_key", control=control, key=key, shift=shift, ctrl=ctrl, alt=alt)

    def ui_select_combo(self, control: str, index: int, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("ui_select_combo", timeout=timeout, control=control, index=index)

    def ui_set_check(self, control: str, checked: bool) -> dict:
        return self.send("ui_set_check", control=control, checked=checked)

    def ui_select_tab(self, control: str, index: int, timeout: float = SHORT_TIMEOUT) -> dict:
        response = self.send("ui_select_tab", timeout=timeout, control=control, index=index)
        if response.get("status") == "ok":
            self._snapshot_rev = ""
            self._cached_snapshot = {}
        return response

    def ui_invoke(self, action: str) -> dict:
        return self.send("ui_invoke", action=action)

    def set_runtime_defaults(self, **kwargs) -> dict:
        return self.send("set_runtime_defaults", **kwargs)

    def select_agent(self, agent_id: str, switch_to_terminal: bool = True) -> dict:
        response = self.send("select_agent", agent_id=agent_id, switch_to_terminal=switch_to_terminal)
        if response.get("status") == "ok":
            self._snapshot_rev = ""
            self._cached_snapshot = {}
        return response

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

    def request_project_trust(self, cwd: str, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("request_project_trust", timeout=timeout, cwd=cwd)

    def restore_session(self, path: str) -> dict:
        return self.send("restore_session", path=path)

    def wait_for(self, predicate, timeout: float, message: str):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                last = self.snapshot()
            except TimeoutError:
                # App may be temporarily overloaded - retry rather than abort.
                time.sleep(POLL_INTERVAL)
                continue
            if predicate(last):
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"{message}: last={last}")

    def wait_for_summary(self, text: str, timeout: float = PIPELINE_TIMEOUT) -> str:
        deadline = time.time() + timeout
        last = ""
        last_snapshot_summary = ""
        while time.time() < deadline:
            try:
                last = self.control_text("summary")
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            if text in last:
                return last
            try:
                snap = self.snapshot(timeout=SHORT_TIMEOUT)
                result_summary = snap.get("result_summary") if isinstance(snap, dict) else {}
                candidates = [
                    snap.get("summary", "") if isinstance(snap, dict) else "",
                    snap.get("summary_text", "") if isinstance(snap, dict) else "",
                    result_summary.get("short_text", "") if isinstance(result_summary, dict) else "",
                ]
                last_snapshot_summary = "\n".join(candidate for candidate in candidates if candidate)
                if text in last_snapshot_summary:
                    return last_snapshot_summary
            except TimeoutError:
                pass
            time.sleep(POLL_INTERVAL)
        snap = self.snapshot()
        raise TimeoutError(
            f"summary never contained {text!r}: {last[:400]}\n"
            f"Snapshot summary: {last_snapshot_summary[:400]}\n"
            f"Full snap: {json.dumps(snap, indent=2)}"
        )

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


def wizard_pwsh_has_managed_terminal_features_for_tests(path_text: str) -> bool:
    try:
        module_script = (
            Path(path_text).expanduser().resolve().parent
            / "Modules"
            / "Microsoft.PowerShell.Wizard"
            / "Start-WizardManagedTerminal.ps1"
        )
    except (OSError, ValueError):
        return False
    if not module_script.is_file():
        return False
    try:
        text = module_script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return (
        "WtTabColor" in text
        and "PSModuleAnalysisCachePath" in text
        and "--tabColor" in text
        and "CommandScript" in text
        and "teamapp" in text
        and "ShellPid" in text
    )


def wizard_pwsh_exe_for_tests(powershell_root: Path | None = None) -> str:
    explicit = os.environ.get("WIZARD_PWSH_EXE", "").strip()
    if explicit:
        return explicit
    root = powershell_root or (ROOT.parent / "PowerShell")
    for candidate in (
        root
        / "src"
        / "powershell-win-core"
        / "bin"
        / "Release"
        / "net11.0"
        / "win7-x64"
        / "publish"
        / "pwsh.exe",
        root
        / "src"
        / "powershell-win-core"
        / "bin"
        / "Debug"
        / "net11.0"
        / "win7-x64"
        / "publish"
        / "pwsh.exe",
        root / "bin" / "pwsh.exe",
    ):
        if candidate.exists() and wizard_pwsh_has_managed_terminal_features_for_tests(str(candidate)):
            return str(candidate)
    return ""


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
    env["WIZARD_USE_MANAGED_TERMINAL_CMDLET"] = "1"
    env.setdefault("PSModuleAnalysisCachePath", str(run_dir / "ps_module_analysis_cache.dat"))
    if not env.get("WIZARD_PWSH_EXE", "").strip():
        wizard_pwsh_exe = wizard_pwsh_exe_for_tests()
        if wizard_pwsh_exe:
            env["WIZARD_PWSH_EXE"] = wizard_pwsh_exe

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
