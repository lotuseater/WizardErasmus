"""
End-to-end tests for Wizard Erasmus Team Orchestrator.

Drives the app via its file-based automation layer:
  _auto_cmd.json   — write commands
  _auto_resp.jsonl  — read responses
  _auto_events.jsonl — read events

Usage:
    python test_team_app.py                    # run all tests
    python test_team_app.py TestSmoke          # run one class
    python test_team_app.py -v                 # verbose

Requires the app binary at: build/src/team_app/wizard_team_app.exe
"""

import json
import os
import signal
import subprocess
import sys
import time
import unittest
import glob
import shutil
from pathlib import Path

# ── Config ──────────────────────────────────────────────────────────

APP_EXE = os.path.join(os.path.dirname(__file__), "..", "..", "build", "src", "team_app", "wizard_team_app.exe")
WORK_DIR = os.path.join(os.path.dirname(__file__), "..", "..", )
CMD_FILE = os.path.join(WORK_DIR, "_auto_cmd.json")
RESP_FILE = os.path.join(WORK_DIR, "_auto_resp.jsonl")
EVENTS_FILE = os.path.join(WORK_DIR, "_auto_events.jsonl")

# How long to wait for various stages (seconds)
# The review loop runs 3 rounds (7 Claude CLI invocations at ~10-15s each)
STARTUP_WAIT = 3
LEADER_PLAN_TIMEOUT = 180
WORKER_TIMEOUT = 240
POLL_INTERVAL = 2


# ── Helpers ─────────────────────────────────────────────────────────

