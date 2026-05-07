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


def write_json_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, path)


def automation_sequence_floor() -> int:
    return int(time.time() * 1_000_000)


def team_app_sequence_base(state: dict) -> int:
    return max(int(state.get("last_request_seq", 0) or 0), automation_sequence_floor())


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


def maybe_compile_local_extension(source: Path) -> None:
    package_json = source / "package.json"
    if not package_json.exists():
        return
    try:
        payload = json.loads(package_json.read_text(encoding="utf-8"))
    except Exception:
        return
    scripts = payload.get("scripts", {})
    if not isinstance(scripts, dict) or "compile" not in scripts:
        return
    npm = shutil.which("npm")
    if not npm:
        raise FileNotFoundError(f"Could not find npm while preparing local extension {source}.")
    subprocess.run(
        [npm, "run", "compile"],
        cwd=str(source),
        check=True,
        capture_output=True,
        text=True,
    )


def prepare_local_extensions_for_staging(sources: list[Path]) -> None:
    for source in sources:
        if source in LOCAL_EXTENSIONS:
            maybe_compile_local_extension(source)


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


def team_app_candidate_roots(repo_root: Path) -> list[Path]:
    return [
        repo_root / "build-mac" / "debug",
        repo_root / "build-mac" / "release",
        repo_root / "build-mac",
        repo_root / "build-host" / "debug",
        repo_root / "build-host" / "release",
        repo_root / "build-host",
        repo_root / "build",
    ]


def standalone_team_app_candidates(repo_root: Path) -> list[Path]:
    if sys.platform == "darwin":
        candidates: list[Path] = []
        for root in team_app_candidate_roots(repo_root):
            candidates.append(root / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app")
            candidates.append(root / "src" / "team_app" / "wizard_team_app.app" / "Contents" / "MacOS" / "wizard_team_app")
        return candidates
    base = "wizard_team_app.exe" if os.name == "nt" else "wizard_team_app"
    candidates = []
    for root in team_app_candidate_roots(repo_root):
        candidates.append(root / base)
        candidates.append(root / "src" / "team_app" / base)
    return candidates


def resolve_team_app_executable(repo_root: Path = ROOT) -> Path:
    for candidate in standalone_team_app_candidates(repo_root):
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        "Could not resolve a standalone Team App executable. Looked in: "
        + ", ".join(str(candidate) for candidate in standalone_team_app_candidates(repo_root))
    )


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


def build_state(
    run_root: Path,
    *,
    suite: str,
    workspace_file: Path,
    extensions: list[Path],
    vscode_cli: Path,
    wizard_launcher: str = "",
    wizard_model: str = "",
    wizard_reasoning_effort: str = "",
) -> dict:
    state = {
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
    if suite == "wizard":
        state.update({
            "wizard_launcher": wizard_launcher.strip(),
            "wizard_model": wizard_model.strip(),
            "wizard_reasoning_effort": wizard_reasoning_effort.strip(),
        })
    if suite == "team-app":
        automation_prefix = f"_harness_{run_root.name.replace('-', '_')}"
        team_app_root = run_root / "team-app"
        artifact_dir = team_app_root / "transient"
        run_artifact_dir = team_app_root / "runs"
        shared_run_root = team_app_root / "shared_runs"
        state.update({
            "team_app_executable": str(resolve_team_app_executable(ROOT)),
            "team_app_automation_prefix": automation_prefix,
            "team_app_artifact_dir": str(artifact_dir),
            "team_app_run_artifact_dir": str(run_artifact_dir),
            "team_app_shared_run_root": str(shared_run_root),
            "team_app_cmd_path": str(artifact_dir / f"{automation_prefix}_cmd.json"),
            "team_app_resp_path": str(artifact_dir / f"{automation_prefix}_resp.jsonl"),
            "team_app_events_path": str(artifact_dir / f"{automation_prefix}_events.jsonl"),
        })
    return state


def command_prepare(args: argparse.Namespace) -> int:
    run_id = args.run_id or timestamp_id(args.suite)
    run_root = HARNESS_ROOT / run_id
    if run_root.exists():
        shutil.rmtree(run_root)
    for subdir in ("workspace", "user-data", "extensions", "captures", "logs", "control"):
        (run_root / subdir).mkdir(parents=True, exist_ok=True)
    for subdir in ("team-app/transient", "team-app/runs", "team-app/shared_runs"):
        (run_root / subdir).mkdir(parents=True, exist_ok=True)

    workspace_path = Path(args.workspace_path).resolve()
    workspace_file = prepare_workspace(run_root, workspace_path)
    extra_settings: dict[str, object] = {}
    if args.suite == "wizard":
        extra_settings.update({
            "wizard-erasmus.teamApp.mode": "extension",
            "wizard-erasmus.teamApp.harnessArtifactRoot": str((run_root / "team-app").resolve()),
        })
    settings_path = prepare_settings(run_root, extra_settings or None)
    extensions_dir = run_root / "extensions"
    sources = extension_sources_for_suite(args.suite)
    prepare_local_extensions_for_staging(sources)

    staged: list[Path] = []
    for source in sources:
        staged.append(stage_extension(source, extensions_dir))

    vscode_cli = resolve_vscode_cli()
    state = build_state(
        run_root,
        suite=args.suite,
        workspace_file=workspace_file,
        extensions=staged,
        vscode_cli=vscode_cli,
        wizard_launcher=getattr(args, "wizard_launcher", ""),
        wizard_model=getattr(args, "wizard_model", ""),
        wizard_reasoning_effort=getattr(args, "wizard_reasoning_effort", ""),
    )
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


def team_app_response_for(resp_path: Path, seq: int) -> dict | None:
    if not resp_path.exists():
        return None
    for line in resp_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        payload = json.loads(line)
        if int(payload.get("seq", 0)) == seq:
            return payload
    return None


def send_team_app_request(state: dict, next_seq: int, action: str, args_json: str, timeout: float) -> dict:
    cmd_path = Path(state["team_app_cmd_path"])
    resp_path = Path(state["team_app_resp_path"])
    payload = {"seq": next_seq, "cmd": action}
    if args_json:
        payload.update(json.loads(args_json))
    write_json_atomic(cmd_path, payload)

    deadline = time.time() + timeout
    while time.time() < deadline:
        response = team_app_response_for(resp_path, next_seq)
        if response is not None:
            return response
        time.sleep(0.2)
    raise TimeoutError(f"no Team App response for seq={next_seq} cmd={action}")


def launch_team_app(run_root: Path, state: dict, timeout: float) -> tuple[subprocess.Popen, dict]:
    cmd = [state["team_app_executable"]]
    env = os.environ.copy()
    env["WIZARD_TEAM_APP_AUTOMATION_PREFIX"] = state["team_app_automation_prefix"]
    env["WIZARD_TEAM_APP_HEADLESS_PROMPTS"] = "1"
    env["WIZARD_TEAM_APP_NO_ACTIVATE"] = "1"
    env["WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS"] = "1"
    env["WIZARD_TEAM_APP_TEMP_DIR"] = state["team_app_artifact_dir"]
    env["WIZARD_TEAM_APP_RUN_ARTIFACT_DIR"] = state["team_app_run_artifact_dir"]
    env["WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT"] = state["team_app_shared_run_root"]
    env.setdefault(
        "WIZARD_FAKE_AGENT_CAPTURE_PATH",
        str(Path(state["team_app_run_artifact_dir"]) / "fake_agent_capture.jsonl"),
    )
    env.setdefault("WIZARD_TEAM_APP_GEMINI_COMMAND", "python src/team_app/fake_gemini_headless.py")
    env.setdefault(
        "WIZARD_FAKE_GEMINI_CAPTURE_PATH",
        str(Path(state["team_app_run_artifact_dir"]) / "fake_gemini_capture.jsonl"),
    )

    stdout_path = run_root / "logs" / "launch.stdout.log"
    stderr_path = run_root / "logs" / "launch.stderr.log"
    with stdout_path.open("ab") as stdout_handle, stderr_path.open("ab") as stderr_handle:
        process = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdout=stdout_handle,
            stderr=stderr_handle,
            start_new_session=True,
        )

    deadline = time.time() + max(timeout, 0.1)
    last_error: Exception | None = None
    seq = team_app_sequence_base(state)
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Team App exited during startup with code {process.returncode}")
        seq += 1
        try:
            snapshot = send_team_app_request(state, seq, "snapshot", "", min(1.0, max(deadline - time.time(), 0.2)))
            state["last_request_seq"] = seq
            return process, {
                "launch_command": cmd,
                "detected_processes": [{"pid": process.pid, "command": state["team_app_executable"]}],
                "control_ready": snapshot.get("status") == "ok",
                "launch_snapshot": snapshot,
                "stdout_log": str(stdout_path),
                "stderr_log": str(stderr_path),
            }
        except TimeoutError as exc:
            last_error = exc
            time.sleep(0.2)
    raise TimeoutError(f"Team App did not become automation-ready: {last_error}")


