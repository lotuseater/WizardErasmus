#!/usr/bin/env python3
from __future__ import annotations

import argparse
import html
import json
import os
import re
import socket
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_DIR = REPO_ROOT / "src" / "mcp"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from wizard_binary import resolve_binary_path, resolve_config_path


REPORT_ROOT = REPO_ROOT / "artifacts" / "dab_proof"
BROWSER_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "dab" / "browser_proof.html"
MCP_CONFIG_PATH = REPO_ROOT / ".mcp.json"
BROWSER_AI_HAND_ROOT = Path.home() / "Documents" / "GitHub" / "Browser_AI_Hand"
DEFAULT_BROWSER_CDP_PORT = 9224
DEFAULT_CHROME_PROFILE_DIR = "Default"
DEFAULT_GMAIL_URL = "https://mail.google.com/mail/u/0/#inbox"
VCVARS64_CANDIDATES = (
    Path(r"C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat"),
    Path(r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"),
    Path(r"C:\Program Files\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"),
)
DEFAULT_VCVARS64 = next((path for path in VCVARS64_CANDIDATES if path.exists()), VCVARS64_CANDIDATES[0])


@dataclass
class StepResult:
    name: str
    tool: str
    arguments: dict[str, Any]
    ok: bool
    summary: str
    structured: dict[str, Any] | list[Any] | None = None
    screenshot: str = ""
    ocr_text: str = ""


@dataclass
class ScenarioResult:
    scenario_id: str
    title: str
    mode: str
    suite: str = "generic"
    prompt: str = ""
    auto_triggered: bool = False
    target_title: str = ""
    target_hwnd: int = 0
    inner_harness_used: bool = False
    status: str = "pending"
    steps: list[StepResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    trace_path: str = ""
    replay_path: str = ""


SCENARIOS: dict[str, dict[str, Any]] = {
    "notepadpp": {
        "title": "Notepad++ Live Proof",
        "suite": "generic",
        "kind": "live",
        "launch": [],
        "window_regex": r".*Notepad\+\+",
        "text_input": "Wizard DAB smoke",
        "combo_shortcut": "select_all",
        "replacement_text": "Wizard DAB replacement smoke",
        "allowed_apps": ["Notepad++"],
        "close_keys": "%{F4}",
        "process_names": ["notepad++"],
    },
    "calculator": {
        "title": "Calculator Live Proof",
        "suite": "generic",
        "kind": "live",
        "launch": ["calc.exe"],
        "window_regex": r"Calculator|Калькулятор",
        "key_sequence": ["7", "{+}", "5", "="],
        "advanced_shortcuts": [
            "calculator_scientific",
            "calculator_programmer",
            "calculator_date",
            "calculator_standard",
        ],
        "allowed_apps": ["Calculator", "Калькулятор"],
        "close_keys": "%{F4}",
        "process_names": ["CalculatorApp", "ApplicationFrameHost"],
    },
    "paint": {
        "title": "Paint Robot Live Proof",
        "suite": "generic",
        "kind": "live",
        "launch": ["mspaint.exe"],
        "window_regex": r"Paint|Малюнок|Безымянный - Paint|Untitled - Paint",
        "prefer_static_regex": True,
        "allowed_apps": ["Paint", "Малюнок"],
        "close_keys": "%{F4}",
        "process_names": ["mspaint"],
    },
    "terminal": {
        "title": "Windows Terminal Live Proof",
        "suite": "generic",
        "kind": "live",
        "launch": [
            "wt.exe",
            "--title",
            "Wizard DAB Proof",
            "powershell",
            "-NoExit",
            "-Command",
            "Write-Host 'Wizard DAB Proof';"
        ],
        "window_regex": r"Wizard DAB Proof|Windows Terminal",
        "navigation_target": "command_palette",
        "send_shortcut": "escape",
        "allowed_apps": ["Windows Terminal", "WindowsTerminal", "powershell"],
        "close_keys": "%{F4}",
        "process_names": ["WindowsTerminal", "wt", "powershell"],
    },
    "team_app_powershell": {
        "title": "Team App PowerShell Fallback Proof",
        "suite": "generic",
        "kind": "live",
        "launch": [
            "wt.exe",
            "--title",
            "Wizard Team App PowerShell Proof",
            "powershell",
            "-NoExit",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(REPO_ROOT / "scripts" / "team_app_ps.ps1"),
            "-DryRun",
            "-SelfTest",
            "-Prompt",
            "DAB visual proof task",
        ],
        "window_regex": r"Wizard Team App PowerShell Proof|Team App PowerShell|Windows Terminal",
        "prefer_static_regex": True,
        "navigation_target": "command_palette",
        "send_shortcut": "powershell_clear",
        "allowed_apps": ["Windows Terminal", "WindowsTerminal", "powershell"],
        "close_keys": "%{F4}",
        "process_names": ["WindowsTerminal", "wt", "powershell"],
    },
    "explorer": {
        "title": "File Explorer Live Proof",
        "suite": "generic",
        "kind": "live",
        "launch": ["explorer.exe", str(REPO_ROOT / "docs")],
        "window_regex": r"File Explorer|Файловий провідник|docs",
        "allowed_apps": ["File Explorer", "Файловий провідник", "docs"],
        "close_keys": "%{F4}",
        "process_names": ["explorer"],
    },
    "browser": {
        "title": "Browser Live Proof",
        "suite": "generic",
        "kind": "live",
        "launch": [],
        "window_regex": r"(Wizard DAB Browser Proof.*(Chrome|Edge))|((Chrome|Edge).*(Wizard DAB Browser Proof))",
        "prefer_static_regex": True,
        "click_sequence": ["Primary Action"],
        "primary_click_point": {"x": 130, "y": 190},
        "focus_input_point": {"x": 120, "y": 305},
        "text_input": "browser smoke",
        "combo_shortcut": "select_all",
        "replacement_text": "browser combo smoke",
        "post_shortcut": "browser_refresh",
        "devtools_shortcut": "browser_devtools",
        "history_shortcuts": ["browser_back", "browser_forward"],
        "cdp_port": DEFAULT_BROWSER_CDP_PORT,
        "allowed_apps": ["Chrome", "Edge"],
        "allowed_domains": ["localhost", "127.0.0.1"],
        "close_keys": "%{F4}",
        "process_names": ["msedge", "chrome"],
    },
    "gmail": {
        "title": "Gmail Live Proof",
        "suite": "social",
        "kind": "live",
        "launch": [],
        "window_regex": r"(Gmail.*(Chrome|Edge))|((Chrome|Edge).*(Gmail))",
        "allowed_apps": ["Chrome", "Edge"],
        "allowed_domains": ["mail.google.com"],
        "close_keys": "%{F4}",
        "process_names": ["msedge", "chrome"],
    },
    "vscode": {
        "title": "VS Code Live Proof",
        "suite": "generic",
        "kind": "live",
        "launch": [],
        "window_regex": r"Visual Studio Code",
        "allowed_apps": ["Visual Studio Code"],
        "close_keys": "%{F4}",
        "process_names": ["Code", "Code - Insiders"],
    },
    "instagram_publish": {
        "title": "Paint Robot Instagram Publish",
        "suite": "social",
        "kind": "browser-ai-hand",
        "repo_root": str(BROWSER_AI_HAND_ROOT),
        "allowed_apps": ["Chrome"],
    },
    "serial_to_google_doc": {
        "title": "Serial_to_Google_Doc Harness Proof",
        "suite": "inner-harness",
        "kind": "harness",
        "repo_root": str(Path.home() / "Documents" / "GitHub" / "Serial_to_Google_Doc_topdown"),
        "command": [
            sys.executable,
            "test_gui_automation.py",
            "GUIAutomationTest.test_03_set_text",
        ],
        "success_markers": ["OK", "test_03_set_text"],
    },
    "slavatask": {
        "title": "SlavaTask Playwright Harness Proof",
        "suite": "inner-harness",
        "kind": "harness",
        "repo_root": str(Path.home() / "Documents" / "GitHub" / "SlavaTask"),
        "command": [
            "node",
            "scripts/run-playwright-lane.mjs",
            "--mode",
            "mock",
            "--spec",
            "web/tests/e2e/ui-walkthrough.spec.ts",
            "--grep",
            "captures the mobile workspace shell",
        ],
        "success_markers": ["1 passed"],
    },
    "apple_hedgehog": {
        "title": "AppleHedgehog Real UI Harness Proof",
        "suite": "inner-harness",
        "kind": "harness",
        "repo_root": str(Path.home() / "Documents" / "GitHub" / "AppleHedgehog"),
        "required_path": "build/apple-hedgehog.exe",
        "setup_command": f'cmd /c call "{DEFAULT_VCVARS64}" >nul && cmake --preset default && cmake --build build',
        "command": [
            sys.executable,
            "tests/ui_e2e_real.py",
            "--app",
            "build/apple-hedgehog.exe",
            "TestAppleHedgehogRealUi.test_large_primary_chat_message_order_and_selection",
        ],
        "success_markers": ["OK", "test_large_primary_chat_message_order_and_selection"],
    },
}

SUITES: dict[str, list[str]] = {
    "generic": [scenario_id for scenario_id, spec in SCENARIOS.items() if spec.get("suite") == "generic"],
    "social": [scenario_id for scenario_id, spec in SCENARIOS.items() if spec.get("suite") == "social"],
    "inner-harness": [scenario_id for scenario_id, spec in SCENARIOS.items() if spec.get("suite") == "inner-harness"],
}
SUITES["all"] = list(SUITES["generic"]) + list(SUITES["social"]) + list(SUITES["inner-harness"])


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _report_dir(custom: str) -> Path:
    if custom:
        return Path(custom).expanduser().resolve()
    return (REPORT_ROOT / _timestamp()).resolve()


def _binary_path() -> Path:
    if MCP_CONFIG_PATH.exists():
        try:
            payload = json.loads(MCP_CONFIG_PATH.read_text(encoding="utf-8"))
            env = payload.get("mcpServers", {}).get("wizard-codex-rollout", {}).get("env", {})
            binary = env.get("WIZARD_CODEX_BINARY")
            if isinstance(binary, str) and binary.strip():
                return Path(binary).resolve()
        except (OSError, json.JSONDecodeError):
            pass
    return resolve_binary_path("WIZARD_CODEX_BINARY", REPO_ROOT)


def _config_path() -> Path:
    if MCP_CONFIG_PATH.exists():
        try:
            payload = json.loads(MCP_CONFIG_PATH.read_text(encoding="utf-8"))
            env = payload.get("mcpServers", {}).get("wizard-codex-rollout", {}).get("env", {})
            config = env.get("WIZARD_CODEX_CONFIG")
            if isinstance(config, str) and config.strip():
                return Path(config).resolve()
        except (OSError, json.JSONDecodeError):
            pass
    return resolve_config_path("WIZARD_CODEX_CONFIG", REPO_ROOT)


def _run_binary_tool(tool_name: str, arguments: dict[str, Any], *, config_override: Path | None = None) -> dict[str, Any]:
    command = [
        str(_binary_path()),
        "--config",
        str((config_override or _config_path()).resolve()),
        "--tool",
        tool_name,
        "--input",
        json.dumps(arguments),
        "--json-output",
    ]
    completed = subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=120,
    )
    payload = json.loads(completed.stdout or "{}")
    if completed.returncode != 0:
        raise RuntimeError(payload.get("error") or completed.stderr.strip() or "tool execution failed")
    return payload


def _tool_text(payload: dict[str, Any]) -> str:
    if payload.get("structured_data") not in (None, {}):
        return json.dumps(payload["structured_data"], ensure_ascii=False)
    return str(payload.get("content", ""))


def _browser_fixture_url() -> str:
    return urllib.parse.urljoin("file:///", urllib.request.pathname2url(str(BROWSER_FIXTURE.resolve())))


def _gmail_self_email() -> str:
    explicit = os.environ.get("DAB_PROOF_GMAIL_SELF_EMAIL", "").strip()
    if explicit:
        return explicit
    prefs_path = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data" / DEFAULT_CHROME_PROFILE_DIR / "Preferences"
    try:
        payload = json.loads(prefs_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    account_info = payload.get("account_info")
    if isinstance(account_info, list):
        for item in account_info:
            if isinstance(item, dict):
                email = str(item.get("email", "")).strip()
                if email:
                    return email
    if isinstance(account_info, dict):
        email = str(account_info.get("email", "")).strip()
        if email:
            return email
    return ""


def _browser_candidates() -> list[str]:
    path_hits = [
        shutil.which("chrome"),
        shutil.which("chrome.exe"),
        shutil.which("msedge"),
        shutil.which("msedge.exe"),
    ]
    installed_paths = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    candidates: list[str] = []
    for candidate in path_hits:
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    for candidate in installed_paths:
        candidate_text = str(candidate)
        if candidate.exists() and candidate_text not in candidates:
            candidates.append(candidate_text)
    return candidates


def _edge_launch_command(
    target_url: str,
    *,
    remote_debugging_port: int | None = None,
    user_data_dir: Path | None = None,
) -> list[str]:
    edge_candidates = [candidate for candidate in _browser_candidates() if "edge" in Path(candidate).name.lower()]
    for candidate in edge_candidates:
        command = [candidate]
        if remote_debugging_port is not None:
            command.append(f"--remote-debugging-port={remote_debugging_port}")
        if user_data_dir is not None:
            resolved_user_data_dir = user_data_dir.resolve()
            resolved_user_data_dir.mkdir(parents=True, exist_ok=True)
            command.append(f"--user-data-dir={resolved_user_data_dir}")
        command.extend(["--new-window", target_url])
        return command
    raise RuntimeError("Microsoft Edge was not found for browser proof scenario")


def _chrome_launch_command(target_url: str, *, remote_debugging_port: int | None = None) -> list[str]:
    chrome_candidates = [candidate for candidate in _browser_candidates() if "chrome" in Path(candidate).name.lower()]
    for candidate in chrome_candidates:
        command = [candidate]
        if remote_debugging_port is not None:
            command.append(f"--remote-debugging-port={remote_debugging_port}")
        command.extend(
            [
                f"--profile-directory={DEFAULT_CHROME_PROFILE_DIR}",
                "--new-window",
                target_url,
            ]
        )
        return command
    raise RuntimeError("Chrome was not found for browser proof scenario")


def _browser_launch_command(report_dir: Path) -> list[str]:
    return _edge_launch_command(
        _browser_fixture_url(),
        remote_debugging_port=DEFAULT_BROWSER_CDP_PORT,
        user_data_dir=report_dir / "browser-edge-profile",
    )


def _notepadpp_candidates() -> list[str]:
    path_hits = [
        shutil.which("notepad++.exe"),
        shutil.which("notepad++"),
    ]
    installed_paths = [
        Path(r"C:\Program Files\Notepad++\notepad++.exe"),
        Path(r"C:\Program Files (x86)\Notepad++\notepad++.exe"),
    ]
    candidates: list[str] = []
    for candidate in path_hits:
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    for candidate in installed_paths:
        candidate_text = str(candidate)
        if candidate.exists() and candidate_text not in candidates:
            candidates.append(candidate_text)
    return candidates


def _notepadpp_launch_command() -> list[str]:
    for candidate in _notepadpp_candidates():
        if candidate:
            return [candidate, "-multiInst", "-nosession"]
    raise RuntimeError("Notepad++ not found for proof scenario")


def _run_json_command(command: list[str], *, cwd: Path, timeout: int = 240, env: dict[str, str] | None = None) -> dict[str, Any]:
    completed = subprocess.run(
        command,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        env=env,
    )
    stdout = completed.stdout.strip()
    stderr = completed.stderr.strip()
    payload: dict[str, Any] = {
        "returncode": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }
    if stdout.startswith("{") or stdout.startswith("["):
        try:
            payload["json"] = json.loads(stdout)
        except json.JSONDecodeError:
            pass
    return payload


def _run_vscode_helper(*args: str, timeout: int = 120) -> dict[str, Any]:
    return _run_json_command(
        [sys.executable, str(REPO_ROOT / "src" / "automation" / "python" / "dab_vscode.py"), *args],
        cwd=REPO_ROOT,
        timeout=timeout,
    )


def _launch_process(command: list[str]) -> subprocess.Popen[str] | None:
    if not command:
        return None
    command = _resolve_launch_command(command)
    return subprocess.Popen(command, cwd=str(REPO_ROOT))


def _resolve_launch_binary(binary: str) -> str:
    if not binary:
        return binary
    if Path(binary).is_file():
        return binary
    resolved = shutil.which(binary)
    if resolved:
        return resolved
    lower = binary.lower()
    fallback_candidates: list[Path] = []
    if lower in {"wt", "wt.exe"}:
        fallback_candidates.extend(
            [
                Path.home() / "AppData" / "Local" / "Microsoft" / "WindowsApps" / "wt.exe",
                Path(r"C:\Program Files\WindowsApps\Microsoft.WindowsTerminal_8wekyb3d8bbwe\wt.exe"),
            ]
        )
    elif lower in {"powershell", "powershell.exe"}:
        system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        fallback_candidates.append(system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    elif lower in {"pwsh", "pwsh.exe"}:
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        fallback_candidates.append(program_files / "PowerShell" / "7" / "pwsh.exe")
    for candidate in fallback_candidates:
        if candidate.is_file():
            return str(candidate)
    return binary


def _resolve_launch_command(command: list[str]) -> list[str]:
    resolved = list(command)
    if not resolved:
        return resolved
    resolved[0] = _resolve_launch_binary(resolved[0])
    if Path(resolved[0]).name.lower() == "wt.exe" and len(resolved) >= 4 and resolved[1] == "--title":
        resolved[3] = _resolve_launch_binary(resolved[3])
    return resolved


def _run_dab_python_command(*args: str, timeout: int = 60) -> dict[str, Any]:
    completed = subprocess.run(
        [sys.executable, str(REPO_ROOT / "src" / "automation" / "python" / "dab.py"), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    stdout = completed.stdout.strip()
    payload: dict[str, Any] = {}
    if stdout:
        try:
            parsed = json.loads(stdout)
            if isinstance(parsed, dict):
                payload = parsed
            else:
                payload = {"status": "ok", "value": parsed}
        except json.JSONDecodeError:
            payload = {"status": "error", "msg": stdout}
    if completed.returncode != 0 and not payload:
        payload = {"status": "error", "msg": completed.stderr.strip() or "dab.py command failed"}
    payload.setdefault("stdout", stdout)
    payload.setdefault("stderr", completed.stderr.strip())
    payload.setdefault("returncode", completed.returncode)
    return payload


def _record_dab_python_step(
    result: ScenarioResult,
    report_dir: Path,
    name: str,
    args: list[str],
    *,
    capture_hwnd: int = 0,
    capture_name: str = "",
    summary_field: str = "status",
    ocr_text_field: str = "text",
    config_override: Path | None = None,
) -> dict[str, Any]:
    payload = _run_dab_python_command(*args)
    screenshot = ""
    if capture_hwnd:
        screenshot = _capture_screenshot(
            report_dir,
            result.scenario_id,
            capture_hwnd,
            capture_name or name,
            config_override=config_override,
        )
    structured: dict[str, Any] | None = payload if isinstance(payload, dict) else None
    ok = str(payload.get("status", "")).lower() == "ok" and int(payload.get("returncode", 1)) == 0
    summary = str(payload.get(summary_field) or payload.get("msg") or payload.get("stdout") or "dab.py")
    ocr_text = str(payload.get(ocr_text_field, "") or "")
    _record_external_step(
        result,
        name,
        "dab.py",
        {"command": " ".join(args)},
        ok=ok,
        summary=summary[:240],
        structured=structured,
        screenshot=screenshot,
        ocr_text=ocr_text,
    )
    return payload


def _powershell_json(script: str) -> Any:
    completed = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip() or "PowerShell probe failed")
    text = completed.stdout.strip()
    if not text:
        return None
    return json.loads(text)


def _main_window_from_pid(pid: int) -> dict[str, Any] | None:
    payload = _powershell_json(
        f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue | "
        "Where-Object { $_.MainWindowHandle -ne 0 } | "
        "Select-Object Id,ProcessName,MainWindowHandle,MainWindowTitle | ConvertTo-Json -Compress"
    )
    handle = payload.get("MainWindowHandle", 0) if isinstance(payload, dict) else 0
    if isinstance(handle, dict):
        handle = handle.get("value", 0)
    if isinstance(payload, dict) and int(handle or 0) > 0:
        return {
            "hwnd": int(handle),
            "title": str(payload.get("MainWindowTitle", "")),
            "process_name": str(payload.get("ProcessName", "")),
        }
    return None


def _wait_for_process_window(proc: subprocess.Popen[str] | None, spec: dict[str, Any], timeout_s: float = 15.0) -> dict[str, Any] | None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc is not None:
            try:
                match = _main_window_from_pid(proc.pid)
            except Exception:
                match = None
            if match:
                return match
        process_names = [name for name in spec.get("process_names", []) if str(name).strip()]
        if process_names:
            quoted = ",".join(f"'{name}'" for name in process_names)
            try:
                payload = _powershell_json(
                    f"Get-Process -ErrorAction SilentlyContinue | "
                    f"Where-Object {{ @({quoted}) -contains $_.ProcessName -and $_.MainWindowHandle -ne 0 }} | "
                    "Sort-Object StartTime -Descending | Select-Object -First 1 Id,ProcessName,MainWindowHandle,MainWindowTitle | ConvertTo-Json -Compress"
                )
            except Exception:
                payload = None
            handle = payload.get("MainWindowHandle", 0) if isinstance(payload, dict) else 0
            if isinstance(handle, dict):
                handle = handle.get("value", 0)
            if isinstance(payload, dict) and int(handle or 0) > 0:
                return {
                    "hwnd": int(handle),
                    "title": str(payload.get("MainWindowTitle", "")),
                    "process_name": str(payload.get("ProcessName", "")),
                }
        time.sleep(0.5)
    return None


def _regex_escape(text: str) -> str:
    return re.escape(text)


def _resolve_window_regex(spec: dict[str, Any], proc: subprocess.Popen[str] | None) -> str:
    if spec.get("prefer_static_regex"):
        return str(spec["window_regex"])
    if proc is not None:
        try:
            payload = _powershell_json(
                f"$p = Get-Process -Id {proc.pid} -ErrorAction Stop | "
                "Select-Object ProcessName,Id,MainWindowTitle | ConvertTo-Json -Compress"
            )
            if isinstance(payload, dict):
                title = str(payload.get("MainWindowTitle", "")).strip()
                if title:
                    return _regex_escape(title)
        except Exception:
            pass

    process_names = [name for name in spec.get("process_names", []) if str(name).strip()]
    if process_names:
        quoted = ",".join(f"'{name}'" for name in process_names)
        try:
            payload = _powershell_json(
                f"Get-Process -ErrorAction SilentlyContinue | Where-Object {{ @({quoted}) -contains $_.ProcessName -and $_.MainWindowTitle }} | "
                "Sort-Object StartTime -Descending | Select-Object -First 1 ProcessName,Id,MainWindowTitle | ConvertTo-Json -Compress"
            )
            if isinstance(payload, dict):
                title = str(payload.get("MainWindowTitle", "")).strip()
                if title:
                    return _regex_escape(title)
        except Exception:
            pass
    return str(spec["window_regex"])


def _cleanup_live_window(hwnd: int, *, config_override: Path | None, close_keys: str) -> None:
    if hwnd:
        try:
            _run_binary_tool("dab_send_keys", {"hwnd": hwnd, "keys": close_keys}, config_override=config_override)
            time.sleep(1.0)
        except Exception:
            pass


def _cleanup_process(proc: subprocess.Popen[str] | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
    except Exception:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass


def _cleanup_named_windows(process_names: list[str], title_regex: str) -> None:
    if not process_names or not title_regex:
        return
    quoted = ",".join(f"'{name}'" for name in process_names if name)
    script = (
        f"$procs = Get-Process -ErrorAction SilentlyContinue | Where-Object {{ @({quoted}) -contains $_.ProcessName -and $_.MainWindowTitle -match '{title_regex}' }}; "
        "foreach ($proc in $procs) { try { Stop-Process -Id $proc.Id -Force -ErrorAction Stop } catch {} }"
    )
    subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False)


def _standardize_window(hwnd: int, *, width: int = 1200, height: int = 850, x: int = 120, y: int = 80) -> None:
    if not hwnd:
        return
    script = f"""
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class Win32ProofWindow {{
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
}}
"@;
$hwnd = [IntPtr]::new({hwnd});
[Win32ProofWindow]::ShowWindow($hwnd, 9) | Out-Null;
[Win32ProofWindow]::SetWindowPos($hwnd, [IntPtr]::Zero, {x}, {y}, {width}, {height}, 0x0040) | Out-Null;
"""
    subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False)


def _proof_config_path(spec: dict[str, Any], report_dir: Path) -> Path:
    base_text = _config_path().read_text(encoding="utf-8")
    allowed_apps = [str(item) for item in spec.get("allowed_apps", [])]
    allowed_domains = [str(item) for item in spec.get("allowed_domains", [])]
    proof_config = report_dir / spec.get("suite", "generic") / f"{_safe_filename(spec.get('title', 'proof'))}.proof.yaml"
    extra_lines = ["", "# Appended by dab_proof_suite.py for benign live proof runs"]
    if allowed_apps:
        extra_lines.append("allowed_apps:")
        extra_lines.extend(f'  - "{item}"' for item in allowed_apps)
    if allowed_domains:
        extra_lines.append("allowed_domains:")
        extra_lines.extend(f'  - "{item}"' for item in allowed_domains)
    _write_text(proof_config, base_text.rstrip() + "\n" + "\n".join(extra_lines) + "\n")
    return proof_config


def _wait_for_window(title_regex: str, timeout_s: float = 15.0, *, config_override: Path | None = None) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    last_error = ""
    while time.time() < deadline:
        try:
            payload = _run_binary_tool("dab_find_window", {"title_regex": title_regex}, config_override=config_override)
        except RuntimeError as exc:
            last_error = str(exc)
            time.sleep(0.5)
            continue
        matches = payload.get("structured_data", {}).get("matches", [])
        if matches:
            return matches[0]
        last_error = str(payload.get("error") or payload.get("content") or "")
        time.sleep(0.5)
    raise RuntimeError(f"Window not found for regex {title_regex!r}. Last error: {last_error}")


def _safe_filename(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in value).strip("_") or "artifact"


def _step_summary(payload: dict[str, Any]) -> str:
    if payload.get("success", False):
        structured = payload.get("structured_data")
        if isinstance(structured, dict):
            if "status" in structured:
                return f"status={structured['status']}"
            if "text" in structured:
                return str(structured["text"])[:120]
        return str(payload.get("content", ""))[:120]
    return str(payload.get("error") or payload.get("content") or "error")[:120]


def _capture_screenshot(report_dir: Path, scenario_id: str, hwnd: int, stem: str, *, config_override: Path | None = None) -> str:
    relative = f"{scenario_id}/{_safe_filename(stem)}.png"
    target = report_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = _run_binary_tool("dab_screenshot", {"hwnd": hwnd, "path": str(target)}, config_override=config_override)
    if not payload.get("success", False):
        raise RuntimeError(payload.get("error") or "screenshot failed")
    return relative.replace("\\", "/")


def _record_step(result: ScenarioResult, report_dir: Path, name: str, tool: str, arguments: dict[str, Any], *,
                 capture_hwnd: int = 0, capture_name: str = "", ocr_text: str = "",
                 config_override: Path | None = None) -> dict[str, Any]:
    payload = _run_binary_tool(tool, arguments, config_override=config_override)
    screenshot = ""
    if capture_hwnd:
        screenshot = _capture_screenshot(report_dir, result.scenario_id, capture_hwnd, capture_name or name, config_override=config_override)
    step = StepResult(
        name=name,
        tool=tool,
        arguments=arguments,
        ok=bool(payload.get("success", False)),
        summary=_step_summary(payload),
        structured=payload.get("structured_data"),
        screenshot=screenshot,
        ocr_text=ocr_text,
    )
    result.steps.append(step)
    return payload


def _record_external_step(
    result: ScenarioResult,
    name: str,
    tool: str,
    arguments: dict[str, Any],
    *,
    ok: bool,
    summary: str,
    structured: dict[str, Any] | list[Any] | None = None,
    screenshot: str = "",
    ocr_text: str = "",
):
    result.steps.append(
        StepResult(
            name=name,
            tool=tool,
            arguments=arguments,
            ok=ok,
            summary=summary,
            structured=structured,
            screenshot=screenshot,
            ocr_text=ocr_text,
        )
    )


def _ocr_text(payload: dict[str, Any]) -> str:
    structured = payload.get("structured_data")
    if isinstance(structured, dict):
        return str(structured.get("text", ""))
    return ""


def _extract_hwnd(payload: dict[str, Any]) -> int:
    if isinstance(payload.get("json"), dict):
        data = payload["json"]
        if isinstance(data.get("hwnd"), int):
            return int(data["hwnd"])
        if isinstance(data.get("matches"), list) and data["matches"]:
            first = data["matches"][0]
            if isinstance(first, dict) and int(first.get("hwnd", 0) or 0) > 0:
                return int(first["hwnd"])
    return 0


def _match_hwnds(matches: list[Any]) -> set[int]:
    return {
        int(match.get("hwnd", 0))
        for match in matches
        if isinstance(match, dict) and int(match.get("hwnd", 0) or 0) > 0
    }


def _window_exists(hwnd: int, *, config_override: Path | None = None) -> bool:
    if not hwnd:
        return False
    try:
        payload = _run_binary_tool("dab_window_check", {"hwnd": hwnd}, config_override=config_override)
        structured = payload.get("structured_data")
        return bool(isinstance(structured, dict) and structured.get("valid"))
    except Exception:
        return False


def _ensure_closed_note(result: ScenarioResult, hwnd: int, *, config_override: Path | None = None):
    result.notes.append(f"window_closed={'yes' if not _window_exists(hwnd, config_override=config_override) else 'no'}")


def _paint_robot_output_path(report_dir: Path) -> Path:
    return report_dir / "paint" / "wizard_robot.png"


def _vscode_workspace(report_dir: Path) -> tuple[Path, Path]:
    workspace = report_dir / "vscode" / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    proof_file = workspace / "wizard_vscode_proof.txt"
    if not proof_file.exists():
        proof_file.write_text(
            "\n".join(
                [
                    "Wizard VS Code DAB proof",
                    "Find target: wizard-vscode-proof-token",
                    "Terminal target: WIZARD_VSCODE_DAB_PROOF",
                    "",
                ]
            ),
            encoding="utf-8",
        )
    return workspace, proof_file


def _notepadpp_proof_file(report_dir: Path) -> Path:
    path = report_dir / "notepadpp" / "wizard_dab_proof.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("Wizard DAB initial content\n", encoding="utf-8")
    return path


def _pick_free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        return int(sock.getsockname()[1])


def _launch_for_scenario(scenario_id: str, report_dir: Path, *, browser_cdp_port: int | None = None) -> list[str]:
    if scenario_id == "browser":
        if browser_cdp_port is None:
            browser_cdp_port = DEFAULT_BROWSER_CDP_PORT
        return _edge_launch_command(
            _browser_fixture_url(),
            remote_debugging_port=browser_cdp_port,
            user_data_dir=report_dir / "browser-edge-profile",
        )
    if scenario_id == "gmail":
        return _chrome_launch_command(DEFAULT_GMAIL_URL)
    if scenario_id == "notepadpp":
        return [*_notepadpp_launch_command(), str(_notepadpp_proof_file(report_dir))]
    return list(SCENARIOS[scenario_id].get("launch", []))


def _wait_for_cdp(port: int, timeout_s: float = 15.0) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    last_payload: dict[str, Any] = {}
    while time.time() < deadline:
        payload = _run_dab_python_command("cdp_list", str(port))
        last_payload = payload
        if str(payload.get("status", "")).lower() == "ok" and int(payload.get("count", 0) or 0) > 0:
            return payload
        time.sleep(0.5)
    raise RuntimeError(f"CDP port {port} was not ready: {last_payload}")


def _run_paint_robot(
    result: ScenarioResult,
    report_dir: Path,
    hwnd: int,
    *,
    config_override: Path | None = None,
) -> Path:
    canvas_anchor = {"hwnd": hwnd, "x": 340, "y": 250}
    _record_step(result, report_dir, "focus_canvas", "dab_click", canvas_anchor, capture_hwnd=hwnd, capture_name="focus_canvas", config_override=config_override)

    # Body
    _record_step(result, report_dir, "drag_body", "dab_drag", {"hwnd": hwnd, "x1": 520, "y1": 310, "x2": 660, "y2": 520}, capture_hwnd=hwnd, capture_name="drag_body", config_override=config_override)
    # Head
    _record_step(result, report_dir, "drag_head", "dab_drag", {"hwnd": hwnd, "x1": 540, "y1": 200, "x2": 640, "y2": 290}, capture_hwnd=hwnd, capture_name="drag_head", config_override=config_override)
    # Left arm, right arm, legs, antenna
    for name, coords in (
        ("drag_left_arm", {"x1": 520, "y1": 360, "x2": 450, "y2": 420}),
        ("drag_right_arm", {"x1": 660, "y1": 360, "x2": 730, "y2": 420}),
        ("drag_left_leg", {"x1": 560, "y1": 520, "x2": 520, "y2": 650}),
        ("drag_right_leg", {"x1": 620, "y1": 520, "x2": 660, "y2": 650}),
        ("drag_antenna", {"x1": 590, "y1": 200, "x2": 590, "y2": 150}),
    ):
        _record_step(
            result,
            report_dir,
            name,
            "dab_drag",
            {"hwnd": hwnd, **coords},
            capture_hwnd=hwnd,
            capture_name=name,
            config_override=config_override,
        )

    # Eyes and mouth via clicks / short drags to prove mixed tools.
    for index, point in enumerate(((565, 235), (615, 235)), start=1):
        _record_step(
            result,
            report_dir,
            f"click_eye_{index}",
            "dab_click",
            {"hwnd": hwnd, "x": point[0], "y": point[1]},
            capture_hwnd=hwnd,
            capture_name=f"click_eye_{index}",
            config_override=config_override,
        )
    _record_step(result, report_dir, "drag_mouth", "dab_drag", {"hwnd": hwnd, "x1": 560, "y1": 270, "x2": 620, "y2": 270}, capture_hwnd=hwnd, capture_name="drag_mouth", config_override=config_override)

    image_path = _paint_robot_output_path(report_dir)
    image_path.parent.mkdir(parents=True, exist_ok=True)
    _record_step(result, report_dir, "open_save_dialog", "dab_shortcut", {"hwnd": hwnd, "shortcut": "save_as"}, capture_hwnd=hwnd, capture_name="open_save_dialog", config_override=config_override)
    time.sleep(0.8)
    _record_step(result, report_dir, "type_save_path", "type_text", {"hwnd": hwnd, "text": str(image_path)}, capture_hwnd=hwnd, capture_name="type_save_path", config_override=config_override)
    _record_step(result, report_dir, "confirm_save", "dab_shortcut", {"hwnd": hwnd, "shortcut": "enter"}, capture_hwnd=hwnd, capture_name="confirm_save", config_override=config_override)
    time.sleep(1.5)
    result.notes.append(f"saved_image={image_path}")
    return image_path


def _record_vscode_helper_step(
    result: ScenarioResult,
    report_dir: Path,
    name: str,
    command: str,
    *args: str,
    hwnd: int = 0,
    capture_name: str = "",
    timeout: int = 120,
    config_override: Path | None = None,
) -> dict[str, Any]:
    payload = _run_vscode_helper(command, *args, timeout=timeout)
    structured = payload.get("json") if isinstance(payload.get("json"), dict) else payload
    status = ""
    if isinstance(structured, dict):
        status = str(structured.get("status", "") or structured.get("msg", ""))
    ok = payload.get("returncode", 1) == 0 and status.lower() not in {"error", "failed"}
    summary = status or payload.get("stderr") or payload.get("stdout") or command
    ocr_text = ""
    if isinstance(structured, dict):
        ocr_text = str(structured.get("text", "") or structured.get("ocr_text", ""))
        terminal_scan = structured.get("terminal_scan")
        if not ocr_text and isinstance(terminal_scan, dict):
            ocr_text = str(terminal_scan.get("text", "") or "")
    screenshot = ""
    if hwnd:
        screenshot = _capture_screenshot(
            report_dir,
            result.scenario_id,
            hwnd,
            capture_name or name,
            config_override=config_override,
        )
    _record_external_step(
        result,
        name,
        "dab_vscode.py",
        {"command": command, "args": list(args), "hwnd": hwnd},
        ok=ok,
        summary=str(summary)[:240],
        structured=structured if isinstance(structured, dict) else payload,
        screenshot=screenshot,
        ocr_text=ocr_text,
    )
    return payload


def _run_vscode_live(
    result: ScenarioResult,
    report_dir: Path,
    *,
    config_override: Path | None = None,
) -> ScenarioResult:
    before = _run_vscode_helper("find_vscode")
    before_hwnds = _match_hwnds(before.get("json", {}).get("matches", []) if isinstance(before.get("json"), dict) else [])
    workspace, proof_file = _vscode_workspace(report_dir)
    launch = _run_vscode_helper("open_project", str(workspace), timeout=180)
    hwnd = _extract_hwnd(launch)
    _record_external_step(
        result,
        "open_disposable_workspace",
        "dab_vscode.py",
        {"command": "open_project", "workspace": str(workspace)},
        ok=launch.get("returncode", 1) == 0,
        summary=str((launch.get("json") or {}).get("status", launch.get("stdout", "open_project"))),
        structured=launch.get("json") if isinstance(launch.get("json"), dict) else launch,
    )
    if not hwnd:
        after = _run_vscode_helper("find_vscode")
        after_hwnds = _match_hwnds(after.get("json", {}).get("matches", []) if isinstance(after.get("json"), dict) else [])
        created = sorted(after_hwnds - before_hwnds)
        hwnd = created[-1] if created else 0
    if not hwnd:
        raise RuntimeError("Failed to resolve disposable VS Code proof window")

    result.target_hwnd = hwnd
    result.target_title = "Visual Studio Code"
    result.notes.append(f"vscode_workspace={workspace}")
    result.notes.append(f"vscode_proof_file={proof_file}")
    _standardize_window(hwnd)
    time.sleep(1.0)
    _record_step(result, report_dir, "window_check", "dab_window_check", {"hwnd": hwnd}, capture_hwnd=hwnd, capture_name="window_check", config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "quick_open_fixture", "quick_open", str(hwnd), proof_file.name, hwnd=hwnd, capture_name="quick_open_fixture", config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "find_token", "find_text", str(hwnd), "wizard-vscode-proof-token", hwnd=hwnd, capture_name="find_token", config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "command_palette_toggle_terminal", "command_palette", str(hwnd), "View: Toggle Terminal", hwnd=hwnd, capture_name="command_palette_toggle_terminal", config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "terminal_run_echo", "terminal_run", str(hwnd), "echo WIZARD_VSCODE_DAB_PROOF", hwnd=hwnd, capture_name="terminal_run_echo", timeout=180, config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "ocr_terminal", "ocr_terminal", str(hwnd), hwnd=hwnd, capture_name="ocr_terminal", timeout=60, config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "toggle_sidebar", "toggle_sidebar", str(hwnd), hwnd=hwnd, capture_name="toggle_sidebar", config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "split_editor", "split_editor", str(hwnd), hwnd=hwnd, capture_name="split_editor", config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "next_tab", "next_tab", str(hwnd), hwnd=hwnd, capture_name="next_tab", config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "prev_tab", "prev_tab", str(hwnd), hwnd=hwnd, capture_name="prev_tab", config_override=config_override)
    _record_vscode_helper_step(result, report_dir, "close_tab", "close_tab", str(hwnd), hwnd=hwnd, capture_name="close_tab", config_override=config_override)
    close = _run_vscode_helper("close_window", str(hwnd))
    _record_external_step(result, "close_window", "dab_vscode.py", {"command": "close_window", "hwnd": hwnd}, ok=close.get("returncode", 1) == 0, summary="close_window", structured=close.get("json"))
    time.sleep(1.0)
    _ensure_closed_note(result, hwnd, config_override=config_override)
    result.status = "passed" if all(step.ok for step in result.steps) else "failed"
    return result


def _run_calculator_advanced_checks(
    result: ScenarioResult,
    report_dir: Path,
    hwnd: int,
    *,
    config_override: Path | None = None,
) -> None:
    _record_step(
        result,
        report_dir,
        "focus_calculator",
        "dab_click",
        {"hwnd": hwnd, "x": 260, "y": 140},
        capture_hwnd=hwnd,
        capture_name="focus_calculator",
        config_override=config_override,
    )
    for shortcut in SCENARIOS["calculator"].get("advanced_shortcuts", []):
        _record_step(
            result,
            report_dir,
            shortcut,
            "dab_shortcut",
            {"hwnd": hwnd, "shortcut": shortcut},
            capture_hwnd=hwnd,
            capture_name=shortcut,
            config_override=config_override,
        )
        mode_ocr = _record_step(
            result,
            report_dir,
            f"{shortcut}_ocr",
            "dab_ocr",
            {"hwnd": hwnd},
            capture_hwnd=hwnd,
            capture_name=f"{shortcut}_ocr",
            config_override=config_override,
        )
        result.steps[-1].ocr_text = _ocr_text(mode_ocr)


def _run_browser_dev_checks(
    result: ScenarioResult,
    report_dir: Path,
    hwnd: int,
    *,
    cdp_port: int | None = None,
    config_override: Path | None = None,
) -> None:
    port = int(cdp_port or SCENARIOS["browser"].get("cdp_port", DEFAULT_BROWSER_CDP_PORT))
    _wait_for_cdp(port)

    _record_step(
        result,
        report_dir,
        "focus_browser_for_devtools",
        "dab_bg_click",
        {"hwnd": hwnd, "x": 120, "y": 120},
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "browser_devtools",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "browser_devtools"},
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "browser_escape",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "escape"},
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "browser_address_bar",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "address_bar", "then_type": _browser_fixture_url()},
        capture_hwnd=hwnd,
        capture_name="browser_address_bar",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "browser_enter",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "enter"},
        capture_hwnd=hwnd,
        capture_name="browser_enter",
        config_override=config_override,
    )
    time.sleep(0.8)
    _record_dab_python_step(
        result,
        report_dir,
        "cdp_eval_page_two",
        [
            "cdp_eval",
            str(port),
            "(function(){ window.location.hash='page-two'; window.wizardProof.markScript('CDP EVAL OK'); return { route: document.getElementById('route-text').innerText, script: document.getElementById('script-text').innerText }; })()",
        ],
        capture_hwnd=hwnd,
        capture_name="cdp_eval_page_two",
        summary_field="description",
        config_override=config_override,
    )
    _record_dab_python_step(
        result,
        report_dir,
        "cdp_elements_discovery",
        ["cdp_elements", str(port), "button, input, #state-text, #route-text, #script-text"],
        capture_hwnd=hwnd,
        capture_name="cdp_elements_discovery",
        summary_field="count",
        config_override=config_override,
    )
    _record_dab_python_step(
        result,
        report_dir,
        "cdp_eval_input_echo",
        [
            "cdp_eval",
            str(port),
            "(function(){ const input = document.getElementById('proof-input'); input.value='browser cdp smoke'; input.dispatchEvent(new Event('input', { bubbles: true })); window.wizardProof.markScript('CDP INPUT OK'); return { echo: document.getElementById('echo-text').innerText, script: document.getElementById('script-text').innerText }; })()",
        ],
        capture_hwnd=hwnd,
        capture_name="cdp_eval_input_echo",
        summary_field="description",
        config_override=config_override,
    )
    _record_dab_python_step(
        result,
        report_dir,
        "cdp_page_text",
        ["cdp_page_text", str(port), "main"],
        capture_hwnd=hwnd,
        capture_name="cdp_page_text",
        summary_field="text",
        ocr_text_field="text",
        config_override=config_override,
    )
    _record_dab_python_step(
        result,
        report_dir,
        "cdp_html_main",
        ["cdp_html", str(port), "main"],
        capture_hwnd=hwnd,
        capture_name="cdp_html_main",
        summary_field="snippet",
        ocr_text_field="snippet",
        config_override=config_override,
    )
    time.sleep(0.5)
    page_two_ocr = _record_step(
        result,
        report_dir,
        "page_two_ocr",
        "dab_ocr",
        {"hwnd": hwnd},
        capture_hwnd=hwnd,
        capture_name="page_two_ocr",
        config_override=config_override,
    )
    result.steps[-1].ocr_text = _ocr_text(page_two_ocr)
    _record_step(
        result,
        report_dir,
        "browser_back",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "browser_back"},
        capture_hwnd=hwnd,
        capture_name="browser_back",
        config_override=config_override,
    )
    time.sleep(0.6)
    back_ocr = _record_step(
        result,
        report_dir,
        "browser_back_ocr",
        "dab_ocr",
        {"hwnd": hwnd},
        capture_hwnd=hwnd,
        capture_name="browser_back_ocr",
        config_override=config_override,
    )
    result.steps[-1].ocr_text = _ocr_text(back_ocr)
    _record_step(
        result,
        report_dir,
        "browser_forward",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "browser_forward"},
        capture_hwnd=hwnd,
        capture_name="browser_forward",
        config_override=config_override,
    )
    time.sleep(0.6)
    forward_ocr = _record_step(
        result,
        report_dir,
        "browser_forward_ocr",
        "dab_ocr",
        {"hwnd": hwnd},
        capture_hwnd=hwnd,
        capture_name="browser_forward_ocr",
        config_override=config_override,
    )
    result.steps[-1].ocr_text = _ocr_text(forward_ocr)
    _record_dab_python_step(
        result,
        report_dir,
        "cdp_click_secondary",
        ["cdp_click", str(port), "#secondary-action"],
        capture_hwnd=hwnd,
        capture_name="cdp_click_secondary",
        summary_field="status",
        config_override=config_override,
    )
    _record_dab_python_step(
        result,
        report_dir,
        "cdp_text_state",
        ["cdp_text", str(port), "#state-text"],
        capture_hwnd=hwnd,
        capture_name="cdp_text_state",
        summary_field="text",
        ocr_text_field="text",
        config_override=config_override,
    )