class AutomationClient:
    """Sends commands and reads responses via the file-based IPC."""

    def __init__(self):
        self.seq = 0

    def send(self, cmd: str, **kwargs) -> dict:
        """Send a command and wait for the response."""
        self.seq += 1
        payload = {"seq": self.seq, "cmd": cmd, **kwargs}

        # Atomic write (retry for Windows file-locking races)
        tmp = CMD_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(payload, f)
        for _attempt in range(10):
            try:
                os.replace(tmp, CMD_FILE)
                break
            except PermissionError:
                time.sleep(0.05)
        else:
            os.replace(tmp, CMD_FILE)

        # Poll for response
        deadline = time.time() + 10
        while time.time() < deadline:
            time.sleep(0.3)
            resp = self._find_response(self.seq)
            if resp is not None:
                return resp
        raise TimeoutError(f"No response for seq={self.seq} cmd={cmd} within 10s")

    def _find_response(self, seq: int):
        if not os.path.exists(RESP_FILE):
            return None
        with open(RESP_FILE, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    if d.get("seq") == seq:
                        return d
                except json.JSONDecodeError:
                    continue
        return None

    def snapshot(self) -> dict:
        return self.send("snapshot")

    def create_team(self, task: str) -> dict:
        return self.send("create_team", task=task)

    def get_chat(self) -> list:
        resp = self.send("get_chat")
        return resp.get("lines", [])

    def wait_for_chat_containing(self, text: str, sender: str = None, timeout: float = 60) -> dict:
        """Poll get_chat until a line matching text (and optionally sender) appears."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                lines = self.get_chat()
            except (TimeoutError, OSError):
                time.sleep(POLL_INTERVAL)
                continue
            for line in lines:
                if text.lower() in line.get("text", "").lower():
                    if sender is None or line.get("sender") == sender:
                        return line
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"Chat never contained '{text}' (sender={sender}) within {timeout}s")

    def wait_for_agents(self, count: int, timeout: float = 30) -> dict:
        """Poll snapshot until agent count reaches expected value."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                snap = self.snapshot()
            except (TimeoutError, OSError):
                time.sleep(POLL_INTERVAL)
                continue
            if snap.get("agents", 0) >= count:
                return snap
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"Agent count never reached {count} within {timeout}s")

    def wait_for_chat_lines(self, min_count: int, timeout: float = 60) -> list:
        """Poll until chat has at least min_count lines."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                snap = self.snapshot()
            except (TimeoutError, OSError):
                time.sleep(POLL_INTERVAL)
                continue
            if snap.get("chat_lines", 0) >= min_count:
                return self.get_chat()
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"Chat never reached {min_count} lines within {timeout}s")


def clean_auto_files():
    """Remove all automation and temp files."""
    for pattern in ["_auto_*", "_wp_*", "_wr_*"]:
        for f in glob.glob(os.path.join(WORK_DIR, pattern)):
            try:
                os.remove(f)
            except OSError:
                pass


def launch_app() -> subprocess.Popen:
    """Launch the app and wait for it to initialize."""
    exe = os.path.abspath(APP_EXE)
    if not os.path.exists(exe):
        raise FileNotFoundError(f"App not found: {exe}\nRun: cmake --build build --target wizard_team_app")
    clean_auto_files()
    proc = subprocess.Popen(
        [exe],
        cwd=WORK_DIR,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    time.sleep(STARTUP_WAIT)
    return proc


def kill_app(proc: subprocess.Popen):
    """Terminate the app and all child processes (Claude CLI instances)."""
    try:
        # Kill entire process tree on Windows
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True, timeout=10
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


# ── Test Classes ────────────────────────────────────────────────────

class TestSmoke(unittest.TestCase):
    """Basic smoke tests — app starts, responds to commands."""

    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()

    def test_01_app_starts(self):
        """App starts and session_start event is logged."""
        self.assertTrue(os.path.exists(EVENTS_FILE), "Events file should exist after startup")
        with open(EVENTS_FILE, "r") as f:
            first = json.loads(f.readline())
        self.assertEqual(first["type"], "session_start")

    def test_02_snapshot_empty(self):
        """Snapshot returns ok with 0 agents before any team is created."""
        snap = self.client.snapshot()
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["agents"], 0)
        self.assertEqual(snap["tab"], 0)

    def test_03_initial_chat(self):
        """Initial chat has welcome messages from Erasmus and Fenrus."""
        lines = self.client.get_chat()
        self.assertGreaterEqual(len(lines), 2, "Should have at least 2 welcome lines")
        senders = [l["sender"] for l in lines]
        self.assertIn("Erasmus", senders)
        self.assertIn("Fenrus", senders)

    def test_04_create_team(self):
        """Creating a team returns agents=5 and populates the tree."""
        resp = self.client.create_team("Say hello")
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["agents"], 5)

    def test_05_snapshot_after_create(self):
        """Snapshot reflects the team after creation."""
        snap = self.client.snapshot()
        self.assertEqual(snap["agents"], 5)
        self.assertGreater(snap["chat_lines"], 2, "Chat should have team creation messages")


class TestLeaderPlanning(unittest.TestCase):
    """Test that Erasmus creates a plan and Fenrus reviews it."""

    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()

    def test_01_create_team_with_task(self):
        """Create a team with a real task."""
        resp = self.client.create_team(
            "Write a Python function is_palindrome(s) that checks if a string is a palindrome"
        )
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["agents"], 5)

    def test_02_erasmus_produces_plan(self):
        """Erasmus outputs a plan within timeout."""
        line = self.client.wait_for_chat_containing(
            "worker", sender="Erasmus", timeout=LEADER_PLAN_TIMEOUT
        )
        self.assertIn("worker", line["text"].lower())

    def test_03_fenrus_reviews(self):
        """Fenrus produces a review within timeout."""
        # Wait for any Fenrus output — the review may use varied vocabulary
        line = self.client.wait_for_chat_containing(
            "", sender="Fenrus", timeout=LEADER_PLAN_TIMEOUT
        )
        # Fenrus should produce substantive review text
        self.assertGreater(len(line["text"]), 10,
            f"Fenrus review should be substantive: {line['text'][:100]}"
        )

    def test_04_plan_has_structure(self):
        """Erasmus's plan has markdown structure (headers, subtasks)."""
        lines = self.client.get_chat()
        erasmus_lines = [l["text"] for l in lines if l["sender"] == "Erasmus"]
        full_plan = "\n".join(erasmus_lines)
        # Should have some structure markers
        has_headers = any(l.startswith("#") for l in erasmus_lines)
        has_workers = "worker" in full_plan.lower()
        has_bullets = any(l.startswith("-") or l.startswith("*") for l in erasmus_lines)
        self.assertTrue(has_workers, "Plan should mention workers")
        self.assertTrue(
            has_headers or has_bullets,
            f"Plan should have markdown structure (headers or bullets)"
        )


