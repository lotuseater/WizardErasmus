#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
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


def extension_sources_for_suite(suite: str) -> list[Path]:
    sources = list(LOCAL_EXTENSIONS)
    if suite == "codex":
        openai_extension = latest_matching_extension(OPENAI_EXTENSION_GLOB)
        if openai_extension:
            sources.append(openai_extension)
    elif suite == "claude":
        claude_extension = latest_matching_extension(CLAUDE_EXTENSION_GLOB)
        if claude_extension:
            sources.append(claude_extension)
    return sources


def extension_dir_name(source: Path) -> str:
    package_json = source / "package.json"
    if not package_json.exists():
        return source.name
    try:
        payload = json.loads(package_json.read_text(encoding="utf-8"))
    except Exception:
        return source.name
    publisher = str(payload.get("publisher", "")).strip()
    name = str(payload.get("name", "")).strip()
    version = str(payload.get("version", "")).strip()
    if publisher and name and version:
        return f"{publisher}.{name}-{version}"
    if publisher and name:
        return f"{publisher}.{name}"
    return source.name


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


def resolve_vscode_launch_binary(vscode_cli: Path) -> Path:
    if sys.platform == "darwin":
        return vscode_cli.resolve()
    vscode_cli = vscode_cli.resolve()
    if "/Contents/Resources/app/bin/" in str(vscode_cli):
        contents_dir = vscode_cli.parents[3]
        macos_dir = contents_dir / "MacOS"
        if macos_dir.exists():
            preferred = [macos_dir / "Code", macos_dir / "Cursor", macos_dir / "Electron"]
            for candidate in preferred:
                if candidate.exists() and os.access(candidate, os.X_OK):
                    return candidate
            executables = sorted(
                candidate for candidate in macos_dir.iterdir()
                if candidate.is_file() and os.access(candidate, os.X_OK)
            )
            if executables:
                return executables[0]
    return vscode_cli


def resolve_vscode_app_bundle(vscode_cli: Path) -> Path | None:
    vscode_cli = vscode_cli.resolve()
    for parent in vscode_cli.parents:
        if parent.suffix == ".app":
            return parent
    return None


def stage_extension(source: Path, destination_root: Path) -> Path:
    target = destination_root / extension_dir_name(source)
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
        "vscode_launch_binary": str(resolve_vscode_launch_binary(vscode_cli)),
        "vscode_app_bundle": str(resolve_vscode_app_bundle(vscode_cli) or ""),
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
    for source in extension_sources_for_suite(args.suite):
        staged.append(stage_extension(source, extensions_dir))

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


def read_json_if_exists(path: Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _tail_text(path: Path, max_lines: int = 40) -> str:
    if not path.exists():
        return ""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-max_lines:])


def build_launch_command(state: dict) -> list[str]:
    return [
        state["vscode_cli"],
        "--user-data-dir", state["user_data_dir"],
        "--extensions-dir", state["extensions_dir"],
        "--new-window",
        state["workspace_file"],
    ]


def matching_vscode_processes(user_data_dir: str) -> list[dict[str, object]]:
    try:
        result = subprocess.run(
            ["ps", "axww", "-o", "pid=", "-o", "command="],
            capture_output=True,
            text=True,
            check=True,
        )
    except Exception:
        return []

    matches: list[dict[str, object]] = []
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        pid_text, _, command = line.partition(" ")
        pid_text = pid_text.strip()
        command = command.strip()
        if not pid_text.isdigit() or not command:
            continue
        if f"--user-data-dir {user_data_dir}" not in command and f"--user-data-dir={user_data_dir}" not in command:
            continue
        matches.append({
            "pid": int(pid_text),
            "command": command,
        })
    return matches


def wait_for_launch_state(run_root: Path, state: dict, timeout: float) -> dict:
    deadline = time.time() + max(timeout, 0.1)
    control_state_path = run_root / "control" / "state.json"
    seen_processes: list[dict[str, object]] = []
    control_state: dict | None = None

    while time.time() < deadline:
        seen_processes = matching_vscode_processes(state["user_data_dir"])
        control_state = read_json_if_exists(control_state_path)
        if control_state:
            return {
                "processes": seen_processes,
                "control_state": control_state,
                "control_ready": True,
            }
        time.sleep(0.5)

    return {
        "processes": seen_processes,
        "control_state": control_state,
        "control_ready": False,
    }