def command_launch(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    state = load_state(run_root)
    suite = state.get("suite", "codex")
    if suite == "team-app":
        launched_at = time.time()
        process, result = launch_team_app(run_root, state, args.timeout)
        state["launch_pid"] = process.pid
        state["launched_at"] = launched_at
        state["launch_command"] = result["launch_command"]
        state["launch_stdout_path"] = result["stdout_log"]
        state["launch_stderr_path"] = result["stderr_log"]
        state["launch_detected_processes"] = result["detected_processes"]
        state["launch_control_ready"] = result["control_ready"]
        state["launch_control_state"] = result["launch_snapshot"]
        write_json(run_root / "state.json", state)
        print(json.dumps({
            "launch_pid": process.pid,
            "launch_command": result["launch_command"],
            "detected_processes": result["detected_processes"],
            "control_ready": result["control_ready"],
            "stdout_log": result["stdout_log"],
            "stderr_log": result["stderr_log"],
        }, indent=2))
        return 0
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

    if state.get("suite") == "team-app":
        next_seq = team_app_sequence_base(state) + 1
    else:
        next_seq = int(state.get("last_request_seq", 0)) + 1
    state["last_request_seq"] = next_seq
    write_json(run_root / "state.json", state)

    if state.get("suite") == "team-app":
        payload = send_team_app_request(state, next_seq, args.action, args.args_json, args.timeout)
    else:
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

    control_state = read_json_if_exists(run_root / "control" / STATE_FILE)
    response_tail = _tail_text(response_path, max_lines=8)
    raise TimeoutError(
        "no harness response for "
        f"seq={next_seq} action={action}; "
        f"control_state={json.dumps(control_state or {}, ensure_ascii=True)}; "
        f"response_tail={response_tail!r}"
    )


def wizard_suite_prompt() -> str:
    return (
        "Inspect the repo, create exactly three worker lanes, have each lane report progress once, "
        "then summarize the current state without editing files."
    )


def _wizard_state_from_response(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return {}
    result = payload.get("result", {})
    if not isinstance(result, dict):
        return {}
    state = result.get("state", {})
    return state if isinstance(state, dict) else {}


def _wizard_diagnostics_from_response(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return {}
    result = payload.get("result", {})
    if not isinstance(result, dict):
        return {}
    diagnostics = result.get("runtimeDiagnostics", {})
    return diagnostics if isinstance(diagnostics, dict) else {}


def _wizard_inspect_payload_from_response(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return {}
    result = payload.get("result", {})
    if not isinstance(result, dict):
        return {}
    inspect_payload = result.get("inspect", {})
    return inspect_payload if isinstance(inspect_payload, dict) else {}


def _wizard_terminal_texts_from_response(payload: dict) -> list[str]:
    result = payload.get("result", {}) if isinstance(payload, dict) else {}
    if not isinstance(result, dict):
        return []
    candidates: list[str] = []
    for container in (
        _wizard_inspect_payload_from_response(payload),
        result,
    ):
        terminal_map = container.get("terminals_by_agent", {}) if isinstance(container, dict) else {}
        if isinstance(terminal_map, dict):
            for value in terminal_map.values():
                text = str(value or "").strip()
                if text:
                    candidates.append(text)
    state = _wizard_state_from_response(payload)
    terminal_body = str(state.get("terminalBody", "") or "").strip()
    if terminal_body:
        candidates.append(terminal_body)
    return candidates


def _wizard_terminal_progress_seen(terminal_texts: list[str]) -> bool:
    for text in terminal_texts:
        lowered = text.lower()
        if (
            "\ncodex\n" in lowered
            or "\nexec\n" in lowered
            or " succeeded in " in lowered
            or " failed in " in lowered
            or "\ni'm " in lowered
            or "\ni’m " in lowered
        ):
            return True
    return False


def _flatten_agent_nodes(items: list[dict]) -> list[dict]:
    flattened: list[dict] = []
    stack = list(items)
    while stack:
        current = stack.pop(0)
        if not isinstance(current, dict):
            continue
        flattened.append(current)
        children = current.get("children", [])
        if isinstance(children, list):
            stack[0:0] = [child for child in children if isinstance(child, dict)]
    return flattened


def _wizard_worker_ids_from_state(state: dict) -> list[str]:
    agents = state.get("agents", [])
    if not isinstance(agents, list):
        return []
    worker_ids: list[str] = []
    for agent in _flatten_agent_nodes(agents):
        agent_id = str(agent.get("id", "")).strip()
        if agent_id.startswith("worker-"):
            worker_ids.append(agent_id)
    return worker_ids


def _wait_for_wizard_condition(
    run_root: Path,
    request_path: Path,
    response_path: Path,
    next_seq: int,
    timeout: float,
    condition: str,
) -> tuple[int, dict]:
    deadline = time.time() + timeout
    attempts = 0
    last_payload: dict = {}
    while time.time() < deadline:
        next_seq += 1
        attempts += 1
        payload = _send_request(
            run_root,
            request_path,
            response_path,
            next_seq,
            "inspectWizardState",
            "",
            max(2.0, min(timeout, 20.0)),
        )
        last_payload = payload
        state = _wizard_state_from_response(payload.get("payload", {}))
        diagnostics = _wizard_diagnostics_from_response(payload.get("payload", {}))
        worker_ids = _wizard_worker_ids_from_state(state)
        process_registry_ids = diagnostics.get("processRegistryIds", [])
        ready = False
        details: dict[str, object] = {
            "workerIds": worker_ids,
            "processRegistryIds": process_registry_ids if isinstance(process_registry_ids, list) else [],
            "connected": bool(state.get("connected")),
            "sessionTitle": state.get("sessionTitle", ""),
            "recentRestoreCount": len(state.get("recentRestoreSessions", []))
                if isinstance(state.get("recentRestoreSessions"), list) else 0,
            "selectedTerminalAgentId": state.get("selectedTerminalAgentId", ""),
        }
        if condition == "workers_ready":
            ready = (
                state.get("connected") is True
                and len(worker_ids) >= 3
                and isinstance(process_registry_ids, list)
                and len([entry for entry in process_registry_ids if str(entry).startswith("worker-")]) >= 3
            )
        elif condition == "worker_progress_ready":
            terminal_texts = _wizard_terminal_texts_from_response(payload.get("payload", {}))
            progress_seen = _wizard_terminal_progress_seen(terminal_texts)
            details["terminalProgressSeen"] = progress_seen
            details["terminalTextCount"] = len(terminal_texts)
            ready = state.get("connected") is True and progress_seen
        elif condition == "restore_ready":
            ready = (
                state.get("connected") is True
                and bool(state.get("sessionTitle"))
                and isinstance(state.get("recentRestoreSessions"), list)
                and len(state.get("recentRestoreSessions")) > 0
            )
        else:
            raise ValueError(f"unsupported wizard wait condition: {condition}")
        if ready:
            return next_seq, {
                "status": "ok",
                "seq": next_seq,
                "action": "waitForWizardCondition",
                "payload": {
                    "executed": "wizard-wait-condition",
                    "condition": condition,
                    "attempts": attempts,
                    "result": details,
                },
            }
        time.sleep(0.5)

    return next_seq, {
        "status": "error",
        "seq": next_seq,
        "action": "waitForWizardCondition",
        "payload": {
            "executed": "wizard-wait-condition",
            "condition": condition,
            "attempts": attempts,
            "result": {
                "connected": bool(_wizard_state_from_response(last_payload.get("payload", {})).get("connected")),
                "lastPayload": last_payload,
            },
        },
        "error": f"Timed out waiting for wizard condition: {condition}",
    }


def suite_requests_for(suite: str, state: dict | None = None) -> list[tuple[str, str]]:
    if suite == "wizard":
        wizard_launcher = str((state or {}).get("wizard_launcher", "") or "").strip()
        wizard_model = str((state or {}).get("wizard_model", "") or "").strip()
        wizard_reasoning_effort = str((state or {}).get("wizard_reasoning_effort", "") or "").strip()
        startup_profile_step: list[tuple[str, str]] = []
        if wizard_launcher or wizard_model or wizard_reasoning_effort:
            startup_profile_step.append(("setWizardStartupProfile", json.dumps({
                **({"launcherPreset": wizard_launcher, "command": wizard_launcher} if wizard_launcher else {}),
                **({"model": wizard_model} if wizard_model else {}),
                **({"reasoningEffort": wizard_reasoning_effort} if wizard_reasoning_effort else {}),
                "dangerousMode": True,
            })))
        return [
            ("openWizardShell", ""),
            ("launchWizardRuntime", ""),
            ("refreshWizardShell", ""),
            *startup_profile_step,
            ("startWizardSession", json.dumps({
                "prompt": wizard_suite_prompt(),
            })),
            ("waitForWizardCondition", json.dumps({
                "condition": "workers_ready",
            })),
            ("inspectWizardState", ""),
            ("sendWizardFollowUp", json.dumps({
                "prompt": "Keep the same three lanes, then summarize the current state in one paragraph.",
            })),
            ("selectWizardFirstWorkerAgent", ""),
            ("sendWizardTerminalText", json.dumps({
                "text": "status from selected worker",
            })),
            ("waitForWizardCondition", json.dumps({
                "condition": "worker_progress_ready",
            })),
            ("inspectWizardState", ""),
            ("setWizardTerminalTrace", json.dumps({
                "enabled": True,
            })),
            ("forceWizardOversight", ""),
            ("runWizardHealthSweep", ""),
            ("flushWizardSnapshot", ""),
            ("inspectWizardState", ""),
            ("closeWizardRuntime", ""),
            ("restoreLatestWizardSession", ""),
            ("waitForWizardCondition", json.dumps({
                "condition": "restore_ready",
            })),
            ("inspectWizardState", ""),
            ("sendWizardFollowUp", json.dumps({
                "prompt": "Continue the restored session and summarize the current recovery state.",
            })),
            ("sendWizardTerminalText", json.dumps({
                "text": "status after restore",
            })),
            ("inspectWizardState", ""),
            ("inspectWizardShellPresentation", ""),
            ("executeCommand", json.dumps({
                "command": "wizard-erasmus.openSelectedAgentTerminal",
            })),
            ("executeCommand", json.dumps({
                "command": "wizard-erasmus.inspectAgentTerminal",
            })),
            ("inspectWizardSessionTree", ""),
            ("executeCommand", json.dumps({
                "command": "wizard-erasmus.showAttentionAgents",
            })),
            ("inspectWizardSessionTree", ""),
            ("executeCommand", json.dumps({
                "command": "wizard-erasmus.showAllAgents",
            })),
            ("invokeWizardTreePrimaryAction", json.dumps({
                "contextValue": "wizard-agent",
            })),
            ("invokeWizardTreePrimaryAction", json.dumps({
                "contextValue": "wizard-active-instance",
            })),
            ("invokeWizardTreePrimaryAction", json.dumps({
                "contextValue": "wizard-restore",
            })),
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
            ("snapshot", ""),
            ("inspect", ""),
        ]
    raise ValueError(f"unsupported suite: {suite}")


def _path_within_root(candidate: str, root: Path) -> bool:
    if not candidate:
        return False
    try:
        Path(candidate).resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


def validate_suite_results(run_root: Path, suite: str, results: list[dict]) -> dict[str, object]:
    if suite != "wizard":
        return {"ok": True}

    inspect_results = [
        item for item in results
        if item.get("action") == "inspectWizardState"
        and item.get("payload", {}).get("executed") == "wizard-erasmus.inspectState"
    ]
    if not inspect_results:
        return {
            "ok": False,
            "reason": "missing wizard inspectState result",
        }

    presentation_result = next(
        (
            item for item in results
            if item.get("action") == "inspectWizardShellPresentation"
            and item.get("payload", {}).get("executed") == "wizard-erasmus.inspectShellPresentation"
        ),
        None,
    )
    if presentation_result is None:
        return {
            "ok": False,
            "reason": "missing wizard inspectShellPresentation result",
        }

    tree_result = next(
        (
            item for item in results
            if item.get("action") == "inspectWizardSessionTree"
            and item.get("payload", {}).get("executed") == "wizard-erasmus.inspectSessionTree"
        ),
        None,
    )
    if tree_result is None:
        return {
            "ok": False,
            "reason": "missing wizard inspectSessionTree result",
        }

    agent_terminal_result = next(
        (
            item for item in results
            if item.get("action") == "executeCommand"
            and item.get("payload", {}).get("executed") == "wizard-erasmus.inspectAgentTerminal"
        ),
        None,
    )
    if agent_terminal_result is None:
        return {
            "ok": False,
            "reason": "missing wizard inspectAgentTerminal result",
        }

    wait_results = [
        item for item in results
        if item.get("action") == "waitForWizardCondition"
        and item.get("payload", {}).get("executed") == "wizard-wait-condition"
    ]
    workers_wait_ok = any(
        item.get("status") == "ok"
        and item.get("payload", {}).get("condition") == "workers_ready"
        for item in wait_results
    )
    restore_wait_ok = any(
        item.get("status") == "ok"
        and item.get("payload", {}).get("condition") == "restore_ready"
        for item in wait_results
    )

    def state_from(item: dict) -> dict:
        result = item.get("payload", {}).get("result", {})
        return result.get("state", {}) if isinstance(result, dict) else {}

    def diagnostics_from(item: dict) -> dict:
        result = item.get("payload", {}).get("result", {})
        return result.get("runtimeDiagnostics", {}) if isinstance(result, dict) else {}

    def inspect_result_from(item: dict) -> dict:
        result = item.get("payload", {}).get("result", {})
        return result if isinstance(result, dict) else {}

    def worker_ids(state: dict) -> list[str]:
        agents = state.get("agents", [])
        if not isinstance(agents, list):
            return []
        worker_agent_ids: list[str] = []
        for entry in agents:
            if not isinstance(entry, dict):
                continue
            agent_id = str(entry.get("id", "") or "")
            if agent_id.startswith("worker-"):
                worker_agent_ids.append(agent_id)
        return worker_agent_ids

    def local_process_worker_ids(state: dict) -> list[str]:
        agents = state.get("agents", [])
        if not isinstance(agents, list):
            return []
        local_ids: list[str] = []
        for entry in agents:
            if not isinstance(entry, dict):
                continue
            agent_id = str(entry.get("id", "") or "")
            backend = str(entry.get("backend", "") or "")
            if agent_id.startswith("worker-") and backend == "local-process":
                local_ids.append(agent_id)
        return local_ids

    def running_local_worker_count(state: dict) -> int:
        agents = state.get("agents", [])
        if not isinstance(agents, list):
            return 0
        count = 0
        for entry in agents:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("backend", "") or "") == "local-process" and str(entry.get("approvalState", "") or "") == "running locally":
                count += 1
        return count

    def waiting_local_worker_count(state: dict) -> int:
        agents = state.get("agents", [])
        if not isinstance(agents, list):
            return 0
        count = 0
        for entry in agents:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("backend", "") or "") == "local-process" and entry.get("waitingForServer") is True:
                count += 1
        return count

    def live_worker_score(item: dict) -> tuple[int, int, int]:
        state = state_from(item)
        return (
            running_local_worker_count(state),
            waiting_local_worker_count(state),
            len(local_process_worker_ids(state)),
            int(str(state.get("selectedTerminalAgentId", "") or "").startswith("worker-")),
        )

    live_worker_result = max(inspect_results, key=live_worker_score)
    live_worker_state = state_from(live_worker_result)
    live_worker_diagnostics = diagnostics_from(live_worker_result)
    state = state_from(inspect_results[-1])
    final_diagnostics = diagnostics_from(inspect_results[-1])
    runtime_diagnostics = final_diagnostics or live_worker_diagnostics
    runtime_mode = state.get("runtimeMode")
    runtime_mode_ok = runtime_mode in {"extension", "console", "standalone"}
    terminal_trace_enabled = bool(state.get("terminalShowLowSignal"))
    selected_terminal_ok = any(
        str(state_from(item).get("selectedTerminalAgentId", "") or "").startswith("worker-")
        for item in inspect_results
    )
    local_worker_count = len(local_process_worker_ids(live_worker_state))
    waiting_local_workers = waiting_local_worker_count(live_worker_state)
    running_local_workers_ok = (running_local_worker_count(live_worker_state) + waiting_local_workers) >= 3
    worker_process_registry = live_worker_diagnostics.get("processRegistryIds", [])
    if not isinstance(worker_process_registry, list) or not worker_process_registry:
        worker_process_registry = runtime_diagnostics.get("processRegistryIds", [])
    worker_process_registry_ok = isinstance(worker_process_registry, list) and len(worker_process_registry) >= 3
    worker_processes_match_state = (
        worker_process_registry_ok
        and set(local_process_worker_ids(live_worker_state)).issubset(set(str(item) for item in worker_process_registry))
    )
    presentation_payload = presentation_result.get("payload", {}).get("result", {})
    presentation = presentation_payload.get("presentation", {})
    rendered_summary = presentation_payload.get("renderedHtmlSummary", {})
    shell_view_resolved = bool(presentation_payload.get("viewResolved"))
    rendered_html_length = int(presentation_payload.get("renderedHtmlLength", 0) or 0)
    startup_panel_ok = bool(presentation.get("hasStartupPanel"))
    startup_launcher_present = bool(presentation.get("startupLauncherPreset"))
    startup_launcher_codex_ok = (
        runtime_mode not in {"extension", "console"}
        or str(presentation.get("startupLauncherPreset", "") or "").strip().lower() == "codex"
    )
    in_editor_launch_labels_ok = (
        runtime_mode not in {"extension", "console"}
        or (
            bool(presentation.get("prefersInEditorShell"))
            and presentation.get("primaryLaunchLabel") == "Start In-Editor Runtime"
            and (
                (
                    runtime_mode == "extension"
                    and presentation.get("runtimeModeLabel") == "in-editor extension runtime"
                    and presentation.get("secondaryLaunchLabel") == "Attach Local Session"
                )
                or (
                    runtime_mode == "console"
                    and presentation.get("runtimeModeLabel") == "in-editor console runtime"
                    and presentation.get("secondaryLaunchLabel") == "Start Additional In-Editor Runtime"
                )
            )
        )
    )
    terminal_selector_ok = bool(presentation.get("hasTerminalSelector")) and int(
        presentation.get("terminalSelectableCount", 0) or 0
    ) >= 1
    rendered_html_summary_ok = all(bool(rendered_summary.get(key)) for key in (
        "hasHeroSection",
        "hasRuntimeToolbar",
        "hasRuntimeGuidanceSection",
        "hasStartupDefaultsSection",
        "hasStartupLauncherHelp",
        "hasPromptSection",
        "hasChatSection",
        "hasSummarySection",
        "hasHealthRecoverySection",
        "hasRecoveryQueueDetail",
        "hasTerminalSection",
        "hasPrimaryLaunchControl",
        "hasSecondaryLaunchControl",
        "showsRuntimeModeLabel",
        "showsGuidanceStatusSnippet",
        "showsGuidanceNextActionSnippet",
        "showsGuidanceRecoverySnippet",
    ))
    rendered_terminal_selector_ok = (
        not terminal_selector_ok
        or bool(rendered_summary.get("hasTerminalSelectorControl"))
    )
    live_lane_cards_ok = bool(rendered_summary.get("hasLiveLaneCards")) and max(
        int(rendered_summary.get("liveLaneCardCount", 0) or 0),
        int(presentation.get("liveLaneCount", 0) or 0),
    ) >= 3
    live_lane_assignments_ok = bool(rendered_summary.get("showsLiveLaneAssignments"))
    live_lane_focus_controls_ok = bool(rendered_summary.get("hasLiveLaneFocusControls")) and int(
        rendered_summary.get("liveLaneTerminalShortcutCount", 0) or 0
    ) >= 1
    rendered_content_evidence_ok = int(rendered_summary.get("contentEvidenceCount", 0) or 0) >= 2
    rendered_terminal_lane_ok = (
        not selected_terminal_ok
        or bool(rendered_summary.get("showsSelectedTerminalAgent"))
    )
    agent_terminal_payload = agent_terminal_result.get("payload", {}).get("result", {})
    agent_terminal_open_ok = bool(agent_terminal_payload.get("open"))
    agent_terminal_visible_ok = bool(agent_terminal_payload.get("visible"))
    agent_terminal_mode_ok = str(agent_terminal_payload.get("mode", "") or "") in {"local-live", "relay", "fixed-local"}
    agent_terminal_agent_ok = (
        not selected_terminal_ok
        or str(agent_terminal_payload.get("agentId", "") or "").startswith("worker-")
    )
    agent_terminal_controls_ok = bool(
        agent_terminal_payload.get("canSendInput")
        and agent_terminal_payload.get("canRefresh")
        and agent_terminal_payload.get("canToggleTrace")
    )
    chat_panel_ok = bool(presentation.get("hasChatPanel")) and (
        bool(presentation.get("chatHasContent")) or bool(presentation.get("chatPlaceholderVisible"))
    )
    summary_panel_ok = bool(presentation.get("hasSummaryPanel")) and (
        bool(presentation.get("summaryHasContent")) or bool(presentation.get("summaryPlaceholderVisible"))
    )
    terminal_panel_ok = bool(presentation.get("hasTerminalPanel")) and (
        bool(presentation.get("terminalHasContent")) or bool(presentation.get("terminalPlaceholderVisible"))
    )
    terminal_texts = []
    for payload in (
        live_worker_result.get("payload", {}),
        inspect_results[-1].get("payload", {}),
    ):
        terminal_texts.extend(text.lower() for text in _wizard_terminal_texts_from_response(payload))
    stdin_wait_banner_seen = any("reading additional input from stdin" in text for text in terminal_texts)
    terminal_progress_seen = _wizard_terminal_progress_seen(terminal_texts)
    stdin_wait_banner_ok = (not stdin_wait_banner_seen) or terminal_progress_seen
    meaningful_shell_content = any(bool(presentation.get(key)) for key in (
        "chatHasContent",
        "summaryHasContent",
        "terminalHasContent",
    ))
    tree_payload = tree_result.get("payload", {}).get("result", {})
    tree_filter_payload = next(
        (
            item.get("payload", {}).get("result", {})
            for item in results
            if item.get("action") == "inspectWizardSessionTree"
            and item.get("seq", 0) > tree_result.get("seq", 0)
        ),
        {},
    )
    root_items = tree_payload.get("rootItems", [])
    tree_root_ok = any(
        isinstance(entry, dict)
        and entry.get("contextValue") == "wizard-session-root"
        and entry.get("label")
        for entry in root_items
    )
    attention_filter_expected = any(
        entry.get("action") == "executeCommand"
        and entry.get("payload", {}).get("command") == "wizard-erasmus.showAttentionAgents"
        for entry in results
    )
    attention_filter_ok = True
    if attention_filter_expected:
        attention_filter_ok = bool(tree_filter_payload) and (
            tree_filter_payload.get("agentFilter") == "attention"
            or any(
                isinstance(entry, dict)
                and entry.get("label") == "Needs Attention"
                for entry in tree_filter_payload.get("rootItems", [])
            )
        )
    tree_agents_ok = any(
        isinstance(entry, dict)
        and entry.get("contextValue") == "wizard-agent"
        for entry in tree_payload.get("agents", [])
    )
    tree_active_instances_ok = any(
        isinstance(entry, dict)
        and entry.get("contextValue") == "wizard-active-instance"
        for entry in tree_payload.get("activeInstances", [])
    )
    session_summary = tree_payload.get("session", {})
    tree_session_summary_ok = isinstance(session_summary, dict) and bool(session_summary.get("description"))
    active_instances = state.get("activeInstances", [])
    tree_session_matches_shell = isinstance(session_summary, dict) and (
        session_summary.get("label") == presentation.get("sessionTitle")
    )
    tree_active_count_matches_shell = (
        isinstance(tree_payload.get("activeInstances", []), list)
        and len(tree_payload.get("activeInstances", [])) == int(state.get("activeInstanceCount", len(active_instances)) or 0)
    )
    selected_agent_title = str(presentation.get("selectedAgentTitle", "") or "").strip().lower()
    tree_selected_agent_visible = not selected_agent_title or any(
        isinstance(entry, dict)
        and str(entry.get("label", "")).strip().lower() == selected_agent_title
        for entry in tree_payload.get("agents", [])
    )
    harness_root = (run_root / "team-app").resolve()
    harness_local_instance = any(
        isinstance(entry, dict) and any(
            isinstance(entry.get(key), str) and _path_within_root(entry.get(key), harness_root)
            for key in ("artifact_dir", "cmd_path", "resp_path", "events_path", "run_artifact_dir")
        )
        for entry in active_instances
    )
    required_runtime_actions = (
        "forceWizardOversight",
        "runWizardHealthSweep",
        "flushWizardSnapshot",
        "closeWizardRuntime",
        "restoreLatestWizardSession",
    )
    runtime_actions_ok = all(
        any(
            item.get("action") == action
            and item.get("status") == "ok"
            and isinstance(item.get("payload"), dict)
            and item["payload"].get("executed")
            for item in results
        )
        for action in required_runtime_actions
    )
    close_runtime_result = next(
        (item for item in results if item.get("action") == "closeWizardRuntime"),
        None,
    )
    restore_latest_result = next(
        (item for item in results if item.get("action") == "restoreLatestWizardSession"),
        None,
    )
    close_runtime_state = (
        close_runtime_result.get("payload", {}).get("result", {})
        if isinstance(close_runtime_result, dict)
        else {}
    )
    if isinstance(close_runtime_state, dict) and isinstance(close_runtime_state.get("state"), dict):
        close_runtime_state = close_runtime_state.get("state", {})
    restore_runtime_state = (
        restore_latest_result.get("payload", {}).get("result", {})
        if isinstance(restore_latest_result, dict)
        else {}
    )
    close_runtime_state_ok = isinstance(close_runtime_state, dict) and (
        close_runtime_state.get("connected") is False
        and bool(close_runtime_state.get("statusLine"))
    )
    restore_runtime_state_ok = isinstance(restore_runtime_state, dict) and (
        restore_runtime_state.get("connected") is True
        and bool(restore_runtime_state.get("sessionTitle"))
    )
    tree_primary_actions = [
        item for item in results
        if item.get("action") == "invokeWizardTreePrimaryAction"
        and item.get("status") == "ok"
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("executed") == "wizard-tree-primary-action"
    ]
    tree_agent_action_ok = any(
        item.get("payload", {}).get("sourceContextValue") == "wizard-agent"
        and item.get("payload", {}).get("sourceCommand") == "wizard-erasmus.focusAgent"
        for item in tree_primary_actions
    )
    tree_instance_action_ok = any(
        item.get("payload", {}).get("sourceContextValue") == "wizard-active-instance"
        and item.get("payload", {}).get("sourceCommand") == "wizard-erasmus.attachActiveInstance"
        for item in tree_primary_actions
    )
    tree_restores_ok = any(
        isinstance(entry, dict)
        and entry.get("contextValue") == "wizard-restore"
        for entry in tree_payload.get("restores", [])
    )
    tree_restore_action_ok = any(
        item.get("payload", {}).get("sourceContextValue") == "wizard-restore"
        and item.get("payload", {}).get("sourceCommand") == "wizard-erasmus.restoreSessionFromEntry"
        for item in tree_primary_actions
    )
    restored_session_visible = (
        any(
            isinstance(state_from(item).get("recentRestoreSessions"), list)
            and len(state_from(item).get("recentRestoreSessions", [])) > 0
            for item in inspect_results
        )
        or int(presentation.get("recentRestoreCount", 0) or 0) > 0
    )
    persisted_session_paths = runtime_diagnostics.get("persistedSessionPaths", [])
    persisted_snapshot_ok = isinstance(persisted_session_paths, list) and any(
        isinstance(entry, str) and _path_within_root(entry, harness_root)
        for entry in persisted_session_paths
    )
    select_first_worker_result = next(
        (item for item in results if item.get("action") == "selectWizardFirstWorkerAgent"),
        None,
    )
    select_first_worker_ok = (
        isinstance(select_first_worker_result, dict)
        and select_first_worker_result.get("status") == "ok"
        and str(select_first_worker_result.get("payload", {}).get("agentId", "")).startswith("worker-")
    )
    start_session_ok = any(
        item.get("action") == "startWizardSession"
        and item.get("status") == "ok"
        and item.get("payload", {}).get("result", {}).get("accepted") is True
        for item in results
    )
    follow_up_count = sum(
        1
        for item in results
        if item.get("action") == "sendWizardFollowUp"
        and item.get("status") == "ok"
        and item.get("payload", {}).get("result", {}).get("accepted") is True
    )
    follow_up_ok = follow_up_count >= 2
    recent_result_summary = str(state.get("recentResultSummary", "") or "").strip().lower()
    last_activity_event = str(state.get("lastActivityEvent", "") or "").strip().lower()
    intentional_shutdown_noise_ok = not (
        "worker-" in recent_result_summary
        and " error" in recent_result_summary
        and last_activity_event == "worker_failed"
    )
    return {
        "ok": (
            workers_wait_ok
            and restore_wait_ok
            and runtime_mode_ok
            and terminal_trace_enabled
            and selected_terminal_ok
            and start_session_ok
            and follow_up_ok
            and select_first_worker_ok
            and local_worker_count >= 3
            and running_local_workers_ok
            and worker_process_registry_ok
            and worker_processes_match_state
            and persisted_snapshot_ok
            and harness_local_instance
            and runtime_actions_ok
            and shell_view_resolved
            and rendered_html_length > 0
            and startup_panel_ok
            and startup_launcher_present
            and startup_launcher_codex_ok
            and in_editor_launch_labels_ok
            and terminal_selector_ok
            and rendered_html_summary_ok
            and live_lane_cards_ok
            and live_lane_assignments_ok
            and live_lane_focus_controls_ok
            and rendered_terminal_selector_ok
            and rendered_content_evidence_ok
            and rendered_terminal_lane_ok
            and agent_terminal_open_ok
            and agent_terminal_visible_ok
            and agent_terminal_mode_ok
            and agent_terminal_agent_ok
            and agent_terminal_controls_ok
            and chat_panel_ok
            and summary_panel_ok
            and terminal_panel_ok
            and stdin_wait_banner_ok
            and meaningful_shell_content
            and tree_root_ok
            and attention_filter_ok
            and tree_agents_ok
            and tree_active_instances_ok
            and tree_session_summary_ok
            and tree_session_matches_shell
            and tree_active_count_matches_shell
            and tree_selected_agent_visible
            and tree_agent_action_ok
            and tree_instance_action_ok
            and tree_restores_ok
            and tree_restore_action_ok
            and restored_session_visible
            and close_runtime_state_ok
            and restore_runtime_state_ok
            and intentional_shutdown_noise_ok
        ),
        "workers_wait_ok": workers_wait_ok,
        "restore_wait_ok": restore_wait_ok,
        "actual_runtime_mode": state.get("runtimeMode", ""),
        "runtime_mode_ok": runtime_mode_ok,
        "terminal_trace_enabled": terminal_trace_enabled,
        "selected_terminal_ok": selected_terminal_ok,
        "start_session_ok": start_session_ok,
        "follow_up_ok": follow_up_ok,
        "select_first_worker_ok": select_first_worker_ok,
        "local_worker_count": local_worker_count,
        "running_local_workers_ok": running_local_workers_ok,
        "waiting_local_worker_count": waiting_local_workers,
        "worker_process_registry_ok": worker_process_registry_ok,
        "worker_processes_match_state": worker_processes_match_state,
        "persisted_snapshot_ok": persisted_snapshot_ok,
        "shell_view_resolved": shell_view_resolved,
        "rendered_html_length": rendered_html_length,
        "startup_panel_ok": startup_panel_ok,
        "startup_launcher_present": startup_launcher_present,
        "startup_launcher_codex_ok": startup_launcher_codex_ok,
        "in_editor_launch_labels_ok": in_editor_launch_labels_ok,
        "terminal_selector_ok": terminal_selector_ok,
        "rendered_html_summary_ok": rendered_html_summary_ok,
        "live_lane_cards_ok": live_lane_cards_ok,
        "live_lane_assignments_ok": live_lane_assignments_ok,
        "live_lane_focus_controls_ok": live_lane_focus_controls_ok,
        "rendered_terminal_selector_ok": rendered_terminal_selector_ok,
        "rendered_content_evidence_ok": rendered_content_evidence_ok,
        "rendered_terminal_lane_ok": rendered_terminal_lane_ok,
        "agent_terminal_open_ok": agent_terminal_open_ok,
        "agent_terminal_visible_ok": agent_terminal_visible_ok,
        "agent_terminal_mode_ok": agent_terminal_mode_ok,
        "agent_terminal_agent_ok": agent_terminal_agent_ok,
        "agent_terminal_controls_ok": agent_terminal_controls_ok,
        "chat_panel_ok": chat_panel_ok,
        "summary_panel_ok": summary_panel_ok,
        "terminal_panel_ok": terminal_panel_ok,
        "stdin_wait_banner_seen": stdin_wait_banner_seen,
        "terminal_progress_seen": terminal_progress_seen,
        "stdin_wait_banner_ok": stdin_wait_banner_ok,
        "meaningful_shell_content": meaningful_shell_content,
        "tree_root_ok": tree_root_ok,
        "attention_filter_ok": attention_filter_ok,
        "tree_agents_ok": tree_agents_ok,
        "tree_active_instances_ok": tree_active_instances_ok,
        "tree_session_summary_ok": tree_session_summary_ok,
        "tree_session_matches_shell": tree_session_matches_shell,
        "tree_active_count_matches_shell": tree_active_count_matches_shell,
        "tree_selected_agent_visible": tree_selected_agent_visible,
        "tree_agent_action_ok": tree_agent_action_ok,
        "tree_instance_action_ok": tree_instance_action_ok,
        "tree_restores_ok": tree_restores_ok,
        "tree_restore_action_ok": tree_restore_action_ok,
        "restored_session_visible": restored_session_visible,
        "harness_local_instance": harness_local_instance,
        "runtime_actions_ok": runtime_actions_ok,
        "close_runtime_state_ok": close_runtime_state_ok,
        "restore_runtime_state_ok": restore_runtime_state_ok,
        "intentional_shutdown_noise_ok": intentional_shutdown_noise_ok,
        "recent_result_summary": state.get("recentResultSummary", ""),
        "last_activity_event": state.get("lastActivityEvent", ""),
        "active_instance_count": len(active_instances) if isinstance(active_instances, list) else 0,
    }


def command_smoke_control(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    request_path = run_root / "control" / "request.json"
    response_path = run_root / "control" / "responses.jsonl"
    state = load_state(run_root)

    if state.get("suite") == "team-app":
        base_seq = team_app_sequence_base(state)
        snapshot = send_team_app_request(state, base_seq + 1, "snapshot", "", args.timeout)
        inspect = send_team_app_request(state, base_seq + 2, "inspect", "", args.timeout)
        state["last_request_seq"] = base_seq + 2
        write_json(run_root / "state.json", state)
        print(json.dumps({
            "snapshot": snapshot,
            "inspect": inspect,
        }, indent=2))
        return 0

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
    suite = state.get("suite", "codex")

    base_seq = team_app_sequence_base(state) if suite == "team-app" else int(state.get("last_request_seq", 0))
    steps = suite_requests_for(suite, state) if suite == "team-app" else [
        ("ping", ""),
        *suite_requests_for(suite, state),
    ]
    results = []
    next_seq = base_seq
    for action, args_json in steps:
        if suite == "team-app":
            next_seq += 1
            results.append(send_team_app_request(state, next_seq, action, args_json, args.timeout))
        elif suite == "wizard" and action == "waitForWizardCondition":
            args_payload = json.loads(args_json) if args_json else {}
            condition = str(args_payload.get("condition", "")).strip()
            next_seq, result = _wait_for_wizard_condition(
                run_root,
                request_path,
                response_path,
                next_seq,
                args.timeout,
                condition,
            )
            results.append(result)
        else:
            next_seq += 1
            results.append(_send_request(run_root, request_path, response_path, next_seq, action, args_json, args.timeout))
    state["last_request_seq"] = next_seq
    write_json(run_root / "state.json", state)
    validation = validate_suite_results(run_root, suite, results)
    print(json.dumps({
        "suite": suite,
        "steps": results,
        "validation": validation,
    }, indent=2))
    return 0 if validation.get("ok", True) else 2


def command_teardown(args: argparse.Namespace) -> int:
    run_root = Path(args.run_root).resolve()
    try:
        state = load_state(run_root)
    except FileNotFoundError:
        state = None
    if state is not None:
        suite = state.get("suite", "codex")
        if suite == "team-app":
            processes = [{"pid": int(state.get("launch_pid", 0)), "command": state.get("team_app_executable", "")}] if state.get("launch_pid") else []
        else:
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
            if suite == "team-app":
                live = [{"pid": int(state["launch_pid"])}] if state.get("launch_pid") and process_is_alive(int(state["launch_pid"])) else []
            else:
                live = matching_vscode_processes(state["user_data_dir"])
            if not live:
                break
            time.sleep(0.2)
        if suite == "team-app":
            remaining = [{"pid": int(state["launch_pid"])}] if state.get("launch_pid") and process_is_alive(int(state["launch_pid"])) else []
        else:
            remaining = matching_vscode_processes(state["user_data_dir"])
        for process in reversed(remaining):
            pid = int(process["pid"])
            if not process_is_alive(pid):
                continue
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                continue
            except PermissionError:
                continue
        if suite == "team-app":
            still_live = bool(state.get("launch_pid")) and process_is_alive(int(state["launch_pid"]))
        else:
            still_live = bool(matching_vscode_processes(state["user_data_dir"]))
        if still_live:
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
    prepare.add_argument("--wizard-launcher", default="", help="Optional Wizard launcher preset/command for the wizard suite, for example codex or claude.")
    prepare.add_argument("--wizard-model", default="", help="Optional Wizard model override for the wizard suite.")
    prepare.add_argument("--wizard-reasoning-effort", default="", help="Optional Wizard reasoning effort override for the wizard suite.")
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