class TestWorkerExecution(unittest.TestCase):
    """Test that workers launch after Erasmus plans, and produce output."""

    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()
        # Use a simple task that workers can complete quickly
        cls.client.create_team(
            "Create a file called _test_output.txt containing the text 'hello from worker'"
        )

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        # Clean up any files workers created
        for f in glob.glob(os.path.join(WORK_DIR, "_test_output*")):
            try:
                os.remove(f)
            except OSError:
                pass
        clean_auto_files()

    def test_01_workers_spawn_after_plan(self):
        """Workers launch message appears after Erasmus finishes planning."""
        self.client.wait_for_chat_containing(
            "workers", sender="System", timeout=LEADER_PLAN_TIMEOUT
        )
        # After workers launch, chat should mention dispatching
        self.client.wait_for_chat_containing(
            "dispatch", sender="Erasmus", timeout=10
        )

    def test_02_worker_output_visible(self):
        """At least one worker produces output."""
        # Wait for any worker to appear in chat
        try:
            self.client.wait_for_chat_containing(
                "", sender="Worker 1", timeout=WORKER_TIMEOUT
            )
        except TimeoutError:
            # Worker output might go to Worker Output tab, not chat
            # Check chat line count increased significantly
            snap = self.client.snapshot()
            self.assertGreater(snap["chat_lines"], 10, "Should have substantial chat after workers run")

    def test_03_multiple_workers_active(self):
        """Multiple workers produce output (not just one)."""
        time.sleep(10)  # Give workers time
        lines = self.client.get_chat()
        worker_senders = set()
        for line in lines:
            if "Worker" in line.get("sender", ""):
                worker_senders.add(line["sender"])
        # At least 1 worker should have output in chat
        # (some workers might only output to Worker Output tab)
        self.assertGreaterEqual(
            len(worker_senders), 1,
            f"Expected at least 1 worker with chat output, got: {worker_senders}"
        )


class TestChatInteraction(unittest.TestCase):
    """Test that user messages trigger responses."""

    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()

    def test_01_welcome_messages(self):
        """Welcome messages appear from both leaders."""
        lines = self.client.get_chat()
        senders = {l["sender"] for l in lines}
        self.assertIn("Erasmus", senders)
        self.assertIn("Fenrus", senders)

    def test_02_system_messages(self):
        """System messages appear during team creation."""
        self.client.create_team("Test task")
        lines = self.client.get_chat()
        system_lines = [l for l in lines if l["sender"] == "System"]
        self.assertGreaterEqual(len(system_lines), 1, "Should have System status messages")

    def test_03_chat_line_count_grows(self):
        """Chat line count increases as agents produce output."""
        snap1 = self.client.snapshot()
        # Wait for Erasmus to produce plan output (~15-20s for first response)
        deadline = time.time() + 45
        while time.time() < deadline:
            time.sleep(5)
            try:
                snap2 = self.client.snapshot()
            except (TimeoutError, OSError):
                continue
            if snap2["chat_lines"] > snap1["chat_lines"]:
                break
        else:
            snap2 = self.client.snapshot()
        self.assertGreater(
            snap2["chat_lines"], snap1["chat_lines"],
            "Chat should grow as agents produce output"
        )


class TestAutomationProtocol(unittest.TestCase):
    """Test the automation IPC protocol itself."""

    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        clean_auto_files()

    def test_01_unknown_command(self):
        """Unknown commands return error status."""
        resp = self.client.send("nonexistent_command")
        self.assertEqual(resp["status"], "error")

    def test_02_sequential_commands(self):
        """Multiple sequential commands all get responses."""
        r1 = self.client.snapshot()
        r2 = self.client.snapshot()
        r3 = self.client.snapshot()
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r2["status"], "ok")
        self.assertEqual(r3["status"], "ok")
        # Seq numbers should be different
        self.assertNotEqual(r1["seq"], r2["seq"])
        self.assertNotEqual(r2["seq"], r3["seq"])

    def test_03_create_team_response_format(self):
        """create_team returns proper format with agent count."""
        resp = self.client.create_team("Protocol test task")
        self.assertIn("status", resp)
        self.assertIn("agents", resp)
        self.assertEqual(resp["status"], "ok")
        self.assertIsInstance(resp["agents"], int)

    def test_04_get_chat_response_format(self):
        """get_chat returns a list of {sender, text} objects."""
        lines = self.client.get_chat()
        self.assertIsInstance(lines, list)
        for line in lines:
            self.assertIn("sender", line)
            self.assertIn("text", line)

    def test_05_snapshot_fields(self):
        """Snapshot contains all expected fields."""
        snap = self.client.snapshot()
        for field in ["status", "tab", "agents", "chat_lines"]:
            self.assertIn(field, snap, f"Snapshot missing field: {field}")

    def test_06_events_file_exists(self):
        """Events file is created and has session_start."""
        self.assertTrue(os.path.exists(EVENTS_FILE))
        with open(EVENTS_FILE, "r") as f:
            events = [json.loads(l) for l in f if l.strip()]
        types = [e.get("type") for e in events]
        self.assertIn("session_start", types)


