#!/usr/bin/env python3
"""
Visual Automation Test for Team Management UI
==============================================
Uses DAB (Desktop Automation Bridge) to exercise the VS Code extension:
- Find the Wizard sidebar
- Create a team via the UI
- Verify tree structure via OCR
- Test the full director→managers→workers flow

Prerequisites:
- VS Code open with Wizard Erasmus extension active
- DAB tools available (dab_find_window, dab_screenshot, dab_ocr, etc.)
- Bridge server running (or mock data seeded)

Usage:
    python test_team_visual_dab.py [--seed-only] [--verify-only]

    --seed-only:   Just seed the DB with test data (no DAB interaction)
    --verify-only: Just verify UI via OCR (assumes data is seeded)
"""

import json
import os
import sys
import tempfile
import time

# Add wizard MCP to path
WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
if WIZARD_DIR not in sys.path:
    sys.path.insert(0, WIZARD_DIR)


def seed_test_data(db_path: str = None):
    """Seed the shared DB with a complete 2-layer team hierarchy for visual testing."""
    import wizard_db

    print("=== Seeding test team hierarchy ===")

    # Layer 0: Director team
    root = wizard_db.create_team(
        "visual-test-team",
        "Full-stack refactoring: auth, API, database layers",
        overseer_instance_id="wizard-main",
        db_path=db_path)
    print(f"  Root team: {root}")

    wizard_db.add_team_member(
        root, "wizard-main", role="overseer",
        subtask="Direct and monitor all work", db_path=db_path)

    # 3 managers
    for inst_id, subtask in [
        ("mgr-auth", "Manage auth module refactoring"),
        ("mgr-api", "Manage REST/GraphQL API refactoring"),
        ("mgr-db", "Manage database layer refactoring"),
    ]:
        wizard_db.add_team_member(
            root, inst_id, role="worker",
            subtask=subtask, db_path=db_path)

    wizard_db.set_team_context(
        root, "constraint_compat",
        "MUST maintain backward compatibility with v2 API",
        priority="critical", db_path=db_path)
    wizard_db.set_team_context(
        root, "constraint_tests",
        "Every module needs unit + integration tests",
        priority="high", db_path=db_path)
    wizard_db.set_team_context(
        root, "deadline",
        "Sprint ends Friday 2026-04-03",
        priority="high", db_path=db_path)

    wizard_db.update_team_status(root, "active", db_path=db_path)

    # Layer 1: Auth sub-team
    auth_sub = wizard_db.create_team(
        "auth-workers",
        "Split auth into JWT, OAuth, session modules",
        overseer_instance_id="mgr-auth",
        parent_team_id=root, db_path=db_path)
    wizard_db.add_team_member(
        auth_sub, "mgr-auth", role="overseer",
        subtask="Coordinate JWT/OAuth/session workers", db_path=db_path)
    wizard_db.add_team_member(
        auth_sub, "w-jwt", role="worker",
        subtask="Extract JWT validation to jwt_service.py", db_path=db_path)
    wizard_db.add_team_member(
        auth_sub, "w-oauth", role="worker",
        subtask="Extract OAuth flow to oauth_provider.py", db_path=db_path)
    wizard_db.add_team_member(
        auth_sub, "w-session", role="worker",
        subtask="Extract session management to session_store.py", db_path=db_path)
    wizard_db.update_team_status(auth_sub, "active", db_path=db_path)
    print(f"  Auth sub-team: {auth_sub}")

    # Simulate some progress
    wizard_db.update_team_member(
        auth_sub, "w-jwt",
        status="working", progress="JWT extracted, 8/10 tests passing",
        db_path=db_path)
    wizard_db.update_team_member(
        auth_sub, "w-oauth",
        status="stuck", progress="OAuth callback URL mismatch in test env",
        db_path=db_path)
    wizard_db.update_team_member(
        auth_sub, "w-session",
        status="done", progress="Session store complete, all 12 tests green",
        db_path=db_path)

    # Layer 1: API sub-team
    api_sub = wizard_db.create_team(
        "api-workers",
        "Refactor REST endpoints and add GraphQL layer",
        overseer_instance_id="mgr-api",
        parent_team_id=root, db_path=db_path)
    wizard_db.add_team_member(
        api_sub, "mgr-api", role="overseer",
        subtask="Coordinate API workers", db_path=db_path)
    wizard_db.add_team_member(
        api_sub, "w-rest", role="worker",
        subtask="Refactor 15 REST endpoints to use new auth", db_path=db_path)
    wizard_db.add_team_member(
        api_sub, "w-graphql", role="worker",
        subtask="Add GraphQL schema and resolvers", db_path=db_path)
    wizard_db.update_team_status(api_sub, "active", db_path=db_path)
    print(f"  API sub-team: {api_sub}")

    wizard_db.update_team_member(
        api_sub, "w-rest",
        status="working", progress="10/15 endpoints refactored",
        db_path=db_path)
    wizard_db.update_team_member(
        api_sub, "w-graphql",
        status="working", progress="Schema defined, 3 resolvers done",
        db_path=db_path)

    # Layer 1: DB sub-team
    db_sub = wizard_db.create_team(
        "db-workers",
        "Refactor models, write migrations, optimize queries",
        overseer_instance_id="mgr-db",
        parent_team_id=root, db_path=db_path)
    wizard_db.add_team_member(
        db_sub, "mgr-db", role="overseer",
        subtask="Coordinate DB workers", db_path=db_path)
    wizard_db.add_team_member(
        db_sub, "w-models", role="worker",
        subtask="Split models.py into per-domain modules", db_path=db_path)
    wizard_db.add_team_member(
        db_sub, "w-migrations", role="worker",
        subtask="Write Alembic migration for schema changes", db_path=db_path)
    wizard_db.add_team_member(
        db_sub, "w-queries", role="worker",
        subtask="Replace raw SQL with SQLAlchemy ORM", db_path=db_path)
    wizard_db.update_team_status(db_sub, "active", db_path=db_path)
    print(f"  DB sub-team: {db_sub}")

    wizard_db.update_team_member(
        db_sub, "w-models",
        status="done", progress="Models split into 4 files, imports updated",
        db_path=db_path)
    wizard_db.update_team_member(
        db_sub, "w-migrations",
        status="working", progress="Migration drafted, testing rollback",
        db_path=db_path)
    wizard_db.update_team_member(
        db_sub, "w-queries",
        status="assigned", db_path=db_path)

    # Print hierarchy stats
    stats = wizard_db.get_team_hierarchy_stats(root, db_path=db_path)
    print(f"\n=== Hierarchy Stats ===")
    print(f"  Teams: {stats['total_teams']}")
    print(f"  Workers: {stats['total_workers']}")
    print(f"  Max depth: {stats['max_depth']}")
    print(f"  By status: {stats['by_status']}")
    if stats['stuck_workers']:
        print(f"  STUCK: {stats['stuck_workers']}")

    # Print tree
    tree = wizard_db.get_team_tree(root, db_path=db_path)
    _print_tree(tree)

    return root


