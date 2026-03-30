#!/usr/bin/env python3
"""
DAB smoke test for the docked Wizard Erasmus automation view.

This test launches a dedicated Extension Development Host with isolated user data,
reveals the docked automation view, optionally enables hint mode if OCR is weak,
clicks or hotkeys the seeded demo flow, and verifies the result in both OCR and
the temporary test database.

Usage:
    python test_automation_panel_dab.py [--keep]
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import json
from typing import Any

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(WIZARD_DIR))
EXTENSION_DIR = os.path.join(REPO_ROOT, "extensions", "vscode-wizard-erasmus")
if WIZARD_DIR not in sys.path:
    sys.path.insert(0, WIZARD_DIR)

import wizard_db
from wizard_mcp_server import (
    dab_abs_click,
    dab_capture_burst,
    dab_click,
    dab_find_window,
    dab_focus,
    dab_ocr,
    dab_ocr_click,
    dab_scroll,
    dab_screen_map,
    dab_screenshot,
    dab_send_keys,
    dab_verify_target,
    vscode_command_palette,
)

WIZARD_ACTIVITY_ICON = {"x": 26, "y": 338}
FOCUS_NUDGE_POINT = {"x": 900, "y": 24}
OPEN_AUTOMATION_HOTKEY = "^%+w"
SEED_DEMO_HOTKEY = "^%+s"
REFRESH_HOTKEY = "^%+r"
TOGGLE_HINTS_HOTKEY = "^%+h"


def plugin_settings() -> dict[str, Any]:
    return {
        "wizard-erasmus.pythonPath": "python",
        "wizard-erasmus.projectRoot": REPO_ROOT,
        "wizard-erasmus.claude.enabled": False,
        "wizard-erasmus.refreshIntervalSeconds": 5,
        "wizard-erasmus.team.autoLaunchWorkersOnCreate": True,
        "wizard-erasmus.team.notifyFenrusOnBootstrap": True,
        "wizard-erasmus.team.workerLaunchCommand": "claude",
        "wizard-erasmus.fenrus.enabled": True,
        "wizard-erasmus.fenrus.autoProvisionOnTeamCreate": True,
        "wizard-erasmus.fenrus.launchCommand": "codex",
        "wizard-erasmus.automation.hintsVisible": True,
        "workbench.startupEditor": "none",
        "workbench.activityBar.visible": True,
        "workbench.sideBar.location": "left",
        "workbench.statusBar.visible": True,
        "workbench.editor.showTabs": True,
        "window.commandCenter": False,
    }


def write_settings(user_data_dir: str) -> None:
    settings_dir = os.path.join(user_data_dir, "User")
    os.makedirs(settings_dir, exist_ok=True)
    settings_path = os.path.join(settings_dir, "settings.json")
    with open(settings_path, "w", encoding="utf-8") as handle:
        json.dump(plugin_settings(), handle, indent=2)


def cleanup_demo_teams(db_path: str) -> None:
    """Remove automation-demo teams and their related rows."""
    wizard_db.init_db(db_path)
    with wizard_db.get_db(db_path) as conn:
        team_rows = conn.execute(
            "SELECT id FROM agent_teams WHERE name = 'automation-demo'"
        ).fetchall()
        for row in team_rows:
            team_id = row["id"]
            conn.execute("DELETE FROM team_context WHERE team_id = ?", (team_id,))
            conn.execute("DELETE FROM team_members WHERE team_id = ?", (team_id,))
            conn.execute("DELETE FROM team_beliefs WHERE team_id = ?", (team_id,))
            conn.execute("DELETE FROM team_dependencies WHERE team_id = ?", (team_id,))
            conn.execute("DELETE FROM team_events WHERE team_id = ?", (team_id,))
            conn.execute("DELETE FROM agent_teams WHERE id = ?", (team_id,))


def code_cli() -> str | None:
    return shutil.which("code.cmd") or shutil.which("code")


def current_window_hwnds(title_regex: str) -> set[int]:
    result = dab_find_window({"title_regex": title_regex})
    windows = result.get("windows") or result.get("matches") or []
    return {
        int(window.get("hwnd") or 0)
        for window in windows
        if int(window.get("hwnd") or 0) > 0
    }


def wait_for_window(title_regex: str, timeout_s: float = 45.0, existing_hwnds: set[int] | None = None) -> dict[str, Any] | None:
    deadline = time.time() + timeout_s
    best_match = None
    existing_hwnds = existing_hwnds or set()
    while time.time() < deadline:
        result = dab_find_window({"title_regex": title_regex})
        windows = result.get("windows") or result.get("matches") or []
        for window in windows:
            title = window.get("title", "")
            hwnd = int(window.get("hwnd") or 0)
            if hwnd in existing_hwnds:
                continue
            if "Extension Development Host" in title:
                return window
            if best_match is None:
                best_match = window
        time.sleep(1.0)
    return best_match


def ocr_text(hwnd: int) -> str:
    result = dab_ocr({"hwnd": hwnd})
    return (result.get("text") or "").lower()


def require_safe_target(hwnd: int, *, output_dir: str, x: int | None = None, y: int | None = None) -> dict[str, Any]:
    args: dict[str, Any] = {"hwnd": hwnd}
    if x is not None or y is not None:
        if x is None or y is None:
            raise RuntimeError("require_safe_target needs both x and y for a click target")
        args["x"] = x
        args["y"] = y
    last_verify: dict[str, Any] | None = None
    for _ in range(5):
        dab_focus({"hwnd": hwnd})
        time.sleep(0.35)
        verify = dab_verify_target(args)
        last_verify = verify
        dab_screen_map({"hwnd": hwnd, "output_dir": output_dir})
        if verify.get("status") != "ok":
            time.sleep(0.35)
            continue
        if x is None and verify.get("safe_to_type", False):
            return verify
        if x is not None and verify.get("safe_to_click", False):
            return verify
        rect = (verify.get("target") or {}).get("rect") or {}
        if rect:
            dab_abs_click({
                "x": int(rect.get("left", 0)) + FOCUS_NUDGE_POINT["x"],
                "y": int(rect.get("top", 0)) + FOCUS_NUDGE_POINT["y"],
            })
        time.sleep(0.35)

    if last_verify and last_verify.get("status") != "ok":
        raise RuntimeError(f"Target verification failed: {last_verify}")
    if x is None:
        raise RuntimeError(f"Window is not safe for typing: {last_verify}")
    raise RuntimeError(f"Point is not safe for clicking: {last_verify}")


def launch_dev_host(base_dir: str) -> tuple[subprocess.Popen[Any], str, str, str]:
    code = code_cli()
    if not code:
        raise RuntimeError("VS Code CLI (code.cmd or code) is not available on PATH.")

    workspace_name = f"wizard-automation-smoke-{int(time.time())}"
    workspace_dir = os.path.join(base_dir, workspace_name)
    user_data_dir = os.path.join(base_dir, "user-data")
    extensions_dir = os.path.join(base_dir, "extensions")
    os.makedirs(workspace_dir, exist_ok=True)
    os.makedirs(user_data_dir, exist_ok=True)
    os.makedirs(extensions_dir, exist_ok=True)
    write_settings(user_data_dir)
    with open(os.path.join(workspace_dir, "README.md"), "w", encoding="utf-8") as handle:
        handle.write("# Wizard automation smoke workspace\n")

    db_path = os.path.join(base_dir, "wizard-automation-smoke.db")
    wizard_db.init_db(db_path)
    cleanup_demo_teams(db_path)
    env = os.environ.copy()
    env["WIZARD_DB"] = db_path
    env["WIZARD_ERASMUS_ROOT"] = REPO_ROOT

    process = subprocess.Popen(
        [
            code,
            "--new-window",
            "--disable-workspace-trust",
            "--skip-add-to-recently-opened",
            "--user-data-dir",
            user_data_dir,
            "--extensions-dir",
            extensions_dir,
            "--extensionDevelopmentPath",
            EXTENSION_DIR,
            workspace_dir,
        ],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return process, workspace_name, workspace_dir, db_path


def ensure_automation_view(hwnd: int, output_dir: str) -> str:
    dab_focus({"hwnd": hwnd})
    time.sleep(0.5)
    require_safe_target(hwnd, output_dir=output_dir)
    hotkey_result = dab_send_keys({"hwnd": hwnd, "keys": OPEN_AUTOMATION_HOTKEY})
    print(f"Open automation hotkey: {hotkey_result}")
    time.sleep(2.0)

    text = ocr_text(hwnd)
    if "wizard erasmus automation" in text and "seed demo team" in text:
        return text

    print("Open command did not reveal the Wizard sidebar; trying the status bar entry.")
    status_result = dab_ocr_click({"hwnd": hwnd, "text": "Wizard Automation"})
    print(f"Status bar OCR click: {status_result}")
    time.sleep(2.0)
    text = ocr_text(hwnd)
    if "wizard erasmus automation" in text and "seed demo team" in text:
        return text

    print("Status bar fallback did not reveal the Wizard sidebar; clicking the activity icon.")
    require_safe_target(hwnd, output_dir=output_dir, x=WIZARD_ACTIVITY_ICON["x"], y=WIZARD_ACTIVITY_ICON["y"])
    dab_click({"hwnd": hwnd, **WIZARD_ACTIVITY_ICON})
    time.sleep(1.2)
    text = ocr_text(hwnd)
    if "wizard erasmus automation" in text and "seed demo team" in text:
        return text
    require_safe_target(hwnd, output_dir=output_dir)
    hotkey_result = dab_send_keys({"hwnd": hwnd, "keys": OPEN_AUTOMATION_HOTKEY})
    print(f"Retry automation hotkey: {hotkey_result}")
    time.sleep(1.5)
    text = ocr_text(hwnd)
    if "wizard erasmus automation" in text and "seed demo team" in text:
        return text
    require_safe_target(hwnd, output_dir=output_dir)
    command_result = vscode_command_palette({
        "hwnd": hwnd,
        "command": "Wizard: Open Automation Panel",
    })
    print(f"Retry open automation view: {command_result}")
    time.sleep(1.5)
    text = ocr_text(hwnd)
    if "wizard erasmus automation" in text and "seed demo team" in text:
        return text

    print("OCR was weak; enabling automation hints.")
    toggle_result = dab_send_keys({"hwnd": hwnd, "keys": TOGGLE_HINTS_HOTKEY})
    print(f"Toggle hints: {toggle_result}")
    time.sleep(1.5)
    return ocr_text(hwnd)


def trigger_seed(hwnd: int, output_dir: str) -> None:
    dab_screen_map({"hwnd": hwnd, "output_dir": output_dir})
    require_safe_target(hwnd, output_dir=output_dir)
    command_result = vscode_command_palette({
        "hwnd": hwnd,
        "command": "Wizard: Seed Demo Team",
    })
    print(f"Seed command: {command_result}")
    time.sleep(2.0)
    text = ocr_text(hwnd)
    if "automation-demo" in text or "seeded demo team" in text or "1 active teams" in text:
        return
    hotkey_result = dab_send_keys({"hwnd": hwnd, "keys": SEED_DEMO_HOTKEY})
    print(f"Seed hotkey: {hotkey_result}")
    time.sleep(2.0)
    text = ocr_text(hwnd)
    if "automation-demo" in text or "seeded demo team" in text or "1 active teams" in text:
        return
    click_result = dab_ocr_click({"hwnd": hwnd, "text": "Seed Demo Team"})
    print(f"OCR click: {click_result}")
    status = click_result.get("status")
    if status == "ok":
        time.sleep(2.5)
        return

    print("Seed command, hotkey, and OCR click did not confirm. Falling back to hotkey 1.")
    dab_focus({"hwnd": hwnd})
    time.sleep(0.3)
    require_safe_target(hwnd, output_dir=output_dir)
    dab_send_keys({"hwnd": hwnd, "keys": "1"})
    time.sleep(2.5)


def reveal_seed_result(hwnd: int) -> str:
    text = ocr_text(hwnd)
    if "automation-demo" in text or "seeded demo team" in text or "1 active teams" in text:
        return text

    dab_focus({"hwnd": hwnd})
    time.sleep(0.3)
    dab_scroll({"hwnd": hwnd, "x": 180, "y": 720, "amount": -8})
    time.sleep(1.0)
    text = ocr_text(hwnd)
    if "automation-demo" in text or "seeded demo team" in text or "1 active teams" in text:
        return text

    dab_scroll({"hwnd": hwnd, "x": 180, "y": 720, "amount": -8})
    time.sleep(1.0)
    return ocr_text(hwnd)


def main() -> int:
    keep = "--keep" in sys.argv[1:]
    temp_root = tempfile.mkdtemp(prefix="wizard-automation-smoke-")
    process: subprocess.Popen[Any] | None = None
    hwnd: int | None = None
    db_path = os.path.join(temp_root, "wizard-automation-smoke.db")
    capture_dir = os.path.join(temp_root, "dab-captures")
    os.makedirs(capture_dir, exist_ok=True)
    previous_capture_dir = os.environ.get("WIZARD_DAB_CAPTURE_DIR")
    os.environ["WIZARD_DAB_CAPTURE_DIR"] = capture_dir

    try:
        print("=== Wizard Docked Automation DAB Smoke Test ===")
        existing_hwnds = current_window_hwnds("Extension Development Host")
        process, workspace_name, workspace_dir, db_path = launch_dev_host(temp_root)

        print(f"Workspace: {workspace_dir}")
        print("Waiting for dedicated Extension Development Host window...")
        window = wait_for_window(workspace_name, timeout_s=60.0, existing_hwnds=existing_hwnds)
        if not window:
            print("FAIL: Could not find the Extension Development Host window.")
            return 1

        hwnd = int(window["hwnd"])
        print(f"Extension Development Host hwnd: {hwnd}")
        before_text = ensure_automation_view(hwnd, capture_dir)
        dab_screenshot({"hwnd": hwnd, "path": os.path.join(REPO_ROOT, "screenshot_automation_panel_before.png")})

        checks = {
            "wizard erasmus automation": "automation heading",
            "seed demo team": "seed button",
            "create real team": "real team form",
        }
        for needle, label in checks.items():
            print(f"{'PASS' if needle in before_text else 'WARN'}: {label}")

        trigger_seed(hwnd, capture_dir)

        snapshot = wizard_db.get_extension_snapshot(db_path)
        demo_visible_in_db = any(team.get("name") == "automation-demo" for team in snapshot.get("teams", []))
        after_text = reveal_seed_result(hwnd)
        if demo_visible_in_db and not (
            "automation-demo" in after_text
            or "seeded demo team" in after_text
            or "1 active teams" in after_text
        ):
            refresh_result = dab_send_keys({"hwnd": hwnd, "keys": REFRESH_HOTKEY})
            print(f"Refresh after DB seed: {refresh_result}")
            time.sleep(1.5)
            after_text = reveal_seed_result(hwnd)

        dab_screenshot({"hwnd": hwnd, "path": os.path.join(REPO_ROOT, "screenshot_automation_panel_after.png")})
        demo_visible_in_ocr = (
            "automation-demo" in after_text
            or "seeded demo team" in after_text
            or "1 active teams" in after_text
        )

        print(f"DB check: {'PASS' if demo_visible_in_db else 'FAIL'}")
        print(f"OCR check: {'PASS' if demo_visible_in_ocr else 'FAIL'}")

        if demo_visible_in_db and demo_visible_in_ocr:
            print("PASS: Docked automation view responded and rendered the seeded team.")
            return 0

        dab_capture_burst({"hwnd": hwnd, "output_dir": capture_dir, "fps": 2, "duration_s": 2})
        print("FAIL: Docked automation smoke test did not fully verify the seeded team.")
        return 1
    finally:
        if previous_capture_dir is None:
            os.environ.pop("WIZARD_DAB_CAPTURE_DIR", None)
        else:
            os.environ["WIZARD_DAB_CAPTURE_DIR"] = previous_capture_dir
        if not keep:
            try:
                cleanup_demo_teams(db_path)
            except Exception:
                pass
        if process:
            try:
                process.terminate()
            except Exception:
                pass
        if not keep:
            shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
