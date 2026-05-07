from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
try:
    import msvcrt
except ImportError:  # pragma: no cover - non-Windows fallback
    msvcrt = None


ROOT = Path(__file__).resolve().parents[2]
DAB_SCRIPT = ROOT / "src" / "automation" / "python" / "dab.py"
LEGACY_ROOT_ARTIFACT_PATTERNS = (
    "_auto_*",
    "_wp_*",
    "_wr_*",
    "_ui_e2e_result.txt",
    "_team_app_*",
    "team_app_*.png",
)
LEGACY_ROOT_MAX_AGE_SECONDS = int(
    os.environ.get("WIZARD_TEAM_APP_LEGACY_ROOT_MAX_AGE_SECONDS", str(6 * 60 * 60))
)

STARTUP_WAIT = 2.0
SHORT_TIMEOUT = 10.0
PIPELINE_TIMEOUT = 40.0
POLL_INTERVAL = 0.2


def automation_paths(prefix: str) -> tuple[Path, Path, Path]:
    artifact_dir = artifact_dir_for(prefix)
    return (
        artifact_dir / f"{prefix}_cmd.json",
        artifact_dir / f"{prefix}_resp.jsonl",
        artifact_dir / f"{prefix}_events.jsonl",
    )


def make_automation_prefix(tag: str) -> str:
    return f"_auto_{tag}_{os.getpid()}_{uuid.uuid4().hex[:8]}"


def artifact_root() -> Path:
    return Path(tempfile.gettempdir()) / "wizard_team_app_tests"


def fixture_root() -> Path:
    return artifact_root() / "fixtures"


def fixture_project_dir(name: str) -> Path:
    return fixture_root() / "projects" / name


def fixture_home_dir(name: str) -> Path:
    return fixture_root() / "homes" / name


def shared_run_artifact_root() -> Path:
    return artifact_root() / f"_shared_runs_{os.getpid()}"


def shared_recent_index_path() -> Path:
    return shared_run_artifact_root() / "recent_sessions.json"


def artifact_dir_for(prefix: str) -> Path:
    return artifact_root() / prefix / "transient"


def run_artifact_dir_for(prefix: str) -> Path:
    return artifact_root() / prefix / "runs"


def output_dir_for(prefix: str) -> Path:
    return artifact_root() / prefix / "output"


def _short_path_component(value: str, max_len: int) -> str:
    slug = "".join(
        ch if ch.isalnum() or ch in ("-", "_", ".") else "-"
        for ch in value
    ).strip("-") or "checkpoint"
    if len(slug) <= max_len:
        return slug
    digest = hashlib.sha1(value.encode("utf-8", errors="replace")).hexdigest()[:10]
    keep = max(8, max_len - len(digest) - 1)
    return f"{slug[:keep].rstrip('-_.')}_{digest}"


def checkpoint_root_for(prefix: str) -> Path:
    root_override = os.environ.get("WIZARD_TEAM_APP_CHECKPOINT_ROOT", "").strip()
    if root_override:
        base = Path(root_override)
    else:
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app_data) / "WizardTeamAppTestCheckpoints" if local_app_data else artifact_root() / "_checkpoints"
    return base / _short_path_component(prefix, 40)


def retained_checkpoint_root() -> Path:
    return artifact_root() / "_retained_checkpoints"


def artifact_file_for(prefix: str, name: str = "ui_e2e_result.txt") -> Path:
    output_dir = output_dir_for(prefix)
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir / name


def scratch_file_for(prefix: str, name: str) -> Path:
    return artifact_root() / prefix / name


def ensure_clean_dir(path: Path) -> Path:
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    return path


def purge_legacy_root_artifacts(max_age_seconds: float | None = LEGACY_ROOT_MAX_AGE_SECONDS) -> None:
    cutoff = None if max_age_seconds is None else time.time() - max_age_seconds
    for pattern in LEGACY_ROOT_ARTIFACT_PATTERNS:
        for path in ROOT.glob(pattern):
            try:
                if cutoff is not None and path.stat().st_mtime > cutoff:
                    continue
            except OSError:
                continue
            try:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink()
            except OSError:
                pass


def reset_shared_recent_index() -> None:
    root = shared_run_artifact_root()
    root.mkdir(parents=True, exist_ok=True)
    recent_index = shared_recent_index_path()
    tmp = recent_index.with_suffix(".json.tmp")
    tmp.write_text("[]", encoding="utf-8")
    os.replace(tmp, recent_index)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        rows.append(json.loads(line))
    return rows


