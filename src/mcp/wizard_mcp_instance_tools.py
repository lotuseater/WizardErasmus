from __future__ import annotations

import os
import time
from typing import Any, Callable


DbFn = Callable[[], Any]


def list_instances(db: DbFn) -> dict:
    instances = db().list_instances()
    return {"status": "ok", "instances": instances, "count": len(instances)}


def get_instance(db: DbFn, instance_id: str) -> dict:
    instance = db().get_instance(instance_id)
    if not instance:
        return {"status": "error", "msg": f"Instance {instance_id} not found"}
    snapshot = db().get_latest_snapshot(instance_id)
    instance["latest_snapshot"] = snapshot
    return {"status": "ok", "instance": instance}


def create_instance(
    args: dict,
    *,
    db: DbFn,
    run_dab_vscode: Callable[..., dict],
    retry_with_backoff: Callable[..., Any],
    instance_window_check: Callable[..., dict],
    run_dab: Callable[..., dict],
) -> dict:
    project_path = args["project_path"]
    window_pattern = os.path.basename(project_path.rstrip("/\\"))
    project_name = args.get("project_name") or window_pattern
    launch_command = (args.get("launch_command") or "claude").strip() or "claude"
    instance_id = db().create_instance(
        project_path,
        project_name=project_name,
        launch_command=launch_command,
    )

    result = run_dab_vscode("open_project", project_path)
    if result.get("status") == "error":
        db().update_instance(instance_id, state="error")
        return {
            "status": "error",
            "msg": f"Failed to open VS Code: {result.get('msg', '')}",
            "instance_id": instance_id,
        }

    hwnd = int(result.get("hwnd", 0) or 0)
    observed_title = str(result.get("title") or "")
    if not hwnd:
        find_result = retry_with_backoff(
            fn=lambda: run_dab_vscode("find_vscode", window_pattern),
            check=lambda r: bool(r.get("windows") or r.get("matches")),
            max_attempts=6,
            initial_ms=1000,
            max_ms=8000,
        )
        windows = find_result.get("windows") or find_result.get("matches") or []
        if not windows:
            db().update_instance(instance_id, state="error")
            return {
                "status": "error",
                "msg": "VS Code window not found after opening project",
                "instance_id": instance_id,
            }
        selected_window = windows[0]
        hwnd = int(selected_window.get("hwnd", 0) or 0)
        observed_title = str(selected_window.get("title") or "")

    hwnd_check = instance_window_check(
        {
            "vscode_hwnd": hwnd,
            "project_path": project_path,
            "project_name": project_name,
        },
        observed_title=observed_title,
    )
    if not hwnd_check.get("valid"):
        db().update_instance(instance_id, state="error")
        return {
            "status": "error",
            "msg": hwnd_check.get("msg", "Opened VS Code window could not be validated safely."),
            "instance_id": instance_id,
        }

    db().update_instance(instance_id, vscode_hwnd=hwnd, state="starting")

    launch_result = (
        run_dab_vscode("launch_claude", hwnd)
        if launch_command == "claude"
        else run_dab_vscode("launch_agent", hwnd, launch_command)
    )
    if launch_result.get("status") == "error":
        db().update_instance(instance_id, state="error")
        return {
            "status": "error",
            "msg": f"Failed to launch {launch_command}: {launch_result.get('msg', '')}",
            "instance_id": instance_id,
        }

    retry_with_backoff(
        fn=lambda: run_dab_vscode("ocr_terminal", hwnd),
        check=lambda r: bool(r.get("text") or r.get("raw_output")),
        max_attempts=8,
        initial_ms=1500,
        max_ms=10000,
    )

    if args.get("initial_instruction"):
        instruction = args["initial_instruction"]
        if args.get("preprocess", True):
            try:
                from instance_preprocessor import is_already_preprocessed, preprocess_instruction

                if not is_already_preprocessed(instruction):
                    pp_result = preprocess_instruction(instruction, project_path)
                    if pp_result.get("preprocessed"):
                        instruction = pp_result["instruction"]
            except Exception:
                pass

        db().queue_task(instance_id, instruction)
        run_dab("focus", hwnd)
        time.sleep(0.3)
        run_dab("clipboard_set", instruction)
        run_dab("send_keys", hwnd, "^v")
        time.sleep(0.2)
        run_dab("send_keys", hwnd, "{ENTER}")
        db().update_instance(instance_id, state="working", current_task=instruction)
    else:
        db().update_instance(instance_id, state="idle")

    return {
        "status": "ok",
        "instance_id": instance_id,
        "hwnd": hwnd,
        "project_name": project_name,
        "launch_command": launch_command,
    }


def stop_instance(
    instance_id: str,
    *,
    db: DbFn,
    instance_window_check: Callable[..., dict],
    run_dab: Callable[..., dict],
) -> dict:
    instance = db().get_instance(instance_id)
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd_check = instance_window_check(instance)
    if not hwnd_check.get("valid"):
        return {"status": "error", "msg": hwnd_check.get("msg")}

    hwnd = instance.get("vscode_hwnd")
    if hwnd:
        run_dab("focus", hwnd)
        time.sleep(0.3)
        run_dab("clipboard_set", "/exit")
        run_dab("send_keys", hwnd, "^v")
        time.sleep(0.1)
        run_dab("send_keys", hwnd, "{ENTER}")

    db().update_instance(instance_id, state="stopped")
    return {"status": "ok", "msg": f"Instance {instance_id} stopped"}