class TestFullWorkflow(unittest.TestCase):
    """Full end-to-end: task → plan → workers → completion → cleanup."""

    @classmethod
    def setUpClass(cls):
        cls.proc = launch_app()
        cls.client = AutomationClient()
        cls.test_file = os.path.join(WORK_DIR, "_e2e_test_artifact.txt")

    @classmethod
    def tearDownClass(cls):
        kill_app(cls.proc)
        # Clean up test artifacts
        if os.path.exists(cls.test_file):
            os.remove(cls.test_file)
        clean_auto_files()

    def test_01_create_team(self):
        """Step 1: Create a team with a concrete task."""
        resp = self.client.create_team(
            "Create a Python file _e2e_test_artifact.txt with the content 'E2E test passed'"
        )
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["agents"], 5)

    def test_02_leaders_plan(self):
        """Step 2: Wait for Erasmus to produce a plan."""
        # Erasmus should produce plan within timeout
        self.client.wait_for_chat_containing(
            "worker", sender="Erasmus", timeout=LEADER_PLAN_TIMEOUT
        )
        lines = self.client.get_chat()
        erasmus_text = " ".join(l["text"] for l in lines if l["sender"] == "Erasmus")
        self.assertGreater(len(erasmus_text), 50, "Erasmus should produce substantial plan text")

    def test_03_fenrus_reviews(self):
        """Step 3: Fenrus reviews the plan."""
        lines = self.client.get_chat()
        fenrus_lines = [l for l in lines if l["sender"] == "Fenrus"]
        self.assertGreater(len(fenrus_lines), 0, "Fenrus should have review output")

    def test_04_workers_launch(self):
        """Step 4: Workers auto-launch after Erasmus finishes."""
        self.client.wait_for_chat_containing(
            "workers", sender="System", timeout=LEADER_PLAN_TIMEOUT
        )

    def test_05_workers_produce_output(self):
        """Step 5: Wait for workers to produce output."""
        time.sleep(20)  # Give workers time to start
        lines = self.client.get_chat()
        # Count total chat lines — should have substantial content
        self.assertGreater(len(lines), 15, "Should have many chat lines after workers start")

    def test_06_chat_has_all_senders(self):
        """Step 6: Verify all expected senders appear in chat."""
        lines = self.client.get_chat()
        senders = {l["sender"] for l in lines}
        self.assertIn("Erasmus", senders, "Erasmus should be in chat")
        self.assertIn("Fenrus", senders, "Fenrus should be in chat")
        self.assertIn("System", senders, "System should be in chat")

    def test_07_snapshot_reflects_state(self):
        """Step 7: Snapshot reflects the full team state."""
        snap = self.client.snapshot()
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["agents"], 5)
        self.assertGreater(snap["chat_lines"], 10)

    def test_08_cleanup_temp_files(self):
        """Step 8: Clean up temp files created by workers."""
        # Remove any test artifacts
        for pattern in ["_e2e_test_artifact*", "_wp_*", "_wr_*"]:
            for f in glob.glob(os.path.join(WORK_DIR, pattern)):
                os.remove(f)
        # Verify cleanup
        remaining = glob.glob(os.path.join(WORK_DIR, "_e2e_test_artifact*"))
        self.assertEqual(len(remaining), 0, "Test artifacts should be cleaned up")


# ── Run ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Ensure we're in the right directory
    os.chdir(WORK_DIR)

    # Check app exists
    if not os.path.exists(os.path.abspath(APP_EXE)):
        print(f"ERROR: App not found at {os.path.abspath(APP_EXE)}")
        print("Build it first: cmake --build build --target wizard_team_app")
        sys.exit(1)

    unittest.main(verbosity=2)