def write_json(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def keep_checkpoint_artifacts() -> bool:
    return os.environ.get("WIZARD_TEAM_APP_KEEP_SCREENSHOTS", "").strip().lower() in {"1", "true", "yes", "on"}


def _snapshot_hwnd(snapshot: dict[str, object]) -> int | None:
    candidates = [
        snapshot.get("hwnd"),
        (snapshot.get("window_process") or {}).get("hwnd") if isinstance(snapshot.get("window_process"), dict) else None,
        (snapshot.get("instance") or {}).get("hwnd") if isinstance(snapshot.get("instance"), dict) else None,
    ]
    for value in candidates:
        try:
            hwnd = int(value)
        except (TypeError, ValueError):
            continue
        if hwnd > 0:
            return hwnd
    return None


def _capture_with_dab(hwnd: int, path: Path) -> dict[str, object]:
    completed = subprocess.run(
        [sys.executable, str(DAB_SCRIPT), "screenshot", str(hwnd), str(path)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=25.0,
    )
    stdout = completed.stdout.strip()
    try:
        payload = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        payload = {"status": "error", "msg": "DAB returned non-JSON stdout"}
    if not isinstance(payload, dict):
        payload = {"status": "error", "msg": "DAB returned non-object JSON"}
    payload.setdefault("status", "ok" if completed.returncode == 0 else "error")
    payload["returncode"] = completed.returncode
    payload["stdout"] = stdout
    payload["stderr"] = completed.stderr.strip()
    payload["path"] = str(path)
    payload["hwnd"] = hwnd
    if completed.returncode != 0 and payload.get("status") == "ok":
        payload["status"] = "error"
    return payload


class GuiCheckpointRecorder:
    def __init__(self, client: "AutomationClient", prefix: str, test_name: str) -> None:
        self.client = client
        self.prefix = prefix
        self.test_name = test_name
        self.root = ensure_clean_dir(checkpoint_root_for(prefix) / self._short_test_name(test_name))
        self._index = 0
        self._retained = False
        self._records: list[dict[str, Path | str]] = []

    @staticmethod
    def _short_test_name(test_name: str) -> str:
        return _short_path_component(test_name, 64)

    def capture(self, label: str, *, controls: list[str] | None = None, note: str = "") -> Path:
        self._index += 1
        slug = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in label.lower()).strip("-") or "checkpoint"
        stem = f"{self._index:02d}_{slug}"
        internal_image_path = self.root / f"{stem}.bmp"
        dab_image_path = self.root / f"{stem}.png"
        image_path = internal_image_path
        json_path = self.root / f"{stem}.json"

        snapshot: dict[str, object]
        snapshot_error = ""
        try:
            snapshot = self.client.snapshot()
        except Exception as exc:
            snapshot = {"status": "error"}
            snapshot_error = str(exc)
        internal_capture: dict[str, object]
        internal_capture_error = ""
        for attempt in range(5):
            try:
                internal_capture = self.client.send("capture_window", timeout=20.0, path=str(internal_image_path))
                break
            except Exception as exc:
                internal_capture = {"status": "error"}
                internal_capture_error = str(exc)
                if attempt == 4:
                    break
                time.sleep(0.35 * (attempt + 1))
        dab_capture: dict[str, object] = {"status": "skipped"}
        dab_capture_error = ""
        capture_method = "automation_capture_window"
        capture: dict[str, object] = internal_capture
        capture_error = internal_capture_error
        hwnd = _snapshot_hwnd(snapshot)
        if os.name == "nt" and DAB_SCRIPT.exists() and hwnd is not None:
            try:
                dab_capture = _capture_with_dab(hwnd, dab_image_path)
            except Exception as exc:
                dab_capture = {"status": "error"}
                dab_capture_error = str(exc)
            if (
                dab_capture.get("status") == "ok"
                and dab_image_path.exists()
                and dab_image_path.stat().st_size > 4096
            ):
                image_path = dab_image_path
                capture = dab_capture
                capture_error = dab_capture_error
                capture_method = "dab_printwindow"
        if image_path == internal_image_path and not (
            internal_capture.get("status") == "ok"
            and internal_image_path.exists()
            and internal_image_path.stat().st_size > 4096
        ):
            capture_method = "none"
        control_dump: dict[str, dict] = {}
        for control in controls or []:
            text = ""
            metrics: dict = {}
            text_error = ""
            metrics_error = ""
            for attempt in range(3):
                try:
                    text = self.client.control_text(control)
                    text_error = ""
                    break
                except Exception as exc:
                    text_error = str(exc)
                    if attempt < 2:
                        time.sleep(0.2 * (attempt + 1))
            for attempt in range(3):
                try:
                    metrics = self.client.view_metrics(control)
                    metrics_error = ""
                    break
                except Exception as exc:
                    metrics = {}
                    metrics_error = str(exc)
                    if attempt < 2:
                        time.sleep(0.2 * (attempt + 1))
            control_dump[control] = {
                "text": text,
                "text_error": text_error,
                "metrics": metrics,
                "metrics_error": metrics_error,
            }

        write_json(
            json_path,
            {
                "label": label,
                "note": note,
                "image_path": str(image_path),
                "capture_method": capture_method,
                "capture_hwnd": hwnd,
                "capture_response": capture,
                "capture_error": capture_error,
                "internal_image_path": str(internal_image_path),
                "internal_capture_response": internal_capture,
                "internal_capture_error": internal_capture_error,
                "dab_image_path": str(dab_image_path),
                "dab_capture_response": dab_capture,
                "dab_capture_error": dab_capture_error,
                "snapshot": snapshot,
                "snapshot_error": snapshot_error,
                "controls": control_dump,
            },
        )
        self._records.append(
            {
                "label": label,
                "image_path": image_path,
                "json_path": json_path,
            }
        )
        return image_path

    @property
    def records(self) -> list[dict[str, Path | str]]:
        return list(self._records)

    def load_records(self) -> list[dict]:
        payloads: list[dict] = []
        for record in self._records:
            json_path = Path(str(record["json_path"]))
            payloads.append(json.loads(json_path.read_text(encoding="utf-8")))
        return payloads

    def finalize(self, *, success: bool) -> None:
        if success and not keep_checkpoint_artifacts():
            shutil.rmtree(self.root, ignore_errors=True)
            return

        if not success or keep_checkpoint_artifacts():
            os.environ["WIZARD_TEAM_APP_KEEP_TEST_ARTIFACTS"] = "1"

        if self.root.exists():
            retained = retained_checkpoint_root() / self.prefix / self.test_name
            retained.parent.mkdir(parents=True, exist_ok=True)
            if retained.exists():
                shutil.rmtree(retained, ignore_errors=True)
            original_root = self.root
            shutil.move(str(self.root), str(retained))
            for json_path in retained.glob("*.json"):
                try:
                    payload = json.loads(json_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                changed = False
                for key in ("image_path", "internal_image_path", "dab_image_path"):
                    raw_value = str(payload.get(key, "") or "")
                    if not raw_value:
                        continue
                    try:
                        relative = Path(raw_value).relative_to(original_root)
                    except ValueError:
                        continue
                    retained_value = str(retained / relative)
                    payload[f"original_{key}"] = raw_value
                    payload[key] = retained_value
                    changed = True
                capture_response = payload.get("capture_response")
                if isinstance(capture_response, dict):
                    raw_path = str(capture_response.get("path", "") or "")
                    try:
                        relative = Path(raw_path).relative_to(original_root)
                    except ValueError:
                        relative = None
                    if relative is not None:
                        capture_response["original_path"] = raw_path
                        capture_response["path"] = str(retained / relative)
                        changed = True
                if changed:
                    write_json(json_path, payload)
            self._retained = True

    @property
    def retained(self) -> bool:
        return self._retained


def find_macos_window(*, pid: int | None = None,
                      owner_hint: str = "Wizard Team App",
                      title_hint: str = "Wizard Erasmus") -> dict:
    pid_literal = "nil" if pid is None else str(pid)
    script = f"""
import Cocoa
import CoreGraphics
import Foundation

let targetPid: pid_t? = {pid_literal}
let ownerHint = {json.dumps(owner_hint)}
let titleHint = {json.dumps(title_hint)}
let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] ?? []

struct Candidate {{
    let id: Int
    let area: Double
    let x: Double
    let y: Double
    let width: Double
    let height: Double
    let screenWidth: Double
    let screenHeight: Double
}}

var matches: [Candidate] = []
let mainScreenFrame = NSScreen.main?.frame ?? .zero
for window in windows {{
    let owner = window[kCGWindowOwnerName as String] as? String ?? ""
    let title = window[kCGWindowName as String] as? String ?? ""
    let pidValue = window[kCGWindowOwnerPID as String] as? Int ?? -1
    if let targetPid, pidValue != Int(targetPid) {{
        continue
    }}
    if !owner.contains(ownerHint) && !title.contains(titleHint) && !title.contains(ownerHint) {{
        continue
    }}
    guard let number = window[kCGWindowNumber as String] as? Int else {{
        continue
    }}
    let bounds = window[kCGWindowBounds as String] as? [String: Any] ?? [:]
    let width = bounds["Width"] as? Double ?? 0
    let height = bounds["Height"] as? Double ?? 0
    let x = bounds["X"] as? Double ?? 0
    let y = bounds["Y"] as? Double ?? 0
    let area = width * height
    if area < 1 {{
        continue
    }}
    matches.append(Candidate(id: number,
                             area: area,
                             x: x,
                             y: y,
                             width: width,
                             height: height,
                             screenWidth: mainScreenFrame.width,
                             screenHeight: mainScreenFrame.height))
}}

if let best = matches.max(by: {{ $0.area < $1.area }}) {{
    let payload: [String: Any] = [
        "id": best.id,
        "x": best.x,
        "y": best.y,
        "width": best.width,
        "height": best.height,
        "screen_width": best.screenWidth,
        "screen_height": best.screenHeight,
    ]
    let data = try! JSONSerialization.data(withJSONObject: payload, options: [])
    print(String(data: data, encoding: .utf8)!)
}}
"""
    result = subprocess.run(
        ["swift", "-"],
        input=script,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"swift window lookup failed: {result.stderr.strip() or result.stdout.strip()}")
    value = result.stdout.strip()
    if not value:
        raise RuntimeError(f"no visible macOS window matched pid={pid}")
    return json.loads(value)


def find_macos_window_id(*, pid: int | None = None,
                         owner_hint: str = "Wizard Team App",
                         title_hint: str = "Wizard Erasmus") -> int:
    return int(find_macos_window(pid=pid, owner_hint=owner_hint, title_hint=title_hint)["id"])


def capture_macos_window(path: str | Path, *, pid: int | None = None,
                         owner_hint: str = "Wizard Team App",
                         title_hint: str = "Wizard Erasmus") -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    window_id = find_macos_window_id(pid=pid, owner_hint=owner_hint, title_hint=title_hint)
    subprocess.run(
        ["screencapture", "-x", "-l", str(window_id), str(target)],
        check=True,
        capture_output=True,
        text=True,
    )
    if not target.exists():
        raise RuntimeError(f"screencapture did not produce {target}")
    return target


class AutomationClient:
    def __init__(self, automation_prefix: str) -> None:
        self.automation_prefix = automation_prefix
        self.cmd_file, self.resp_file, self.events_file = automation_paths(automation_prefix)
        self.seq = self._max_known_seq()

    def _max_known_seq(self) -> int:
        max_seq = int(time.time() * 1_000_000)
        if not self.resp_file.exists():
            return max_seq
        for line in self.resp_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            max_seq = max(max_seq, int(payload.get("seq", 0)))
        return max_seq

    def _next_seq(self) -> int:
        return max(self.seq + 1, int(time.time() * 1_000_000))

    def send(self, cmd: str, timeout: float = SHORT_TIMEOUT, **kwargs) -> dict:
        deadline = time.time() + timeout
        self.cmd_file.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.cmd_file.with_name(f"{self.cmd_file.name}.lock")
        with lock_path.open("a+b") as lock_file:
            locked = False
            while time.time() < deadline:
                if msvcrt is None:
                    locked = True
                    break
                try:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    time.sleep(POLL_INTERVAL)
            if not locked:
                raise TimeoutError(f"automation command lock unavailable for {cmd} seq={self.seq}")
            try:
                self.seq = max(self._next_seq(), self._max_known_seq() + 1)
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

                while time.time() < deadline:
                    time.sleep(POLL_INTERVAL)
                    response = self._find_response(self.seq)
                    if response is not None:
                        return response
            finally:
                if msvcrt is not None:
                    try:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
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

    def snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("snapshot", timeout=timeout)

    def lightweight_snapshot(self, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("snapshot_light", timeout=timeout)

    def inspect(self, *, include_chat: bool = True, include_summary: bool = True,
                include_terminals: bool = True, include_managed_terminals: bool = True,
                timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send(
            "inspect",
            timeout=timeout,
            include_chat=include_chat,
            include_summary=include_summary,
            include_terminals=include_terminals,
            include_managed_terminals=include_managed_terminals,
        )

    def get_chat(self) -> list[dict]:
        return self.send("get_chat").get("lines", [])

    def ui_set_text(self, control: str, text: str) -> dict:
        return self.send("ui_set_text", control=control, text=text)

    def ui_click(self, control: str) -> dict:
        return self.send("ui_click", control=control)

    def ui_send_key(self, control: str, key: str, *, shift: bool = False, ctrl: bool = False,
                    alt: bool = False) -> dict:
        return self.send("ui_send_key", control=control, key=key, shift=shift, ctrl=ctrl, alt=alt)

    def ui_select_combo(self, control: str, index: int) -> dict:
        return self.send("ui_select_combo", control=control, index=index)

    def ui_set_check(self, control: str, checked: bool) -> dict:
        return self.send("ui_set_check", control=control, checked=checked)

    def ui_select_tab(self, control: str, index: int) -> dict:
        response = self.send("ui_select_tab", control=control, index=index)
        if response.get("status") == "ok":
            if hasattr(self, "_snapshot_rev"):
                self._snapshot_rev = ""
            if hasattr(self, "_cached_snapshot"):
                self._cached_snapshot = {}
        return response

    def ui_invoke(self, action: str) -> dict:
        return self.send("ui_invoke", action=action)

    def select_agent(self, agent_id: str, switch_to_terminal: bool = True) -> dict:
        response = self.send("select_agent", agent_id=agent_id, switch_to_terminal=switch_to_terminal)
        if response.get("status") == "ok":
            if hasattr(self, "_snapshot_rev"):
                self._snapshot_rev = ""
            if hasattr(self, "_cached_snapshot"):
                self._cached_snapshot = {}
        return response

    def control_text(self, control: str, timeout: float = SHORT_TIMEOUT) -> str:
        return self.send("get_control_text", timeout=timeout, control=control).get("text", "")

    def view_metrics(self, control: str, timeout: float = SHORT_TIMEOUT) -> dict:
        return self.send("get_view_metrics", timeout=timeout, control=control).get("metrics", {})

    def terminal_text(self, agent_id: str, timeout: float = SHORT_TIMEOUT) -> str:
        return self.send("get_terminal_text", timeout=timeout, agent_id=agent_id).get("text", "")

    def capture_window(self, path: str | Path, timeout: float = 12.0) -> dict:
        return self.send("capture_window", timeout=timeout, path=str(path))

    def set_headless_prompts(self, enabled: bool) -> dict:
        return self.send("set_headless_prompts", enabled=enabled)

    def answer_trust_prompt(self, approved: bool) -> dict:
        return self.send("answer_trust_prompt", approved=approved)

    def request_project_trust(self, cwd: str) -> dict:
        return self.send("request_project_trust", cwd=cwd)

    def restore_session(self, path: str) -> dict:
        return self.send("restore_session", path=path)

    def wait_for(self, predicate, timeout: float, message: str):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                last = self.snapshot()
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            if predicate(last):
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"{message}: last={last}")

    def wait_for_summary(self, text: str, timeout: float = PIPELINE_TIMEOUT) -> str:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            try:
                last = self.control_text("summary")
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            if text in last:
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"summary never contained {text!r}: {last[:400]}")

    def wait_for_terminal(self, agent_id: str, text: str, timeout: float = PIPELINE_TIMEOUT) -> str:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            try:
                last = self.terminal_text(agent_id)
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            if text in last:
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"terminal {agent_id} never contained {text!r}: {last[:400]}")

    def wait_for_chat_text(self, text: str, timeout: float = PIPELINE_TIMEOUT) -> list[dict]:
        deadline = time.time() + timeout
        last: list[dict] = []
        while time.time() < deadline:
            try:
                last = self.get_chat()
            except TimeoutError:
                time.sleep(POLL_INTERVAL)
                continue
            if any(text in line.get("text", "") for line in last):
                return last
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"chat never contained {text!r}: {last[-5:] if last else last}")


def clean_auto_files(automation_prefix: str | None = None) -> None:
    if automation_prefix:
        shutil.rmtree(artifact_root() / automation_prefix, ignore_errors=True)
        return
    shutil.rmtree(artifact_root(), ignore_errors=True)
