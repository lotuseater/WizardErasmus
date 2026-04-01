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
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
APP_EXE = ROOT / "build" / "src" / "team_app" / "wizard_team_app.exe"
ARTIFACT_FILE = ROOT / "_ui_e2e_result.txt"

STARTUP_WAIT = 2.0
SHORT_TIMEOUT = 10.0
PIPELINE_TIMEOUT = 40.0
POLL_INTERVAL = 0.2
SW_SHOWNOACTIVATE = 4


def get_foreground_hwnd() -> int:
    return int(ctypes.windll.user32.GetForegroundWindow())


def automation_paths(prefix: str) -> tuple[Path, Path, Path]:
    return (
        ROOT / f"{prefix}_cmd.json",
        ROOT / f"{prefix}_resp.jsonl",
        ROOT / f"{prefix}_events.jsonl",
    )


def make_automation_prefix(tag: str) -> str:
    return f"_auto_{tag}_{os.getpid()}_{uuid.uuid4().hex[:8]}"


class AutomationClient:
    def __init__(self, automation_prefix: str) -> None:
        self.seq = 0
        self.automation_prefix = automation_prefix
        self.cmd_file, self.resp_file, self.events_file = automation_paths(automation_prefix)

    def send(self, cmd: str, **kwargs) -> dict:
        self.seq += 1
        payload = {"seq": self.seq, "cmd": cmd, **kwargs}

        tmp = self.cmd_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        for _ in range(20):
            try:
                os.replace(tmp, self.cmd_file)
                break
            except PermissionError:
                time.sleep(0.05)
        else:
            os.replace(tmp, self.cmd_file)

        deadline = time.time() + SHORT_TIMEOUT
        while time.time() < deadline:
            time.sleep(POLL_INTERVAL)
            response = self._find_response(self.seq)
            if response is not None:
                return response
        raise TimeoutError(f"no response for {cmd} seq={self.seq}")

    def _find_response(self, seq: int) -> dict | None:
        if not self.resp_file.exists():
            return None
        for line in self.resp_file.read_text(encoding="utf-8", errors="replace").splitlines():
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


def clean_auto_files(automation_prefix: str | None = None) -> None:
    patterns = (
        f"{automation_prefix}_cmd.json",
        f"{automation_prefix}_resp.jsonl",
        f"{automation_prefix}_events.jsonl",
    ) if automation_prefix else ("_auto_*", "_wp_*", "_wr_*", "_ui_e2e_result.txt")
    for pattern in patterns:
        for path in glob.glob(str(ROOT / pattern)):
            try:
                os.remove(path)
            except OSError:
                pass


def launch_app(*, automation_prefix: str, headless_prompts: bool = True,
               home_override: Path | None = None, background: bool = True,
               extra_env: dict[str, str] | None = None) -> subprocess.Popen:
    if not APP_EXE.exists():
        raise FileNotFoundError(f"app not found: {APP_EXE}")

    clean_auto_files(automation_prefix)
    env = os.environ.copy()
    env["WIZARD_TEAM_APP_AUTOMATION_PREFIX"] = automation_prefix
    env["WIZARD_TEAM_APP_HEADLESS_PROMPTS"] = "1" if headless_prompts else "0"
    env["WIZARD_TEAM_APP_NO_ACTIVATE"] = "1" if background else "0"
    if extra_env:
        env.update(extra_env)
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


def configure_fake_codex_backend(client: AutomationClient) -> None:
    resp = client.ui_select_combo("launcher", 0)
    assert resp["status"] == "ok", resp
    resp = client.ui_set_text("command", "python src/team_app/fake_codex_exec.py")
    assert resp["status"] == "ok", resp
    resp = client.ui_set_text("model", "")
    assert resp["status"] == "ok", resp
    resp = client.ui_set_check("danger", False)
    assert resp["status"] == "ok", resp


