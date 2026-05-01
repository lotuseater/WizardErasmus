from __future__ import annotations

import json
from pathlib import Path

from team_app_ui_test_support import ROOT, ensure_clean_dir, scratch_file_for


def _rgb_color(r: int, g: int, b: int) -> int:
    return (r & 0xFF) | ((g & 0xFF) << 8) | ((b & 0xFF) << 16)


def create_large_viewer_restore_state(prefix: str) -> Path:
    restore_state_path = scratch_file_for(prefix + "_seed", "session_restore.json")
    restore_state_path.parent.mkdir(parents=True, exist_ok=True)

    chat_lines = []
    for index in range(160):
        sender = "Erasmus" if index % 3 == 0 else ("Fenrus" if index % 3 == 1 else "Worker 1")
        color = (
            _rgb_color(128, 220, 255) if sender == "Erasmus"
            else _rgb_color(255, 204, 128) if sender == "Fenrus"
            else _rgb_color(180, 255, 180)
        )
        chat_lines.append({
            "sender": sender,
            "text": (
                f"### Iteration {index}\n"
                f"- Captured a long planning note for {sender.lower()}.\n"
                f"- This line is intentionally verbose to force wrapping inside the output viewer and stress layout updates during tab switches.\n"
                f"- Follow-up checkpoint {index}: verify the custom document surface keeps responding while the transcript grows."
            ),
            "color": color,
            "plan_related": index % 4 == 0,
        })

    worker_output_lines = []
    for index in range(2600):
        worker_output_lines.append(f"[Team App] queued prompt {index}")
        worker_output_lines.append(f"[Team App] turn started {index}")
        worker_output_lines.append(f"[Team App] cwd: {ROOT}")
        worker_output_lines.append(
            "[Team App] command: C:\\Users\\Oleh\\AppData\\Local\\Programs\\Python\\Python314\\python.exe "
            "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\team_app\\fake_agent.py --flag long-argument"
        )
        worker_output_lines.append(
            "[Codex] command_execution: \"C:\\Program Files\\PowerShell\\7\\pwsh.exe\" -Command "
            "\"Get-ChildItem -Force | Select-Object Mode,Length,LastWriteTime,Name\""
        )
        worker_output_lines.append(
            f"worker-1 visible line {index}: investigating a deliberately wide line to exercise wrapping, scrolling, and redraw behavior in the custom readable terminal view."
        )
        worker_output_lines.append(f"- verification bullet {index}: keep the UI responsive while snapshots and button clicks continue.")
        worker_output_lines.append(f"VERDICT: PASS checkpoint {index}")
    worker_output = "\n".join(worker_output_lines)

    secondary_output = "\n".join(
        f"worker-2 log {index}: completed a smaller support step for the restored responsiveness fixture."
        for index in range(220)
    )

    payload = {
        "version": 1,
        "session_id": "viewer_responsiveness_seed",
        "session_pid": 99999,
        "saved_at": "20260410_000000_000",
        "shutdown_state": "clean",
        "shutdown_snapshot": True,
        "shutdown_reason": "wm_close",
        "phase": "complete",
        "team_mode": "full",
        "current_task": "Stress the Team App output panes with a large restored session.",
        "session_title": "viewer responsiveness fixture",
        "target_project_path": str(ROOT),
        "prompt_edit": "",
        "chat_input": "",
        "terminal_input": "",
        "current_tab": 2,
        "current_session_chat_start_index": 0,
        "selected_agent_id": "worker-1",
        "selected_terminal_agent_id": "worker-1",
        "terminal_show_low_signal": False,
        "workers_launched": True,
        "review_round": 0,
        "plan_recovery_attempts": 0,
        "oversight_round": 0,
        "workers_done": 3,
        "workers_errored": 0,
        "plan_review_pending": False,
        "erasmus_plan": (
            "## Plan\n"
            "### Worker 1\n- Keep the primary terminal transcript readable.\n"
            "### Worker 2\n- Verify tab switching and summary rendering.\n"
            "### Worker 3\n- Capture residual UI risks after the large restore."
        ),
        "erasmus_history": "",
        "fenrus_history": "",
        "deferred_follow_up_notes": [],
        "simple_execution_agent": "",
        "simple_supervisor_agent": "",
        "project_scan_status": "ok",
        "project_scan_error": "",
        "project_summary": (
            "Large restore fixture used to validate the custom output viewer. "
            "This summary block is intentionally long enough to wrap across many rows and to exercise the summary view's scroll state."
        ),
        "synthesis_result": (
            "### Synthesis\n"
            "- The custom viewer now owns chat, readable terminal, and summary output.\n"
            "- Repeated snapshots, tab switches, and scroll interactions should remain responsive even with large restored payloads.\n"
            "- The document model caches the logical text so automation no longer depends on GetWindowText for output panes."
        ),
        "validation_result": (
            "VERDICT: PASS\n"
            "- Viewer responsiveness fixture restored successfully.\n"
            "- No blocking RichEdit rebuild should occur when revealing chat, terminals, or summary."
        ),
        "synthesis_agent_id": "erasmus",
        "validation_agent_id": "fenrus",
        "mcp_status": "not_checked",
        "mcp_detail": "",
        "trust_status": "not_checked",
        "pending_trust_project": "",
        "codex_mcp_ready": False,
        "network_available": True,
        "network_probe_failures": 0,
        "default_profile": {
            "preset": "custom-legacy",
            "use_default": False,
            "follow_default_launcher": False,
            "command": "python",
            "args": str(ROOT / "src/team_app/fake_agent.py"),
            "model": "",
            "cwd": "",
            "dangerous_mode": False,
            "interactive_backend": "legacy",
        },
        "agent_overrides": {},
        "tree_agents": [
            {
                "id": "erasmus",
                "label": "Erasmus",
                "role": "leader",
                "status": "done",
                "children": [
                    {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                    {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "done", "children": []},
                    {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "done", "children": []},
                ],
            },
            {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "done", "children": []},
        ],
        "chat_lines": chat_lines,
        "worker_finished": {"worker-1": True, "worker-2": True, "worker-3": True},
        "last_completed_response": {
            "worker-1": "Worker 1 complete. Preserved responsiveness in the large restored terminal view.",
            "worker-2": "Worker 2 complete. Verified tab switching and summary rendering paths.",
            "worker-3": "Worker 3 complete. Checked residual UI risk and found no blocking issue.",
        },
        "worker_subplan_states": {},
        "completion_review_states": {},
        "worker_redirects_without_progress": {},
        "worker_transcript_size_at_redirect": {},
        "worker_last_redirect_instruction": {},
        "leader_transcript_size_at_note": {},
        "leader_last_peer_note": {},
        "erana_advice_by_scope": {},
        "pending_agent_resumes": {},
        "processes": [
            {
                "id": "worker-1-restored",
                "role": "worker",
                "label": "Worker 1",
                "launch_profile": {
                    "preset": "custom-legacy",
                    "use_default": False,
                    "follow_default_launcher": False,
                    "command": "python",
                    "args": str(ROOT / "src/team_app/fake_agent.py"),
                    "model": "",
                    "cwd": str(ROOT),
                    "dangerous_mode": False,
                    "interactive_backend": "legacy",
                },
                "backend": "legacy",
                "status": "done",
                "exit_code": 0,
                "working_directory": str(ROOT),
                "session_thread_id": "",
                "raw_output_buffer": worker_output,
                "output_buffer": worker_output,
                "queued_tasks": [],
                "codex_exec_transport": False,
                "stream_json_transport": False,
                "stream_json_session_id": "",
            },
            {
                "id": "worker-2-restored",
                "role": "worker",
                "label": "Worker 2",
                "launch_profile": {
                    "preset": "custom-legacy",
                    "use_default": False,
                    "follow_default_launcher": False,
                    "command": "python",
                    "args": str(ROOT / "src/team_app/fake_agent.py"),
                    "model": "",
                    "cwd": str(ROOT),
                    "dangerous_mode": False,
                    "interactive_backend": "legacy",
                },
                "backend": "legacy",
                "status": "done",
                "exit_code": 0,
                "working_directory": str(ROOT),
                "session_thread_id": "",
                "raw_output_buffer": secondary_output,
                "output_buffer": secondary_output,
                "queued_tasks": [],
                "codex_exec_transport": False,
                "stream_json_transport": False,
                "stream_json_session_id": "",
            },
        ],
        "run_artifact_dir": "",
        "restore_state_path": str(restore_state_path),
        "token_metrics": {
            "total_agent_calls": 18,
            "preprocessed_calls": 0,
            "local_llm_calls": 3,
            "fallback_count": 0,
            "estimated_tokens_saved": 0,
            "interactive_sessions": 2,
            "subworker_light_model_launches": 0,
            "subworker_strong_model_launches": 0,
            "subworker_escalations": 0,
        },
    }

    restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return restore_state_path


def create_restore_responsiveness_fixture(prefix: str, run_root: Path | None = None) -> Path:
    if run_root is None:
        restore_state_path = scratch_file_for(prefix + "_restore_resp", "session_restore.json")
        restore_state_path.parent.mkdir(parents=True, exist_ok=True)
        run_dir = restore_state_path.parent
    else:
        run_dir = ensure_clean_dir(run_root / f"{prefix}_restore_fixture")
        restore_state_path = run_dir / "session_restore.json"

    session_title = "restore responsiveness fixture"
    target_project = str(ROOT)

    chat_lines = []
    for index in range(2200):
        sender = "Erasmus" if index % 2 == 0 else "Fenrus"
        color = _rgb_color(128, 220, 255) if sender == "Erasmus" else _rgb_color(255, 204, 128)
        chat_lines.append({
            "sender": sender,
            "text": (
                f"Restore note {index}: keep the UI responsive while loading a large saved session.\n"
                f"- Wrapped detail line {index} exercises the chat document rebuild path.\n"
                f"- The restore action should return quickly and leave snapshot polling alive."
            ),
            "color": color,
            "plan_related": index % 5 == 0,
        })

    processes = []
    for index in range(72):
        process_id = "erasmus" if index == 0 else f"fenrus-session-{index}"
        role = "leader" if index == 0 else "reviewer"
        label = "Erasmus" if index == 0 else "Fenrus"
        backend = "pty" if index == 0 else "stream_json"
        output = "\n".join(
            [
                f"[Team App] restore process {index} line {line}",
                (
                    "This deliberately long transcript line exists to make the saved restore payload large enough "
                    "to expose synchronous restore regressions in the Team App UI."
                ),
                f"VERDICT: PASS checkpoint {index}-{line}",
            ][line % 3]
            for line in range(180)
        )
        process_state = {
            "id": process_id,
            "role": role,
            "label": label,
            "launch_profile": {
                "preset": "custom-legacy",
                "use_default": False,
                "follow_default_launcher": False,
                "command": "python",
                "args": str(ROOT / "src/team_app/fake_agent.py"),
                "model": "",
                "cwd": target_project,
                "dangerous_mode": False,
                "interactive_backend": "legacy" if index % 2 == 0 else "stream_json",
            },
            "backend": backend,
            "status": "running" if index % 7 == 0 else ("error" if index % 5 == 0 else "done"),
            "exit_code": 0,
            "working_directory": target_project,
            "session_thread_id": "" if index == 0 else f"thread-{index}",
            "raw_output_buffer": output,
            "output_buffer": output,
            "queued_tasks": (
                [{"prompt": f"resume process {index}", "tag": f"resume-{index}", "resume_context": True}]
                if index % 9 == 0
                else []
            ),
            "codex_exec_transport": False,
            "stream_json_transport": backend == "stream_json",
            "stream_json_session_id": "" if backend != "stream_json" else f"sj-{index}",
        }
        if index % 11 == 0:
            process_state["failed_run"] = {
                "prompt": f"repair process {index}",
                "tag": f"repair-{index}",
                "detail": "timed out while waiting for a streamed reply",
                "exit_code": 1,
                "likely_transient": True,
            }
        processes.append(process_state)

    payload = {
        "version": 1,
        "session_id": f"{prefix}_restore_responsiveness_seed",
        "session_pid": 424242,
        "saved_at": "20260410_000000_000",
        "shutdown_state": "clean",
        "shutdown_snapshot": True,
        "shutdown_reason": "wm_close",
        "phase": "execution",
        "team_mode": "full",
        "current_task": "Restore a large saved Team App session without blocking the UI.",
        "session_title": session_title,
        "target_project_path": target_project,
        "prompt_edit": "",
        "chat_input": "",
        "terminal_input": "",
        "current_tab": 0,
        "current_session_chat_start_index": 0,
        "selected_agent_id": "erasmus",
        "selected_terminal_agent_id": "erasmus",
        "terminal_show_low_signal": False,
        "workers_launched": True,
        "review_round": 1,
        "plan_recovery_attempts": 0,
        "oversight_round": 0,
        "workers_done": 1,
        "workers_errored": 0,
        "plan_review_pending": False,
        "erasmus_plan": "Keep restore loading off the UI thread and preserve interactivity.",
        "erasmus_history": "Earlier restore work concluded that synchronous restore application causes visible stalls.",
        "fenrus_history": "Validation should keep snapshots and scroll interactions responsive while restore completes.",
        "deferred_follow_up_notes": [],
        "simple_execution_agent": "",
        "simple_supervisor_agent": "",
        "project_scan_status": "ok",
        "project_scan_error": "",
        "project_summary": "Large restore fixture for responsiveness validation.",
        "synthesis_result": "",
        "validation_result": "",
        "synthesis_agent_id": "erasmus",
        "validation_agent_id": "fenrus",
        "mcp_status": "not_checked",
        "mcp_detail": "",
        "trust_status": "not_checked",
        "pending_trust_project": "",
        "codex_mcp_ready": False,
        "network_available": True,
        "network_probe_failures": 0,
        "default_profile": {
            "preset": "custom-legacy",
            "use_default": False,
            "follow_default_launcher": False,
            "command": "python",
            "args": str(ROOT / "src/team_app/fake_agent.py"),
            "model": "",
            "cwd": target_project,
            "dangerous_mode": False,
            "interactive_backend": "legacy",
        },
        "agent_overrides": {},
        "tree_agents": [
            {
                "id": "erasmus",
                "label": "Erasmus",
                "role": "leader",
                "status": "working",
                "children": [
                    {"id": "worker-1", "label": "Worker 1", "role": "worker", "status": "done", "children": []},
                    {"id": "worker-2", "label": "Worker 2", "role": "worker", "status": "working", "children": []},
                    {"id": "worker-3", "label": "Worker 3", "role": "worker", "status": "waiting", "children": []},
                ],
            },
            {"id": "fenrus", "label": "Fenrus", "role": "leader", "status": "working", "children": []},
        ],
        "chat_lines": chat_lines,
        "worker_finished": {"worker-1": True, "worker-2": False, "worker-3": False},
        "last_completed_response": {
            "worker-1": "Worker 1 already completed before this restore.",
        },
        "worker_subplan_states": {},
        "completion_review_states": {},
        "worker_redirects_without_progress": {},
        "worker_transcript_size_at_redirect": {},
        "worker_last_redirect_instruction": {},
        "leader_transcript_size_at_note": {},
        "leader_last_peer_note": {},
        "erana_advice_by_scope": {},
        "pending_agent_resumes": {},
        "processes": processes,
        "run_artifact_dir": str(run_dir),
        "restore_state_path": str(restore_state_path),
        "token_metrics": {
            "total_agent_calls": 72,
            "preprocessed_calls": 0,
            "local_llm_calls": 4,
            "fallback_count": 0,
            "estimated_tokens_saved": 0,
            "interactive_sessions": 12,
            "subworker_light_model_launches": 0,
            "subworker_strong_model_launches": 0,
            "subworker_escalations": 0,
        },
    }

    restore_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return restore_state_path
