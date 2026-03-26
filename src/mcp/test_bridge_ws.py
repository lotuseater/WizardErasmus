#!/usr/bin/env python3
"""
Integration test: connect to the running C++ bridge via WebSocket.
Requires the bridge service to be running on localhost:19750.

Run: python test_bridge_ws.py
"""

import json
import subprocess
import sys
import time
import threading
import unittest

import websocket


BRIDGE_URL = "ws://localhost:19750"
BRIDGE_EXE = "../../build/wizard_erasmus.exe"
CONFIG = "../../config/default.yaml"


class TestBridgeWebSocket(unittest.TestCase):
    """Test WebSocket communication with the C++ bridge service."""

    bridge_proc = None

    @classmethod
    def setUpClass(cls):
        """Start the bridge service if not already running."""
        # Try connecting first
        try:
            ws = websocket.create_connection(BRIDGE_URL, timeout=2)
            ws.close()
            cls.bridge_proc = None  # Already running
            return
        except Exception:
            pass

        # Start bridge
        try:
            cls.bridge_proc = subprocess.Popen(
                [BRIDGE_EXE, "--server-only", "--config", CONFIG],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                cwd="../.."
            )
            time.sleep(3)
        except FileNotFoundError:
            raise unittest.SkipTest("Bridge binary not found at " + BRIDGE_EXE)

    @classmethod
    def tearDownClass(cls):
        if cls.bridge_proc:
            cls.bridge_proc.terminate()
            cls.bridge_proc.wait(timeout=5)

    def _connect(self):
        ws = websocket.create_connection(BRIDGE_URL, timeout=10)
        # Read auth_status
        msg = json.loads(ws.recv())
        self.assertEqual(msg["type"], "auth_status")
        return ws

    def test_connect_and_auth(self):
        """Connect to bridge and receive auth_status."""
        ws = self._connect()
        # In dev mode (no PSK), we should be authenticated
        msg = json.loads(ws.recv())  # instance_list sent on connect
        self.assertEqual(msg["type"], "instance_list")
        ws.close()

    def test_request_instance_list(self):
        """Request instance list and get response."""
        ws = self._connect()
        # Drain the auto-sent instance_list
        ws.recv()

        ws.send(json.dumps({"type": "request_instance_list"}))
        msg = json.loads(ws.recv())
        self.assertEqual(msg["type"], "instance_list")
        self.assertIn("instances", msg)
        self.assertIsInstance(msg["instances"], list)
        ws.close()

    def test_ping_pong(self):
        """Send ping and receive pong."""
        ws = self._connect()
        ws.recv()  # drain instance_list
        ws.send(json.dumps({"type": "ping"}))
        msg = json.loads(ws.recv())
        self.assertEqual(msg["type"], "pong")
        self.assertIn("timestamp", msg)
        ws.close()

    def test_text_message(self):
        """Send a text message and get bridge acknowledgment."""
        ws = self._connect()
        ws.recv()  # drain instance_list
        ws.send(json.dumps({
            "type": "text_message",
            "text": "Hello from test!"
        }))
        msg = json.loads(ws.recv())
        self.assertEqual(msg["type"], "text_response")
        self.assertIn("text", msg)
        ws.close()

    def test_unknown_type_returns_error(self):
        """Sending unknown message type returns error."""
        ws = self._connect()
        ws.recv()  # drain instance_list
        ws.send(json.dumps({"type": "totally_made_up"}))
        msg = json.loads(ws.recv())
        self.assertEqual(msg["type"], "error")
        ws.close()

    def test_stop_nonexistent_instance(self):
        """Stopping a non-existent instance returns error."""
        ws = self._connect()
        ws.recv()  # drain instance_list
        ws.send(json.dumps({
            "type": "stop_instance",
            "instance_id": "nonexistent_12345"
        }))
        msg = json.loads(ws.recv())
        self.assertEqual(msg["type"], "error")
        ws.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