class TestUiAutomation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("ui")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        cls.detect_path_dir = ROOT / "_team_app_detect_path"
        cls.detect_path_dir.mkdir(exist_ok=True)
        cls.detect_path_file = cls.detect_path_dir / "notes.md"
        cls.detect_path_file.write_text("path detection", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        shutil.rmtree(cls.detect_path_dir, ignore_errors=True)

    def test_01_startup_snapshot(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["agents"], 0)
        self.assertIn("codex_cli_available", snap)
        self.assertIn("codex_cli_path", snap)
        self.assertEqual(snap["automation_prefix"], self.automation_prefix)
        self.assertTrue(snap["background_launch_mode"])
        if snap["hwnd"]:
            fg = get_foreground_hwnd()
            if fg:
                self.assertNotEqual(fg, snap["hwnd"])
        self.assertTrue(self.client.events_file.exists())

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
        self.client.wait_for(lambda snap: snap["agents"] >= 5, PIPELINE_TIMEOUT, "agents did not appear")
        self.client.select_agent("worker-1", switch_to_terminal=False)
        self.client.ui_select_combo("launcher", 1)
        self.client.ui_invoke("agent_override_current")
        snap = self.client.snapshot()
        self.assertEqual(snap["active_provider_by_agent"]["worker-1"], "claude-legacy")

    def test_06_file_paths_are_normalized_to_project_directory(self):
        configure_fake_backend(self.client)
        before = self.client.snapshot()["chat_lines"]
        self.client.ui_set_text("prompt", f"Please inspect {self.detect_path_file} and continue the work there.")
        self.client.ui_click("go")
        self.client.wait_for(lambda snap: snap["chat_lines"] > before, PIPELINE_TIMEOUT, "file-path prompt was not processed")
        self.client.wait_for_chat_text(f"Target project: {self.detect_path_dir}", PIPELINE_TIMEOUT)
        chat = self.client.get_chat()
        target_lines = [line["text"] for line in chat if line.get("sender") == "System" and line.get("text", "").startswith("Target project: ")]
        self.assertTrue(target_lines, chat)
        self.assertIn(str(self.detect_path_dir), target_lines[-1])
        self.assertNotIn(str(self.detect_path_file), target_lines[-1])


class TestDeterministicPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("pipeline")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            "Create a file called '_ui_e2e_result.txt' containing the text 'UI E2E pass'",
        )
        cls.client.ui_click("go")
        cls.client.wait_for(lambda snap: snap["agents"] >= 14, PIPELINE_TIMEOUT, "full team did not start")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_01_pipeline_reaches_summary(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["tab"], 2)
        self.assertEqual(snap["phase"], "complete")
        self.assertEqual(snap["agents"], 14)
        self.assertEqual(snap["default_provider"], "custom-legacy")
        self.assertEqual(snap["terminal_tab_count"], 14)
        self.assertEqual(snap["agent_status_by_agent"]["erasmus"], "complete")
        self.assertEqual(snap["agent_status_by_agent"]["fenrus"], "complete")
        self.assertEqual(snap["tree_children_by_agent"]["erasmus"], ["worker-1", "worker-2", "worker-3"])
        self.assertEqual(len(snap["tree_children_by_agent"]["worker-1"]), 3)
        self.assertIn("PASS", self.summary)

    def test_02_worker_terminal_tabs_are_selectable(self):
        self.assertEqual(self.client.ui_select_tab("tab", 1)["status"], "ok")
        self.assertEqual(self.client.select_agent("worker-1", switch_to_terminal=True)["status"], "ok")
        snap = self.client.snapshot()
        self.assertEqual(snap["tab"], 1)
        self.assertEqual(snap["selected_terminal_id"], "worker-1")
        transcript = self.client.wait_for_terminal("worker-1", "worker-1 synthesis complete")
        self.assertIn("worker-1 synthesis complete", transcript)
        self.assertEqual(self.client.select_agent("worker-1-subworker-1", switch_to_terminal=True)["status"], "ok")
        subworker_transcript = self.client.wait_for_terminal("worker-1-subworker-1", "worker-1-subworker-1 complete")
        self.assertIn("worker-1-subworker-1 complete", subworker_transcript)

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
        cls.automation_prefix = make_automation_prefix("leaders")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text(
            "chat_input",
            "Create a file called '_ui_e2e_result.txt' containing the text 'UI E2E pass'",
        )
        cls.client.ui_click("chat_send")
        cls.client.wait_for(lambda snap: snap["agents"] >= 14, PIPELINE_TIMEOUT, "leaders chat did not bootstrap the team")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)

    def test_leaders_chat_creates_full_team(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["agents"], 14)
        self.assertEqual(snap["terminal_tab_count"], 14)
        self.assertIn(snap["selected_terminal_id"], {"erasmus", "fenrus", "worker-1", "worker-2", "worker-3"})


