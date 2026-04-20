from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import codex_agent_bridge


ROOT = Path(__file__).resolve().parents[2]


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        rows.append(json.loads(line))
    return rows


def _send_command(instance: dict, seq: int, cmd: str, timeout: float = 10.0, **kwargs) -> dict:
    cmd_path = Path(instance["cmd_path"])
    resp_path = Path(instance["resp_path"])
    cmd_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"seq": seq, "cmd": cmd, **kwargs}
    tmp = cmd_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, cmd_path)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if resp_path.exists():
            for row in _read_jsonl(resp_path):
                if row.get("seq") == seq:
                    return row
        time.sleep(0.1)
    raise TimeoutError(cmd)


BRIDGE = ROOT / "src" / "mcp" / "codex_agent_bridge.py"


def _write_fake_backend(path: Path) -> None:
    path.write_text(
        """
import json
import sys
from pathlib import Path

state_path = Path(sys.argv[1])
args = sys.argv[2:]
state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"thread_id": "", "messages": []}

if args[:1] != ["exec"]:
    raise SystemExit(2)

prompt = ""
thread_id = state.get("thread_id", "") or "thread-test"
if len(args) >= 3 and args[1] == "resume":
    thread_id = args[2]
    prompt = sys.stdin.read().strip()
else:
    prompt = args[1]

if not state.get("thread_id"):
    state["thread_id"] = thread_id
state["messages"].append(prompt)
state_path.write_text(json.dumps(state), encoding="utf-8")

message = f"handled: {prompt}"
print(json.dumps({"type":"thread.started","thread_id":thread_id}))
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":message}}))
""",
        encoding="utf-8",
    )


def _wait_for_beacon(prefix: str, timeout: float = 10.0) -> dict:
    beacon = Path(os.path.join(os.environ.get("TEMP") or os.environ.get("TMP") or "", "wizard_team_app", "active_instances.json"))
    deadline = time.time() + timeout
    while time.time() < deadline:
        if beacon.exists():
            data = json.loads(beacon.read_text(encoding="utf-8"))
            for entry in data:
                if entry.get("automation_prefix") == prefix:
                    return entry
        time.sleep(0.1)
    raise TimeoutError(prefix)


def test_write_json_atomic_retries_permission_error(monkeypatch, tmp_path: Path):
    target = tmp_path / "active_instances.json"
    attempts = {"count": 0}
    original_replace = codex_agent_bridge.os.replace

    def flaky_replace(src, dst):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError(5, "Access denied")
        return original_replace(src, dst)

    monkeypatch.setattr(codex_agent_bridge.os, "replace", flaky_replace)
    assert codex_agent_bridge._write_json_atomic(target, [{"ok": True}]) is True
    assert attempts["count"] == 3
    assert json.loads(target.read_text(encoding="utf-8")) == [{"ok": True}]


def test_write_json_atomic_best_effort_swallows_permission_error(monkeypatch, tmp_path: Path):
    target = tmp_path / "active_instances.json"

    def always_fail(src, dst):
        raise PermissionError(5, "Access denied")

    monkeypatch.setattr(codex_agent_bridge.os, "replace", always_fail)
    assert codex_agent_bridge._write_json_atomic(target, [{"ok": False}], best_effort=True, retries=2, retry_delay=0.0) is False
    assert not target.exists()


def test_codex_agent_bridge_e2e(tmp_path: Path):
    prefix = f"codex_agent_test_{os.getpid()}"
    state_path = tmp_path / "backend-state.json"
    backend = tmp_path / "fake_backend.py"
    _write_fake_backend(backend)

    env = os.environ.copy()
    env["WIZARD_CODEX_AGENT_BACKEND_JSON"] = json.dumps([sys.executable, str(backend), str(state_path)])

    proc = subprocess.Popen(
        [sys.executable, str(BRIDGE), "--automation-prefix", prefix, "--cwd", str(tmp_path)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=str(ROOT),
    )
    try:
        beacon_entry = _wait_for_beacon(prefix)
        assert beacon_entry["instance_id"].startswith(prefix)
        snapshot = _send_command(beacon_entry, 1, "snapshot")
        assert snapshot["status"] == "ok"
        assert snapshot["automation_prefix"] == prefix

        initial = _send_command(beacon_entry, 2, "submit_initial_prompt", instance_id=beacon_entry["instance_id"], prompt="first prompt")
        assert initial["status"] == "ok"
        assert "handled: first prompt" in initial["result"]["message"]

        follow = _send_command(beacon_entry, 3, "submit_follow_up", instance_id=beacon_entry["instance_id"], prompt="second prompt")
        assert follow["status"] == "ok"
        assert "handled: second prompt" in follow["result"]["message"]

        trust = _send_command(beacon_entry, 4, "answer_trust_prompt", instance_id=beacon_entry["instance_id"], approved=True)
        assert trust["status"] == "ok"
        assert trust["trust_status"] == "trusted"

        inspect = _send_command(beacon_entry, 5, "inspect", include_chat=True, include_summary=True, include_terminals=True)
        assert inspect["status"] == "ok"
        assert len(inspect["chat"]) >= 6
        assert "handled: second prompt" in inspect["summary_text"] or "handled: Trust approved." in inspect["summary_text"]

        events = _read_jsonl(Path(beacon_entry["events_path"]))
        event_types = {row.get("type") for row in events}
        assert {"command", "result", "trust"}.issubset(event_types)

        restore_state = json.loads(Path(beacon_entry["restore_state_path"]).read_text(encoding="utf-8"))
        assert restore_state["thread_id"] == "thread-test"
        assert restore_state["automation_prefix"] == prefix
    finally:
        proc.terminate()
        proc.wait(timeout=10)
