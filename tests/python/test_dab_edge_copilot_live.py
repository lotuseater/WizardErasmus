#!/usr/bin/env python3
"""Live Edge/Copilot smoke coverage for DAB capture and window handling.

These tests are opt-in because they open Microsoft Edge and hit Copilot's live
site. They still avoid account assumptions: if Microsoft shows sign-in or a
human-check instead of the prompt box, the visible test preserves capture proof
and skips the prompt-typing assertion rather than pretending the prompt exists.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
DAB_PATH = ROOT / "src" / "automation" / "python" / "dab.py"
COPILOT_URL = "https://copilot.microsoft.com/"


pytestmark = [
    pytest.mark.skipif(not sys.platform.startswith("win"), reason="Edge/DAB live tests are Windows-only"),
    pytest.mark.skipif(
        os.environ.get("WIZARD_DAB_LIVE_COPILOT") != "1",
        reason="set WIZARD_DAB_LIVE_COPILOT=1 to run live Edge/Copilot DAB tests",
    ),
]


def run_dab(*args: object, timeout: int = 30) -> dict:
    completed = subprocess.run(
        [sys.executable, str(DAB_PATH), *(str(arg) for arg in args)],
        cwd=str(ROOT),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        check=True,
    )
    return json.loads(completed.stdout)


def resolve_edge() -> str:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    pytest.skip("Microsoft Edge was not found in standard locations")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_cdp(port: int, timeout_s: float = 30.0) -> list[dict]:
    deadline = time.time() + timeout_s
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as response:
                return json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            last_error = exc
            time.sleep(0.4)
    raise AssertionError(f"Edge CDP port {port} did not respond: {last_error}")


def kill_tree(pid: int):
    subprocess.run(
        ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
        check=False,
    )


def edge_descendant_pids(root_pid: int) -> set[int]:
    script = f"""
$root = {int(root_pid)}
$all = Get-CimInstance Win32_Process -Filter "name = 'msedge.exe'" |
    Select-Object ProcessId,ParentProcessId
$ids = New-Object System.Collections.Generic.List[int]
$ids.Add($root)
$changed = $true
while ($changed) {{
    $changed = $false
    foreach ($p in $all) {{
        if ($ids.Contains([int]$p.ParentProcessId) -and -not $ids.Contains([int]$p.ProcessId)) {{
            $ids.Add([int]$p.ProcessId)
            $changed = $true
        }}
    }}
}}
$ids | ConvertTo-Json
"""
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", script],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=15,
        check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        return {int(root_pid)}
    payload = json.loads(completed.stdout)
    if isinstance(payload, int):
        return {payload}
    return {int(item) for item in payload}


def top_level_windows_for_pids(pids: set[int]) -> list[dict]:
    user32 = ctypes.windll.user32
    windows: list[dict] = []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

    def callback(hwnd, _):
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) not in pids:
            return True
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
        windows.append({"hwnd": int(hwnd), "pid": int(pid.value), "title": title})
        return True

    user32.EnumWindows(enum_proc_type(callback), 0)
    return windows


def launch_edge(mode: str, profile_dir: Path, port: int) -> subprocess.Popen:
    args = [
        resolve_edge(),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if mode == "headless":
        args.extend(["--headless=new", "--disable-gpu", "--window-size=1280,800"])
    else:
        args.extend(["--new-window", "--window-position=80,80", "--window-size=1280,900"])
    args.append(COPILOT_URL)
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_edge_headless_copilot_launch_reaches_cdp_without_visible_window(tmp_path: Path):
    port = free_port()
    profile = tmp_path / "edge-headless-profile"
    proc = launch_edge("headless", profile, port)
    try:
        tabs = wait_for_cdp(port)
        assert any("copilot.microsoft.com" in (tab.get("url") or "") for tab in tabs)
        time.sleep(1.0)
        assert top_level_windows_for_pids(edge_descendant_pids(proc.pid)) == []
    finally:
        kill_tree(proc.pid)


def test_edge_visible_copilot_capture_and_prompt_when_available(tmp_path: Path):
    port = free_port()
    profile = tmp_path / "edge-visible-profile"
    proc = launch_edge("visible", profile, port)
    try:
        tabs = wait_for_cdp(port)
        assert any("copilot.microsoft.com" in (tab.get("url") or "") for tab in tabs)

        hwnd = None
        deadline = time.time() + 20
        while time.time() < deadline and hwnd is None:
            windows = top_level_windows_for_pids(edge_descendant_pids(proc.pid))
            if windows:
                hwnd = windows[0]["hwnd"]
                break
            time.sleep(0.3)
        if hwnd is None:
            pytest.skip("Visible Edge process did not expose a top-level window")

        prepared = run_dab("prepare_window", hwnd, 80, 80, 1280, 900, 1)
        assert prepared["status"] == "ok"
        assert prepared["after"]["is_offscreen"] is False

        before_png = tmp_path / "copilot-before.png"
        before = run_dab("screenshot", hwnd, before_png)
        assert before["status"] == "ok"
        assert before_png.exists()

        width, height = before["size"]
        roi = f"0,{int(height * 0.35)},{width},{int(height * 0.62)}"
        located = run_dab("locate_visual", before_png, "input", 5, roi)
        assert located["status"] == "ok"
        candidates = located.get("candidates") or []
        if not candidates:
            pytest.skip(f"Copilot prompt input was not visually available; capture saved at {before_png}")

        target = max(candidates, key=lambda item: item["center"]["y"])
        clicked = run_dab("click", hwnd, target["center"]["x"], target["center"]["y"])
        assert clicked["status"] == "ok"
        typed = run_dab("type_text", hwnd, "Проаналізуйте")
        assert typed["status"] == "ok"

        after_png = tmp_path / "copilot-after-prompt.png"
        after = run_dab("screenshot", hwnd, after_png)
        assert after["status"] == "ok"
        assert after_png.exists()
    finally:
        kill_tree(proc.pid)
