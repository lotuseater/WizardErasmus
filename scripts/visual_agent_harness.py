#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HARNESS_ROOT = ROOT / ".wizard_visual_harness"
LOCAL_EXTENSIONS = [
    ROOT / "extensions" / "vscode-wizard-erasmus",
    ROOT / "extensions" / "vscode-wizard-harness-control",
]
OPENAI_EXTENSION_GLOB = "openai.chatgpt-*"
CLAUDE_EXTENSION_GLOB = "anthropic.claude-code-*"


def timestamp_id(prefix: str) -> str:
    return f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}"


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def latest_matching_extension(glob_pattern: str) -> Path | None:
    root = Path.home() / ".vscode" / "extensions"
    matches = sorted(root.glob(glob_pattern), key=lambda item: item.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def resolve_vscode_cli() -> Path:
    env_candidates = [
        os.environ.get("VISUAL_STUDIO_CODE_CLI", "").strip(),
        os.environ.get("VSCODE_CLI", "").strip(),
    ]
    for candidate in env_candidates:
        if candidate and Path(candidate).exists():
            return Path(candidate)

    fixed_candidates = [
        Path("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"),
        Path("/Applications/Visual Studio Code - Insiders.app/Contents/Resources/app/bin/code"),
        Path("/Applications/Cursor.app/Contents/Resources/app/bin/code"),
    ]
    for candidate in fixed_candidates:
        if candidate.exists():
            return candidate

    found = shutil.which("code")
    if found:
        return Path(found)

    raise FileNotFoundError("Could not resolve a VS Code CLI. Set VISUAL_STUDIO_CODE_CLI or VSCODE_CLI.")


def stage_extension(source: Path, destination_root: Path) -> Path:
    target = destination_root / source.name
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    return target


def prepare_workspace(run_root: Path, workspace_path: Path) -> Path:
    workspace_file = run_root / "workspace" / "session.code-workspace"
    payload = {
        "folders": [
            {"path": str(workspace_path.resolve())},
        ],
        "settings": {
            "workbench.startupEditor": "none",
            "extensions.autoCheckUpdates": False,
            "extensions.autoUpdate": False,
            "workbench.sideBar.location": "left",
        },
    }
    write_json(workspace_file, payload)
    return workspace_file


def prepare_settings(run_root: Path, extra_settings: dict[str, object] | None = None) -> Path:
    settings_path = run_root / "user-data" / "User" / "settings.json"
    settings = {
        "workbench.startupEditor": "none",
        "extensions.autoCheckUpdates": False,
        "extensions.autoUpdate": False,
        "security.workspace.trust.enabled": False,
        "chat.commandCenter.enabled": False,
    }
    if extra_settings:
        settings.update(extra_settings)
    write_json(settings_path, settings)
    return settings_path


def build_state(run_root: Path, *, suite: str, workspace_file: Path, extensions: list[Path], vscode_cli: Path) -> dict:
    return {
        "run_root": str(run_root),
        "suite": suite,
        "prepared_at": time.time(),
        "workspace_file": str(workspace_file),
        "user_data_dir": str(run_root / "user-data"),
        "extensions_dir": str(run_root / "extensions"),
        "logs_dir": str(run_root / "logs"),
        "captures_dir": str(run_root / "captures"),
        "control_dir": str(run_root / "control"),
        "vscode_cli": str(vscode_cli),
        "staged_extensions": [str(item) for item in extensions],
    }


def command_prepare(args: argparse.Namespace) -> int:
    run_id = args.run_id or timestamp_id(args.suite)
    run_root = HARNESS_ROOT / run_id
    if run_root.exists():
        shutil.rmtree(run_root)
    for subdir in ("workspace", "user-data", "extensions", "captures", "logs", "control"):
        (run_root / subdir).mkdir(parents=True, exist_ok=True)

    workspace_path = Path(args.workspace_path).resolve()
    workspace_file = prepare_workspace(run_root, workspace_path)
    settings_path = prepare_settings(run_root)
    extensions_dir = run_root / "extensions"

    staged: list[Path] = []
    for source in LOCAL_EXTENSIONS:
        staged.append(stage_extension(source, extensions_dir))

    openai_extension = latest_matching_extension(OPENAI_EXTENSION_GLOB)
    if openai_extension:
        staged.append(stage_extension(openai_extension, extensions_dir))
    claude_extension = latest_matching_extension(CLAUDE_EXTENSION_GLOB)
    if claude_extension:
        staged.append(stage_extension(claude_extension, extensions_dir))

    vscode_cli = resolve_vscode_cli()
    state = build_state(run_root, suite=args.suite, workspace_file=workspace_file, extensions=staged, vscode_cli=vscode_cli)
    state["settings_path"] = str(settings_path)
    write_json(run_root / "state.json", state)
    print(run_root)
    return 0


def load_state(run_root: Path) -> dict:
    state_path = run_root / "state.json"
    if not state_path.exists():
        raise FileNotFoundError(f"missing harness state: {state_path}")
    return json.loads(state_path.read_text(encoding="utf-8"))


def command_launch(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    state = load_state(run_root)
    vscode_cli = Path(state["vscode_cli"])
    cmd = [
        str(vscode_cli),
        "--user-data-dir", state["user_data_dir"],
        "--extensions-dir", state["extensions_dir"],
        state["workspace_file"],
    ]
    env = os.environ.copy()
    env["WIZARD_HARNESS_RUN_ROOT"] = str(run_root)
    process = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    state["launch_pid"] = process.pid
    state["launched_at"] = time.time()
    write_json(run_root / "state.json", state)
    print(process.pid)
    return 0


def command_inspect(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    state = load_state(run_root)
    control_state_path = run_root / "control" / "state.json"
    payload = {
        "state": state,
        "control_state": json.loads(control_state_path.read_text(encoding="utf-8")) if control_state_path.exists() else None,
        "request_path": str(run_root / "control" / "request.json"),
        "response_path": str(run_root / "control" / "responses.jsonl"),
    }
    print(json.dumps(payload, indent=2))
    return 0


def command_request(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    request_path = run_root / "control" / "request.json"
    response_path = run_root / "control" / "responses.jsonl"
    state = load_state(run_root)

    next_seq = int(state.get("last_request_seq", 0)) + 1
    state["last_request_seq"] = next_seq
    write_json(run_root / "state.json", state)

    payload = _send_request(run_root, request_path, response_path, next_seq, args.action, args.args_json, args.timeout)
    print(json.dumps(payload, indent=2))
    return 0 if payload.get("status") == "ok" else 2


def _send_request(
    run_root: Path,
    request_path: Path,
    response_path: Path,
    next_seq: int,
    action: str,
    args_json: str,
    timeout: float,
) -> dict:
    write_json(request_path, {
        "seq": next_seq,
        "action": action,
        "args": json.loads(args_json) if args_json else {},
    })

    deadline = time.time() + timeout
    while time.time() < deadline:
        if response_path.exists():
            for line in response_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                payload = json.loads(line)
                if payload.get("seq") == next_seq:
                    return payload
        time.sleep(0.2)

    raise TimeoutError(f"no harness response for seq={next_seq} action={action}")


def command_smoke_control(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    request_path = run_root / "control" / "request.json"
    response_path = run_root / "control" / "responses.jsonl"
    state = load_state(run_root)

    base_seq = int(state.get("last_request_seq", 0))
    ping = _send_request(run_root, request_path, response_path, base_seq + 1, "ping", "", args.timeout)
    window = _send_request(run_root, request_path, response_path, base_seq + 2, "getWindowState", "", args.timeout)
    state["last_request_seq"] = base_seq + 2
    write_json(run_root / "state.json", state)
    print(json.dumps({
        "ping": ping,
        "window": window,
    }, indent=2))
    return 0


def command_teardown(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    if run_root.exists():
        shutil.rmtree(run_root)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Isolated VS Code harness for Codex, Claude, Wizard, and Team App visual flows.")
    sub = parser.add_subparsers(dest="command", required=True)

    prepare = sub.add_parser("prepare", help="Create an isolated harness run directory and stage extensions.")
    prepare.add_argument("--suite", default="codex", choices=["codex", "claude", "wizard", "team-app"])
    prepare.add_argument("--workspace-path", default=str(ROOT), help="Workspace folder to mount in the isolated VS Code profile.")
    prepare.add_argument("--run-id", default="", help="Optional explicit run id.")
    prepare.set_defaults(func=command_prepare)

    launch = sub.add_parser("launch", help="Launch VS Code against a prepared harness run.")
    launch.add_argument("--run-root", required=True, help="Harness run root created by prepare.")
    launch.set_defaults(func=command_launch)

    inspect = sub.add_parser("inspect", help="Print the current harness state and companion control state.")
    inspect.add_argument("--run-root", required=True, help="Harness run root created by prepare.")
    inspect.set_defaults(func=command_inspect)

    request = sub.add_parser("request", help="Send one high-level action to the companion extension and wait for the response.")
    request.add_argument("--run-root", required=True, help="Harness run root created by prepare.")
    request.add_argument("--action", required=True, help="Companion action name, for example openCodexSidebar or openWizardShell.")
    request.add_argument("--args-json", default="", help="Optional JSON object for action arguments.")
    request.add_argument("--timeout", type=float, default=15.0, help="Seconds to wait for the companion response.")
    request.set_defaults(func=command_request)

    smoke = sub.add_parser("smoke-control", help="Run a minimal ping/window-state smoke check against the companion extension.")
    smoke.add_argument("--run-root", required=True, help="Harness run root created by prepare.")
    smoke.add_argument("--timeout", type=float, default=15.0, help="Seconds to wait for each companion response.")
    smoke.set_defaults(func=command_smoke_control)

    teardown = sub.add_parser("teardown", help="Remove a prepared harness run.")
    teardown.add_argument("--run-root", required=True, help="Harness run root created by prepare.")
    teardown.set_defaults(func=command_teardown)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
