#!/usr/bin/env python3
"""CLI-level capture coverage for DAB using a disposable Windows window."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import ctypes
import ctypes.wintypes
from pathlib import Path

import pytest

PIL_IMAGE = pytest.importorskip("PIL.Image")
from PIL import Image


ROOT = Path(__file__).resolve().parents[2]
DAB_PATH = ROOT / "src" / "automation" / "python" / "dab.py"


def run_dab(*args: object) -> dict:
    completed = subprocess.run(
        [sys.executable, str(DAB_PATH), *(str(arg) for arg in args)],
        cwd=str(ROOT),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=True,
    )
    return json.loads(completed.stdout)


def wait_for_window(title: str, timeout_s: float = 10.0) -> int | None:
    deadline = time.time() + timeout_s
    pattern = re.escape(title)
    while time.time() < deadline:
        result = run_dab("find_window", pattern)
        matches = result.get("matches") or []
        if matches:
            return int(matches[0]["hwnd"])
        time.sleep(0.2)
    return None


def start_disposable_window(title: str) -> subprocess.Popen:
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if not powershell:
        pytest.skip("PowerShell is required for the disposable capture window")

    command = f"$Host.UI.RawUI.WindowTitle='{title}'; Start-Sleep -Seconds 120"
    creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    return subprocess.Popen(
        [powershell, "-NoProfile", "-Command", command],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
    )


def stop_process(proc: subprocess.Popen):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)


def move_window(hwnd: int, x: int, y: int, width: int, height: int):
    user32 = ctypes.windll.user32
    user32.MoveWindow.argtypes = [
        ctypes.wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.wintypes.BOOL,
    ]
    user32.MoveWindow.restype = ctypes.wintypes.BOOL
    assert user32.MoveWindow(int(hwnd), int(x), int(y), int(width), int(height), True)


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="DAB capture is Windows-only")
def test_dab_cli_prepare_window_then_screenshot_capture(tmp_path: Path):
    title = f"DAB Capture Canary {uuid.uuid4().hex}"
    proc = start_disposable_window(title)
    try:
        hwnd = wait_for_window(title)
        if hwnd is None:
            pytest.skip("Disposable GUI console window was not discoverable")

        prepared = run_dab("prepare_window", hwnd, 80, 80, 640, 480, 0)
        assert prepared["status"] == "ok"
        assert prepared["after"]["is_offscreen"] is False

        screenshot_path = tmp_path / "capture.png"
        captured = run_dab("screenshot", hwnd, screenshot_path)
        assert captured["status"] == "ok"
        assert screenshot_path.exists()

        with Image.open(screenshot_path) as image:
            assert image.size[0] >= 200
            assert image.size[1] >= 100
    finally:
        stop_process(proc)


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="DAB capture is Windows-only")
def test_dab_prepare_window_handles_minimized_unfocused_and_offscreen():
    primary_title = f"DAB State Canary {uuid.uuid4().hex}"
    other_title = f"DAB Focus Canary {uuid.uuid4().hex}"
    primary = start_disposable_window(primary_title)
    other = start_disposable_window(other_title)
    try:
        hwnd = wait_for_window(primary_title)
        other_hwnd = wait_for_window(other_title)
        if hwnd is None or other_hwnd is None:
            pytest.skip("Disposable GUI console windows were not discoverable")

        run_dab("focus", other_hwnd)
        focused = run_dab("prepare_window", hwnd, 80, 80, 640, 480, 1)
        assert focused["status"] == "ok"
        assert focused["after"]["is_offscreen"] is False
        assert focused["after"]["is_foreground"] is True

        minimized = run_dab("minimize", hwnd)
        assert minimized["status"] == "ok"
        before_restore = run_dab("get_window_rect", hwnd)
        assert before_restore["status"] == "ok"
        assert before_restore["is_minimized"] is True
        restored = run_dab("prepare_window", hwnd, 80, 80, 640, 480, 0)
        assert restored["status"] == "ok"
        assert restored["after"]["is_minimized"] is False
        assert restored["after"]["is_offscreen"] is False

        move_window(hwnd, -32000, -32000, 240, 140)
        before_move = run_dab("get_window_rect", hwnd)
        assert before_move["status"] == "ok"
        assert before_move["is_offscreen"] is True
        moved = run_dab("prepare_window", hwnd, 90, 90, 640, 480, 0)
        assert moved["status"] == "ok"
        assert moved["moved"] is True
        assert moved["after"]["is_offscreen"] is False
    finally:
        stop_process(primary)
        stop_process(other)
