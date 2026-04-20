#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import codex_cli_wrapper


CONTRACT_VERSION = "1.0.0"
CONTRACT_SCHEMA = "automation_contract_v1"
BEACON_SCHEMA_VERSION = "1.0.0"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _now_ts() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _temp_root() -> Path:
    return Path(tempfile.gettempdir()) / "wizard_team_app"


def _default_automation_prefix() -> str:
    return f"codex_agent_{os.getpid()}_{uuid.uuid4().hex[:8]}"


def _parse_backend_override() -> list[str] | None:
    raw_json = os.environ.get("WIZARD_CODEX_AGENT_BACKEND_JSON", "").strip()
    if raw_json:
        payload = json.loads(raw_json)
        if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
            raise ValueError("WIZARD_CODEX_AGENT_BACKEND_JSON must be a JSON array of strings")
        return list(payload)
    raw = os.environ.get("WIZARD_CODEX_AGENT_BACKEND", "").strip()
    if not raw:
        return None
    return shlex.split(raw, posix=os.name != "nt")


def _append_jsonl(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def _write_json_atomic(path: Path, payload: Any, *, best_effort: bool = False, retries: int = 8, retry_delay: float = 0.05) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    last_error: OSError | None = None
    tmp_path: Path | None = None
    for attempt in range(max(1, retries)):
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.{attempt}.tmp")
        try:
            tmp_path.write_text(serialized, encoding="utf-8")
            os.replace(tmp_path, path)
            return True
        except PermissionError as exc:
            last_error = exc
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            if attempt + 1 < max(1, retries):
                time.sleep(retry_delay)
                continue
            if best_effort:
                return False
            raise
        except OSError as exc:
            last_error = exc
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            if attempt + 1 < max(1, retries):
                time.sleep(retry_delay)
                continue
            if best_effort:
                return False
            raise
    if best_effort:
        return False
    if last_error is not None:
        raise last_error
    return False


class CodexAgentSession:
    def __init__(self, automation_prefix: str, cwd: Path, backend_command: list[str] | None = None) -> None:
        self.automation_prefix = automation_prefix
        self.cwd = cwd
        self.backend_command = backend_command
        self.pid = os.getpid()
        self.session_id = f"{automation_prefix}_{self.pid}"
        self.instance_id = self.session_id
        self.started_at = _now_ms()
        self.last_activity_ts = self.started_at
        self.phase = "idle"
        self.thread_id = ""
        self.summary_text = "Codex agent idle"
        self.chat: list[dict[str, Any]] = []
        self.terminals_by_agent: dict[str, str] = {"codex": ""}
        self.last_seq = 0
        self.snapshot_rev = 0
        self._stop_event = threading.Event()
        self._lock = threading.Lock()

        self.temp_root = _temp_root()
        self.artifact_dir = self.temp_root / automation_prefix / "transient"
        self.run_artifact_dir = self.temp_root / automation_prefix / "runs"
        self.output_dir = self.temp_root / automation_prefix / "output"
        self.cmd_path = self.artifact_dir / f"{automation_prefix}_cmd.json"
        self.resp_path = self.artifact_dir / f"{automation_prefix}_resp.jsonl"
        self.events_path = self.artifact_dir / f"{automation_prefix}_events.jsonl"
        self.run_log_path = self.run_artifact_dir / f"{automation_prefix}.jsonl"
        self.restore_state_path = self.run_artifact_dir / "session_restore.json"
        self.beacon_path = self.temp_root / "active_instances.json"

    def backend_exec_command(self, args: list[str]) -> list[str]:
        override = self.backend_command
        if override:
            return [*override, *args]
        return [sys.executable, str(Path(__file__).resolve().parent / "codex_cli_wrapper.py"), *args]

    def start(self) -> None:
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self.run_artifact_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        for path in (self.resp_path, self.events_path, self.run_log_path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=True)
        self._persist_restore_state()
        self._write_beacon()
        self._append_event("session_start", {"phase": self.phase})

    def stop(self) -> None:
        self._stop_event.set()
        self.phase = "finished"
        self.summary_text = self.summary_text or "Codex agent finished"
        self._append_event("session_stop", {"phase": self.phase})
        self._persist_restore_state()
        self._write_beacon(remove=True)

    def run(self) -> int:
        self.start()
        try:
            while not self._stop_event.is_set():
                self._heartbeat()
                request = self._read_command()
                if request is None:
                    time.sleep(0.1)
                    continue
                self._handle_request(request)
        finally:
            self.stop()
        return 0

    def _heartbeat(self) -> None:
        with self._lock:
            self._write_beacon()

    def _read_command(self) -> dict[str, Any] | None:
        if not self.cmd_path.exists():
            return None
        try:
            payload = json.loads(self.cmd_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        seq = int(payload.get("seq", 0) or 0)
        if seq <= self.last_seq:
            return None
        self.last_seq = seq
        return payload

    def _base_response(self, seq: int, status: str = "ok") -> dict[str, Any]:
        return {
            "seq": seq,
            "ts": _now_ms(),
            "status": status,
            "contract_version": CONTRACT_VERSION,
            "contract_schema": CONTRACT_SCHEMA,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
            "pid": self.pid,
            "hwnd": 0,
            "beacon_path": str(self.beacon_path),
        }

    def _write_response(self, payload: dict[str, Any]) -> None:
        _append_jsonl(self.resp_path, payload)

    def _append_event(self, event_type: str, payload: dict[str, Any]) -> None:
        row = {"type": event_type, "ts": _now_ms(), **payload}
        _append_jsonl(self.events_path, row)
        _append_jsonl(self.run_log_path, row)

    def _snapshot_payload(self) -> dict[str, Any]:
        self.snapshot_rev += 1
        return {
            "instance_id": self.instance_id,
            "session_id": self.session_id,
            "automation_prefix": self.automation_prefix,
            "phase": self.phase,
            "task_state": {
                "phase": self.phase,
                "task": self.summary_text,
            },
            "summary_text": self.summary_text,
            "thread_id": self.thread_id,
            "cwd": str(self.cwd),
            "pid": self.pid,
            "pending_trust_prompt": False,
            "run_log_path": str(self.run_log_path),
            "restore_state_path": str(self.restore_state_path),
            "snapshot_rev": str(self.snapshot_rev),
        }

    def _persist_restore_state(self) -> None:
        payload = {
            "contract_version": CONTRACT_VERSION,
            "contract_schema": CONTRACT_SCHEMA,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
            "automation_prefix": self.automation_prefix,
            "thread_id": self.thread_id,
            "phase": self.phase,
            "summary_text": self.summary_text,
            "cwd": str(self.cwd),
            "chat": self.chat[-40:],
            "updated_at": _now_ts(),
        }
        _write_json_atomic(self.restore_state_path, payload)

    def _write_beacon(self, remove: bool = False) -> None:
        self.beacon_path.parent.mkdir(parents=True, exist_ok=True)
        entries: list[dict[str, Any]] = []
        if self.beacon_path.exists():
            try:
                raw = json.loads(self.beacon_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    entries = [item for item in raw if isinstance(item, dict)]
            except Exception:
                entries = []
        entries = [entry for entry in entries if entry.get("instance_id") != self.instance_id]
        if not remove:
            entries.append({
                "contract_version": CONTRACT_VERSION,
                "beacon_schema_version": BEACON_SCHEMA_VERSION,
                "instance_id": self.instance_id,
                "automation_prefix": self.automation_prefix,
                "pid": self.pid,
                "hwnd": 0,
                "session_id": self.session_id,
                "phase": self.phase,
                "current_task_state": {"phase": self.phase, "task": self.summary_text},
                "artifact_dir": str(self.artifact_dir),
                "cmd_path": str(self.cmd_path),
                "resp_path": str(self.resp_path),
                "events_path": str(self.events_path),
                "run_artifact_dir": str(self.run_artifact_dir),
                "run_log_path": str(self.run_log_path),
                "restore_state_path": str(self.restore_state_path),
                "started_at": self.started_at,
                "heartbeat_ts": _now_ms(),
                "last_activity_ts": self.last_activity_ts,
                "result_summary": {"short_text": self.summary_text, "source": "codex_agent_bridge", "truncated": False},
                "health": {"network_available": True, "had_agent_errors": False, "pending_resumes": 0},
            })
        _write_json_atomic(self.beacon_path, entries, best_effort=True)

    def _record_chat(self, role: str, text: str) -> None:
        self.chat.append({"sender": role, "text": text, "ts": _now_ms()})
        self.terminals_by_agent["codex"] = "\n".join(item["text"] for item in self.chat[-8:])
        self.last_activity_ts = _now_ms()
        self._persist_restore_state()

    def _run_codex(self, prompt: str, *, resume: bool = False) -> tuple[int, str]:
        if resume and not self.thread_id:
            raise RuntimeError("dispatch_failed")
        if resume:
            args = ["exec", "resume", self.thread_id, "-", "--json"]
        else:
            args = ["exec", prompt, "--json"]
        command = self.backend_exec_command(args)
        input_text = prompt if resume else None
        completed = subprocess.run(
            command,
            input=input_text,
            capture_output=True,
            text=True,
            cwd=str(self.cwd),
            check=False,
            env=os.environ.copy(),
        )
        thread_id, final_message, _ = codex_cli_wrapper._parse_jsonl_events(completed.stdout or "")
        if thread_id:
            self.thread_id = thread_id
        if not final_message:
            final_message = (completed.stderr or "").strip() or "No output"
        if completed.returncode != 0:
            raise RuntimeError(final_message)
        return completed.returncode, final_message

    def _handle_request(self, request: dict[str, Any]) -> None:
        seq = int(request.get("seq", 0) or 0)
        cmd = str(request.get("cmd", "") or "").strip()
        self._append_event("command", {"seq": seq, "cmd": cmd})
        try:
            if cmd == "snapshot":
                response = self._base_response(seq)
                response.update(self._snapshot_payload())
                self._write_response(response)
                return
            if cmd == "inspect":
                response = self._base_response(seq)
                response.update({
                    "snapshot": self._snapshot_payload(),
                    "snapshot_rev": str(self.snapshot_rev),
                    "chat": self.chat if request.get("include_chat", True) else [],
                    "summary_text": self.summary_text if request.get("include_summary", True) else "",
                    "terminals_by_agent": self.terminals_by_agent if request.get("include_terminals", True) else {},
                    "run_log_path": str(self.run_log_path),
                })
                self._write_response(response)
                return
            if cmd in {"submit_initial_prompt", "submit_follow_up"}:
                prompt = str(request.get("prompt", "") or "").strip()
                if not prompt:
                    raise ValueError("invalid_request")
                self.phase = "running"
                self._record_chat("user", prompt)
                _, final_message = self._run_codex(prompt, resume=(cmd == "submit_follow_up"))
                self.phase = "idle"
                self.summary_text = final_message
                self._record_chat("codex", final_message)
                response = self._base_response(seq)
                response["result"] = {"message": final_message, "thread_id": self.thread_id}
                self._write_response(response)
                self._append_event("result", {"seq": seq, "cmd": cmd, "message": final_message})
                return
            if cmd == "answer_trust_prompt":
                approved = bool(request.get("approved", False))
                prompt = "Trust approved. Continue the same work." if approved else "Trust denied. Stop and explain the blocker."
                self.phase = "running"
                self._record_chat("user", prompt)
                _, final_message = self._run_codex(prompt, resume=bool(self.thread_id))
                self.phase = "idle"
                self.summary_text = final_message
                self._record_chat("codex", final_message)
                response = self._base_response(seq)
                response["trust_status"] = "trusted" if approved else "blocked"
                response["result"] = {"message": final_message, "thread_id": self.thread_id}
                self._write_response(response)
                self._append_event("trust", {"seq": seq, "approved": approved})
                return
            if cmd == "close_instance":
                self.phase = "finished"
                response = self._base_response(seq)
                response["result"] = {"closed": True}
                self._write_response(response)
                self._stop_event.set()
                return
            raise ValueError("not_supported")
        except ValueError as exc:
            response = self._base_response(seq, status="error")
            response["error"] = {"code": str(exc), "message": str(exc)}
            response["msg"] = str(exc)
            self._write_response(response)
            self._append_event("error", {"seq": seq, "cmd": cmd, "error": str(exc)})
        except RuntimeError as exc:
            self.phase = "error"
            self.summary_text = str(exc)
            self._record_chat("codex", str(exc))
            response = self._base_response(seq, status="error")
            response["error"] = {"code": "command_failed", "message": str(exc)}
            response["msg"] = str(exc)
            self._write_response(response)
            self._append_event("error", {"seq": seq, "cmd": cmd, "error": str(exc)})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Expose a Codex wrapper session through the Team App automation contract")
    parser.add_argument("--automation-prefix", default=os.environ.get("WIZARD_TEAM_APP_AUTOMATION_PREFIX", _default_automation_prefix()))
    parser.add_argument("--cwd", default=os.getcwd())
    return parser


def main(argv: list[str] | None = None) -> int:
    parsed = build_parser().parse_args(argv)
    backend = _parse_backend_override()
    session = CodexAgentSession(
        automation_prefix=parsed.automation_prefix,
        cwd=Path(parsed.cwd).resolve(),
        backend_command=backend,
    )
    return session.run()


if __name__ == "__main__":
    raise SystemExit(main())