def restart_instance(
    args: dict,
    *,
    db: DbFn,
    create_instance_handler: Callable[[dict], dict],
    stop_instance_handler: Callable[[dict], dict],
) -> dict:
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    initial_instruction = args.get("initial_instruction") or instance.get("current_task") or ""
    create_result = create_instance_handler(
        {
            "project_path": instance["project_path"],
            "project_name": instance.get("project_name"),
            "launch_command": instance.get("launch_command", "claude"),
            "initial_instruction": initial_instruction,
        }
    )
    if create_result.get("status") != "ok":
        return create_result

    if args.get("stop_old_instance", True):
        stop_instance_handler({"instance_id": args["instance_id"]})

    return {
        "status": "ok",
        "old_instance_id": args["instance_id"],
        "new_instance_id": create_result["instance_id"],
        "hwnd": create_result.get("hwnd"),
        "launch_command": instance.get("launch_command", "claude"),
    }


def send_to_instance(
    args: dict,
    *,
    db: DbFn,
    instance_window_check: Callable[..., dict],
    run_dab: Callable[..., dict],
) -> dict:
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd_check = instance_window_check(instance)
    if not hwnd_check.get("valid"):
        return {"status": "error", "msg": hwnd_check.get("msg")}

    hwnd = instance.get("vscode_hwnd")
    instruction = args["instruction"]
    db().queue_task(args["instance_id"], instruction)

    # Prefer the wizard pwsh control pipe for delivery when the instance
    # maps to a discoverable wizard pwsh session (audit §4.1, recommendation
    # A; rolled out 2026-04-28). WriteConsoleInput is focus-free and
    # higher-fidelity than DAB's clipboard + ^v dance. Falls back to DAB
    # silently when no wizard pwsh is found or the write fails.
    delivery_channel = "dab_clipboard"
    try:
        from ai_wrappers.wizard_pwsh_layered import (
            discover_pwsh_pid_for_instance,
            build_wizard_pwsh_injector,
        )
        pwsh_pid = discover_pwsh_pid_for_instance(dict(instance))
    except Exception:
        pwsh_pid = 0
    if pwsh_pid:
        try:
            inject = build_wizard_pwsh_injector(int(pwsh_pid))
        except Exception:
            inject = None
        if inject is not None and inject(instruction):
            delivery_channel = "pwsh_console_write"
    if delivery_channel == "dab_clipboard":
        run_dab("focus", hwnd)
        time.sleep(0.3)
        run_dab("clipboard_set", instruction)
        run_dab("send_keys", hwnd, "^v")
        time.sleep(0.2)
        run_dab("send_keys", hwnd, "{ENTER}")

    db().update_instance(
        args["instance_id"],
        state="working",
        current_task=instruction,
        last_checked=int(time.time() * 1000),
    )
    return {
        "status": "ok",
        "msg": f"Instruction sent to instance {args['instance_id']}",
        "delivery_channel": delivery_channel,
    }


def read_instance_output(
    args: dict,
    *,
    db: DbFn,
    instance_window_check: Callable[..., dict],
    run_dab_vscode: Callable[..., dict],
    infer_state: Callable[[str], str],
    wrap_untrusted: Callable[[str, str], str],
) -> dict:
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd_check = instance_window_check(instance)
    hwnd = instance.get("vscode_hwnd")
    if not hwnd:
        return {"status": "error", "msg": "No window handle"}

    # Prefer the wizard pwsh control pipe for buffer reads when the
    # instance maps to a discoverable wizard pwsh. `client.read()`
    # returns the actual console buffer (no OCR sampling lag), giving
    # downstream state inference a more reliable signal. Falls back to
    # OCR when no pwsh pipe is available or the read fails.
    raw_text = ""
    read_channel = ""
    try:
        from ai_wrappers.wizard_pwsh_layered import (
            discover_pwsh_pid_for_instance,
            build_wizard_pwsh_observer,
        )
        pwsh_pid = discover_pwsh_pid_for_instance(dict(instance))
    except Exception:
        pwsh_pid = 0
    if pwsh_pid:
        try:
            observe = build_wizard_pwsh_observer(int(pwsh_pid))
        except Exception:
            observe = None
        if observe is not None:
            try:
                pwsh_text = observe()
            except Exception:
                pwsh_text = ""
            if pwsh_text:
                raw_text = pwsh_text
                read_channel = "pwsh_console_read"
    ocr_result = {}
    if not raw_text:
        ocr_result = run_dab_vscode("ocr_terminal", hwnd)
        raw_text = ocr_result.get("text", ocr_result.get("raw_output", ""))
        read_channel = "dab_ocr"
    if not hwnd_check.get("valid") and not raw_text:
        return {"status": "error", "msg": hwnd_check.get("msg")}
    state = infer_state(raw_text)
    db().update_instance(
        args["instance_id"],
        last_output=raw_text,
        state=state,
        last_checked=int(time.time() * 1000),
    )
    db().save_snapshot(args["instance_id"], raw_text, state)
    wrapped = wrap_untrusted(raw_text, source=f"instance:{args['instance_id']}")
    return {
        "status": "ok",
        "terminal_text": wrapped,
        "raw_text": raw_text,
        "inferred_state": state,
        "read_channel": read_channel,
    }


def check_magichat_messages(db: DbFn) -> dict:
    messages = db().get_unread_messages("incoming")
    return {"status": "ok", "messages": messages, "count": len(messages)}


def send_magichat_update(args: dict, *, db: DbFn) -> dict:
    msg_id = db().queue_magichat_message(
        direction="outgoing",
        content=args["message"],
        sender="wizard",
        target_instance_id=args.get("instance_id"),
    )
    return {"status": "ok", "msg_id": msg_id}


def mark_messages_read(args: dict, *, db: DbFn) -> dict:
    db().mark_messages_read(args["message_ids"])
    return {"status": "ok"}
