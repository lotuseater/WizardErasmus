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
from typing import Any

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(WIZARD_DIR))
EXTENSION_DIR = os.path.join(REPO_ROOT, "extensions", "vscode-wizard-erasmus")
if WIZARD_DIR not in sys.path:
    sys.path.insert(0, WIZARD_DIR)

import wizard_db
from wizard_mcp_server import (
    dab_find_window,
    dab_focus,
    dab_ocr,
    dab_ocr_click,
    dab_scroll,
    dab_screenshot,
    dab_send_keys,
    vscode_close_window,
    vscode_command_palette,
)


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


def wait_for_window(title_regex: str, timeout_s: float = 45.0) -> dict[str, Any] | None:
    deadline = time.time() + timeout_s
    best_match = None
    while time.time() < deadline:
        result = dab_find_window({"title_regex": title_regex})
        windows = result.get("windows") or result.get("matches") or []
        for window in windows:
            title = window.get("title", "")
            if "Extension Development Host" in title:
                return window
            if best_match is None:
                best_match = window
        time.sleep(1.0)
    return best_match


def ocr_text(hwnd: int) -> str:
    result = dab_ocr({"hwnd": hwnd})
    return (result.get("text") or "").lower()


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


def ensure_automation_view(hwnd: int) -> str:
    dab_focus({"hwnd": hwnd})
    time.sleep(0.5)
    command_result = vscode_command_palette({
        "hwnd": hwnd,
        "command": "Wizard: Open Automation Panel",
    })
    print(f"Open automation view: {command_result}")
    time.sleep(2.0)

    text = ocr_text(hwnd)
    if "wizard erasmus automation" in text and "seed demo team" in text:
        return text

    print("OCR was weak; enabling automation hints.")
    toggle_result = vscode_command_palette({
        "hwnd": hwnd,
        "command": "Wizard: Toggle Automation Hints",
    })
    print(f"Toggle hints: {toggle_result}")
    time.sleep(1.5)
    return ocr_text(hwnd)


def trigger_seed(hwnd: int) -> None:
    click_result = dab_ocr_click({"hwnd": hwnd, "text": "Seed Demo Team"})
    print(f"OCR click: {click_result}")
    status = click_result.get("status")
    if status == "ok":
        time.sleep(2.5)
        return

    print("OCR click did not confirm the button. Falling back to hotkey 1.")
    dab_focus({"hwnd": hwnd})
    time.sleep(0.3)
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

    try:
        print("=== Wizard Docked Automation DAB Smoke Test ===")
        process, workspace_name, workspace_dir, db_path = launch_dev_host(temp_root)

        print(f"Workspace: {workspace_dir}")
        print("Waiting for dedicated Extension Development Host window...")
        window = wait_for_window(workspace_name, timeout_s=60.0)
        if not window:
            print("FAIL: Could not find the Extension Development Host window.")
            return 1

        hwnd = int(window["hwnd"])
        print(f"Extension Development Host hwnd: {hwnd}")
        before_text = ensure_automation_view(hwnd)
        dab_screenshot({"hwnd": hwnd, "path": os.path.join(REPO_ROOT, "screenshot_automation_panel_before.png")})

        checks = {
            "wizard erasmus automation": "automation heading",
            "seed demo team": "seed button",
            "create real team": "real team form",
        }
        for needle, label in checks.items():
            print(f"{'PASS' if needle in before_text else 'WARN'}: {label}")

        trigger_seed(hwnd)

        snapshot = wizard_db.get_extension_snapshot(db_path)
        demo_visible_in_db = any(team.get("name") == "automation-demo" for team in snapshot.get("teams", []))
        after_text = reveal_seed_result(hwnd)
        if demo_visible_in_db and not (
            "automation-demo" in after_text
            or "seeded demo team" in after_text
            or "1 active teams" in after_text
        ):
            refresh_result = vscode_command_palette({
                "hwnd": hwnd,
                "command": "Wizard: Refresh",
            })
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

        print("FAIL: Docked automation smoke test did not fully verify the seeded team.")
        return 1
    finally:
        if not keep:
            try:
                cleanup_demo_teams(db_path)
            except Exception:
                pass
        if hwnd:
            try:
                vscode_close_window({"hwnd": hwnd})
                time.sleep(1.0)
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