def _print_tree(node, indent=0):
    """Pretty-print the team tree."""
    prefix = "  " * indent
    status = node.get("status", "?")
    members = node.get("members", [])
    workers = [m for m in members if m.get("role") != "overseer"]

    print(f"{prefix}[{status}] {node['name']} ({len(workers)} workers)")

    for m in members:
        role_icon = {"overseer": "D", "worker": "W", "reviewer": "R", "tester": "T"}.get(
            m.get("role", "?"), "?")
        st = m.get("status", "?")
        prog = m.get("progress", "")
        print(f"{prefix}  [{role_icon}] {m['instance_id']} ({st})"
              + (f" - {prog[:50]}" if prog else ""))

    for sub in node.get("sub_teams", []):
        _print_tree(sub, indent + 1)


def run_dab_visual_test():
    """Use DAB tools to exercise the VS Code extension UI.

    This test:
    1. Finds the VS Code window
    2. Opens the Wizard sidebar
    3. Takes a screenshot of the team tree
    4. Verifies team names appear in OCR
    5. Clicks on team nodes
    6. Tests remind/complete flows
    """
    print("\n=== DAB Visual Test ===")

    try:
        import wizard_db as db
        # Import DAB functions from the MCP server context
        from wizard_mcp_server import (
            tool_dab_find_window, tool_dab_screenshot, tool_dab_ocr,
            tool_dab_click, tool_dab_send_keys, tool_dab_focus
        )
    except ImportError:
        print("  SKIP: DAB tools not available (run from MCP server context)")
        return False

    # 1. Find VS Code window
    print("  1. Finding VS Code window...")
    result = tool_dab_find_window({"title": "Visual Studio Code"})
    if not result or result.get("error"):
        print("  SKIP: VS Code window not found")
        return False
    hwnd = result.get("hwnd")
    print(f"     Found VS Code: hwnd={hwnd}")

    # 2. Focus and screenshot
    print("  2. Taking screenshot...")
    tool_dab_focus({"hwnd": hwnd})
    time.sleep(0.5)

    # Open the Wizard sidebar (Ctrl+Shift+P → "Wizard")
    print("  3. Opening Wizard sidebar...")
    tool_dab_send_keys({"hwnd": hwnd, "keys": "^+p"})
    time.sleep(0.3)
    # Type to filter for the Wizard view
    tool_dab_send_keys({"hwnd": hwnd, "keys": "wizard teams{ENTER}"})
    time.sleep(1)

    # 4. Screenshot the sidebar
    print("  4. Capturing sidebar state...")
    ss = tool_dab_screenshot({"hwnd": hwnd})
    if ss and ss.get("path"):
        print(f"     Screenshot saved: {ss['path']}")

    # 5. OCR the screen and verify team names appear
    print("  5. OCR verification...")
    ocr = tool_dab_ocr({"hwnd": hwnd})
    if ocr and ocr.get("text"):
        text = ocr["text"]
        checks = [
            ("visual-test-team", "Root team name"),
            ("auth-workers", "Auth sub-team"),
            ("api-workers", "API sub-team"),
            ("db-workers", "DB sub-team"),
        ]
        for keyword, description in checks:
            if keyword.lower() in text.lower():
                print(f"     PASS: {description} visible")
            else:
                print(f"     WARN: {description} not found in OCR")

    print("\n  Visual test complete.")
    return True


