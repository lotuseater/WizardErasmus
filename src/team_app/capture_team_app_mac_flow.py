from __future__ import annotations

import argparse
import time
from pathlib import Path

from team_app_ui_scenarios import approve_trust_if_prompted, configure_fake_codex_backend
from team_app_ui_test_support import (
    AutomationClient,
    PIPELINE_TIMEOUT,
    POLL_INTERVAL,
    SHORT_TIMEOUT,
    capture_macos_window,
    make_automation_prefix,
    output_dir_for,
    write_json,
)
from test_team_app_mac import kill_app_mac, launch_app_mac


SIMPLE_PROMPT = (
    "Add a short explanatory comment above the compile-guard test in "
    "tests/unit/team_app_shared_compile_guard_test.cpp and stop after tests pass."
)


def capture_step(client: AutomationClient, output_dir: Path, name: str, note: str, *,
                 app_pid: int) -> dict:
    const_timeout = max(SHORT_TIMEOUT, 3.0)
    png_path = output_dir / f"{name}.png"
    internal_png_path = output_dir / f"{name}-internal.png"
    json_path = output_dir / f"{name}.json"
    capture_macos_window(png_path, pid=app_pid)
    internal_response = client.capture_window(internal_png_path, timeout=max(SHORT_TIMEOUT, 12.0))
    if internal_response.get("status") != "ok" or not internal_png_path.exists():
        raise RuntimeError(f"internal capture failed for {name}: {internal_response}")

    snapshot = client.snapshot(timeout=const_timeout)
    active_tab = int(snapshot.get("tab", 0))
    inspect = client.inspect(
        timeout=const_timeout,
        include_chat=active_tab == 0,
        include_summary=active_tab == 2,
        include_terminals=active_tab == 1,
    )

    controls = {
        "prompt": client.control_text("prompt", timeout=const_timeout),
        "chat_input": client.control_text("chat_input", timeout=const_timeout),
        "command": client.control_text("command", timeout=const_timeout),
    }
    metrics: dict[str, dict] = {}
    if active_tab == 0:
        controls["chat_display"] = client.control_text("chat_display", timeout=const_timeout)
        metrics["chat_display"] = client.view_metrics("chat_display", timeout=const_timeout)
    elif active_tab == 1:
        controls["terminal_meta"] = client.control_text("terminal_meta", timeout=const_timeout)
        controls["terminal_rich"] = client.control_text("terminal_rich", timeout=max(SHORT_TIMEOUT, 6.0))
        controls["terminal_input"] = client.control_text("terminal_input", timeout=const_timeout)
        metrics["terminal_rich"] = client.view_metrics("terminal_rich", timeout=const_timeout)
    elif active_tab == 2:
        controls["summary"] = client.control_text("summary", timeout=const_timeout)
        metrics["summary"] = client.view_metrics("summary", timeout=const_timeout)

    payload = {
        "name": name,
        "note": note,
        "captured_at": time.time(),
        "png_path": str(png_path),
        "internal_png_path": str(internal_png_path),
        "snapshot": snapshot,
        "inspect": inspect,
        "controls": controls,
        "metrics": metrics,
    }
    write_json(json_path, payload)
    return {
        "name": name,
        "note": note,
        "png_path": str(png_path),
        "internal_png_path": str(internal_png_path),
        "json_path": str(json_path),
    }


def wait_for_terminal_text(client: AutomationClient, agent_id: str, timeout: float = PIPELINE_TIMEOUT) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if client.terminal_text(agent_id).strip():
            return
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f"terminal {agent_id} stayed empty")


def run_capture_flow(output_dir: Path) -> Path:
    prefix = make_automation_prefix("mac_ui_visual")
    proc = launch_app_mac(
        automation_prefix=prefix,
        extra_env={"WIZARD_TEAM_APP_NO_ACTIVATE": "0"},
    )
    client = AutomationClient(prefix)
    output_dir.mkdir(parents=True, exist_ok=True)
    steps: list[dict] = []

    try:
        steps.append(capture_step(client, output_dir, "00_idle_chat",
                                  "Fresh app launch on the Chat tab.",
                                  app_pid=proc.pid))

        client.ui_select_tab("tab", 1)
        steps.append(capture_step(client, output_dir, "01_idle_terminals",
                                  "Idle Terminals tab before any run.",
                                  app_pid=proc.pid))

        client.ui_select_tab("tab", 2)
        steps.append(capture_step(client, output_dir, "02_idle_summary",
                                  "Idle Summary tab before any run.",
                                  app_pid=proc.pid))

        configure_fake_codex_backend(client, team_mode="simple")
        approve_trust_if_prompted(client)
        client.ui_select_tab("tab", 0)
        client.ui_set_text("prompt", SIMPLE_PROMPT)
        steps.append(capture_step(client, output_dir, "03_simple_ready",
                                  "Simple-mode toolbar configured with a real tiny task.",
                                  app_pid=proc.pid))

        client.ui_click("go")
        client.wait_for_chat_text("Erasmus is creating the initial plan.", PIPELINE_TIMEOUT)
        steps.append(capture_step(client, output_dir, "04_after_go",
                                  "Immediately after Go, on the Chat tab.",
                                  app_pid=proc.pid))

        client.wait_for_chat_text("Target project:", PIPELINE_TIMEOUT)
        steps.append(capture_step(client, output_dir, "05_chat_running",
                                  "Chat tab after the run starts emitting status lines.",
                                  app_pid=proc.pid))

        client.ui_select_tab("tab", 1)
        wait_for_terminal_text(client, "erasmus")
        steps.append(capture_step(client, output_dir, "06_terminal_running",
                                  "Terminals tab while the simple run is active.",
                                  app_pid=proc.pid))

        client.ui_select_tab("tab", 2)
        client.wait_for_summary("## Executor Result", PIPELINE_TIMEOUT)
        steps.append(capture_step(client, output_dir, "07_summary_complete",
                                  "Summary tab after the simple run settles.",
                                  app_pid=proc.pid))

        client.ui_select_tab("tab", 0)
        steps.append(capture_step(client, output_dir, "08_chat_complete",
                                  "Chat tab after the simple run completes.",
                                  app_pid=proc.pid))
    finally:
        kill_app_mac(proc)

    write_json(
        output_dir / "capture_index.json",
        {
            "automation_prefix": prefix,
            "output_dir": str(output_dir),
            "prompt": SIMPLE_PROMPT,
            "steps": steps,
        },
    )
    return output_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture a visual macOS Team App simple-task flow")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for PNG and JSON capture artifacts",
    )
    args = parser.parse_args()
    output_dir = args.output_dir or (output_dir_for(make_automation_prefix("mac_ui_visual_report")) / "visual-flow")
    final_dir = run_capture_flow(output_dir)
    print(final_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
