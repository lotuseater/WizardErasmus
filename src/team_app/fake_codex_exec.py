import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

from fake_agent import build_response


def append_log(message: str) -> None:
    log_path = os.environ.get("WIZARD_FAKE_CODEX_LOG")
    if not log_path:
        return
    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(message + "\n")


def append_capture(payload: dict) -> None:
    capture_path = os.environ.get("WIZARD_FAKE_CODEX_CAPTURE_PATH")
    if not capture_path:
        return
    path = Path(capture_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")


def load_state(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def default_state_path() -> Path:
    artifact_root = os.environ.get("WIZARD_TEAM_APP_TEMP_DIR", "").strip()
    if artifact_root:
        root = Path(artifact_root)
    else:
        root = Path(tempfile.gettempdir()) / "wizard_team_app" / "fake_codex"
    root.mkdir(parents=True, exist_ok=True)
    return root / f"fake_codex_state_{os.getpid()}.json"


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] == "--version":
        sys.stdout.write("fake-codex 0.0.1\n")
        return 0
    if not args or args[0] != "exec":
        sys.stderr.write("fake codex only supports `exec`\n")
        return 2

    prompt_arg = args[-1] if args else ""
    prompt = sys.stdin.read() if prompt_arg == "-" else prompt_arg
    resume_mode = len(args) > 1 and args[1] == "resume"
    thread_id = args[-2] if resume_mode and len(args) >= 3 else f"fake-thread-{uuid.uuid4()}"

    state_path = Path(os.environ.get("WIZARD_FAKE_CODEX_STATE", default_state_path()))
    state = load_state(state_path)
    fail_once = os.environ.get("WIZARD_FAKE_CODEX_FAIL_ONCE") == "1"
    capture = {
        "args": args,
        "prompt_arg": prompt_arg,
        "prompt": prompt,
        "resume_mode": resume_mode,
        "thread_id": thread_id,
    }
    append_capture(capture)
    append_log(f"args={args!r} prompt_arg={prompt_arg!r} prompt={prompt!r} fail_once={fail_once} state={state!r}")

    sys.stdout.write(json.dumps({"type": "thread.started", "thread_id": thread_id}) + "\n")
    sys.stdout.write(json.dumps({"type": "turn.started"}) + "\n")
    sys.stdout.flush()

    if fail_once and not state.get("failed_once"):
        state["failed_once"] = True
        save_state(state_path, state)
        append_log("failing once with synthetic network timeout")
        sys.stderr.write("network timeout while contacting Codex service\n")
        sys.stderr.flush()
        return 28

    try:
        delay_ms = max(0, int(os.environ.get("WIZARD_FAKE_CODEX_DELAY_MS", "0")))
    except ValueError:
        delay_ms = 0
    try:
        delay_once_ms = max(0, int(os.environ.get("WIZARD_FAKE_CODEX_DELAY_ONCE_MS", "0")))
    except ValueError:
        delay_once_ms = 0
    try:
        leader_supervision_delay_once_ms = max(
            0, int(os.environ.get("WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_ONCE_MS", "0"))
        )
    except ValueError:
        leader_supervision_delay_once_ms = 0
    try:
        leader_supervision_delay_count = max(
            0, int(os.environ.get("WIZARD_FAKE_CODEX_LEADER_SUPERVISION_DELAY_COUNT", "0"))
        )
    except ValueError:
        leader_supervision_delay_count = 0
    if delay_once_ms and not state.get("delayed_once"):
        state["delayed_once"] = True
        save_state(state_path, state)
        delay_ms = max(delay_ms, delay_once_ms)
    if "supervising a live wizard team app run" in prompt.lower():
        delayed_threads = state.get("delayed_leader_supervision_threads", [])
        if not isinstance(delayed_threads, list):
            delayed_threads = []
        if leader_supervision_delay_count:
            if thread_id not in delayed_threads and len(delayed_threads) < leader_supervision_delay_count:
                delayed_threads.append(thread_id)
                state["delayed_leader_supervision_threads"] = delayed_threads
                save_state(state_path, state)
                delay_ms = max(
                    delay_ms,
                    leader_supervision_delay_once_ms
                    or max(0, int(os.environ.get("WIZARD_FAKE_CODEX_DELAY_MS", "0"))),
                )
        elif leader_supervision_delay_once_ms and not state.get("delayed_leader_supervision_once"):
            state["delayed_leader_supervision_once"] = True
            save_state(state_path, state)
            delay_ms = max(delay_ms, leader_supervision_delay_once_ms)
    if delay_ms:
        time.sleep(delay_ms / 1000.0)

    response = build_response(prompt, state)
    save_state(state_path, state)
    append_log(f"responding={response!r}")
    capture["response"] = response
    append_capture(capture)
    sys.stdout.write(json.dumps({
        "type": "item.completed",
        "item": {
            "id": "item_0",
            "type": "agent_message",
            "text": response,
        },
    }) + "\n")
    sys.stdout.write(json.dumps({
        "type": "turn.completed",
        "usage": {
            "input_tokens": 100,
            "cached_input_tokens": 0,
            "output_tokens": max(1, len(response.split())),
        },
    }) + "\n")
    sys.stdout.flush()
    try:
        post_turn_delay_ms = max(0, int(os.environ.get("WIZARD_FAKE_CODEX_POST_TURN_DELAY_MS", "0")))
    except ValueError:
        post_turn_delay_ms = 0
    if post_turn_delay_ms:
        time.sleep(post_turn_delay_ms / 1000.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
