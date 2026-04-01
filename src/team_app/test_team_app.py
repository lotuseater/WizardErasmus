"""
Deterministic end-to-end tests for Wizard Erasmus Team App.

These tests drive the real Win32 UI through the app's file-based automation layer.
They do not rely on DAB, OCR, focus changes, or foreground activation.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import ctypes
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
APP_EXE = ROOT / "build" / "src" / "team_app" / "wizard_team_app.exe"
CMD_FILE = ROOT / "_auto_cmd.json"
RESP_FILE = ROOT / "_auto_resp.jsonl"
EVENTS_FILE = ROOT / "_auto_events.jsonl"
ARTIFACT_FILE = ROOT / "_ui_e2e_result.txt"

STARTUP_WAIT = 2.0
SHORT_TIMEOUT = 10.0
PIPELINE_TIMEOUT = 40.0
POLL_INTERVAL = 0.2
SW_SHOWNOACTIVATE = 4


def get_foreground_hwnd() -> int:
    return int(ctypes.windll.user32.GetForegroundWindow())


class AutomationClient:
    def __init__(self) -> None:
        self.seq = 0

    def send(self, cmd: str, **kwargs) -> dict:
        self.seq += 1
        payload = {"seq": self.seq, "cmd": cmd, **kwargs}

        tmp = CMD_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        for _ in range(20):
            try:
                os.replace(tmp, CMD_FILE)
                break
            except PermissionError:
                time.sleep(0.05)
        else:
            os.replace(tmp, CMD_FILE)

        deadline = time.time() + SHORT_TIMEOUT
        while time.time() < deadline:
            time.sleep(POLL_INTERVAL)
            response = self._find_response(self.seq)
            if response is not None:
                return response
        raise TimeoutError(f"no response for {cmd} seq={self.seq}")

    def _find_response(self, seq: int) -> dict | None:
        if not RESP_FILE.exists():
            return None
        for line in RESP_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if payload.get("seq") == seq:
                return payload
        return None

    def snapshot(self) -> dict:
        return self.send("snapshot")

    def get_chat(self) -> list[dict]:
        return self.send("get_chat").get("lines", [])

    def ui_set_text(self, control: str, text: str) -> dict:
        return self.send("ui_set_text", control=control, text=text)

    def ui_click(self, control: str) -> dict:
        return self.send("ui_click", control=control)

    def ui_send_key(self, control: str, key: str, *, shift: bool = False, ctrl: bool = False, alt: bool = False) -> dict:
        return self.send("ui_send_key", control=control, key=key, shift=shift, ctrl=ctrl, alt=alt)

    def ui_select_combo(self, control: str, index: int) -> dict:
        return self.send("ui_select_combo", control=control, index=index)

    def ui_set_check(self, control: str, checked: bool) -> dict:
        return self.send("ui_set_check", control=control, checked=checked)

    def ui_select_tab(self, control: str, index: int) -> dict:
        return self.send("ui_select_tab", control=control, index=index)

    def ui_invoke(self, action: str) -> dict:
        return self.send("ui_invoke", action=action)

    def select_agent(self, agent_id: str, switch_to_terminal: bool = True) -> dict:
        return self.send("select_agent", agent_id=agent_id, switch_to_terminal=switch_to_terminal)

    def control_text(self, control: str) -> str:
        return self.send("get_control_text", control=control).get("text", "")

    def terminal_text(self, agent_id: str) -> str:
        return self.send("get_terminal_text", agent_id=agent_id).get("text", "")

    def set_headless_prompts(self, enabled: bool) -> dict:
        return self.send("set_headless_prompts", enabled=enabled)

    def answer_trust_prompt(self, approved: bool) -> dict:
        return self.send("answer_trust_prompt", approved=approved)

    def request_project_trust(self, cwd: str) -> dict:
        return self.send("request_project_trust", cwd=cwd)

    def wait_for(self, predicate, timeout: float, message: str):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            last = self.snapshot()
            if predicate(last):
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"{message}: last={last}")

    def wait_for_summary(self, text: str, timeout: float = PIPELINE_TIMEOUT) -> str:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            last = self.control_text("summary")
            if text in last:
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"summary never contained {text!r}: {last[:400]}")

    def wait_for_terminal(self, agent_id: str, text: str, timeout: float = PIPELINE_TIMEOUT) -> str:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            last = self.terminal_text(agent_id)
            if text in last:
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"terminal {agent_id} never contained {text!r}: {last[:400]}")

    def wait_for_chat_text(self, text: str, timeout: float = PIPELINE_TIMEOUT) -> list[dict]:
        deadline = time.time() + timeout
        last: list[dict] = []
        while time.time() < deadline:
            last = self.get_chat()
            if any(text in line.get("text", "") for line in last):
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"chat never contained {text!r}: {last[-5:] if last else last}")


def clean_auto_files() -> None:
    for pattern in ("_auto_*", "_wp_*", "_wr_*", "_ui_e2e_result.txt"):
        for path in glob.glob(str(ROOT / pattern)):
            try:
                os.remove(path)
            except OSError:
                pass


def launch_app(*, headless_prompts: bool = True, home_override: Path | None = None, background: bool = True) -> subprocess.Popen:
    if not APP_EXE.exists():
        raise FileNotFoundError(f"app not found: {APP_EXE}")

    clean_auto_files()
    env = os.environ.copy()
    env["WIZARD_TEAM_APP_HEADLESS_PROMPTS"] = "1" if headless_prompts else "0"
    env["WIZARD_TEAM_APP_NO_ACTIVATE"] = "1" if background else "0"
    if home_override is not None:
        home_override.mkdir(parents=True, exist_ok=True)
        env["USERPROFILE"] = str(home_override)
        env["HOME"] = str(home_override)

    startupinfo = None
    if background:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = SW_SHOWNOACTIVATE

    proc = subprocess.Popen(
        [str(APP_EXE)],
        cwd=str(ROOT),
        env=env,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        startupinfo=startupinfo,
    )
    time.sleep(STARTUP_WAIT)
    return proc


def kill_app(proc: subprocess.Popen) -> None:
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=10,
        )
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


def configure_fake_backend(client: AutomationClient) -> None:
    resp = client.ui_select_combo("launcher", 2)
    assert resp["status"] == "ok", resp
    resp = client.ui_set_text("command", "python src/team_app/fake_agent.py")
    assert resp["status"] == "ok", resp
    resp = client.ui_set_text("model", "")
    assert resp["status"] == "ok", resp
    resp = client.ui_set_check("danger", False)
    assert resp["status"] == "ok", resp


class TestUiAutomation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()

    def test_01_startup_snapshot(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["agents"], 0)
        self.assertIn("codex_cli_available", snap)
        self.assertIn("codex_cli_path", snap)
        self.assertTrue(snap["background_launch_mode"])
        if snap["hwnd"]:
            fg = get_foreground_hwnd()
            if fg:
                self.assertNotEqual(fg, snap["hwnd"])
        self.assertTrue(EVENTS_FILE.exists())

    def test_02_controls_can_be_driven_in_background(self):
        self.assertEqual(self.client.ui_set_text("prompt", "background-safe task")["status"], "ok")
        self.assertEqual(self.client.control_text("prompt"), "background-safe task")
        self.assertEqual(self.client.ui_select_combo("launcher", 2)["status"], "ok")
        self.assertEqual(self.client.ui_set_text("command", "python src/team_app/fake_agent.py")["status"], "ok")
        snap = self.client.snapshot()
        self.assertEqual(snap["default_provider"], "custom-legacy")

    def test_03_multiline_prompt_is_preserved(self):
        text = "first line\r\nsecond line\r\nthird line"
        self.assertEqual(self.client.ui_set_text("prompt", text)["status"], "ok")
        echoed = self.client.control_text("prompt")
        self.assertIn("first line", echoed)
        self.assertIn("second line", echoed)
        self.assertIn("third line", echoed)

    def test_04_shift_enter_keeps_prompt_multiline(self):
        self.assertEqual(self.client.ui_set_text("prompt", "first line")["status"], "ok")
        self.assertEqual(self.client.ui_send_key("prompt", "enter", shift=True)["status"], "ok")
        self.assertEqual(self.client.ui_send_key("prompt", "Z")["status"], "ok")
        echoed = self.client.control_text("prompt")
        self.assertIn("first line", echoed)
        self.assertIn("\n", echoed)
        self.assertTrue(echoed.rstrip().endswith("Z"), echoed)

    def test_05_agent_override_command_is_testable(self):
        configure_fake_backend(self.client)
        self.client.ui_set_text("prompt", "Warm up the team UI")
        self.client.ui_click("go")
        self.client.wait_for(lambda snap: snap["agents"] == 5, PIPELINE_TIMEOUT, "agents did not appear")
        self.client.select_agent("worker-1", switch_to_terminal=False)
        self.client.ui_select_combo("launcher", 1)
        self.client.ui_invoke("agent_override_current")
        snap = self.client.snapshot()
        self.assertEqual(snap["active_provider_by_agent"]["worker-1"], "claude-legacy")


class TestDeterministicPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            "Create a file called '_ui_e2e_result.txt' containing the text 'UI E2E pass'",
        )
        cls.client.ui_click("go")
        cls.client.wait_for(lambda snap: snap["agents"] == 5, PIPELINE_TIMEOUT, "team did not start")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()

    def test_01_pipeline_reaches_summary(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["tab"], 2)
        self.assertEqual(snap["phase"], "complete")
        self.assertEqual(snap["agents"], 5)
        self.assertEqual(snap["default_provider"], "custom-legacy")
        self.assertEqual(snap["terminal_tab_count"], 5)
        self.assertEqual(snap["agent_status_by_agent"]["erasmus"], "complete")
        self.assertEqual(snap["agent_status_by_agent"]["fenrus"], "complete")
        self.assertIn("PASS", self.summary)

    def test_02_worker_terminal_tabs_are_selectable(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.ui_select_tab("agent_tab", 2)["status"], "ok")
        snap = self.client.snapshot()
        self.assertEqual(snap["tab"], 1)
        self.assertEqual(snap["selected_terminal_id"], "worker-1")
        transcript = self.client.wait_for_terminal("worker-1", "Worker 1 complete")
        self.assertIn("Worker 1 complete", transcript)

    def test_03_terminal_composer_routes_messages(self):
        self.client.select_agent("worker-2", switch_to_terminal=True)
        self.assertEqual(self.client.ui_set_text("terminal_input", "Please report current status")["status"], "ok")
        self.assertEqual(self.client.ui_click("terminal_send")["status"], "ok")
        transcript = self.client.wait_for_terminal("worker-2", "Completed the requested step")
        self.assertIn("Completed the requested step", transcript)

    def test_04_chat_enter_submits_without_focus(self):
        self.assertEqual(self.client.ui_select_tab("tab", 0)["status"], "ok")
        self.assertEqual(self.client.ui_set_text("chat_input", "Ping from Enter key")["status"], "ok")
        self.assertEqual(self.client.ui_send_key("chat_input", "enter")["status"], "ok")
        deadline = time.time() + SHORT_TIMEOUT
        while time.time() < deadline:
            chat = self.client.get_chat()
            if any(line.get("sender") == "User" and "Ping from Enter key" in line.get("text", "") for line in chat):
                break
            time.sleep(POLL_INTERVAL)
        else:
            self.fail("chat send via Enter did not add a user line")

    def test_05_requested_artifact_was_created(self):
        self.assertTrue(ARTIFACT_FILE.exists(), f"expected artifact at {ARTIFACT_FILE}")
        self.assertEqual(ARTIFACT_FILE.read_text(encoding="utf-8"), "UI E2E pass")


class TestLeadersChatBootstrap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "chat_input",
            "Create a file called '_ui_e2e_result.txt' containing the text 'UI E2E pass'",
        )
        cls.client.ui_click("chat_send")
        cls.client.wait_for(lambda snap: snap["agents"] == 5, PIPELINE_TIMEOUT, "leaders chat did not bootstrap the team")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()

    def test_leaders_chat_creates_full_team(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["agents"], 5)
        self.assertEqual(snap["terminal_tab_count"], 5)
        self.assertIn(snap["selected_terminal_id"], {"erasmus", "fenrus", "worker-1", "worker-2", "worker-3"})


class TestLeaderOversight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()
        configure_fake_backend(cls.client)
        cls.client.ui_set_text("prompt", "Oversight regression exercise for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(lambda snap: snap["agents"] == 5, PIPELINE_TIMEOUT, "team did not start")
        cls.client.wait_for(
            lambda snap: snap["phase"] == "execution"
            and snap["agent_status_by_agent"]["erasmus"] == "supervising"
            and snap["agent_status_by_agent"]["fenrus"] == "supervising",
            PIPELINE_TIMEOUT,
            "leaders never entered supervising state",
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()

    def test_leaders_can_force_oversight_and_note_each_other(self):
        self.assertEqual(self.client.ui_invoke("force_oversight")["status"], "ok")
        self.client.wait_for_chat_text("sent a supervision note to fenrus", PIPELINE_TIMEOUT)
        self.client.wait_for_chat_text("Acknowledged the peer supervision note", PIPELINE_TIMEOUT)
        self.assertEqual(self.client.ui_invoke("force_oversight")["status"], "ok")
        self.client.wait_for_chat_text("sent a supervision note to erasmus", PIPELINE_TIMEOUT)
        snap = self.client.snapshot()
        self.assertIn(snap["phase"], {"execution", "synthesis", "validation", "complete"})


class TestTrustPromptAutomation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_home = ROOT / "_team_app_test_home"
        if cls.temp_home.exists():
            shutil.rmtree(cls.temp_home)
        cls.proc = launch_app(home_override=cls.temp_home)
        cls.client = AutomationClient()
        cls.client.set_headless_prompts(True)
        cls.project_dir = ROOT / "_team_app_trust_project"
        cls.project_dir.mkdir(exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()
        shutil.rmtree(cls.temp_home, ignore_errors=True)
        shutil.rmtree(cls.project_dir, ignore_errors=True)

    def test_01_trust_request_blocks_without_answer(self):
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "blocked")
        self.assertEqual(resp["trust_status"], "prompt_required")
        self.assertTrue(resp["pending_trust_project"])

    def test_02_trust_request_can_be_denied(self):
        self.client.answer_trust_prompt(False)
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "blocked")
        self.assertEqual(resp["trust_status"], "denied")

    def test_03_trust_request_can_be_approved_headlessly(self):
        self.client.answer_trust_prompt(True)
        resp = self.client.request_project_trust(str(self.project_dir))
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["trust_status"], "trusted")
        config_path = self.temp_home / ".codex" / "config.toml"
        self.assertTrue(config_path.exists())
        self.assertIn("trust_level = \"trusted\"", config_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    os.chdir(ROOT)
    if not APP_EXE.exists():
        print(f"ERROR: app not found at {APP_EXE}")
        print("Build it first: cmake --build build --target wizard_team_app")
        sys.exit(1)
    unittest.main(verbosity=2)
