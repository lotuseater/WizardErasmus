#!/usr/bin/env python3
"""
DAB smoke test for the Wizard Erasmus automation panel.

This test is intentionally UI-focused:
- opens the automation panel via the VS Code command palette
- verifies the large automation buttons via OCR
- presses the seeded hotkey to create a safe demo team without launching real agents
- verifies the demo team appears both in the DB snapshot and in OCR

Usage:
    python test_automation_panel_dab.py [--keep]
"""

import os
import sqlite3
import sys
import time

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
if WIZARD_DIR not in sys.path:
    sys.path.insert(0, WIZARD_DIR)

import wizard_db
from wizard_mcp_server import dab_focus, dab_ocr, dab_screenshot, dab_send_keys, dab_find_window, vscode_command_palette


def cleanup_demo_teams(db_path: str = None):
    """Remove automation-demo teams and their related rows."""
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


def main():
    keep = "--keep" in sys.argv[1:]
    cleanup_demo_teams()

    print("=== Wizard Automation Panel DAB Smoke Test ===")
    window_result = dab_find_window({"title_regex": "Visual Studio Code"})
    windows = window_result.get("windows") or window_result.get("matches") or []
    if not windows:
        print("FAIL: Could not find a VS Code window.")
        return 1

    hwnd = windows[0]["hwnd"]
    print(f"VS Code hwnd: {hwnd}")
    dab_focus({"hwnd": hwnd})
    time.sleep(0.5)

    command_result = vscode_command_palette({
        "hwnd": hwnd,
        "command": "Wizard: Open Automation Panel",
    })
    print(f"Open panel: {command_result}")
    time.sleep(1.5)

    before = dab_ocr({"hwnd": hwnd})
    before_text = (before.get("text") or "").lower()
    dab_screenshot({"hwnd": hwnd, "path": os.path.join(os.getcwd(), "screenshot_automation_panel_before.png")})

    checks = {
        "automation panel": "panel heading",
        "seed demo team": "seed button",
        "create real team": "real team form",
    }
    for needle, label in checks.items():
        print(f"{'PASS' if needle in before_text else 'WARN'}: {label}")

    print("Sending hotkey '1' to seed the demo team...")
    dab_send_keys({"hwnd": hwnd, "keys": "1"})
    time.sleep(2.0)

    after = dab_ocr({"hwnd": hwnd})
    after_text = (after.get("text") or "").lower()
    dab_screenshot({"hwnd": hwnd, "path": os.path.join(os.getcwd(), "screenshot_automation_panel_after.png")})

    snapshot = wizard_db.get_extension_snapshot()
    demo_visible_in_db = any(team.get("name") == "automation-demo" for team in snapshot.get("teams", []))
    demo_visible_in_ocr = "automation-demo" in after_text or "seeded demo team" in after_text

    print(f"DB check: {'PASS' if demo_visible_in_db else 'FAIL'}")
    print(f"OCR check: {'PASS' if demo_visible_in_ocr else 'FAIL'}")

    if not keep:
        cleanup_demo_teams()

    if demo_visible_in_db and demo_visible_in_ocr:
        print("PASS: Automation panel responded and rendered the seeded team.")
        return 0

    print("FAIL: Automation panel smoke test did not fully verify the seeded team.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