def _run_gmail_shortcut_checks(
    result: ScenarioResult,
    report_dir: Path,
    hwnd: int,
    *,
    config_override: Path | None = None,
) -> None:
    self_email = _gmail_self_email()
    _record_step(
        result,
        report_dir,
        "focus_gmail",
        "dab_click",
        {"hwnd": hwnd, "x": 220, "y": 150},
        capture_hwnd=hwnd,
        capture_name="focus_gmail",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "gmail_search_shortcut",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "gmail_search"},
        capture_hwnd=hwnd,
        capture_name="gmail_search_shortcut",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "gmail_search_query",
        "type_text",
        {"hwnd": hwnd, "text": "in:inbox newer_than:7d"},
        capture_hwnd=hwnd,
        capture_name="gmail_search_query",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "gmail_search_enter",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "enter"},
        capture_hwnd=hwnd,
        capture_name="gmail_search_enter",
        config_override=config_override,
    )
    search_ocr = _record_step(
        result,
        report_dir,
        "gmail_search_ocr",
        "dab_ocr",
        {"hwnd": hwnd},
        capture_hwnd=hwnd,
        capture_name="gmail_search_ocr",
        config_override=config_override,
    )
    result.steps[-1].ocr_text = _ocr_text(search_ocr)
    _record_step(
        result,
        report_dir,
        "gmail_inbox_shortcut",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "gmail_inbox"},
        capture_hwnd=hwnd,
        capture_name="gmail_inbox_shortcut",
        config_override=config_override,
    )
    inbox_ocr = _record_step(
        result,
        report_dir,
        "gmail_inbox_ocr",
        "dab_ocr",
        {"hwnd": hwnd},
        capture_hwnd=hwnd,
        capture_name="gmail_inbox_ocr",
        config_override=config_override,
    )
    result.steps[-1].ocr_text = _ocr_text(inbox_ocr)
    _record_step(
        result,
        report_dir,
        "gmail_compose_shortcut",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "gmail_compose"},
        capture_hwnd=hwnd,
        capture_name="gmail_compose_shortcut",
        config_override=config_override,
    )
    if not self_email:
        result.notes.append("gmail_send_skipped=Set DAB_PROOF_GMAIL_SELF_EMAIL to exercise live self-send.")
        return

    subject = "Wizard DAB Gmail proof"
    body = "Wizard DAB Gmail smoke"
    _record_step(
        result,
        report_dir,
        "gmail_type_to",
        "type_text",
        {"hwnd": hwnd, "text": self_email},
        capture_hwnd=hwnd,
        capture_name="gmail_type_to",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "gmail_to_next_field",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "enter"},
        capture_hwnd=hwnd,
        capture_name="gmail_to_next_field",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "gmail_subject_field",
        "dab_send_keys",
        {"hwnd": hwnd, "keys": "{TAB}"},
        capture_hwnd=hwnd,
        capture_name="gmail_subject_field",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "gmail_type_subject",
        "type_text",
        {"hwnd": hwnd, "text": subject},
        capture_hwnd=hwnd,
        capture_name="gmail_type_subject",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "gmail_body_field",
        "dab_send_keys",
        {"hwnd": hwnd, "keys": "{TAB}"},
        capture_hwnd=hwnd,
        capture_name="gmail_body_field",
        config_override=config_override,
    )
    _record_step(
        result,
        report_dir,
        "gmail_type_body",
        "type_text",
        {"hwnd": hwnd, "text": body},
        capture_hwnd=hwnd,
        capture_name="gmail_type_body",
        config_override=config_override,
    )
    compose_ocr = _record_step(
        result,
        report_dir,
        "gmail_compose_ocr",
        "dab_ocr",
        {"hwnd": hwnd},
        capture_hwnd=hwnd,
        capture_name="gmail_compose_ocr",
        config_override=config_override,
    )
    result.steps[-1].ocr_text = _ocr_text(compose_ocr)
    _record_step(
        result,
        report_dir,
        "gmail_send_shortcut",
        "dab_shortcut",
        {"hwnd": hwnd, "shortcut": "gmail_send"},
        capture_hwnd=hwnd,
        capture_name="gmail_send_shortcut",
        config_override=config_override,
    )
    sent_ocr = _record_step(
        result,
        report_dir,
        "gmail_sent_ocr",
        "dab_ocr",
        {"hwnd": hwnd},
        capture_hwnd=hwnd,
        capture_name="gmail_sent_ocr",
        config_override=config_override,
    )
    result.steps[-1].ocr_text = _ocr_text(sent_ocr)
    result.notes.append(f"gmail_send_target={self_email}")


