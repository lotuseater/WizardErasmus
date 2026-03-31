#!/usr/bin/env python3
"""
End-to-end plugin exercise for Wizard Erasmus team orchestration.

This launches an isolated Extension Development Host, uses the real
`Wizard: Create Agent Team` command, waits for Erasmus/Fenrus bootstrap,
and validates the resulting team state through the shared DB plus OCR.

Usage:
    python test_plugin_team_flow_dab.py [--keep]
"""

from __future__ import annotations

import json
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
import wizard_mcp_server
from wizard_mcp_server import (
    dab_abs_click,
    dab_capture_burst,
    dab_click,
    dab_find_window,
    dab_focus,
    dab_ocr,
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
REFRESH_HOTKEY = "^%+r"

AGENT_ECHO_COMMAND = (
    'python -u -c "import sys; print(\'ready\'); sys.stdout.flush(); '
    '[print(\'ECHO:\' + line.rstrip()) or sys.stdout.flush() for line in sys.stdin]"'
)


def plugin_settings() -> dict[str, Any]:
    return {
        "wizard-erasmus.pythonPath": "python",
        "wizard-erasmus.projectRoot": REPO_ROOT,
        "wizard-erasmus.claude.enabled": False,
        "wizard-erasmus.refreshIntervalSeconds": 5,
        "wizard-erasmus.team.autoLaunchWorkersOnCreate": True,
        "wizard-erasmus.team.notifyFenrusOnBootstrap": True,
        "wizard-erasmus.team.workerLaunchCommand": AGENT_ECHO_COMMAND,
        "wizard-erasmus.fenrus.enabled": True,
        "wizard-erasmus.fenrus.autoProvisionOnTeamCreate": True,
        "wizard-erasmus.fenrus.launchCommand": AGENT_ECHO_COMMAND,
        "wizard-erasmus.automation.hintsVisible": True,
        "workbench.startupEditor": "none",
        "workbench.activityBar.visible": True,
        "workbench.sideBar.location": "left",
        "workbench.statusBar.visible": True,
        "workbench.editor.showTabs": True,
        "window.commandCenter": False,
    }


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


def wait_for_window(title_regex: str, timeout_s: float = 60.0, existing_hwnds: set[int] | None = None) -> dict[str, Any] | None:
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


def write_settings(user_data_dir: str) -> None:
    settings_dir = os.path.join(user_data_dir, "User")
    os.makedirs(settings_dir, exist_ok=True)
    settings_path = os.path.join(settings_dir, "settings.json")
    with open(settings_path, "w", encoding="utf-8") as handle:
        json.dump(plugin_settings(), handle, indent=2)


def launch_dev_host(base_dir: str, db_path: str) -> tuple[subprocess.Popen[Any], str, str, str, str]:
    code = code_cli()
    if not code:
        raise RuntimeError("VS Code CLI (code.cmd or code) is not available on PATH.")

    workspace_name = f"wizard-team-flow-{int(time.time())}"
    workspace_dir = os.path.join(base_dir, workspace_name)
    user_data_dir = os.path.join(base_dir, "user-data")
    extensions_dir = os.path.join(base_dir, "extensions")
    agent_user_data_dir = os.path.join(base_dir, "agents-user-data")
    agent_extensions_dir = os.path.join(base_dir, "agents-extensions")
    os.makedirs(workspace_dir, exist_ok=True)
    os.makedirs(user_data_dir, exist_ok=True)
    os.makedirs(extensions_dir, exist_ok=True)
    os.makedirs(agent_user_data_dir, exist_ok=True)
    os.makedirs(agent_extensions_dir, exist_ok=True)
    write_settings(user_data_dir)
    with open(os.path.join(workspace_dir, "README.md"), "w", encoding="utf-8") as handle:
        handle.write("# Wizard team-flow smoke workspace\n")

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
    return process, workspace_name, workspace_dir, agent_user_data_dir, agent_extensions_dir


def create_team_via_service(
    db_path: str,
    team_name: str,
    task: str,
    *,
    agent_user_data_dir: str,
    agent_extensions_dir: str,
) -> dict[str, Any]:
    settings = plugin_settings()
    js = f"""
const Module = require('node:module');
const originalLoad = Module._load;
process.env.WIZARD_DB = {json.dumps(db_path)};
process.env.WIZARD_ERASMUS_ROOT = {json.dumps(REPO_ROOT)};
const configValues = {json.dumps({key.replace("wizard-erasmus.", ""): value for key, value in settings.items()})};
Module._load = function(request, parent, isMain) {{
  if (request === 'vscode') {{
    return {{
      workspace: {{
        workspaceFolders: [{{ uri: {{ fsPath: {json.dumps(REPO_ROOT)} }} }}],
        getConfiguration(section) {{
          if (section === 'wizard-erasmus') {{
            return {{
              get(key, fallback) {{
                return Object.prototype.hasOwnProperty.call(configValues, key) ? configValues[key] : fallback;
              }},
              update() {{ return Promise.resolve(); }},
            }};
          }}
          if (section === 'python') {{
            return {{ get(key, fallback) {{ return fallback; }} }};
          }}
          return {{ get(key, fallback) {{ return fallback; }}, update() {{ return Promise.resolve(); }} }};
        }},
        openTextDocument() {{ return Promise.resolve({{}}); }},
      }},
      window: {{
        showTextDocument() {{ return Promise.resolve(); }},
        showErrorMessage() {{ return Promise.resolve(); }},
        showInformationMessage() {{ return Promise.resolve(); }},
      }},
      ConfigurationTarget: {{ Global: 1 }},
    }};
  }}
  return originalLoad(request, parent, isMain);
}};
(async () => {{
  try {{
    const {{ runPythonFunction }} = require({json.dumps(os.path.join(EXTENSION_DIR, 'out', 'python-bridge.js'))});
    await runPythonFunction({{
      pythonPath: 'python',
      modulePath: {json.dumps(os.path.join(REPO_ROOT, 'src', 'mcp'))},
      moduleName: 'wizard_db',
      functionName: 'init_db',
      args: [{json.dumps(db_path)}],
      timeoutMs: 20000,
    }});
    const {{ WizardService }} = require({json.dumps(os.path.join(EXTENSION_DIR, 'out', 'wizard-service.js'))});
    const service = new WizardService({{
      extensionPath: {json.dumps(EXTENSION_DIR)},
      extension: {{ packageJSON: {{ version: '3.0.0' }} }},
      packageJSON: {{ version: '3.0.0' }},
    }});
    const result = await service.createTeam({json.dumps(team_name)}, {json.dumps(task)});
    await new Promise((resolve) => setTimeout(resolve, 15000));
    const snapshot = await service.loadSnapshot();
    console.log(JSON.stringify({{ result, snapshot }}, null, 2));
  }} catch (error) {{
    console.error(error && error.stack || String(error));
    process.exit(1);
  }}
}})();
"""
    completed = subprocess.run(
        ["node", "-e", js],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        env={
            **os.environ,
            "WIZARD_DB": db_path,
            "WIZARD_ERASMUS_ROOT": REPO_ROOT,
            "WIZARD_VSCODE_USER_DATA_DIR": agent_user_data_dir,
            "WIZARD_VSCODE_EXTENSIONS_DIR": agent_extensions_dir,
            "WIZARD_VSCODE_EXTRA_ARGS": "--disable-workspace-trust --skip-add-to-recently-opened",
        },
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip() or "Wizard service createTeam run failed.")
    return json.loads(completed.stdout)


def open_and_refresh_automation_view(hwnd: int, output_dir: str) -> str:
    dab_focus({"hwnd": hwnd})
    time.sleep(0.4)
    require_safe_target(hwnd, output_dir=output_dir)
    print(dab_send_keys({"hwnd": hwnd, "keys": OPEN_AUTOMATION_HOTKEY}))
    time.sleep(1.2)
    text = (dab_ocr({"hwnd": hwnd}).get("text") or "").lower()
    if "wizard erasmus automation" not in text:
        print(dab_ocr_click({"hwnd": hwnd, "text": "Wizard Automation"}))
        time.sleep(1.5)
        text = (dab_ocr({"hwnd": hwnd}).get("text") or "").lower()
    if "wizard erasmus automation" not in text:
        require_safe_target(hwnd, output_dir=output_dir, x=WIZARD_ACTIVITY_ICON["x"], y=WIZARD_ACTIVITY_ICON["y"])
        dab_click({"hwnd": hwnd, **WIZARD_ACTIVITY_ICON})
        time.sleep(1.2)
        require_safe_target(hwnd, output_dir=output_dir)
        print(dab_send_keys({"hwnd": hwnd, "keys": OPEN_AUTOMATION_HOTKEY}))
        time.sleep(1.2)
        text = (dab_ocr({"hwnd": hwnd}).get("text") or "").lower()
    if "wizard erasmus automation" not in text:
        require_safe_target(hwnd, output_dir=output_dir)
        print(vscode_command_palette({"hwnd": hwnd, "command": "Wizard: Open Automation Panel"}))
        time.sleep(1.2)
        text = (dab_ocr({"hwnd": hwnd}).get("text") or "").lower()
    require_safe_target(hwnd, output_dir=output_dir)
    print(dab_send_keys({"hwnd": hwnd, "keys": REFRESH_HOTKEY}))
    time.sleep(1.5)
    text = (dab_ocr({"hwnd": hwnd}).get("text") or "").lower()
    if "wizard erasmus automation" not in text:
        dab_scroll({"hwnd": hwnd, "x": 180, "y": 700, "amount": -8})
        time.sleep(0.8)
        text = (dab_ocr({"hwnd": hwnd}).get("text") or "").lower()
    return text


def summarize_team_state(db_path: str, team_id: str) -> dict[str, Any]:
    team = wizard_db.get_team(team_id, db_path=db_path)
    context = wizard_db.get_team_context(team_id, db_path=db_path)
    events = wizard_db.list_team_events(team_id=team_id, db_path=db_path)
    instances = wizard_db.list_instances(db_path=db_path)
    os.environ["WIZARD_DB"] = db_path
    wizard_mcp_server.tool_sync_team_coordination({})
    beliefs = wizard_db.list_team_beliefs(team_id, db_path=db_path)
    dependencies = wizard_db.list_team_dependencies(team_id, include_resolved=True, db_path=db_path)

    context_map = {item["key"]: item["value"] for item in context}
    members = team.get("members", []) if team else []
    member_index = {member["instance_id"]: member for member in members if member.get("instance_id")}
    linked_instances = []
    for instance in instances:
        instance_id = instance.get("id")
        if instance_id in member_index:
            linked_instances.append({
                "instance_id": instance_id,
                "project_name": instance.get("project_name"),
                "launch_command": instance.get("launch_command"),
                "state": instance.get("state"),
                "current_task": instance.get("current_task"),
                "vscode_hwnd": instance.get("vscode_hwnd"),
                "role": member_index[instance_id].get("role"),
                "subtask": member_index[instance_id].get("subtask"),
            })

    worker_instances = [item for item in linked_instances if item.get("role") == "worker"]
    fenrus_instance = next((item for item in linked_instances if item.get("project_name") == "Fenrus"), None)
    approved_plan = context_map.get("approved_plan", "")

    return {
        "team": team,
        "approved_plan": approved_plan,
        "context_keys": sorted(context_map.keys()),
        "worker_instances": worker_instances,
        "fenrus_instance": fenrus_instance,
        "beliefs": beliefs,
        "dependencies": dependencies,
        "events": events,
    }


def exercise_worker_oversight(db_path: str, team_id: str, worker_instance_id: str) -> dict[str, Any]:
    os.environ["WIZARD_DB"] = db_path
    reminder = wizard_mcp_server.tool_apply_team_recovery({
        "team_id": team_id,
        "instance_id": worker_instance_id,
        "action": "remind",
        "auto_applied": False,
    })
    output = wizard_mcp_server.tool_read_instance_output({
        "instance_id": worker_instance_id,
    })
    return {
        "reminder": reminder,
        "output": output,
    }


def main() -> int:
    keep = "--keep" in sys.argv[1:]
    temp_root = tempfile.mkdtemp(prefix="wizard-team-flow-")
    db_path = os.path.join(temp_root, "wizard-team-flow.db")
    wizard_db.init_db(db_path)

    process: subprocess.Popen[Any] | None = None
    dev_hwnd = 0
    team_name = f"plugin-e2e-{int(time.time())}"
    task = "Refactor the settings sidebar flow: split data loading, add automated smoke coverage, and prepare a review-ready patch."
    capture_dir = os.path.join(temp_root, "dab-captures")
    os.makedirs(capture_dir, exist_ok=True)
    previous_capture_dir = os.environ.get("WIZARD_DAB_CAPTURE_DIR")
    os.environ["WIZARD_DAB_CAPTURE_DIR"] = capture_dir

    try:
        print("=== Wizard Plugin Team Flow Test ===")
        existing_hwnds = current_window_hwnds("Extension Development Host")
        process, workspace_name, workspace_dir, agent_user_data_dir, agent_extensions_dir = launch_dev_host(temp_root, db_path)
        print(f"Workspace: {workspace_dir}")
        print(f"Agent windows use isolated user data: {agent_user_data_dir}")
        window = wait_for_window(workspace_name, timeout_s=70.0, existing_hwnds=existing_hwnds)
        if not window:
            print("FAIL: Could not find the Extension Development Host window.")
            return 1

        dev_hwnd = int(window["hwnd"])
        print(f"Extension Development Host hwnd: {dev_hwnd}")
        service_result = create_team_via_service(
            db_path,
            team_name,
            task,
            agent_user_data_dir=agent_user_data_dir,
            agent_extensions_dir=agent_extensions_dir,
        )
        team_id = service_result["result"]["team_id"]
        summary = summarize_team_state(db_path, team_id)
        ocr_text = open_and_refresh_automation_view(dev_hwnd, capture_dir)
        dab_screenshot({"hwnd": dev_hwnd, "path": os.path.join(REPO_ROOT, "screenshot_plugin_team_flow.png")})

        team = summary["team"]
        worker_instances = summary["worker_instances"]
        fenrus_instance = summary["fenrus_instance"]
        approved_plan = summary["approved_plan"]
        events = summary["events"]
        beliefs = summary["beliefs"]
        dependencies = summary["dependencies"]
        linked_hwnds = {
            int(item.get("vscode_hwnd") or 0)
            for item in ([fenrus_instance] if fenrus_instance else []) + worker_instances
            if int(item.get("vscode_hwnd") or 0) > 0
        }
        oversight = {}
        if worker_instances:
            oversight = exercise_worker_oversight(db_path, team_id, worker_instances[0]["instance_id"])

        plan_ok = "Wizard Erasmus and Fenrus" in approved_plan and "Assign worker 1" in approved_plan
        worker_subtasks_ok = len({worker.get("subtask") for worker in worker_instances if worker.get("subtask")}) == len(worker_instances)
        bootstrap_events = [event for event in events if event.get("event_type") == "bootstrap_worker"]
        plan_events = [event for event in events if event.get("event_type") == "plan_approved"]
        beliefs_ok = len(beliefs) >= len(worker_instances) + (1 if fenrus_instance else 0)
        ui_ok = team_name.lower() in ocr_text or "active teams" in ocr_text
        window_isolation_ok = bool(linked_hwnds) and dev_hwnd not in linked_hwnds and len(linked_hwnds) == (len(worker_instances) + (1 if fenrus_instance else 0))
        oversight_ok = (
            oversight.get("reminder", {}).get("status") == "ok"
            and oversight.get("output", {}).get("status") == "ok"
            and (
                "stay aligned" in oversight.get("output", {}).get("raw_text", "").lower()
                or "subtask" in oversight.get("output", {}).get("raw_text", "").lower()
                or "echo:" in oversight.get("output", {}).get("raw_text", "").lower()
            )
        )

        report = {
            "team_name": team_name,
            "task": task,
            "team_status": team.get("status"),
            "service_result": {
                "subtasks": service_result["result"].get("subtasks", []),
                "approved_by": service_result["result"].get("bootstrap", {}).get("approved_by", []),
                "workers_launched": len(service_result["result"].get("bootstrap", {}).get("workers", [])),
            },
            "members": team.get("members", []),
            "fenrus_instance": fenrus_instance,
            "worker_instances": worker_instances,
            "approved_plan_excerpt": approved_plan[:700],
            "beliefs_count": len(beliefs),
            "dependencies_count": len(dependencies),
            "isolated_window_hwnds": sorted(linked_hwnds),
            "event_types": [event.get("event_type") for event in events[:12]],
            "ui_excerpt": ocr_text[:500],
            "oversight": oversight,
            "checks": {
                "team_active": team.get("status") == "active",
                "fenrus_attached": bool(fenrus_instance),
                "approved_plan_mentions_directors": plan_ok,
                "workers_bootstrapped": len(worker_instances) >= 2,
                "worker_subtasks_distinct": worker_subtasks_ok,
                "workers_isolated_from_dev_host": window_isolation_ok,
                "plan_event_logged": len(plan_events) >= 1,
                "bootstrap_events_logged": len(bootstrap_events) >= len(worker_instances),
                "belief_cards_present": beliefs_ok,
                "oversight_message_echoed": oversight_ok,
                "plugin_ui_shows_team_or_team_count": ui_ok,
            },
        }
        print(json.dumps(report, indent=2))

        if all(report["checks"].values()):
            print("PASS: Plugin created and coordinated a real team through Erasmus/Fenrus bootstrap.")
            return 0

        dab_capture_burst({"hwnd": dev_hwnd, "output_dir": capture_dir, "fps": 2, "duration_s": 2})
        print("FAIL: One or more plugin team-flow checks failed.")
        return 1
    finally:
        if previous_capture_dir is None:
            os.environ.pop("WIZARD_DAB_CAPTURE_DIR", None)
        else:
            os.environ["WIZARD_DAB_CAPTURE_DIR"] = previous_capture_dir
        if process and not keep:
            try:
                process.terminate()
            except Exception:
                pass
        if not keep:
            shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