def process_is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def command_launch(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    state = load_state(run_root)
    cmd = build_launch_command(state)
    env = os.environ.copy()
    env["WIZARD_HARNESS_RUN_ROOT"] = str(run_root)
    stdout_path = run_root / "logs" / "launch.stdout.log"
    stderr_path = run_root / "logs" / "launch.stderr.log"
    launched_at = time.time()
    with stdout_path.open("ab") as stdout_handle, stderr_path.open("ab") as stderr_handle:
        process = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdout=stdout_handle,
            stderr=stderr_handle,
            start_new_session=True,
        )
    wait_summary = wait_for_launch_state(run_root, state, args.timeout)
    state["launch_pid"] = process.pid
    state["launched_at"] = launched_at
    state["launch_command"] = cmd
    state["launch_stdout_path"] = str(stdout_path)
    state["launch_stderr_path"] = str(stderr_path)
    state["launch_detected_processes"] = wait_summary["processes"]
    state["launch_control_ready"] = bool(wait_summary["control_ready"])
    if wait_summary["control_state"] is not None:
        state["launch_control_state"] = wait_summary["control_state"]
    write_json(run_root / "state.json", state)
    result = {
        "launch_pid": process.pid,
        "launch_command": cmd,
        "detected_processes": wait_summary["processes"],
        "control_ready": bool(wait_summary["control_ready"]),
        "stdout_log": str(stdout_path),
        "stderr_log": str(stderr_path),
    }
    print(json.dumps(result, indent=2))
    return 0 if wait_summary["processes"] else 2


def command_inspect(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    state = load_state(run_root)
    control_state_path = run_root / "control" / "state.json"
    payload = {
        "state": state,
        "control_state": read_json_if_exists(control_state_path),
        "request_path": str(run_root / "control" / "request.json"),
        "response_path": str(run_root / "control" / "responses.jsonl"),
        "launch_stdout_tail": _tail_text(run_root / "logs" / "launch.stdout.log"),
        "launch_stderr_tail": _tail_text(run_root / "logs" / "launch.stderr.log"),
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


def suite_requests_for(suite: str) -> list[tuple[str, str]]:
    if suite == "wizard":
        return [
            ("openWizardShell", ""),
            ("getWindowState", ""),
        ]
    if suite == "codex":
        return [
            ("openCodexSidebar", ""),
            ("newCodexChat", ""),
            ("getWindowState", ""),
        ]
    if suite == "claude":
        return [
            ("openClaudeSidebar", ""),
            ("newClaudeConversation", ""),
            ("focusClaude", ""),
            ("getWindowState", ""),
        ]
    if suite == "team-app":
        return [
            ("openWizardShell", ""),
            ("getWindowState", ""),
        ]
    raise ValueError(f"unsupported suite: {suite}")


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


def command_run_suite(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    request_path = run_root / "control" / "request.json"
    response_path = run_root / "control" / "responses.jsonl"
    state = load_state(run_root)

    base_seq = int(state.get("last_request_seq", 0))
    steps = [
        ("ping", ""),
        *suite_requests_for(state["suite"]),
    ]
    results = []
    next_seq = base_seq
    for action, args_json in steps:
        next_seq += 1
        results.append(_send_request(run_root, request_path, response_path, next_seq, action, args_json, args.timeout))
    state["last_request_seq"] = next_seq
    write_json(run_root / "state.json", state)
    print(json.dumps({
        "suite": state["suite"],
        "steps": results,
    }, indent=2))
    return 0


def command_teardown(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    try:
        state = load_state(run_root)
    except FileNotFoundError:
        state = None
    if state is not None:
        processes = matching_vscode_processes(state["user_data_dir"])
        for process in reversed(processes):
            pid = int(process["pid"])
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                continue
            except PermissionError:
                continue
        deadline = time.time() + 5.0
        while time.time() < deadline:
            live = matching_vscode_processes(state["user_data_dir"])
            if not live:
                break
            time.sleep(0.2)
        for process in reversed(matching_vscode_processes(state["user_data_dir"])):
            pid = int(process["pid"])
            if not process_is_alive(pid):
                continue
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                continue
            except PermissionError:
                continue
        if matching_vscode_processes(state["user_data_dir"]):
            time.sleep(0.5)
    if run_root.exists():
        last_error: OSError | None = None
        for _ in range(10):
            try:
                shutil.rmtree(run_root)
                last_error = None
                break
            except OSError as exc:
                last_error = exc
                time.sleep(0.2)
        if last_error is not None and run_root.exists():
            raise last_error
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
    launch.add_argument("--timeout", type=float, default=20.0, help="Seconds to wait for an isolated VS Code process and companion readiness.")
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

    run_suite = sub.add_parser("run-suite", help="Run the default smoke sequence for the prepared suite.")
    run_suite.add_argument("--run-root", required=True, help="Harness run root created by prepare.")
    run_suite.add_argument("--timeout", type=float, default=15.0, help="Seconds to wait for each companion response.")
    run_suite.set_defaults(func=command_run_suite)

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
