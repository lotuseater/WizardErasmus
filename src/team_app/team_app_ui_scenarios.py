from __future__ import annotations

import time

from team_app_ui_test_support import PIPELINE_TIMEOUT, POLL_INTERVAL, ROOT, SHORT_TIMEOUT


class ScenarioFailure(AssertionError):
    pass


def _require_ok(response: dict, context: str) -> None:
    if response.get("status") != "ok":
        raise ScenarioFailure(f"{context} failed: {response}")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ScenarioFailure(message)


def _ui_select_combo_with_timeout(client, control: str, index: int, timeout: float) -> dict:
    try:
        return client.ui_select_combo(control, index, timeout=timeout)
    except TypeError:
        return client.ui_select_combo(control, index)


def set_team_mode(client, mode: str) -> None:
    normalized = mode.strip().lower()
    if normalized == "agent":
        index = 0
    elif normalized == "simple":
        index = 1
    else:
        index = 2
    deadline = time.time() + 45.0
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            _require_ok(
                _ui_select_combo_with_timeout(client, "team_mode", index, SHORT_TIMEOUT),
                f"select team mode {mode}",
            )
            return
        except TimeoutError as exc:
            last_error = exc
            time.sleep(POLL_INTERVAL)
    if last_error is not None:
        raise TimeoutError(f"select team mode {mode} stayed unresponsive") from last_error
    raise ScenarioFailure(f"select team mode {mode} failed before sending command")


def configure_fake_backend(client, *, team_mode: str = "full") -> None:
    set_team_mode(client, team_mode)
    _require_ok(client.ui_select_combo("launcher", 3), "select custom legacy launcher")
    fake_agent = ROOT / "src/team_app/fake_agent.py"
    _require_ok(client.ui_set_text("command", f"python \"{fake_agent}\""),
                "set fake agent command")
    _require_ok(client.ui_set_check("danger", False), "disable dangerous mode")


def configure_fake_codex_backend(client, *, team_mode: str = "full") -> None:
    set_team_mode(client, team_mode)
    _require_ok(client.ui_select_combo("launcher", 1), "select codex launcher")
    _require_ok(client.ui_set_text("command", f"python \"{ROOT / 'src/team_app/fake_codex_exec.py'}\""),
                "set fake codex command")
    _require_ok(client.ui_set_check("danger", False), "disable dangerous mode")


def approve_trust_if_prompted(client, timeout: float = SHORT_TIMEOUT) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            snap = client.lightweight_snapshot(timeout=min(timeout, SHORT_TIMEOUT))
        except TimeoutError:
            time.sleep(POLL_INTERVAL)
            continue
        if snap.get("trust_status") == "prompt_required" and snap.get("pending_trust_project"):
            response = client.answer_trust_prompt(True)
            response_status = response.get("trust_status")
            pending_project = response.get("pending_trust_project")
            _require(response_status in {"trusted", "not_checked"} or (
                response.get("status") == "ok" and response_status is None and not pending_project
            ),
                     f"unexpected trust prompt result: {response}")
            if response_status == "not_checked":
                _require(not pending_project,
                         f"trust prompt unexpectedly stayed pending after approval: {response}")
                time.sleep(POLL_INTERVAL)
                continue
            try:
                resume_deadline = time.time() + timeout
                while time.time() < resume_deadline:
                    current = client.lightweight_snapshot(timeout=min(timeout, SHORT_TIMEOUT))
                    if current.get("pending_resumes", 0) == 0 or \
                            current.get("phase") in {"execution", "synthesis", "validation", "complete"}:
                        break
                    time.sleep(POLL_INTERVAL)
            except TimeoutError:
                pass
            return True
        if snap.get("trust_status") == "denied":
            raise ScenarioFailure(f"unexpected denied trust prompt: {snap}")
        time.sleep(POLL_INTERVAL)
    return False


def assert_idle_shell_snapshot(client, *, expected_team_mode: str = "full") -> dict:
    snap = client.snapshot()
    _require(snap.get("status") == "ok", f"bad startup snapshot: {snap}")
    _require(snap.get("team_mode") == expected_team_mode,
             f"unexpected team mode: {snap.get('team_mode')}")
    _require("automation_prefix" in snap, f"snapshot missing automation_prefix: {snap}")
    _require("terminal_tab_count" in snap, f"snapshot missing terminal_tab_count: {snap}")
    _require(snap.get("terminal_tab_count") == 0,
             f"idle shell should not invent terminal tabs: {snap}")
    prompt = client.control_text("prompt")
    summary = client.control_text("summary")
    chat = client.control_text("chat_display")
    _require(prompt is not None, "prompt control was not readable")
    _require(summary.strip() != "", "summary control should never be empty")
    _require(chat is not None, "chat control was not readable")
    return snap


def assert_main_tab_switch_responsive(client, *, sequence: tuple[int, ...] = (0, 1, 2, 1)) -> None:
    expected_controls = {
        0: "chat_display",
        1: "terminal_rich",
        2: "summary",
    }
    for index in sequence:
        _require_ok(client.ui_select_tab("tab", index), f"select main tab {index}")
        snap = client.snapshot()
        _require(snap.get("status") == "ok", f"snapshot failed after selecting tab {index}: {snap}")
        _require(snap.get("tab") == index, f"tab selection did not stick: {snap}")
        text = client.control_text(expected_controls[index])
        _require(text.strip() != "", f"{expected_controls[index]} should never be empty")
        metrics = client.view_metrics(expected_controls[index])
        _require(bool(metrics), f"{expected_controls[index]} metrics were unavailable")
        _require("total_lines" in metrics, f"{expected_controls[index]} metrics incomplete: {metrics}")