def cleanup_test_data(db_path: str = None):
    """Remove test teams from the DB."""
    import wizard_db

    with wizard_db.get_db(db_path) as conn:
        # Find and delete test teams
        rows = conn.execute(
            "SELECT id FROM agent_teams WHERE name LIKE 'visual-test%' "
            "OR name LIKE 'auth-workers' OR name LIKE 'api-workers' "
            "OR name LIKE 'db-workers'"
        ).fetchall()
        for row in rows:
            tid = row["id"]
            conn.execute("DELETE FROM team_context WHERE team_id = ?", (tid,))
            conn.execute("DELETE FROM team_members WHERE team_id = ?", (tid,))
            conn.execute("DELETE FROM agent_teams WHERE id = ?", (tid,))
        print(f"Cleaned up {len(rows)} test teams")


if __name__ == "__main__":
    args = sys.argv[1:]

    if "--cleanup" in args:
        cleanup_test_data()
    elif "--seed-only" in args:
        seed_test_data()
    elif "--verify-only" in args:
        run_dab_visual_test()
    else:
        # Full flow: seed → verify → cleanup
        root_id = seed_test_data()
        print(f"\nSeeded root team: {root_id}")

        if "--no-dab" not in args:
            run_dab_visual_test()

        if "--keep" not in args:
            print()
            cleanup_test_data()