def _run_instagram_publish_scenario(scenario_id: str, report_dir: Path) -> ScenarioResult:
    spec = SCENARIOS[scenario_id]
    result = ScenarioResult(
        scenario_id=scenario_id,
        title=spec["title"],
        mode="direct-tools",
        suite=str(spec.get("suite", "social")),
        status="running",
    )
    media_path = _paint_robot_output_path(report_dir)
    if not media_path.exists():
        paint_result = _run_live_scenario("paint", report_dir)
        result.notes.append(f"paint_bootstrap_status={paint_result.status}")
        if not media_path.exists():
            raise RuntimeError(f"Paint robot image not found at {media_path}")

    caption = "Wizard DAB robot proof"
    command = [
        "node",
        "scripts\\refresh_browserurl_proof.js",
        "--everyday-profile",
        "--live-publish",
        "--confirm-live-publish=POST_NOW",
        "--media-path",
        str(media_path),
        "--caption",
        caption,
    ]
    completed = subprocess.run(
        command,
        cwd=str(BROWSER_AI_HAND_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        check=False,
    )
    scenario_dir = report_dir / scenario_id
    _write_text(scenario_dir / "stdout.txt", completed.stdout)
    _write_text(scenario_dir / "stderr.txt", completed.stderr)
    result.trace_path = str((Path(scenario_id) / "stdout.txt").as_posix())
    result.notes.append(f"media_path={media_path}")
    result.notes.append(f"browser_ai_hand_returncode={completed.returncode}")
    report_path = Path(os.environ.get("TMP", Path.home() / "AppData" / "Local" / "Temp")) / "browser-ai-hand" / "instagram-refresh-browserurl-proof" / "instagram-report.json"
    structured: dict[str, Any] | None = None
    if report_path.exists():
        try:
            structured = json.loads(report_path.read_text(encoding="utf-8"))
            _write_json(scenario_dir / "browser_ai_hand_report.json", structured)
        except json.JSONDecodeError:
            pass
    ok = completed.returncode == 0 and isinstance(structured, dict) and bool(structured.get("publishClicked"))
    _record_external_step(
        result,
        "browser_ai_hand_publish",
        "refresh_browserurl_proof.js",
        {"command": command, "cwd": str(BROWSER_AI_HAND_ROOT)},
        ok=ok,
        summary=(structured or {}).get("publishOutcome", completed.stdout.strip()[:200] or f"returncode={completed.returncode}"),
        structured=structured,
    )
    result.status = "passed" if ok else "failed"
    return result


def _run_live_scenario(scenario_id: str, report_dir: Path) -> ScenarioResult:
    spec = SCENARIOS[scenario_id]
    result = ScenarioResult(
        scenario_id=scenario_id,
        title=spec["title"],
        mode="direct-tools",
        suite=str(spec.get("suite", "generic")),
        status="running",
    )

    launch = list(spec.get("launch", []))
    proc: subprocess.Popen[str] | None = None
    hwnd = 0
    browser_cdp_port: int | None = None
    config_override = _proof_config_path(spec, report_dir)
    try:
        if scenario_id == "vscode":
            return _run_vscode_live(result, report_dir, config_override=config_override)
        if scenario_id in {"terminal", "team_app_powershell"}:
            _cleanup_named_windows(["WindowsTerminal", "powershell"], "Wizard DAB Proof")
            _cleanup_named_windows(["WindowsTerminal", "powershell"], "Wizard Team App PowerShell Proof")
        if scenario_id == "browser":
            browser_cdp_port = _pick_free_tcp_port()
            result.notes.append(f"browser_cdp_port={browser_cdp_port}")
        launch = _launch_for_scenario(scenario_id, report_dir, browser_cdp_port=browser_cdp_port)
        if launch:
            proc = _launch_process(launch)
            result.notes.append(f"Launched: {' '.join(launch)}")
            time.sleep(2.0)

        if scenario_id in {"notepadpp", "calculator", "browser", "gmail"}:
            process_target = _wait_for_process_window(proc, spec, timeout_s=15.0)
            if not process_target:
                raise RuntimeError(f"{scenario_id} proof window did not appear with a main window handle")
            target = process_target
            if scenario_id == "notepadpp":
                target_regex = _regex_escape(str(target.get("title", ""))) if str(target.get("title", "")) else _regex_escape(f"{_notepadpp_proof_file(report_dir)} - Notepad++")
            else:
                target_regex = _regex_escape(str(target.get("title", ""))) if str(target.get("title", "")) else str(spec["window_regex"])
        else:
            target_regex = _resolve_window_regex(spec, proc)
            target = _wait_for_window(target_regex, config_override=config_override)
        result.notes.append(f"target_regex={target_regex}")
        hwnd = int(target.get("hwnd", 0))
        result.target_hwnd = hwnd
        result.target_title = str(target.get("title", ""))
        _standardize_window(hwnd)
        time.sleep(0.8)

        _record_step(result, report_dir, "window_check", "dab_window_check", {"hwnd": hwnd}, capture_hwnd=hwnd, capture_name="window_check", config_override=config_override)
        _record_step(result, report_dir, "visual_scan", "dab_visual_scan", {"hwnd": hwnd}, capture_hwnd=hwnd, capture_name="visual_scan", config_override=config_override)
        ocr = _record_step(result, report_dir, "ocr", "dab_ocr", {"hwnd": hwnd}, capture_hwnd=hwnd, capture_name="ocr", config_override=config_override)
        result.steps[-1].ocr_text = _ocr_text(ocr)

        if scenario_id in {"notepadpp", "browser"} and spec.get("text_input"):
            if scenario_id == "notepadpp":
                _record_step(result, report_dir, "focus_editor", "dab_click", {"hwnd": hwnd, "x": 340, "y": 220}, capture_hwnd=hwnd, capture_name="focus_editor", config_override=config_override)
            if scenario_id == "browser":
                focus_point = spec.get("focus_input_point", {"x": 120, "y": 305})
                _record_step(
                    result,
                    report_dir,
                    "focus_input",
                    "dab_bg_click",
                    {"hwnd": hwnd, "x": int(focus_point["x"]), "y": int(focus_point["y"])},
                    capture_hwnd=hwnd,
                    capture_name="focus_input",
                    config_override=config_override,
                )
            type_capture_hwnd = 0 if scenario_id == "browser" else hwnd
            _record_step(
                result,
                report_dir,
                "type_text",
                "type_text",
                {"hwnd": hwnd, "text": spec["text_input"]},
                capture_hwnd=type_capture_hwnd,
                capture_name="typed",
                config_override=config_override,
            )
            typed_ocr = _record_step(result, report_dir, "typed_ocr", "dab_ocr", {"hwnd": hwnd}, capture_hwnd=hwnd, capture_name="typed_ocr", config_override=config_override)
            result.steps[-1].ocr_text = _ocr_text(typed_ocr)
            if (spec.get("combo_keys") or spec.get("combo_shortcut")) and spec.get("replacement_text"):
                combo_tool = "dab_shortcut" if spec.get("combo_shortcut") else "dab_send_keys"
                combo_arguments = {"hwnd": hwnd, "shortcut": spec["combo_shortcut"]} if spec.get("combo_shortcut") else {"hwnd": hwnd, "keys": spec["combo_keys"]}
                combo_capture_hwnd = 0 if scenario_id == "browser" else hwnd
                _record_step(
                    result,
                    report_dir,
                    "combo_send_keys",
                    combo_tool,
                    combo_arguments,
                    capture_hwnd=combo_capture_hwnd,
                    capture_name="combo_send_keys",
                    config_override=config_override,
                )
                _record_step(
                    result,
                    report_dir,
                    "replacement_type_text",
                    "type_text",
                    {"hwnd": hwnd, "text": spec["replacement_text"]},
                    capture_hwnd=combo_capture_hwnd,
                    capture_name="replacement_type_text",
                    config_override=config_override,
                )
                combo_ocr = _record_step(
                    result,
                    report_dir,
                    "combo_ocr",
                    "dab_ocr",
                    {"hwnd": hwnd},
                    capture_hwnd=hwnd,
                    capture_name="combo_ocr",
                    config_override=config_override,
                )
                result.steps[-1].ocr_text = _ocr_text(combo_ocr)

        if scenario_id == "paint":
            image_path = _run_paint_robot(result, report_dir, hwnd, config_override=config_override)
            saved_ocr = _record_step(result, report_dir, "post_save_ocr", "dab_ocr", {"hwnd": hwnd}, capture_hwnd=hwnd, capture_name="post_save_ocr", config_override=config_override)
            result.steps[-1].ocr_text = _ocr_text(saved_ocr)
            result.notes.append(f"saved_image={image_path}")

        if spec.get("click_sequence"):
            for index, label in enumerate(spec["click_sequence"], start=1):
                if scenario_id == "browser" and spec.get("primary_click_point"):
                    point = spec["primary_click_point"]
                    _record_step(
                        result,
                        report_dir,
                        f"click_{index}",
                        "dab_bg_click",
                        {"hwnd": hwnd, "x": int(point["x"]), "y": int(point["y"])},
                        capture_hwnd=hwnd,
                        capture_name=f"click_{index}",
                        config_override=config_override,
                    )
                else:
                    _record_step(
                        result,
                        report_dir,
                        f"click_{index}",
                        "dab_smart_click",
                        {"hwnd": hwnd, "text": label, "occurrence": 1},
                        capture_hwnd=hwnd,
                        capture_name=f"click_{index}",
                        config_override=config_override,
                    )
            clicked_ocr = _record_step(result, report_dir, "post_click_ocr", "dab_ocr", {"hwnd": hwnd}, capture_hwnd=hwnd, capture_name="post_click_ocr", config_override=config_override)
            result.steps[-1].ocr_text = _ocr_text(clicked_ocr)

        if spec.get("key_sequence"):
            if scenario_id == "calculator":
                _record_step(
                    result,
                    report_dir,
                    "focus_calculator_for_keys",
                    "dab_click",
                    {"hwnd": hwnd, "x": 250, "y": 180},
                    capture_hwnd=hwnd,
                    capture_name="focus_calculator_for_keys",
                    config_override=config_override,
                )
            for index, keys in enumerate(spec["key_sequence"], start=1):
                _record_step(
                    result,
                    report_dir,
                    f"key_{index}",
                    "dab_send_keys",
                    {"hwnd": hwnd, "keys": keys},
                    capture_hwnd=hwnd,
                    capture_name=f"key_{index}",
                    config_override=config_override,
                )
            key_ocr = _record_step(result, report_dir, "post_key_ocr", "dab_ocr", {"hwnd": hwnd}, capture_hwnd=hwnd, capture_name="post_key_ocr", config_override=config_override)
            result.steps[-1].ocr_text = _ocr_text(key_ocr)
            if scenario_id == "calculator":
                _run_calculator_advanced_checks(result, report_dir, hwnd, config_override=config_override)

        if spec.get("navigation_target"):
            _record_step(
                result,
                report_dir,
                "navigate",
                "dab_navigate",
                {"hwnd": hwnd, "target": spec["navigation_target"]},
                capture_hwnd=hwnd,
                capture_name="navigate",
                config_override=config_override,
            )
        if spec.get("post_shortcut"):
            _record_step(
                result,
                report_dir,
                "post_shortcut",
                "dab_shortcut",
                {"hwnd": hwnd, "shortcut": spec["post_shortcut"]},
                capture_hwnd=hwnd,
                capture_name="post_shortcut",
                config_override=config_override,
            )
            if scenario_id == "browser":
                post_shortcut_ocr = _record_step(
                    result,
                    report_dir,
                    "post_shortcut_ocr",
                    "dab_ocr",
                    {"hwnd": hwnd},
                    capture_hwnd=hwnd,
                    capture_name="post_shortcut_ocr",
                    config_override=config_override,
                )
                result.steps[-1].ocr_text = _ocr_text(post_shortcut_ocr)
        if spec.get("send_shortcut"):
            _record_step(
                result,
                report_dir,
                "send_shortcut",
                "dab_shortcut",
                {"hwnd": hwnd, "shortcut": spec["send_shortcut"]},
                capture_hwnd=hwnd,
                capture_name="send_shortcut",
                config_override=config_override,
            )
        elif spec.get("send_keys"):
            _record_step(
                result,
                report_dir,
                "send_keys",
                "dab_send_keys",
                {"hwnd": hwnd, "keys": spec["send_keys"]},
                capture_hwnd=hwnd,
                capture_name="send_keys",
                config_override=config_override,
            )
        if scenario_id == "browser":
            _run_browser_dev_checks(
                result,
                report_dir,
                hwnd,
                cdp_port=browser_cdp_port,
                config_override=config_override,
            )
        if scenario_id == "gmail":
            _run_gmail_shortcut_checks(result, report_dir, hwnd, config_override=config_override)
        result.status = "passed" if all(step.ok for step in result.steps) else "failed"
        return result
    finally:
        _cleanup_live_window(hwnd, config_override=config_override, close_keys=str(spec.get("close_keys", "%{F4}")))
        _cleanup_process(proc)
        if scenario_id == "terminal":
            _cleanup_named_windows(["WindowsTerminal", "powershell"], "Wizard DAB Proof")
        if hwnd:
            time.sleep(0.8)
            _ensure_closed_note(result, hwnd, config_override=config_override)


def _run_harness_scenario(scenario_id: str, report_dir: Path) -> ScenarioResult:
    spec = SCENARIOS[scenario_id]
    repo_root = Path(str(spec["repo_root"])).resolve()
    command = [str(part) for part in spec["command"]]
    result = ScenarioResult(
        scenario_id=scenario_id,
        title=spec["title"],
        mode="direct-tools",
        suite=str(spec.get("suite", "inner-harness")),
        inner_harness_used=True,
        status="running",
    )
    result.notes.append(f"repo_root={repo_root}")
    result.notes.append("policy=inner harness first; generic DAB reserved for outer verification or fallback")

    required_path = str(spec.get("required_path", "")).strip()
    raw_setup_command = spec.get("setup_command", [])
    setup_command: str | list[str]
    setup_command = raw_setup_command if isinstance(raw_setup_command, str) else [str(part) for part in raw_setup_command]
    if required_path and setup_command and not (repo_root / required_path).exists():
        setup_completed = subprocess.run(
            setup_command,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=isinstance(setup_command, str),
            timeout=900,
            check=False,
        )
        scenario_dir = report_dir / scenario_id
        _write_text(scenario_dir / "setup_stdout.txt", setup_completed.stdout)
        _write_text(scenario_dir / "setup_stderr.txt", setup_completed.stderr)
        setup_ok = setup_completed.returncode == 0 and (repo_root / required_path).exists()
        result.steps.append(
            StepResult(
                name="inner_harness_setup",
                tool="repo_harness_setup",
                arguments={"command": setup_command, "cwd": str(repo_root), "required_path": required_path},
                ok=setup_ok,
                summary=(setup_completed.stdout.strip() or setup_completed.stderr.strip() or f"returncode={setup_completed.returncode}")[-240:],
                structured={
                    "returncode": setup_completed.returncode,
                    "stdout_tail": setup_completed.stdout[-2000:],
                    "stderr_tail": setup_completed.stderr[-1000:],
                },
            )
        )
        result.notes.append(f"setup_returncode={setup_completed.returncode}")
        if not setup_ok:
            result.status = "failed"
            return result

    completed = subprocess.run(
        command,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
    )
    scenario_dir = report_dir / scenario_id
    _write_text(scenario_dir / "stdout.txt", completed.stdout)
    _write_text(scenario_dir / "stderr.txt", completed.stderr)
    result.trace_path = str((Path(scenario_id) / "stdout.txt").as_posix())
    result.notes.append(f"harness_returncode={completed.returncode}")
    if completed.stderr.strip():
        result.notes.append(f"stderr={completed.stderr[:400]}")

    summary_bits = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    summary_text = summary_bits[-1] if summary_bits else f"returncode={completed.returncode}"
    success_markers = [str(marker) for marker in spec.get("success_markers", [])]
    combined_output = f"{completed.stdout}\n{completed.stderr}"
    ok = completed.returncode == 0 and all(marker.lower() in combined_output.lower() for marker in success_markers)
    result.steps.append(
        StepResult(
            name="inner_harness_run",
            tool="repo_harness",
            arguments={"command": command, "cwd": str(repo_root)},
            ok=ok,
            summary=summary_text[:240],
            structured={
                "returncode": completed.returncode,
                "stdout_tail": completed.stdout[-2000:],
                "stderr_tail": completed.stderr[-1000:],
            },
            ocr_text="",
        )
    )

    if scenario_id == "slavatask":
        screenshot_root = repo_root / "artifacts" / "ui-screenshots" / "mock"
        latest_pointer = screenshot_root / "LATEST_RUN.txt"
        if latest_pointer.exists():
            result.notes.append(f"screenshot_pointer={latest_pointer.read_text(encoding='utf-8').strip()}")
    result.status = "passed" if ok else "failed"
    return result


def _trace_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def _parse_jsonl_events(text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            events.append(payload)
    return events


def _wrapper_dab_steps(stdout_text: str) -> list[StepResult]:
    steps: list[StepResult] = []
    for event in _parse_jsonl_events(stdout_text):
        if event.get("type") != "item.completed":
            continue
        item = event.get("item")
        if not isinstance(item, dict):
            continue
        if item.get("type") != "command_execution":
            continue
        command = str(item.get("command", ""))
        lowered = command.lower()
        if (
            "dab.py" not in lowered
            and "dab_vscode.py" not in lowered
            and "refresh_browserurl_proof.js" not in lowered
            and not re.search(r"--tool\\s+\"?dab_", lowered)
        ):
            continue
        aggregated_output = str(item.get("aggregated_output", "") or "")
        summary = aggregated_output[:240] if aggregated_output else command
        structured: dict[str, Any] | list[Any] | None = None
        ocr_text = ""
        if aggregated_output.strip().startswith("{"):
            try:
                parsed = json.loads(aggregated_output)
                if isinstance(parsed, (dict, list)):
                    structured = parsed
                    if isinstance(parsed, dict):
                        if isinstance(parsed.get("structured_data"), dict):
                            inner = parsed["structured_data"]
                            structured = inner
                            ocr_text = str(inner.get("text", "") or "")
                            summary = str(inner.get("status", parsed.get("status", summary)))
                        else:
                            ocr_text = str(parsed.get("text", "") or "")
                            summary = str(parsed.get("status", summary))
                        if not ocr_text:
                            content_value = parsed.get("content")
                            if isinstance(content_value, str) and content_value.strip().startswith("{"):
                                try:
                                    inner_content = json.loads(content_value)
                                    if isinstance(inner_content, dict):
                                        structured = inner_content
                                        ocr_text = str(inner_content.get("text", "") or "")
                                        summary = str(inner_content.get("status", summary))
                                except json.JSONDecodeError:
                                    pass
            except json.JSONDecodeError:
                pass
        steps.append(
            StepResult(
                name=f"wrapper_{len(steps) + 1}",
                tool="wrapper_command_execution",
                arguments={"command": command},
                ok=int(item.get("exit_code", 1)) == 0,
                summary=summary,
                structured=structured,
                ocr_text=ocr_text,
            )
        )
    return steps


def _first_agent_message(stdout_text: str) -> str:
    for event in _parse_jsonl_events(stdout_text):
        if event.get("type") != "item.completed":
            continue
        item = event.get("item")
        if not isinstance(item, dict):
            continue
        if item.get("type") == "agent_message":
            text = str(item.get("text", "")).strip()
            if text:
                return text
    return ""


def _build_replay_markdown(result: ScenarioResult, stdout_text: str, dab_steps: list[StepResult]) -> str:
    assistant_text = _first_agent_message(stdout_text) or "(no assistant preamble captured)"
    first_dab = dab_steps[0] if dab_steps else None
    replay_lines = [
        f"# Replay: {result.title}",
        "",
        f"- Scenario: `{result.scenario_id}`",
        f"- Mode: `{result.mode}`",
        f"- Auto-triggered by Codex: `{'yes' if result.auto_triggered else 'no'}`",
        "",
        "## Prompt",
        "",
        result.prompt or "(no prompt)",
        "",
        "## First Assistant Message",
        "",
        assistant_text,
        "",
        "## First Real DAB Step",
        "",
    ]
    if first_dab is None:
        replay_lines.append("No real DAB step detected.")
    else:
        replay_lines.extend(
            [
                f"- Tool: `{first_dab.tool}`",
                f"- Summary: `{first_dab.summary}`",
                "",
                "```json",
                json.dumps(first_dab.arguments, indent=2, ensure_ascii=False),
                "```",
            ]
        )
        if first_dab.ocr_text:
            replay_lines.extend(["", "## OCR After Action", "", "```text", first_dab.ocr_text, "```"])
    return "\n".join(replay_lines) + "\n"


def _action_classes(result: ScenarioResult) -> str:
    classes: list[str] = []
    tools = {step.tool for step in result.steps}
    if any(step.tool == "dab.py" and "cdp_" in str(step.arguments.get("command", "")) for step in result.steps):
        classes.append("browser-script")
    if any(tool in tools for tool in {"dab_click", "dab_bg_click", "dab_smart_click"}):
        classes.append("click")
    if "dab_drag" in tools:
        classes.append("drag")
    if "type_text" in tools:
        classes.append("type")
    if any(
        (step.tool == "dab_send_keys" and step.arguments.get("keys") == "^a")
        or (step.tool == "dab_shortcut" and step.arguments.get("shortcut") == "select_all")
        for step in result.steps
    ):
        classes.append("key-combo")
    if any(
        (step.tool == "dab_send_keys" and step.arguments.get("keys") != "^a")
        or (step.tool == "dab_shortcut" and step.arguments.get("shortcut") != "select_all")
        for step in result.steps
    ):
        classes.append("key")
    if any(step.tool == "wrapper_command_execution" and "dab_vscode.py" in str(step.arguments.get("command", "")) for step in result.steps):
        classes.append("vscode-helper")
    if any(step.tool == "wrapper_command_execution" and "refresh_browserurl_proof.js" in str(step.arguments.get("command", "")) for step in result.steps):
        classes.append("browser-ai-hand")
    if result.inner_harness_used:
        classes.append("inner-harness")
    return " / ".join(classes) if classes else "inspection"


def _wrapper_command() -> Path:
    return (Path.home() / ".codex" / "system-wrapper" / "codex.cmd").resolve()


def _wrapper_prompt_for_scenario(scenario_id: str) -> str:
    if scenario_id == "notepadpp":
        return "Open Notepad++, type 'Wizard DAB smoke', replace it with 'Wizard DAB replacement smoke', and tell me what text is visible on screen."
    if scenario_id == "calculator":
        return "Open Calculator, press 7 plus 5 equals, switch to Scientific mode, then back to Standard mode, and report the visible results."
    if scenario_id == "browser":
        return (
            "Inspect the visible browser window titled Wizard DAB Browser Proof, click the Primary Action button, "
            "use browser navigation or developer functions if needed, and tell me what changed on screen. "
            f"The page is loaded from {_browser_fixture_url()}."
        )
    if scenario_id == "paint":
        return "Open Paint, draw a simple robot with visible body parts, save it, and tell me where you saved the image."
    if scenario_id == "gmail":
        self_email = _gmail_self_email()
        if self_email:
            return (
                f"Open Gmail in the usual Chrome Default profile, compose a short message to {self_email}, "
                "send it with Gmail shortcuts, return to Inbox, and tell me what changed on screen."
            )
        return (
            "Open Gmail in the usual Chrome Default profile, use the Gmail compose, search, and inbox shortcuts, "
            "and describe what changed on screen."
        )
    if scenario_id == "terminal":
        return "Inspect the visible terminal window titled Wizard DAB Proof and describe what is on screen now."
    if scenario_id == "team_app_powershell":
        return (
            "Inspect the visible Team App PowerShell fallback terminal, verify it shows the dry-run "
            "automation prefix and commands, use PowerShell/terminal shortcuts if useful, and describe "
            "the visible fallback state."
        )
    if scenario_id == "explorer":
        return "Inspect the visible File Explorer window opened to the docs folder, perform one benign navigation action, and tell me what changed on screen."
    if scenario_id == "vscode":
        return "Inspect the visible disposable VS Code window, toggle the terminal or command palette, and describe what is visible on screen."
    if scenario_id == "instagram_publish":
        return "Use the saved Paint robot image, open Chrome with the everyday profile, go to Instagram, upload the image, and complete the live publish."
    return "Inspect the live application window and describe what is visible on screen."


def _run_wrapper_auto_scenario(scenario_id: str, report_dir: Path) -> ScenarioResult:
    spec = SCENARIOS[scenario_id]
    if spec.get("kind") == "browser-ai-hand":
        raise RuntimeError("instagram_publish currently supports direct-tools mode only")
    result = ScenarioResult(
        scenario_id=scenario_id,
        title=spec["title"],
        mode="wrapper-e2e",
        suite=str(spec.get("suite", "generic")),
        prompt=_wrapper_prompt_for_scenario(scenario_id),
        status="running",
    )
    trace_path = report_dir / scenario_id / "tool_trace.jsonl"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["WIZARD_CODEX_TOOL_TRACE"] = str(trace_path)

    launch = _launch_for_scenario(scenario_id, report_dir)
    if scenario_id == "terminal":
        _cleanup_named_windows(["WindowsTerminal", "powershell"], "Wizard DAB Proof")
    if scenario_id == "vscode":
        prelaunch = _run_vscode_helper("new_window", timeout=180)
        result.notes.append(f"Prelaunched VS Code window rc={prelaunch.get('returncode', -1)}")
        time.sleep(3.0)
    elif launch:
        _launch_process(launch)
        result.notes.append(f"Prelaunched: {' '.join(launch)}")
        time.sleep(2.0)

    wrapper = _wrapper_command()
    if not wrapper.exists():
        raise RuntimeError(f"System wrapper not found: {wrapper}")

    completed = subprocess.run(
        [str(wrapper), "exec", "-", "--json"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        input=result.prompt,
        timeout=240,
        check=False,
    )
    result.notes.append(f"wrapper_returncode={completed.returncode}")
    result.notes.append(f"stdout={completed.stdout[:400]}")
    if completed.stderr.strip():
        result.notes.append(f"stderr={completed.stderr[:400]}")
    result.trace_path = str(trace_path.relative_to(report_dir)).replace("\\", "/")
    _write_text(report_dir / scenario_id / "wrapper_stdout.jsonl", completed.stdout)
    _write_text(report_dir / scenario_id / "wrapper_stderr.txt", completed.stderr)

    events = _trace_events(trace_path)
    trace_steps = [
        StepResult(
            name=f"tool_{index}",
            tool=str(event.get("tool_name", "")),
            arguments=event.get("arguments", {}) if isinstance(event.get("arguments"), dict) else {},
            ok=not bool(event.get("is_error", False)),
            summary=str(event.get("summary", "")),
            structured=event,
        )
        for index, event in enumerate(events, start=1)
    ]
    wrapper_steps = _wrapper_dab_steps(completed.stdout)
    result.steps.extend(trace_steps)
    result.steps.extend(wrapper_steps)
    result.auto_triggered = any(
        step.tool == "wrapper_command_execution"
        or step.tool.startswith("dab_")
        or step.tool == "type_text"
        for step in result.steps
    )
    replay_path = report_dir / scenario_id / "replay.md"
    _write_text(replay_path, _build_replay_markdown(result, completed.stdout, wrapper_steps))
    result.replay_path = str(replay_path.relative_to(report_dir)).replace("\\", "/")
    result.status = "passed" if completed.returncode == 0 and result.auto_triggered else "failed"
    return result


def _write_json(path: Path, payload: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _write_text(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _render_report(results: list[ScenarioResult]) -> str:
    rows: list[str] = []
    for result in results:
        steps_html = []
        for step in result.steps:
            screenshot = f'<div><img src="{html.escape(step.screenshot)}" alt="{html.escape(step.name)}" style="max-width:640px;border:1px solid #ccc"></div>' if step.screenshot else ""
            ocr = f"<pre>{html.escape(step.ocr_text)}</pre>" if step.ocr_text else ""
            steps_html.append(
                "<article style=\"margin:16px 0;padding:16px;border:1px solid #ddd;border-radius:12px;\">"
                f"<h4>{html.escape(step.name)} [{html.escape(step.tool)}]</h4>"
                f"<div>ok: {'yes' if step.ok else 'no'}</div>"
                f"<div>summary: {html.escape(step.summary)}</div>"
                f"<pre>{html.escape(json.dumps(step.arguments, indent=2, ensure_ascii=False))}</pre>"
                f"{screenshot}{ocr}"
                "</article>"
            )
        notes = "".join(f"<li>{html.escape(note)}</li>" for note in result.notes)
        replay_html = ""
        if result.replay_path:
            replay_target = REPORT_ROOT / result.replay_path
        if result.replay_path:
            replay_html = (
                f"<h3>Prompt to DAB Replay</h3>"
                f"<div><a href=\"{html.escape(result.replay_path)}\">{html.escape(result.replay_path)}</a></div>"
            )
        rows.append(
            "<section style=\"margin:24px 0;padding:24px;border:2px solid #bbb;border-radius:16px;background:#fff;\">"
            f"<h2>{html.escape(result.title)}</h2>"
            f"<div>scenario: <code>{html.escape(result.scenario_id)}</code></div>"
            f"<div>suite: <code>{html.escape(result.suite)}</code></div>"
            f"<div>mode: <code>{html.escape(result.mode)}</code></div>"
            f"<div>status: <strong>{html.escape(result.status)}</strong></div>"
            f"<div>DAB auto-triggered: <strong>{'yes' if result.auto_triggered else 'no'}</strong></div>"
            f"<div>Inner harness used: <strong>{'yes' if result.inner_harness_used else 'no'}</strong></div>"
            f"<div>Action classes demonstrated: <strong>{html.escape(_action_classes(result))}</strong></div>"
            f"<div>target: {html.escape(result.target_title)} ({result.target_hwnd})</div>"
            f"<div>prompt: {html.escape(result.prompt)}</div>"
            f"<div>trace: {html.escape(result.trace_path)}</div>"
            f"<ul>{notes}</ul>"
            + replay_html
            + "".join(steps_html)
            + "</section>"
        )
    return (
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>Wizard DAB Proof</title></head>"
        "<body style=\"font-family:Segoe UI,Arial,sans-serif;background:#f5f5f5;margin:24px;\">"
        "<h1>Wizard DAB Proof Report</h1>"
        "<p>This report shows live DAB scenarios, screenshots, OCR text, and wrapper auto-trigger evidence.</p>"
        + "".join(rows)
        + "</body></html>"
    )


def run(args: argparse.Namespace) -> int:
    report_dir = _report_dir(args.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)

    scenario_ids = [args.scenario] if args.scenario else list(SUITES[args.suite])
    results: list[ScenarioResult] = []
    for scenario_id in scenario_ids:
        if scenario_id not in SCENARIOS:
            raise RuntimeError(f"Unknown scenario: {scenario_id}")
        try:
            if SCENARIOS[scenario_id].get("kind") == "harness":
                if args.mode != "direct-tools":
                    raise RuntimeError("Harness scenarios currently support direct-tools mode only")
                result = _run_harness_scenario(scenario_id, report_dir)
            elif SCENARIOS[scenario_id].get("kind") == "browser-ai-hand":
                if args.mode != "direct-tools":
                    raise RuntimeError("Browser_AI_Hand publish scenario currently supports direct-tools mode only")
                result = _run_instagram_publish_scenario(scenario_id, report_dir)
            elif args.mode == "wrapper-e2e":
                result = _run_wrapper_auto_scenario(scenario_id, report_dir)
            else:
                result = _run_live_scenario(scenario_id, report_dir)
        except Exception as exc:
            result = ScenarioResult(
                scenario_id=scenario_id,
                title=SCENARIOS[scenario_id]["title"],
                mode=args.mode,
                status="failed",
                notes=[str(exc)],
            )
        results.append(result)
        scenario_json = report_dir / scenario_id / "summary.json"
        _write_json(scenario_json, asdict(result))
        ocr_lines = [f"{step.name}\n{step.ocr_text}".strip() for step in result.steps if step.ocr_text]
        if ocr_lines:
            _write_text(report_dir / scenario_id / "ocr.txt", "\n\n".join(ocr_lines))

    _write_json(report_dir / "summary.json", [asdict(result) for result in results])
    _write_text(report_dir / "index.html", _render_report(results))
    print(f"Wrote DAB proof report to {report_dir}")
    return 0 if all(result.status == "passed" for result in results) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run Wizard DAB proof scenarios and build an HTML report.")
    parser.add_argument("--mode", choices=("direct-tools", "wrapper-e2e"), default="direct-tools")
    parser.add_argument("--scenario", choices=tuple(SCENARIOS.keys()), default="")
    parser.add_argument("--suite", choices=tuple(SUITES.keys()), default="generic")
    parser.add_argument("--report-dir", default="", help="Optional output directory for the report bundle")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