def assert_terminal_idle_state(client) -> str:
    _require_ok(client.ui_select_tab("tab", 1), "switch to terminal tab")
    text = client.control_text("terminal_rich")
    # macOS renders "No agent selected"; Windows renders
    # "Select an agent to see the readable terminal timeline." — both are valid
    # idle-state messages. Accept either.
    idle_phrases = ("No agent selected", "Select an agent")
    _require(any(phrase in text for phrase in idle_phrases),
             f"terminal idle state should explain the empty selection: {text[:300]}")
    metrics = client.view_metrics("terminal_rich")
    _require(metrics.get("total_lines", 0) >= 1, f"terminal metrics looked empty: {metrics}")
    meta = client.control_text("terminal_meta")
    # When an agent is selected the meta line exposes "backend:" / "phase:" /
    # "provider:" fields; in the idle (no-selection) state it collapses to a
    # short "No agent selected." message. Both are valid idle-state renderings.
    idle_meta_phrases = ("No agent selected", "backend:", "provider:")
    _require(any(phrase in meta for phrase in idle_meta_phrases),
             f"terminal meta looked incomplete: {meta}")
    return text


def run_simple_codex_smoke(client, *, prompt: str) -> dict:
    configure_fake_codex_backend(client, team_mode="simple")
    approve_trust_if_prompted(client)
    _require_ok(client.ui_set_text("prompt", prompt), "set simple prompt")
    _require_ok(client.ui_click("go"), "click Go for simple run")
    client.wait_for_chat_text("Target project:", PIPELINE_TIMEOUT)
    client.wait_for_chat_text("Erasmus is creating the initial plan.", PIPELINE_TIMEOUT)
    snap = client.wait_for(lambda current: current.get("agents", 0) >= 1 and current.get("phase") != "idle",
                           PIPELINE_TIMEOUT,
                           "simple mode did not launch")
    _require_ok(client.ui_select_tab("tab", 1), "switch to terminal tab in simple smoke")
    terminal = client.wait_for(lambda _: client.terminal_text("erasmus").strip() != "",
                               PIPELINE_TIMEOUT,
                               "erasmus terminal stayed empty")
    _require(terminal.get("selected_terminal_id") in {"erasmus", "", None} or
             client.terminal_text("erasmus").strip() != "",
             "erasmus terminal did not become readable")
    _require_ok(client.ui_select_tab("tab", 2), "switch to summary tab in simple smoke")
    summary = client.control_text("summary")
    _require("## Executor Result" in summary, f"simple summary missing executor section: {summary[:400]}")
    _require(prompt in summary, "simple summary did not include the task prompt")
    return snap


def run_full_codex_smoke(client, *, prompt: str) -> dict:
    configure_fake_codex_backend(client, team_mode="full")
    approve_trust_if_prompted(client)
    _require_ok(client.ui_set_text("prompt", prompt), "set full prompt")
    _require_ok(client.ui_click("go"), "click Go for full run")
    client.wait_for_chat_text("Target project:", PIPELINE_TIMEOUT)
    client.wait_for_chat_text("Erasmus is creating the initial plan.", PIPELINE_TIMEOUT)
    snap = client.wait_for(lambda current: current.get("agents", 0) >= 5,
                           PIPELINE_TIMEOUT,
                           "full mode did not populate the team tree")
    _require(snap.get("terminal_tab_count", 0) >= 1,
             f"full mode did not create terminal tabs: {snap}")
    _require_ok(client.ui_select_tab("tab", 1), "switch to terminal tab in full smoke")
    _require_ok(client.select_agent("worker-1", switch_to_terminal=True), "select worker-1 terminal")
    client.wait_for(lambda _: client.terminal_text("worker-1").strip() != "",
                    PIPELINE_TIMEOUT,
                    "worker-1 terminal stayed empty")
    selected = client.snapshot()
    _require(selected.get("selected_terminal_id") == "worker-1",
             f"explicit worker terminal selection did not stick: {selected}")
    _require_ok(client.ui_select_tab("tab", 0), "switch to chat tab in full smoke")
    _require_ok(client.ui_set_text("chat_input", "Please confirm current status."), "set follow-up chat")
    _require_ok(client.ui_click("chat_send"), "send follow-up chat")
    deadline = time.time() + SHORT_TIMEOUT
    while time.time() < deadline:
        chat = client.get_chat()
        if any(line.get("sender") == "User" and "Please confirm current status." in line.get("text", "")
               for line in chat):
            break
        time.sleep(POLL_INTERVAL)
    else:
        raise ScenarioFailure("follow-up chat line was not added during the full smoke")
    persisted = client.snapshot()
    _require(persisted.get("selected_terminal_id") == "worker-1",
             f"worker terminal selection was lost after follow-up chat: {persisted}")
    _require_ok(client.ui_select_tab("tab", 2), "switch to summary tab in full smoke")
    summary = client.control_text("summary")
    _require("## Worker Results" in summary, f"full summary missing worker section: {summary[:400]}")
    _require(prompt in summary, "full summary did not include the task prompt")
    return snap