class TestCodexResume(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("codex_resume")
        cls.state_file = ROOT / f"{cls.automation_prefix}_fake_codex_state.json"
        if cls.state_file.exists():
            cls.state_file.unlink()
        cls.proc = launch_app(
            automation_prefix=cls.automation_prefix,
            extra_env={
                "WIZARD_FAKE_CODEX_FAIL_ONCE": "1",
                "WIZARD_FAKE_CODEX_STATE": str(cls.state_file),
            },
        )
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_codex_backend(cls.client)
        cls.client.ui_set_text(
            "prompt",
            "Create a file called '_ui_e2e_result.txt' containing the text 'resume pass'",
        )
        cls.client.ui_click("go")
        cls.client.wait_for(
            lambda snap: snap["pending_resumes"] >= 1,
            PIPELINE_TIMEOUT,
            "codex failure did not produce a resumable task",
        )
        cls.client.ui_set_text("chat_input", "go on")
        cls.client.ui_click("chat_send")
        cls.summary = cls.client.wait_for_summary("VERDICT: PASS", PIPELINE_TIMEOUT)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
        if cls.state_file.exists():
            cls.state_file.unlink()

    def test_go_on_resumes_failed_codex_run(self):
        snap = self.client.snapshot()
        self.assertEqual(snap["phase"], "complete")
        self.assertEqual(snap["pending_resumes"], 0)
        self.assertTrue(ARTIFACT_FILE.exists())
        self.assertEqual(ARTIFACT_FILE.read_text(encoding="utf-8"), "resume pass")
        self.assertIn("VERDICT: PASS", self.summary)


class TestLeaderOversight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.automation_prefix = make_automation_prefix("oversight")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix)
        cls.client = AutomationClient(cls.automation_prefix)
        configure_fake_backend(cls.client)
        cls.client.ui_set_text("prompt", "Oversight regression exercise for Team App")
        cls.client.ui_click("go")
        cls.client.wait_for(lambda snap: snap["agents"] >= 14, PIPELINE_TIMEOUT, "team did not start")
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
        clean_auto_files(cls.automation_prefix)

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
        cls.automation_prefix = make_automation_prefix("trust")
        cls.proc = launch_app(automation_prefix=cls.automation_prefix, home_override=cls.temp_home)
        cls.client = AutomationClient(cls.automation_prefix)
        cls.client.set_headless_prompts(True)
        cls.project_dir = ROOT / "_team_app_trust_project"
        cls.project_dir.mkdir(exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files(cls.automation_prefix)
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


class TestMultiInstanceIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefix_a = make_automation_prefix("multi_a")
        cls.prefix_b = make_automation_prefix("multi_b")
        cls.proc_a = launch_app(automation_prefix=cls.prefix_a)
        cls.proc_b = launch_app(automation_prefix=cls.prefix_b)
        cls.client_a = AutomationClient(cls.prefix_a)
        cls.client_b = AutomationClient(cls.prefix_b)
        configure_fake_backend(cls.client_a)
        configure_fake_backend(cls.client_b)

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc_a)
        kill_app(cls.proc_b)
        clean_auto_files(cls.prefix_a)
        clean_auto_files(cls.prefix_b)

    def test_instances_do_not_cross_talk(self):
        self.assertEqual(self.client_a.snapshot()["automation_prefix"], self.prefix_a)
        self.assertEqual(self.client_b.snapshot()["automation_prefix"], self.prefix_b)

        self.client_a.ui_set_text("prompt", "Instance A multi-instance isolation task")
        self.client_a.ui_click("go")
        self.client_a.wait_for(lambda snap: snap["agents"] >= 14, PIPELINE_TIMEOUT, "instance A did not start")

        snap_b = self.client_b.snapshot()
        self.assertEqual(snap_b["agents"], 0)
        self.assertEqual(snap_b["phase"], "idle")
        self.assertFalse(any(
            "Instance A multi-instance isolation task" in line.get("text", "")
            for line in self.client_b.get_chat()
        ))

        self.client_b.ui_set_text("prompt", "Instance B multi-instance isolation task")
        self.client_b.ui_click("go")
        self.client_b.wait_for(lambda snap: snap["agents"] >= 14, PIPELINE_TIMEOUT, "instance B did not start")

        snap_a = self.client_a.snapshot()
        snap_b = self.client_b.snapshot()
        self.assertEqual(snap_a["automation_prefix"], self.prefix_a)
        self.assertEqual(snap_b["automation_prefix"], self.prefix_b)
        self.assertEqual(snap_a["agents"], 14)
        self.assertEqual(snap_b["agents"], 14)
        self.assertTrue(self.client_a.events_file.exists())
        self.assertTrue(self.client_b.events_file.exists())


if __name__ == "__main__":
    os.chdir(ROOT)
    if not APP_EXE.exists():
        print(f"ERROR: app not found at {APP_EXE}")
        print("Build it first: cmake --build build --target wizard_team_app")
        sys.exit(1)
    unittest.main(verbosity=2)
